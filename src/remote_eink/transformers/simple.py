from collections.abc import Callable
from typing import Any, override
from uuid import uuid4

from remote_eink.images import Image
from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.base import BaseMutableImageTransformer, InvalidConfigurationError


class SimpleImageTransformer(BaseMutableImageTransformer):
    """
    Simple image transformer.
    """

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return self._configuration

    @property
    @override
    def description(self) -> str:
        return self._description

    def __init__(
        self,
        transformer: Callable[[Image], Image] | None = None,
        active: bool = True,
        configuration: Any | None = None,
        description: str | None = None,
        identifier: str | None = None,
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        super().__init__(
            identifier if identifier is not None else str(uuid4()), active, configuration_store=configuration_store
        )
        self._transformer = transformer if transformer is not None else lambda image: image
        self._configuration = configuration if configuration is not None else {}
        self._description = description if description is not None else ""

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        if "invalid-config-property" in configuration:
            raise InvalidConfigurationError(configuration)
        self._configuration = configuration

    @override
    def transform(self, image: Image) -> Image:
        return self._transformer(image)
