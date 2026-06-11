#!/usr/bin/env python3
"""Check that organ.py conforms to the orchestrator contract on all samples.

Runs organ.py as a subprocess (exercising the CLI path) for each
samples/*.json plus the empty state, and validates the {output, rationale,
self_metric} contract.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

REQUIRED_OUTPUT_KEYS = (
    "elevator_pitch", "problem_statement", "primary_users", "modules",
    "integrations", "risks_and_gaps", "mermaid",
)


def _run(organ_input: str):
    env = os.environ.copy()
    env["ORGAN_INPUT"] = organ_input
    return subprocess.run(
        [sys.executable, "organ.py"],
        env=env, capture_output=True, text=True,
    )


def _check(label: str, organ_input: str) -> bool:
    result = _run(organ_input)
    if result.returncode != 0:
        print(f"::error::organ.py exited {result.returncode} on {label}")
        print("STDERR:", result.stderr)
        return False
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError as e:
        print(f"::error::invalid JSON on {label}: {e}")
        print("OUTPUT:", result.stdout[:500])
        return False
    for key in ("output", "rationale", "self_metric"):
        if key not in data:
            print(f"::error::{label}: missing top-level {key!r}")
            return False
    sm = data["self_metric"]
    if not isinstance(sm, dict) or "confidence" not in sm:
        print(f"::error::{label}: self_metric.confidence required")
        return False
    conf = sm["confidence"]
    if not isinstance(conf, (int, float)) or not (0.0 <= conf <= 1.0):
        print(f"::error::{label}: confidence {conf!r} out of range")
        return False
    out = data["output"]
    if not isinstance(out, dict):
        print(f"::error::{label}: output is not an object")
        return False
    for key in REQUIRED_OUTPUT_KEYS:
        if key not in out:
            print(f"::error::{label}: output missing {key!r}")
            return False
    if not str(out.get("mermaid", "")).startswith("flowchart LR"):
        print(f"::error::{label}: mermaid not a flowchart string")
        return False
    print(f"OK contract: {label} (confidence {conf})")
    return True


def main() -> None:
    if not Path("organ.py").exists():
        print("::error::no top-level organ.py — not a contract-conforming organ")
        sys.exit(1)

    ok = _check("empty state", '{"state": {}}')

    samples = sorted(Path("samples").glob("*.json"))
    if not samples:
        print("::warning::no samples/*.json to contract-check")
    for sample in samples:
        ok = _check(sample.name, sample.read_text()) and ok

    if not ok:
        sys.exit(1)
    print("All contract checks passed.")


if __name__ == "__main__":
    main()
