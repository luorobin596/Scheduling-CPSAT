import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

import pytest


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


def _reserve_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def live_url(tmp_path_factory):
    _ensure_fresh_dist()
    root = Path(__file__).resolve().parents[2]
    data_dir = tmp_path_factory.mktemp("local")
    port = _reserve_port()
    url = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        "SCHEDULING_DATA_DIR": str(data_dir),
    }
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "scheduling.api:app",
            "--app-dir",
            str(root / "src"),
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--timeout-keep-alive",
            "65",
            "--log-level",
            "error",
        ],
        cwd=str(root),
        env=env,
    )
    try:
        deadline = monotonic() + 15
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"Local API exited prematurely with code {proc.returncode}")
            try:
                with urlopen(f"{url}/api/configuration?month=2026-11", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except (URLError, OSError):
                pass
            if monotonic() > deadline:
                raise RuntimeError("Local API did not start in time")
            sleep(0.05)
        yield url
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    launch_args = {
        **browser_type_launch_args,
        "args": [
            *browser_type_launch_args.get("args", []),
            "--disable-dev-shm-usage",
            "--disable-gpu",
        ],
    }
    if sys.platform == "linux":
        launch_args["chromium_sandbox"] = False
    return launch_args


@pytest.fixture(scope="session")
def _shared_browser_context(browser, browser_context_args):
    ctx = browser.new_context(**browser_context_args)
    try:
        yield ctx
    finally:
        ctx.close()


@pytest.fixture
def context(_shared_browser_context):
    try:
        yield _shared_browser_context
    finally:
        _shared_browser_context.unroute_all()
        _shared_browser_context.clear_cookies()
        for pg in list(_shared_browser_context.pages):
            pg.close()


@pytest.fixture
def page(context):
    pg = context.new_page()
    try:
        yield pg
    finally:
        if not pg.is_closed():
            pg.close()
