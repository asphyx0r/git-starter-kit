#!/usr/bin/env python3
"""Enforce the registry threshold for global and separate branch coverage."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from typing import Any


def python_inventory(root: Path) -> tuple[set[str], set[str]]:
    """Include nested production scripts even when their directory is not a package."""
    try:
        paths = (
            subprocess.check_output(
                [
                    "git",
                    "-C",
                    str(root),
                    "ls-files",
                    "-z",
                    "--",
                    "tools/*.py",
                    "tests/test_*.py",
                ],
                timeout=30,
            )
            .decode("utf-8")
            .split("\0")
        )
    except subprocess.SubprocessError as error:
        raise ValueError("Cannot inventory tracked Python files") from error
    sources = {path for path in paths if path.startswith("tools/")}
    suites = {path for path in paths if path.startswith("tests/")}
    if not sources:
        raise ValueError("No tracked Python production modules")
    return sources, suites


def require_sources(root: Path, files: dict, expected: set[str]) -> None:
    """Reject omitted files before accepting any aggregate totals."""
    if not isinstance(files, dict):
        raise ValueError("Invalid coverage file inventory")
    measured = {}
    for name, result in files.items():
        path = Path(name.replace("\\", "/"))
        if path.is_absolute():
            path = path.relative_to(root.resolve())
        measured[path.as_posix()] = result
    missing = expected - measured.keys()
    if missing:
        raise ValueError(f"Missing coverage for: {', '.join(sorted(missing))}")
    for name in expected:
        source = root / name
        result = measured[name]
        if not source.is_file() or source.is_symlink() or not isinstance(result, dict):
            raise ValueError(f"Missing or invalid production source: {name}")
        summary = result.get("summary")
        executed = result.get("executed_lines")
        missed = result.get("missing_lines")
        if (
            not isinstance(summary, dict)
            or not isinstance(executed, list)
            or not isinstance(missed, list)
            or any(type(n) is not int or n <= 0 for n in executed + missed)
            or summary.get("covered_lines") != len(executed)
            or summary.get("num_statements") != len(executed) + len(missed)
            or (not executed and not missed and source.stat().st_size)
        ):
            raise ValueError(f"Missing or inconsistent coverage lines: {name}")


def measured_count(
    totals: dict[str, Any], total_key: str, covered_key: str
) -> tuple[int, int]:
    """Reject missing, empty or inconsistent measurement totals."""
    total = totals[total_key]
    covered = totals[covered_key]
    if (
        type(total) is not int
        or type(covered) is not int
        or not 0 <= covered <= total
        or total == 0
    ):
        raise ValueError(f"Invalid coverage totals: {total_key}/{covered_key}.")
    return covered, total


def evaluate_report(
    report: dict[str, Any], minimum: int, *, root: Path
) -> tuple[bool, str]:
    """Compare exact counts before rounding the displayed percentages."""
    if report["meta"].get("branch_coverage") is not True:
        raise ValueError("Coverage report has no branch measurement.")
    sources, _ = python_inventory(root)
    require_sources(root, report["files"], sources)
    totals = report["totals"]
    covered_lines, lines = measured_count(totals, "num_statements", "covered_lines")
    covered_branches, branches = measured_count(
        totals, "num_branches", "covered_branches"
    )
    covered_global = covered_lines + covered_branches
    global_total = lines + branches
    passed = (
        covered_global * 100 >= minimum * global_total
        and covered_branches * 100 >= minimum * branches
    )
    result = "PASS" if passed else "FAIL"
    message = (
        f"Coverage {result}: global={100 * covered_global / global_total:.2f}% "
        f"({covered_global}/{global_total}) "
        f"statements={100 * covered_lines / lines:.2f}% "
        f"({covered_lines}/{lines}) "
        f"branches={100 * covered_branches / branches:.2f}% "
        f"({covered_branches}/{branches}) "
        f"minimum={minimum}%"
    )
    return passed, message


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path, help="JSON report from coverage json")
    args = parser.parse_args(argv)
    try:
        registry = json.loads(
            Path(__file__).with_name("versions.json").read_text(encoding="utf-8")
        )
        minimum = registry["policy"]["coverageFailUnder"]
        passed, message = evaluate_report(
            json.loads(args.report.read_text(encoding="utf-8")),
            minimum,
            root=Path.cwd(),
        )
        print(message)
        summary = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary:
            with Path(summary).open("a", encoding="utf-8") as stream:
                stream.write(message + "\n")
        return 0 if passed else 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        print(f"coverage policy: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
