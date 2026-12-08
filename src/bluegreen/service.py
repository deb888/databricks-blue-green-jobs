"""Blue-green operations: deploy, switch, rollback, restart, status.

Safety rules:
- `dry_run=True` logs every action and mutates nothing.
- Destructive operations (switch/rollback/restart) need `confirm=True`
  unless dry-run. The CLI maps this to an explicit `--yes` flag.
- switch/rollback are idempotent: pointing at the already-live colour
  is a no-op, so retries and double-clicks are safe.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .client import JobsClient
from .config import Config
from .state import PointerState

log = logging.getLogger(__name__)


class BlueGreenError(RuntimeError):
    pass


@dataclass
class Result:
    action: str
    active: str
    detail: str
    checks: list[tuple[str, bool, str]] = field(default_factory=list)


class BlueGreenService:
    def __init__(self, config: Config, client: JobsClient,
                 state_path: str | Path, dry_run: bool = False):
        self.config = config
        self.client = client
        self.state_path = Path(state_path)
        self.dry_run = dry_run
        self.state = PointerState.load(state_path)

    # -- helpers ---------------------------------------------------------
    def _job_id(self, env: str) -> int:
        cfg = self.config.env(env)
        if cfg.job_id:
            return cfg.job_id
        found = self.client.find_job_by_name(cfg.job_name)
        if not found:
            raise BlueGreenError(
                f"{env} job {cfg.job_name!r} not found — deploy it first")
        return found["job_id"]

    def _require_confirm(self, action: str, confirm: bool) -> None:
        if not confirm and not self.dry_run:
            raise BlueGreenError(
                f"{action} is destructive: re-run with --yes "
                f"(or --dry-run to preview)")

    def _save_state(self) -> None:
        if self.dry_run:
            log.info("[dry-run] pointer would become %s", self.state.active)
        else:
            self.state.save(self.state_path)

    # -- operations ------------------------------------------------------
    def status(self) -> Result:
        lines = []
        for env in ("blue", "green"):
            cfg = self.config.env(env)
            marker = "LIVE" if env == self.state.active else "idle"
            lines.append(f"{env}: {cfg.job_name} [{marker}]")
        return Result("status", self.state.active, "; ".join(lines))

    def deploy(self, target: str = "green") -> Result:
        """Create/update the idle colour, smoke-test it, run DQ checks.

        Never touches the live colour — that is the whole point.
        """
        if target == self.state.active:
            raise BlueGreenError(
                f"refusing to deploy over live {target}; deploy the idle "
                f"colour ({Config.other(target)}) instead")
        cfg = self.config.env(target)
        if self.dry_run:
            log.info("[dry-run] would create/update %s job %s, trigger a "
                     "smoke run and run checks %s",
                     target, cfg.job_name, self.config.quality_checks)
            return Result("deploy", self.state.active,
                          f"[dry-run] {target} deploy previewed")
        job_id = self.client.create_or_update_job(
            cfg.job_name, cfg.definition, cfg.job_id)
        log.info("deployed %s job %s (id=%s)", target, cfg.job_name, job_id)
        run_id = self.client.trigger_run(job_id)
        outcome = self.client.wait_run(run_id)
        checks = [("smoke_run", outcome == "SUCCESS",
                   f"run {run_id} -> {outcome}")]
        for name in self.config.quality_checks:
            checks.append(self._quality_check(name, target))
        failed = [c for c in checks if not c[1]]
        if failed:
            raise BlueGreenError(
                f"{target} failed checks {failed}; live "
                f"{self.state.active} untouched, do not switch")
        return Result("deploy", self.state.active,
                      f"{target} deployed and verified; ready to switch",
                      checks)

    def _quality_check(self, name: str, env: str) -> tuple[str, bool, str]:
        """Hook: replace with real Delta/Unity Catalog checks.

        Default checks verify the job exists. Add row-count / null /
        freshness queries against the tables the job writes here, e.g.
        via the SQL Statement Execution API, before allowing a switch.
        """
        job_id = self._job_id(env)
        exists = self.client.get_job(job_id) is not None
        return (name, exists, f"{env} job {job_id} exists={exists}")

    def switch(self, confirm: bool = False) -> Result:
        """Point traffic at the idle colour: pause live schedule,
        unpause the new colour, flip the pointer."""
        return self._point_to(Config.other(self.state.active),
                              "switch", confirm)

    def rollback(self, confirm: bool = False) -> Result:
        """Instant revert to the previous colour. No redeploy."""
        target = self.state.previous or "blue"
        return self._point_to(target, "rollback", confirm)

    def _point_to(self, target: str, action: str, confirm: bool) -> Result:
        if target == self.state.active:
            return Result(action, self.state.active,
                          f"already live on {target}; no-op")
        self._require_confirm(action, confirm)
        current = self.state.active
        if self.dry_run:
            log.info("[dry-run] would pause %s schedule, unpause %s "
                     "schedule, pointer %s -> %s",
                     current, target, current, target)
            return Result(action, current,
                          f"[dry-run] {action} {current} -> {target} "
                          f"previewed")
        # Pause first so both colours never run on schedule together.
        self.client.set_schedule_paused(self._job_id(current), True)
        self.client.set_schedule_paused(self._job_id(target), False)
        self.state.point_to(target)
        if action == "rollback":
            self.state.previous = None  # consumed: repeat rollback = no-op
        self._save_state()
        log.info("%s complete: %s -> %s", action, current, target)
        return Result(action, target, f"live colour is now {target}")

    def restart(self, confirm: bool = False) -> Result:
        """Restart the live job blue-green-safely: cancel its active
        runs, then trigger one fresh run. The idle colour is untouched,
        so rollback stays available throughout."""
        self._require_confirm("restart", confirm)
        env = self.state.active
        job_id = self._job_id(env)
        if self.dry_run:
            log.info("[dry-run] would cancel active runs of %s job %s "
                     "and trigger a fresh run", env, job_id)
            return Result("restart", env,
                          f"[dry-run] restart of {env} previewed")
        cancelled = self.client.active_runs(job_id)
        for run_id in cancelled:
            self.client.cancel_run(run_id)
        new_run = self.client.trigger_run(job_id)
        log.info("restarted %s job %s: cancelled %s, new run %s",
                 env, job_id, cancelled, new_run)
        return Result("restart", env,
                      f"cancelled runs {cancelled}, new run {new_run}")
