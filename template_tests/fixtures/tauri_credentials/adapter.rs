use super::Platform;
use std::{
    cell::Cell,
    collections::BTreeMap,
    sync::{Arc, Barrier, Mutex},
    thread,
};

pub struct Harness {
    platform: Platform,
    fields: BTreeMap<String, String>,
    scope: String,
    other_scopes: BTreeMap<String, BTreeMap<String, String>>,
    unapproved_legacy: BTreeMap<String, String>,
    unapproved_legacy_accesses: Cell<usize>,
    unavailable: bool,
    fallback_uses: usize,
}

impl Harness {
    pub fn new(platform: Platform) -> Self {
        Self {
            platform,
            fields: BTreeMap::new(),
            scope: "production".into(),
            other_scopes: BTreeMap::new(),
            unapproved_legacy: BTreeMap::new(),
            unapproved_legacy_accesses: Cell::new(0),
            unavailable: false,
            fallback_uses: 0,
        }
    }
    pub fn set(&mut self, field: &str, value: Option<&str>) -> Result<(), ()> {
        if self.unavailable {
            return Err(());
        }
        if matches!(self.platform, Platform::Windows)
            && value.is_some_and(|value| value.len() > 2560)
        {
            return Err(());
        }
        if let Some(value) = value {
            self.fields.insert(field.into(), value.into());
        } else {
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
        current + other + self.unapproved_legacy.len()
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
