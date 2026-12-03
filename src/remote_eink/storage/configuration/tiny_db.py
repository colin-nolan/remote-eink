import json
from collections.abc import Iterator
from threading import RLock
from typing import Any, override

from tinydb import Query, TinyDB

from remote_eink.storage.configuration.base import ConfigurationStore

# Connections are opened per operation to avoid stale caches between store instances.
# Keep the lock outside the instances so stores can travel over the API's process pipe.
_DATABASE_LOCK = RLock()


class TinyDbConfigurationStore(ConfigurationStore):
    """Configuration persisted in a TinyDB table, optionally scoped to a display."""

    def __init__(self, database_location: str, namespace: str = "configuration"):
        self.database_location = database_location
        self.namespace = namespace

    @override
    def __getitem__(self, key: str) -> Any:
        with _DATABASE_LOCK, TinyDB(self.database_location) as database:
            record = database.table(self.namespace).get(Query().key == key)
            if record is None:
                raise KeyError(key)
            return record["value"]

    @override
    def __setitem__(self, key: str, value: Any):
        copied_value = json.loads(json.dumps(value, allow_nan=False))
        with _DATABASE_LOCK, TinyDB(self.database_location) as database:
            database.table(self.namespace).upsert({"key": key, "value": copied_value}, Query().key == key)

    @override
    def __delitem__(self, key: str):
        with _DATABASE_LOCK, TinyDB(self.database_location) as database:
            if not database.table(self.namespace).remove(Query().key == key):
                raise KeyError(key)

    @override
    def __iter__(self) -> Iterator[str]:
        with _DATABASE_LOCK, TinyDB(self.database_location) as database:
            return iter(tuple(record["key"] for record in database.table(self.namespace).all()))

    @override
    def __len__(self) -> int:
        with _DATABASE_LOCK, TinyDB(self.database_location) as database:
            return len(database.table(self.namespace))
