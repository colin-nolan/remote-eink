from http import HTTPStatus

from remote_eink.api.display._common import (
    _display_id_handler,
    handle_display_controller_not_found_response,
    to_target_process,
)
from remote_eink.controllers.base import DisplayController
from remote_eink.controllers.cycling import AutoCyclingDisplayController


@handle_display_controller_not_found_response
@to_target_process
@_display_id_handler
def search(*, display_controller: DisplayController):
    if not isinstance(display_controller, AutoCyclingDisplayController):
        return {"detail": "This display does not support automatic cycling."}, HTTPStatus.CONFLICT
    return display_controller.cycle_image_after_seconds, HTTPStatus.OK


@handle_display_controller_not_found_response
@to_target_process
@_display_id_handler
def put(body: int, *, display_controller: DisplayController):
    if not isinstance(display_controller, AutoCyclingDisplayController):
        return {"detail": "This display does not support automatic cycling."}, HTTPStatus.CONFLICT
    try:
        display_controller.cycle_image_after_seconds = body
    except ValueError as error:
        return {"detail": str(error)}, HTTPStatus.BAD_REQUEST
    return display_controller.cycle_image_after_seconds, HTTPStatus.OK
