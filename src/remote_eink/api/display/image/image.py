import json
from http import HTTPStatus
from io import BytesIO
from uuid import uuid4

from flask import Response, make_response, request
from requests_toolbelt import MultipartEncoder
from werkzeug.datastructures import FileStorage

from remote_eink.api.display._common import (
    CONTENT_TYPE_HEADER,
    ImageTypeToMimeTypes,
    RemoteThreadImageStore,
    handle_display_controller_not_found_response,
    image_reference,
)
from remote_eink.api.display.image._common import (
    put_image,
)


@handle_display_controller_not_found_response
def search(displayId: str):
    images = RemoteThreadImageStore(displayId).list()
    return [image_reference(image) for image in images], HTTPStatus.OK


@handle_display_controller_not_found_response
def get(imageId: str, displayId: str) -> Response:
    image = RemoteThreadImageStore(displayId).get(image_id=imageId)
    if not image:
        return make_response(f"Image not found: {imageId}", HTTPStatus.NOT_FOUND)

    multipart_content = MultipartEncoder(
        fields={
            "metadata": (None, json.dumps(image.metadata), "application/json"),
            "data": (None, BytesIO(image.data), ImageTypeToMimeTypes[image.type][0]),
        }
    )

    return Response(multipart_content.to_string(), mimetype=multipart_content.content_type)


def put(
    imageId: str, displayId: str, body: dict, data: FileStorage | None = None, *, overwrite: bool = True
) -> Response:
    content_type = request.headers.get(CONTENT_TYPE_HEADER)

    if content_type is None or not content_type.startswith("multipart/form-data"):
        return make_response(
            f"Unsupported content type (expected 'multipart/form-data'): {CONTENT_TYPE_HEADER}",
            HTTPStatus.BAD_REQUEST,
        )
    if data is None:
        return make_response(
            "No data supplied",
            HTTPStatus.BAD_REQUEST,
        )

    return put_image(
        image_id=imageId,
        display_id=displayId,
        content_type=data.content_type,
        data=data.stream.read(),
        metadata=body["metadata"],
        overwrite=overwrite,
    )


def post(displayId: str, body: dict, data: FileStorage | None = None) -> Response:
    return put(str(uuid4()), displayId, body, data, overwrite=False)


@handle_display_controller_not_found_response
def delete(imageId: str, displayId: str) -> Response:
    deleted = RemoteThreadImageStore(displayId).remove(image_id=imageId)
    if not deleted:
        return make_response(f"Image not found: {imageId}", HTTPStatus.NOT_FOUND)
    return make_response(f"Deleted: {imageId}", HTTPStatus.OK)
