// Replace this adapter with calls to the application's real credential implementation,
// injecting an isolated in-memory backend. Never connect these tests to an OS store.
pub struct Harness;

impl Harness {
    pub fn new() -> Self {
        unimplemented!("connect the application and fake store")
    }
    pub fn set(&mut self, _field: &str, _value: Option<&str>) -> Result<(), ()> {
        unimplemented!()
    }
    pub fn get(&self, _field: &str) -> Result<Option<String>, ()> {
        unimplemented!()
    }
    pub fn restart(&mut self) {
        unimplemented!()
    }
    pub fn item_count(&self) -> usize {
        unimplemented!()
    }
    pub fn seed_legacy(&mut self, _field: &str, _value: &str) {
        unimplemented!()
    }
    pub fn legacy(&self, _field: &str) -> Option<String> {
        unimplemented!()
    }
    pub fn fail_next_write(&mut self) {
        unimplemented!()
    }
    pub fn migrate(&mut self) -> Result<(), ()> {
        unimplemented!()
    }
}
