from http import HTTPStatus
from io import BytesIO

from flask import Response, make_response, request, send_file

from remote_eink.api.display._common import (
    CONTENT_TYPE_HEADER,
    ImageTypeToMimeTypes,
    RemoteThreadImageStore,
    handle_display_controller_not_found_response,
)
from remote_eink.api.display.image._common import put_image
from remote_eink.transformers.resize import resize_for_viewing


@handle_display_controller_not_found_response
def search(imageId: str, displayId: str, maxEdge: int | None = None) -> Response:
    image = RemoteThreadImageStore(displayId).get(image_id=imageId)
    if image is None:
        return make_response(f"Image not found: {imageId}", HTTPStatus.NOT_FOUND)
    if maxEdge is not None:
        image = resize_for_viewing(image, maxEdge)

    return send_file(BytesIO(image.data), ImageTypeToMimeTypes[image.type][0])


@handle_display_controller_not_found_response
def put(imageId: str, displayId: str, body: bytes) -> Response:
    image = RemoteThreadImageStore(displayId).get(image_id=imageId)
    if image is None:
        return make_response(f"Image not found: {imageId}", HTTPStatus.NOT_FOUND)

    content_type = request.headers.get(CONTENT_TYPE_HEADER)
    return put_image(
        image_id=imageId,
        display_id=displayId,
        content_type=content_type,
        data=body,
        metadata=image.metadata,
        overwrite=True,
    )
