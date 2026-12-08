from http import HTTPStatus
from tempfile import TemporaryDirectory
from typing import override

from remote_eink.drivers.base import ListenableDisplayDriver
from remote_eink.transformers.base import ImageTransformer
from remote_eink.transformers.caching import CachingImageTransformer
from remote_eink.transformers.contrast import ContrastImageTransformer
from remote_eink.transformers.simple import SimpleImageTransformer
from test._common import AppTestBase, create_image

try:
    from remote_eink.transformers.rotate import RotateConfigurationParameter, RotateImageTransformer

    IMAGE_TOOLS_INSTALLED = True
except ImportError:
    IMAGE_TOOLS_INSTALLED = False


class TestImageTransformer(AppTestBase):
    """
    Tests for the `/display/{displayId}/image-transformer` endpoint.
    """

    @property
    def image_transformer(self) -> ImageTransformer:
        return self.image_transformers[0]

    @override
    def setUp(self):
        self.image_transformers = []
        for i in range(3):
            image_transformer = SimpleImageTransformer(configuration={"test": i}, description=f"example-{i}")
            self.image_transformers.append(image_transformer)
        self.create_display_controller(image_transformers=self.image_transformers)

    def test_list(self):
        result = self.client.get(f"/display/{self.display_controller.identifier}/image-transformer")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertCountEqual(
            ({"id": transformer.identifier} for transformer in self.display_controller.image_transformers), result.json
        )

    def test_list_and_get_caching_transformer(self):
        # Transformers are sent between processes, so must not hold anything that cannot be pickled.
        cache_directory = TemporaryDirectory()
        self.addCleanup(cache_directory.cleanup)
        wrapped = SimpleImageTransformer(configuration={"test": 1}, description="cached", identifier="cached")
        display_controller = self.create_display_controller(
            image_transformers=[CachingImageTransformer(wrapped, cache_directory.name, max_bytes=1000)]
        )

        result = self.client.get(f"/display/{display_controller.identifier}/image-transformer")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual([{"id": "cached"}], result.json)

        result = self.client.get(f"/display/{display_controller.identifier}/image-transformer/cached")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual("cached", result.json["description"])
        self.assertEqual({"test": 1}, result.json["configuration"])

    def test_list_when_display_does_not_exist(self):
        result = self.client.get("/display/does-not-exist/image")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_get(self):
        for position, image_transformer in enumerate(self.display_controller.image_transformers):
            result = self.client.get(
                f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer.identifier}"
            )
            self.assertEqual(HTTPStatus.OK, result.status_code)
            self.assertEqual(image_transformer.identifier, result.json["id"])
            self.assertEqual(image_transformer.description, result.json["description"])
            self.assertEqual(image_transformer.active, result.json["active"])
            self.assertEqual(position, result.json["position"])
            self.assertEqual(image_transformer.configuration, result.json["configuration"])

    def test_get_when_display_does_not_exist(self):
        result = self.client.get("/display/does-not-exist/image-transformer/1")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_get_when_image_transformer_does_not_exist(self):
        result = self.client.get(f"/display/{self.display_controller.identifier}/image-transformer/does-not-exist")
        self.assertEqual(HTTPStatus.NOT_FOUND, result.status_code)

    def test_patch(self):
        image_transformer = RotateImageTransformer(angle=0.0, expand=False, fill_color="green")
        self.display_controller.image_transformers.add(image_transformer)
        assert image_transformer in self.display_controller.image_transformers

        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer.identifier}",
            json={
                "configuration": {
                    RotateConfigurationParameter.ANGLE.value: 90.0,
                    RotateConfigurationParameter.EXPAND.value: True,
                    RotateConfigurationParameter.FILL_COLOR.value: "silver",
                }
            },
        )

        self.assertEqual(HTTPStatus.OK, result.status_code)
        image_transformer = self.display_controller.image_transformers.get_by_id(image_transformer.identifier)
        self.assertEqual(90.0, image_transformer.angle)
        self.assertEqual(True, image_transformer.expand)
        self.assertEqual("silver", image_transformer.fill_color)

    def _record_draws(self) -> list:
        draws = []
        self.display_controller.driver.event_listeners.add_listener(draws.append, ListenableDisplayDriver.Event.DISPLAY)
        return draws

    def _patch_rotation(self, image_transformer, angle):
        return self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer.identifier}",
            json={"configuration": {RotateConfigurationParameter.ANGLE.value: angle}},
        )

    def test_patch_redraws_displayed_image(self):
        image_transformer = RotateImageTransformer(angle=0.0)
        self.display_controller.image_transformers.add(image_transformer)
        image = create_image()
        self.display_controller.image_store.add(image)
        self.display_controller.display(image.identifier)
        draws = self._record_draws()

        result = self._patch_rotation(image_transformer, 90.0)

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(1, len(draws))
        self.assertEqual(image.identifier, draws[0].identifier)
        # The device itself must have been sent the new image (not only the display event raised)
        device = self.display_controller.driver._display_driver
        self.assertEqual(2, device.operations.count("display"))
        self.assertEqual(image.identifier, self.display_controller.current_image.identifier)

    def _patch(self, image_transformer, body):
        return self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer.identifier}",
            json=body,
        )

    def test_patch_changes_only_configuration_given(self):
        # The simple transformer replaces its whole configuration when modified: the API must merge.
        image_transformer = SimpleImageTransformer(configuration={"a": 1, "b": 2}, identifier="simple")
        self.display_controller.image_transformers.add(image_transformer)

        result = self._patch(image_transformer, {"configuration": {"b": 3, "c": 4}})

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual({"a": 1, "b": 3, "c": 4}, image_transformer.configuration)

    def test_patch_empty_configuration_changes_nothing(self):
        image_transformer = SimpleImageTransformer(configuration={"a": 1}, identifier="simple")
        self.display_controller.image_transformers.add(image_transformer)

        result = self._patch(image_transformer, {"configuration": {}})

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual({"a": 1}, image_transformer.configuration)

    def test_patch_rejects_configuration_that_is_not_an_object(self):
        image_transformer = SimpleImageTransformer(configuration={"a": 1}, identifier="simple")
        self.display_controller.image_transformers.add(image_transformer)
        for configuration in ([1], "a", 1):
            with self.subTest(configuration=configuration):
                result = self._patch(image_transformer, {"configuration": configuration})
                self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
                self.assertEqual({"a": 1}, image_transformer.configuration)

    def test_get_configuration_schema(self):
        contrast = ContrastImageTransformer()
        self.display_controller.image_transformers.add(contrast)
        url = f"/display/{self.display_controller.identifier}/image-transformer"

        result = self.client.get(f"{url}/contrast")
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(contrast.configuration_schema, result.json["configurationSchema"])
        self.assertEqual(1, result.json["configurationSchema"]["properties"]["strength"]["maximum"])

        result = self.client.get(f"{url}/{self.image_transformer.identifier}")
        self.assertEqual({}, result.json["configurationSchema"])

    def test_patch_rejection_explains_once(self):
        contrast = ContrastImageTransformer()
        self.display_controller.image_transformers.add(contrast)

        result = self._patch(contrast, {"configuration": {"strength": 5.5}})

        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
        message = result.get_data(as_text=True)
        self.assertTrue(message.startswith("Invalid configuration (strength must be from 0 to 1)"), message)
        self.assertEqual(1, message.count("Invalid configuration"))

    def test_configuration_schema_cannot_be_set(self):
        result = self._patch(self.image_transformer, {"configurationSchema": {}})
        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)

    def test_put_is_not_supported(self):
        result = self.client.put(
            f"/display/{self.display_controller.identifier}/image-transformer/{self.image_transformer.identifier}",
            json={"active": False},
        )
        self.assertEqual(HTTPStatus.METHOD_NOT_ALLOWED, result.status_code)
        self.assertTrue(self.image_transformer.active)

    def test_patch_active(self):
        image_transformer = RotateImageTransformer(angle=90.0)
        self.display_controller.image_transformers.add(image_transformer)
        image = create_image()
        self.display_controller.image_store.add(image)
        self.display_controller.display(image.identifier)
        draws = self._record_draws()

        result = self._patch(image_transformer, {"active": False})
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertFalse(image_transformer.active)
        self.assertEqual(1, len(draws))
        get = self.client.get(
            f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer.identifier}"
        )
        self.assertFalse(get.json["active"])

        result = self._patch(image_transformer, {"active": True})
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertTrue(image_transformer.active)
        self.assertEqual(2, len(draws))

    def test_patch_unchanged_active_does_not_draw(self):
        image_transformer = RotateImageTransformer(angle=90.0)
        self.display_controller.image_transformers.add(image_transformer)
        image = create_image()
        self.display_controller.image_store.add(image)
        self.display_controller.display(image.identifier)
        draws = self._record_draws()

        result = self._patch(image_transformer, {"active": True})

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual([], draws)

    def test_patch_invalid_active_changes_nothing(self):
        image_transformer = RotateImageTransformer(angle=0.0)
        self.display_controller.image_transformers.add(image_transformer)
        for value in ("false", 0, 1, [], {}):
            with self.subTest(active=value):
                result = self._patch(
                    image_transformer,
                    {"active": value, "configuration": {RotateConfigurationParameter.ANGLE.value: 90}},
                )
                self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
                self.assertTrue(image_transformer.active)
                self.assertEqual(0.0, image_transformer.angle)

    def test_patch_active_with_invalid_configuration_changes_nothing(self):
        image_transformer = RotateImageTransformer(angle=0.0)
        self.display_controller.image_transformers.add(image_transformer)

        result = self._patch(image_transformer, {"active": False, "configuration": {"unknown": 1}})

        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
        self.assertTrue(image_transformer.active)

    def test_patch_when_nothing_displayed_does_not_draw(self):
        image_transformer = RotateImageTransformer(angle=0.0)
        self.display_controller.image_transformers.add(image_transformer)
        draws = self._record_draws()

        result = self._patch_rotation(image_transformer, 90.0)

        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual([], draws)
        self.assertIsNone(self.display_controller.current_image)

    def test_patch_invalid_configuration_does_not_redraw(self):
        image_transformer = RotateImageTransformer(angle=0.0)
        self.display_controller.image_transformers.add(image_transformer)
        image = create_image()
        self.display_controller.image_store.add(image)
        self.display_controller.display(image.identifier)
        draws = self._record_draws()

        result = self._patch_rotation(image_transformer, "not-a-number")

        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
        self.assertEqual([], draws)

    def test_patch_with_invalid_parameter(self):
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{self.image_transformer.identifier}",
            json={"invalid-config-property": True},
        )
        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)

    def test_patch_with_invalid_configuration_parameters(self):
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{self.image_transformer.identifier}",
            json={"configuration": {"invalid-config-property": True}},
        )
        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)

    def test_patch_with_mix_valid_invalid_configuration_parameters(self):
        image_transformer = self.image_transformers[0]
        image_transformer._configuration = {}
        assert image_transformer.configuration == {}
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer.identifier}",
            json={"configuration": {"invalid-config-property": True, "valid": False}},
        )
        self.assertEqual({}, image_transformer.configuration)
        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)

    def test_patch_position_change(self):
        first = self.display_controller.image_transformers[0]
        assert self.display_controller.image_transformers.get_position(first) == 0
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{first.identifier}", json={"position": 2}
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(2, self.display_controller.image_transformers.get_position(first))

    def test_patch_position_no_change(self):
        first = self.display_controller.image_transformers[0]
        assert self.display_controller.image_transformers.get_position(first) == 0
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{first.identifier}", json={"position": 0}
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(0, self.display_controller.image_transformers.get_position(first))

    def test_patch_position_beyond_end(self):
        image_transformer_id = self.display_controller.image_transformers[1].identifier
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/{image_transformer_id}",
            json={"position": len(self.display_controller.image_transformers) + 10},
        )
        self.assertEqual(HTTPStatus.OK, result.status_code)
        self.assertEqual(
            len(self.display_controller.image_transformers) - 1,
            self.display_controller.image_transformers.get_position(image_transformer_id),
        )

    def test_patch_position_before_start(self):
        result = self.client.patch(
            f"/display/{self.display_controller.identifier}/image-transformer/"
            f"{self.display_controller.image_transformers[1].identifier}",
            json={"position": -1},
        )
        self.assertEqual(HTTPStatus.BAD_REQUEST, result.status_code)
