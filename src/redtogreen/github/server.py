"""Receives webhooks from GitHub and runs the worker next to them."""

import json
import logging
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import timedelta
from typing import Annotated

import docker
from fastapi import FastAPI, Header, HTTPException, Request
from githubkit.webhooks import verify
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_app_graph
from redtogreen.flow.model import connect
from redtogreen.flow.state import SAVED_TYPES
from redtogreen.github.app import App
from redtogreen.github.events import understand
from redtogreen.github.store import Store, connect_pool
from redtogreen.github.worker import Worker
from redtogreen.sandbox import DockerSandboxes
from redtogreen.settings import ServerSettings

log = logging.getLogger(__name__)

WAKE_AFTER = timedelta(minutes=5)

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def create_server(settings: ServerSettings) -> FastAPI:
    app = App(settings.github_app_id, settings.github_private_key.read_text())
    secret = settings.github_webhook_secret.get_secret_value()
    pool = connect_pool(settings.database_url.get_secret_value())
    store = Store(pool)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        store.set_up()
        serializer = JsonPlusSerializer(allowed_msgpack_modules=SAVED_TYPES)
        checkpoints = PostgresSaver(pool, serde=serializer)
        checkpoints.setup()
        worker = Worker(
            app=app,
            store=store,
            graph=build_app_graph(checkpoints),
            sandboxes=DockerSandboxes(docker.from_env()),
            model=connect(settings),
            prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
            caps=settings.caps,
            folder=settings.work_folder,
            small_model=settings.uses_small_model,
        )
        stop = threading.Event()
        threads = [
            threading.Thread(target=worker.run_until, args=(stop,), name="worker"),
            threading.Thread(
                target=catch_up_until, args=(stop, app, store, settings.catch_up_seconds)
            ),
        ]
        for thread in threads:
            thread.start()
        yield
        stop.set()
        for thread in threads:
            thread.join()
        pool.close()

    return build_routes(store, secret, lifespan)


def build_routes(store: Store, secret: str, lifespan: Lifespan | None = None) -> FastAPI:
    server = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    @server.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @server.post("/webhooks", status_code=202)
    async def receive(
        request: Request,
        x_github_event: Annotated[str, Header()],
        x_github_delivery: Annotated[str, Header()],
        x_hub_signature_256: Annotated[str, Header()] = "",
    ) -> dict[str, bool]:
        body = await request.body()
        if not verify(secret, body, x_hub_signature_256):
            raise HTTPException(401, "The signature is wrong or missing")
        wanted = understand(x_github_event, json.loads(body))
        return {"new": store.accept(x_github_delivery, wanted)}

    return server


def catch_up_until(stop: threading.Event, app: App, store: Store, seconds: float) -> None:
    """Fetch webhooks that didn't arrive, for example because the server was down."""
    while not stop.is_set():
        try:
            catch_up(app, store)
            store.wake_waiting(WAKE_AFTER)
        except Exception as error:
            log.warning("could not catch up on webhooks: %s", type(error).__name__)
        stop.wait(seconds)


def catch_up(app: App, store: Store) -> None:
    for number, unique_id in app.undelivered():
        if not store.knows(unique_id):
            store.accept(unique_id, understand(*app.delivery(number)))
