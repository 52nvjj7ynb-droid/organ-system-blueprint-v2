#!/usr/bin/env python3
"""Run the system-blueprint organ on the bundled samples and print a digest.

    python samples/usage_example.py
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from organ import decide  # noqa: E402


def main() -> None:
    samples_dir = Path(__file__).resolve().parent
    for sample in sorted(samples_dir.glob("*.json")):
        payload = json.loads(sample.read_text())
        result = decide(payload.get("state", {}), payload.get("context", {}))
        out = result["output"]
        print("=" * 64)
        print(f"{sample.name}")
        print("-" * 64)
        print(f"pitch      : {out['elevator_pitch']}")
        print(f"modules    : {[m['name'] for m in out['modules']]}")
        print(f"users      : {[u['role'] for u in out['primary_users']]}")
        print(f"integrations: {[i['name'] for i in out['integrations']]}")
        print(f"risks      : {len(out['risks_and_gaps'])}")
        print(f"confidence : {result['self_metric']['confidence']:.0%}")
    print("=" * 64)


if __name__ == "__main__":
    main()
