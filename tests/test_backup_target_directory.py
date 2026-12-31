from __future__ import annotations

import errno
import hashlib
import importlib.util
import io
import os
import shutil
import stat
import subprocess
import sys
import time
import unittest
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory, gettempdir
from threading import Barrier
from types import SimpleNamespace
from unittest import mock

from fixture_cleanup import cleanup_temporary_directory

SCRIPT_PATH = (
    Path(__file__).resolve().parents[1] / "tools" / "backup-target-directory.py"
)


def load_script_module():
    spec = importlib.util.spec_from_file_location(
        "backup_target_directory", SCRIPT_PATH
    )
    module = importlib.util.module_from_spec(spec)
    if spec.loader is None:
        raise RuntimeError("Unable to load backup-target-directory.py.")
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def create_junction(link: Path, destination: Path) -> None:
    subprocess.run(
        [
            "pwsh",
            "-NoProfile",
            "-Command",
            "New-Item -ItemType Junction -Path $env:BACKUP_TEST_LINK "
            "-Target $env:BACKUP_TEST_TARGET -ErrorAction Stop | Out-Null",
        ],
        env={
            **os.environ,
            "BACKUP_TEST_LINK": str(link),
            "BACKUP_TEST_TARGET": str(destination),
        },
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    )


class BackupTargetDirectoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = load_script_module()

    def run_cli(self, *args: str) -> tuple[int, str]:
        output = io.StringIO()
        with mock.patch.object(self.script, "_is_linux_root", return_value=False):
            with mock.patch.object(
                self.script,
                "resolve_git_identity",
                return_value=(
                    self.script.DEFAULT_HEAD,
                    self.script.DEFAULT_SEMVER_TAG,
                ),
            ):
                with redirect_stdout(output):
                    code = self.script.main(list(args))
        return code, output.getvalue()

    def run_git(self, directory: Path, *args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(directory), *args],
            check=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        return result.stdout.strip()

    def test_escaped_trailing_slash_arguments_are_reassembled(self) -> None:
        source = "G:\\Mon Drive\\Datalog\\Projects\\SWIFT\\vendor-interface-validation"
        target = "G:\\Mon Drive\\Backup\\Datalog\\vendor-interface-validation"

        normalized_args = self.script.normalize_escaped_windows_args(
            [
                "-d",
                f'{source}" -t G:\\Mon',
                'Drive\\Backup\\Datalog\\vendor-interface-validation"',
            ]
        )

        self.assertEqual(normalized_args, ["-d", source, "-t", target])

    def test_path_repair_preserves_following_option_tokens(self) -> None:
        for option in ("--unknown", "-x", "--target-directory=target", "--"):
            with self.subTest(option=option):
                arguments = ["-d", "source", option]
                self.assertEqual(
                    self.script.normalize_escaped_windows_args(arguments), arguments
                )

    def test_unknown_cli_options_fail_before_backup(self) -> None:
        for option in ("--unknown", "-x", "--unknown=value"):
            with (
                self.subTest(option=option),
                mock.patch.object(
                    self.script,
                    "run_backup",
                    side_effect=AssertionError("Backup must not start for invalid CLI"),
                ),
            ):
                code, output = self.run_cli("-d", "source", option, "-t", "target")
                self.assertEqual(code, 2, output)
                self.assertIn(option, output)

    def test_mixed_path_option_syntax_preserves_equals_and_hyphen_paths(self) -> None:
        arguments = self.script.normalize_escaped_windows_args(
            [
                "-d",
                "source",
                "with spaces",
                "--target-directory=-target with spaces",
                "--buffer-directory=-buffer",
                "--dry-run",
            ]
        )
        parsed = self.script.build_parser().parse_args(arguments)
        self.assertEqual(parsed.source_directory, "source with spaces")
        self.assertEqual(parsed.target_directory, "-target with spaces")
        self.assertEqual(parsed.buffer_directory, "-buffer")
        self.assertTrue(parsed.dry_run)

    def test_archive_name_includes_normalized_source_head_and_tag(self) -> None:
        archive_name = self.script.build_archive_name(
            "Répertoire Source",
            "20260718-125229",
            "ac42ebea5d4a",
            "v1.0.0",
        )

        self.assertEqual(
            archive_name,
            "repertoire-source-20260718-125229-ac42ebea5d4a-v1.0.0.zip",
        )

    def test_git_identity_uses_placeholders_without_readable_head(self) -> None:
        source = Path("source")
        with mock.patch.object(
            self.script,
            "run_git",
            return_value=None,
        ) as run_git:
            identity = self.script.resolve_git_identity(source)

        self.assertEqual(
            identity,
            (self.script.DEFAULT_HEAD, self.script.DEFAULT_SEMVER_TAG),
        )
        run_git.assert_called_once_with(
            source,
            "rev-parse",
            "--short=12",
            "HEAD",
        )

    def test_git_identity_rejects_invalid_head_output(self) -> None:
        with mock.patch.object(
            self.script,
            "run_git",
            return_value="not-a-commit\n",
        ):
            identity = self.script.resolve_git_identity(Path("source"))

        self.assertEqual(
            identity,
            (self.script.DEFAULT_HEAD, self.script.DEFAULT_SEMVER_TAG),
        )

    def test_git_identity_uses_tag_placeholder_when_tags_are_unreadable(
        self,
    ) -> None:
        with mock.patch.object(
            self.script,
            "run_git",
            side_effect=["abcdef123456\n", None],
        ):
            identity = self.script.resolve_git_identity(Path("source"))

        self.assertEqual(identity, ("abcdef123456", self.script.DEFAULT_SEMVER_TAG))

    def test_git_identity_selects_first_semver_tag_on_captured_head(self) -> None:
        source = Path("source")
        with mock.patch.object(
            self.script,
            "run_git",
            side_effect=[
                "abcdef123456\n",
                "release-candidate\nv1.2.3\nv1.2.2\n",
            ],
        ) as run_git:
            identity = self.script.resolve_git_identity(source)

        self.assertEqual(identity, ("abcdef123456", "v1.2.3"))
        self.assertEqual(
            run_git.call_args_list,
            [
                mock.call(source, "rev-parse", "--short=12", "HEAD"),
                mock.call(
                    source,
                    "tag",
                    "--sort=-creatordate",
                    "--points-at",
                    "abcdef123456",
                ),
            ],
        )

    def test_run_git_returns_none_when_git_is_unavailable(self) -> None:
        with mock.patch.object(
            self.script.subprocess,
            "run",
            side_effect=FileNotFoundError,
        ):
            output = self.script.run_git(Path("source"), "rev-parse", "HEAD")

        self.assertIsNone(output)

    @unittest.skipUnless(shutil.which("git"), "Git is required for this test.")
    def test_git_identity_requires_semver_tag_on_exact_head(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "repository"
            source.mkdir()

            with mock.patch.dict(os.environ, {"GIT_CEILING_DIRECTORIES": temp_dir}):
                self.assertEqual(
                    self.script.resolve_git_identity(source),
                    (self.script.DEFAULT_HEAD, self.script.DEFAULT_SEMVER_TAG),
                )

            self.run_git(source, "init", "--quiet")
            self.assertEqual(
                self.script.resolve_git_identity(source),
                (self.script.DEFAULT_HEAD, self.script.DEFAULT_SEMVER_TAG),
            )

            self.run_git(source, "config", "user.name", "Backup Test")
            self.run_git(
                source,
                "config",
                "user.email",
                "backup-test@example.invalid",
            )
            self.run_git(source, "config", "commit.gpgSign", "false")
            self.run_git(source, "config", "tag.gpgSign", "false")

            tracked_file = source / "tracked.txt"
            tracked_file.write_text("first\n", encoding="utf-8")
            self.run_git(source, "add", "tracked.txt")
            self.run_git(source, "commit", "--quiet", "-m", "first")
            first_head = self.run_git(
                source,
                "rev-parse",
                "--short=12",
                "HEAD",
            )
            self.run_git(source, "tag", "-a", "v1.0.0", "-m", "v1.0.0")

            self.assertEqual(
                self.script.resolve_git_identity(source),
                (first_head, "v1.0.0"),
            )

            tracked_file.write_text("second\n", encoding="utf-8")
            self.run_git(source, "add", "tracked.txt")
            self.run_git(source, "commit", "--quiet", "-m", "second")
            second_head = self.run_git(
                source,
                "rev-parse",
                "--short=12",
                "HEAD",
            )

            self.assertEqual(
                self.script.resolve_git_identity(source),
                (second_head, self.script.DEFAULT_SEMVER_TAG),
            )

            self.run_git(source, "tag", "release-candidate")
            self.assertEqual(
                self.script.resolve_git_identity(source),
                (second_head, self.script.DEFAULT_SEMVER_TAG),
            )

            self.run_git(source, "tag", "v1.1.0")
            self.assertEqual(
                self.script.resolve_git_identity(source),
                (second_head, "v1.1.0"),
            )

    def test_dry_run_accepts_split_windows_target_directory(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "source with spaces"
            target = temp_path / "target with spaces"
            buffer_directory = temp_path / "buffer with spaces"
            source.mkdir()
            target.mkdir()
            buffer_directory.mkdir()

            target_parts = str(target).split(" ")
            target_parts[-1] = f'{target_parts[-1]}"'

            with mock.patch.object(
                self.script,
                "current_timestamp",
                return_value="20260718-125229",
            ):
                code, output = self.run_cli(
                    "--dry-run",
                    "-d",
                    f'{source}" -t {target_parts[0]}',
                    *target_parts[1:],
                    "-b",
                    str(buffer_directory),
                )

            self.assertEqual(code, 0)
            self.assertIn("[INFO ] Using source directory:", output)
            self.assertIn("[INFO ] Using target directory:", output)
            self.assertIn(
                "source-with-spaces-20260718-125229-000000000000-v0.0.0.zip",
                output,
            )
            self.assertIn("[INFO ] Dry run completed without modifying data.", output)
            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(list(buffer_directory.iterdir()), [])

    def test_help_and_version_follow_cli_contract(self) -> None:
        help_code, help_output = self.run_cli("--help")
        version_code, version_output = self.run_cli("--version")

        self.assertEqual(help_code, 0)
        self.assertEqual(version_code, 0)
        self.assertEqual(version_output, f"{self.script.VERSION}\n")
        option_lines = (
            "  -h, --help",
            "  --version",
            "  --dry-run",
            "  -v, --verbose",
        )
        option_positions = [help_output.index(line) for line in option_lines]
        self.assertEqual(option_positions, sorted(option_positions))

    def test_missing_cli_arguments_report_usage_on_stdout(self) -> None:
        output = io.StringIO()

        with redirect_stdout(output):
            code = self.script.main([])

        self.assertEqual(code, 2)
        self.assertIn("usage: backup-target-directory.py", output.getvalue())
        self.assertIn("the following arguments are required", output.getvalue())

    def test_missing_source_is_reported_without_writing_target(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            missing_source = temp_path / "missing-source"
            target = temp_path / "target"
            target.mkdir()

            code, output = self.run_cli(
                "--source-directory",
                str(missing_source),
                "--target-directory",
                str(target),
            )

            self.assertEqual(code, 1)
            self.assertIn(
                f"[FATAL] Source directory does not exist: {missing_source}",
                output,
            )
            self.assertEqual(list(target.iterdir()), [])

    def test_target_file_is_reported_without_modifying_it(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "source"
            target_file = temp_path / "target.txt"
            source.mkdir()
            target_file.write_bytes(b"original\n")

            code, output = self.run_cli(
                "--source-directory",
                str(source),
                "--target-directory",
                str(target_file),
            )

            self.assertEqual(code, 1)
            self.assertIn(
                f"[FATAL] Target directory is not a directory: {target_file}",
                output,
            )
            self.assertEqual(target_file.read_bytes(), b"original\n")

    def test_linux_root_is_rejected_before_path_validation(self) -> None:
        with (
            mock.patch.object(self.script.sys, "platform", "linux"),
            mock.patch.object(
                self.script.os,
                "geteuid",
                return_value=0,
                create=True,
            ),
            self.assertRaisesRegex(
                self.script.BackupError,
                "This script must not run as root on Linux",
            ),
        ):
            self.script.run_backup(
                Path("missing-source"),
                Path("missing-target"),
                None,
                False,
                self.script.Logger(False, io.StringIO()),
            )

    def test_archive_name_rejects_source_without_ascii_characters(self) -> None:
        with self.assertRaisesRegex(
            self.script.BackupError,
            "Source directory name cannot be used in an archive name",
        ):
            self.script.build_archive_name(
                "\u65e5\u672c\u8a9e",
                "20260718-125229",
                "ac42ebea5d4a",
                "v1.0.0",
            )

    def test_dry_run_without_buffer_uses_system_temp_directory(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "source"
            target = temp_path / "target"
            source.mkdir()
            target.mkdir()

            code, output = self.run_cli(
                "--dry-run",
                "--verbose",
                "--source-directory",
                str(source),
                "--target-directory",
                str(target),
            )

            expected_parent = Path(gettempdir()).resolve(strict=True)
            self.assertEqual(code, 0)
            self.assertIn("[DEBUG] Validating source and target directories.", output)
            self.assertIn(f"[INFO ] Using staging parent: {expected_parent}", output)
            self.assertEqual(list(target.iterdir()), [])

    def test_invalid_optional_buffers_warn_and_use_system_temp(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "source"
            missing_buffer = temp_path / "missing-buffer"
            buffer_file = temp_path / "buffer.txt"
            nested_buffer = source / "buffer"
            source.mkdir()
            buffer_file.write_text("not a directory\n", encoding="utf-8")
            nested_buffer.mkdir()
            expected_parent = Path(gettempdir()).resolve(strict=True)
            scenarios = (
                (missing_buffer, "Buffer directory does not exist"),
                (buffer_file, "Buffer path is not a directory"),
                (nested_buffer, "Buffer directory is inside source"),
            )

            for buffer_path, warning in scenarios:
                with self.subTest(buffer_path=buffer_path):
                    output = io.StringIO()
                    selected = self.script.select_buffer_parent(
                        source,
                        buffer_path,
                        self.script.Logger(False, output),
                    )

                    self.assertEqual(selected, expected_parent)
                    self.assertIn(f"[WARN ] {warning}", output.getvalue())

    def test_target_directory_inside_source_is_rejected(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "source"
            target = source / "backups"
            source.mkdir()
            target.mkdir()

            with mock.patch.object(
                self.script,
                "_is_linux_root",
                return_value=False,
            ):
                with self.assertRaisesRegex(
                    self.script.BackupError,
                    "Target directory must not be inside the source directory",
                ):
                    self.script.run_backup(
                        source,
                        target,
                        None,
                        False,
                        self.script.Logger(False, io.StringIO()),
                    )

            self.assertEqual(list(target.iterdir()), [])

    def test_existing_archive_is_not_replaced(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "source"
            target = temp_path / "target"
            buffer_directory = temp_path / "buffer"
            source.mkdir()
            target.mkdir()
            buffer_directory.mkdir()

            archive_path = target / "source-20260718-125229-ac42ebea5d4a-v1.0.0.zip"
            archive_path.write_bytes(b"existing archive")

            with mock.patch.object(
                self.script,
                "_is_linux_root",
                return_value=False,
            ):
                with mock.patch.object(
                    self.script,
                    "resolve_git_identity",
                    return_value=("ac42ebea5d4a", "v1.0.0"),
                ):
                    with mock.patch.object(
                        self.script,
                        "current_timestamp",
                        return_value="20260718-125229",
                    ):
                        with self.assertRaisesRegex(
                            self.script.BackupError,
                            "Target archive already exists",
                        ):
                            self.script.run_backup(
                                source,
                                target,
                                buffer_directory,
                                False,
                                self.script.Logger(False, io.StringIO()),
                            )

            self.assertEqual(archive_path.read_bytes(), b"existing archive")
            self.assertEqual(list(buffer_directory.iterdir()), [])

    def test_source_tree_symbolic_link_is_rejected(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "source"
            source.mkdir()
            target_file = source / "target.txt"
            target_file.write_text("data\n", encoding="utf-8")
            link_path = source / "link.txt"
            try:
                link_path.symlink_to(target_file)
            except OSError as exc:
                self.skipTest(f"Symbolic links are unavailable: {exc}")

            with self.assertRaisesRegex(
                self.script.BackupError,
                "Source tree contains a symbolic link",
            ):
                self.script.validate_source_tree(source)

    def test_source_junction_is_rejected_before_resolution(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir)
            junction_stat = SimpleNamespace(
                st_mode=stat.S_IFDIR,
                st_reparse_tag=0xA0000003,
            )
            with mock.patch.object(Path, "lstat", return_value=junction_stat):
                with mock.patch.object(Path, "resolve") as resolve:
                    with self.assertRaisesRegex(self.script.BackupError, "junction"):
                        self.script.resolve_directory(source, "Source", True)
                    resolve.assert_not_called()

    def test_nested_junction_is_rejected_before_traversal(self) -> None:
        with TemporaryDirectory() as temp_dir:
            source = Path(temp_dir)
            entry = source / "external"
            entry.mkdir()
            original_lstat = Path.lstat

            def entry_stat(path):
                if path == entry:
                    return SimpleNamespace(
                        st_mode=stat.S_IFDIR,
                        st_reparse_tag=0xA0000003,
                    )
                return original_lstat(path)

            with (
                mock.patch.object(Path, "lstat", entry_stat),
                mock.patch.object(os, "scandir", wraps=os.scandir) as scan,
                self.assertRaisesRegex(self.script.BackupError, "junction"),
            ):
                self.script.validate_source_tree(source)
            scan.assert_called_once_with(source)

    @unittest.skipUnless(sys.platform == "win32", "Windows junction test")
    def test_windows_junctions_abort_before_copy(self) -> None:
        for location in ("root", "external", "cyclic"):
            with self.subTest(location=location), TemporaryDirectory() as temp_dir:
                fixture = Path(temp_dir)
                source = fixture / "source"
                target = fixture / "target"
                buffer_directory = fixture / "buffer"
                external = fixture / "external"
                for directory in (source, target, buffer_directory, external):
                    directory.mkdir()
                (source / "data.txt").write_text("source data", encoding="utf-8")
                (external / "private.txt").write_text("external data", encoding="utf-8")
                link = fixture / "root-link" if location == "root" else source / "link"
                destination = source if location in ("root", "cyclic") else external
                create_junction(link, destination)
                selected_source = link if location == "root" else source
                for dry_run in (False, True):
                    arguments = [
                        "--source-directory",
                        str(selected_source),
                        "--target-directory",
                        str(target),
                        "--buffer-directory",
                        str(buffer_directory),
                    ]
                    if dry_run:
                        arguments.append("--dry-run")
                    with mock.patch.object(self.script, "_stage_source_tree") as copy:
                        code, output = self.run_cli(*arguments)
                    self.assertEqual(code, 1, output)
                    self.assertIn("junction", output)
                    copy.assert_not_called()
                    self.assertEqual(list(target.iterdir()), [])
                    self.assertEqual(list(buffer_directory.iterdir()), [])

    def test_staging_is_cleaned_when_archive_creation_fails(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "source"
            target = temp_path / "target"
            buffer_directory = temp_path / "buffer"
            source.mkdir()
            target.mkdir()
            buffer_directory.mkdir()
            (source / "data.txt").write_text("data\n", encoding="utf-8")

            with mock.patch.object(
                self.script,
                "_is_linux_root",
                return_value=False,
            ):
                with mock.patch.object(
                    self.script,
                    "resolve_git_identity",
                    return_value=("ac42ebea5d4a", "v1.0.0"),
                ):
                    with mock.patch.object(
                        self.script,
                        "create_archive",
                        side_effect=OSError("archive failure"),
                    ):
                        with self.assertRaisesRegex(
                            OSError,
                            "archive failure",
                        ):
                            self.script.run_backup(
                                source,
                                target,
                                buffer_directory,
                                False,
                                self.script.Logger(False, io.StringIO()),
                            )

            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(list(buffer_directory.iterdir()), [])

    def test_git_identity_change_during_staging_aborts_archive(self) -> None:
        scenarios = (
            (
                ("aaaaaaaaaaaa", "v1.0.0"),
                ("bbbbbbbbbbbb", self.script.DEFAULT_SEMVER_TAG),
            ),
            (
                ("aaaaaaaaaaaa", "v1.0.0"),
                ("aaaaaaaaaaaa", "v1.0.1"),
            ),
        )

        for initial_identity, final_identity in scenarios:
            with self.subTest(final_identity=final_identity):
                with TemporaryDirectory() as temp_dir:
                    temp_path = Path(temp_dir)
                    source = temp_path / "source"
                    target = temp_path / "target"
                    buffer_directory = temp_path / "buffer"
                    source.mkdir()
                    target.mkdir()
                    buffer_directory.mkdir()
                    (source / "data.txt").write_text("data\n", encoding="utf-8")

                    with mock.patch.object(
                        self.script,
                        "_is_linux_root",
                        return_value=False,
                    ):
                        with mock.patch.object(
                            self.script,
                            "resolve_git_identity",
                            side_effect=[initial_identity, final_identity],
                        ):
                            with mock.patch.object(
                                self.script,
                                "current_timestamp",
                                return_value="20260718-125229",
                            ):
                                with mock.patch.object(
                                    self.script,
                                    "create_archive",
                                ) as create_archive:
                                    with self.assertRaisesRegex(
                                        self.script.BackupError,
                                        "Git identity changed during staging",
                                    ):
                                        self.script.run_backup(
                                            source,
                                            target,
                                            buffer_directory,
                                            False,
                                            self.script.Logger(False, io.StringIO()),
                                        )

                    create_archive.assert_not_called()
                    self.assertEqual(list(target.iterdir()), [])

    def test_backup_creates_archive_with_git_identity_in_name(self) -> None:
        temporary = TemporaryDirectory()
        self.addCleanup(cleanup_temporary_directory, temporary)
        temp_path = Path(temporary.name)
        source = temp_path / "Source Project"
        target = temp_path / "target"
        buffer_directory = temp_path / "buffer"
        source.mkdir()
        target.mkdir()
        buffer_directory.mkdir()
        (source / "data.txt").write_text("data\n", encoding="utf-8")

        with mock.patch.object(
            self.script,
            "_is_linux_root",
            return_value=False,
        ):
            with mock.patch.object(
                self.script,
                "resolve_git_identity",
                return_value=("ac42ebea5d4a", "v1.0.0"),
            ):
                with mock.patch.object(
                    self.script,
                    "current_timestamp",
                    return_value="20260718-125229",
                ):
                    self.script.run_backup(
                        source,
                        target,
                        buffer_directory,
                        False,
                        self.script.Logger(False, io.StringIO()),
                    )

        archive_path = target / "source-project-20260718-125229-ac42ebea5d4a-v1.0.0.zip"
        self.assertTrue(archive_path.is_file())
        with zipfile.ZipFile(archive_path) as archive:
            self.assertIn("Source Project/data.txt", archive.namelist())

    def test_archive_writer_traverses_staging_tree_once_with_stable_contents(
        self,
    ) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            staged_source = temp_path / "source"
            nested_directory = staged_source / "nested"
            nested_directory.mkdir(parents=True)
            (staged_source / "root.txt").write_bytes(b"root\n")
            (nested_directory / "child.txt").write_bytes(b"child\n")
            archive_path = temp_path / "backup.zip"
            with mock.patch.object(os, "scandir", wraps=os.scandir) as scan:
                self.script.write_zip_from_staged_tree(staged_source, archive_path)

            self.assertEqual(
                scan.call_args_list,
                [mock.call(staged_source), mock.call(nested_directory)],
            )
            with zipfile.ZipFile(archive_path) as archive:
                self.assertEqual(
                    archive.namelist(),
                    [
                        "source/",
                        "source/nested/",
                        "source/nested/child.txt",
                        "source/root.txt",
                    ],
                )
                self.assertEqual(archive.read("source/root.txt"), b"root\n")
                self.assertEqual(
                    archive.read("source/nested/child.txt"),
                    b"child\n",
                )

    def test_archive_publication_race_preserves_concurrent_destination(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            staged_source = temp_path / "source"
            staged_source.mkdir()
            (staged_source / "data.txt").write_bytes(b"new backup\n")
            archive_path = temp_path / "backup.zip"
            concurrent_contents = b"concurrent archive\n"
            operation = "rename" if sys.platform == "win32" else "link"
            original_publish = getattr(self.script.os, operation)

            def publish_after_concurrent_create(source: Path, target: Path) -> None:
                self.assertTrue(source.is_file())
                target.write_bytes(concurrent_contents)
                original_publish(source, target)

            with (
                mock.patch.object(
                    self.script.os,
                    operation,
                    side_effect=publish_after_concurrent_create,
                ),
                self.assertRaisesRegex(
                    self.script.BackupError, "Target archive already exists"
                ),
            ):
                self.script.create_archive(staged_source, archive_path)

            self.assertEqual(archive_path.read_bytes(), concurrent_contents)
            self.assertEqual(
                sorted(path.name for path in temp_path.iterdir()),
                ["backup.zip", "source"],
            )

    @unittest.skipUnless(shutil.which("git"), "Git is required for this test.")
    def test_backup_of_git_repository_is_complete_and_readable(self) -> None:
        with TemporaryDirectory() as temp_dir:
            temp_path = Path(temp_dir)
            source = temp_path / "repository"
            target = temp_path / "target"
            buffer_directory = temp_path / "buffer"
            source.mkdir()
            target.mkdir()
            buffer_directory.mkdir()

            self.run_git(source, "init", "--quiet")
            self.run_git(source, "config", "user.name", "Backup Test")
            self.run_git(
                source,
                "config",
                "user.email",
                "backup-test@example.invalid",
            )
            self.run_git(source, "config", "commit.gpgSign", "false")
            self.run_git(source, "config", "tag.gpgSign", "false")
            (source / ".gitignore").write_text(
                "ignored.txt\n",
                encoding="utf-8",
            )
            (source / "tracked.txt").write_text("tracked\n", encoding="utf-8")
            self.run_git(source, "add", ".gitignore", "tracked.txt")
            self.run_git(source, "commit", "--quiet", "-m", "initial")
            self.run_git(source, "tag", "v1.2.3")
            (source / "untracked.txt").write_text(
                "untracked\n",
                encoding="utf-8",
            )
            (source / "ignored.txt").write_text("ignored\n", encoding="utf-8")
            head = self.run_git(source, "rev-parse", "--short=12", "HEAD")

            with mock.patch.object(
                self.script,
                "_is_linux_root",
                return_value=False,
            ):
                with mock.patch.object(
                    self.script,
                    "current_timestamp",
                    return_value="20260718-125229",
                ):
                    self.script.run_backup(
                        source,
                        target,
                        buffer_directory,
                        False,
                        self.script.Logger(False, io.StringIO()),
                    )

            archive_path = target / f"repository-20260718-125229-{head}-v1.2.3.zip"
            self.assertTrue(archive_path.is_file())
            with zipfile.ZipFile(archive_path) as archive:
                self.assertIsNone(archive.testzip())
                archive_names = set(archive.namelist())
                self.assertIn("repository/.git/HEAD", archive_names)
                self.assertIn("repository/tracked.txt", archive_names)
                self.assertIn("repository/untracked.txt", archive_names)
                self.assertIn("repository/ignored.txt", archive_names)


class LocalBackupPublicationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script_module()
        self.fixture = TemporaryDirectory(prefix="backup-regression-")
        self.addCleanup(self.cleanup_fixture)
        self.root = Path(self.fixture.name).resolve()
        self.source = self.root / "source"
        self.target = self.root / "target"
        self.buffer = self.root / "buffer"
        for directory in (self.source, self.target, self.buffer):
            directory.mkdir()
        (self.source / "data.txt").write_bytes(b"complete backup\n")
        self.archive = self.target / "backup.zip"
        self.output = io.StringIO()
        self.logger = self.script.Logger(False, self.output)

    def cleanup_fixture(self) -> None:
        cleanup_temporary_directory(self.fixture)

    def test_transient_windows_directory_cleanup_is_retried(self) -> None:
        failure = OSError(errno.ENOTEMPTY, "pending Windows deletion")
        failure.winerror = 145
        original_cleanup = self.fixture.cleanup
        calls = 0

        def cleanup():
            nonlocal calls
            calls += 1
            if calls == 1:
                raise failure
            original_cleanup()

        with mock.patch.object(self.fixture, "cleanup", side_effect=cleanup):
            try:
                self.cleanup_fixture()
            except OSError as error:
                self.fail(f"Transient cleanup error escaped: {error}")
        self.assertEqual(calls, 2)
        self.assertFalse(self.root.exists())

    def test_persistent_and_other_cleanup_errors_are_not_hidden(self) -> None:
        for winerror, expected_calls in ((145, 3), (5, 1), (None, 1)):
            with self.subTest(winerror=winerror):
                failure = OSError(errno.ENOTEMPTY, "cleanup failed")
                if winerror is not None:
                    failure.winerror = winerror
                with (
                    mock.patch.object(
                        self.fixture, "cleanup", side_effect=failure
                    ) as cleanup,
                    mock.patch.object(time, "sleep"),
                    self.assertRaises(OSError) as caught,
                ):
                    self.cleanup_fixture()
                self.assertIs(caught.exception, failure)
                self.assertEqual(cleanup.call_count, expected_calls)

    def assert_no_archive_temporaries(self) -> None:
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()), ["buffer", "source", "target"]
        )
        self.assertEqual(list(self.buffer.iterdir()), [])
        self.assertFalse(
            any(p.name.endswith(".zip.tmp") for p in self.target.iterdir())
        )

    @unittest.skipUnless(sys.platform == "win32", "Windows publication test")
    def test_windows_archive_succeeds_when_hard_links_are_unsupported(self) -> None:
        with mock.patch.object(
            self.script.os,
            "link",
            side_effect=OSError(
                1,
                "[WinError 1] Fonction incorrecte",  # codespell:ignore fonction
            ),
        ):
            self.script.create_archive(self.source, self.archive)
        with zipfile.ZipFile(self.archive) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual(archive.read("source/data.txt"), b"complete backup\n")
        self.assert_no_archive_temporaries()

    def test_zip_is_closed_locally_before_destination_is_opened(self) -> None:
        original_write = self.script.write_zip_from_staged_tree
        original_copy = self.script.shutil.copyfileobj
        local_archive = []

        def write_zip(source, archive):
            self.assertTrue(archive.is_relative_to(self.root))
            self.assertFalse(archive.is_relative_to(self.source))
            self.assertFalse(archive.is_relative_to(self.target))
            self.assertEqual(list(self.target.iterdir()), [])
            original_write(source, archive)
            local_archive.append(archive)

        def copy_zip(source, target, *args):
            target_name = getattr(target, "name", None)
            if target_name is None or Path(target_name).parent != self.target:
                return original_copy(source, target, *args)
            with zipfile.ZipFile(source.name) as archive:
                self.assertIsNone(archive.testzip())
            self.assertEqual(Path(source.name), local_archive[0])
            self.assertEqual(Path(target.name).parent, self.target)
            self.assertFalse(self.archive.exists())
            original_copy(source, target)

        with (
            mock.patch.object(
                self.script, "write_zip_from_staged_tree", side_effect=write_zip
            ),
            mock.patch.object(self.script.shutil, "copyfileobj", side_effect=copy_zip),
        ):
            self.script.create_archive(self.source, self.archive)
        self.assertTrue(self.archive.is_file())
        self.assertFalse(local_archive[0].exists())
        self.assert_no_archive_temporaries()

    def test_two_publishers_never_overwrite_the_winner(self) -> None:
        second_source = self.buffer / "other-source"
        second_source.mkdir()
        (second_source / "other.txt").write_bytes(b"other backup\n")
        operation = "rename" if sys.platform == "win32" else "link"
        original_publish = getattr(self.script.os, operation)
        barrier = Barrier(2)

        def publish(source, target):
            barrier.wait(timeout=10)
            original_publish(source, target)

        def create(source):
            try:
                self.script.create_archive(source, self.archive)
                return "created"
            except self.script.BackupError:
                return "collision"

        with mock.patch.object(self.script.os, operation, side_effect=publish):
            with ThreadPoolExecutor(max_workers=2) as executor:
                outcomes = list(executor.map(create, [self.source, second_source]))
        self.assertEqual(sorted(outcomes), ["collision", "created"])
        with zipfile.ZipFile(self.archive) as archive:
            self.assertIsNone(archive.testzip())
            names = set(archive.namelist())
            self.assertIn(
                names,
                [
                    {"source/", "source/data.txt"},
                    {"other-source/", "other-source/other.txt"},
                ],
            )
        self.assertEqual(list(self.target.iterdir()), [self.archive])

    def test_source_and_staged_scan_errors_abort_without_publication(self) -> None:
        blocked = self.source / "nested"
        blocked.mkdir()
        original_scandir = os.scandir

        def fail_nested_scan(path):
            if path == blocked or path == str(blocked):
                raise PermissionError("cannot scan nested directory")
            return original_scandir(path)

        with mock.patch.object(os, "scandir", fail_nested_scan):
            with (
                self.subTest(stage="staging"),
                self.assertRaisesRegex(PermissionError, "cannot scan"),
            ):
                self.script.create_archive(self.source, self.archive)
            with (
                self.subTest(stage="source"),
                self.assertRaisesRegex(PermissionError, "cannot scan"),
            ):
                self.script.validate_source_tree(self.source)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    def test_staged_metadata_error_aborts_without_publication(self) -> None:
        original_lstat = Path.lstat

        def fail_file_stat(path):
            if path == self.source / "data.txt":
                raise PermissionError("cannot inspect staged file")
            return original_lstat(path)

        with (
            mock.patch.object(Path, "lstat", fail_file_stat),
            self.assertRaisesRegex(PermissionError, "cannot inspect"),
        ):
            self.script.create_archive(self.source, self.archive)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    def assert_rejected_after_inventory(self, change) -> None:
        def after_inventory(source):
            if identity.call_count == 1:
                change()
            return self.script.DEFAULT_HEAD, self.script.DEFAULT_SEMVER_TAG

        with (
            mock.patch.object(self.script, "_is_linux_root", return_value=False),
            mock.patch.object(self.script, "_is_local_directory", return_value=True),
            mock.patch.object(
                self.script, "resolve_git_identity", side_effect=after_inventory
            ) as identity,
            self.assertRaisesRegex(
                self.script.BackupError, "changed|junction|symbolic link"
            ),
        ):
            self.script.run_backup(
                self.source, self.target, self.buffer, False, self.logger
            )
        identity.assert_called_once_with(self.source)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assertEqual(list(self.buffer.iterdir()), [])

    def test_source_file_replaced_after_inventory(self) -> None:
        path = self.source / "data.txt"
        replacement = self.root / "replacement"
        shutil.copy2(path, replacement)
        before = self.source.stat()

        def replace():
            replacement.replace(path)
            os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))

        self.assert_rejected_after_inventory(replace)

    def test_source_permissions_restricted_after_inventory(self) -> None:
        path = self.source / "data.txt"
        original_mode = path.stat().st_mode
        path.chmod(0o644)
        try:
            restricted_mode = 0o444 if os.name == "nt" else 0o600
            self.assert_rejected_after_inventory(lambda: path.chmod(restricted_mode))
        finally:
            path.chmod(original_mode)

    def test_source_handle_differs_from_path_after_inventory(self) -> None:
        path = self.source / "data.txt"
        other = self.root / "other"
        shutil.copy2(path, other)
        original_open = os.open

        def redirect_open(name, flags, *args, **kwargs):
            return original_open(
                other if Path(name) == path else name, flags, *args, **kwargs
            )

        def redirect():
            self.enterContext(mock.patch.object(os, "open", redirect_open))

        self.assert_rejected_after_inventory(redirect)

    def test_source_same_size_edit_after_inventory_with_original_timestamp(
        self,
    ) -> None:
        path = self.source / "data.txt"
        before = path.stat()

        def modify():
            path.write_bytes(b"x" * before.st_size)
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))

        self.assert_rejected_after_inventory(modify)

    def test_source_symlink_after_inventory(self) -> None:
        path = self.source / "data.txt"
        external = self.root / "outside"
        external.write_bytes(b"x" * path.stat().st_size)
        link = self.root / "link"
        try:
            link.symlink_to(external)
        except OSError as exc:
            if getattr(exc, "winerror", None) != 1314:
                raise
            # Windows without symlink privileges still exercises reparse detection.
            original = Path.lstat

            def simulate_link():
                def link_stat(entry):
                    if entry == path:
                        return SimpleNamespace(st_mode=stat.S_IFLNK)
                    return original(entry)

                self.enterContext(mock.patch.object(Path, "lstat", link_stat))

            self.assert_rejected_after_inventory(simulate_link)
        else:
            self.assert_rejected_after_inventory(lambda: link.replace(path))

    @unittest.skipUnless(sys.platform == "win32", "Windows junction test")
    def test_source_junction_after_inventory(self) -> None:
        nested = self.source / "nested"
        outside = self.root / "outside"
        nested.mkdir()
        outside.mkdir()
        (nested / "child.txt").write_bytes(b"inside")
        (outside / "child.txt").write_bytes(b"secret")
        before = self.source.stat()

        def redirect():
            nested.rename(self.root / "original")
            create_junction(nested, outside)
            os.utime(self.source, ns=(before.st_atime_ns, before.st_mtime_ns))

        self.assert_rejected_after_inventory(redirect)
        self.assertEqual((outside / "child.txt").read_bytes(), b"secret")

    def test_missing_or_truncated_staged_file_blocks_transfer(self) -> None:
        for missing in (True, False):
            with self.subTest(missing=missing):

                def incomplete_copy(source, destination, inventory):
                    destination.mkdir()
                    if not missing:
                        (destination / "data.txt").write_bytes(b"")

                with (
                    mock.patch.object(
                        self.script, "_is_linux_root", return_value=False
                    ),
                    mock.patch.object(
                        self.script, "_is_local_directory", return_value=True
                    ),
                    mock.patch.object(
                        self.script, "_stage_source_tree", incomplete_copy
                    ),
                    mock.patch.object(self.script, "_transfer_archive") as transfer,
                    self.assertRaisesRegex(self.script.BackupError, "inventory"),
                ):
                    self.script.run_backup(
                        self.source, self.target, self.buffer, False, self.logger
                    )
                transfer.assert_not_called()
                self.assertEqual(list(self.target.iterdir()), [])
                self.assert_no_archive_temporaries()

    def test_compression_failure_leaves_destination_untouched(self) -> None:
        def fail_write(source, archive):
            archive.write_bytes(b"partial zip")
            raise OSError(errno.ENOSPC, "No space left on device")

        with (
            mock.patch.object(
                self.script, "write_zip_from_staged_tree", side_effect=fail_write
            ),
            self.assertRaises(OSError),
        ):
            self.script.create_archive(self.source, self.archive)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    def test_archive_clamps_zip_dates_without_changing_source_timestamps(self) -> None:
        path = self.source / "data.txt"
        contents = b"\x00data\xff"
        path.write_bytes(contents)
        for year, zip_date in (
            (1979, (1980, 1, 1, 0, 0, 0)),
            (2108, (2107, 12, 31, 23, 59, 58)),
        ):
            with self.subTest(year=year):
                timestamp = time.mktime((year, 7, 1, 12, 0, 0, 0, 0, -1))
                os.utime(path, (timestamp, timestamp))
                original_timestamp = path.stat().st_mtime_ns

                self.script.create_archive(self.source, self.archive)

                with zipfile.ZipFile(self.archive) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertEqual(archive.read("source/data.txt"), contents)
                    self.assertEqual(
                        archive.getinfo("source/data.txt").date_time, zip_date
                    )
                self.assertEqual(path.stat().st_mtime_ns, original_timestamp)
                self.archive.unlink()
        self.assert_no_archive_temporaries()

    def test_transfer_failure_removes_only_owned_temporaries(self) -> None:
        sentinel = self.target / ".unrelated.zip.tmp"
        sentinel.write_bytes(b"keep")
        original_copy = self.script.shutil.copyfileobj

        def fail_copy(source, target, *args):
            target_name = getattr(target, "name", None)
            if target_name is None or Path(target_name).parent != self.target:
                return original_copy(source, target, *args)
            target.write(b"partial transfer")
            raise OSError(errno.ENOSPC, "No space left on device")

        with (
            mock.patch.object(self.script.shutil, "copyfileobj", side_effect=fail_copy),
            self.assertRaises(OSError),
        ):
            self.script.create_archive(self.source, self.archive)
        self.assertEqual(list(self.target.iterdir()), [sentinel])
        self.assertEqual(sentinel.read_bytes(), b"keep")
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()), ["buffer", "source", "target"]
        )

    def test_destination_creation_denied_leaves_no_archive(self) -> None:
        with (
            mock.patch.object(
                self.script.tempfile,
                "NamedTemporaryFile",
                side_effect=PermissionError("target denied"),
            ),
            self.assertRaises(PermissionError),
        ):
            self.script.create_archive(self.source, self.archive)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    def test_cleanup_failure_reports_the_owned_path(self) -> None:
        original_unlink = Path.unlink
        retained = []

        def fail_unlink(path, *args, **kwargs):
            if path.parent == self.target and path.name.endswith(".zip.tmp"):
                retained.append(path)
                raise PermissionError("cleanup denied")
            return original_unlink(path, *args, **kwargs)

        try:
            with mock.patch.object(Path, "unlink", fail_unlink):
                with self.assertRaises(self.script.BackupError) as caught:
                    self.script.create_archive(self.source, self.archive)
            self.assertEqual(len(retained), 1)
            self.assertIn(str(retained[0]), str(caught.exception))
            # Windows has already renamed the temporary file on successful publication.
            self.assertTrue(self.archive.is_file())
        finally:
            for path in retained:
                path.unlink(missing_ok=True)
        self.assert_no_archive_temporaries()

    def test_primary_transfer_failure_survives_cleanup_failure(self) -> None:
        original_copy = self.script.shutil.copyfileobj
        original_unlink = Path.unlink
        for primary_error in (
            OSError(errno.ENOSPC, "transfer exhausted space"),
            self.script.BackupError("transfer rejected"),
            KeyboardInterrupt("transfer interrupted"),
            SystemExit(3),
        ):
            with self.subTest(error=type(primary_error).__name__):
                retained = []

                def fail_copy(source, target, *args):
                    target_name = getattr(target, "name", None)
                    if target_name is None or Path(target_name).parent != self.target:
                        return original_copy(source, target, *args)
                    target.write(b"partial transfer")
                    raise primary_error

                def fail_unlink(path, *args, **kwargs):
                    if path.parent == self.target and path.name.endswith(".zip.tmp"):
                        retained.append(path)
                        raise PermissionError("cleanup denied")
                    return original_unlink(path, *args, **kwargs)

                try:
                    with (
                        mock.patch.object(
                            self.script.shutil, "copyfileobj", side_effect=fail_copy
                        ),
                        mock.patch.object(Path, "unlink", fail_unlink),
                        self.assertRaises(type(primary_error)) as caught,
                    ):
                        self.script.create_archive(self.source, self.archive)
                    self.assertIs(caught.exception, primary_error)
                    self.assertEqual(len(retained), 1)
                    self.assertTrue(retained[0].is_file())
                    self.assertFalse(self.archive.exists())
                    diagnostics = "\n".join(primary_error.__notes__)
                    self.assertIn(str(retained[0]), diagnostics)
                    self.assertIn("cleanup denied", diagnostics)

                    if isinstance(primary_error, Exception):
                        output = io.StringIO()
                        with (
                            mock.patch.object(
                                self.script, "run_backup", side_effect=primary_error
                            ),
                            redirect_stdout(output),
                        ):
                            code = self.script.main(["-d", "source", "-t", "target"])
                        self.assertEqual(code, 1)
                        self.assertIn(str(primary_error), output.getvalue())
                        self.assertIn(str(retained[0]), output.getvalue())
                        self.assertIn("cleanup denied", output.getvalue())
                        self.assertNotIn("Traceback", output.getvalue())
                finally:
                    for path in retained:
                        path.unlink(missing_ok=True)
                self.assert_no_archive_temporaries()

    def test_directory_cleanup_preserves_primary_operation_failures(self) -> None:
        original_cleanup = TemporaryDirectory.cleanup
        original_copy = self.script.shutil.copyfileobj
        for boundary in ("archive", "staging"):
            for error_type in (
                OSError,
                self.script.BackupError,
                KeyboardInterrupt,
                SystemExit,
            ):
                with self.subTest(boundary=boundary, error=error_type.__name__):
                    primary_error = error_type("transfer failed")
                    retained = []

                    def fail_transfer(source, destination, *args):
                        if Path(getattr(destination, "name", "")).parent == self.target:
                            destination.write(b"partial transfer")
                            raise primary_error
                        return original_copy(source, destination, *args)

                    def fail_cleanup(directory):
                        path = Path(directory.name)
                        if path.name.startswith("archive-") == (boundary == "archive"):
                            retained.append(directory)
                            raise PermissionError("directory cleanup denied")
                        return original_cleanup(directory)

                    try:
                        with (
                            mock.patch.object(
                                TemporaryDirectory, "cleanup", fail_cleanup
                            ),
                            mock.patch.object(
                                self.script.shutil,
                                "copyfileobj",
                                side_effect=fail_transfer,
                            ),
                            mock.patch.object(
                                self.script, "_is_linux_root", return_value=False
                            ),
                            mock.patch.object(
                                self.script, "_is_local_directory", return_value=True
                            ),
                            mock.patch.object(
                                self.script,
                                "resolve_git_identity",
                                return_value=("000000000000", "v0.0.0"),
                            ),
                            mock.patch.object(
                                self.script,
                                "build_archive_name",
                                return_value=self.archive.name,
                            ),
                            self.assertRaises(type(primary_error)) as caught,
                        ):
                            if boundary == "archive":
                                self.script.create_archive(self.source, self.archive)
                            else:
                                self.script.run_backup(
                                    self.source,
                                    self.target,
                                    self.buffer,
                                    False,
                                    self.logger,
                                )
                        self.assertIs(caught.exception, primary_error)
                        self.assertEqual(len(retained), 1)
                        residual = Path(retained[0].name)
                        self.assertTrue(residual.is_dir())
                        diagnostics = "\n".join(primary_error.__notes__)
                        self.assertIn(str(residual), diagnostics)
                        self.assertIn("directory cleanup denied", diagnostics)
                        self.assertNotIn("Created Zip archive", self.output.getvalue())
                        self.assertFalse(self.archive.exists())
                    finally:
                        for directory in retained:
                            original_cleanup(directory)
                            self.assertFalse(Path(directory.name).exists())
                    self.assert_no_archive_temporaries()

    def test_directory_cleanup_only_failure_still_raises(self) -> None:
        original_cleanup = TemporaryDirectory.cleanup
        for boundary in ("archive", "staging"):
            with self.subTest(boundary=boundary):
                retained = []
                cleanup_error = PermissionError("directory cleanup denied")

                def fail_cleanup(directory):
                    if Path(directory.name).name.startswith("archive-") == (
                        boundary == "archive"
                    ):
                        retained.append(directory)
                        raise cleanup_error
                    return original_cleanup(directory)

                try:
                    with (
                        mock.patch.object(TemporaryDirectory, "cleanup", fail_cleanup),
                        mock.patch.object(
                            self.script, "_is_linux_root", return_value=False
                        ),
                        mock.patch.object(
                            self.script, "_is_local_directory", return_value=True
                        ),
                        mock.patch.object(
                            self.script,
                            "resolve_git_identity",
                            return_value=("000000000000", "v0.0.0"),
                        ),
                        mock.patch.object(
                            self.script,
                            "build_archive_name",
                            return_value=self.archive.name,
                        ),
                        self.assertRaises(PermissionError) as caught,
                    ):
                        if boundary == "archive":
                            self.script.create_archive(self.source, self.archive)
                        else:
                            self.script.run_backup(
                                self.source,
                                self.target,
                                self.buffer,
                                False,
                                self.logger,
                            )
                    self.assertIs(caught.exception, cleanup_error)
                    self.assertEqual(len(retained), 1)
                    self.assertTrue(self.archive.is_file())
                finally:
                    for directory in retained:
                        original_cleanup(directory)
                        self.assertFalse(Path(directory.name).exists())
                    self.archive.unlink(missing_ok=True)
                self.assert_no_archive_temporaries()

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux publication test")
    def test_linux_unsupported_hard_links_fail_without_final_archive(self) -> None:
        with (
            mock.patch.object(
                self.script.os,
                "link",
                side_effect=OSError(errno.EOPNOTSUPP, "Operation not supported"),
            ),
            self.assertRaises(OSError),
        ):
            self.script.create_archive(self.source, self.archive)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    def test_remote_buffer_warns_and_falls_back_locally(self) -> None:
        local_fallback = self.root / "local-temp"
        local_fallback.mkdir()
        with (
            mock.patch.object(
                self.script,
                "_is_local_directory",
                create=True,
                side_effect=lambda p: p != self.buffer,
            ),
            mock.patch.dict(os.environ, {"TMPDIR": str(local_fallback)}),
        ):
            selected = self.script.select_buffer_parent(
                self.source, self.buffer, self.logger
            )
        self.assertEqual(selected, local_fallback)
        self.assertIn("[WARN ]", self.output.getvalue())
        self.assertIn("local", self.output.getvalue())
        self.assertEqual(list(self.buffer.iterdir()), [])

    def test_default_buffer_skips_remote_and_missing_candidates_without_writing(
        self,
    ) -> None:
        missing = self.root / "missing"
        with (
            mock.patch.dict(
                os.environ,
                {
                    "TMPDIR": str(self.target),
                    "TEMP": str(missing),
                    "TMP": str(self.buffer),
                },
            ),
            mock.patch.object(
                self.script,
                "_is_local_directory",
                create=True,
                side_effect=lambda p: p == self.buffer,
            ),
            mock.patch.object(
                self.script.tempfile,
                "gettempdir",
                side_effect=AssertionError("must not probe temp files"),
            ),
        ):
            selected = self.script.select_buffer_parent(self.source, None, self.logger)
        self.assertEqual(selected, self.buffer)
        self.assertFalse(missing.exists())
        self.assertEqual(list(self.target.iterdir()), [])

    def test_no_local_buffer_aborts_without_copy_or_archive(self) -> None:
        with (
            mock.patch.object(self.script, "_is_linux_root", return_value=False),
            mock.patch.object(
                self.script,
                "resolve_git_identity",
                return_value=("000000000000", "v0.0.0"),
            ),
            mock.patch.object(
                self.script, "_is_local_directory", create=True, return_value=False
            ),
            self.assertRaisesRegex(
                self.script.BackupError, "local temporary directory"
            ),
        ):
            self.script.run_backup(self.source, self.target, None, False, self.logger)
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    def test_dry_run_creates_nothing_even_with_an_uncached_temp_directory(self) -> None:
        with (
            mock.patch.object(self.script, "_is_linux_root", return_value=False),
            mock.patch.object(
                self.script,
                "resolve_git_identity",
                return_value=("000000000000", "v0.0.0"),
            ),
            mock.patch.dict(os.environ, {"TMPDIR": str(self.buffer)}),
            mock.patch.object(
                self.script.tempfile,
                "gettempdir",
                side_effect=AssertionError("must not probe temp files"),
            ),
            mock.patch.object(
                self.script.tempfile,
                "TemporaryDirectory",
                side_effect=AssertionError("must not create staging"),
            ),
            mock.patch.object(
                self.script.tempfile,
                "NamedTemporaryFile",
                side_effect=AssertionError("must not create archive"),
            ),
        ):
            self.script.run_backup(self.source, self.target, None, True, self.logger)
        self.assertIn("Dry run completed", self.output.getvalue())
        self.assertEqual(list(self.target.iterdir()), [])
        self.assert_no_archive_temporaries()

    @unittest.skipUnless(
        os.environ.get("BACKUP_TEST_CLOUD_TARGET"),
        "Set BACKUP_TEST_CLOUD_TARGET for the mounted-cloud integration test",
    )
    def test_cloud_archive_integrity_collision_and_cleanup(self) -> None:
        cloud_parent = Path(os.environ["BACKUP_TEST_CLOUD_TARGET"]).resolve(strict=True)
        local_hashes = []
        original_write = self.script.write_zip_from_staged_tree

        def record_zip(source, archive):
            self.assertTrue(archive.is_relative_to(self.buffer))
            original_write(source, archive)
            local_hashes.append(hashlib.sha256(archive.read_bytes()).hexdigest())

        with TemporaryDirectory(
            prefix="backup-integration-", dir=cloud_parent
        ) as target_name:
            cloud_target = Path(target_name)
            with (
                mock.patch.object(self.script, "_is_linux_root", return_value=False),
                mock.patch.object(
                    self.script, "current_timestamp", return_value="20260930-233003"
                ),
                mock.patch.object(
                    self.script, "write_zip_from_staged_tree", side_effect=record_zip
                ),
            ):
                self.script.run_backup(
                    self.source, cloud_target, self.buffer, False, self.logger
                )
                archives = list(cloud_target.iterdir())
                self.assertEqual(len(archives), 1)
                archive = archives[0]
                published_bytes = archive.read_bytes()
                self.assertEqual(
                    hashlib.sha256(published_bytes).hexdigest(), local_hashes[0]
                )
                with zipfile.ZipFile(archive) as zipped:
                    self.assertIsNone(zipped.testzip())
                    self.assertEqual(
                        zipped.read("source/data.txt"), b"complete backup\n"
                    )
                with self.assertRaisesRegex(self.script.BackupError, "already exists"):
                    self.script.run_backup(
                        self.source, cloud_target, self.buffer, False, self.logger
                    )
            # Exercise the provider's publication collision, beyond the early exists check.
            with self.assertRaisesRegex(self.script.BackupError, "already exists"):
                self.script.create_archive(self.source, archive)
            self.assertEqual(archive.read_bytes(), published_bytes)
            self.assertEqual(list(cloud_target.iterdir()), [archive])
            cli_target = cloud_target / "cli"
            cli_target.mkdir()
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(SCRIPT_PATH),
                    "--source-directory",
                    str(self.source),
                    "--target-directory",
                    str(cli_target),
                    "--buffer-directory",
                    str(self.buffer),
                ],
                env={
                    **os.environ,
                    "PYTHONDONTWRITEBYTECODE": "1",
                    "PYTHONIOENCODING": "utf-8",
                },
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=60,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertNotIn("WinError 1", result.stdout + result.stderr)
            cli_archives = list(cli_target.iterdir())
            self.assertEqual(len(cli_archives), 1)
            self.assertEqual(
                hashlib.sha256(cli_archives[0].read_bytes()).hexdigest(),
                local_hashes[0],
            )
        self.assertFalse(cloud_target.exists())
        self.assert_no_archive_temporaries()


class LocalBufferClassificationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.script = load_script_module()

    def test_windows_volume_classification_refuses_other_platforms(self) -> None:
        directory = Path("buffer")
        for platform in ("linux", "darwin"):
            with (
                self.subTest(platform=platform),
                mock.patch.object(self.script.sys, "platform", platform),
                mock.patch.object(
                    self.script.ctypes,
                    "WinDLL",
                    create=True,
                    side_effect=AssertionError("Windows API loaded outside Windows"),
                ),
            ):
                self.assertFalse(self.script._windows_directory_is_local(directory))

    def test_windows_volume_classification_uses_mount_root_and_remote_storage_flag(
        self,
    ) -> None:
        scenarios = (
            (3, 0, True, True, True),
            (3, 0x100, True, True, False),
            (4, 0, True, True, False),
            (0, 0, True, True, False),
            (2, 0, True, True, True),
            (6, 0, True, True, True),
            (3, 0, False, True, False),
            (3, 0, True, False, False),
        )
        for drive_type, flags, path_ok, info_ok, expected in scenarios:
            with self.subTest(
                drive_type=drive_type, flags=flags, path_ok=path_ok, info_ok=info_ok
            ):
                kernel = mock.Mock()
                mount_root = "C:\\mounted-volume\\"

                def get_volume_path(directory, result, size):
                    self.assertEqual(directory, str(Path("buffer")))
                    self.assertGreater(size, len(mount_root))
                    result.value = mount_root
                    return path_ok

                def get_drive_type(root):
                    self.assertEqual(root, mount_root)
                    return drive_type

                def get_volume_information(
                    root,
                    name,
                    size,
                    serial,
                    maximum,
                    output_flags,
                    filesystem,
                    filesystem_size,
                ):
                    self.assertEqual(root, mount_root)
                    self.script.ctypes.cast(
                        output_flags,
                        self.script.ctypes.POINTER(self.script.wintypes.DWORD),
                    ).contents.value = flags
                    return info_ok

                kernel.GetVolumePathNameW.side_effect = get_volume_path
                kernel.GetDriveTypeW.side_effect = get_drive_type
                kernel.GetVolumeInformationW.side_effect = get_volume_information
                with (
                    mock.patch.object(self.script.sys, "platform", "win32"),
                    mock.patch.object(
                        self.script.ctypes, "WinDLL", create=True, return_value=kernel
                    ),
                ):
                    result = self.script._windows_directory_is_local(Path("buffer"))
                self.assertEqual(result, expected)

    def test_linux_mount_classification_respects_nested_mounts_and_escaped_paths(
        self,
    ) -> None:
        mountinfo = (
            "1 0 8:1 / / rw - ext4 /dev/root rw\n"
            "2 1 0:2 / /remote rw - nfs server:/data rw\n"
            "3 2 0:3 / /remote/local rw - tmpfs tmpfs rw\n"
            "4 1 0:4 / /cloud\\040drive rw - fuse.drive drive rw\n"
            "5 1 0:5 / /unknown rw - unknown device rw\n"
            "6 1 0:6 / /overlay rw - overlay overlay rw\n"
            "7 1 0:7 / /stacked rw - tmpfs tmpfs rw\n"
            "8 1 0:8 / /stacked rw - cifs //server/share rw\n"
            "malformed\n"
        )
        for path, expected in (
            ("/tmp/local", True),
            ("/remote", False),
            ("/remote/child", False),
            ("/remote/local/child", True),
            ("/remote-name-prefix", True),
            ("/cloud drive/cache", False),
            ("/unknown/cache", False),
            ("/overlay/cache", True),
            ("/stacked/cache", False),
        ):
            with (
                self.subTest(path=path),
                mock.patch.object(Path, "read_text", return_value=mountinfo),
            ):
                self.assertEqual(
                    self.script._linux_directory_is_local(PurePosixPath(path)), expected
                )

    def test_unreadable_or_missing_linux_mount_data_is_not_assumed_local(self) -> None:
        with mock.patch.object(
            Path, "read_text", side_effect=PermissionError("denied")
        ):
            self.assertFalse(
                self.script._linux_directory_is_local(PurePosixPath("/tmp"))
            )
        with mock.patch.object(Path, "read_text", return_value=""):
            self.assertFalse(
                self.script._linux_directory_is_local(PurePosixPath("/tmp"))
            )


if __name__ == "__main__":
    unittest.main()
