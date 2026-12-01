import unittest

from remote_eink.app import APP_ID_PROPERTY, create_app, destroy_app
from remote_eink.app_data import apps_data


class TestAppLifecycle(unittest.TestCase):
    def test_destroy_stops_middleware_loop(self):
        app = create_app([])
        loop, thread = app.extensions["remote_eink_asgi"]
        try:
            with app.test_client() as client:
                with client.get("/display") as response:
                    self.assertEqual(200, response.status_code)
                    self.assertEqual([], response.json)
        finally:
            destroy_app(app)
        self.assertFalse(thread.is_alive())
        self.assertTrue(loop.is_closed())
        self.assertNotIn(app.config[APP_ID_PROPERTY], apps_data)
