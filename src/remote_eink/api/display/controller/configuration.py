from http import HTTPStatus

from flask import Response, make_response

from remote_eink.api.display._common import (
    RemoteThreadDisplayController,
    handle_display_controller_not_found_response,
)
from remote_eink.transformers.base import InvalidConfigurationError


@handle_display_controller_not_found_response
def search(displayId: str):
    return RemoteThreadDisplayController(displayId).configuration, HTTPStatus.OK


@handle_display_controller_not_found_response
def patch(displayId: str, body: dict) -> Response:
    display_controller = RemoteThreadDisplayController(displayId)
    try:
        display_controller.modify_configuration(body)
    except InvalidConfigurationError as e:
        return make_response({"detail": str(e)}, HTTPStatus.BAD_REQUEST)
    return make_response(display_controller.configuration, HTTPStatus.OK)
