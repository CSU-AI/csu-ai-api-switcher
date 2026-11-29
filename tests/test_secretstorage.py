"""Linux fallback: pure-Python secretstorage when PyGObject (gi) is missing. Fake D-Bus."""

from __future__ import annotations

import sys
import types

import pytest
from msal_extensions.persistence import PersistenceNotFound

from csu_ai import auth
from csu_ai.config import Config, msal_cache_file
from csu_ai.errors import CsuAiError
from tests.conftest import CLIENT, TENANT

WANTED = {"xdg:schema": auth.LIBSECRET_SCHEMA, "app": "csu-ai"}


class FakeItem:
    def __init__(self, attributes, secret):
        self.attributes = dict(attributes)
        self.secret = secret

    def get_secret(self):
        return self.secret


class FakeCollection:
    def __init__(self, locked=False, unlockable=True):
        self.locked = locked
        self.unlockable = unlockable
        self.items: list[FakeItem] = []
        self.searches: list[dict] = []

    def is_locked(self):
        return self.locked

    def unlock(self):
        if self.unlockable:
            self.locked = False

    def search_items(self, attributes):
        self.searches.append(dict(attributes))
        return [i for i in self.items if i.attributes == attributes]

    def create_item(self, label, attributes, secret, replace=False):
        if replace:
            self.items = [i for i in self.items if i.attributes != attributes]
        self.items.append(FakeItem(attributes, secret))


class SecretStorageException(Exception):
    pass


@pytest.fixture
def fake_secretstorage(monkeypatch):
    collection = FakeCollection()
    module = types.ModuleType("secretstorage")
    module.dbus_init = lambda: object()
    module.get_default_collection = lambda connection: collection
    exceptions = types.ModuleType("secretstorage.exceptions")
    exceptions.SecretStorageException = SecretStorageException
    module.exceptions = exceptions
    monkeypatch.setitem(sys.modules, "secretstorage", module)
    monkeypatch.setitem(sys.modules, "secretstorage.exceptions", exceptions)
    monkeypatch.setitem(sys.modules, "gi", None)  # `import gi` raises ImportError
    monkeypatch.setattr(auth.sys, "platform", "linux")
    return collection


def cfg() -> Config:
    return Config(tenant_id=TENANT, client_id=CLIENT, scopes=["api://x/y"])


def test_without_gi_secretstorage_is_used(fake_secretstorage):
    persistence = auth.open_persistence(cfg())
    assert isinstance(persistence, auth.SecretStoragePersistence)
    assert not msal_cache_file().exists()  # signal file only appears after a save


def test_same_schema_and_attributes_as_libsecret(fake_secretstorage):
    persistence = auth.open_persistence(cfg())
    with pytest.raises(PersistenceNotFound):
        persistence.load()
    persistence.save('{"AccessToken": {}}')
    assert persistence.load() == '{"AccessToken": {}}'
    assert fake_secretstorage.items[0].attributes == WANTED
    assert all(search == WANTED for search in fake_secretstorage.searches)
    assert msal_cache_file().exists()  # touched for time_last_modified
    assert msal_cache_file().read_text() == ""  # never holds the secret
    persistence.save("second")
    assert len(fake_secretstorage.items) == 1 and persistence.load() == "second"


def test_locked_collection_is_keychain_unavailable(fake_secretstorage):
    fake_secretstorage.locked = True
    fake_secretstorage.unlockable = False
    with pytest.raises(CsuAiError) as info:
        auth.open_persistence(cfg())
    assert info.value.code == "keychain_unavailable"


def test_dbus_errors_become_keychain_unavailable(fake_secretstorage):
    persistence = auth.open_persistence(cfg())

    def broken(attributes):
        raise SecretStorageException("no session bus")

    fake_secretstorage.search_items = broken
    with pytest.raises(CsuAiError) as info, auth.store_errors():
        persistence.load()
    assert info.value.code == "keychain_unavailable"


def test_empty_store_reads_as_not_signed_in(fake_secretstorage):
    assert auth.read_cached_token(cfg()) is None
