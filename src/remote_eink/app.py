import asyncio
import os
from collections.abc import Collection
from threading import Thread
from typing import Any, cast
from uuid import uuid4

import connexion
from a2wsgi import ASGIMiddleware
from a2wsgi.asgi_typing import ASGIApp
from flask import Flask, current_app
from flask_cors import CORS

from remote_eink.app_data import AppData, apps_data
from remote_eink.controllers.base import DisplayController
from remote_eink.resolver import CustomRestResolver

OPEN_API_LOCATION = os.path.join(os.path.dirname(os.path.realpath(__file__)), "openapi.yml")

APP_ID_PROPERTY = "APP_ID"


def create_app(display_controllers: Collection[DisplayController]) -> Flask:
    """
    Creates the Flask app.
    :param display_controllers: display controllers that the created app should have
    :return: Flask app
    """
    app = connexion.App(__name__)
    # Turning off strict validation due to bug: https://github.com/zalando/connexion/issues/1020#issuecomment-574437207
    app.add_api(OPEN_API_LOCATION, resolver=CustomRestResolver("remote_eink.api"), strict_validation=False)
    # Connexion 3 routes and validates requests in its ASGI middleware.
    # Adapt the full stack for Flask test clients and the Cheroot WSGI server.
    loop = asyncio.new_event_loop()
    loop_thread = Thread(target=loop.run_forever, name="remote-eink-asgi", daemon=True)
    loop_thread.start()
    app.app.extensions["remote_eink_asgi"] = (loop, loop_thread)
    app.app.wsgi_app = cast(Any, ASGIMiddleware(cast(ASGIApp, app), loop=loop))
    CORS(app.app)

    identifier = str(uuid4())
    with app.app.app_context():
        app.app.config[APP_ID_PROPERTY] = identifier

    apps_data[identifier] = AppData(display_controllers)

    return app.app


def get_app_data(app: Flask | None = None) -> AppData:
    """
    Gets the app data for the given Flask app.
    :param app: Flask app to get data for (defaults to current app)
    :return: app data
    """
    app = app if app is not None else current_app
    with app.app_context():
        return apps_data[app.config[APP_ID_PROPERTY]]


def destroy_app(app: Flask | None = None):
    """
    Destroys the given flask app
    :param app: Flask app to destroy (defaults to current app)
    """
    app = app if app is not None else current_app
    data = get_app_data(app)
    data.destroy()
    loop, loop_thread = app.extensions.pop("remote_eink_asgi")
    try:
        asyncio.run_coroutine_threadsafe(_cancel_pending_requests(), loop).result(timeout=15)
    finally:
        loop.call_soon_threadsafe(loop.stop)
        loop_thread.join(timeout=15)
        loop.close()
        apps_data.pop(app.config[APP_ID_PROPERTY])


async def _cancel_pending_requests():
    """Finish outstanding middleware tasks before closing the application's loop."""
    tasks = asyncio.all_tasks() - {asyncio.current_task()}
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    await asyncio.get_running_loop().shutdown_asyncgens()
