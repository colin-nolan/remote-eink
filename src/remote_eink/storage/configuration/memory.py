import json
from collections.abc import Iterator, Mapping
from copy import deepcopy
from typing import Any, override

from remote_eink.storage.configuration.base import ConfigurationStore


class InMemoryConfigurationStore(ConfigurationStore):
    """Configuration that lasts for the lifetime of the store."""

    def __init__(self, initial: Mapping[str, Any] | None = None):
        self._values: dict[str, Any] = {}
        if initial is not None:
            self.update(initial)

    @override
    def __getitem__(self, key: str) -> Any:
        return deepcopy(self._values[key])

    @override
    def __setitem__(self, key: str, value: Any):
        # Match the persistent backend's value format and reject non-finite numbers.
        self._values[key] = json.loads(json.dumps(value, allow_nan=False))

    @override
    def __delitem__(self, key: str):
        del self._values[key]

    @override
    def __iter__(self) -> Iterator[str]:
        return iter(tuple(self._values))

    @override
    def __len__(self) -> int:
        return len(self._values)
