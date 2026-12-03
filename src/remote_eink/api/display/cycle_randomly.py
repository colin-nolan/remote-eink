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
    return display_controller.cycle_images_randomly, HTTPStatus.OK


@handle_display_controller_not_found_response
@to_target_process
@_display_id_handler
def put(body: bool, *, display_controller: DisplayController):
    if not isinstance(display_controller, AutoCyclingDisplayController):
        return {"detail": "This display does not support automatic cycling."}, HTTPStatus.CONFLICT
    display_controller.cycle_images_randomly = body
    return display_controller.cycle_images_randomly, HTTPStatus.OK
