from abc import ABCMeta, abstractmethod
from enum import Enum, auto, unique
from typing import Any, override

from remote_eink.events import EventListenerController
from remote_eink.images import Image, ImageType
from remote_eink.storage.configuration import ConfigurationStore, InMemoryConfigurationStore

ImageTypeToPillowFormat = {
    ImageType.AVIF: "AVIF",
    ImageType.BMP: "BMP",
    ImageType.HEIC: "HEIF",
    ImageType.JPG: "JPEG",
    ImageType.PNG: "PNG",
    ImageType.WEBP: "WEBP",
}
assert len(ImageTypeToPillowFormat) == len(ImageType)


class InvalidConfigurationError(ValueError):
    def __init__(self, configuration: Any, details: str = ""):
        super().__init__(f"Invalid configuration{f' ({details})' if details else ''}: {configuration}")
        self.configuration = configuration
        self.details = details

    @override
    def __reduce__(self):
        # Rebuild from the original arguments (not the message) when sent between processes.
        return type(self), (self.configuration, self.details)


class InvalidPositionError(ValueError):
    def __init__(self, position: Any):
        super().__init__(f"Invalid position: {position}")
        self.position = position

    @override
    def __reduce__(self):
        return type(self), (self.position,)


class ImageTransformer(metaclass=ABCMeta):
    """
    Image transformer.
    """

    @property
    @abstractmethod
    def active(self) -> bool:
        """
        Whether the transformer is active.
        :return: active status
        """

    @active.setter
    @abstractmethod
    def active(self, active: bool):
        """
        Sets the active status of the transformer.
        :param active: active status where `True` is active
        """

    @property
    @abstractmethod
    def configuration(self) -> dict[str, Any]:
        """
        Transformer's configuration in a JSON (or similar) serialisable form.
        :return: transformer's configuration
        """

    @property
    def cache_key(self) -> str:
        """
        Anything that affects the transformer's output besides its configuration and description (e.g. a size given
        when it was made), so that a cache of its results (see `CachingImageTransformer`) can tell them apart.
        :return: key (empty if there is nothing else)
        """
        return ""

    @property
    def configuration_schema(self) -> dict[str, Any]:
        """
        JSON Schema describing the transformer's configuration, so that clients (e.g. a UI) can offer suitable
        controls and limits, such as a number's minimum and maximum. Settings may be left out.
        :return: JSON Schema for an object (empty if the transformer does not describe its configuration)
        """
        return {}

    @property
    @abstractmethod
    def description(self) -> str:
        """
        Description of the transformer.
        :return: description
        """

    @property
    @abstractmethod
    def identifier(self) -> str:
        """
        Identifier for the transformer.
        :return: identifier
        """

    @abstractmethod
    def modify_configuration(self, configuration: dict[str, Any]):
        """
        Modifies the current configuration using the given configuration.
        :param configuration: configuration in the same form as available through the `configuration` property
        :raises InvalidConfigurationError: raised if the configuration is invalid
        """

    @abstractmethod
    def transform(self, image: Image) -> Image:
        """
        Applies transform to the given image and returns the result as a new image.
        :param image: image to apply transform to
        :return: resulting image
        """

    @override
    def __eq__(self, other: Any) -> bool:
        if not isinstance(other, ImageTransformer):
            return False
        if other.identifier != self.identifier:
            return False
        if other.configuration != self.configuration:
            return False
        return other.active == self.active

    @override
    def __hash__(self) -> int:
        return hash(self.identifier)


class BaseMutableImageTransformer(ImageTransformer, metaclass=ABCMeta):
    """
    Image transformer.
    """

    @property
    @override
    def active(self) -> bool:
        return self.configuration_store[self._configuration_key("active")]

    @active.setter
    @override
    def active(self, active: bool):
        self.configuration_store[self._configuration_key("active")] = active

    @property
    @override
    def identifier(self) -> str:
        return self._identifier

    def __init__(self, identifier: str, active: bool = True, *, configuration_store: ConfigurationStore | None = None):
        """
        Constructor.
        :param identifier: transformer identifier
        :param active: whether the transformer is active
        :param configuration_store: settings store; transformer identifiers separate their settings
        """
        self._identifier = identifier
        self.configuration_store = (
            configuration_store if configuration_store is not None else InMemoryConfigurationStore()
        )
        self.configuration_store.setdefault(self._configuration_key("active"), active)

    def _configuration_key(self, name: str) -> str:
        return f"transformer.{self.identifier}.{name}"


class WrappingImageTransformer(ImageTransformer):
    """
    Wraps an image transformer, delegating everything to it.

    Subclasses override the parts they change (e.g. `transform`) and can reach the wrapped transformer as
    `image_transformer`. The wrapper has the identifier, configuration and active state of the wrapped transformer, so
    it can stand in for it (e.g. in an `ImageTransformerSequence` or the API).
    """

    @property
    @override
    def active(self) -> bool:
        return self.image_transformer.active

    @active.setter
    @override
    def active(self, active: bool):
        self.image_transformer.active = active

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return self.image_transformer.configuration

    @property
    @override
    def cache_key(self) -> str:
        return self.image_transformer.cache_key

    @property
    @override
    def configuration_schema(self) -> dict[str, Any]:
        return self.image_transformer.configuration_schema

    @property
    @override
    def description(self) -> str:
        return self.image_transformer.description

    @property
    @override
    def identifier(self) -> str:
        return self.image_transformer.identifier

    def __init__(self, image_transformer: ImageTransformer):
        """
        Constructor.
        :param image_transformer: the image transformer to wrap
        """
        self.image_transformer = image_transformer

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        self.image_transformer.modify_configuration(configuration)

    @override
    def transform(self, image: Image) -> Image:
        return self.image_transformer.transform(image)


class ListenableMutableImageTransformer(WrappingImageTransformer):
    """
    Wraps an image transformer to make it listenable.
    """

    @unique
    class Event(Enum):
        ACTIVATE_STATE = auto()
        TRANSFORM = auto()

    @property
    @override
    def active(self) -> bool:
        return self.image_transformer.active

    @active.setter
    @override
    def active(self, active: bool):
        self.image_transformer.active = active
        self.event_listeners.call_listeners(ListenableMutableImageTransformer.Event.ACTIVATE_STATE, [active])

    def __init__(self, image_transformer: ImageTransformer):
        """
        Constructor.
        :param image_transformer: the image transformer to wrap
        """
        super().__init__(image_transformer)
        self.event_listeners = EventListenerController[ListenableMutableImageTransformer.Event]()

    @override
    def transform(self, image: Image) -> Image:
        transformed_image = self.image_transformer.transform(image)
        self.event_listeners.call_listeners(
            ListenableMutableImageTransformer.Event.TRANSFORM, [image, transformed_image]
        )
        return transformed_image
