from abc import ABCMeta
from collections.abc import MutableMapping
from typing import Any


class ConfigurationStore(MutableMapping[str, Any], metaclass=ABCMeta):
    """Named, JSON-serialisable settings for a display and its image transformers.

    Values are copied on read and write. Assign a changed value back to the store
    to save it. Use a separate store or namespace for each display.
    """
