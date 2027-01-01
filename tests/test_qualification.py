"""Exercise qualification provenance with a controlled Actions API."""

from __future__ import annotations

import copy
import base64
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
import importlib.util
import hashlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from coverage import CoverageData


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools/quality/qualification.py"
NOW = datetime(2026, 10, 16, 12, tzinfo=UTC)
SHA = "a" * 40


class QualificationTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), "qualification protocol is missing")
        spec = importlib.util.spec_from_file_location("qualification", SCRIPT)
        self.q = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.q)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / ".starter-kit-project.json").write_text(
            '{"repositoryRole":"source"}', encoding="utf-8"
        )
        self.context = {
            "repository": "asphyx0r/git-starter-kit",
            "sha": SHA,
            "event": "push",
            "ref": "refs/tags/v1.2.3",
            "action": "",
            "run": "50",
            "attempt": "1",
        }
        self.run = {
            "id": 40,
            "run_attempt": 2,
            "workflow_id": 7,
            "head_sha": SHA,
            "head_branch": "main",
            "event": "push",
            "path": ".github/workflows/repository-audit.yml",
            "repository": {"full_name": "asphyx0r/git-starter-kit"},
            "head_repository": {"full_name": "asphyx0r/git-starter-kit"},
            "status": "completed",
            "conclusion": "success",
            "created_at": "2026-10-15T12:00:00Z",
        }
        self.runs = [self.run]
        self.artifact = {
            "id": 71,
            "name": f"qualification-{SHA}-40-2",
            "expired": False,
            "digest": "sha256:" + "b" * 64,
            "workflow_run": {"id": 40, "head_sha": SHA},
        }
        self.artifacts = [self.artifact]

    def api(self, endpoint, *, binary=False):
        self.assertFalse(binary)
        if endpoint.endswith("/git-starter-kit"):
            return {"default_branch": "main"}
        if endpoint.endswith("/workflows/repository-audit.yml"):
            return {"id": 7, "path": ".github/workflows/repository-audit.yml"}
        if "/runs?" in endpoint:
            return [{"workflow_runs": self.runs}]
        if endpoint.endswith("/artifacts?per_page=100"):
            return [{"artifacts": self.artifacts}]
        if endpoint.endswith("/runs/40"):
            return self.run
        if endpoint.endswith("/artifacts/71"):
            return self.artifact
        self.fail(f"unexpected API request: {endpoint}")

    def resolve(self):
        return self.q.resolve(self.root, self.context, api=self.api, now=NOW)

    def test_selects_exact_successful_default_branch_producer(self):
        candidate = self.resolve()
        self.assertEqual(candidate["producer"]["run"], "40")
        self.assertEqual(candidate["producer"]["attempt"], "2")
        self.assertEqual(candidate["artifact"]["id"], 71)
        self.assertEqual(candidate["producer"]["created_at"], self.run["created_at"])

    def test_artifact_size_checked_before_download_when_available(self):
        self.artifact["size_in_bytes"] = self.q.ARCHIVE_LIMIT
        self.assertIn("producer", self.resolve())
        for size in (self.q.ARCHIVE_LIMIT + 1, 0, True, "123"):
            with self.subTest(size=size):
                self.artifact["size_in_bytes"] = size
                self.assertEqual(self.resolve()["decision"], "full")

    def test_malformed_full_candidate_still_selects_common_full(self):
        result = self.q.verify(
            self.root,
            self.context,
            {"decision": "full"},
            self.root / "fresh",
            self.root / "verified",
            api=self.api,
        )
        self.assertEqual(result["decision"], "full")

    def test_newer_failed_or_pending_run_never_falls_back_to_older_green(self):
        for status, conclusion in (("completed", "failure"), ("in_progress", None)):
            with self.subTest(status=status):
                self.runs = [
                    self.run,
                    {
                        **self.run,
                        "id": 41,
                        "status": status,
                        "conclusion": conclusion,
                        "created_at": "2026-10-16T11:00:00Z",
                    },
                ]
                self.assertEqual(self.resolve()["decision"], "full")

    def test_rejects_wrong_sha_origin_path_workflow_and_expired_run(self):
        for key, value in (
            ("head_sha", "c" * 40),
            ("workflow_id", 8),
            ("path", ".github/workflows/other.yml"),
            ("head_repository", {"full_name": "other/fork"}),
            ("repository", {"full_name": "other/fork"}),
            ("created_at", "2026-10-08T12:00:00Z"),
            ("created_at", "2026-10-17T12:00:00Z"),
        ):
            with self.subTest(key=key), mock.patch.dict(self.run, {key: value}):
                self.assertEqual(self.resolve()["decision"], "full")

    def test_ordinary_events_consumers_and_noncanonical_repositories_are_full(self):
        for change in (
            {"event": "pull_request"},
            {"event": "workflow_dispatch"},
            {"ref": "refs/heads/main"},
            {"ref": "refs/heads/codex/release-preflight-x"},
            {"ref": "refs/tags/v01.2.3"},
            {"repository": "other/project"},
            {"event": "release", "action": "edited"},
        ):
            with self.subTest(change=change), mock.patch.dict(self.context, change):
                self.assertEqual(self.resolve()["decision"], "full")
        (self.root / ".starter-kit-project.json").write_text(
            '{"repositoryRole":"project"}', encoding="utf-8"
        )
        self.assertEqual(self.resolve()["decision"], "full")

    def test_release_published_can_select_but_never_produce(self):
        self.context.update(event="release", action="published")
        self.assertIn("producer", self.resolve())
        self.assertFalse(self.q.is_producer(self.root, self.context, "main"))

    def test_missing_duplicate_expired_or_unbound_artifact_is_full(self):
        for artifacts in (
            [],
            [self.artifact, self.artifact],
            [{**self.artifact, "expired": True}],
            [{**self.artifact, "digest": None}],
            [{**self.artifact, "workflow_run": {"id": 39, "head_sha": SHA}}],
        ):
            with self.subTest(artifacts=artifacts):
                self.artifacts = artifacts
                self.assertEqual(self.resolve()["decision"], "full")

    def test_ambiguous_latest_and_api_error_are_full(self):
        self.runs = [self.run, {**self.run, "id": 41}]
        self.assertEqual(self.resolve()["decision"], "full")
        with mock.patch.object(self.q, "api_request", side_effect=OSError("offline")):
            self.assertEqual(
                self.q.resolve(self.root, self.context, now=NOW)["decision"], "full"
            )

    def test_verify_lost_or_replaced_candidate_falls_back_both_operating_systems(self):
        candidate = self.resolve()
        for key, value in (("digest", "sha256:" + "d" * 64), ("expired", True)):
            with self.subTest(key=key), mock.patch.dict(self.artifact, {key: value}):
                decision = self.q.verify(
                    self.root,
                    self.context,
                    candidate,
                    self.root / "fresh",
                    self.root / "verified",
                    api=self.api,
                    now=NOW,
                )
                self.assertEqual(decision["decision"], "full")
                self.assertNotIn("linux", decision)

    def test_full_decision_contains_no_refreshable_producer_identity(self):
        result = self.q.verify(
            self.root,
            self.context,
            {"decision": "full", "reason": "no proof"},
            self.root / "fresh",
            self.root / "verified",
            api=self.api,
            now=NOW,
        )
        self.assertEqual(result, {"decision": "full", "reason": "no proof"})

    def test_verify_rechecks_exact_run_after_paginated_selection(self):
        candidate = self.resolve()

        def changed_run(endpoint, *, binary=False):
            if endpoint.endswith("/runs/40"):
                return {**self.run, "run_attempt": 3, "status": "in_progress"}
            return self.api(endpoint, binary=binary)

        result = self.q.verify(
            self.root,
            self.context,
            candidate,
            self.root / "fresh",
            self.root / "verified",
            api=changed_run,
            now=NOW,
        )
        self.assertEqual(result["decision"], "full")
        self.assertIn("producer changed", result["reason"])

    def test_seven_day_boundary_is_inclusive_without_renewal(self):
        with mock.patch.dict(self.run, {"created_at": "2026-10-09T12:00:00Z"}):
            self.assertIn("producer", self.resolve())
            result = self.q.resolve(
                self.root, self.context, api=self.api, now=NOW + timedelta(seconds=1)
            )
            self.assertEqual(result["decision"], "full")

    def test_cli_distinguishes_candidate_from_verified_reuse_and_full(self):
        event = self.root / "event.json"
        event.write_text('{"action":"published"}')
        output = self.root / "result.json"
        github_output = self.root / "outputs"
        self.run["created_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        environment = {
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_REPOSITORY": self.context["repository"],
            "AUDIT_COMMIT_SHA": SHA,
            "GITHUB_RUN_ID": "50",
            "GITHUB_RUN_ATTEMPT": "1",
            "GITHUB_EVENT_NAME": "release",
            "GITHUB_REF": "refs/tags/v1.2.3",
            "GITHUB_OUTPUT": str(github_output),
        }
        with (
            mock.patch.dict(os.environ, environment),
            mock.patch.object(Path, "cwd", return_value=self.root),
            mock.patch.object(self.q, "api_request", side_effect=self.api),
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(self.q.main(["resolve", "--output", str(output)]), 0)
            self.assertEqual(github_output.read_text(), "decision=candidate\n")
            self.assertNotIn("decision", json.loads(output.read_text()))
            with mock.patch.dict(self.run, {"conclusion": "failure"}):
                self.assertEqual(self.q.main(["resolve", "--output", str(output)]), 0)
                self.assertEqual(json.loads(output.read_text())["decision"], "full")
            self.assertEqual(
                self.q.main(
                    [
                        "verify",
                        "--candidate",
                        str(self.root / "absent.json"),
                        "--fresh",
                        str(self.root / "fresh"),
                        "--destination",
                        str(self.root / "verified"),
                        "--output",
                        str(output),
                    ]
                ),
                0,
            )
            self.assertEqual(json.loads(output.read_text())["decision"], "full")
            self.assertEqual(
                self.q.main(
                    [
                        "seal",
                        "--measurements",
                        str(self.root / "measurements"),
                        "--fresh",
                        str(self.root / "fresh"),
                        "--destination",
                        str(self.root / "sealed"),
                        "--output",
                        str(output),
                    ]
                ),
                0,
            )
        self.assertEqual(
            github_output.read_text(),
            "decision=candidate\ndecision=full\ndecision=full\nsealed=false\n",
        )
        with (
            mock.patch.dict(
                os.environ, {"GITHUB_EVENT_PATH": str(self.root / "missing")}
            ),
            redirect_stderr(io.StringIO()) as error,
        ):
            self.assertEqual(self.q.main(["resolve", "--output", str(output)]), 1)
        self.assertIn("qualification:", error.getvalue())
        result = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("{resolve,verify,seal}", result.stdout)

    def test_archive_transport_stops_after_first_excess_byte(self):
        source = io.BytesIO(b"123456789extra")
        with (
            mock.patch.object(self.q, "ARCHIVE_LIMIT", 8),
            mock.patch.object(self.q, "module") as loader,
        ):
            scope = loader.return_value.ProcessScope.return_value
            scope.__enter__.return_value.process.stdout = source
            with self.assertRaisesRegex(ValueError, "size limit"):
                self.q.download_archive("repos/owner/repo/artifacts/1/zip", "unused")
            self.assertEqual(source.tell(), 9)
            scope.__exit__.assert_called_once()

    def test_api_transport_is_get_only_bounded_and_preserves_binary(self):
        payload = subprocess.CompletedProcess([], 0, stdout=b'[{"workflow_runs": []}]')
        with mock.patch.object(subprocess, "run", return_value=payload) as process:
            self.assertEqual(
                self.q.api_request("repos/owner/repo/runs?per_page=100"),
                [{"workflow_runs": []}],
            )
            self.assertEqual(
                process.call_args.args[0],
                [
                    "gh",
                    "api",
                    "--paginate",
                    "--slurp",
                    "repos/owner/repo/runs?per_page=100",
                ],
            )
            self.assertEqual(process.call_args.kwargs["timeout"], 60)
        archive = b"\x00\xff" * 32768 + b"\r\n"
        endpoint = "repos/owner/repo/artifacts/1/zip"
        expected = "sha256:" + hashlib.sha256(archive).hexdigest()
        with (
            mock.patch.object(self.q, "ARCHIVE_LIMIT", len(archive)),
            mock.patch.object(self.q, "module") as loader,
        ):
            scope = loader.return_value.ProcessScope.return_value.__enter__.return_value
            scope.process.stdout = io.BytesIO(archive)
            scope.process.wait.return_value = 0
            scope.expired.is_set.return_value = False
            self.assertEqual(
                self.q.download_archive(endpoint, expected).read(), archive
            )
            loader.return_value.ProcessScope.assert_called_once_with(
                ["gh", "api", endpoint],
                timeout=60,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )

    def test_archive_transport_rejects_timeout_or_failed_command(self):
        for expired, failure in (
            (True, subprocess.TimeoutExpired),
            (False, subprocess.CalledProcessError),
        ):
            with (
                self.subTest(expired=expired),
                mock.patch.object(self.q, "module") as loader,
            ):
                scope = loader.return_value.ProcessScope.return_value
                running = scope.__enter__.return_value
                running.process.stdout = io.BytesIO(b"partial")
                running.process.wait.return_value = 1
                running.expired.is_set.return_value = expired
                with self.assertRaises(failure):
                    self.q.download_archive(
                        "repos/owner/repo/artifacts/1/zip", "unused"
                    )
                scope.__exit__.assert_called_once()

    def test_invalid_json_types_links_and_api_pages_are_rejected(self):
        path = self.root / "value.json"
        path.write_text("[]")
        with self.assertRaises(ValueError):
            self.q.load(path)
        with (
            mock.patch.object(Path, "is_symlink", return_value=True),
            self.assertRaises(ValueError),
        ):
            self.q.digest(path)
        for pages in ({}, [None], [{"workflow_runs": {}}], [{"workflow_runs": [None]}]):
            with self.subTest(pages=pages), self.assertRaises(ValueError):
                self.q.items(pages, "workflow_runs")
        for event in ("pull_request", "workflow_dispatch"):
            with mock.patch.dict(self.run, {"event": event}):
                self.assertEqual(self.resolve()["decision"], "full")
        self.runs = []
        self.assertEqual(self.resolve()["decision"], "full")


class QualificationPacketTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("packet_qualification", SCRIPT)
        self.q = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.q)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.measurements = self.root / "measurements"
        self.fresh = self.root / "fresh"
        self.fresh.mkdir()
        self.packet = self.root / "packet"
        suites = [
            "test_repository_audit.sh",
            "test_agent_rules_transfer.sh",
            "test_quality_hooks.sh",
            "test_quality_pre_commit.sh",
            "test_commit_message_validation.sh",
            "test_quality_pre_push.sh",
            "test_additional.sh",
        ]
        (self.root / "tests").mkdir()
        for suite in suites:
            (self.root / "tests" / suite).touch()
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True, timeout=15)
        subprocess.run(["git", "add", "tests"], cwd=self.root, check=True, timeout=15)
        (self.root / "tests/test_untracked.sh").touch()
        self.context = {
            "repository": "asphyx0r/git-starter-kit",
            "sha": SHA,
            "event": "push",
            "ref": "refs/heads/main",
            "action": "",
            "run": "40",
            "attempt": "2",
        }
        for path in self.q.INPUTS:
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                "def flag(value):\n    if value:\n        return 1\n    return 0\n"
                if path.endswith(".py")
                else "fixture\n",
                encoding="utf-8",
            )
        (self.root / ".starter-kit-project.json").write_text(
            '{"repositoryRole":"source"}'
        )
        (self.root / "tools/quality/versions.json").write_text(
            json.dumps(
                {"python": {"coverage": "7.16.2"}, "policy": {"coverageFailUnder": 85}}
            )
        )
        (self.root / "tools/quality/pyproject.toml").write_text(
            '[tool.coverage.run]\nbranch = true\nrelative_files = true\nsource = ["tools"]\n'
        )
        (self.root / "tests/test_example.py").touch()
        subprocess.run(
            ["git", "add", "tools", "tests/test_example.py"],
            cwd=self.root,
            check=True,
            timeout=15,
        )
        self.run = {
            "id": 40,
            "run_attempt": 2,
            "workflow_id": 7,
            "head_sha": SHA,
            "head_branch": "main",
            "event": "push",
            "path": ".github/workflows/repository-audit.yml",
            "repository": {"full_name": self.context["repository"]},
            "head_repository": {"full_name": self.context["repository"]},
            "status": "completed",
            "conclusion": "success",
            "created_at": "2026-10-15T12:00:00Z",
        }
        self.artifact = {
            "id": 71,
            "name": f"qualification-{SHA}-40-2",
            "expired": False,
            "workflow_run": {"id": 40, "head_sha": SHA},
            "digest": "",
        }
        self.environment = mock.patch.dict(
            os.environ,
            {"AUDIT_COMMIT_SHA": SHA, "GITHUB_RUN_ID": "40", "GITHUB_RUN_ATTEMPT": "2"},
        )
        self.environment.start()
        self.addCleanup(self.environment.stop)
        artifacts = self.q.module("coverage-artifacts")
        artifacts.write_json(
            self.root / "tests.json",
            {
                "run": 6,
                "skipped": 1,
                "failures": 0,
                "errors": 0,
                "expected_failures": 0,
                "unexpected_successes": 0,
                "seconds": 2.0,
                "suites": {"tests/test_example.py": {"run": 6, "skipped": 1}},
            },
        )
        for platform in ("linux", "windows"):
            raw = self.root / ("raw-" + platform)
            data = CoverageData(basename=str(raw))
            arcs = [(-1, 1), (1, -1), (-1, 2), (2, 3), (3, -1), (2, 4), (4, -1)]
            data.add_arcs(
                {
                    path.relative_to(self.root).as_posix(): arcs
                    for path in (self.root / "tools").rglob("*.py")
                }
            )
            data.write()
            data.close(force=True)
            folder = self.measurements / platform
            artifacts.export(self.root, raw, folder, platform)
            measured, _ = artifacts.read_data(raw, self.root)
            artifacts.coverage_report(self.root, [measured], folder / "coverage.json")
            measured.close(force=True)
            facts = {
                "commit": SHA,
                "run": "40",
                "attempt": "2",
                "platform": platform,
                "facts": {
                    "image_version": "20261015.1",
                    "python": "3.11.15" if platform == "linux" else "3.14.8",
                    "tools": {"coverage": "7.16.2"},
                },
            }
            for name in ("environment-before.json", "environment-after.json"):
                artifacts.write_json(folder / name, facts)
            artifacts.write_json(self.fresh / f"{platform}.json", facts)
            artifacts.write_json(
                folder / "shell.json",
                {
                    "platform": platform,
                    "suites": [
                        {"command": command, "returncode": 0, "seconds": 1.0}
                        for command in (
                            [["bash", f"tests/{suite}"] for suite in suites]
                            if platform == "linux"
                            else [
                                [
                                    "bash",
                                    "tests/test_quality_pre_commit.sh",
                                    "--windows",
                                ],
                                ["bash", "tests/test_quality_pre_push.sh", "--windows"],
                            ]
                        )
                    ],
                },
            )
            (folder / "shell.log").write_text("real shell output fixture\n")
        sealed = self.q.seal(
            self.root,
            self.context,
            self.measurements,
            self.fresh,
            self.packet,
            api=self.api,
        )
        self.assertTrue(sealed["sealed"], sealed)
        self.context.update(ref="refs/tags/v1.2.3", run="50", attempt="1")
        for platform in ("linux", "windows"):
            path = self.fresh / f"{platform}.json"
            current = self.q.load(path)
            current.update(run="50", attempt="1")
            artifacts.write_json(path, current)
        self.archive()

    def api(self, endpoint, *, binary=False):
        if endpoint.endswith("/git-starter-kit"):
            return {"default_branch": "main"}
        if "/commits?" in endpoint:
            return [{"sha": "f" * 40}]
        if "/contents/" in endpoint:
            path = endpoint.split("/contents/", 1)[1].split("?", 1)[0]
            return {
                "encoding": "base64",
                "content": base64.b64encode((self.root / path).read_bytes()).decode(),
            }
        if endpoint.endswith("/runs/40"):
            return self.run
        if endpoint.endswith("/workflows/repository-audit.yml"):
            return {"id": 7, "path": ".github/workflows/repository-audit.yml"}
        if "/runs?" in endpoint:
            return [{"workflow_runs": [self.run]}]
        if endpoint.endswith("/artifacts?per_page=100"):
            return [{"artifacts": [self.artifact]}]
        if endpoint.endswith("/artifacts/71"):
            return self.artifact
        if endpoint.endswith("/artifacts/71/zip"):
            self.assertTrue(binary)
            return self.archive_bytes
        self.fail(endpoint)

    def archive(self, *, rehash=False, compression=zipfile.ZIP_STORED):
        if rehash:
            packet = self.q.load(self.packet / "packet.json")
            packet["files"] = {
                name: self.q.digest(self.packet / name)
                for name in sorted(self.q.PACKET_FILES)
            }
            (self.packet / "packet.json").write_text(json.dumps(packet))
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=compression) as zipped:
            for path in self.packet.rglob("*"):
                if path.is_file():
                    zipped.write(path, path.relative_to(self.packet).as_posix())
        self.archive_bytes = output.getvalue()
        self.artifact["digest"] = (
            "sha256:" + hashlib.sha256(self.archive_bytes).hexdigest()
        )

    def verify(self):
        candidate = self.q.resolve(self.root, self.context, api=self.api, now=NOW)
        return self.q.verify(
            self.root,
            self.context,
            candidate,
            self.fresh,
            self.root / "verified",
            api=self.api,
            now=NOW,
        )

    def reseal(self, destination):
        fresh = self.root / "producer-fresh"
        fresh.mkdir(exist_ok=True)
        for platform in ("linux", "windows"):
            (fresh / f"{platform}.json").write_bytes(
                (self.packet / platform / "environment-before.json").read_bytes()
            )
        return self.q.seal(
            self.root,
            {**self.context, "ref": "refs/heads/main", "run": "40", "attempt": "2"},
            self.measurements,
            fresh,
            destination,
            api=self.api,
        )

    def prepare_pull(self):
        repository = {"id": 13, "full_name": self.q.REPOSITORY}
        self.pull = {
            "number": 17,
            "state": "open",
            "head": {"ref": "feature/test", "sha": SHA, "repo": repository},
            "base": {"ref": "main", "sha": "f" * 40, "repo": repository},
        }
        self.run.update(
            event="pull_request",
            head_branch="feature/test",
            repository=repository,
            head_repository=repository,
            pull_requests=[copy.deepcopy(self.pull)],
        )
        self.pull_context = {
            **self.context,
            "event": "pull_request",
            "action": "synchronize",
            "ref": "refs/pull/17/merge",
            "pr_number": 17,
            "pull_request": self.pull,
            "run": "40",
            "attempt": "2",
        }
        self.context.update(ref="refs/heads/feature/test", pr_number="17")
        self.pull_fresh = self.root / "pull-fresh"
        self.pull_fresh.mkdir()
        for platform in ("linux", "windows"):
            (self.pull_fresh / f"{platform}.json").write_bytes(
                (self.packet / platform / "environment-before.json").read_bytes()
            )
        original_api = self.api

        def pull_api(endpoint, *, binary=False):
            if endpoint.endswith("/git-starter-kit"):
                return {**repository, "default_branch": "main"}
            if "/pulls?" in endpoint:
                self.assertIn("state=open", endpoint)
                return (
                    [self.pull] if "head=asphyx0r%3Afeature%2Ftest" in endpoint else []
                )
            return original_api(endpoint, binary=binary)

        self.api = pull_api

    def seal_pull(self):
        return self.q.seal(
            self.root,
            self.pull_context,
            self.measurements,
            self.pull_fresh,
            self.root / "pull-packet",
            api=self.api,
        )

    def test_pull_pair_uses_event_number_for_seal_and_activation_hint_for_push(self):
        self.prepare_pull()
        event = self.root / "event.json"
        event.write_text(
            json.dumps(
                {"number": 17, "action": "synchronize", "pull_request": self.pull}
            )
        )
        environment = {
            "GITHUB_EVENT_PATH": str(event),
            "GITHUB_REPOSITORY": self.q.REPOSITORY,
            "AUDIT_COMMIT_SHA": SHA,
            "GITHUB_RUN_ID": "40",
            "GITHUB_RUN_ATTEMPT": "2",
            "GITHUB_EVENT_NAME": "pull_request",
            "GITHUB_REF": "refs/pull/17/merge",
            "QUALIFICATION_PR_NUMBER": "18",
        }
        with mock.patch.dict(os.environ, environment):
            self.assertEqual(self.q.context_from_environment(), self.pull_context)
            os.environ["GITHUB_EVENT_NAME"] = "push"
            self.assertEqual(self.q.context_from_environment()["pr_number"], "18")

    def test_pull_pair_only_serves_the_exact_internal_branch_push(self):
        self.prepare_pull()
        self.assertEqual(
            self.q.resolve(self.root, self.pull_context)["decision"], "full"
        )
        sealed = self.seal_pull()
        self.assertTrue(sealed["sealed"], sealed)
        self.packet = self.root / "pull-packet"
        self.archive()
        for change in (
            {"event": "release", "action": "published", "ref": "refs/tags/v1.2.3"},
            {"event": "push", "ref": "refs/tags/v1.2.3"},
            {"event": "push", "ref": "refs/heads/main"},
            {"ref": "refs/heads/codex/release-preflight-test"},
            {"ref": "refs/heads/other"},
            {"pr_number": "18"},
            {"pr_number": ""},
            {"repository": "other/repository"},
            {"sha": "c" * 40},
        ):
            with self.subTest(change=change), mock.patch.dict(self.context, change):
                self.assertEqual(self.verify()["decision"], "full")
        with mock.patch.object(self.q.time, "sleep") as pause:
            self.run.update(status="in_progress", conclusion=None)
            pause.side_effect = lambda _: self.run.update(
                status="completed", conclusion="success"
            )
            result = self.verify()
            self.assertEqual(result["decision"], "reuse", result)
            pause.assert_called_once_with(30)
            self.assertEqual(result["producer"]["pull_request"]["number"], 17)

    def test_pull_pair_rejects_forks_wrong_target_closed_or_wrong_run(self):
        self.prepare_pull()
        for item, change in (
            (self.pull, {"state": "closed"}),
            (self.pull["base"], {"ref": "other"}),
            (self.pull["base"], {"sha": "d" * 40}),
            (self.pull["head"], {"repo": {"id": 42, "full_name": "other/fork"}}),
            (self.pull["head"], {"sha": "c" * 40}),
            (self.run, {"id": 41}),
            (self.run, {"run_attempt": 3}),
            (self.run, {"pull_requests": []}),
            (self.run, {"pull_requests": [self.pull, self.pull]}),
            (self.run, {"head_repository": {"full_name": "other/fork"}}),
        ):
            with self.subTest(change=change), mock.patch.dict(item, change):
                self.assertFalse(self.seal_pull()["sealed"])
                self.assertFalse((self.root / "pull-packet").exists())

    def test_pull_pair_rechecks_open_head_run_and_all_trusted_inputs(self):
        self.prepare_pull()
        self.assertTrue(self.seal_pull()["sealed"])
        self.packet = self.root / "pull-packet"
        self.archive()
        original_api = self.api
        for selector, response in (
            ("/pulls?", []),
            ("/pulls?", [self.pull, self.pull]),
            ("/pulls?", [{**self.pull, "state": "closed"}]),
            ("/runs?", [{"workflow_runs": []}]),
            ("/runs?", [{"workflow_runs": [self.run, self.run]}]),
            ("/runs/40", {**self.run, "run_attempt": 3}),
            ("/runs/40", {**self.run, "conclusion": "failure"}),
            ("/runs/40", {**self.run, "pull_requests": []}),
            (
                "/contents/tools/quality/requirements.lock?",
                {"encoding": "base64", "content": "WA=="},
            ),
        ):

            def changed(endpoint, *, binary=False):
                if endpoint.endswith(selector) or (
                    "?" in selector and selector in endpoint
                ):
                    return response
                return original_api(endpoint, binary=binary)

            with (
                self.subTest(selector=selector, response=response),
                mock.patch.object(self, "api", side_effect=changed),
                mock.patch.object(self.q.time, "sleep") as pause,
            ):
                self.assertEqual(self.verify()["decision"], "full")
                self.assertFalse((self.root / "verified").exists())
                pause.assert_not_called()

    def test_pull_pair_falls_back_when_default_branch_advances_during_wait(self):
        self.prepare_pull()
        self.assertTrue(self.seal_pull()["sealed"])
        self.packet = self.root / "pull-packet"
        self.archive()
        self.run.update(status="queued", conclusion=None)
        original_api = self.api

        def moved_base(endpoint, *, binary=False):
            if "/commits?" in endpoint and self.run["status"] == "completed":
                return [{"sha": "d" * 40}]
            return original_api(endpoint, binary=binary)

        with (
            mock.patch.object(self, "api", side_effect=moved_base),
            mock.patch.object(self.q.time, "sleep") as pause,
        ):
            pause.side_effect = lambda _: self.run.update(
                status="completed", conclusion="success"
            )
            result = self.verify()
            self.assertEqual(result["decision"], "full")
            self.assertIn("base changed", result["reason"])
            self.assertFalse((self.root / "verified").exists())

    def test_pull_pair_stops_waiting_on_deadline_or_changed_run(self):
        self.prepare_pull()
        self.run.update(status="in_progress", conclusion=None)
        with (
            mock.patch.object(self.q.time, "monotonic", side_effect=[0, 781]),
            mock.patch.object(self.q.time, "sleep") as pause,
        ):
            result = self.verify()
            self.assertEqual(result["decision"], "full")
            self.assertIn("timed out", result["reason"])
            pause.assert_not_called()
        with mock.patch.object(self.q.time, "sleep") as pause:
            pause.side_effect = lambda _: self.run.update(
                status="completed", conclusion="success", run_attempt=3
            )
            result = self.verify()
            self.assertEqual(result["decision"], "full")
            self.assertIn("changed", result["reason"])
            pause.assert_called_once_with(30)

    def test_pull_pair_checks_trust_before_and_after_waiting(self):
        self.prepare_pull()
        self.run.update(status="queued", conclusion=None)
        with (
            mock.patch.object(
                self.q, "trusted_inputs", side_effect=ValueError("drift")
            ),
            mock.patch.object(self.q.time, "sleep") as pause,
        ):
            result = self.verify()
            self.assertEqual(result["decision"], "full")
            self.assertEqual(result["reason"], "drift")
            pause.assert_not_called()
        with (
            mock.patch.object(
                self.q, "trusted_inputs", side_effect=[{}, ValueError("changed")]
            ),
            mock.patch.object(self.q.time, "sleep") as pause,
        ):
            pause.side_effect = lambda _: self.run.update(
                status="completed", conclusion="success"
            )
            result = self.verify()
            self.assertEqual(result["decision"], "full")
            self.assertEqual(result["reason"], "changed")
            pause.assert_called_once_with(30)

    def test_seal_retries_only_transient_windows_cleanup(self):
        for code, failures, attempts, sealed in (
            (145, 1, 2, True),
            (145, 3, 3, False),
            (5, 1, 1, False),
        ):
            with self.subTest(code=code, failures=failures):
                directory = tempfile.TemporaryDirectory(dir=self.root)
                self.addCleanup(directory.cleanup)
                error = OSError("pending deletion")
                error.winerror = code
                with (
                    mock.patch.object(
                        self.q.tempfile, "TemporaryDirectory", return_value=directory
                    ),
                    mock.patch.object(
                        directory,
                        "cleanup",
                        wraps=directory.cleanup,
                        side_effect=[error] * failures + [mock.DEFAULT],
                    ) as cleanup,
                ):
                    result = self.reseal(self.root / f"seal-{code}-{failures}")
                self.assertEqual(result["sealed"], sealed, result)
                self.assertEqual(cleanup.call_count, attempts)
                if sealed:
                    self.assertFalse(Path(directory.name).exists())
                else:
                    self.assertIn("pending deletion", result["reason"])

    def test_exact_expanded_limit_including_packet_can_be_reused(self):
        limit = sum(p.stat().st_size for p in self.packet.rglob("*") if p.is_file())
        target = self.root / "exact"
        with mock.patch.object(self.q, "ARCHIVE_LIMIT", limit):
            result = self.reseal(target)
            self.assertTrue(result["sealed"], result)
            self.packet = target
            self.archive(compression=zipfile.ZIP_DEFLATED)
            self.assertLess(len(self.archive_bytes), limit)
            self.assertEqual(self.verify()["decision"], "reuse")

    def test_packet_metadata_counts_towards_the_limit(self):
        data_size = sum(
            (self.packet / name).stat().st_size for name in self.q.PACKET_FILES
        )
        metadata_size = (self.packet / "packet.json").stat().st_size
        for limit in (data_size, data_size + metadata_size - 1):
            with (
                self.subTest(limit=limit),
                mock.patch.object(self.q, "ARCHIVE_LIMIT", limit),
            ):
                target = self.root / str(limit)
                result = self.reseal(target)
                self.assertFalse(result["sealed"], result)
                self.assertIn("size limit", result["reason"])
                self.assertFalse(target.exists())

    def test_oversized_log_rejected_before_measurement_validation(self):
        target = self.root / "oversized"
        limit = 256 * 1024
        (self.measurements / "linux/shell.log").write_bytes(b"x" * (limit + 1))
        with (
            mock.patch.object(self.q, "ARCHIVE_LIMIT", limit),
            mock.patch.object(self.q, "validate_pair") as validate,
        ):
            result = self.reseal(target)
        self.assertFalse(result["sealed"], result)
        self.assertIn("size limit", result["reason"])
        validate.assert_not_called()
        self.assertFalse(target.exists())

    def test_zip_overhead_can_exceed_limit_even_for_small_files(self):
        for name in self.q.PACKET_FILES:
            (self.measurements / name).write_bytes(b"x")
        target = self.root / "small"
        limit = len(self.q.PACKET_FILES) + (self.packet / "packet.json").stat().st_size
        with (
            mock.patch.object(self.q, "ARCHIVE_LIMIT", limit),
            mock.patch.object(self.q, "validate_pair"),
        ):
            result = self.reseal(target)
        self.assertFalse(result["sealed"], result)
        self.assertIn("archive", result["reason"])
        self.assertFalse(target.exists())

    def test_failed_zip_measurement_leaves_no_partial_packet(self):
        destination = self.root / "output" / "packet"
        with mock.patch.object(zipfile.ZipFile, "write", side_effect=OSError("full")):
            result = self.reseal(destination)
        self.assertEqual(result, {"sealed": False, "reason": "full"})
        self.assertEqual(list(destination.parent.iterdir()), [])

    def test_reseal_preserves_an_existing_empty_destination(self):
        destination = self.root / "existing"
        destination.mkdir()
        result = self.reseal(destination)
        self.assertFalse(result["sealed"], result)
        self.assertEqual(list(destination.iterdir()), [])

    def test_roundtrip_reuses_complete_original_pair_without_refresh(self):
        before = {
            name: (self.packet / name).read_bytes() for name in self.q.PACKET_FILES
        }
        result = self.verify()
        self.assertEqual(result["decision"], "reuse", result)
        self.assertEqual(result["producer"]["run"], "40")
        self.assertEqual(result["producer"]["attempt"], "2")
        self.assertEqual(result["producer"]["created_at"], "2026-10-15T12:00:00Z")
        for name, content in before.items():
            self.assertEqual((self.root / "verified" / name).read_bytes(), content)
        self.assertFalse(
            self.q.seal(
                self.root,
                self.context,
                self.measurements,
                self.fresh,
                self.root / "copy",
                api=self.api,
            )["sealed"]
        )

    def test_rejects_altered_files_and_incomplete_or_unsafe_archive(self):
        original = self.archive_bytes
        for name in (
            "linux/.coverage",
            "windows/metadata.json",
            "linux/tests.json",
            "windows/environment-before.json",
        ):
            with self.subTest(name=name):
                path = self.packet / name
                content = path.read_bytes()
                path.write_bytes(content + b"altered")
                self.archive()
                self.assertEqual(self.verify()["decision"], "full")
                path.write_bytes(content)
        path = self.packet / "windows/.coverage"
        path.unlink()
        self.archive()
        self.assertEqual(self.verify()["decision"], "full")
        self.archive_bytes = original
        self.artifact["digest"] = "sha256:" + "0" * 64
        self.assertEqual(self.verify()["decision"], "full")

    def test_actions_directory_entries_are_allowed_but_no_other_paths(self):
        output = io.BytesIO(self.archive_bytes)
        with zipfile.ZipFile(output, "a") as zipped:
            zipped.writestr("linux/", b"")
            zipped.writestr("windows/", b"")
        self.archive_bytes = output.getvalue()
        self.artifact["digest"] = (
            "sha256:" + hashlib.sha256(self.archive_bytes).hexdigest()
        )
        self.assertEqual(self.verify()["decision"], "reuse")
        output = io.BytesIO(self.archive_bytes)
        with zipfile.ZipFile(output, "a") as zipped:
            zipped.writestr("unexpected/", b"")
        self.archive_bytes = output.getvalue()
        self.artifact["digest"] = (
            "sha256:" + hashlib.sha256(self.archive_bytes).hexdigest()
        )
        self.assertEqual(self.verify()["decision"], "full")

    def test_rejects_fresh_runtime_and_image_drift(self):
        path = self.fresh / "windows.json"
        original = self.q.load(path)
        for key, value in (
            ("image_version", "next-image"),
            ("python", "3.14.9"),
            ("tools", {"coverage": "0"}),
        ):
            with self.subTest(key=key):
                changed = copy.deepcopy(original)
                changed["facts"][key] = value
                path.write_text(json.dumps(changed))
                self.assertEqual(self.verify()["decision"], "full")

    def test_rejects_preflight_from_another_run_attempt_or_platform(self):
        path = self.fresh / "windows.json"
        original = self.q.load(path)
        for key, value in (
            ("run", "40"),
            ("attempt", "2"),
            ("commit", "b" * 40),
            ("platform", "linux"),
        ):
            with self.subTest(key=key):
                path.write_text(json.dumps({**original, key: value}))
                result = self.verify()
                self.assertEqual(result["decision"], "full")
                self.assertIn("fresh environment provenance", result["reason"])

    def test_fresh_proof_missing_before_decision_falls_back_to_both_full(self):
        (self.fresh / "windows.json").unlink()
        self.assertEqual(self.verify()["decision"], "full")

    def test_rejects_mixed_runs_attempts_failed_counts_and_incomplete_shell(self):
        for name, key, value in (
            ("windows/metadata.json", "run", "39"),
            ("windows/metadata.json", "attempt", "1"),
            ("linux/tests.json", "run", 0),
            ("linux/tests.json", "failures", 1),
            ("linux/tests.json", "errors", 1),
            ("linux/tests.json", "unexpected_successes", 1),
            ("linux/shell.json", "suites", []),
            ("windows/environment-after.json", "facts", {"image_version": "changed"}),
        ):
            with self.subTest(name=name, key=key):
                path = self.packet / name
                content = path.read_bytes()
                changed = json.loads(content)
                changed[key] = value
                path.write_text(json.dumps(changed))
                self.archive(rehash=True)
                self.assertEqual(self.verify()["decision"], "full")
                path.write_bytes(content)

    def test_rejects_missing_mandatory_shell_suite_in_checkout(self):
        (self.root / "tests/test_quality_hooks.sh").unlink()
        self.assertEqual(self.verify()["decision"], "full")

    def test_rejects_timeout_even_when_shell_exit_code_is_zero(self):
        path = self.packet / "linux/shell.json"
        report = json.loads(path.read_bytes())
        report["suites"][-1].update(timed_out=True, timeout_seconds=30)
        path.write_text(json.dumps(report))
        self.archive(rehash=True)
        self.assertEqual(self.verify()["decision"], "full")

    def test_changed_locks_policy_registry_workflow_or_validator_is_full(self):
        for relative in self.q.INPUTS:
            with self.subTest(path=relative):
                path = self.root / relative
                original = path.read_bytes()
                path.write_bytes(original + b"changed")
                self.assertEqual(self.verify()["decision"], "full")
                path.write_bytes(original)

    def test_no_admissible_packet_when_heavy_and_fresh_images_differ(self):
        path = self.fresh / "linux.json"
        changed = self.q.load(path)
        changed["facts"]["image_version"] = "different"
        path.write_text(json.dumps(changed))
        self.context.update(ref="refs/heads/main", run="40", attempt="2")
        result = self.q.seal(
            self.root,
            self.context,
            self.measurements,
            self.fresh,
            self.root / "unsealed",
            api=self.api,
        )
        self.assertFalse(result["sealed"])
        self.assertFalse((self.root / "unsealed").exists())

    def test_malformed_api_objects_always_produce_common_full(self):
        for suffix in (
            "/git-starter-kit",
            "/workflows/repository-audit.yml",
            "/runs/40",
            "/artifacts/71",
            "/artifacts/71/zip",
        ):
            for invalid in ([], None):
                with self.subTest(endpoint=suffix, value=invalid):
                    candidate = self.q.resolve(
                        self.root, self.context, api=self.api, now=NOW
                    )

                    def malformed(endpoint, *, binary=False):
                        if endpoint.endswith(suffix):
                            return invalid
                        return self.api(endpoint, binary=binary)

                    result = self.q.verify(
                        self.root,
                        self.context,
                        candidate,
                        self.fresh,
                        self.root / "verified",
                        api=malformed,
                        now=NOW,
                    )
                    self.assertEqual(result["decision"], "full")

    def test_reuse_rejects_missing_or_skipped_suites_despite_green_totals(self):
        path = self.packet / "windows/tests.json"
        metadata_path = path.with_name("metadata.json")
        report = self.q.load(path)
        metadata = self.q.load(metadata_path)
        for suites in (
            {},
            {"tests/test_example.py": {"run": 6, "skipped": 6}},
            {"tests/test_example.py": {"run": 5, "skipped": 1}},
        ):
            with self.subTest(suites=suites):
                path.write_text(json.dumps({**report, "suites": suites}))
                metadata["tests"] = self.q.digest(path)
                metadata_path.write_text(json.dumps(metadata))
                self.archive(rehash=True)
                self.assertEqual(self.verify()["decision"], "full")
                self.assertFalse((self.root / "verified").exists())

    def test_altered_linux_raw_coverage_cannot_hide_behind_green_combined(self):
        artifacts = self.q.module("coverage-artifacts")
        path = self.packet / "linux/.coverage"
        data = CoverageData(basename=str(path))
        data.erase()
        data.add_arcs(
            {
                p.relative_to(self.root).as_posix(): [
                    (-1, 1),
                    (1, -1),
                    (-1, 2),
                    (2, 3),
                    (3, -1),
                ]
                for p in (self.root / "tools").rglob("*.py")
            }
        )
        data.write()
        data.close(force=True)
        metadata = self.q.load(self.packet / "linux/metadata.json")
        metadata["digest"] = artifacts.digest(path)
        (self.packet / "linux/metadata.json").write_text(json.dumps(metadata))
        self.archive(rehash=True)
        result = self.verify()
        self.assertEqual(result["decision"], "full")
        self.assertIn("Coverage FAIL", result["reason"])

    def test_download_runner_must_match_trusted_revision(self):
        def changed_runner(endpoint):
            if "/contents/tools/process_runner.py?" in endpoint:
                return {
                    "encoding": "base64",
                    "content": base64.b64encode(b"other runner").decode(),
                }
            return self.api(endpoint)

        with self.assertRaisesRegex(ValueError, "process_runner"):
            self.q.trusted_inputs(self.root, "main", changed_runner)

    def test_trust_changes_and_invalid_commits_are_full_without_writing_proof(self):
        for response in ([], [None], [{"sha": "short"}], [{"sha": "f" * 40}]):

            def changed_trust(endpoint, *, binary=False):
                if "/commits?" in endpoint:
                    return response
                if "/contents/" in endpoint:
                    return {
                        "encoding": "base64",
                        "content": base64.b64encode(b"other trusted source").decode(),
                    }
                return self.api(endpoint, binary=binary)

            with self.subTest(response=response):
                candidate = self.q.resolve(
                    self.root, self.context, api=self.api, now=NOW
                )
                result = self.q.verify(
                    self.root,
                    self.context,
                    candidate,
                    self.fresh,
                    self.root / "verified",
                    api=changed_trust,
                    now=NOW,
                )
                self.assertEqual(result["decision"], "full")
                self.assertFalse((self.root / "verified").exists())

    def test_seal_rejects_wrong_attempt_and_api_failure_without_uploadable_packet(self):
        self.context.update(ref="refs/heads/main", run="40", attempt="3")
        result = self.q.seal(
            self.root,
            self.context,
            self.measurements,
            self.fresh,
            self.root / "bad",
            api=self.api,
        )
        self.assertFalse(result["sealed"])
        with mock.patch.object(self.q, "api_request", side_effect=OSError("offline")):
            result = self.q.seal(
                self.root,
                self.context,
                self.measurements,
                self.fresh,
                self.root / "bad",
            )
        self.assertFalse(result["sealed"])
        self.assertFalse((self.root / "bad").exists())

    def test_missing_image_wrong_heavy_identity_and_invalid_sqlite_are_full(self):
        for change in ({"run": "39"}, {"facts": {"image_version": ""}}):
            originals = {}
            for name in ("environment-before.json", "environment-after.json"):
                path = self.packet / "linux" / name
                originals[path] = path.read_bytes()
                value = json.loads(originals[path])
                value.update(change)
                path.write_text(json.dumps(value))
            fresh = self.fresh / "linux.json"
            fresh_original = fresh.read_bytes()
            if "facts" in change:
                fresh.write_text(json.dumps({**json.loads(fresh_original), **change}))
            self.archive(rehash=True)
            self.assertEqual(self.verify()["decision"], "full")
            for path, content in originals.items():
                path.write_bytes(content)
            fresh.write_bytes(fresh_original)
        path = self.packet / "linux/.coverage"
        path.write_bytes(b"invalid SQLite data")
        metadata = self.packet / "linux/metadata.json"
        value = json.loads(metadata.read_text())
        value["digest"] = self.q.digest(path)
        metadata.write_text(json.dumps(value))
        self.archive(rehash=True)
        self.assertEqual(self.verify()["decision"], "full")


if __name__ == "__main__":
    unittest.main()
