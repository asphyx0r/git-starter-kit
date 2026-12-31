#!/usr/bin/env python3
"""Verify that every expected push or release workflow run succeeded."""

from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Never
from urllib.parse import urlencode

VERSION = "v1.0.0"
REPOSITORY_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SHA_PATTERN = re.compile(r"^[0-9a-fA-F]{40}$")
REF_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/+-]*$")
MAX_QUERY_TIMEOUT_SECONDS = 30


class VerificationError(Exception):
    """Report an invalid request or an unsuccessful audit run."""


class CliArgumentParser(argparse.ArgumentParser):
    """Return repository-standard exit code one for invalid arguments."""

    def error(self, message: str) -> Never:
        raise VerificationError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = CliArgumentParser(
        description=("Wait for the exact workflow runs required for a release SHA.")
    )
    parser.add_argument(
        "--version",
        action="version",
        version=VERSION,
        help="show version and exit",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="show the read-only verification plan without querying GitHub",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="show timestamped polling details",
    )
    parser.add_argument(
        "--repository",
        required=True,
        metavar="OWNER/REPO",
        help="GitHub repository containing the workflow runs",
    )
    parser.add_argument(
        "--workflow-id",
        action="append",
        dest="workflow_ids",
        required=True,
        type=int,
        metavar="ID",
        help="resolved numeric workflow identifier, repeat for each required workflow",
    )
    parser.add_argument(
        "--event",
        choices=("push", "release"),
        default="push",
        help="required GitHub event; default: push",
    )
    parser.add_argument(
        "--sha",
        required=True,
        metavar="SHA",
        help="exact 40-character target commit SHA",
    )
    parser.add_argument(
        "--ref",
        action="append",
        dest="refs",
        required=True,
        metavar="REF",
        help="expected head branch or tag; repeat for every required run",
    )
    parser.add_argument(
        "--created-after",
        required=True,
        metavar="UTC",
        help="inclusive UTC lower bound in YYYY-MM-DDTHH:MM:SSZ format",
    )
    parser.add_argument(
        "--timeout-seconds",
        type=int,
        default=600,
        metavar="SECONDS",
        help="maximum wait time; default: 600",
    )
    parser.add_argument(
        "--poll-seconds",
        type=int,
        default=5,
        metavar="SECONDS",
        help="poll interval; default: 5",
    )
    return parser


def _parse_created_after(value: str) -> datetime:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise VerificationError(
            "--created-after must use YYYY-MM-DDTHH:MM:SSZ."
        ) from error
    return parsed.replace(tzinfo=UTC)


def _validate_ref(ref_name: str) -> None:
    if (
        not REF_PATTERN.fullmatch(ref_name)
        or ".." in ref_name
        or "//" in ref_name
        or ref_name.endswith(("/", "."))
        or "/." in ref_name
    ):
        raise VerificationError(f"Invalid expected ref: {ref_name}")


def _validate_args(args: argparse.Namespace) -> datetime:
    if not REPOSITORY_PATTERN.fullmatch(args.repository):
        raise VerificationError("--repository must use the OWNER/REPO format.")
    if any(identifier <= 0 for identifier in args.workflow_ids):
        raise VerificationError("--workflow-id must be positive.")
    if len(args.workflow_ids) != len(set(args.workflow_ids)):
        raise VerificationError("Each --workflow-id value must be unique.")
    if not SHA_PATTERN.fullmatch(args.sha):
        raise VerificationError("--sha must contain exactly 40 hexadecimal characters.")
    if args.timeout_seconds < 0:
        raise VerificationError("--timeout-seconds must not be negative.")
    if args.poll_seconds < 0:
        raise VerificationError("--poll-seconds must not be negative.")
    if args.timeout_seconds > 0 and args.poll_seconds == 0:
        raise VerificationError(
            "--poll-seconds must be positive when waiting is enabled."
        )

    if len(args.refs) != len(set(args.refs)):
        raise VerificationError("Each --ref value must be unique.")
    for ref_name in args.refs:
        _validate_ref(ref_name)

    return _parse_created_after(args.created_after)


def _write_verbose(enabled: bool, message: str) -> None:
    if not enabled:
        return
    timestamp = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S")
    print(f"{timestamp} {message}", file=sys.stderr)


def _query_runs(
    repository: str,
    sha: str,
    timeout_seconds: float = MAX_QUERY_TIMEOUT_SECONDS,
    event: str = "push",
) -> list[dict[str, Any]]:
    gh_command = shutil.which("gh")
    if gh_command is None:
        raise VerificationError("gh is required to inspect GitHub Actions runs.")

    query = urlencode(
        {
            "head_sha": sha,
            "event": event,
            "per_page": 100,
        }
    )
    endpoint = f"repos/{repository}/actions/runs?{query}"
    try:
        completed = subprocess.run(
            [gh_command, "api", "--paginate", "--slurp", endpoint],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=timeout_seconds,
        )
    except subprocess.TimeoutExpired as error:
        detail = error.stderr or error.stdout or "no diagnostic output"
        if isinstance(detail, bytes):
            detail = detail.decode("utf-8", errors="replace")
        raise VerificationError(
            "GitHub Actions query timed out after "
            f"{timeout_seconds:g} seconds: {detail.strip()}"
        ) from error
    if completed.returncode != 0:
        detail = completed.stderr.strip() or completed.stdout.strip()
        raise VerificationError(f"GitHub Actions query failed: {detail}")

    try:
        payload = json.loads(completed.stdout)
        pages = payload if isinstance(payload, list) else [payload]
        workflow_runs = []
        for page in pages:
            if not isinstance(page, dict) or not isinstance(
                page.get("workflow_runs"),
                list,
            ):
                raise TypeError
            workflow_runs.extend(page["workflow_runs"])
    except (json.JSONDecodeError, KeyError, TypeError) as error:
        raise VerificationError(
            "GitHub Actions returned an invalid workflow-runs response."
        ) from error
    return workflow_runs


def _parse_run_time(run: dict[str, Any]) -> datetime:
    created_at = run.get("created_at")
    if not isinstance(created_at, str):
        raise VerificationError("An applicable workflow run has no created_at value.")
    try:
        parsed = datetime.strptime(created_at, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError as error:
        raise VerificationError(
            f"Workflow run has an invalid created_at value: {created_at}"
        ) from error
    return parsed.replace(tzinfo=UTC)


def _select_applicable_runs(
    workflow_runs: Sequence[dict[str, Any]],
    workflow_ids: Sequence[int],
    sha: str,
    expected_refs: Sequence[str],
    created_after: datetime,
    event: str = "push",
) -> dict[int, dict[str, list[dict[str, Any]]]]:
    selected: dict[int, dict[str, list[dict[str, Any]]]] = {
        identifier: {ref_name: [] for ref_name in expected_refs}
        for identifier in workflow_ids
    }
    for run in workflow_runs:
        workflow_id = run.get("workflow_id")
        if type(workflow_id) is not int or workflow_id not in selected:
            continue
        ref_name = run.get("head_branch")
        if not isinstance(ref_name, str) or ref_name not in selected[workflow_id]:
            continue
        if run.get("event") != event or run.get("head_sha") != sha:
            continue
        if _parse_run_time(run) < created_after:
            continue
        selected[workflow_id][ref_name].append(run)
    return selected


def _run_summary(run: dict[str, Any]) -> str:
    return (
        f"run_id={run.get('id')} attempt={run.get('run_attempt')} "
        f"status={run.get('status')} conclusion={run.get('conclusion')} "
        f"url={run.get('html_url')}"
    )


def _evaluate_runs(
    selected: dict[str, list[dict[str, Any]]],
    label: str = "Repository audit",
) -> tuple[bool, list[str]]:
    pending: list[str] = []
    for ref_name, runs in selected.items():
        if len(runs) > 1:
            raise VerificationError(
                f"Multiple applicable {label} runs found for {ref_name}."
            )
        if not runs:
            pending.append(ref_name)
            continue

        run = runs[0]
        if run.get("status") != "completed":
            pending.append(ref_name)
            continue
        if run.get("conclusion") != "success":
            raise VerificationError(
                f"{label} failed for {ref_name}: {_run_summary(run)}"
            )
    return not pending, pending


def _workflow_label(
    workflow_ids: Sequence[int], event: str, identifier: int | None = None
) -> str:
    if event == "push" and len(workflow_ids) == 1:
        return "Repository audit"
    if identifier is None and len(workflow_ids) > 1:
        return "required workflow"
    return f"Workflow {identifier if identifier is not None else workflow_ids[0]}"


def _wait_for_runs(
    repository: str,
    workflow_ids: Sequence[int],
    sha: str,
    expected_refs: Sequence[str],
    created_after: datetime,
    timeout_seconds: int,
    poll_seconds: int,
    verbose: bool,
    query_runs: Callable[[str, str], list[dict[str, Any]]] | None = None,
    event: str = "push",
) -> dict[int, dict[str, dict[str, Any]]]:
    label = _workflow_label(workflow_ids, event)
    pending = list(expected_refs)
    deadline = time.monotonic() + timeout_seconds
    while True:
        if timeout_seconds == 0:
            query_timeout: float = MAX_QUERY_TIMEOUT_SECONDS
        else:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise VerificationError(
                    f"Timed out waiting for {label} runs: {', '.join(pending)}"
                )
            query_timeout = min(MAX_QUERY_TIMEOUT_SECONDS, remaining)

        if query_runs is None:
            workflow_runs = _query_runs(repository, sha, query_timeout, event)
        else:
            workflow_runs = query_runs(repository, sha)
        selected = _select_applicable_runs(
            workflow_runs,
            workflow_ids,
            sha,
            expected_refs,
            created_after,
            event,
        )
        # Recheck prior successes in the same snapshot as the remaining runs.
        pending = []
        verified = {}
        for identifier, by_ref in selected.items():
            workflow_label = _workflow_label(workflow_ids, event, identifier)
            complete, waiting = _evaluate_runs(by_ref, workflow_label)
            if complete:
                verified[identifier] = {ref: runs[0] for ref, runs in by_ref.items()}
            elif len(workflow_ids) == 1:
                pending.extend(waiting)
            else:
                pending.append(f"{workflow_label} ({', '.join(waiting)})")
        if not pending:
            return verified

        if time.monotonic() >= deadline:
            missing = ", ".join(pending)
            raise VerificationError(f"Timed out waiting for {label} runs: {missing}")

        _write_verbose(verbose, f"Waiting for {label}: {', '.join(pending)}")
        time.sleep(min(poll_seconds, max(0.0, deadline - time.monotonic())))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    try:
        args = parser.parse_args(argv)
        created_after = _validate_args(args)
        label = _workflow_label(args.workflow_ids, args.event)
        if args.dry_run:
            print(
                f"Would verify {label} {args.event} runs: "
                f"repository={args.repository} workflow_id={','.join(map(str, args.workflow_ids))} "
                f"sha={args.sha} refs={','.join(args.refs)} "
                f"created_after={args.created_after}"
            )
            return 0

        verified = _wait_for_runs(
            repository=args.repository,
            workflow_ids=args.workflow_ids,
            sha=args.sha.lower(),
            expected_refs=args.refs,
            created_after=created_after,
            timeout_seconds=args.timeout_seconds,
            poll_seconds=args.poll_seconds,
            verbose=args.verbose,
            event=args.event,
        )
    except VerificationError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    for identifier, by_ref in verified.items():
        workflow_label = _workflow_label(args.workflow_ids, args.event, identifier)
        for ref_name, run in by_ref.items():
            print(f"{workflow_label} succeeded for {ref_name}: {_run_summary(run)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
