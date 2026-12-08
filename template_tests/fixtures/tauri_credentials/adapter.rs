use std::collections::BTreeMap;

pub struct Harness {
    fields: BTreeMap<String, String>,
    legacy: BTreeMap<String, String>,
    fail_write: bool,
}

impl Harness {
    pub fn new() -> Self {
        Self {
            fields: BTreeMap::new(),
            legacy: BTreeMap::new(),
            fail_write: false,
        }
    }
    pub fn set(&mut self, field: &str, value: Option<&str>) -> Result<(), ()> {
        if let Some(value) = value {
            self.fields.insert(field.into(), value.into());
        } else {
            self.fields.remove(field);
        }
        Ok(())
    }
    pub fn get(&self, field: &str) -> Result<Option<String>, ()> {
        Ok(self.fields.get(field).cloned())
    }
    pub fn restart(&mut self) {}
    pub fn item_count(&self) -> usize {
        usize::from(!self.fields.is_empty())
    }
    pub fn seed_legacy(&mut self, field: &str, value: &str) {
        self.legacy.insert(field.into(), value.into());
    }
    pub fn legacy(&self, field: &str) -> Option<String> {
        self.legacy.get(field).cloned()
    }
    pub fn fail_next_write(&mut self) {
        self.fail_write = true;
    }
    pub fn migrate(&mut self) -> Result<(), ()> {
        if self.fail_write {
            return Err(());
        }
        self.fields.extend(self.legacy.clone());
        self.legacy.clear();
        Ok(())
    }
}
