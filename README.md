# Databricks Blue-Green Jobs

Blue-green deployment and safe restart for Databricks Jobs. Deploy the new
version to the idle colour, smoke-test it, run data-quality checks, then flip
one pointer. Rollback is flipping it back — no redeploy, no 2am panic fix.

## Architecture

```mermaid
flowchart LR
    DEV[Developer] -->|git push| CI[GitHub Actions CI/CD]
    CI -->|Asset Bundles deploy| GREEN[Green Job<br/>new version, schedule paused]
    CI -.->|never touched| BLUE[Blue Job<br/>live version]
    GREEN -->|smoke run + DQ checks| DQ{Checks pass?}
    DQ -->|no| STOP[Stop: Blue stays live]
    DQ -->|yes, manual approval| PTR[Scheduler Pointer<br/>state file + schedule pause/unpause]
    PTR -->|pause Blue, unpause Green| GREEN
    BLUE --> UC[(Unity Catalog<br/>Delta tables)]
    GREEN --> UC
    PTR --> MON[Monitoring]
    MON -->|bad data / failures| RB[Rollback: pointer back to Blue]
    RB --> BLUE
```

## Switch / rollback sequence

```mermaid
sequenceDiagram
    participant CI as CI/CD
    participant CLI as bluegreen CLI
    participant DBX as Databricks Jobs API
    participant PTR as Pointer State
    CI->>CLI: deploy (idle colour)
    CLI->>DBX: create/update Green job
    CLI->>DBX: trigger smoke run, wait
    CLI->>CLI: data-quality checks
    CI->>CLI: switch --yes (approved)
    CLI->>DBX: pause Blue schedule
    CLI->>DBX: unpause Green schedule
    CLI->>PTR: active = green, previous = blue
    Note over CLI,PTR: Rollback = same steps in reverse, instantly
```

## How it works

- **Two identical jobs**: `daily-etl-blue` (live) and `daily-etl-green`
  (next release), defined as code (`databricks.yml` Asset Bundle targets,
  or the `definition` payload in `config.json`).
- **Pointer**: a small JSON state file records which colour is live; the
  switch also pauses the old colour's schedule and unpauses the new one,
  so both never run on schedule together.
- **Restart**: cancels the live job's active runs and triggers one fresh
  run. The idle colour is untouched, so rollback stays available.
- **Safety**: `--dry-run` previews everything and mutates nothing;
  `switch`/`rollback`/`restart` require `--yes`; switch and rollback are
  idempotent (already-live colour = no-op).
- **Testable**: all logic talks to a `JobsClient` protocol. Tests and the
  `--fake` demo use an in-memory fake — no live workspace needed.

## Setup

```bash
pip install -r requirements.txt
export DATABRICKS_HOST=https://adb-....azuredatabricks.net
export DATABRICKS_TOKEN=dapi-...        # never commit this; see .env.example
cp config.example.json config.json      # set your blue/green job names/IDs
```

## Usage

```bash
export PYTHONPATH=src
python -m bluegreen status   --config config.json
python -m bluegreen deploy   --config config.json            # deploy idle colour + checks
python -m bluegreen switch   --config config.json --dry-run  # preview the flip
python -m bluegreen switch   --config config.json --yes      # go live on green
python -m bluegreen restart  --config config.json --yes      # restart live job
python -m bluegreen rollback --config config.json --yes      # instant revert
python -m bluegreen status   --config config.example.json --fake   # demo, no workspace
```

## CI/CD

`.github/workflows/deploy.yml`: every push to `main` runs tests and deploys
to Green only. Switch/rollback are manual `workflow_dispatch` actions behind
the `production` environment approval.

## Cautions

- **Expand-and-contract schemas**: during the switch both colours may read
  the same Delta tables. Add new columns first, migrate, remove old columns
  in a later release — never break the live colour's schema in place.
- **Data-quality checks** in `service.py::_quality_check` are the hook:
  wire in row-count / null / schema / freshness queries against the Unity
  Catalog tables the job writes before allowing a switch in production.
- Keep the old colour until the new one has baked healthy; it becomes the
  target of the next release.

## Tests

```bash
PYTHONPATH=src python -m pytest -q
```
