import unittest
from http import HTTPStatus
from typing import override

from remote_eink.app import create_app, destroy_app
from remote_eink.app_data import apps_data
from test._common import AppTestBase, _BufferedTestClient, create_dummy_display_controller, create_image
from test.api.display.image._common import create_image_upload_content

API_TOKEN = "Zm9vYmFy-._~+/=="
AUTHORIZATION = {"Authorization": f"Bearer {API_TOKEN}"}


class TestApiToken(AppTestBase):
    """
    Tests for the API token that requests must give when the app is created with one.
    """

    @override
    def create_app(self):
        self._display_controllers = []
        self._app = create_app(self._display_controllers, api_token=API_TOKEN)
        self._app.test_client_class = _BufferedTestClient
        return self._app

    def test_request_with_token(self):
        response = self.client.get("/display", headers=AUTHORIZATION)
        self.assertEqual(HTTPStatus.OK, response.status_code)
        self.assertEqual([{"id": self.display_controller.identifier}], response.json)

    def test_requests_with_token_reach_display_handlers(self):
        controller = self.create_display_controller(number_of_images=1)
        (image,) = controller.image_store.list()
        display = f"/display/{controller.identifier}"
        for path in (display, f"{display}/image/{image.identifier}/data?maxEdge=10", f"{display}/sleep"):
            with self.subTest(path=path):
                self.assertEqual(HTTPStatus.OK, self.client.get(path, headers=AUTHORIZATION).status_code)

    def test_upload_with_token(self):
        response = self.client.post(
            f"/display/{self.display_controller.identifier}/image",
            data=create_image_upload_content(create_image()),
            headers=AUTHORIZATION,
        )
        self.assertEqual(HTTPStatus.CREATED, response.status_code, response.get_data(as_text=True))
        self.assertIsNotNone(self.display_controller.image_store.get(response.json["id"]))

    def test_request_without_valid_token_is_rejected(self):
        for authorization in (None, "Bearer wrong", f"Bearer {API_TOKEN}x", f"Basic {API_TOKEN}", "Bearer"):
            with self.subTest(authorization=authorization):
                headers = {} if authorization is None else {"Authorization": authorization}
                response = self.client.get("/display", headers=headers)
                self.assertEqual(HTTPStatus.UNAUTHORIZED, response.status_code)
                self.assertEqual("Bearer", response.headers["WWW-Authenticate"])

    def test_rejected_request_changes_nothing(self):
        controller = self.create_display_controller(number_of_images=1)
        (image,) = controller.image_store.list()
        response = self.client.delete(f"/display/{controller.identifier}/image/{image.identifier}")
        self.assertEqual(HTTPStatus.UNAUTHORIZED, response.status_code)
        self.assertIsNotNone(controller.image_store.get(image.identifier))

    def test_specification_is_served_without_token(self):
        response = self.client.get("/openapi.json")
        self.assertEqual(HTTPStatus.OK, response.status_code)
        self.assertEqual([{"apiToken": []}], response.json["security"])


class TestWithoutApiToken(unittest.TestCase):
    def test_any_request_is_allowed(self):
        app = create_app([create_dummy_display_controller()])
        app.test_client_class = _BufferedTestClient
        try:
            for headers in ({}, {"Authorization": "Bearer wrong"}):
                with self.subTest(headers=headers):
                    self.assertEqual(HTTPStatus.OK, app.test_client().get("/display", headers=headers).status_code)
            self.assertNotIn("security", app.test_client().get("/openapi.json").json)
        finally:
            destroy_app(app)

    def test_invalid_token_is_refused(self):
        for api_token in ("", " token", "token ", "two words", "tökén", "a=b"):
            with self.subTest(api_token=api_token), self.assertRaises(ValueError):
                create_app([], api_token=api_token)

    def test_refused_token_leaves_nothing_running(self):
        apps = len(apps_data)
        with self.assertRaises(ValueError):
            create_app([], api_token="")
        self.assertEqual(apps, len(apps_data))
