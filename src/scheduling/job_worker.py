"""One bounded Cloud Run execution, without global restart recovery."""
from time import monotonic

from .config import load_config
from .report_service import ReportService
from .repository import create_repository
from .runner import RunExecutor


def drain(repo, *, soft_budget_sec=180, max_runs_per_job=10, grace_seconds=60,
          worker_target=None, concurrency=2):
    deadline = monotonic() + soft_budget_sec
    repo.reclaim_stale_running_runs(grace_seconds)
    executor = RunExecutor(repo, worker_target=worker_target, heartbeat=True)
    publish = ReportService(repo).ensure_report_for_run
    count = 0
    while count < max_runs_per_job and monotonic() < deadline:
        claimed = repo.claim_next_queued_run(concurrency=concurrency, consume_dispatch=count == 0)
        if not claimed:
            break
        executor._execute_claimed_run(repo, publish, *claimed)
        count += 1
    return count


def main():
    cfg = load_config()
    repo = create_repository(None if cfg.database_url else cfg.data_dir / "scheduling.sqlite3",
                             database_url=cfg.database_url, database_url_direct=cfg.database_url_direct)
    try:
        drain(repo, soft_budget_sec=cfg.job_soft_budget_sec, grace_seconds=cfg.run_lease_grace_sec,
              concurrency=cfg.cloud_run_max_concurrent_jobs)
    finally:
        if hasattr(repo, "close"):
            repo.close()


if __name__ == "__main__":
    main()
