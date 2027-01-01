#!/usr/bin/env python3
"""Export matching OS coverage artifacts and combine their branch measurements."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import platform as runtime_platform
import re
import shutil
import subprocess
import sys
import time
from typing import TYPE_CHECKING, Any
import unittest

if TYPE_CHECKING:
    from coverage import CoverageData


SHELL_SUITE_TIMEOUT_SECONDS = 900
# A whole-suite skip requires a reviewed reason for this exact OS and path.
PLATFORM_EXCLUSIONS: dict[tuple[str, str], str] = {}
RERUN_HINT = "Choose Re-run all jobs to regenerate both OS artifacts together."


def digest(path: Path) -> str:
    if not path.is_file() or any(
        parent.is_symlink() for parent in (path, *path.parents)
    ):
        raise ValueError(f"missing or linked coverage input: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity(root: Path) -> dict[str, str]:
    """Bind each measurement to its immutable workflow inputs and policy."""
    import coverage

    commit = os.environ.get("AUDIT_COMMIT_SHA", "")
    run = os.environ.get("GITHUB_RUN_ID", "")
    attempt = os.environ.get("GITHUB_RUN_ATTEMPT", "")
    if not re.fullmatch(r"[0-9a-f]{40}", commit) or not all(
        re.fullmatch(r"[1-9][0-9]*", value) for value in (run, attempt)
    ):
        raise ValueError("coverage artifacts require a full SHA, run and attempt")
    quality = root / "tools/quality"
    registry = json.loads((quality / "versions.json").read_text(encoding="utf-8"))
    if coverage.__version__ != registry["python"]["coverage"]:
        raise ValueError("coverage runtime differs from the locked version")
    return {
        "commit": commit,
        "run": run,
        "attempt": attempt,
        "coverage": coverage.__version__,
        "policy": digest(quality / "pyproject.toml"),
    }


def canonical_name(name: str) -> str:
    path = PurePosixPath(name.replace("\\", "/"))
    if (
        path.is_absolute()
        or ".." in path.parts
        or path.parts[:1] != ("tools",)
        or path.suffix != ".py"
    ):
        raise ValueError(f"unsafe coverage source: {name}")
    return str(path)


def read_data(path: Path, root: Path) -> tuple[CoverageData, dict[str, str]]:
    from coverage import CoverageData
    from coverage.exceptions import CoverageException

    if not path.is_file() or any(
        parent.is_symlink() for parent in (path, *path.parents)
    ):
        raise ValueError(f"missing or linked coverage data: {path}")
    data = CoverageData(basename=str(path))
    try:
        data.read()
        files = data.measured_files()
        if not files or not data.has_arcs():
            raise ValueError("coverage artifact has no branch measurements")
        sources = {}
        for name in files:
            relative = canonical_name(name)
            source = root / relative
            sources[relative] = digest(source)
    except (OSError, ValueError, CoverageException):
        data.close(force=True)
        raise
    return data, sources


def check_tests(report: dict, expected: set[str], platform: str) -> None:
    """Match actual per-suite executions to the checkout and overall counters."""
    if not isinstance(report, dict):
        raise ValueError("Invalid Python test report")
    counters = (
        "run",
        "skipped",
        "failures",
        "errors",
        "expected_failures",
        "unexpected_successes",
    )
    if (
        any(type(report[k]) is not int or report[k] < 0 for k in counters)
        or report["run"] <= report["skipped"]
        or any(report[k] for k in ("failures", "errors", "unexpected_successes"))
    ):
        raise ValueError("Python tests were not successful")
    suites = report["suites"]
    if not expected or not isinstance(suites, dict):
        raise ValueError("Missing Python suite inventory")
    if set(suites) != expected:
        raise ValueError(
            f"Python suite inventory differs: {sorted(set(suites) ^ expected)}"
        )
    for name, counts in suites.items():
        run, skipped = counts["run"], counts["skipped"]
        if (
            type(run) is not int
            or type(skipped) is not int
            or run <= 0
            or not 0 <= skipped <= run
            or run == skipped
            and not PLATFORM_EXCLUSIONS.get((platform, name), "").strip()
        ):
            raise ValueError(f"Python suite unmeasured or entirely skipped: {name}")
    for key in ("run", "skipped"):
        if sum(counts[key] for counts in suites.values()) != report[key]:
            raise ValueError(f"Python suite total differs: {key}")


def check_test_report(path: Path, expected: set[str], platform: str) -> str:
    checksum = artifact_digest(path)
    check_tests(json.loads(path.read_bytes()), expected, platform)
    return checksum


def check_raw_sources(sources: dict, modules: set[str], platform: str) -> None:
    if platform == "linux" and (missing := modules - sources.keys()):
        raise ValueError(f"Missing raw coverage for: {', '.join(sorted(missing))}")


def export(root: Path, data_path: Path, destination: Path, platform: str) -> None:
    expected = identity(root)
    if platform not in {"linux", "windows"}:
        raise ValueError("coverage platform must be linux or windows")
    data, sources = read_data(data_path, root)
    data.close(force=True)
    policy = quality_module("check-coverage")
    modules, suites = policy.python_inventory(root)
    check_raw_sources(sources, modules, platform)
    tests_path = data_path.with_name("tests.json")
    tests_digest = check_test_report(tests_path, suites, platform)
    destination.mkdir(parents=True, exist_ok=False)
    shutil.copyfile(data_path, destination / ".coverage")
    shutil.copyfile(tests_path, destination / "tests.json")
    metadata = {
        **expected,
        "platform": platform,
        "digest": digest(data_path),
        "sources": sources,
        "tests": tests_digest,
    }
    (destination / "metadata.json").write_text(
        json.dumps(metadata, sort_keys=True) + "\n", encoding="utf-8"
    )


def artifact_digest(path: Path) -> str:
    """Keep the original missing or linked input diagnostic when advising a retry."""
    try:
        return digest(path)
    except ValueError as error:
        raise ValueError(f"{error}. {RERUN_HINT}") from error


def combine(
    root: Path, directory: Path, *, expected_identity: dict[str, str] | None = None
) -> dict[str, Any]:
    """Validate both inputs before unioning any line or branch information."""
    expected = identity(root) if expected_identity is None else expected_identity
    policy = quality_module("check-coverage")
    modules, suites = policy.python_inventory(root)
    measurements = []
    for platform in ("linux", "windows"):
        source = directory / platform
        metadata_path = source / "metadata.json"
        artifact_digest(metadata_path)
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
        if not isinstance(metadata, dict):
            raise ValueError(f"invalid coverage metadata: {platform}")
        mismatches = [
            key
            for key, value in {**expected, "platform": platform}.items()
            if metadata.get(key) != value
        ]
        if mismatches:
            detail = f"coverage metadata mismatch: {platform} ({', '.join(mismatches)})"
            if {"commit", "run", "attempt"}.intersection(mismatches):
                detail += f". {RERUN_HINT}"
            raise ValueError(detail)
        data_path = source / ".coverage"
        if artifact_digest(data_path) != metadata.get("digest"):
            raise ValueError(f"coverage data digest mismatch: {platform}")
        if check_test_report(source / "tests.json", suites, platform) != metadata.get(
            "tests"
        ):
            raise ValueError(f"Python test report digest mismatch: {platform}")
        data, files = read_data(data_path, root)
        check_raw_sources(files, modules, platform)
        if files != metadata.get("sources"):
            raise ValueError(f"coverage source mismatch: {platform}")
        measurements.append(data)
    linux = coverage_report(root, measurements[:1], directory / "linux-rechecked.json")
    policy.require_sources(root, linux["files"], modules)
    combined = coverage_report(root, measurements, directory / "combined.json")
    policy.require_sources(root, combined["files"], modules)
    return combined


def coverage_report(
    root: Path, measurements: list[CoverageData], report_path: Path
) -> dict[str, Any]:
    """Recompute exact totals from the original branch data, not saved percentages."""
    from coverage import Coverage, CoverageData
    from coverage.files import canonical_filename

    merged = CoverageData(no_disk=True)
    report_data: CoverageData | None = None
    try:
        for data in measurements:
            merged.update(data, map_path=canonical_name)
        cov = Coverage(
            data_file=None,
            config_file=str(root / "tools/quality/pyproject.toml"),
            source=[str(root / "tools")],
        )
        cov.set_option("run:relative_files", False)
        report_data = cov.get_data()
        report_data.update(
            merged,
            map_path=lambda name: canonical_filename(str(root / canonical_name(name))),
        )
        if report_path.is_symlink():
            raise ValueError("linked combined coverage report")
        cov.json_report(outfile=str(report_path))
        return json.loads(report_path.read_text(encoding="utf-8"))
    finally:
        if report_data is not None:
            report_data.close(force=True)
        merged.close(force=True)


def write_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")


def run_tests(output: Path, *, suite: unittest.TestSuite | None = None) -> int:
    """Run discovery once and count the cases actually started in each module."""
    suites: dict[str, dict[str, int]] = {}

    class SuiteResult(unittest.TextTestResult):
        def __init__(
            self, stream: Any, descriptions: bool, verbosity: int, **kwargs: Any
        ) -> None:
            super().__init__(stream, descriptions, verbosity, **kwargs)
            self.active: unittest.TestCase | None = None

        def startTest(self, test):
            super().startTest(test)
            self.active = test
            module = type(test).__module__.removeprefix("tests.").replace(".", "/")
            self.counts = suites.setdefault(
                f"tests/{module}.py", {"run": 0, "skipped": 0}
            )
            self.counts["run"] += 1

        def addSkip(self, test, reason):
            # A skipped subtest is not a second, entirely skipped test case.
            if test is self.active:
                self.counts["skipped"] += 1
            super().addSkip(test, reason)

    started = time.monotonic()
    original_path = sys.path[:]
    root = Path.cwd()
    discover = suite is None
    try:
        sys.path.insert(0, str(root))
        if suite is None:
            suite = unittest.defaultTestLoader.discover("tests", pattern="test_*.py")
        result = unittest.TextTestRunner(resultclass=SuiteResult).run(suite)
    finally:
        sys.path[:] = original_path
    skipped = sum(counts["skipped"] for counts in suites.values())
    report = {
        "run": result.testsRun,
        "skipped": skipped,
        "failures": len(result.failures),
        "errors": len(result.errors),
        "expected_failures": len(result.expectedFailures),
        "unexpected_successes": len(result.unexpectedSuccesses),
        "seconds": time.monotonic() - started,
        "suites": suites,
    }
    write_json(output, report)
    if result.testsRun <= skipped:
        print("No non-skipped Python tests ran", file=sys.stderr)
        return 1
    if not result.wasSuccessful():
        return 1
    if discover:
        if (root / ".git").exists():
            _, expected = quality_module("check-coverage").python_inventory(root)
        else:
            # The standalone tests command also runs outside a Git checkout.
            expected = {
                p.relative_to(root).as_posix() for p in root.glob("tests/test_*.py")
            }
        check_tests(report, expected, "windows" if sys.platform == "win32" else "linux")
    return 0


def shell_suites(platform: str, root: Path = Path(".")) -> list[list[str]]:
    """Use the hook's tracked suite inventory for the checkout being qualified."""
    if platform == "windows":
        return [
            ["bash", f"tests/test_quality_{family}.sh", "--windows"]
            for family in ("pre_commit", "pre_push")
        ]
    profiles = Path(__file__).resolve().parents[1] / "repository-audit/profiles.sh"
    try:
        inventory = shell_runner().run(
            [
                bash_executable(),
                "--noprofile",
                "--norc",
                "-c",
                'source "$1" && list_shell_suites "$2"',
                "shell-inventory",
                profiles.as_posix(),
                root.resolve().as_posix(),
            ],
            timeout=30,
            text=True,
        )
    except subprocess.TimeoutExpired as error:
        raise ValueError("shell suite discovery timed out") from error
    names = inventory.stdout.split()
    if inventory.returncode or not names:
        raise ValueError(f"cannot list shell suites: {inventory.stderr.strip()}")
    return [["bash", f"tests/{name}"] for name in names]


def bash_executable() -> str:
    """Select Git Bash rather than the Windows WSL launcher."""
    if sys.platform == "win32":
        git = shutil.which("git")
        for parent in Path(git).parents if git else ():
            candidate = parent / "bin/bash.exe"
            if candidate.is_file():
                return str(candidate)
        raise FileNotFoundError(
            "Git Bash executable was not found in the Git installation"
        )
    return "bash"


def shell_runner() -> Any:
    """Load the bounded runner shared by discovery and execution."""
    spec = importlib.util.spec_from_file_location(
        "coverage_process_runner",
        Path(__file__).resolve().parents[1] / "process_runner.py",
    )
    assert spec is not None and spec.loader is not None
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


def run_shell(output: Path, platform: str) -> int:
    """Retain per-suite outcomes and logs; do not invent internal shell case counts."""
    runner = shell_runner()
    output.mkdir(parents=True, exist_ok=True)
    results = []
    environment = os.environ.copy()
    environment.pop("AUDIT_COVERAGE_DIR", None)
    with (output / "shell.log").open("wb") as log:
        for command in shell_suites(platform):
            started = time.monotonic()
            invocation = (
                [bash_executable(), *command[1:]] if command[0] == "bash" else command
            )
            try:
                with runner.ProcessScope(
                    invocation,
                    timeout=SHELL_SUITE_TIMEOUT_SECONDS,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    env=environment,
                ) as scope:
                    status = scope.process.wait(timeout=scope.work_remaining())
                timed_out = scope.expired.is_set()
            except subprocess.TimeoutExpired:
                timed_out = True
            result: dict[str, Any] = {
                "command": command,
                "seconds": time.monotonic() - started,
            }
            if timed_out:
                status = 124
                result.update(
                    timed_out=True, timeout_seconds=SHELL_SUITE_TIMEOUT_SECONDS
                )
                print(
                    f"Shell suite timed out after {SHELL_SUITE_TIMEOUT_SECONDS}s: "
                    f"{' '.join(command)}",
                    file=sys.stderr,
                )
            result["returncode"] = status
            results.append(result)
            write_json(output / "shell.json", {"platform": platform, "suites": results})
            if status:
                return status
    return 0


def quality_module(name: str) -> Any:
    """Load the same standard-library-only policies used by their CLI entry points."""
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), Path(__file__).with_name(f"{name}.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def write_requirements(root: Path, destination: Path) -> None:
    """Select the sole aggregation dependency, retaining all locked SHA-256 hashes."""
    quality = root / "tools/quality"
    versions = quality_module("check-versions")
    expected = versions.load_json(quality / "versions.json")["python"]["coverage"]
    pin = versions.parse_requirement_pins(quality / "requirements.lock").get("coverage")
    if (
        pin is None
        or pin.name != "coverage"
        or pin.version != expected
        or not pin.hashes
    ):
        raise ValueError(f"requirements.lock: expected hashed coverage=={expected}")
    parts = [f"coverage=={pin.version}"]
    parts.extend(f"--hash=sha256:{digest}" for digest in sorted(pin.hashes))
    with destination.open("x", encoding="utf-8", newline="\n") as output:
        output.write(" \\\n    ".join(parts) + "\n")


def environment(root: Path, platform: str) -> dict:
    """Probe executables actually selected on this runner, including its image."""
    versions = quality_module("check-versions")
    registry = json.loads(
        (root / "tools/quality/versions.json").read_text(encoding="utf-8")
    )
    commands = {
        "node": ["node", "--version"],
        "npm": ["npm", "--version"],
        "git": ["git", "--version"],
        "bash": [bash_executable(), "--version"],
        "powershell": [
            "pwsh",
            "-NoProfile",
            "-Command",
            "$PSVersionTable.PSVersion.ToString()",
        ],
    }
    if platform == "windows":
        commands["windows-powershell"] = [
            "powershell.exe",
            "-NoProfile",
            "-Command",
            "$PSVersionTable.PSVersion.ToString()",
        ]
    external = versions.external_commands(registry["external"])
    for name in (
        registry["external"]
        if platform == "linux"
        else ("PSScriptAnalyzer", "shellcheck", "shfmt")
    ):
        commands[name] = external[name]
    actual = {}
    for name, command in commands.items():
        probe = versions.command_version(command)
        if probe.version is None:
            raise ValueError(f"cannot measure {name}: {probe.diagnostic}")
        actual[name] = probe.version
    for name in registry["python"]:
        actual[f"python:{name}"] = importlib.metadata.version(name.split("[")[0])
    for name in registry["node"]:
        actual[f"npm:{name}"] = json.loads(
            (root / "tools/quality/node_modules" / name / "package.json").read_text(
                encoding="utf-8"
            )
        )["version"]
    facts = {
        "python": runtime_platform.python_version(),
        "system": runtime_platform.system(),
        "machine": runtime_platform.machine(),
        "image_version": os.environ.get("ImageVersion", ""),
        "image_os": os.environ.get("ImageOS", ""),
        "tools": actual,
    }
    current = identity(root)
    return {
        **{k: current[k] for k in ("commit", "run", "attempt")},
        "platform": platform,
        "facts": facts,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    requirements_parser = commands.add_parser(
        "requirements", help="extract the hash-locked aggregation dependency"
    )
    requirements_parser.add_argument("--output", type=Path, required=True)
    export_parser = commands.add_parser(
        "export", help="seal one successful OS measurement"
    )
    export_parser.add_argument("data", type=Path)
    export_parser.add_argument("destination", type=Path)
    export_parser.add_argument(
        "--platform", choices=("linux", "windows"), required=True
    )
    combine_parser = commands.add_parser(
        "combine", help="validate and combine both OS artifacts"
    )
    combine_parser.add_argument("directory", type=Path)
    tests_parser = commands.add_parser(
        "tests", help="run Python discovery with measured counts"
    )
    tests_parser.add_argument("--output", type=Path, required=True)
    shell_parser = commands.add_parser(
        "shell", help="run reusable behavior suites with reports"
    )
    shell_parser.add_argument("--output", type=Path, required=True)
    shell_parser.add_argument("--platform", choices=("linux", "windows"), required=True)
    environment_parser = commands.add_parser(
        "environment", help="record the selected runner environment"
    )
    environment_parser.add_argument("--output", type=Path, required=True)
    environment_parser.add_argument(
        "--platform", choices=("linux", "windows"), required=True
    )
    options = parser.parse_args(argv)
    errors: tuple[type[Exception], ...] = (OSError, ValueError, KeyError, TypeError)
    if options.command != "requirements":
        from coverage.exceptions import CoverageException

        errors += (CoverageException,)
    try:
        root = Path.cwd()
        if options.command == "requirements":
            write_requirements(root, options.output)
        elif options.command == "export":
            export(
                root,
                options.data.absolute(),
                options.destination.absolute(),
                options.platform,
            )
        elif options.command == "combine":
            combine(root, options.directory.absolute())
        elif options.command == "tests":
            return run_tests(options.output)
        elif options.command == "shell":
            return run_shell(options.output, options.platform)
        else:
            write_json(options.output, environment(root, options.platform))
        return 0
    except errors as error:
        print(f"coverage artifacts: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
