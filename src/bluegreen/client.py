"""Jobs client abstraction: real Databricks SDK client + in-memory fake.

The service layer only talks to the `JobsClient` protocol, so every
blue-green operation is unit-testable without a live workspace.
"""
from __future__ import annotations

import itertools
import logging
from typing import Protocol

log = logging.getLogger(__name__)


class JobsClient(Protocol):
    def get_job(self, job_id: int) -> dict | None: ...
    def find_job_by_name(self, name: str) -> dict | None: ...
    def create_or_update_job(self, name: str, definition: dict,
                             job_id: int | None = None) -> int: ...
    def trigger_run(self, job_id: int) -> int: ...
    def cancel_run(self, run_id: int) -> None: ...
    def active_runs(self, job_id: int) -> list[int]: ...
    def set_schedule_paused(self, job_id: int, paused: bool) -> None: ...
    def wait_run(self, run_id: int) -> str: ...  # "SUCCESS" | "FAILED" | ...


class DatabricksJobsClient:
    """Real client backed by the official databricks-sdk (lazy import)."""

    def __init__(self, host: str, token: str):
        if not host or not token:
            raise ValueError(
                "set DATABRICKS_HOST and DATABRICKS_TOKEN in the environment")
        from databricks.sdk import WorkspaceClient  # lazy: optional at import
        self._w = WorkspaceClient(host=host, token=token)

    def get_job(self, job_id: int) -> dict | None:
        try:
            job = self._w.jobs.get(job_id)
        except Exception:
            return None
        return {"job_id": job.job_id, "name": job.settings.name}

    def find_job_by_name(self, name: str) -> dict | None:
        for job in self._w.jobs.list(name=name):
            return {"job_id": job.job_id, "name": job.settings.name}
        return None

    def create_or_update_job(self, name, definition, job_id=None) -> int:
        from databricks.sdk.service.jobs import JobSettings
        settings = JobSettings.from_dict({**definition, "name": name})
        if job_id:
            self._w.jobs.reset(job_id=job_id, new_settings=settings)
            return job_id
        existing = self.find_job_by_name(name)
        if existing:
            self._w.jobs.reset(job_id=existing["job_id"],
                               new_settings=settings)
            return existing["job_id"]
        return self._w.jobs.create(**settings.as_dict()).job_id

    def trigger_run(self, job_id: int) -> int:
        return self._w.jobs.run_now(job_id=job_id).run_id

    def cancel_run(self, run_id: int) -> None:
        self._w.jobs.cancel_run(run_id=run_id)

    def active_runs(self, job_id: int) -> list[int]:
        return [r.run_id for r in self._w.jobs.list_runs(
            job_id=job_id, active_only=True)]

    def set_schedule_paused(self, job_id: int, paused: bool) -> None:
        from databricks.sdk.service.jobs import (CronSchedule, JobSettings,
                                                  PauseStatus)
        job = self._w.jobs.get(job_id)
        schedule = job.settings.schedule
        if schedule is None:
            log.warning("job %s has no schedule; nothing to pause", job_id)
            return
        new_schedule = CronSchedule(
            quartz_cron_expression=schedule.quartz_cron_expression,
            timezone_id=schedule.timezone_id,
            pause_status=(PauseStatus.PAUSED if paused
                          else PauseStatus.UNPAUSED))
        self._w.jobs.update(job_id=job_id, new_settings=JobSettings(
            schedule=new_schedule))

    def wait_run(self, run_id: int) -> str:
        run = self._w.jobs.get_run(run_id)
        while run.state.life_cycle_state.value in ("PENDING", "RUNNING",
                                                   "TERMINATING"):
            import time
            time.sleep(10)
            run = self._w.jobs.get_run(run_id)
        result = run.state.result_state
        return result.value if result else run.state.life_cycle_state.value


class FakeJobsClient:
    """In-memory client for tests and `--fake` demos. Records every call."""

    def __init__(self, seed_jobs: list[dict] | None = None,
                 run_result: str = "SUCCESS"):
        self.jobs: dict[int, dict] = {}
        self.runs: dict[int, dict] = {}
        self.calls: list[tuple] = []
        self.run_result = run_result
        self._job_ids = itertools.count(1000)
        self._run_ids = itertools.count(5000)
        for job in seed_jobs or []:
            jid = job.get("job_id") or next(self._job_ids)
            self.jobs[jid] = {"job_id": jid, "name": job["name"],
                              "schedule_paused": job.get("schedule_paused",
                                                         False)}

    def get_job(self, job_id):
        self.calls.append(("get_job", job_id))
        job = self.jobs.get(job_id)
        return dict(job) if job else None

    def find_job_by_name(self, name):
        self.calls.append(("find_job_by_name", name))
        for job in self.jobs.values():
            if job["name"] == name:
                return dict(job)
        return None

    def create_or_update_job(self, name, definition, job_id=None):
        self.calls.append(("create_or_update_job", name, job_id))
        jid = job_id or (self.find_job_by_name(name) or {}).get("job_id") \
            or next(self._job_ids)
        self.jobs.setdefault(jid, {"job_id": jid, "name": name,
                                   "schedule_paused": True})
        self.jobs[jid]["definition"] = definition
        return jid

    def trigger_run(self, job_id):
        self.calls.append(("trigger_run", job_id))
        rid = next(self._run_ids)
        self.runs[rid] = {"run_id": rid, "job_id": job_id, "active": True}
        return rid

    def cancel_run(self, run_id):
        self.calls.append(("cancel_run", run_id))
        if run_id in self.runs:
            self.runs[run_id]["active"] = False

    def active_runs(self, job_id):
        self.calls.append(("active_runs", job_id))
        return [r for r, run in self.runs.items()
                if run["job_id"] == job_id and run["active"]]

    def set_schedule_paused(self, job_id, paused):
        self.calls.append(("set_schedule_paused", job_id, paused))
        self.jobs[job_id]["schedule_paused"] = paused

    def wait_run(self, run_id):
        self.calls.append(("wait_run", run_id))
        self.runs[run_id]["active"] = False
        return self.run_result
