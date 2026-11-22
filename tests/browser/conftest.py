from pathlib import Path
import socket
from threading import Thread
from time import monotonic, sleep

import pytest
import uvicorn


def _ensure_fresh_dist():
    root = Path(__file__).resolve().parents[2]
    dist_index = root / "web/dist/index.html"
    if not dist_index.exists():
        raise RuntimeError("web/dist/index.html is missing; run 'npm --prefix web run build' first")
    dist_mtime = dist_index.stat().st_mtime
    sources = [root / "web/index.html", *(root / "web/src").rglob("*")]
    newest = max((p.stat().st_mtime for p in sources if p.is_file()), default=0)
    if newest > dist_mtime + 1:
        raise RuntimeError("web/dist is older than web/src; run 'npm --prefix web run build' before browser tests")


@pytest.fixture(scope="session")
def live_url(tmp_path_factory):
    _ensure_fresh_dist()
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
