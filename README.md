![Tests](https://github.com/colin-nolan/remote-eink/actions/workflows/main.yml/badge.svg)
[![Code Coverage](https://codecov.io/gh/colin-nolan/remote-eink/branch/master/graph/badge.svg)](https://codecov.io/gh/colin-nolan/remote-eink)

# Remote eInk
_A server that can be used to remotely control a display, such as eink screen._

Requires Python 3.14-3.15.

## API token

Pass `api_token` to `create_app` to require it on every API request, as an `Authorization: Bearer API_TOKEN` header. Requests without it, or with a different token, get `401`. The OpenAPI specification and Swagger UI stay open. Without a token, the API accepts every request.

A token is made of letters, digits and `-._~+/`, optionally followed by `=`, such as one made with `openssl rand -base64 32`. The token is sent in the clear over HTTP: use HTTPS (e.g. a reverse proxy) where the network is not trusted.

```sh
curl http://localhost:8080/display -H "Authorization: Bearer $API_TOKEN"
```

## Controller configuration

Every display's controller has a configuration that is read with `GET /display/DISPLAY_ID/controller/configuration` and changed with `PATCH` to the same URL. The settings depend on the type of controller; a controller without settings has an empty configuration (`{}`) and rejects any setting.

`PATCH` takes a JSON object of the settings to change, and returns the full configuration. Omitted settings are preserved, `{}` changes nothing, and the update is all-or-nothing: if any setting is invalid or unsupported, the response is `400` and none are changed.

For displays using `AutoCyclingDisplayController`, the settings are:

| Setting | Value |
| --- | --- |
| `cycle_images` | `true` to enable cycling, `false` to disable it |
| `cycle_images_randomly` | `true` for random order, `false` for sequential order |
| `cycle_image_after_seconds` | Positive number of seconds between images |

For example, change only the cycle time:

```sh
curl -X PATCH http://localhost:8080/display/DISPLAY_ID/controller/configuration \
  -H 'Content-Type: application/json' \
  -d '{"cycle_image_after_seconds": 120}'
```

Changing the interval restarts the countdown if cycling is enabled; changing random order preserves it. Updating either value while cycling is disabled keeps it disabled. Settings are kept in memory by default. Supply a configuration store to persist them across server restarts.

`SleepyDisplayController`, which puts the display device to sleep when idle, adds a setting to those of the controller it wraps:

| Setting | Value |
| --- | --- |
| `sleep_after_seconds` | Positive number of seconds after the last change to the display, or the device being woken, to put it to sleep |

A change counts from that last activity: shortening the time below how long the device has been idle puts it to sleep straight away. Pass a `configuration_store` to `SleepyDisplayController` to keep the setting across server restarts.

To support settings in another controller, override `configuration` and `modify_configuration` on `DisplayController`.

## Configuration storage

`ConfigurationStore` is a separate key/value store for display settings. It has `InMemoryConfigurationStore` and `TinyDbConfigurationStore` implementations. Pass the same store to a display's controller and rotation transformer:

```python
from remote_eink.controllers.cycling import AutoCyclingDisplayController
from remote_eink.storage.configuration import TinyDbConfigurationStore
from remote_eink.transformers.rotate import ImageRotationAwareRotateImageTransformer

settings = TinyDbConfigurationStore("configuration.json", namespace="my-frame")
rotation = ImageRotationAwareRotateImageTransformer(configuration_store=settings)
controller = AutoCyclingDisplayController(
    driver,
    image_store,
    image_transformers=(rotation,),
    configuration_store=settings,
    cycle_image_after_seconds=600,
    cycle_images=True,
)
```

Saved values take precedence over constructor defaults. Changes to cycle time, random order, cycling enabled, rotation angle, expansion, fill color, and transformer activation are saved through their existing properties and APIs. Each display should use its own store or TinyDB namespace. Transformers within a display use their identifiers to separate their settings.

Use `controller.stop()` during shutdown to stop scheduling while preserving the saved cycling preference. Set `controller.cycle_images = False` to save a disabled preference. Saved enabled cycling resumes when the controller is recreated. The image manifest and image rotation metadata remain in image storage.

## Legal
[AGPL v3.0](LICENSE). Copyright 2020, 2021, 2022, 2026 Colin Nolan.

This work is in no way related to the company that I work for.
