"""Cover initializer safety and index preparation using real package fixtures."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import ctypes
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

import test_git_init as initializer_fixtures


SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE / "tools"))
try:
    SPEC = importlib.util.spec_from_file_location(
        "initialize_repository", SOURCE / "tools/initialize-repository.py"
    )
    assert SPEC is not None and SPEC.loader is not None
    INITIALIZER = importlib.util.module_from_spec(SPEC)
    SPEC.loader.exec_module(INITIALIZER)
finally:
    sys.path.remove(str(SOURCE / "tools"))


class PackageInitializerTests(unittest.TestCase):
    def setUp(self):
        self.fixture = initializer_fixtures.InitializerTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root = self.fixture.root
        self.environment = patch.dict(os.environ, self.fixture.env, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.inventory = json.loads((self.root / "_starter-kit-files.json").read_text())

    def cli(self, *arguments):
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.object(
                sys,
                "argv",
                ["initialize-repository.py", *arguments, "--path", str(self.root)],
            ),
            redirect_stdout(output),
            redirect_stderr(errors),
        ):
            result = INITIALIZER.main()
        return result, output.getvalue(), errors.getvalue()

    def test_all_supported_inventories_identify_only_existing_system_paths(self):
        for schema in (1, 2, 3):
            with self.subTest(schema=schema):
                self.inventory["schemaVersion"] = schema
                self.fixture.write(
                    "_starter-kit-files.json", json.dumps(self.inventory)
                )
                modes = INITIALIZER.validate(self.root)
                self.assertEqual(modes["runner"], "100755")
                self.assertTrue(INITIALIZER.REQUIRED.issubset(modes))
                self.assertFalse((self.root / ".git").exists())

    @unittest.skipUnless(os.name == "nt", "Windows short paths are required")
    def test_short_alias_inventory_stays_confined(self):
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.GetShortPathNameW.argtypes = [
            ctypes.c_wchar_p,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
        ]
        buffer = ctypes.create_unicode_buffer(32768)
        self.assertGreater(
            api.GetShortPathNameW(str(self.root), buffer, len(buffer)), 0
        )
        short_root = Path(buffer.value)
        if short_root == self.root.resolve():
            self.skipTest("The fixture volume does not provide a short alias")
        self.assertEqual(short_root.resolve(), self.root.resolve())
        for schema in (1, 2, 3):
            with self.subTest(schema=schema):
                self.inventory["schemaVersion"] = schema
                self.fixture.write(
                    "_starter-kit-files.json", json.dumps(self.inventory)
                )
                self.assertTrue(
                    INITIALIZER.REQUIRED.issubset(INITIALIZER.validate(short_root))
                )
        outside = self.root.parent / "outside-inventory"
        outside.mkdir()
        (outside / "value.txt").write_text("outside\n", encoding="utf-8")
        link = self.root / "escape"
        import _winapi

        _winapi.CreateJunction(str(outside), str(link))
        try:
            self.inventory["files"].append(
                {"path": "escape/value.txt", "mode": "100644"}
            )
            self.fixture.write("_starter-kit-files.json", json.dumps(self.inventory))
            with self.assertRaisesRegex(
                INITIALIZER.InitializationError, "outside target"
            ):
                INITIALIZER.load_inventory(short_root)
        finally:
            link.rmdir()

    def test_malformed_and_unsafe_inventory_rejects_without_writes(self):
        cases = (
            {},
            {"schemaVersion": True, "files": self.inventory["files"]},
            {"schemaVersion": 4, "files": self.inventory["files"]},
            {"schemaVersion": 3, "files": []},
            {"schemaVersion": 3, "files": ["not an entry"]},
            {"schemaVersion": 3, "files": [{"path": "../outside", "mode": "100644"}]},
            {"schemaVersion": 3, "files": [{"path": "runner", "mode": []}]},
            {"schemaVersion": 3, "files": [{"path": "missing", "mode": "100644"}]},
            {"schemaVersion": 3, "files": [{"path": "runner", "mode": "100777"}]},
            {
                "schemaVersion": 3,
                "files": [*self.inventory["files"], self.inventory["files"][0]],
            },
        )
        for case in cases:
            with self.subTest(case=case):
                self.fixture.write("_starter-kit-files.json", json.dumps(case))
                before = self.fixture.snapshot()
                with self.assertRaises(INITIALIZER.InitializationError):
                    INITIALIZER.load_inventory(self.root)
                self.assertEqual(self.fixture.snapshot(), before)

    def test_missing_inventory_and_required_runtime_are_rejected(self):
        (self.root / "_starter-kit-files.json").unlink()
        with self.assertRaisesRegex(INITIALIZER.InitializationError, "release ZIP"):
            INITIALIZER.load_inventory(self.root)
        self.inventory["files"] = [
            entry
            for entry in self.inventory["files"]
            if entry["path"] != "tools/process_runner.py"
        ]
        self.fixture.write("_starter-kit-files.json", json.dumps(self.inventory))
        with self.assertRaisesRegex(
            INITIALIZER.InitializationError, "required initializer"
        ):
            INITIALIZER.load_inventory(self.root)

    def test_inventory_rejects_modified_system_files_in_each_schema(self):
        self.fixture.write("runner", "#!/bin/sh\nexit 1\n")
        for schema in (1, 2, 3):
            with self.subTest(schema=schema):
                self.inventory["schemaVersion"] = schema
                entry = next(
                    item for item in self.inventory["files"] if item["path"] == "runner"
                )
                entry["strategy"] = "initialize-only"
                self.fixture.write(INITIALIZER.INVENTORY, json.dumps(self.inventory))
                before = self.fixture.snapshot()
                with self.assertRaisesRegex(
                    INITIALIZER.InitializationError, "SHA-256 mismatch: runner"
                ):
                    INITIALIZER.load_inventory(self.root)
                self.assertEqual(self.fixture.snapshot(), before)

    def test_inventory_rejects_invalid_or_missing_hashes(self):
        entry = self.inventory["files"][0]
        for digest in (None, "", 42, "a" * 63, "x" * 64):
            with self.subTest(digest=digest):
                if digest is None:
                    entry.pop("sha256")
                else:
                    entry["sha256"] = digest
                self.fixture.write(INITIALIZER.INVENTORY, json.dumps(self.inventory))
                with self.assertRaisesRegex(
                    INITIALIZER.InitializationError, "Invalid package SHA-256"
                ):
                    INITIALIZER.load_inventory(self.root)

    def test_inventory_allows_personalized_files_with_trusted_inventory(self):
        self.fixture.write(".starter-kit-project.json", "{}\n")
        self.fixture.inventory()
        trusted = hashlib.sha256((self.root / INITIALIZER.INVENTORY).read_bytes())
        self.fixture.write(".starter-kit-project.json", '{"name":"example"}\n')
        self.fixture.write("README.md", "# My project\n")
        with patch.dict(
            os.environ, {"GSK_TRUSTED_INVENTORY_SHA256": trusted.hexdigest()}
        ):
            self.assertIn("README.md", INITIALIZER.load_inventory(self.root))
            self.fixture.write("runner", "changed\n")
            self.fixture.inventory()
            with self.assertRaisesRegex(
                INITIALIZER.InitializationError, "Trusted inventory SHA-256 mismatch"
            ):
                INITIALIZER.load_inventory(self.root)

    def test_inventory_precedes_import_of_packaged_helpers(self):
        script = self.root / "tools/initialize-repository.py"
        script.write_bytes((SOURCE / "tools/initialize-repository.py").read_bytes())
        self.fixture.inventory()
        for name in ("tools/process_runner.py", "tools/release-artifacts.py"):
            with self.subTest(helper=name):
                helper = self.root / name
                original = helper.read_bytes()
                helper.write_bytes(
                    b"raise RuntimeError('imported before validation')\n"
                )
                try:
                    result = subprocess.run(
                        [
                            sys.executable,
                            "-B",
                            str(script),
                            "validate",
                            "--path",
                            str(self.root),
                        ],
                        capture_output=True,
                        text=True,
                        timeout=30,
                    )
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(f"Package SHA-256 mismatch: {name}", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
                finally:
                    helper.write_bytes(original)

    def test_validate_rejects_invalid_tag_before_git_initialization(self):
        before = self.fixture.snapshot()
        for options in ((), ("--dry-run",)):
            with self.subTest(options=options):
                code, _, error = self.cli("validate", "--tag", "V1.2.3", *options)
                self.assertEqual(code, 1)
                self.assertIn("SemVer", error)
                self.assertEqual(self.fixture.snapshot(), before)

    def test_application_source_blocks_initial_system_commit(self):
        self.fixture.write("app/value.py", "value = 42\n")
        before = self.fixture.snapshot()
        code, _, error = self.cli("validate")
        self.assertEqual(code, 1)
        self.assertIn("Application files cannot enter", error)
        self.assertEqual(self.fixture.snapshot(), before)

    def test_static_context_rejects_extra_or_modified_content_before_git(self):
        context = self.root / "tools/git-inventory-context"
        for relative in (
            "config",
            "index",
            "app.py",
            "objects/app.py",
            "refs/main",
            "hooks/pre-commit",
        ):
            with self.subTest(extra=relative):
                path = context / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"unexpected\n")
                before = self.fixture.snapshot()
                with patch.object(INITIALIZER, "run") as git:
                    with self.assertRaisesRegex(
                        INITIALIZER.InitializationError, "inventory context"
                    ):
                        INITIALIZER.committable_files(self.root)
                    git.assert_not_called()
                self.assertEqual(self.fixture.snapshot(), before)
                path.unlink()
                if relative.startswith("hooks/"):
                    path.parent.rmdir()
        for relative in ("HEAD", "objects/.gitkeep", "refs/.gitkeep"):
            with self.subTest(modified=relative):
                path = context / relative
                original = path.read_bytes()
                path.write_bytes(b"altered\n")
                with patch.object(INITIALIZER, "run") as git:
                    with self.assertRaisesRegex(
                        INITIALIZER.InitializationError, "inventory context"
                    ):
                        INITIALIZER.committable_files(self.root)
                    git.assert_not_called()
                path.write_bytes(original)
        (context / "HEAD").unlink()
        (context / "HEAD").mkdir()
        with patch.object(INITIALIZER, "run") as git:
            with self.assertRaisesRegex(
                INITIALIZER.InitializationError, "inventory context"
            ):
                INITIALIZER.committable_files(self.root)
            git.assert_not_called()

    def test_static_context_rejects_real_directory_links(self):
        for relative in (
            "tools",
            "tools/git-inventory-context",
            "tools/git-inventory-context/objects",
            "tools/git-inventory-context/refs",
        ):
            with self.subTest(directory=relative):
                path = self.root / relative
                saved = path.with_name(path.name + "-original")
                path.rename(saved)
                linked = False
                try:
                    if os.name == "nt":
                        import _winapi

                        _winapi.CreateJunction(str(saved), str(path))
                    else:
                        path.symlink_to(saved, target_is_directory=True)
                    linked = True
                    with patch.object(INITIALIZER, "run") as git:
                        with self.assertRaisesRegex(
                            INITIALIZER.InitializationError, "inventory context"
                        ):
                            INITIALIZER.committable_files(self.root)
                        git.assert_not_called()
                finally:
                    if linked and os.name == "nt":
                        path.rmdir()
                    elif linked:
                        path.unlink()
                    saved.rename(path)

    def test_static_context_rejects_real_file_symlink(self):
        path = self.root / "tools/git-inventory-context/HEAD"
        saved = self.root.parent / "original-head"
        path.rename(saved)
        try:
            try:
                path.symlink_to(saved)
            except OSError as error:
                if os.name == "nt" and getattr(error, "winerror", None) == 1314:
                    self.skipTest("Windows symlink privilege is unavailable")
                raise
            with patch.object(INITIALIZER, "run") as git:
                with self.assertRaisesRegex(
                    INITIALIZER.InitializationError, "inventory context"
                ):
                    INITIALIZER.committable_files(self.root)
                git.assert_not_called()
        finally:
            if path.is_symlink():
                path.unlink()
            saved.rename(path)

    def test_zip_ignore_inventory_matches_real_git_hierarchy(self):
        global_ignore = self.root.parent / "global.ignore"
        global_ignore.write_text("*.global\nroot-wins.txt\n", encoding="utf-8")
        self.fixture.git("config", "--global", "core.excludesFile", str(global_ignore))
        self.fixture.write(
            ".gitignore",
            "*.tmp\n!keep.tmp\n/root.txt\nblocked/\n!blocked/keep.txt\nopen/*\n!open/kept/\n!root-wins.txt\n",
        )
        self.fixture.write("nested/.gitignore", "!local.tmp\n/only-here.txt\n*.local\n")
        for name in (
            "x.global",
            "root-wins.txt",
            "a.tmp",
            "keep.tmp",
            "root.txt",
            "nested/root.txt",
            "nested/local.tmp",
            "nested/a.tmp",
            "nested/only-here.txt",
            "other/only-here.txt",
            "nested/x.local",
            "blocked/keep.txt",
            "blocked/.gitignore",
            "open/lost.txt",
            "open/kept/value.txt",
            "application.py",
        ):
            self.fixture.write(name, "fixture\n")
        before = self.fixture.snapshot()
        actual = INITIALIZER.committable_files(self.root)
        self.assertEqual(self.fixture.snapshot(), before)
        self.fixture.git("init", "--initial-branch=main")
        expected = set(
            self.fixture.git(
                "ls-files", "--cached", "--others", "--exclude-standard"
            ).splitlines()
        )
        self.assertEqual(actual, expected)
        self.assertIn("application.py", actual)
        self.assertIn("nested/local.tmp", actual)
        self.assertNotIn("blocked/keep.txt", actual)
        self.fixture.write(".git/info/exclude", "application.py\n")
        self.fixture.git("add", "-f", "a.tmp")
        actual = INITIALIZER.committable_files(self.root)
        self.assertIn("a.tmp", actual)
        self.assertNotIn("application.py", actual)

    def test_invalid_schema_and_generated_directory_are_rejected(self):
        self.fixture.write(
            "templates/release/repository-manifest.schema.json", '{"type": 42}'
        )
        self.fixture.inventory()
        with self.assertRaisesRegex(
            INITIALIZER.InitializationError, "invalid repository schema"
        ):
            INITIALIZER.validate(self.root)
        (self.root / "VERSION").mkdir()
        with self.assertRaisesRegex(
            INITIALIZER.InitializationError, "Unsafe generated"
        ):
            INITIALIZER.load_inventory(self.root)

    def test_zip_inventory_preserves_relative_global_exclusions_and_ignorecase(self):
        self.fixture.write("global.ignore", "*.GLOBAL\n")
        self.fixture.write(".gitignore", "*.TEMP\n!Keep.TEMP\n")
        for name in (
            "lower.global",
            "upper.GLOBAL",
            "value.temp",
            "KeEp.TeMp",
        ):
            self.fixture.write(name, "fixture\n")
        self.fixture.git("config", "--global", "core.excludesFile", "global.ignore")
        self.fixture.git("config", "--global", "core.ignorecase", "true")
        actual = INITIALIZER.committable_files(self.root)
        self.fixture.git("init", "--initial-branch=main")
        expected = set(
            self.fixture.git("ls-files", "--others", "--exclude-standard").splitlines()
        )
        self.assertEqual(actual, expected)
        self.assertNotIn("lower.global", actual)
        self.assertNotIn("value.temp", actual)
        self.assertIn("KeEp.TeMp", actual)

    def test_zip_inventory_matches_git_byte_wildcards_and_non_ascii_case(self):
        self.fixture.write(
            ".gitignore",
            "question-?.txt\ndouble-??.txt\nliteral-é.txt\ncase-É.txt\nfile[[:digit:]].tmp\n",
        )
        for name in (
            "question-é.txt",
            "double-é.txt",
            "literal-é.txt",
            "case-é.txt",
            "file4.tmp",
        ):
            self.fixture.write(name, "fixture\n")
        self.fixture.git("config", "--global", "core.ignorecase", "true")
        actual = INITIALIZER.committable_files(self.root)
        self.fixture.git("init", "--initial-branch=main")
        expected = set(
            INITIALIZER.run(
                [
                    "git",
                    "-C",
                    str(self.root),
                    "ls-files",
                    "--others",
                    "--exclude-standard",
                    "-z",
                ]
            )
            .decode("utf-8")
            .split("\0")[:-1]
        )
        self.assertEqual(actual, expected)
        self.assertIn("question-é.txt", actual)
        self.assertNotIn("double-é.txt", actual)
        self.assertNotIn("literal-é.txt", actual)
        self.assertIn("case-é.txt", actual)

    def assert_prepare_rejected_without_writes(self):
        before = self.fixture.snapshot()
        modes = {name: (self.root / name).stat().st_mode for name in before}
        code, _, error = self.cli("prepare")
        self.assertEqual(code, 1, error)
        self.assertIn("prepare requires", error)
        self.assertEqual(self.fixture.snapshot(), before)
        self.assertEqual(
            {name: (self.root / name).stat().st_mode for name in before}, modes
        )

    def test_prepare_refuses_inherited_git_paths_without_mutation(self):
        self.fixture.git("init", "--initial-branch=main")
        redirects = self.fixture.redirected_git_paths()
        before = self.fixture.snapshot(self.root.parent)
        for key, path in redirects.items():
            with patch.dict(os.environ, {key: str(path)}):
                for options in (("--dry-run",), ()):
                    with self.subTest(key=key, options=options):
                        code, _, error = self.cli("prepare", *options)
                        self.assertEqual(code, 1, error)
                        self.assertIn(key, error)
                        self.assertEqual(
                            self.fixture.snapshot(self.root.parent), before
                        )

    def test_validate_accepts_an_isolated_index_without_writing(self):
        self.fixture.git("init", "--initial-branch=main")
        index = str(self.root.parent / "isolated index")
        self.fixture.env["GIT_INDEX_FILE"] = index
        self.fixture.git("add", "README.md")
        before = self.fixture.snapshot(self.root.parent)
        with patch.dict(os.environ, {"GIT_INDEX_FILE": index}):
            code, _, error = self.cli("validate")
        self.assertEqual(code, 0, error)
        self.assertEqual(self.fixture.snapshot(self.root.parent), before)

    def test_prepare_rejects_uninitialized_package(self):
        self.assert_prepare_rejected_without_writes()

    def test_initializer_rejects_hard_links_without_changing_shared_files(self):
        self.fixture.git("init", "--initial-branch=main")
        self.fixture.write("VERSION", "previous version\n")
        for name in ("runner", "CHANGELOG.md", "VERSION", INITIALIZER.INVENTORY):
            with self.subTest(name=name):
                path = self.root / name
                path.chmod(0o600)
                external = self.root.parent / name
                external.hardlink_to(path)
                before = self.fixture.snapshot()
                content, mode = external.read_bytes(), external.stat().st_mode
                try:
                    for operation in ("validate", "prepare"):
                        with self.subTest(operation=operation):
                            code, _, error = self.cli(operation)
                            self.assertEqual(external.read_bytes(), content)
                            self.assertEqual(external.stat().st_mode, mode)
                            self.assertEqual(code, 1, error)
                            self.assertIn(name, error)
                            self.assertEqual(self.fixture.snapshot(), before)
                finally:
                    external.unlink()

    def test_prepare_rejects_subdirectory_of_unborn_repository(self):
        self.fixture.git("-C", "..", "init", "--initial-branch=main")
        self.assert_prepare_rejected_without_writes()
        self.assertFalse((self.root.parent / ".git/index").exists())

    def test_prepare_rejects_other_unborn_branch(self):
        self.fixture.git("init", "--initial-branch=other")
        self.fixture.git("add", "--", "README.md")
        self.assert_prepare_rejected_without_writes()

    def test_prepare_rejects_history_on_main_or_another_branch(self):
        self.fixture.git("init", "--initial-branch=main")
        self.fixture.git("add", "--", "README.md")
        self.fixture.git("commit", "-m", "test: existing history")
        self.assert_prepare_rejected_without_writes()
        self.fixture.git("branch", "-m", "previous")
        self.fixture.git("symbolic-ref", "HEAD", "refs/heads/main")
        self.assert_prepare_rejected_without_writes()

    def test_cli_dry_run_is_read_only_and_real_prepare_builds_checked_index(self):
        before = self.fixture.snapshot()
        code, output, error = self.cli("validate", "--dry-run")
        self.assertEqual((code, error), (0, ""))
        self.assertIn("Dry run:", output)
        self.assertEqual(self.fixture.snapshot(), before)
        code, _, error = self.cli("validate")
        self.assertEqual((code, error), (0, ""))
        self.fixture.git("init", "--initial-branch=main")
        code, _, error = self.cli("prepare", "--tag", "v1.0.0")
        self.assertEqual((code, error), (0, ""))
        self.assertEqual((self.root / "VERSION").read_text().strip(), "1.0.0")
        self.assertEqual(self.fixture.git("symbolic-ref", "--short", "HEAD"), "main")
        staged = self.fixture.git("ls-files", "--stage")
        self.assertIn("100755", staged)
        self.assertIn("SHA256SUMS", staged)
        self.assertIn("manifest.json", staged)
        context_entries = [
            line
            for line in staged.splitlines()
            if "\ttools/git-inventory-context/" in line
        ]
        self.assertEqual(len(context_entries), 3)
        self.assertTrue(all(line.startswith("100644 ") for line in context_entries))
        self.assertFalse(self.fixture.git("rev-list", "--all", "--max-count=1"))

    def test_real_failed_git_command_preserves_error(self):
        with self.assertRaisesRegex(
            INITIALIZER.InitializationError, "not a git repository"
        ):
            INITIALIZER.run(
                ["git", f"--git-dir={self.root / 'absent.git'}", "rev-parse", "HEAD"]
            )


if __name__ == "__main__":
    unittest.main()
