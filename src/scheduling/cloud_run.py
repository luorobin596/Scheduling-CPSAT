"""Cloud Run REST clients. No service account key files or cloud SDK."""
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


def forward_guest(url, payload):
    token = metadata("identity", audience=url).text
    response = httpx.post(url + "/_internal/guest-solve", json=payload, timeout=75,
                          headers={"Authorization": f"Bearer {token}"})
    response.raise_for_status()
    return response.json()
