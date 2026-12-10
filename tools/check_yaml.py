#!/usr/bin/env python3
"""Check project YAML files using the same scope locally and in CI."""

from __future__ import annotations

import fnmatch
import os
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


# Raise traversal errors rather than treating an incomplete scan as a pass.
def _raise_walk_error(error: OSError) -> None:
    raise error


# Validate all project YAML files, excluding only local environment and research trees.
def main(root: Path = ROOT) -> int:
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    failures = 0
    try:
        for directory, subdirectories, filenames in os.walk(root, onerror=_raise_walk_error):
            current = Path(directory)
            subdirectories[:] = [
                name
                for name in subdirectories
                if name not in {".git", ".venv"} and not (current == root and name == ".research-scratch")
            ]
            for name in filenames:
                if not any(fnmatch.fnmatch(name, pattern) for pattern in ("*.yml", "*.yaml")):
                    continue
                path = current / name
                try:
                    yaml.load(path.read_text(encoding="utf-8"), Loader=loader)
                except (OSError, UnicodeError, yaml.YAMLError) as exc:
                    print(f"{path}: {exc}")
                    failures += 1
    except OSError as exc:
        print(f"YAML traversal failed: {exc}")
        return 1
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
