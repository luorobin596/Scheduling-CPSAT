import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn


@pytest.fixture(scope="session")
def live_url(tmp_path_factory):
    from scheduling.api import create_app

    app = create_app(tmp_path_factory.mktemp("local") / "clinic.db")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = monotonic() + 10
            while not server.started:
                if monotonic() > deadline or not thread.is_alive():
                    raise RuntimeError("Local API did not start")
                sleep(0.01)
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


@pytest.fixture
def page():
    from playwright.sync_api import sync_playwright

    with sync_playwright() as driver:
        browser = driver.chromium.launch(channel="chrome")
        try:
            yield browser.new_page()
        finally:
            browser.close()
