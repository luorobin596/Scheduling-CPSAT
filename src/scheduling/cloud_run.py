"""Cloud Run REST clients. No service account key files or cloud SDK."""
import logging
from typing import Protocol
import httpx

METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/"


def metadata(path, **params):
    response = httpx.get(METADATA + path, headers={"Metadata-Flavor": "Google"},
                         params=params, timeout=3, trust_env=False)
    response.raise_for_status()
    return response


class JobDispatcher(Protocol):
    def dispatch_solver_job(self) -> bool: ...


class FakeJobDispatcher:
    def __init__(self, success=True):
        self.calls = 0
        self.success = success

    def dispatch_solver_job(self):
        self.calls += 1
        return self.success


class CloudRunJobDispatcher:
    def __init__(self, cfg):
        self.url = (f"https://run.googleapis.com/v2/projects/{cfg.cloud_run_project}"
                    f"/locations/{cfg.cloud_run_region}/jobs/{cfg.cloud_run_solver_job}:run")

    def dispatch_solver_job(self):
        token = metadata("token").json()["access_token"]
        return httpx.post(self.url, headers={"Authorization": f"Bearer {token}"},
                          json={}, timeout=5).is_success


def dispatch_pending(repo, jobs: JobDispatcher, limit, *, repair=False):
    """Reserve in a short transaction. Never hold the database lock during HTTP."""
    if not repo.reserve_dispatch(limit, repair):
        return
    try:
        if jobs.dispatch_solver_job():
            return
    except Exception:
        logging.getLogger(__name__).warning("Cloud Run dispatch failed")
    repo.release_dispatch()
    raise RuntimeError("Cloud Run dispatch failed")


def forward_guest(url, payload, request_key):
    token = metadata("identity", audience=url).text
    response = httpx.post(url + "/_internal/guest-solve", json=payload, timeout=75,
                          headers={"Authorization": f"Bearer {token}", "Idempotency-Key": request_key})
    response.raise_for_status()
    return response.json()
