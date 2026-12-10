use super::{Platform, credential_retirement::Date};
use std::{
    cell::Cell,
    collections::{BTreeMap, BTreeSet},
    sync::{Arc, Barrier, Mutex},
    thread,
};

pub const MIGRATION_PLATFORMS: &[Platform] = &[Platform::Macos, Platform::Linux, Platform::Windows];

pub struct Harness {
    platform: Platform,
    fields: BTreeMap<String, String>,
    scope: String,
    other_scopes: BTreeMap<String, BTreeMap<String, String>>,
    legacy: BTreeMap<String, String>,
    unapproved_legacy: BTreeMap<String, String>,
    unapproved_legacy_accesses: Cell<usize>,
    deleted: BTreeSet<(String, String)>,
    writes_before_failure: Option<usize>,
    fail_too_large: bool,
    fail_readback: bool,
    readbacks_before_failure: Option<usize>,
    fail_cleanup: bool,
    ignore_cleanup: bool,
    old_active: bool,
    race_update: Option<(String, String)>,
    unavailable: bool,
    fallback_uses: usize,
    retired: BTreeMap<String, (String, Option<Date>)>,
    retired_accesses: usize,
    fail_retired_cleanup: bool,
    ignore_retired_cleanup: bool,
}

impl Harness {
    pub fn new(platform: Platform) -> Self {
        Self {
            platform,
            fields: BTreeMap::new(),
            scope: "production".into(),
            other_scopes: BTreeMap::new(),
            legacy: BTreeMap::new(),
            unapproved_legacy: BTreeMap::new(),
            unapproved_legacy_accesses: Cell::new(0),
            deleted: BTreeSet::new(),
            writes_before_failure: None,
            fail_too_large: false,
            fail_readback: false,
            readbacks_before_failure: None,
            fail_cleanup: false,
            ignore_cleanup: false,
            old_active: false,
            race_update: None,
            unavailable: false,
            fallback_uses: 0,
            retired: BTreeMap::new(),
            retired_accesses: 0,
            fail_retired_cleanup: false,
            ignore_retired_cleanup: false,
        }
    }
    pub fn set(&mut self, field: &str, value: Option<&str>) -> Result<(), ()> {
        if self.unavailable
            || (self.legacy.contains_key(field) && (self.old_active || value.is_none()))
        {
            return Err(());
        }
        if matches!(self.platform, Platform::Windows)
            && value.is_some_and(|value| value.len() > 2560)
        {
            return Err(());
        }
        let id = (self.scope.clone(), field.to_owned());
        if let Some(value) = value {
            self.deleted.remove(&id);
            self.fields.insert(field.into(), value.into());
        } else {
            self.deleted.insert(id);
            self.fields.remove(field);
        }
        Ok(())
    }
    pub fn get(&self, field: &str) -> Result<Option<String>, ()> {
        if self.unavailable {
            return Err(());
        }
        Ok(self.fields.get(field).cloned())
    }
    pub fn race_new_version_updates(&mut self) -> Result<(), ()> {
        let synchronize = true;
        let first = RaceClient {
            platform: self.platform,
            items: Arc::new(Mutex::new(self.fields.clone())),
            exclusive: Arc::new(Mutex::new(())),
            start: Arc::new(Barrier::new(2)),
            stale_reads: Arc::new(Barrier::new(2)),
            synchronize,
        };
        let second = first.clone();
        let items = Arc::clone(&first.items);
        let a = thread::spawn(move || first.update("provider-a", "new-a"));
        let b = thread::spawn(move || second.update("provider-b", "new-b"));
        a.join().map_err(|_| ())?;
        b.join().map_err(|_| ())?;
        self.fields = items.lock().map_err(|_| ())?.clone();
        Ok(())
    }
    pub fn select_scope(&mut self, scope: &str) {
        let previous = std::mem::take(&mut self.fields);
        self.other_scopes.insert(self.scope.clone(), previous);
        self.scope = scope.into();
        self.fields = self.other_scopes.remove(scope).unwrap_or_default();
    }
    pub fn restart(&mut self) {}
    pub fn item_count(&self) -> usize {
        let current = match self.platform {
            Platform::Windows => self.fields.len(),
            Platform::Macos | Platform::Linux => usize::from(!self.fields.is_empty()),
        };
        let other = self
            .other_scopes
            .values()
            .map(|fields| match self.platform {
                Platform::Windows => fields.len(),
                Platform::Macos | Platform::Linux => usize::from(!fields.is_empty()),
            })
            .sum::<usize>();
        current + other + usize::from(!self.legacy.is_empty()) + self.unapproved_legacy.len()
    }
    pub fn set_visible(&mut self, _field: &str, _visible: bool) {}
    pub fn set_selected(&mut self, _field: &str, _selected: bool) {}
    pub fn set_enabled(&mut self, _field: &str, _enabled: bool) {}
    pub fn resolve_for_operation(&mut self, field: &str, fallback: &str) -> Result<String, ()> {
        match self.get(field) {
            Ok(Some(value)) => Ok(value),
            Ok(None) => {
                self.fallback_uses += 1;
                Ok(fallback.into())
            }
            Err(()) => Err(()),
        }
    }
    pub fn fallback_uses(&self) -> usize {
        self.fallback_uses
    }
    pub fn run_local_operation(&self) -> Result<(), ()> {
        Ok(())
    }
    pub fn set_unavailable(&mut self, unavailable: bool) {
        self.unavailable = unavailable;
    }
    pub fn new_with_legacy_only(platform: Platform, field: &str, value: &str) -> Self {
        Self {
            unapproved_legacy: BTreeMap::from([(field.into(), value.into())]),
            ..Self::new(platform)
        }
    }
    pub fn legacy_only_value(&self, field: &str) -> Option<String> {
        self.unapproved_legacy.get(field).cloned()
    }
    pub fn legacy_accesses(&self) -> usize {
        self.unapproved_legacy_accesses.get()
    }
    pub fn seed_legacy(&mut self, field: &str, value: &str) {
        self.legacy.insert(field.into(), value.into());
    }
    pub fn legacy(&self, field: &str) -> Option<String> {
        self.legacy.get(field).cloned()
    }
    pub fn destination(&self, field: &str) -> Option<String> {
        self.fields.get(field).cloned()
    }
    pub fn race_legacy_update(&mut self, field: &str, value: &str) {
        self.race_update = Some((field.into(), value.into()));
    }
    pub fn old_update_was_blocked(&self) -> bool {
        false
    }
    pub fn fail_write_after(&mut self, count: usize) {
        self.writes_before_failure = Some(count);
    }
    pub fn fail_next_destination_too_large(&mut self) {
        self.fail_too_large = true;
    }
    pub fn fail_readback_after(&mut self, count: usize) {
        self.readbacks_before_failure = Some(count);
    }
    pub fn fail_next_readback(&mut self) {
        self.fail_readback = true;
    }
    pub fn ignore_next_cleanup(&mut self) {
        self.ignore_cleanup = true;
    }
    pub fn fail_next_cleanup(&mut self) {
        self.fail_cleanup = true;
    }
    pub fn set_old_version_active(&mut self, active: bool) {
        self.old_active = active;
    }
    pub fn seed_retired(&mut self, id: &str, value: &str, release_jst: Option<&str>) {
        self.retired.insert(
            format!("{}:{id}", self.scope),
            (value.into(), release_jst.and_then(parse_date)),
        );
    }
    pub fn retired(&self, id: &str) -> Option<String> {
        self.retired
            .get(&format!("{}:{id}", self.scope))
            .map(|(value, _)| value.clone())
    }
    pub fn retired_accesses(&self) -> usize {
        self.retired_accesses
    }
    pub fn ignore_next_retired_cleanup(&mut self) {
        self.ignore_retired_cleanup = true;
    }
    pub fn fail_next_retired_cleanup(&mut self) {
        self.fail_retired_cleanup = true;
    }
    pub fn cleanup_retired(&mut self, today_jst: Option<&str>) -> Result<(), ()> {
        let today = today_jst.and_then(parse_date);
        let prefix = format!("{}:", self.scope);
        let due: Vec<String> = self
            .retired
            .iter()
            .filter(|(id, _)| id.starts_with(&prefix))
            .filter_map(|(id, (_, release))| {
                let deadline = release.and_then(Date::three_months_later)?;
                today.filter(|now| *now >= deadline).map(|_| id.clone())
            })
            .collect();
        for id in due {
            self.retired_accesses += 1;
            if self.fail_retired_cleanup {
                self.fail_retired_cleanup = false;
                return Err(());
            }
            if self.ignore_retired_cleanup {
                self.ignore_retired_cleanup = false;
                return Err(());
            }
            if !self.old_active {
                self.retired.remove(&id);
            }
        }
        Ok(())
    }
    pub fn migrate(&mut self) -> Result<(), ()> {
        if self.old_active || self.unavailable {
            return Err(());
        }
        for (field, value) in &self.legacy {
            if self.deleted.contains(&(self.scope.clone(), field.clone())) {
                continue;
            }
            if self
                .fields
                .get(field)
                .is_some_and(|current| current != value)
            {
                return Err(());
            }
        }
        for (field, value) in &self.legacy {
            if self.deleted.contains(&(self.scope.clone(), field.clone())) {
                continue;
            }
            if self.fail_too_large {
                self.fail_too_large = false;
                return Err(());
            }
            if matches!(self.platform, Platform::Windows) && value.len() > 2560 {
                return Err(());
            }
            if self.fields.contains_key(field) {
                continue;
            }
            if let Some(left) = self.writes_before_failure.as_mut() {
                if *left == 0 {
                    self.writes_before_failure = None;
                    return Err(());
                }
                *left -= 1;
            }
            self.fields.insert(field.clone(), value.clone());
        }
        if let Some((field, value)) = self.race_update.take() {
            self.legacy.insert(field, value);
            return Err(());
        }
        if self.fail_readback {
            self.fail_readback = false;
            return Err(());
        }
        for _ in &self.legacy {
            if let Some(left) = self.readbacks_before_failure.as_mut() {
                if *left == 0 {
                    self.readbacks_before_failure = None;
                    return Err(());
                }
                *left -= 1;
            }
        }
        if self.fail_cleanup {
            self.fail_cleanup = false;
            return Err(());
        }
        if self.ignore_cleanup {
            self.ignore_cleanup = false;
            return Err(());
        }
        self.legacy.clear();
        Ok(())
    }
}

fn parse_date(value: &str) -> Option<Date> {
    let mut parts = value.split('-');
    let year = parts.next()?.parse().ok()?;
    let month = parts.next()?.parse().ok()?;
    let day = parts.next()?.parse().ok()?;
    if parts.next().is_some() {
        return None;
    }
    Date::new(year, month, day)
}

// Two independent clients share a fake OS store. Without the shared lock, the
// read barrier forces both grouped-item snapshots to precede either write.
#[derive(Clone)]
struct RaceClient {
    platform: Platform,
    items: Arc<Mutex<BTreeMap<String, String>>>,
    exclusive: Arc<Mutex<()>>,
    start: Arc<Barrier>,
    stale_reads: Arc<Barrier>,
    synchronize: bool,
}

impl RaceClient {
    fn update(&self, field: &str, value: &str) {
        self.start.wait();
        let _guard = self.synchronize.then(|| self.exclusive.lock().unwrap());
        let mut snapshot = self.items.lock().unwrap().clone();
        if !self.synchronize {
            self.stale_reads.wait();
        }
        if matches!(self.platform, Platform::Windows) {
            self.items
                .lock()
                .unwrap()
                .insert(field.into(), value.into());
        } else {
            snapshot.insert(field.into(), value.into());
            *self.items.lock().unwrap() = snapshot;
        }
    }
}
