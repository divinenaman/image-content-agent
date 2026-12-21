"""Store start-up: a fresh workspace starts with no brands at all."""
import json

from app import config, store


def test_a_fresh_workspace_lists_no_brands_even_with_loose_kit_files(monkeypatch):
    (config.WORKSPACE / "catalog.json").write_text("[]")
    (config.WORKSPACE / "grammar").mkdir()
    (config.WORKSPACE / "grammar" / "grammar.json").write_text(json.dumps({}))
    monkeypatch.setattr(store, "_migrated", False)
    assert store.list_brands() == []


def test_start_up_still_keeps_a_brand_the_user_created(monkeypatch):
    store.create_brand("acme", "Acme")
    monkeypatch.setattr(store, "_migrated", False)
    assert [b.id for b in store.list_brands()] == ["acme"]
