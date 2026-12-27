"""Trusted test entry point. Evaluate the data in the worktree, never its code."""

import json
import sys
from pathlib import Path


def settings(pairs):
    if len(pairs) != 3 or len(dict(pairs)) != 3:
        raise ValueError
    return dict(pairs)


def run():
    try:
        values = json.loads(
            Path("presets.json").read_bytes(), object_pairs_hook=settings
        )
        if not isinstance(values, dict):
            values = {}
    except (ValueError, RecursionError):
        values = {}
    expected = {
        "focus_seconds": 1500,
        "short_break_seconds": 300,
        "long_break_seconds": 900,
    }
    checks = []
    for key, duration in expected.items():
        actual = values.get(key)
        passed = type(actual) is int and duration == actual
        observed = str(actual) if type(actual) is int else "invalid"
        checks.append(
            {
                "name": key.removesuffix("_seconds").replace("_", " ").capitalize(),
                "pass": passed,
                "detail": f"Expected {duration} s, got {observed} s",
            }
        )
    print(json.dumps(checks))
    return 0 if all(test["pass"] for test in checks) else 1


if __name__ == "__main__":
    sys.exit(run())
