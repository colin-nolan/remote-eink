from http import HTTPStatus

from flask import make_response

from remote_eink.api.display._common import (
    RemoteThreadImageStore,
    handle_display_controller_not_found_response,
)


@handle_display_controller_not_found_response
def search(imageId: str, displayId: str):
    image = RemoteThreadImageStore(displayId).get(image_id=imageId)
    if image is None:
        return make_response(f"Image not found: {imageId}", HTTPStatus.NOT_FOUND)
    return image.metadata, HTTPStatus.OK


@handle_display_controller_not_found_response
def put(imageId: str, displayId: str, body: dict):
    # The rotation is checked to be a number against the OpenAPI specification before this is called.
    # Updated in place, so the image keeps its data and its position in the store
    if not RemoteThreadImageStore(displayId).update_metadata(imageId, body):
        return make_response(f"Cannot put metadata as image does not exist: {imageId}", HTTPStatus.NOT_FOUND)
    return body, HTTPStatus.OK
