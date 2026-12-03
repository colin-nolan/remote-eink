from http import HTTPStatus

from flask import make_response

from remote_eink.api.display._common import (
    RemoteThreadImageStore,
    handle_display_controller_not_found_response,
)
from remote_eink.transformers.rotate import ROTATION_METADATA_KEY


@handle_display_controller_not_found_response
def search(imageId: str, displayId: str):
    image = RemoteThreadImageStore(displayId).get(image_id=imageId)
    if image is None:
        return make_response(f"Image not found: {imageId}", HTTPStatus.NOT_FOUND)
    return image.metadata, HTTPStatus.OK


@handle_display_controller_not_found_response
def put(imageId: str, displayId: str, body: dict):
    rotation = body.get(ROTATION_METADATA_KEY)
    if rotation is not None and (isinstance(rotation, bool) or not isinstance(rotation, (int, float))):
        return make_response(f"Image {ROTATION_METADATA_KEY} must be a number", HTTPStatus.BAD_REQUEST)
    # Updated in place, so the image keeps its data and its position in the store
    if not RemoteThreadImageStore(displayId).update_metadata(imageId, body):
        return make_response(f"Cannot put metadata as image does not exist: {imageId}", HTTPStatus.NOT_FOUND)
    return body, HTTPStatus.OK
