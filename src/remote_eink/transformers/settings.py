from collections.abc import Mapping
from typing import Any, ClassVar, override

from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_core import ErrorDetails

from remote_eink.storage.configuration import ConfigurationStore
from remote_eink.transformers.base import BaseMutableImageTransformer, InvalidConfigurationError

_KINDS = {
    "bool_type": "true or false",
    "finite_number": "a finite number",
    "float_type": "a finite number",
    "int_type": "a whole number",
    "string_type": "a string",
}


class Settings(BaseModel):
    """
    Settings of an image transformer: what each one is, its limits and its description.

    Values are checked strictly (e.g. `true` is not a number, nor `"1"`), numbers must be finite and settings not
    declared are refused.
    """

    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    @classmethod
    def checked(cls, configuration: Mapping[str, Any]) -> Settings:
        """
        Gets the given settings checked.
        :param configuration: every setting
        :return: checked settings
        :raises InvalidConfigurationError: if any setting is invalid or unknown, explaining each
        """
        try:
            return cls.model_validate(configuration)
        except ValidationError as e:
            raise InvalidConfigurationError(dict(configuration), "; ".join(cls._explain(error) for error in e.errors()))

    @classmethod
    def configuration_schema(cls) -> dict[str, Any]:
        """
        Gets the JSON Schema of the settings, which may be changed one at a time.
        :return: JSON Schema of an object
        """
        schema = cls.model_json_schema()
        del schema["title"]
        schema.pop("required", None)
        for setting in schema["properties"].values():
            setting.pop("title", None)
        return schema

    @classmethod
    def _explain(cls, error: ErrorDetails) -> str:
        name = ".".join(str(part) for part in error["loc"])
        kind = _KINDS.get(error["type"])
        if kind is not None:
            return f"{name} must be {kind}"
        if error["type"] in ("greater_than_equal", "less_than_equal"):
            limits = cls.model_json_schema()["properties"][name]
            if "minimum" in limits and "maximum" in limits:
                return f"{name} must be from {limits['minimum']:g} to {limits['maximum']:g}"
            if "minimum" in limits:
                return f"{name} must be at least {limits['minimum']:g}"
            return f"{name} must be at most {limits['maximum']:g}"
        if error["type"] == "extra_forbidden":
            return f"unknown property: {name}"
        if error["type"] == "value_error":
            return f"{name} {error.get('ctx', {}).get('error', error['msg'])}"
        return f"{name}: {error['msg']}"


class SettingsImageTransformer(BaseMutableImageTransformer):
    """
    Mutable image transformer whose configuration is described and checked by a `Settings` model. Each setting is kept
    in the configuration store, so saved values take precedence over those the transformer is made with.
    """

    SETTINGS: ClassVar[type[Settings]]

    @property
    @override
    def configuration(self) -> dict[str, Any]:
        return {name: self.configuration_store[self._configuration_key(name)] for name in self.SETTINGS.model_fields}

    @property
    @override
    def configuration_schema(self) -> dict[str, Any]:
        return self.SETTINGS.configuration_schema()

    def __init__(
        self,
        identifier: str,
        active: bool,
        defaults: Mapping[str, Any],
        *,
        configuration_store: ConfigurationStore | None = None,
    ):
        """
        Constructor.
        :param identifier: transformer's identifier
        :param active: whether the transformer is active
        :param defaults: every setting, for those not saved in the configuration store
        :param configuration_store: display settings store; saved values take precedence over defaults
        :raises InvalidConfigurationError: if a default is invalid
        """
        super().__init__(identifier, active, configuration_store=configuration_store)
        for name, value in self.SETTINGS.checked(defaults).model_dump().items():
            self.configuration_store.setdefault(self._configuration_key(name), value)

    @override
    def modify_configuration(self, configuration: dict[str, Any]):
        # Check the settings as they would be after the change before saving any of it.
        settings = self.SETTINGS.checked({**self.configuration, **configuration})
        for name in configuration:
            self.configuration_store[self._configuration_key(name)] = getattr(settings, name)

    def _setting(self, name: str) -> Any:
        return self.configuration_store[self._configuration_key(name)]
