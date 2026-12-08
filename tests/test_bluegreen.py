import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from bluegreen.client import FakeJobsClient          # noqa: E402
from bluegreen.config import Config, EnvConfig       # noqa: E402
from bluegreen.service import BlueGreenError, BlueGreenService  # noqa: E402


@pytest.fixture()
def setup(tmp_path):
    config = Config(
        blue=EnvConfig("blue", "etl-blue", 101),
        green=EnvConfig("green", "etl-green", 102),
        quality_checks=["row_count", "freshness"])
    client = FakeJobsClient(seed_jobs=[
        {"name": "etl-blue", "job_id": 101, "schedule_paused": False},
        {"name": "etl-green", "job_id": 102, "schedule_paused": True}])
    service = BlueGreenService(config, client, tmp_path / "state.json")
    return config, client, service


def test_status_blue_live_by_default(setup):
    _, _, svc = setup
    result = svc.status()
    assert result.active == "blue"
    assert "etl-blue [LIVE]" in result.detail


def test_deploy_green_smoke_and_checks(setup):
    _, client, svc = setup
    result = svc.deploy()
    assert result.active == "blue"               # live untouched
    assert all(ok for _, ok, _ in result.checks)
    assert ("trigger_run", 102) in client.calls


def test_deploy_refuses_live_colour(setup):
    _, _, svc = setup
    with pytest.raises(BlueGreenError):
        svc.deploy(target="blue")


def test_deploy_failed_smoke_blocks(setup):
    config, _, svc = setup
    svc.client = FakeJobsClient(
        seed_jobs=[{"name": "etl-green", "job_id": 102}],
        run_result="FAILED")
    with pytest.raises(BlueGreenError):
        svc.deploy()


def test_switch_pauses_blue_unpauses_green(setup):
    _, client, svc = setup
    svc.deploy()
    result = svc.switch(confirm=True)
    assert result.active == "green"
    assert client.jobs[101]["schedule_paused"] is True
    assert client.jobs[102]["schedule_paused"] is False


def test_switch_needs_confirm(setup):
    _, _, svc = setup
    with pytest.raises(BlueGreenError):
        svc.switch()


def test_switch_idempotent(setup):
    _, _, svc = setup
    svc.switch(confirm=True)
    svc.state.previous = None
    result = svc.rollback(confirm=True)   # back to blue
    assert result.active == "blue"
    again = svc.rollback(confirm=True)    # already blue: no-op
    assert "no-op" in again.detail


def test_rollback_instant_revert(setup):
    _, client, svc = setup
    svc.switch(confirm=True)
    result = svc.rollback(confirm=True)
    assert result.active == "blue"
    assert client.jobs[101]["schedule_paused"] is False
    assert client.jobs[102]["schedule_paused"] is True


def test_restart_cancels_and_retriggers_live(setup):
    _, client, svc = setup
    run_id = client.trigger_run(101)
    result = svc.restart(confirm=True)
    assert ("cancel_run", run_id) in client.calls
    assert client.active_runs(101)        # fresh run is active
    assert result.active == "blue"


def test_dry_run_mutates_nothing(setup, tmp_path):
    config, client, _ = setup
    svc = BlueGreenService(config, client, tmp_path / "s.json",
                           dry_run=True)
    svc.deploy()
    svc.switch()                          # no confirm needed in dry-run
    svc.restart()
    mutating = [c for c in client.calls
                if c[0] in ("create_or_update_job", "trigger_run",
                            "cancel_run", "set_schedule_paused")]
    assert mutating == []
    assert svc.state.active == "blue"
