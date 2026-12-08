// The adapter connects these assertions to the product with a fake backend.
#[path = "credential_contract/adapter.rs"]
mod adapter;
use adapter::Harness;

#[test]
fn multiple_fields_share_one_item() {
    let mut store = Harness::new();
    store.set("provider-a", Some("dummy-a")).unwrap();
    store.set("provider-b", Some("dummy-b")).unwrap();
    assert_eq!(store.item_count(), 1);
    assert_eq!(store.get("provider-a").unwrap().as_deref(), Some("dummy-a"));
    assert_eq!(store.get("provider-b").unwrap().as_deref(), Some("dummy-b"));
}

#[test]
fn update_and_delete_are_independent() {
    let mut store = Harness::new();
    store.set("provider-a", Some("dummy-a")).unwrap();
    store.set("provider-b", Some("dummy-b")).unwrap();
    store.set("provider-a", Some("dummy-new")).unwrap();
    assert_eq!(store.get("provider-b").unwrap().as_deref(), Some("dummy-b"));
    store.set("provider-b", None).unwrap();
    assert_eq!(
        store.get("provider-a").unwrap().as_deref(),
        Some("dummy-new")
    );
    assert_eq!(store.item_count(), 1);
    store.set("provider-a", None).unwrap();
    assert_eq!(store.item_count(), 0);
}

#[test]
fn restart_restores_fields_without_new_items() {
    let mut store = Harness::new();
    store.set("provider-a", Some("dummy-a")).unwrap();
    store.set("provider-b", Some("dummy-b")).unwrap();
    store.restart();
    assert_eq!(store.get("provider-a").unwrap().as_deref(), Some("dummy-a"));
    assert_eq!(store.get("provider-b").unwrap().as_deref(), Some("dummy-b"));
    store.set("provider-a", Some("dummy-new")).unwrap();
    assert_eq!(store.item_count(), 1);
}

#[test]
fn failed_migration_preserves_legacy() {
    let mut store = Harness::new();
    store.seed_legacy("provider-a", "dummy-a");
    store.fail_next_write();
    assert!(store.migrate().is_err());
    assert_eq!(store.legacy("provider-a").as_deref(), Some("dummy-a"));
}
