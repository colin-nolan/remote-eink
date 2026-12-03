from http import HTTPStatus

from remote_eink.api.display._common import (
    _display_id_handler,
    handle_display_controller_not_found_response,
    to_target_process,
)
from remote_eink.controllers.base import DisplayController
from remote_eink.controllers.cycling import AutoCyclingDisplayController


def _settings(controller: DisplayController) -> dict:
    if not isinstance(controller, AutoCyclingDisplayController):
        return {"cyclingSupported": False}
    return {
        "cyclingSupported": True,
        "cycleType": "manual"
        if not controller.cycle_images
        else ("random" if controller.cycle_images_randomly else "sequential"),
        "cycleAfterSeconds": controller.cycle_image_after_seconds,
    }


@handle_display_controller_not_found_response
@to_target_process
@_display_id_handler
def search(*, display_controller: DisplayController):
    return _settings(display_controller), HTTPStatus.OK


@handle_display_controller_not_found_response
@to_target_process
@_display_id_handler
def put(body: dict, *, display_controller: DisplayController):
    if not isinstance(display_controller, AutoCyclingDisplayController):
        return {"detail": "This display does not support automatic cycling."}, HTTPStatus.CONFLICT
    display_controller.configure_cycling(body["cycleType"], body["cycleAfterSeconds"])
    return _settings(display_controller), HTTPStatus.OK
