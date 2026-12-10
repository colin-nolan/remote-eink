from collections.abc import Iterable
from http import HTTPStatus

from remote_eink import app_data
from remote_eink.api.display._common import (
    RemoteThreadDisplayController,
    handle_display_controller_not_found_response,
    image_reference,
    to_target_process,
)


def search():
    return [{"id": identifier} for identifier in _get_display_controller_ids()], HTTPStatus.OK


@handle_display_controller_not_found_response
def get(displayId: str):
    display_controller = RemoteThreadDisplayController(displayId)
    current_image = display_controller.current_image
    driver = display_controller.driver
    return {
        "id": display_controller.identifier,
        "type": display_controller.friendly_type_name,
        "storageType": display_controller.image_store.friendly_type_name,
        "currentImage": image_reference(current_image) if current_image is not None else None,
        "images": [image_reference(image) for image in display_controller.image_store.list()],
        "drawing": driver.drawing,
        "sleeping": driver.sleeping,
    }, HTTPStatus.OK


@to_target_process
def _get_display_controller_ids(app_id: str) -> Iterable[str]:
    """
    Gets iterable of controller IDs.
    :param app_id: injected from `to_target_process`
    :return: iterable of IDs
    """
    data = app_data.apps_data[app_id]
    return tuple(data.display_controllers.keys())
