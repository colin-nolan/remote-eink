from http import HTTPStatus

from flask import Response, make_response

from remote_eink.api.display._common import (
    RemoteThreadDisplayController,
    RemoteThreadImageTransformerSequence,
    handle_display_controller_not_found_response,
)
from remote_eink.transformers.base import InvalidConfigurationError, InvalidPositionError


@handle_display_controller_not_found_response
def search(displayId: str):
    image_transformers = RemoteThreadImageTransformerSequence(displayId)
    return [{"id": image_transformer.identifier} for image_transformer in image_transformers], HTTPStatus.OK


@handle_display_controller_not_found_response
def get(displayId: str, imageTransformerId: str) -> Response:
    image_transformers = RemoteThreadImageTransformerSequence(displayId)
    try:
        # Both should be in try block as it's possible for it to be removed mid-operation due to the lack of lock
        image_transformer = image_transformers.get_by_id(imageTransformerId)
        if image_transformer is None:
            raise KeyError(imageTransformerId)
        position = image_transformers.get_position(imageTransformerId)
    except KeyError:
        return make_response(
            f"Image transformer with given ID does not exist: {imageTransformerId}", HTTPStatus.NOT_FOUND
        )

    return make_response(
        {
            "id": image_transformer.identifier,
            "description": image_transformer.description,
            "active": image_transformer.active,
            "configuration": image_transformer.configuration,
            "configurationSchema": image_transformer.configuration_schema,
            "position": position,
        },
        HTTPStatus.OK,
    )


@handle_display_controller_not_found_response
def patch(displayId: str, imageTransformerId: str, body: dict) -> Response:
    image_transformers = RemoteThreadImageTransformerSequence(displayId)
    try:
        # Both should be in try block as it's possible for it to be removed mid-operation due to the lack of lock
        image_transformer = image_transformers.get_by_id(imageTransformerId)
        if image_transformer is None:
            raise KeyError(imageTransformerId)
        position = image_transformers.get_position(imageTransformerId)
    except KeyError:
        return make_response(
            f"Image transformer with given ID does not exist: {imageTransformerId}", HTTPStatus.NOT_FOUND
        )

    # The body's shape and types are checked against the OpenAPI specification before this is called.
    changed = False
    configuration = body.get("configuration")
    if configuration:
        try:
            # Change only the settings given, whether or not the transformer itself treats changes as partial.
            image_transformer.modify_configuration({**image_transformer.configuration, **configuration})
        except InvalidConfigurationError as e:
            return make_response(str(e), HTTPStatus.BAD_REQUEST)
        changed = True

    active = body.get("active")
    if active is not None and active != image_transformer.active:
        image_transformer.active = active
        changed = True

    modified_position = body.get("position")
    if modified_position is not None and modified_position != position:
        try:
            image_transformers.set_position(image_transformer.identifier, modified_position)
        except InvalidPositionError:
            return make_response(f"Invalid position: {modified_position}", HTTPStatus.BAD_REQUEST)
        changed = True

    if changed:
        # Show the effect of the change (e.g. a new rotation angle, or turning a transformer off) on the image displayed
        RemoteThreadDisplayController(displayId).redraw()

    return make_response("Configuration updated", HTTPStatus.OK)


# TODO: support for deleting transformer?
