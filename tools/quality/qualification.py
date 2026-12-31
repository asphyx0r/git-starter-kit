#!/usr/bin/env python3
"""Resolve, verify and seal indivisible source CI qualifications."""

from __future__ import annotations

import argparse
import base64
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, BinaryIO
from urllib.parse import urlencode
import zipfile


REPOSITORY = "asphyx0r/git-starter-kit"
WORKFLOW = ".github/workflows/repository-audit.yml"
TTL = timedelta(days=7)
ARCHIVE_LIMIT = 64 * 1024 * 1024
API_TIMEOUT_SECONDS = 60
PR_WAIT_SECONDS = 780
PR_POLL_SECONDS = 30
TRUSTED_FILES = (
    WORKFLOW,
    "tools/quality/qualification.py",
    "tools/repository-audit/workflow-contracts.py",
    "tools/process_runner.py",
)
INPUTS = (
    *TRUSTED_FILES,
    "tools/quality/requirements.lock",
    "tools/release-artifacts-requirements.txt",
    "tools/quality/package-lock.json",
    "tools/quality/versions.json",
    "tools/quality/pyproject.toml",
    "tools/quality/coverage-artifacts.py",
    "tools/quality/check-versions.py",
    "tools/quality/check-coverage.py",
    "tools/repository-audit/profiles.sh",
)
OS_FILES = (
    ".coverage",
    "metadata.json",
    "coverage.json",
    "tests.json",
    "shell.json",
    "environment-before.json",
    "environment-after.json",
    "shell.log",
)
PACKET_FILES = {
    f"{platform}/{name}" for platform in ("linux", "windows") for name in OS_FILES
}
SEMVER = re.compile(
    r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)"
    r"(?:\.(?:0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*))*)?"
    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
)


def api_request(endpoint: str) -> Any:
    """Read Actions metadata without making a mutating request."""
    command = ["gh", "api"]
    if "?per_page=" in endpoint:
        command += ["--paginate", "--slurp"]
    result = subprocess.run(
        [*command, endpoint],
        capture_output=True,
        check=True,
        timeout=API_TIMEOUT_SECONDS,
    )
    return json.loads(result.stdout)


def read_archive(stream: BinaryIO) -> tuple[io.BytesIO, str]:
    """Read at most one byte past the limit while hashing the original bytes."""
    archive = io.BytesIO()
    checksum = hashlib.sha256()
    while chunk := stream.read(min(64 * 1024, ARCHIVE_LIMIT - archive.tell() + 1)):
        if archive.tell() + len(chunk) > ARCHIVE_LIMIT:
            raise ValueError("artifact archive exceeds size limit")
        checksum.update(chunk)
        archive.write(chunk)
    archive.seek(0)
    return archive, "sha256:" + checksum.hexdigest()


def download_archive(endpoint: str, expected_digest: str, *, api=None) -> io.BytesIO:
    """Verify the archive before handing its bounded buffer to the ZIP reader."""
    if api is None:
        runner = module("process_runner", Path(__file__).resolve().parents[1])
        command = ["gh", "api", endpoint]
        with runner.ProcessScope(
            command,
            timeout=API_TIMEOUT_SECONDS,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as scope:
            archive, checksum = read_archive(scope.process.stdout)
            status = scope.process.wait(timeout=scope.work_remaining())
            if scope.expired.is_set():
                raise subprocess.TimeoutExpired(command, API_TIMEOUT_SECONDS)
            if status:
                raise subprocess.CalledProcessError(status, command)
    else:
        payload = api(endpoint, binary=True)
        if not isinstance(payload, bytes):
            raise ValueError("expected binary artifact archive")
        archive, checksum = read_archive(io.BytesIO(payload))
    if checksum != expected_digest:
        raise ValueError("artifact archive digest mismatch")
    return archive


def load(path: Path) -> dict[str, Any]:
    return mapping(json.loads(path.read_text(encoding="utf-8")), path.name)


def mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"expected object: {label}")
    return value


def _require_input(path: Path) -> None:
    if not path.is_file() or any(part.is_symlink() for part in (path, *path.parents)):
        raise ValueError(f"missing or linked input: {path}")


def digest(path: Path) -> str:
    _require_input(path)
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _check_artifact_size(artifact: dict) -> None:
    if "size_in_bytes" in artifact:
        size = artifact["size_in_bytes"]
        if type(size) is not int or not 0 < size <= ARCHIVE_LIMIT:
            raise ValueError("invalid or oversized artifact archive")


def stamp(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)


def full(reason: str) -> dict[str, Any]:
    return {"decision": "full", "reason": reason}


def source(root: Path, context: dict) -> bool:
    return (
        context["repository"] == REPOSITORY
        and load(root / ".starter-kit-project.json").get("repositoryRole") == "source"
    )


def is_producer(root: Path, context: dict, default_branch: str) -> bool:
    if not source(root, context):
        return False
    if context["event"] == "pull_request":
        return (
            context["action"] in {"opened", "reopened", "synchronize"}
            and context["ref"] == f"refs/pull/{context['pr_number']}/merge"
        )
    return (
        context["event"] == "push" and context["ref"] == f"refs/heads/{default_branch}"
    )


def eligible_consumer(root: Path, context: dict) -> bool:
    tag = context["ref"].removeprefix("refs/tags/")
    return source(root, context) and (
        context["event"] == "release"
        and context["action"] == "published"
        or context["event"] == "push"
        and context["ref"].startswith("refs/tags/")
        and SEMVER.fullmatch(tag) is not None
    )


def items(pages: Any, key: str) -> list[dict]:
    if not isinstance(pages, list):
        raise ValueError("invalid paginated API response")
    result = []
    for page in pages:
        rows = mapping(page, "API page")[key]
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("invalid API entries")
        result.extend(rows)
    return result


def pull_binding(repository: dict, number: int, branch: str, api) -> dict:
    """Bind the head and target repositories to a single internal PR."""
    if (
        repository["full_name"] != REPOSITORY
        or type(repository["id"]) is not int
        or repository["id"] <= 0
        or type(number) is not int
        or number <= 0
        or not isinstance(branch, str)
        or not branch
        or branch == repository["default_branch"]
        or branch.startswith("codex/release-preflight-")
    ):
        raise ValueError("invalid internal pull request identity")
    return {
        "number": number,
        "repository_id": repository["id"],
        "base": repository["default_branch"],
        "base_sha": trusted_commit(repository["default_branch"], api),
    }


def check_pull(
    pull: dict, binding: dict, branch: str, sha: str, *, run_link: bool = False
) -> None:
    """Match both the live PR and the abbreviated association on an Actions run."""
    head, base = pull["head"], pull["base"]
    if (
        type(pull["number"]) is not int
        or pull["number"] != binding["number"]
        or head["ref"] != branch
        or head["sha"] != sha
        or base["ref"] != binding["base"]
        or base["sha"] != binding["base_sha"]
        or head["repo"]["id"] != binding["repository_id"]
        or base["repo"]["id"] != binding["repository_id"]
    ):
        raise ValueError("pull request head, repository or base differs")
    if not run_link and (
        pull["state"] != "open"
        or head["repo"]["full_name"] != REPOSITORY
        or base["repo"]["full_name"] != REPOSITORY
    ):
        raise ValueError("expected an open internal pull request")


def check_open_pull(api, binding: dict, branch: str, sha: str) -> None:
    # Two rows are sufficient to reject any ambiguous head, even across bases.
    query = urlencode(
        {
            "state": "open",
            "head": f"{REPOSITORY.split('/')[0]}:{branch}",
            "per_page": 2,
        }
    )
    rows = api(f"repos/{REPOSITORY}/pulls?{query}")
    if not isinstance(rows, list) or len(rows) != 1:
        raise ValueError("expected one open pull request for this branch")
    check_pull(rows[0], binding, branch, sha)


def producer_identity(
    run: dict, sha: str, branch: str, pull: dict | None = None
) -> dict:
    if (
        run["event"] != ("pull_request" if pull else "push")
        or run["head_sha"] != sha
        or not re.fullmatch(r"[0-9a-f]{40}", sha)
        or run["head_branch"] != branch
        or run["path"] != WORKFLOW
        or run["repository"]["full_name"] != REPOSITORY
        or run["head_repository"]["full_name"] != REPOSITORY
        or any(
            type(run[k]) is not int or run[k] <= 0
            for k in ("id", "run_attempt", "workflow_id")
        )
    ):
        raise ValueError("producer run identity differs")
    producer = {
        "repository": REPOSITORY,
        "commit": sha,
        "run": str(run["id"]),
        "attempt": str(run["run_attempt"]),
        "created_at": run["created_at"],
        "branch": branch,
        "workflow_id": run["workflow_id"],
        "workflow": WORKFLOW,
    }
    if pull:
        links = run["pull_requests"]
        if (
            not isinstance(links, list)
            or len(links) != 1
            or run["repository"]["id"] != pull["repository_id"]
            or run["head_repository"]["id"] != pull["repository_id"]
        ):
            raise ValueError("missing or ambiguous producer pull request")
        check_pull(links[0], pull, branch, sha, run_link=True)
        producer["pull_request"] = pull
    return producer


def artifact_candidate(producer: dict, api) -> dict:
    commit, run, attempt = (producer[key] for key in ("commit", "run", "attempt"))
    expected_name = f"qualification-{commit}-{run}-{attempt}"
    artifacts = items(
        api(f"repos/{REPOSITORY}/actions/runs/{run}/artifacts?per_page=100"),
        "artifacts",
    )
    matching = [a for a in artifacts if a.get("name") == expected_name]
    if len(matching) != 1:
        raise ValueError("missing or ambiguous qualification artifact")
    artifact = matching[0]
    _check_artifact_size(artifact)
    if not (
        artifact["expired"] is False
        and type(artifact["id"]) is int
        and artifact["id"] > 0
        and isinstance(artifact.get("digest"), str)
        and re.fullmatch(r"sha256:[0-9a-f]{64}", artifact["digest"])
        and artifact["workflow_run"]["id"] == int(run)
        and artifact["workflow_run"]["head_sha"] == commit
    ):
        raise ValueError("expired or unbound qualification artifact")
    return {
        "producer": producer,
        "artifact": {k: artifact[k] for k in ("id", "name", "digest")},
    }


def wait_for_pull(root: Path, context: dict, api, now: datetime | None) -> dict:
    """Wait only for one already-running PR qualification on this exact push."""
    number = context["pr_number"]
    if not source(root, context) or not re.fullmatch(r"[1-9][0-9]*", number):
        raise ValueError("ineligible branch or pull request number")
    prefix = f"repos/{REPOSITORY}"
    repository = mapping(api(prefix), "repository")
    branch = context["ref"].removeprefix("refs/heads/")
    pull = pull_binding(repository, int(number), branch, api)
    sha = context["sha"]
    workflow_path = f"{prefix}/actions/workflows/repository-audit.yml"
    workflow = mapping(api(workflow_path), "workflow")
    query = urlencode({"per_page": 100, "event": "pull_request", "head_sha": sha})
    deadline = time.monotonic() + PR_WAIT_SECONDS
    original = None
    while True:
        check_open_pull(api, pull, branch, sha)
        runs = items(api(f"{workflow_path}/runs?{query}"), "workflow_runs")
        if len(runs) != 1:
            raise ValueError("missing or ambiguous pull request producer")
        run = runs[0]
        producer = producer_identity(run, sha, branch, pull)
        if workflow["path"] != WORKFLOW or run["workflow_id"] != workflow["id"]:
            raise ValueError("unexpected pull request workflow")
        if original is not None and producer != original:
            raise ValueError("pull request producer changed while waiting")
        age = (now or datetime.now(UTC)) - stamp(run["created_at"])
        if not timedelta(0) <= age <= TTL:
            raise ValueError("pull request producer is expired or in the future")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ValueError("pull request producer timed out")
        if run["status"] == "completed" and run["conclusion"] == "success":
            return artifact_candidate(producer, api)
        if (
            run["status"] not in {"queued", "in_progress", "pending", "waiting"}
            or run["conclusion"] is not None
        ):
            raise ValueError("pull request producer did not succeed")
        if original is None:
            trusted_inputs(root, pull["base"], api, base_sha=pull["base_sha"])
            original = producer
        if deadline - time.monotonic() < PR_POLL_SECONDS:
            raise ValueError("pull request producer timed out")
        time.sleep(PR_POLL_SECONDS)


def resolve(
    root: Path, context: dict, *, api=None, now: datetime | None = None
) -> dict:
    """Select the newest eligible producer before considering its outcome."""
    api = api or api_request
    now = now or datetime.now(UTC)
    try:
        if not eligible_consumer(root, context):
            return full("event or repository is not eligible")
        prefix = f"repos/{REPOSITORY}"
        default = mapping(api(prefix), "repository")["default_branch"]
        workflow = mapping(
            api(f"{prefix}/actions/workflows/repository-audit.yml"), "workflow"
        )
        if workflow["path"] != WORKFLOW:
            raise ValueError("unexpected workflow path")
        query = urlencode(
            {
                "per_page": 100,
                "event": "push",
                "head_sha": context["sha"],
                "branch": default,
            }
        )
        runs = items(
            api(f"{prefix}/actions/workflows/repository-audit.yml/runs?{query}"),
            "workflow_runs",
        )
        runs = [
            run
            for run in runs
            if run.get("event") == "push" and run.get("head_branch") == default
        ]
        if not runs:
            return full("no producer")
        newest = max(stamp(run["created_at"]) for run in runs)
        latest = [run for run in runs if stamp(run["created_at"]) == newest]
        if len(latest) != 1:
            raise ValueError("ambiguous latest producer")
        run = latest[0]
        if (
            run["workflow_id"] != workflow["id"]
            or run["status"] != "completed"
            or run["conclusion"] != "success"
            or not timedelta(0) <= now - newest <= TTL
        ):
            raise ValueError("latest producer is unsuccessful, expired or mismatched")
        producer = producer_identity(run, context["sha"], default)
        return artifact_candidate(producer, api)
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
    ) as error:
        return full(str(error))


def trusted_commit(branch: str, api) -> str:
    """Resolve the default branch to one exact revision."""
    query = urlencode({"sha": branch})
    commits = api(f"repos/{REPOSITORY}/commits?{query}&per_page=1")
    if not isinstance(commits, list) or len(commits) != 1:
        raise ValueError("expected one trusted commit")
    commit = mapping(commits[0], "trusted commit")["sha"]
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        raise ValueError("invalid trusted revision")
    return commit


def trusted_inputs(
    root: Path, branch: str, api, *, base_sha: str | None = None
) -> dict[str, str]:
    """Bind all PR inputs to the unchanged default branch and its exact commit."""
    commit = trusted_commit(branch, api)
    if base_sha is not None and commit != base_sha:
        raise ValueError("pull request base changed")
    for path in INPUTS if base_sha else TRUSTED_FILES:
        remote = mapping(
            api(f"repos/{REPOSITORY}/contents/{path}?ref={commit}"), "trusted content"
        )
        content = base64.b64decode(remote["content"])
        if remote["encoding"] != "base64" or hashlib.sha256(
            content
        ).hexdigest() != digest(root / path):
            raise ValueError(f"trusted default-branch input differs: {path}")
    return {path: digest(root / path) for path in INPUTS}


def module(name: str, directory: Path = Path(__file__).parent):
    spec = importlib.util.spec_from_file_location(
        name.replace("-", "_"), directory / f"{name}.py"
    )
    assert spec is not None and spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


def validate_pair(
    root: Path, directory: Path, producer: dict, fresh: Path, context: dict
) -> None:
    """Recheck original identities, executed environments and measured coverage."""
    import coverage

    policy = module("check-coverage")
    artifacts = module("coverage-artifacts")
    expected = {k: producer[k] for k in ("commit", "run", "attempt")}
    expected.update(
        coverage=coverage.__version__,
        policy=digest(root / "tools/quality/pyproject.toml"),
    )
    for platform in ("linux", "windows"):
        folder = directory / platform
        before = load(folder / "environment-before.json")
        after = load(folder / "environment-after.json")
        current = load(fresh / f"{platform}.json")
        if {
            key: current.get(key) for key in ("commit", "run", "attempt", "platform")
        } != {
            "commit": context["sha"],
            "run": context["run"],
            "attempt": context["attempt"],
            "platform": platform,
        }:
            raise ValueError("fresh environment provenance differs")
        if (
            before != after
            or before["facts"] != current["facts"]
            or before["platform"] != platform
        ):
            raise ValueError(f"executed environment differs: {platform}")
        if {k: before[k] for k in expected if k in ("commit", "run", "attempt")} != {
            k: expected[k] for k in ("commit", "run", "attempt")
        }:
            raise ValueError("heavy environment provenance differs")
        if not mapping(before["facts"], "environment facts").get("image_version"):
            raise ValueError("missing hosted image identity")
        tests = load(folder / "tests.json")
        counts = [
            tests[k]
            for k in (
                "run",
                "skipped",
                "failures",
                "errors",
                "expected_failures",
                "unexpected_successes",
            )
        ]
        if (
            any(type(n) is not int or n < 0 for n in counts)
            or tests["run"] <= 0
            or tests["run"] <= tests["skipped"]
            or any(tests[k] for k in ("failures", "errors", "unexpected_successes"))
        ):
            raise ValueError("Python tests were not successful")
        shell = load(folder / "shell.json")
        expected_suites = artifacts.shell_suites(platform, root)
        if (
            shell.get("platform") != platform
            or not expected_suites
            or [s["command"] for s in shell["suites"]] != expected_suites
            or any(
                s["returncode"] != 0
                or s["seconds"] < 0
                or s.get("timed_out", False) is not False
                for s in shell["suites"]
            )
        ):
            raise ValueError("shell suites are incomplete or failed")
    combined = artifacts.combine(root, directory, expected_identity=expected)
    minimum = load(root / "tools/quality/versions.json")["policy"]["coverageFailUnder"]
    for report in (load(directory / "linux-rechecked.json"), combined):
        passed, message = policy.evaluate_report(report, minimum)
        if not passed:
            raise ValueError(message)


@contextmanager
def _packet_directory(parent: Path) -> Iterator[Path]:
    directory = tempfile.TemporaryDirectory(dir=parent)
    try:
        yield Path(directory.name)
    finally:
        # Windows can briefly retain delete-pending entries after a rename.
        for attempt in range(3):
            try:
                directory.cleanup()
                break
            except OSError as error:
                if getattr(error, "winerror", None) != 145 or attempt == 2:
                    raise
                time.sleep(0.01)


def verify(
    root: Path,
    context: dict,
    candidate: dict,
    fresh: Path,
    destination: Path,
    *,
    api=None,
    now: datetime | None = None,
) -> dict:
    """Emit one fail-closed decision; preserve the original packet unchanged."""
    from coverage.exceptions import CoverageException

    metadata = api or api_request
    try:
        if (
            context.get("pr_number")
            and context["event"] == "push"
            and context["ref"].startswith("refs/heads/")
        ):
            candidate = wait_for_pull(root, context, metadata, now)
        elif candidate.get("decision") == "full":
            return full(
                str(candidate.get("reason", "candidate requires full qualification"))
            )
        elif resolve(root, context, api=metadata, now=now) != candidate:
            raise ValueError("candidate disappeared or changed after selection")
        producer = candidate["producer"]
        pull = producer.get("pull_request")
        run = mapping(
            metadata(f"repos/{REPOSITORY}/actions/runs/{producer['run']}"), "producer"
        )
        if (
            run["status"] != "completed"
            or run["conclusion"] != "success"
            or producer_identity(run, context["sha"], producer["branch"], pull)
            != producer
        ):
            raise ValueError("producer changed after selection")
        inputs = trusted_inputs(
            root,
            pull["base"] if pull else producer["branch"],
            metadata,
            base_sha=pull["base_sha"] if pull else None,
        )
        artifact = mapping(
            metadata(
                f"repos/{REPOSITORY}/actions/artifacts/{candidate['artifact']['id']}"
            ),
            "artifact",
        )
        _check_artifact_size(artifact)
        if artifact.get("expired") is not False or any(
            artifact.get(k) != v for k, v in candidate["artifact"].items()
        ):
            raise ValueError("artifact disappeared or changed")
        archive = download_archive(
            f"repos/{REPOSITORY}/actions/artifacts/{artifact['id']}/zip",
            artifact["digest"],
            api=api,
        )
        with _packet_directory(destination.parent) as unpacked:
            with archive, zipfile.ZipFile(archive) as zipped:
                members = zipped.infolist()
                files = [member for member in members if not member.is_dir()]
                if (
                    {m.filename for m in files} != PACKET_FILES | {"packet.json"}
                    or len({m.filename for m in members}) != len(members)
                    or any(
                        m.filename not in {"linux/", "windows/"} or m.file_size
                        for m in members
                        if m.is_dir()
                    )
                    or sum(m.file_size for m in members) > ARCHIVE_LIMIT
                ):
                    raise ValueError("unexpected qualification archive members")
                for member in files:
                    path = unpacked / member.filename
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(zipped.read(member))
            packet = load(unpacked / "packet.json")
            if (
                packet.get("schema") != 1
                or packet.get("producer") != producer
                or packet.get("inputs") != inputs
                or packet.get("files")
                != {name: digest(unpacked / name) for name in sorted(PACKET_FILES)}
            ):
                raise ValueError("qualification packet provenance or files differ")
            validate_pair(root, unpacked, producer, fresh, context)
            if pull:
                repository = mapping(metadata(f"repos/{REPOSITORY}"), "repository")
                target = pull_binding(
                    repository, pull["number"], producer["branch"], metadata
                )
                if target != pull:
                    raise ValueError("pull request target changed")
                check_open_pull(metadata, pull, producer["branch"], context["sha"])
            shutil.copytree(unpacked, destination)
        return {
            "decision": "reuse",
            "reason": "original Linux and Windows qualification verified",
            "producer": producer,
        }
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
        zipfile.BadZipFile,
        CoverageException,
    ) as error:
        return full(str(error))


def _stage_measurements(source: Path, staging: Path) -> tuple[dict[str, str], int]:
    """Hash and bound the same bytes that will be validated and published."""
    remaining = ARCHIVE_LIMIT
    hashes = {}
    for name in sorted(PACKET_FILES):
        path = source / name
        _require_input(path)
        if path.stat().st_size > remaining:
            raise ValueError(f"qualification size limit exceeded by {name}")
        target = staging / name
        target.parent.mkdir(exist_ok=True)
        checksum = hashlib.sha256()
        with path.open("rb") as stream, target.open("xb") as output:
            while chunk := stream.read(min(64 * 1024, remaining + 1)):
                remaining -= len(chunk)
                if remaining < 0:
                    raise ValueError(f"qualification size limit exceeded by {name}")
                checksum.update(chunk)
                output.write(chunk)
        hashes[name] = checksum.hexdigest()
    return hashes, remaining


def _check_upload_size(directory: Path) -> None:
    """Model the uploader's DEFLATE ZIP before making the packet visible."""
    members = PACKET_FILES | {"packet.json", "linux/", "windows/"}
    with tempfile.TemporaryFile(dir=directory.parent) as stream:
        with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
            for name in sorted(members):
                archive.write(directory / name, name)
        # A streamed ZIP may carry ZIP64 end records and per-entry descriptors.
        streaming_overhead = 76 + 24 * len(members)
        if stream.tell() + streaming_overhead > ARCHIVE_LIMIT:
            raise ValueError("qualification archive exceeds size limit")


def seal(
    root: Path,
    context: dict,
    measurements: Path,
    fresh: Path,
    destination: Path,
    *,
    api=None,
) -> dict:
    """Prepare an original producer packet; never promote a consumer copy."""
    from coverage.exceptions import CoverageException

    api = api or api_request
    try:
        repository = mapping(api(f"repos/{REPOSITORY}"), "repository")
        default = repository["default_branch"]
        if not is_producer(root, context, default):
            return {"sealed": False, "reason": "not a qualification producer"}
        branch = default
        pull = None
        if context["event"] == "pull_request":
            event_pull = context["pull_request"]
            branch = event_pull["head"]["ref"]
            pull = pull_binding(repository, context["pr_number"], branch, api)
            check_pull(event_pull, pull, branch, context["sha"])
        run = mapping(
            api(f"repos/{REPOSITORY}/actions/runs/{context['run']}"), "producer"
        )
        producer = producer_identity(run, context["sha"], branch, pull)
        if (
            producer["run"] != context["run"]
            or producer["attempt"] != context["attempt"]
        ):
            raise ValueError("current producer provenance differs")
        inputs = trusted_inputs(
            root, default, api, base_sha=pull["base_sha"] if pull else None
        )
        destination.parent.mkdir(parents=True, exist_ok=True)
        with _packet_directory(destination.parent) as staging:
            hashes, remaining = _stage_measurements(measurements, staging)
            packet = {
                "schema": 1,
                "producer": producer,
                "inputs": inputs,
                "files": hashes,
            }
            metadata = (json.dumps(packet, sort_keys=True) + "\n").encode("utf-8")
            if len(metadata) > remaining:
                raise ValueError("qualification size limit exceeded by packet.json")
            validate_pair(root, staging, producer, fresh, context)
            # Keep recomputed reports outside the original two OS measurements.
            sealed = staging / "packet"
            sealed.mkdir()
            for platform in ("linux", "windows"):
                (staging / platform).rename(sealed / platform)
            (sealed / "packet.json").write_bytes(metadata)
            _check_upload_size(sealed)
            if destination.exists() or destination.is_symlink():
                raise FileExistsError(
                    f"qualification destination exists: {destination}"
                )
            sealed.rename(destination)
        return {"sealed": True, "reason": "full producer pair sealed"}
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        subprocess.SubprocessError,
        CoverageException,
    ) as error:
        return {"sealed": False, "reason": str(error)}


def context_from_environment() -> dict:
    event = load(Path(os.environ["GITHUB_EVENT_PATH"]))
    return {
        "repository": os.environ["GITHUB_REPOSITORY"],
        "sha": os.environ["AUDIT_COMMIT_SHA"],
        "run": os.environ["GITHUB_RUN_ID"],
        "attempt": os.environ["GITHUB_RUN_ATTEMPT"],
        "event": os.environ["GITHUB_EVENT_NAME"],
        "ref": os.environ["GITHUB_REF"],
        "action": event.get("action", ""),
        "pull_request": event.get("pull_request"),
        "pr_number": (
            event.get("number")
            if os.environ["GITHUB_EVENT_NAME"] == "pull_request"
            else os.environ.get("QUALIFICATION_PR_NUMBER", "")
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("resolve", "verify", "seal"):
        sub = commands.add_parser(command)
        sub.add_argument("--output", type=Path, required=True)
        if command != "resolve":
            sub.add_argument("--fresh", type=Path, required=True)
            sub.add_argument("--destination", type=Path, required=True)
            sub.add_argument(
                "--candidate" if command == "verify" else "--measurements",
                type=Path,
                required=True,
            )
    args = parser.parse_args(argv)
    try:
        context = context_from_environment()
        root = Path.cwd()
        if args.command == "resolve":
            result = resolve(root, context)
        elif args.command == "verify":
            try:
                candidate = load(args.candidate)
            except (OSError, ValueError):
                candidate = full("candidate is missing or invalid")
            result = verify(root, context, candidate, args.fresh, args.destination)
        else:
            result = seal(
                root, context, args.measurements, args.fresh, args.destination
            )
        args.output.write_text(
            json.dumps(result, sort_keys=True) + "\n", encoding="utf-8"
        )
        output = os.environ.get("GITHUB_OUTPUT")
        if output:
            key = "sealed" if args.command == "seal" else "decision"
            value = (
                "candidate"
                if args.command == "resolve" and "producer" in result
                else str(result[key]).lower()
            )
            with Path(output).open("a", encoding="utf-8") as stream:
                stream.write(f"{key}={value}\n")
        print(json.dumps(result, sort_keys=True))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(f"qualification: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
