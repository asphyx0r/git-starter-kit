import importlib.util
import ctypes
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import tracemalloc
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "tools" / "release-artifacts.py"
SOURCE_ROOT = SCRIPT_PATH.parents[1]
SPEC = importlib.util.spec_from_file_location("release_artifacts", SCRIPT_PATH)
assert SPEC is not None
assert SPEC.loader is not None
ARTIFACTS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ARTIFACTS)


class ReleaseArtifactTests(unittest.TestCase):
    def assert_process_stopped(self, process_id):
        if os.name == "nt":
            api = ctypes.WinDLL("kernel32", use_last_error=True)
            api.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            api.OpenProcess.restype = ctypes.c_void_p
            api.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            api.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = api.OpenProcess(0x100000, False, process_id)
            if handle:
                try:
                    # Allow bounded observation of asynchronous OS exit acknowledgement.
                    self.assertEqual(api.WaitForSingleObject(handle, 1000), 0)
                finally:
                    api.CloseHandle(handle)
            else:
                self.assertEqual(ctypes.get_last_error(), 87)
        else:
            try:
                os.kill(process_id, 0)
            except ProcessLookupError:
                return
            # Group termination can reach the parent before the last child.
            # Observe exit for the same bounded interval as on Windows.
            deadline = time.monotonic() + 1
            while True:
                try:
                    status = Path(f"/proc/{process_id}/stat").read_text()
                except (FileNotFoundError, ProcessLookupError):
                    return
                state = status.rsplit(")", 1)[1].split()[0]
                if state == "Z":
                    return
                if time.monotonic() >= deadline:
                    self.fail(f"descendant {process_id} still in state {state}")
                time.sleep(0.01)

    def test_timer_failure_releases_resources_and_keeps_primary_error(self):
        runner = ARTIFACTS.git_objects.process_runner
        for phase in ("assignment", "construction", "start"):
            with (
                self.subTest(phase=phase),
                patch.object(runner.sys, "platform", "win32"),
                patch.object(runner, "_WindowsJob", create=True) as job,
                patch.object(runner.subprocess, "Popen") as popen,
                patch.object(runner.threading, "Timer") as timer,
            ):
                failure = RuntimeError(f"{phase} failed")
                if phase == "assignment":
                    job.return_value.assign_and_resume.side_effect = failure
                elif phase == "construction":
                    timer.side_effect = failure
                else:
                    timer.return_value.start.side_effect = failure
                    timer.return_value.cancel.side_effect = OSError("cancel failed")
                    timer.return_value.ident = None
                process = popen.return_value
                process.stdin.close.side_effect = OSError("stdin close failed")
                with self.assertRaises(RuntimeError) as raised:
                    with runner.ProcessScope(["fixture"], timeout=5):
                        self.fail("A failed timer must prevent entering the scope")
                self.assertIs(raised.exception, failure)
                if phase == "assignment":
                    process.kill.assert_called_once()
                    job.return_value.terminate.assert_not_called()
                else:
                    job.return_value.terminate.assert_called_once()
                job.return_value.close.assert_called_once()
                process.wait.assert_called_once()
                for stream in (process.stdin, process.stdout, process.stderr):
                    stream.close.assert_called_once()
                notes = "\n".join(failure.__notes__)
                self.assertIn("stdin close failed", notes)
                if phase == "start":
                    timer.return_value.cancel.assert_called_once()
                    timer.return_value.join.assert_not_called()
                    self.assertIn("cancel failed", notes)

    def test_timer_start_failure_stops_a_real_descendant_and_closes_pipes(self):
        runner = ARTIFACTS.git_objects.process_runner
        marker = Path(self.temporary.name) / "timer-descendant.pid"
        parent = (
            "import pathlib,subprocess,sys,time; "
            "child=subprocess.Popen([sys.executable,'-B','-S','-c','import time; time.sleep(20)']); "
            f"pathlib.Path({str(marker)!r}).write_text(str(child.pid)); "
            "time.sleep(20)"
        )
        scope = runner.ProcessScope(
            [sys.executable, "-B", "-S", "-c", parent],
            timeout=15,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        failure = RuntimeError("timer unavailable")
        start = runner.threading.Timer.start

        def fail_start():
            while not (marker.exists() and marker.stat().st_size):
                if scope.work_remaining() <= 0:
                    self.fail("descendant did not start")
                time.sleep(0.01)
            start(scope.timer)
            raise failure

        with (
            patch.object(runner.threading.Timer, "start", side_effect=fail_start),
            self.assertRaises(RuntimeError) as raised,
        ):
            with scope:
                self.fail("timer failure ignored")
        self.assertIs(raised.exception, failure)
        self.assertFalse(scope.timer.is_alive())
        self.assertIsNotNone(scope.process.poll())
        self.assert_process_stopped(int(marker.read_text()))
        for stream in (scope.process.stdin, scope.process.stdout, scope.process.stderr):
            self.assertTrue(stream.closed)

    @staticmethod
    def parent_with_attested_descendant(marker, delay):
        descendant = (
            "import os,time\n"
            f"with open({str(marker)!r},'w') as stream: stream.write(str(os.getpid()))\n"
            f"time.sleep({delay})"
        )
        return (
            "import os,subprocess,sys,time\n"
            f"subprocess.Popen([sys.executable,'-B','-S','-c',{descendant!r}])\n"
            f"marker={str(marker)!r}\n"
            "while not (os.path.exists(marker) and os.path.getsize(marker)): time.sleep(0.01)\n"
        )

    def test_interrupt_before_batch_eof_cleans_an_attested_descendant(self):
        native_popen = subprocess.Popen
        marker = Path(self.temporary.name) / "interrupted-descendant.pid"
        parent = self.parent_with_attested_descendant(marker, 4) + (
            "sys.stdout.buffer.write(b'abc blob 1\\nx\\n'); sys.stdout.buffer.flush()"
        )
        with patch.object(
            ARTIFACTS.subprocess,
            "Popen",
            side_effect=lambda *args, **kwargs: native_popen(
                [sys.executable, "-B", "-S", "-c", parent], **kwargs
            ),
        ):
            with self.assertRaises(KeyboardInterrupt):
                with ARTIFACTS.git_objects.blob_stream(
                    self.root,
                    ["abc", "def"],
                    timeout=2,
                    error_type=ARTIFACTS.ReleaseArtifactError,
                ) as blobs:
                    self.assertEqual(next(blobs), b"x")
                    self.assertTrue(marker.is_file())
                    raise KeyboardInterrupt
        self.assert_process_stopped(int(marker.read_text()))

    def test_deadline_cleans_up_a_started_descendant_holding_pipes(self):
        native_popen = subprocess.Popen
        marker = Path(self.temporary.name) / "descendant.pid"
        parent_code = self.parent_with_attested_descendant(marker, 6)
        for operation in (
            lambda: ARTIFACTS.read_blobs(self.root, [("file", "100644", "abc")]),
            lambda: ARTIFACTS.run_git(self.root, "rev-parse", "HEAD"),
            lambda: ARTIFACTS.ref_exists(self.root, "missing"),
        ):
            marker.unlink(missing_ok=True)
            children = []

            def start_parent(*args, **kwargs):
                child = native_popen(
                    [sys.executable, "-B", "-S", "-c", parent_code], **kwargs
                )
                children.append(child)
                return child

            started = time.monotonic()
            with (
                patch.object(ARTIFACTS.subprocess, "Popen", start_parent),
                patch.object(ARTIFACTS, "GIT_TIMEOUT_SECONDS", 3),
                patch.object(ARTIFACTS, "GIT_BULK_TIMEOUT_SECONDS", 3),
                self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "timed out"),
            ):
                operation()
            self.assertTrue(marker.is_file(), "descendant did not start")
            self.assertLess(time.monotonic() - started, 4)
            self.assertIsNotNone(children[0].poll())
            self.assertTrue(children[0].stdout.closed)
            self.assertTrue(children[0].stderr.closed)
            self.assert_process_stopped(int(marker.read_text()))

    def test_short_git_and_ref_deadlines_reap_a_blocking_child(self):
        native_popen = subprocess.Popen
        children = []

        def start_child(*args, **kwargs):
            child = native_popen(
                [sys.executable, "-B", "-c", "import time; time.sleep(60)"], **kwargs
            )
            children.append(child)
            return child

        for operation in (
            lambda: ARTIFACTS.run_git(self.root, "rev-parse", "HEAD"),
            lambda: ARTIFACTS.ref_exists(self.root, "refs/tags/missing"),
        ):
            with (
                patch.object(ARTIFACTS.subprocess, "Popen", start_child),
                patch.object(ARTIFACTS, "GIT_TIMEOUT_SECONDS", 0.1),
                self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "timed out"),
            ):
                operation()
            self.assertIsNotNone(children[-1].wait(timeout=1))
            self.assertTrue(children[-1].stdout.closed)
            self.assertTrue(children[-1].stderr.closed)

    def test_batch_deadline_kills_a_blocking_child_and_releases_pipes(self):
        child_processes = []
        native_popen = subprocess.Popen

        def start_child(*args, **kwargs):
            if Path(args[0][0]).stem != "git":
                return native_popen(*args, **kwargs)
            child = native_popen(
                [sys.executable, "-B", "-S", "-c", "import time; time.sleep(60)"],
                **kwargs,
            )
            child_processes.append(child)
            return child

        started = time.monotonic()
        with (
            patch.object(ARTIFACTS.git_objects.subprocess, "Popen", start_child),
            patch.object(ARTIFACTS, "GIT_BULK_TIMEOUT_SECONDS", 0.1),
            self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "timed out"),
        ):
            ARTIFACTS.read_blobs(self.root, [("file", "100644", "abc")])
        self.assertLess(time.monotonic() - started, 2)
        for stream in (
            child_processes[0].stdin,
            child_processes[0].stdout,
            child_processes[0].stderr,
        ):
            self.assertTrue(stream.closed)
        self.assertIsNotNone(child_processes[0].wait(timeout=1))

    def test_batch_early_exit_and_interrupt_reap_the_child(self):
        native_popen = subprocess.Popen
        for interrupt in (False, True):
            children = []

            def start_child(*args, **kwargs):
                if Path(args[0][0]).stem != "git":
                    return native_popen(*args, **kwargs)
                child = native_popen(*args, **kwargs)
                children.append(child)
                return child

            object_id = self.run_git("rev-parse", "HEAD:README.md")
            with patch.object(ARTIFACTS.git_objects.subprocess, "Popen", start_child):
                try:
                    with ARTIFACTS.git_objects.blob_stream(
                        self.root,
                        [object_id, object_id],
                        timeout=5,
                        error_type=ARTIFACTS.ReleaseArtifactError,
                    ) as blobs:
                        self.assertEqual(
                            next(blobs), b"# Example" + os.linesep.encode()
                        )
                        if interrupt:
                            raise KeyboardInterrupt
                except KeyboardInterrupt:
                    self.assertTrue(interrupt)
            self.assertIsNotNone(children[0].poll())
            self.assertTrue(children[0].stdout.closed)

    def test_batch_drains_stderr_and_reports_nonzero_exit(self):
        native_popen = subprocess.Popen
        child = (
            "import sys; sys.stdin.buffer.readline(); "
            "sys.stderr.buffer.write(b'x' * 200000 + b'failure'); "
            "sys.stdout.buffer.write(b'abc blob 1\\nx\\n'); "
            "sys.stdout.buffer.flush(); sys.exit(7)"
        )
        with (
            patch.object(
                ARTIFACTS.git_objects.subprocess,
                "Popen",
                side_effect=lambda *args, **kwargs: native_popen(
                    (
                        [sys.executable, "-B", "-c", child]
                        if Path(args[0][0]).stem == "git"
                        else args[0]
                    ),
                    **kwargs,
                ),
            ),
            self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "failure") as caught,
        ):
            ARTIFACTS.read_blobs(self.root, [("file", "100644", "abc")])
        self.assertLess(len(str(caught.exception)), 66000)

    def test_streamed_release_metadata_matches_compatibility_api(self):
        for name, content in {
            "empty.txt": b"",
            "cr.txt": b"a\rb\r",
            "utf8-é.txt": "é\r\n".encode(),
            "invalid.bin": b"\xff\n",
            "mixed.txt": b"a\r\nb\nc\r",
        }.items():
            (self.root / name).write_bytes(content)
        self.run_git("add", ".")
        for treeish in (None, "HEAD"):
            expected = ARTIFACTS.release_payload(
                ARTIFACTS.git_entries(self.root, treeish), "1.2.3", True
            )
            records, retained = ARTIFACTS.release_inventory(self.root, treeish)
            actual = ARTIFACTS._payload_from_records(
                records, retained.get("VERSION"), "1.2.3", True
            )
            self.assertEqual(actual, expected)
            self.assertLessEqual(
                set(retained),
                {
                    "VERSION",
                    "SHA256SUMS",
                    "manifest.json",
                    ARTIFACTS.SCHEMA_PATH,
                    ARTIFACTS.TEMPLATE_PATH,
                },
            )

    def test_prepare_metadata_does_not_retain_the_whole_payload(self):
        for index in range(24):
            (self.root / f"large-{index}.bin").write_bytes(
                bytes([index]) + b"\xff" * (256 * 1024)
            )
        self.run_git("add", ".")
        self.run_git("commit", "-m", "test: add large payload")
        self.assertEqual(self.prepare()[0], 0)  # Warm schema imports before measuring.
        tracemalloc.start()
        try:
            code, _, stderr = self.prepare()
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertEqual(code, 0, stderr)
        self.assertLess(peak, 4 * 1024 * 1024)

    def test_git_timeout_is_a_contextual_domain_error_including_ref_checks(self):
        for operation in (
            lambda: ARTIFACTS.run_git(self.root, "rev-parse", "HEAD"),
            lambda: ARTIFACTS.ref_exists(self.root, "refs/tags/missing"),
        ):
            with (
                patch.object(
                    ARTIFACTS.git_objects.process_runner,
                    "run",
                    side_effect=subprocess.TimeoutExpired("git", 0.01),
                ),
                self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "timed out"),
            ):
                operation()

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "repository"
        self.root.mkdir()
        self.run_git("init")
        self.run_git("config", "user.name", "Release Artifact Test")
        self.run_git("config", "user.email", "test@example.com")
        self.run_git("config", "core.autocrlf", "false")
        (self.root / "templates" / "release").mkdir(parents=True)
        for name in ("manifest.template.json", "manifest.schema.json"):
            shutil.copyfile(
                SOURCE_ROOT / "templates" / "release" / name,
                self.root / "templates" / "release" / name,
            )
        (self.root / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
        (self.root / "README.md").write_text("# Example\n", encoding="utf-8")
        (self.root / "mixed.txt").write_bytes(b"one\r\ntwo\n")
        (self.root / "binary.bin").write_bytes(b"\x00\x01\x02")
        self.run_git("add", ".")
        self.run_git("commit", "-m", "test: create fixture")
        (self.root / "ignored.txt").write_text("ignored\n", encoding="utf-8")
        (self.root / "untracked.txt").write_text("untracked\n", encoding="utf-8")
        self.metadata_path = Path(self.temporary.name) / "metadata.json"
        self.write_metadata()

    def tearDown(self):
        self.temporary.cleanup()

    def run_git(self, *arguments):
        return subprocess.run(
            ["git", "-C", str(self.root), *arguments],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def run_main(self, *arguments):
        stdout = io.StringIO()
        stderr = io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = ARTIFACTS.main(list(arguments))
        return code, stdout.getvalue(), stderr.getvalue()

    def write_metadata(self, **changes):
        value = {
            "program_id": "example-app",
            "name": "Example App",
            "channel": "stable",
            "critical_update": False,
            "release_notes": ["Add release identification artifacts."],
            "update": {
                "min_source_version": "1.0.0",
                "strategy": "patch",
                "preserve_paths": ["config/local.json"],
                "remove_obsolete_files": True,
                "backup_required": True,
                "restart_required": False,
                "rollback_supported": True,
                "migrations": [],
            },
            "artifact": {
                "id": "source-tree",
                "target": {
                    "os": "any",
                    "arch": "any",
                    "min_os_version": "not-applicable",
                },
            },
            "metadata": {
                "author": "Example Maintainers",
                "license": "MIT",
                "support_url": "https://example.com/support",
            },
        }
        value.update(changes)
        self.metadata_path.write_text(
            json.dumps(value, indent=2) + "\n", encoding="utf-8"
        )

    def prepare(self, ref="v1.2.3", *options):
        return self.run_main(
            "--force",
            "prepare",
            "--release-ref",
            ref,
            "--release-date",
            "2026-08-18T12:00:00Z",
            "--metadata-file",
            str(self.metadata_path),
            "--repository-root",
            str(self.root),
            *options,
        )

    def test_snapshot_rejects_unreadable_attribute_objects(self):
        temporary = Path(self.temporary.name)
        target = temporary / "snapshot"
        before = set(temporary.iterdir())
        native_run_git = ARTIFACTS.run_git

        def missing_objects(root, *arguments, **options):
            if arguments == (
                "rev-parse",
                "--path-format=absolute",
                "--git-path",
                "objects",
            ):
                return str(temporary / "missing-objects")
            return native_run_git(root, *arguments, **options)

        with (
            patch.object(ARTIFACTS, "run_git", side_effect=missing_objects),
            self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "check-attr"),
        ):
            ARTIFACTS.write_tree_snapshot(self.root, target, "HEAD")
        self.assertEqual(set(temporary.iterdir()), before)

    def test_snapshot_checkout_ignores_non_tree_attribute_sources(self):
        (self.root / ".gitattributes").write_bytes(b"*.ps1 text eol=crlf\n")
        (self.root / "checkout.ps1").write_bytes(b"Write-Output 'root'\n")
        (self.root / "unruled.txt").write_bytes(b"selected blob\n")
        nested = self.root / "nested"
        nested.mkdir()
        (nested / ".gitattributes").write_bytes(b"*.ps1 text eol=lf\n")
        (nested / "checkout.ps1").write_bytes(b"Write-Output 'nested'\n")
        self.run_git("add", ".gitattributes", "checkout.ps1", "unruled.txt", "nested")
        self.run_git("commit", "-m", "test: declare selected checkout attributes")
        (self.root / ".gitattributes").write_bytes(b"* text eol=lf\n")
        (self.root / "checkout.ps1").write_bytes(b"untrusted local bytes\n")
        temporary = Path(self.temporary.name)
        empty_config = temporary / "empty.config"
        empty_config.write_bytes(b"")
        configs = {}
        for source in ("global", "system"):
            attributes = temporary / f"{source}.attributes"
            attributes.write_bytes(b"unruled.txt text eol=crlf\n")
            config = temporary / f"{source}.config"
            config.write_text(
                f"[core]\n\tattributesfile = {attributes.as_posix()}\n",
                encoding="utf-8",
            )
            configs[source] = str(config)
        info_attributes = self.root / ".git/info/attributes"
        for source in ("info", "global", "system", "combined"):
            with self.subTest(source=source):
                info_attributes.write_bytes(
                    b"*.ps1 text eol=lf\nnested/*.ps1 text eol=crlf\n"
                    if source in {"info", "combined"}
                    else b""
                )
                environment = {
                    "GIT_CONFIG_GLOBAL": configs["global"]
                    if source in {"global", "combined"}
                    else str(empty_config),
                    "GIT_CONFIG_SYSTEM": configs["system"]
                    if source in {"system", "combined"}
                    else str(empty_config),
                    "GIT_CONFIG_NOSYSTEM": "0",
                    "GIT_ATTR_NOSYSTEM": "0",
                }
                target = temporary / f"snapshot-{source}"
                before = set(temporary.iterdir())
                with patch.dict(os.environ, environment):
                    ARTIFACTS.write_tree_snapshot(self.root, target, "HEAD")
                self.assertEqual(set(temporary.iterdir()) - before, {target})
                self.assertEqual(
                    (target / "checkout.ps1").read_bytes(), b"Write-Output 'root'\r\n"
                )
                self.assertEqual(
                    (target / "nested/checkout.ps1").read_bytes(),
                    b"Write-Output 'nested'\n",
                )
                self.assertEqual(
                    (target / "unruled.txt").read_bytes(), b"selected blob\n"
                )

    def test_deployment_prepare_uses_selected_git_controls(self):
        template_path = self.root / ARTIFACTS.TEMPLATE_PATH
        schema_path = self.root / ARTIFACTS.SCHEMA_PATH
        template = template_path.read_bytes()
        schema = schema_path.read_bytes()
        for options in (("--index",), ("--treeish", "HEAD")):
            with self.subTest(options=options):
                template_path.write_bytes(template)
                schema_path.write_bytes(schema)
                self.run_git("add", ARTIFACTS.TEMPLATE_PATH, ARTIFACTS.SCHEMA_PATH)
                template_path.write_bytes(b"invalid worktree template")
                schema_path.write_bytes(b"invalid worktree schema")
                code, _, stderr = self.prepare("v1.2.3", *options)
                self.assertEqual(code, 0, stderr)
                manifest = json.loads((self.root / "manifest.json").read_bytes())
                self.assertEqual(manifest["name"], "Example App")
                self.run_git("add", "VERSION", "SHA256SUMS", "manifest.json")
                code, _, stderr = self.run_main(
                    "check", "--index", "--repository-root", str(self.root)
                )
                self.assertEqual(code, 0, stderr)

    def test_deployment_prepare_uses_index_changes_instead_of_head(self):
        template_path = self.root / ARTIFACTS.TEMPLATE_PATH
        template_path.write_bytes(
            template_path.read_bytes().replace(
                b"{{application-name}}", b"Selected index application"
            )
        )
        self.run_git("add", ARTIFACTS.TEMPLATE_PATH)
        shutil.copyfile(SOURCE_ROOT / ARTIFACTS.TEMPLATE_PATH, template_path)
        code, _, stderr = self.prepare("v1.2.3", "--index")
        self.assertEqual(code, 0, stderr)
        manifest = json.loads((self.root / "manifest.json").read_bytes())
        self.assertEqual(manifest["name"], "Selected index application")

    def test_deployment_prepare_rejects_missing_or_invalid_selected_controls(self):
        for control in (ARTIFACTS.TEMPLATE_PATH, ARTIFACTS.SCHEMA_PATH):
            original = (self.root / control).read_bytes()
            for failure in ("missing", "invalid"):
                with self.subTest(control=control, failure=failure):
                    if failure == "missing":
                        self.run_git("rm", "--cached", "--", control)
                    else:
                        (self.root / control).write_bytes(b"invalid selected JSON")
                        self.run_git("add", "--", control)
                        (self.root / control).write_bytes(original)
                    code, _, stderr = self.prepare("v1.2.3", "--index")
                    self.assertEqual(code, 1, stderr)
                    for output in ("VERSION", "SHA256SUMS", "manifest.json"):
                        self.assertFalse((self.root / output).exists())
                    (self.root / control).write_bytes(original)
                    self.run_git("add", "--", control)

    def test_rejects_unsafe_inputs_and_malformed_git_protocol_records(self):
        invalid_paths = ("", "../escape", "/absolute", "bad\\path", "bad\npath")
        for value in invalid_paths:
            with (
                self.subTest(path=value),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.validate_relative_path(value)

        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.require_repository_root(Path(self.temporary.name) / "missing")
        nested = self.root / "nested"
        nested.mkdir()
        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.require_repository_root(nested)

        protocol_results = (
            subprocess.CompletedProcess([], 1, b"", b"failure"),
            subprocess.CompletedProcess([], 0, b"", b""),
            subprocess.CompletedProcess([], 0, b"abc blob -1\n", b""),
            subprocess.CompletedProcess([], 0, b"abc blob nope\n", b""),
            subprocess.CompletedProcess([], 0, b"abc blob " + b"9" * 100 + b"\n", b""),
            subprocess.CompletedProcess([], 0, b"def blob 1\nx\n", b""),
            subprocess.CompletedProcess([], 0, b"abc blob 1\nx", b""),
            subprocess.CompletedProcess([], 0, b"abc blob 1\nx\nextra", b""),
        )
        native_popen = subprocess.Popen
        for result in protocol_results:
            child = (
                "import sys; sys.stdin.buffer.readline(); "
                f"sys.stdout.buffer.write({result.stdout!r}); "
                f"sys.stderr.buffer.write({result.stderr!r}); "
                f"sys.exit({result.returncode})"
            )
            with (
                self.subTest(stdout=result.stdout),
                patch.object(
                    ARTIFACTS.git_objects.subprocess,
                    "Popen",
                    side_effect=lambda *args, **kwargs: native_popen(
                        (
                            [sys.executable, "-B", "-c", child]
                            if Path(args[0][0]).stem == "git"
                            else args[0]
                        ),
                        **kwargs,
                    ),
                ),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError) as caught,
            ):
                ARTIFACTS.read_blobs(self.root, [("file", "100644", "abc")])
            if result.returncode:
                self.assertIn("failure", str(caught.exception))
        self.assertEqual(ARTIFACTS.read_blobs(self.root, []), {})

        invalid_index_records = (
            b"100644 abc 1\tfile\0",
            b"100600 abc 0\tfile\0",
            b"100644 abc 0\t\xff\0",
        )
        for output in invalid_index_records:
            with (
                self.subTest(index=output),
                patch.object(ARTIFACTS, "run_git", return_value=output),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.index_records(self.root)
        with patch.object(
            ARTIFACTS,
            "run_git",
            return_value=b"160000 abc 0\tsubmodule\0",
        ):
            self.assertEqual(ARTIFACTS.index_records(self.root), [])

        invalid_tree_records = (
            b"100600 blob abc\tfile\0",
            b"100644 blob abc\t\xff\0",
        )
        for output in invalid_tree_records:
            with (
                self.subTest(tree=output),
                patch.object(ARTIFACTS, "run_git", return_value=output),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.tree_records(self.root, "HEAD")
        with patch.object(
            ARTIFACTS,
            "run_git",
            return_value=b"160000 commit abc\tsubmodule\0",
        ):
            self.assertEqual(ARTIFACTS.tree_records(self.root, "HEAD"), [])

    def test_validates_release_metadata_and_template_boundaries(self):
        self.assertEqual(ARTIFACTS.line_ending("one\r\ntwo\r\n"), "CRLF")
        self.assertEqual(ARTIFACTS.line_ending("one\ntwo\n"), "LF")
        self.assertEqual(ARTIFACTS.line_ending("one\rtwo\r"), "CR")
        self.assertIsNone(ARTIFACTS.line_ending("one\r\ntwo\n"))
        self.assertIsNone(ARTIFACTS.line_ending("one"))
        self.assertEqual(
            ARTIFACTS.file_record("binary", "120000", b"\xff")["file_type"],
            "binary",
        )
        self.assertEqual(
            ARTIFACTS.file_record("nul", "100644", b"a\0b")["file_type"],
            "binary",
        )

        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.release_payload({}, "1.2.3", False)
        files, checksums = ARTIFACTS.release_payload({}, "1.2.3", True)
        self.assertEqual(files[0]["relative_path"], "VERSION")
        self.assertIn(b"  VERSION\n", checksums)

        invalid_dates = ("2026-08-18", "2026-02-30T12:00:00Z")
        for value in invalid_dates:
            with (
                self.subTest(date=value),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.parse_release_date(value)
        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.version_from_ref("1.2.3")

        invalid_json = (b"\xff", b"{", b"[]")
        for content in invalid_json:
            with (
                self.subTest(json=content),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.parse_json_object(content, "test JSON")
        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.load_json_object(
                Path(self.temporary.name) / "missing.json", "test JSON"
            )
        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.load_metadata(self.root, self.root / "metadata.json")

        invalid_metadata = (
            {"unexpected": True},
            {**json.loads(self.metadata_path.read_text("utf-8")), "update": {}},
            {**json.loads(self.metadata_path.read_text("utf-8")), "artifact": {}},
            {
                **json.loads(self.metadata_path.read_text("utf-8")),
                "artifact": {"id": "source", "target": {}},
            },
            {**json.loads(self.metadata_path.read_text("utf-8")), "metadata": {}},
        )
        for index, value in enumerate(invalid_metadata):
            candidate = Path(self.temporary.name) / f"invalid-{index}.json"
            candidate.write_text(json.dumps(value), encoding="utf-8")
            with (
                self.subTest(metadata=index),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.load_metadata(self.root, candidate)

        for content in (b"{", b"[]"):
            with (
                self.subTest(template=content),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.parse_template(content, "test template")
        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.load_template(Path(self.temporary.name) / "missing-template")
        self.assertEqual(
            ARTIFACTS.render_value({"nested": ["{{value}}", 3]}, {"value": "resolved"}),
            {"nested": ["resolved", 3]},
        )
        with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
            ARTIFACTS.render_value("{{missing}}", {})

        metadata = json.loads(self.metadata_path.read_text("utf-8"))
        invalid_templates = (
            b'{"artifacts": []}',
            b'{"artifacts": ["invalid"]}',
            b'{"artifacts": [{"files": []}]}',
        )
        for content in invalid_templates:
            with (
                self.subTest(build_template=content),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.build_manifest(
                    self.root,
                    metadata,
                    "1.2.3",
                    "2026-08-18T12:00:00Z",
                    [],
                    b"",
                    content,
                )

    def test_confirmation_and_template_rendering_fail_closed(self):
        with (
            patch.object(ARTIFACTS.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value="yes"),
        ):
            ARTIFACTS.confirm_write(False)
        with (
            patch.object(ARTIFACTS.sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value="no"),
            self.assertRaises(ARTIFACTS.ReleaseArtifactError),
        ):
            ARTIFACTS.confirm_write(False)

        metadata = json.loads(self.metadata_path.read_text("utf-8"))
        invalid_render_templates = (
            b'{"artifacts": [{"files": ["{{file-relative-path}}"]}]}',
            b'{"unresolved": "prefix {{unknown}}", "artifacts": [{"files": [{}]}]}',
        )
        file_record = ARTIFACTS.file_record("VERSION", "100644", b"1.2.3\n")
        for content in invalid_render_templates:
            with (
                self.subTest(render_template=content),
                self.assertRaises(ARTIFACTS.ReleaseArtifactError),
            ):
                ARTIFACTS.build_manifest(
                    self.root,
                    metadata,
                    "1.2.3",
                    "2026-08-18T12:00:00Z",
                    [file_record],
                    b"checksum",
                    content,
                )

        for returncode, expected in ((0, True), (1, False)):
            result = subprocess.CompletedProcess([], returncode, b"", b"")
            with (
                self.subTest(returncode=returncode),
                patch.object(
                    ARTIFACTS.git_objects.process_runner, "run", return_value=result
                ),
            ):
                self.assertEqual(
                    ARTIFACTS.ref_exists(self.root, "refs/tags/v1.2.3"), expected
                )

    def test_cli_reports_missing_content_and_preserves_verbose_failures(self):
        code, _, stderr = self.run_main(
            "check", "--index", "--repository-root", str(self.root)
        )
        self.assertEqual(code, 1)
        self.assertIn("does not contain manifest.json", stderr)

        with (
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
            self.assertRaises(ARTIFACTS.ReleaseArtifactError),
        ):
            ARTIFACTS.main(
                [
                    "--verbose",
                    "--force",
                    "prepare",
                    "--release-ref",
                    "invalid",
                    "--release-date",
                    "2026-08-18T12:00:00Z",
                    "--metadata-file",
                    str(self.metadata_path),
                    "--repository-root",
                    str(self.root),
                ]
            )

    def test_prepare_writes_deterministic_release_identification(self):
        code, stdout, stderr = self.prepare()

        self.assertEqual(code, 0, stderr)
        self.assertEqual((self.root / "VERSION").read_bytes(), b"1.2.3\n")
        checksums = (self.root / "SHA256SUMS").read_text(encoding="utf-8")
        self.assertIn("  VERSION\n", checksums)
        self.assertNotIn("manifest.json", checksums)
        self.assertNotIn("SHA256SUMS", checksums)
        self.assertNotIn("ignored.txt", checksums)
        self.assertNotIn("untracked.txt", checksums)
        manifest = json.loads((self.root / "manifest.json").read_text("utf-8"))
        self.assertEqual(manifest["version"], "1.2.3")
        self.assertEqual(manifest["artifacts"][0]["format"], "git-tree")
        paths = [item["relative_path"] for item in manifest["artifacts"][0]["files"]]
        self.assertEqual(
            paths,
            sorted(paths, key=lambda path: path.encode("utf-8")),
        )
        self.assertIn("VERSION", paths)
        self.assertNotIn("manifest.json", paths)
        mixed = next(
            item
            for item in manifest["artifacts"][0]["files"]
            if item["relative_path"] == "mixed.txt"
        )
        binary = next(
            item
            for item in manifest["artifacts"][0]["files"]
            if item["relative_path"] == "binary.bin"
        )
        self.assertIsNone(mixed["line_ending"])
        self.assertEqual(binary["file_type"], "binary")
        self.assertIsNone(binary["encoding"])
        self.assertEqual(
            json.loads(stdout)["changed"],
            ["VERSION", "SHA256SUMS", "manifest.json"],
        )

    def test_dry_run_does_not_write(self):
        code, stdout, stderr = self.run_main(
            "--dry-run",
            "prepare",
            "--release-ref",
            "v1.2.3",
            "--release-date",
            "2026-08-18T12:00:00Z",
            "--metadata-file",
            str(self.metadata_path),
            "--repository-root",
            str(self.root),
        )

        self.assertEqual(code, 0, stderr)
        self.assertEqual(len(json.loads(stdout)["changed"]), 3)
        for path in ("VERSION", "SHA256SUMS", "manifest.json"):
            self.assertFalse((self.root / path).exists())

    def test_prepare_requires_force_without_a_terminal(self):
        with patch.object(ARTIFACTS.sys.stdin, "isatty", return_value=False):
            code, _, stderr = self.run_main(
                "prepare",
                "--release-ref",
                "v1.2.3",
                "--release-date",
                "2026-08-18T12:00:00Z",
                "--metadata-file",
                str(self.metadata_path),
                "--repository-root",
                str(self.root),
            )

        self.assertEqual(code, 1)
        self.assertIn("--force", stderr)

    def test_prepare_rejects_unknown_metadata(self):
        self.write_metadata(channel="")

        code, _, stderr = self.prepare()

        self.assertEqual(code, 1)
        self.assertIn("schema", stderr.lower())
        self.assertFalse((self.root / "VERSION").exists())

    def test_check_validates_index_and_tag(self):
        self.assertEqual(self.prepare()[0], 0)
        self.run_git("add", "VERSION", "SHA256SUMS", "manifest.json")

        code, stdout, stderr = self.run_main(
            "check", "--index", "--repository-root", str(self.root)
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout)["treeish"], "index")

        self.run_git("commit", "-m", "chore: prepare release artifacts")
        self.run_git("tag", "-a", "v1.2.3", "-m", "Release v1.2.3")
        code, stdout, stderr = self.run_main(
            "check",
            "--expected-ref",
            "v1.2.3",
            "--treeish",
            "v1.2.3",
            "--repository-root",
            str(self.root),
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout)["releaseRef"], "v1.2.3")

    def shallow_release(self, *, annotated, mismatch=False):
        code, _, error = self.prepare()
        self.assertEqual(code, 0, error)
        if mismatch:
            path = self.root / "manifest.json"
            manifest = json.loads(path.read_bytes())
            manifest["version"] = "1.2.4"
            path.write_text(json.dumps(manifest), encoding="utf-8")
        self.run_git("add", "VERSION", "SHA256SUMS", "manifest.json")
        self.run_git("commit", "-m", "test: prepare shallow release")
        tag_options = ["-a", "-m", "Release v1.2.3"] if annotated else []
        self.run_git("tag", "--no-sign", *tag_options, "v1.2.3")
        tag_sha = self.run_git("rev-parse", "refs/tags/v1.2.3")
        commit_sha = self.run_git("rev-parse", "HEAD")
        self.assertEqual(tag_sha != commit_sha, annotated)

        # A plain local clone ignores --depth. Use the file transport instead.
        checkout = Path(self.temporary.name) / "checkout"
        self.run_git(
            "clone",
            "--depth=1",
            "--branch=v1.2.3",
            self.root.resolve().as_uri(),
            str(checkout),
        )
        self.assertEqual(
            self.run_git("-C", str(checkout), "rev-list", "--count", "HEAD"), "1"
        )
        return checkout, tag_sha, commit_sha

    def check_shallow_release(self, checkout, sha):
        return self.run_main(
            "check",
            "--expected-ref",
            "v1.2.3",
            "--treeish",
            sha,
            "--repository-root",
            str(checkout),
        )

    def test_shallow_checkout_validates_annotated_tag_and_commit_shas(self):
        checkout, tag_sha, commit_sha = self.shallow_release(annotated=True)
        for sha in (tag_sha, commit_sha):
            with self.subTest(sha=sha):
                code, stdout, error = self.check_shallow_release(checkout, sha)
                self.assertEqual(code, 0, error)
                self.assertEqual(json.loads(stdout)["treeish"], sha)

    def test_shallow_checkout_validates_lightweight_tag(self):
        checkout, tag_sha, _ = self.shallow_release(annotated=False)
        code, stdout, error = self.check_shallow_release(checkout, tag_sha)
        self.assertEqual(code, 0, error)
        self.assertEqual(json.loads(stdout)["releaseRef"], "v1.2.3")

    def test_shallow_checkout_rejects_mismatched_manifest(self):
        checkout, _, commit_sha = self.shallow_release(annotated=True, mismatch=True)
        code, _, error = self.check_shallow_release(checkout, commit_sha)
        self.assertEqual(code, 1)
        self.assertIn("manifest version does not match the expected ref", error)

    def test_check_rejects_checksum_drift(self):
        self.assertEqual(self.prepare()[0], 0)
        (self.root / "SHA256SUMS").write_text(
            "0" * 64 + "  VERSION\n",
            encoding="utf-8",
        )
        self.run_git("add", "VERSION", "SHA256SUMS", "manifest.json")

        code, _, stderr = self.run_main(
            "check", "--index", "--repository-root", str(self.root)
        )

        self.assertEqual(code, 1)
        self.assertIn("SHA256SUMS", stderr)

    def test_prepare_accepts_full_semver(self):
        code, _, stderr = self.prepare("v2.0.0-rc.1+build.7")

        self.assertEqual(code, 0, stderr)
        self.assertEqual(
            (self.root / "VERSION").read_text(encoding="utf-8"),
            "2.0.0-rc.1+build.7\n",
        )

    def test_prepare_rejects_incomplete_nested_metadata(self):
        self.write_metadata(update={"strategy": "patch"})

        code, _, stderr = self.prepare()

        self.assertEqual(code, 1)
        self.assertIn("exact policy fields", stderr)

    def test_check_uses_template_and_schema_from_selected_git_content(self):
        self.assertEqual(self.prepare()[0], 0)
        self.run_git("add", "VERSION", "SHA256SUMS", "manifest.json")
        (self.root / "templates" / "release" / "manifest.template.json").write_text(
            "{}\n",
            encoding="utf-8",
        )
        (self.root / "templates" / "release" / "manifest.schema.json").write_text(
            "{}\n",
            encoding="utf-8",
        )

        code, _, stderr = self.run_main(
            "check", "--index", "--repository-root", str(self.root)
        )

        self.assertEqual(code, 0, stderr)

    def test_check_rejects_staged_template_drift(self):
        self.assertEqual(self.prepare()[0], 0)
        template_path = self.root / "templates" / "release" / "manifest.template.json"
        template_path.write_text("{}\n", encoding="utf-8")
        self.run_git(
            "add",
            "VERSION",
            "SHA256SUMS",
            "manifest.json",
            "templates/release/manifest.template.json",
        )

        code, _, stderr = self.run_main(
            "check", "--index", "--repository-root", str(self.root)
        )

        self.assertEqual(code, 1)
        self.assertIn("SHA256SUMS", stderr)


class RepositoryArtifactTests(unittest.TestCase):
    run_git = ReleaseArtifactTests.run_git
    run_main = ReleaseArtifactTests.run_main

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name) / "repository"
        self.root.mkdir()
        self.run_git("init")
        self.run_git("config", "user.name", "Repository Inventory Test")
        self.run_git("config", "user.email", "test@example.com")
        self.run_git("config", "core.autocrlf", "false")
        self.schema_path = (
            self.root / "templates/release/repository-manifest.schema.json"
        )
        self.schema_path.parent.mkdir(parents=True)
        shutil.copyfile(
            SOURCE_ROOT / "templates/release/repository-manifest.schema.json",
            self.schema_path,
        )
        (self.root / "tracked.txt").write_bytes(b"staged\n")
        self.run_git("add", ".")

    def tearDown(self):
        self.temporary.cleanup()

    def prepare(self, *options, dry_run=False):
        try:
            return self.run_main(
                "--dry-run" if dry_run else "--force",
                "prepare",
                "--kind",
                "repository",
                "--release-ref",
                "v1.0.0",
                "--release-date",
                "2026-09-12T12:00:00Z",
                "--repository-root",
                str(self.root),
                *options,
            )
        except SystemExit as error:
            return error.code, "", "CLI rejected repository preparation"

    def stage_outputs(self):
        self.run_git("add", "VERSION", "SHA256SUMS", "manifest.json")

    def test_skill_repository_commands_select_runnable_format(self):
        reference = (
            SOURCE_ROOT
            / ".agents/skills/git-commit-push-tag/references/git-commit-push-tag.txt"
        ).read_text(encoding="utf-8")
        commands = [
            shlex.split(
                block.replace("\\\n", " ")
                .replace("<tag>", "v1.0.0")
                .replace("<date-UTC>", "2026-09-12T12:00:00Z")
            )
            for block in re.findall(r"```text\n(.*?)```", reference, re.DOTALL)
            if "prepare --kind repository" in block
        ]
        self.assertEqual(
            len(commands), 2, "Document repository dry-run and apply commands"
        )
        self.run_git("commit", "-m", "test: initial repository fixture")
        before = (self.root / ".git/index").read_bytes()
        for command, option in zip(commands, ("--dry-run", "--force"), strict=True):
            self.assertEqual(command[:2], ["python", "tools/release-artifacts.py"])
            self.assertIn(option, command)
            self.assertNotIn("--metadata-file", command)
            code, _, error = self.run_main(
                *command[2:], "--repository-root", str(self.root)
            )
            self.assertEqual(code, 0, error)
            if option == "--dry-run":
                self.assertFalse((self.root / "manifest.json").exists())
                self.assertEqual((self.root / ".git/index").read_bytes(), before)
        self.stage_outputs()
        self.assertEqual(self.check("--index", "--expected-ref", "v1.0.0")[0], 0)

    def check(self, *options):
        return self.run_main("check", "--repository-root", str(self.root), *options)

    def test_unborn_index_prepares_inventory_and_first_tag_passes_existing_check(self):
        (self.root / "tracked.txt").write_bytes(b"unstaged drift\n")
        code, stdout, stderr = self.prepare("--index")
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout)["releaseRef"], "v1.0.0")
        manifest = json.loads((self.root / "manifest.json").read_bytes())
        self.assertEqual(
            set(manifest),
            {"manifest_version", "release_kind", "version", "release_date", "artifact"},
        )
        self.assertEqual(manifest["manifest_version"], "3.0.0")
        inventory = manifest["artifact"]
        tracked = next(
            item
            for item in inventory["files"]
            if item["relative_path"] == "tracked.txt"
        )
        self.assertEqual(
            tracked["sha256"],
            "9ac007af3de930baf647288da0c843b26a5f046a3fe1351f1bb039b242d22cdf",
        )
        self.assertEqual(tracked["size_bytes"], 7)
        self.stage_outputs()
        self.schema_path.write_text("invalid worktree schema", encoding="utf-8")
        for name in ("VERSION", "SHA256SUMS", "manifest.json"):
            (self.root / name).write_bytes(b"worktree drift")
        self.assertEqual(self.check("--index")[0], 0)
        self.run_git("commit", "-m", "test: first repository commit")
        self.run_git("tag", "-a", "v1.0.0", "-m", "Repository v1.0.0")
        code, stdout, stderr = self.check(
            "--treeish", "v1.0.0", "--expected-ref", "v1.0.0"
        )
        self.assertEqual(code, 0, stderr)
        self.assertEqual(json.loads(stdout)["treeish"], "v1.0.0")

    def test_repository_dry_run_does_not_write_or_change_index(self):
        before = self.run_git("ls-files", "--stage")
        code, stdout, stderr = self.prepare("--index", dry_run=True)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(
            json.loads(stdout)["changed"], ["VERSION", "SHA256SUMS", "manifest.json"]
        )
        self.assertEqual(self.run_git("ls-files", "--stage"), before)
        for name in ("VERSION", "SHA256SUMS", "manifest.json"):
            self.assertFalse((self.root / name).exists())

    def test_repository_preparation_uses_selected_schema_and_requires_it(self):
        self.schema_path.write_text(
            '{"type":"object","properties":{"release_kind":{"const":"deployment"}}}',
            encoding="utf-8",
        )
        self.run_git("add", str(self.schema_path))
        code, _, stderr = self.prepare("--index")
        self.assertEqual(code, 1)
        self.assertIn("schema", stderr)
        self.run_git("rm", "--cached", str(self.schema_path))
        code, _, stderr = self.prepare("--index")
        self.assertEqual(code, 1)
        self.assertIn("schema", stderr)
        self.assertFalse((self.root / "VERSION").exists())

    def test_repository_rejects_metadata_instead_of_ignoring_it(self):
        code, _, stderr = self.prepare(
            "--index", "--metadata-file", str(Path(self.temporary.name) / "absent.json")
        )
        self.assertEqual(code, 1)
        self.assertIn("metadata", stderr)

    def test_repository_preparation_rejects_invalid_ref_date_and_selection(self):
        for options in (
            ("--release-ref", "v01.0.0"),
            ("--release-date", "2026-09-12T14:00:00+02:00"),
            ("--release-date", "2026-02-30T12:00:00Z"),
        ):
            with self.subTest(options=options):
                self.assertEqual(self.prepare("--index", *options)[0], 1)
                self.assertFalse((self.root / "VERSION").exists())
        self.assertEqual(self.prepare("--index", "--treeish", "HEAD")[0], 2)
        self.assertEqual(self.prepare("--index", "--kind", "unknown")[0], 2)

    def test_deployment_still_requires_explicit_metadata(self):
        code, _, stderr = self.run_main(
            "prepare",
            "--release-ref",
            "v1.0.0",
            "--release-date",
            "2026-09-12T12:00:00Z",
            "--repository-root",
            str(self.root),
        )
        self.assertEqual(code, 1)
        self.assertIn("requires --metadata-file", stderr)
        self.assertFalse((self.root / "VERSION").exists())

    def test_repository_treeish_and_default_head_remain_distinct_from_index(self):
        self.run_git("commit", "-m", "test: repository fixture")
        (self.root / "tracked.txt").write_bytes(b"new staged data\n")
        self.run_git("add", "tracked.txt")
        for options in ((), ("--treeish", "HEAD")):
            code, _, stderr = self.prepare(*options)
            self.assertEqual(code, 0, stderr)
            self.assertIn(b"  tracked.txt\n", (self.root / "SHA256SUMS").read_bytes())
            manifest = json.loads((self.root / "manifest.json").read_bytes())
            record = next(
                item
                for item in manifest["artifact"]["files"]
                if item["relative_path"] == "tracked.txt"
            )
            self.assertEqual(record["size_bytes"], 7)

    def test_repository_check_rejects_missing_altered_controls_inventory_and_modes(
        self,
    ):
        self.assertEqual(self.prepare("--index")[0], 0)
        self.stage_outputs()
        originals = {
            name: (self.root / name).read_bytes()
            for name in ("VERSION", "SHA256SUMS", "manifest.json")
        }
        for name in (
            "VERSION",
            "SHA256SUMS",
            "templates/release/repository-manifest.schema.json",
        ):
            with self.subTest(missing=name):
                self.run_git("rm", "--cached", name)
                self.assertEqual(self.check("--index")[0], 1)
                self.run_git("add", name)
        for name in ("VERSION", "SHA256SUMS"):
            with self.subTest(altered=name):
                (self.root / name).write_bytes(b"incorrect\n")
                self.run_git("add", name)
                self.assertEqual(self.check("--index")[0], 1)
                (self.root / name).write_bytes(originals[name])
                self.run_git("add", name)
        for name in ("VERSION", "SHA256SUMS", "manifest.json", "tracked.txt"):
            with self.subTest(mode=name):
                self.run_git("update-index", "--chmod=+x", name)
                self.assertEqual(self.check("--index")[0], 1)
                self.run_git("update-index", "--chmod=-x", name)
        (self.root / "tracked.txt").write_bytes(b"altered inventory\n")
        self.run_git("add", "tracked.txt")
        self.assertEqual(self.check("--index")[0], 1)

    def test_repository_check_rejects_unsupported_manifest_and_invalid_values(self):
        self.assertEqual(self.prepare("--index")[0], 0)
        self.stage_outputs()
        original = json.loads((self.root / "manifest.json").read_bytes())
        mutations = (
            {"manifest_version": "9.0.0"},
            {"manifest_version": "2.0.0"},
            {"release_kind": "deployment"},
            {"release_kind": None},
            {"version": "01.0.0"},
            {"release_date": "2026-09-12T14:00:00+02:00"},
            {"release_date": "2026-02-30T12:00:00Z"},
            {"artifact": {**original["artifact"], "total_files": 999}},
            {"artifact": {**original["artifact"], "files": []}},
            {"artifact": {**original["artifact"], "size_bytes": 0}},
            {"artifact": {**original["artifact"], "sha256": "0" * 64}},
            {"artifact": {**original["artifact"], "format": "zip"}},
            {"metadata": {"author": "invented"}},
            {"artifact": {**original["artifact"], "built_at": "2026-09-11T12:00:00Z"}},
        )
        for mutation in mutations:
            with self.subTest(mutation=mutation):
                (self.root / "manifest.json").write_text(
                    json.dumps({**original, **mutation}), encoding="utf-8"
                )
                self.run_git("add", "manifest.json")
                self.assertEqual(self.check("--index")[0], 1)
        (self.root / "manifest.json").write_bytes(b"[]")
        self.run_git("add", "manifest.json")
        self.assertEqual(self.check("--index")[0], 1)


class ReleaseArtifactOutputTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.cleanup_temporary_directory)
        self.root = Path(self.temporary.name)
        self.outputs = {
            "VERSION": b"new version\n",
            "SHA256SUMS": b"new checksums\n",
            "manifest.json": b"new manifest\n",
        }
        self.originals = {
            "VERSION": b"old version\n",
            "SHA256SUMS": b"old checksums\n",
            "manifest.json": b"old manifest\n",
        }
        for name, content in self.originals.items():
            (self.root / name).write_bytes(content)
        self.replace = os.replace
        self.replacement_error = OSError("blocked manifest replacement")

    def cleanup_temporary_directory(self):
        for attempt in range(3):
            try:
                self.temporary.cleanup()
                return
            except OSError:
                if attempt == 2:
                    raise
                time.sleep(0.1)

    def test_cleanup_retries_transient_directory_error(self):
        with (
            patch.object(
                self.temporary,
                "cleanup",
                side_effect=[OSError(145, "directory not empty"), None],
            ) as cleanup,
            patch("time.sleep") as sleep,
        ):
            self.cleanup_temporary_directory()
        self.assertEqual(cleanup.call_count, 2)
        sleep.assert_called_once_with(0.1)

    def replace_until_manifest(self, source, destination):
        if Path(destination) == self.root / "manifest.json":
            raise self.replacement_error
        self.replace(source, destination)

    def block_checksum_restore(self, source, destination):
        if (
            destination == self.root / "SHA256SUMS"
            and source.read_bytes() == self.originals["SHA256SUMS"]
        ):
            raise PermissionError("blocked checksum restoration")
        self.replace_until_manifest(source, destination)

    def test_write_outputs_removes_temp_after_fsync_failure(self):
        error = OSError("simulated disk full")
        with patch.object(ARTIFACTS.os, "fsync", side_effect=error):
            with self.assertRaises(ARTIFACTS.ReleaseArtifactError) as raised:
                ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertIs(raised.exception.__cause__, error)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])
        for name, content in self.originals.items():
            self.assertEqual((self.root / name).read_bytes(), content)

    def test_write_outputs_cleans_all_staged_files_after_later_fsync_failure(self):
        with patch.object(
            ARTIFACTS.os, "fsync", side_effect=[None, OSError("simulated disk full")]
        ):
            with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
                ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertEqual(list(self.root.glob(".*.tmp")), [])
        for name, content in self.originals.items():
            self.assertEqual((self.root / name).read_bytes(), content)

    def test_write_outputs_replaces_outputs_without_temp_residue(self):
        ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertEqual(list(self.root.glob(".*.tmp")), [])
        for name, content in self.outputs.items():
            self.assertEqual((self.root / name).read_bytes(), content)

    @unittest.skipIf(os.name == "nt", "POSIX mode bits")
    def test_write_outputs_preserves_access_permissions_only(self):
        version = self.root / "VERSION"
        version.chmod(0o1640)
        ARTIFACTS.write_outputs(self.root, self.outputs)
        self.assertEqual(version.stat().st_mode & 0o7777, 0o640)

    def test_write_outputs_preserves_preexisting_temporary_file(self):
        unrelated = self.root / ".VERSION.unrelated.tmp"
        unrelated.write_bytes(b"unrelated\n")
        with patch.object(ARTIFACTS.os, "fsync", side_effect=OSError("disk full")):
            with self.assertRaises(ARTIFACTS.ReleaseArtifactError):
                ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertEqual(unrelated.read_bytes(), b"unrelated\n")
        self.assertEqual(list(self.root.glob(".*.tmp")), [unrelated])

    def test_write_outputs_restores_all_outputs_after_replace_failure(self):
        with patch.object(ARTIFACTS.os, "replace", self.replace_until_manifest):
            with self.assertRaises(ARTIFACTS.ReleaseArtifactError) as raised:
                ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertIs(raised.exception.__cause__, self.replacement_error)
        for name, content in self.originals.items():
            self.assertEqual((self.root / name).read_bytes(), content)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_publication_preserves_changes_to_pending_output(self):
        version = self.root / "VERSION"
        checksums = self.root / "SHA256SUMS"
        concurrent = b"concurrent checksums\n"
        for change in ("edit", "create", "delete"):
            with self.subTest(change=change):
                if change == "create":
                    checksums.unlink()
                else:
                    checksums.write_bytes(self.originals[checksums.name])

                def replace(source, destination):
                    self.replace(source, destination)
                    if (
                        destination == version
                        and version.read_bytes() == self.outputs["VERSION"]
                    ):
                        if change == "delete":
                            checksums.unlink()
                        else:
                            checksums.write_bytes(concurrent)

                with (
                    patch.object(ARTIFACTS.os, "replace", replace),
                    self.assertRaisesRegex(
                        ARTIFACTS.ReleaseArtifactError, "Concurrent change.*SHA256SUMS"
                    ),
                ):
                    ARTIFACTS.write_outputs(self.root, self.outputs)

                if change == "delete":
                    self.assertFalse(checksums.exists())
                else:
                    self.assertEqual(checksums.read_bytes(), concurrent)
                self.assertEqual(version.read_bytes(), self.originals[version.name])
                self.assertEqual(
                    (self.root / "manifest.json").read_bytes(),
                    self.originals["manifest.json"],
                )
                self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_rollback_preserves_same_size_edit_after_first_write(self):
        target = self.root / "VERSION"
        concurrent = b"alt version\n"
        self.assertEqual(len(concurrent), len(self.outputs[target.name]))

        def replace(source, destination):
            self.replace(source, destination)
            if destination == target:
                status = target.stat()
                target.write_bytes(concurrent)
                os.utime(target, ns=(status.st_atime_ns, status.st_mtime_ns))
                raise self.replacement_error

        with (
            patch.object(ARTIFACTS.os, "replace", replace),
            self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "Concurrent change"),
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertEqual(target.read_bytes(), concurrent)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_rollback_preserves_concurrent_changes_and_restores_other_outputs(self):
        for change in ("delete", "replace", "edit-new"):
            with self.subTest(change=change):
                target = self.root / "SHA256SUMS"
                if change == "edit-new":
                    target.unlink()
                else:
                    target.write_bytes(self.originals[target.name])
                concurrent = b"someone else's checksums\n"

                def replace(source, destination):
                    if destination == self.root / "manifest.json":
                        if change == "delete":
                            target.unlink()
                        elif change == "replace":
                            replacement = self.root / "replacement"
                            replacement.write_bytes(self.outputs[target.name])
                            self.replace(replacement, target)
                        else:
                            target.write_bytes(concurrent)
                        raise self.replacement_error
                    self.replace(source, destination)

                with (
                    patch.object(ARTIFACTS.os, "replace", replace),
                    self.assertRaises(ARTIFACTS.ReleaseArtifactError) as raised,
                ):
                    ARTIFACTS.write_outputs(self.root, self.outputs)

                if change == "delete":
                    self.assertFalse(target.exists())
                elif change == "replace":
                    self.assertEqual(target.read_bytes(), self.outputs[target.name])
                else:
                    self.assertEqual(target.read_bytes(), concurrent)
                self.assertIs(raised.exception.__cause__, self.replacement_error)
                self.assertIn("Concurrent change preserved", str(raised.exception))
                self.assertIn(target.name, str(raised.exception))
                for name in ("VERSION", "manifest.json"):
                    self.assertEqual(
                        (self.root / name).read_bytes(), self.originals[name]
                    )
                self.assertEqual(list(self.root.glob(".*.tmp")), [])

    @unittest.skipIf(os.name == "nt", "POSIX mode bits")
    def test_rollback_preserves_original_and_concurrently_changed_permissions(self):
        version = self.root / "VERSION"
        checksums = self.root / "SHA256SUMS"
        version.chmod(0o640)
        checksums.chmod(0o600)

        def replace(source, destination):
            if destination == self.root / "manifest.json":
                checksums.chmod(0o644)
                raise self.replacement_error
            self.replace(source, destination)

        with (
            patch.object(ARTIFACTS.os, "replace", replace),
            self.assertRaisesRegex(ARTIFACTS.ReleaseArtifactError, "Concurrent change"),
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)
        self.assertEqual(version.stat().st_mode & 0o777, 0o640)
        self.assertEqual(checksums.stat().st_mode & 0o777, 0o644)
        self.assertEqual(checksums.read_bytes(), self.outputs[checksums.name])

    def test_write_outputs_restores_every_output_after_interrupt_at_each_replace(self):
        for interrupted_at in range(1, len(self.outputs) + 1):
            with self.subTest(interrupted_at=interrupted_at):
                error = KeyboardInterrupt("publication interrupted")
                calls = 0

                def interrupt(source, destination):
                    nonlocal calls
                    calls += 1
                    if calls == interrupted_at:
                        raise error
                    self.replace(source, destination)

                with patch.object(ARTIFACTS.os, "replace", side_effect=interrupt):
                    with self.assertRaises(KeyboardInterrupt) as raised:
                        ARTIFACTS.write_outputs(self.root, self.outputs)
                self.assertIs(raised.exception, error)
                for name, content in self.originals.items():
                    self.assertEqual((self.root / name).read_bytes(), content)
                self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_interrupt_keeps_primary_restore_and_cleanup_diagnostics(self):
        error = KeyboardInterrupt("publication interrupted")
        unlink = Path.unlink

        def interrupt(source, destination):
            if Path(destination).name == "manifest.json":
                raise error
            if source.read_bytes() == self.originals["VERSION"]:
                raise OSError("restore blocked")
            self.replace(source, destination)

        def cleanup(path, *args, **kwargs):
            if path.name.startswith(".manifest.json."):
                raise OSError("cleanup blocked")
            return unlink(path, *args, **kwargs)

        with (
            patch.object(ARTIFACTS.os, "replace", side_effect=interrupt),
            patch.object(Path, "unlink", cleanup),
        ):
            with self.assertRaises(KeyboardInterrupt) as raised:
                ARTIFACTS.write_outputs(self.root, self.outputs)
        self.assertIs(raised.exception, error)
        self.assertEqual(
            (self.root / "SHA256SUMS").read_bytes(), self.originals["SHA256SUMS"]
        )
        notes = " ".join(raised.exception.__notes__)
        self.assertIn("restore blocked", notes)
        self.assertIn("cleanup blocked", notes)

    def test_interrupt_after_atomic_replacement_still_restores_the_target(self):
        error = KeyboardInterrupt("interrupted after replacement")

        def interrupt(source, destination):
            self.replace(source, destination)
            raise error

        with patch.object(ARTIFACTS.os, "replace", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt) as raised:
                ARTIFACTS.write_outputs(self.root, self.outputs)
        self.assertIs(raised.exception, error)
        for name, content in self.originals.items():
            self.assertEqual((self.root / name).read_bytes(), content)
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_write_outputs_restores_other_files_when_one_restore_fails(self):
        with (
            patch.object(ARTIFACTS.os, "replace", self.block_checksum_restore),
            self.assertRaises(Exception) as raised,
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertEqual((self.root / "VERSION").read_bytes(), b"old version\n")
        self.assertEqual((self.root / "SHA256SUMS").read_bytes(), b"new checksums\n")
        self.assertEqual((self.root / "manifest.json").read_bytes(), b"old manifest\n")
        self.assertIsInstance(raised.exception, ARTIFACTS.ReleaseArtifactError)
        self.assertIs(raised.exception.__cause__, self.replacement_error)
        self.assertIn("blocked manifest replacement", str(raised.exception))
        self.assertIn("SHA256SUMS", str(raised.exception))
        self.assertIn("blocked checksum restoration", str(raised.exception))
        self.assertEqual(list(self.root.glob(".*.tmp")), [])

    def test_write_outputs_removes_new_output_despite_another_restore_failure(self):
        (self.root / "VERSION").unlink()
        with (
            patch.object(ARTIFACTS.os, "replace", self.block_checksum_restore),
            self.assertRaises(Exception) as raised,
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertFalse((self.root / "VERSION").exists())
        self.assertIsInstance(raised.exception, ARTIFACTS.ReleaseArtifactError)
        self.assertIs(raised.exception.__cause__, self.replacement_error)

    def test_write_outputs_continues_cleanup_without_masking_write_failure(self):
        unlink = Path.unlink
        write_error = OSError("simulated disk full")

        def fail_version_cleanup(path, *args, **kwargs):
            if path.parent == self.root and path.name.startswith(".VERSION."):
                raise PermissionError("blocked temporary cleanup")
            return unlink(path, *args, **kwargs)

        with (
            patch.object(ARTIFACTS.os, "fsync", side_effect=[None, write_error]),
            patch.object(Path, "unlink", fail_version_cleanup),
            self.assertRaises(Exception) as raised,
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)

        remaining = list(self.root.glob(".*.tmp"))
        self.assertEqual(len(remaining), 1)
        self.assertTrue(remaining[0].name.startswith(".VERSION."))
        self.assertIsInstance(raised.exception, ARTIFACTS.ReleaseArtifactError)
        self.assertIs(raised.exception.__cause__, write_error)
        self.assertIn("simulated disk full", str(raised.exception))
        self.assertIn(str(remaining[0]), str(raised.exception))
        self.assertIn("blocked temporary cleanup", str(raised.exception))

    def test_write_outputs_reports_write_restore_and_cleanup_failures(self):
        unlink = Path.unlink

        def fail_manifest_cleanup(path, *args, **kwargs):
            if path.parent == self.root and path.name.startswith(".manifest.json."):
                raise PermissionError("blocked temporary cleanup")
            return unlink(path, *args, **kwargs)

        with (
            patch.object(ARTIFACTS.os, "replace", self.block_checksum_restore),
            patch.object(Path, "unlink", fail_manifest_cleanup),
            self.assertRaises(Exception) as raised,
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)

        self.assertEqual((self.root / "VERSION").read_bytes(), b"old version\n")
        self.assertIsInstance(raised.exception, ARTIFACTS.ReleaseArtifactError)
        self.assertIs(raised.exception.__cause__, self.replacement_error)
        diagnostic = str(raised.exception)
        for detail in (
            "blocked manifest replacement",
            "SHA256SUMS",
            "blocked checksum restoration",
            ".manifest.json.",
            "blocked temporary cleanup",
        ):
            self.assertIn(detail, diagnostic)

    def test_write_outputs_reports_cleanup_failure_after_successful_replacement(self):
        unlink = Path.unlink

        def fail_version_cleanup(path, *args, **kwargs):
            if path.parent == self.root and path.name.startswith(".VERSION."):
                raise PermissionError("blocked temporary cleanup")
            return unlink(path, *args, **kwargs)

        with (
            patch.object(Path, "unlink", fail_version_cleanup),
            self.assertRaises(Exception) as raised,
        ):
            ARTIFACTS.write_outputs(self.root, self.outputs)

        for name, content in self.outputs.items():
            self.assertEqual((self.root / name).read_bytes(), content)
        self.assertIsInstance(raised.exception, ARTIFACTS.ReleaseArtifactError)
        self.assertIn(".VERSION.", str(raised.exception))
        self.assertIn("blocked temporary cleanup", str(raised.exception))


class ReleaseDependencyTests(unittest.TestCase):
    def test_release_lock_preserves_shared_versions_and_hashes_without_linters(self):
        def declarations(path):
            text = path.read_text(encoding="utf-8")
            blocks = re.split(
                r"(?m)^(?=[A-Za-z][A-Za-z0-9_.-]*(?:\[[^\]]+\])?==)", text
            )
            result = {}
            for block in blocks:
                match = re.match(r"([A-Za-z0-9_.-]+)(\[[^\]]+\])?==([^\s\\]+)", block)
                if match:
                    hashes = set(re.findall(r"--hash=sha256:([0-9a-f]{64})\b", block))
                    self.assertTrue(hashes, match.group(1))
                    result[match.group(1)] = (match.group(3), hashes, match.group(2))
            return result

        release = declarations(SOURCE_ROOT / "tools/release-artifacts-requirements.txt")
        quality = declarations(SOURCE_ROOT / "tools/quality/requirements.lock")
        self.assertIn("jsonschema", release)
        self.assertEqual(release["jsonschema"][2], "[format]")
        self.assertLess(len(release), len(quality))
        for name, (version, hashes, _extras) in release.items():
            with self.subTest(name=name):
                self.assertIn(name, quality)
                self.assertEqual((version, hashes), quality[name][:2])
        for name in ("codespell", "coverage", "mypy", "ruff", "yamllint", "pyyaml"):
            self.assertNotIn(name, release)


if __name__ == "__main__":
    unittest.main()
