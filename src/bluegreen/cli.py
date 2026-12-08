"""CLI: bluegreen deploy|switch|rollback|restart|status

Examples:
  bluegreen status   --config config.json
  bluegreen deploy   --config config.json            # deploy idle colour
  bluegreen switch   --config config.json --yes      # go live on green
  bluegreen rollback --config config.json --yes      # instant revert
  bluegreen restart  --config config.json --yes      # restart live job
Add --dry-run to preview any command; --fake to demo without a workspace.
"""
from __future__ import annotations

import argparse
import logging
import sys

from .client import DatabricksJobsClient, FakeJobsClient
from .config import load_config
from .service import BlueGreenError, BlueGreenService


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="bluegreen",
        description="Blue-green deployment / restart for Databricks Jobs")
    p.add_argument("command",
                   choices=["deploy", "switch", "rollback", "restart",
                            "status"])
    p.add_argument("--config", default="config.json")
    p.add_argument("--state", default=".bluegreen-state.json",
                   help="scheduler pointer state file")
    p.add_argument("--dry-run", action="store_true",
                   help="preview only, mutate nothing")
    p.add_argument("--yes", action="store_true",
                   help="confirm destructive operations")
    p.add_argument("--fake", action="store_true",
                   help="demo mode with an in-memory fake workspace")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    config = load_config(args.config)
    if args.fake:
        client = FakeJobsClient(seed_jobs=[
            {"name": config.blue.job_name,
             "job_id": config.blue.job_id or 101,
             "schedule_paused": False},
            {"name": config.green.job_name,
             "job_id": config.green.job_id or 102,
             "schedule_paused": True}])
    else:
        client = DatabricksJobsClient(config.host, config.token)
    service = BlueGreenService(config, client, args.state,
                               dry_run=args.dry_run)
    try:
        if args.command == "deploy":
            result = service.deploy()
        elif args.command == "switch":
            result = service.switch(confirm=args.yes)
        elif args.command == "rollback":
            result = service.rollback(confirm=args.yes)
        elif args.command == "restart":
            result = service.restart(confirm=args.yes)
        else:
            result = service.status()
    except BlueGreenError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"{result.action}: live={result.active} — {result.detail}")
    for name, ok, detail in result.checks:
        print(f"  check {name}: {'PASS' if ok else 'FAIL'} ({detail})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
