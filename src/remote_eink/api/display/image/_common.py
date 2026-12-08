import io
import json
from collections.abc import Mapping
from http import HTTPStatus
from types import MappingProxyType

from flask import Response, current_app, make_response
from PIL import Image as PilImage
from PIL import UnidentifiedImageError

from remote_eink.api.display._common import (
    CONTENT_TYPE_HEADER,
    MimeTypeToImageType,
    _display_id_handler,
    handle_display_controller_not_found_response,
    to_target_process,
)
from remote_eink.app import MAX_PICTURE_EDGE_PROPERTY
from remote_eink.controllers.base import DisplayController
from remote_eink.images import FunctionBasedImage, Image
from remote_eink.storage.image.base import ImageAlreadyExistsError
from remote_eink.transformers.resize import limit_picture_size


@handle_display_controller_not_found_response
def put_image(
    image_id: str,
    display_id: str,
    content_type: str,
    data: bytes,
    metadata: Mapping = MappingProxyType({}),
    *,
    overwrite: bool,
) -> Response:
    if content_type is None:
        return make_response(f"{CONTENT_TYPE_HEADER} header is required", HTTPStatus.BAD_REQUEST)

    image_type = MimeTypeToImageType.get(content_type)
    if image_type is None:
        # TODO: try sniffing
        return make_response(
            f"Unsupported image format: {image_type} (based on content type: {content_type})",
            HTTPStatus.UNSUPPORTED_MEDIA_TYPE,
        )

    try:
        with PilImage.open(io.BytesIO(data)):
            pass
    except UnidentifiedImageError:
        return make_response("Invalid image file data", HTTPStatus.UNSUPPORTED_MEDIA_TYPE)

    # TODO: full metadata support
    image: Image = FunctionBasedImage(image_id, lambda: data, image_type, metadata=metadata)
    max_picture_edge = current_app.config.get(MAX_PICTURE_EDGE_PROPERTY)
    if max_picture_edge is not None:
        # Here, rather than in the display's thread, which shrinking a large picture would hold up.
        image = limit_picture_size(image, max_picture_edge)

    try:
        updated = _put_image(image=image, overwrite=overwrite, displayId=display_id)
    except ImageAlreadyExistsError:
        return make_response(f"Image with same ID already exists: {image_id}", HTTPStatus.CONFLICT)

    return Response(
        response=json.dumps({"id": image_id}),
        status=HTTPStatus.CREATED if not updated else HTTPStatus.OK,
        mimetype="application/json",
    )


# FIXME
@to_target_process
@_display_id_handler
def _put_image(display_controller: DisplayController, image: Image, overwrite: bool) -> bool:
    # FIXME: lock required!
    if not overwrite and display_controller.image_store.get(image.identifier) is not None:
        raise ImageAlreadyExistsError(image.identifier)
    updated = display_controller.image_store.remove(image.identifier)
    display_controller.image_store.add(image)
    return updated
