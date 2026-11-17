#!/usr/bin/env python3
"""Run the ingest pipeline fixtures against a cluster with the _simulate API.

The pipelines are sent inline from modules/*/elasticsearch/ingest-pipelines/. The
parse pipelines end by calling rulescope-stamp by name, so the catalog must be
installed on the cluster (python3 -m rulescope install --modules catalog). Expectations use dotted paths; null means the field
must be absent, and "*" means it must be present with any value. A case's "settings"
renders the pipeline with those install settings (see PackSettings).

    run_simulate.py --target-file targets/docker.env
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from rulescope.client import Client  # noqa: E402
from rulescope.config import load_config  # noqa: E402
from rulescope.resources import PackSettings, render_pipeline, strip_notes  # noqa: E402

MISSING = object()
# Install settings the pipelines are rendered with, unless a case sets its own.
FIXTURE_SETTINGS = PackSettings(cluster_name="fixture-cluster", tenant_id="fixture-tenant")


def get_path(doc: dict, dotted: str):
    cur = doc
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return MISSING
        cur = cur[part]
    return cur


def check(doc: dict, expect: dict) -> list[str]:
    errors = []
    for path, want in expect.items():
        got = get_path(doc, path)
        if want is None:
            if got is not MISSING:
                errors.append(f"{path}: expected absent, got {got!r}")
        elif want == "*":
            if got is MISSING:
                errors.append(f"{path}: expected present")
        elif got is MISSING or got != want:
            errors.append(f"{path}: expected {want!r}, got {'absent' if got is MISSING else repr(got)}")
    return errors


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target-file", default="targets/docker.env")
    args = ap.parse_args()
    client = Client(load_config(args.target_file))
    fixtures = json.loads((ROOT / "tests/pipelines/fixtures.json").read_text())

    failures = total = 0
    for pipeline, cases in fixtures.items():
        path = next(ROOT.glob(f"modules/*/elasticsearch/ingest-pipelines/{pipeline}.json"))
        rel = str(path.relative_to(ROOT))
        # One simulate call per case, because a case may render the pipeline with its
        # own install settings ("settings", over FIXTURE_SETTINGS).
        for case in cases:
            settings = replace(FIXTURE_SETTINGS, **case.get("settings", {}))
            _, out = client.es("POST", "/_ingest/pipeline/_simulate", {
                "pipeline": strip_notes(render_pipeline(rel, settings)),
                "docs": [{"_source": case["input"]}],
            })
            result = out["docs"][0]
            total += 1
            if "error" in result:
                errs = [f"pipeline error: {json.dumps(result['error'])[:300]}"]
            else:
                errs = check(result["doc"]["_source"], case["expect"])
            status = "ok " if not errs else "BAD"
            print(f"{status} {pipeline}: {case['name']}")
            for e in errs:
                print(f"      {e}")
            failures += bool(errs)
    print(f"\n{total - failures}/{total} pipeline cases passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
