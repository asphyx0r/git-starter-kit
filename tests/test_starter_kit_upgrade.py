import argparse
import copy
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
import importlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
import zipfile
import zlib


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "tools" / "starter-kit-upgrade.py"
SPEC = importlib.util.spec_from_file_location("starter_kit_upgrade", SCRIPT_PATH)
assert SPEC is not None
assert SPEC.loader is not None
UPGRADE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(UPGRADE)


def json_bytes(value):
    return (json.dumps(value, indent=2) + "\n").encode("utf-8")


def provenance(starter_commit, agent_commit, starter_ref="v1.0.0"):
    return {
        "schemaVersion": 3,
        "generatedAt": "2026-07-30T00:00:00Z",
        "repository": {
            "name": "git-starter-kit",
            "slug": "example/git-starter-kit",
            "ref": starter_ref,
            "commit": starter_commit,
        },
        "starterKit": {
            "repository": "https://github.com/example/git-starter-kit",
            "ref": starter_ref,
            "commit": starter_commit,
        },
        "agentRules": {
            "repository": "https://github.com/example/agent-coding-rules",
            "ref": "v1.0.0",
            "commit": agent_commit,
        },
    }


def starter_manifest(ref):
    release = {
        "repository": "https://github.com/example/git-starter-kit",
        "ref": ref,
        "releaseUrl": (
            "https://github.com/example/git-starter-kit/releases/tag/" + ref
        ),
        "generatedAt": "2026-07-30T00:00:00Z",
    }
    return {
        "schemaVersion": 1,
        "source": release,
        "current": dict(release),
        "files": [],
    }


def cleanup_temporary_directory(temporary):
    for attempt in range(3):
        try:
            temporary.cleanup()
            return
        except OSError:
            if attempt == 2:
                raise
            time.sleep(0.1)


class StarterKitUpgradeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.base_package = self.root / "base.zip"
        self.new_package = self.root / "new.zip"
        self.upgrade_package = self.root / "upgrade.zip"
        self.backup_directory = self.root / "backups"
        self.backup_directory.mkdir()

        self.base_provenance = json_bytes(provenance("a" * 40, "b" * 40))
        self.new_provenance = json_bytes(provenance("c" * 40, "d" * 40, "v2.0.0"))
        self.base_files = {
            "_agent-rules-source.json": self.base_provenance,
            "AGENTS.md": b"base agents\n",
            "CODING_RULES.md": b"base coding rules\n",
            "COMMIT_RULES.md": b"base commit rules\n",
            "DOCUMENTATION_RULES.md": b"base documentation rules\n",
            "LANGUAGE_RULES.md": b"base language rules\n",
            "RELEASE_RULES.md": b"base release rules\n",
            "a.txt": b"base a\n",
            "merge.txt": (b"first base\nstable one\nstable two\nlast base\n"),
            "README.md": b"base readme\n",
            "removed.txt": b"preserve removed\n",
            "starter-kit-manifest.json": json_bytes(starter_manifest("v1.0.0")),
        }
        self.new_files = {
            "_agent-rules-source.json": self.new_provenance,
            "AGENTS.md": b"new agents\n",
            "BRANCH_RULES.md": b"new branch rules\n",
            "CODING_RULES.md": b"new coding rules\n",
            "COMMIT_RULES.md": b"new commit rules\n",
            "DOCUMENTATION_RULES.md": b"new documentation rules\n",
            "LANGUAGE_RULES.md": b"new language rules\n",
            "RELEASE_RULES.md": b"new release rules\n",
            "a.txt": b"new a\n",
            "merge.txt": (b"first new\nstable one\nstable two\nlast base\n"),
            "new.txt": b"new file\n",
            "README.md": b"new readme\n",
            "starter-kit-manifest.json": json_bytes(starter_manifest("v2.0.0")),
        }
        managed = []
        strategies = {
            "_agent-rules-source.json": "agent-rules",
            "AGENTS.md": "agent-rules",
            "BRANCH_RULES.md": "agent-rules",
            "CODING_RULES.md": "agent-rules",
            "COMMIT_RULES.md": "agent-rules",
            "DOCUMENTATION_RULES.md": "agent-rules",
            "LANGUAGE_RULES.md": "agent-rules",
            "RELEASE_RULES.md": "agent-rules",
            "a.txt": "replace",
            "merge.txt": "merge",
            "new.txt": "replace",
            "README.md": "initialize-only",
            "starter-kit-manifest.json": "starter-kit-state",
        }
        for path, content in sorted(self.new_files.items()):
            content_kind, canonical_digest = UPGRADE.content_metadata(content)
            managed.append(
                {
                    "path": path,
                    "sha256": UPGRADE.sha256_bytes(content),
                    "canonicalSha256": canonical_digest,
                    "contentKind": content_kind,
                    "mode": "100644",
                    "strategy": strategies[path],
                }
            )
        files_manifest = {
            "schemaVersion": 3,
            "starterKit": provenance("c" * 40, "d" * 40, "v2.0.0")["starterKit"],
            "agentRules": provenance("c" * 40, "d" * 40, "v2.0.0")["agentRules"],
            "files": managed,
        }
        self.new_files["_starter-kit-files.json"] = json_bytes(files_manifest)
        self.write_zip(self.base_package, self.base_files)
        self.write_zip(self.new_package, self.new_files)
        self.build_upgrade()

    def tearDown(self):
        cleanup_temporary_directory(self.temporary)

    def test_temporary_cleanup_retries_transient_error(self):
        temporary = mock.Mock()
        temporary.cleanup.side_effect = [OSError(145, "directory not empty"), None]

        with mock.patch("time.sleep") as sleep:
            cleanup_temporary_directory(temporary)

        self.assertEqual(temporary.cleanup.call_count, 2)
        sleep.assert_called_once_with(0.1)

    def test_temporary_cleanup_preserves_persistent_error(self):
        temporary = mock.Mock()
        error = OSError(145, "directory not empty")
        temporary.cleanup.side_effect = error

        with mock.patch("time.sleep"), self.assertRaises(OSError) as raised:
            cleanup_temporary_directory(temporary)

        self.assertIs(raised.exception, error)
        self.assertEqual(temporary.cleanup.call_count, 3)

    @staticmethod
    def write_zip(path, files):
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in files.items():
                archive.writestr(name, content)

    def build_upgrade(self):
        arguments = argparse.Namespace(
            base_package=self.base_package,
            new_package=self.new_package,
            output=self.upgrade_package,
            dry_run=False,
        )
        with redirect_stdout(io.StringIO()):
            self.assertEqual(UPGRADE.build_upgrade(arguments), 0)

    def create_target(self, name="target"):
        target = self.root / name
        target.mkdir()
        for path, content in self.base_files.items():
            destination = target / path
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(content)
        self.run_git(target, "init")
        self.run_git(target, "config", "user.name", "Starter Upgrade Test")
        self.run_git(target, "config", "user.email", "test@example.com")
        self.run_git(target, "add", "--all")
        self.run_git(target, "commit", "-m", "test: create baseline")
        return target

    @staticmethod
    def run_git(target, *arguments):
        subprocess.run(
            ["git", "-C", str(target), *arguments],
            check=True,
            capture_output=True,
            text=True,
        )

    def load_plan(self, target):
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        return manifest, files, UPGRADE.evaluate_target(manifest, files, target)

    def test_baseline_plan_preserves_all_strategies_fields_and_order(self):
        target = self.create_target()
        (target / "project notes.txt").write_bytes(b"untouched")
        _, _, plan = self.load_plan(target)
        expected = []
        for path, strategy, action in (
            ("AGENTS.md", "agent-rules", "delegate-agent-rules"),
            ("BRANCH_RULES.md", "agent-rules", "delegate-agent-rules"),
            ("CODING_RULES.md", "agent-rules", "delegate-agent-rules"),
            ("COMMIT_RULES.md", "agent-rules", "delegate-agent-rules"),
            ("DOCUMENTATION_RULES.md", "agent-rules", "delegate-agent-rules"),
            ("LANGUAGE_RULES.md", "agent-rules", "delegate-agent-rules"),
            ("README.md", "initialize-only", "review-initialize-only"),
            ("RELEASE_RULES.md", "agent-rules", "delegate-agent-rules"),
            (UPGRADE.PROVENANCE_PATH, "agent-rules", "update"),
            (UPGRADE.FILES_MANIFEST_PATH, "replace", "add"),
            ("a.txt", "replace", "update"),
            ("merge.txt", "merge", "update"),
            ("new.txt", "replace", "add"),
            (UPGRADE.STARTER_MANIFEST_PATH, "starter-kit-state", "update"),
        ):
            base = self.base_files.get(path)
            digest = UPGRADE.sha256_bytes(base) if base is not None else None
            expected.append(
                {
                    "path": path,
                    "strategy": strategy,
                    "action": action,
                    "localCanonicalSha256": digest,
                    "baseCanonicalSha256": digest,
                    "newCanonicalSha256": UPGRADE.sha256_bytes(self.new_files[path]),
                    "localMode": stat.S_IMODE((target / path).stat().st_mode)
                    if os.name != "nt" and base is not None
                    else None,
                    "modeAligned": os.name == "nt" or base is not None,
                    "modeOnly": False,
                }
            )
        self.assertEqual(
            json_bytes(plan),
            json_bytes(
                {
                    "schemaVersion": 2,
                    "target": str(target),
                    "provenance": "base",
                    "clean": True,
                    "preservedUntrackedPaths": ["project notes.txt"],
                    "actions": expected,
                    "obsoletePaths": ["removed.txt"],
                    "summary": {
                        "add": 2,
                        "aligned": 0,
                        "delegate-agent-rules": 7,
                        "conflict-merge": 0,
                        "conflict-missing": 0,
                        "conflict-modified": 0,
                        "merge": 0,
                        "preserve": 0,
                        "review-initialize-only": 1,
                        "update": 4,
                    },
                    "applicable": True,
                }
            ),
        )

    def test_plan_distinguishes_conflicts_and_blocking_git_paths(self):
        target = self.create_target()
        (target / "a.txt").unlink()
        (target / "merge.txt").write_bytes(b"conflicting edit\n")
        (target / "new.txt").write_bytes(b"custom file\n")
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        planning = importlib.import_module("starter_kit_upgrade.planning")
        journal = mock.Mock()
        status = f"?? z.txt\0?? {UPGRADE.ADOPTION_PATH}\0 M a.txt\0?? a\nb.txt\0"
        with (
            mock.patch.object(
                planning,
                "run_git",
                side_effect=[
                    subprocess.CompletedProcess([], 0, "true\n\n"),
                    subprocess.CompletedProcess([], 0, status),
                ],
            ),
            mock.patch.object(planning, "merge_text_payload", return_value=None),
        ):
            plan = UPGRADE.evaluate_target(manifest, files, target, journal)
        self.assertFalse(plan["clean"])
        self.assertFalse(plan["applicable"])
        self.assertEqual(plan["preservedUntrackedPaths"], ["a\nb.txt", "z.txt"])
        for conflict in ("conflict-merge", "conflict-modified", "conflict-missing"):
            self.assertEqual(plan["summary"][conflict], 1)
        for blocked in (f"?? {UPGRADE.ADOPTION_PATH}", " M a.txt"):
            journal.write.assert_any_call(
                "WARNING", "target-analysis", f"BLOCKING_GIT_STATUS={blocked}"
            )

    def rebuild_content_upgrade(self, base, new, path="merge.txt"):
        self.base_files[path] = base
        self.new_files[path] = new
        inventory = json.loads(self.new_files[UPGRADE.FILES_MANIFEST_PATH])
        entry = next(item for item in inventory["files"] if item["path"] == path)
        entry["sha256"] = UPGRADE.sha256_bytes(new)
        entry["contentKind"], entry["canonicalSha256"] = UPGRADE.content_metadata(new)
        self.new_files[UPGRADE.FILES_MANIFEST_PATH] = json_bytes(inventory)
        self.write_zip(self.base_package, self.base_files)
        self.write_zip(self.new_package, self.new_files)
        self.upgrade_package.unlink(missing_ok=True)
        self.build_upgrade()

    def test_upgrade_build_load_plan_apply_all_content_kind_transitions(self):
        cases = (
            (b"base\r\n", b"new\n", "text", "text"),
            (b"\xffbase", b"\xfenew", "binary", "binary"),
            (b"\xffbase", b"new\n", "binary", "text"),
            (b"base\r\n", b"\xffnew", "text", "binary"),
        )
        for index, (base, new, base_kind, new_kind) in enumerate(cases):
            with self.subTest(base_kind=base_kind, new_kind=new_kind):
                self.rebuild_content_upgrade(base, new)
                target = self.create_target(f"transition-{index}")
                local = b"base\n" if base_kind == "text" else base
                (target / "merge.txt").write_bytes(local)
                self.run_git(target, "add", "merge.txt")
                self.run_git(
                    target, "commit", "--allow-empty", "-m", "test: normalized base"
                )
                manifest, files, plan = self.load_plan(target)
                self.assertEqual(manifest["schemaVersion"], 4)
                self.assertEqual(
                    json.loads(self.new_files[UPGRADE.FILES_MANIFEST_PATH])[
                        "schemaVersion"
                    ],
                    3,
                )
                entry = next(e for e in manifest["entries"] if e["path"] == "merge.txt")
                self.assertEqual(entry["baseContentKind"], base_kind)
                self.assertEqual(entry["contentKind"], new_kind)
                self.assertEqual(
                    entry["baseCanonicalSha256"],
                    UPGRADE.sha256_bytes(b"base\n" if base_kind == "text" else base),
                )
                action = next(a for a in plan["actions"] if a["path"] == "merge.txt")
                self.assertEqual(action["action"], "update")
                self.assertTrue(plan["applicable"])
                backup = UPGRADE.apply_upgrade(
                    manifest, files, target, plan, self.backup_directory
                )
                self.assertEqual((target / "merge.txt").read_bytes(), new)
                with zipfile.ZipFile(backup) as archive:
                    self.assertEqual(archive.read("files/merge.txt"), local)

    def test_cross_kind_upgrade_aligns_target_and_conflicts_on_custom_content(self):
        planning = importlib.import_module("starter_kit_upgrade.planning")
        for index, (base, new) in enumerate(
            ((b"\xffbase", b"new\n"), (b"base\n", b"\xffnew"))
        ):
            self.rebuild_content_upgrade(base, new)
            target = self.create_target(f"custom-{index}")
            for local, expected in (
                (new, "aligned"),
                (b"custom\n", "conflict-modified"),
                (b"\xffcustom", "conflict-modified"),
            ):
                with self.subTest(base=base, local=local):
                    (target / "merge.txt").write_bytes(local)
                    self.run_git(target, "add", "merge.txt")
                    self.run_git(
                        target, "commit", "--allow-empty", "-m", "test: local content"
                    )
                    with mock.patch.object(
                        planning,
                        "merge_text_payload",
                        side_effect=AssertionError("cross-kind merge"),
                    ):
                        _, _, plan = self.load_plan(target)
                    action = next(
                        a for a in plan["actions"] if a["path"] == "merge.txt"
                    )
                    self.assertEqual(action["action"], expected)
                    self.assertEqual(plan["applicable"], expected == "aligned")

    def test_cross_kind_raw_change_after_plan_blocks_apply_and_rolls_back(self):
        self.rebuild_content_upgrade(b"base\r\n", b"\xffnew")
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        self.assertTrue(plan["applicable"])
        original_a = (target / "a.txt").read_bytes()
        (target / "merge.txt").write_bytes(b"base\n")
        with self.assertRaisesRegex(UPGRADE.UpgradeError, "changed after planning"):
            UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)
        self.assertEqual((target / "a.txt").read_bytes(), original_a)
        self.assertEqual((target / "merge.txt").read_bytes(), b"base\n")
        self.assertFalse((target / UPGRADE.ADOPTION_PATH).exists())

    def test_upgrade_schema_four_requires_consistent_baseline_kind(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        cases = (
            ("merge.txt", "missing"),
            ("merge.txt", None),
            ("merge.txt", "binary"),
            ("merge.txt", []),
            ("merge.txt", {}),
            ("merge.txt", True),
            ("merge.txt", "unknown"),
            ("new.txt", "text"),
        )
        for index, (path, value) in enumerate(cases):
            with self.subTest(path=path, value=value):
                manifest = copy.deepcopy(original)
                entry = next(e for e in manifest["entries"] if e["path"] == path)
                if value == "missing":
                    entry.pop("baseContentKind", None)
                else:
                    entry["baseContentKind"] = value
                files = dict(original_files)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-kind-{index}.zip"
                self.write_zip(invalid, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(invalid)

    def test_schema_four_rejects_contradictory_binary_replace_baseline(self):
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        entry = next(e for e in manifest["entries"] if e["path"] == "a.txt")
        self.assertEqual(entry["strategy"], "replace")
        self.assertIsNone(entry["basePayload"])
        entry["baseContentKind"] = "binary"
        entry["baseSha256"] = "0" * 64
        entry["baseCanonicalSha256"] = UPGRADE.sha256_bytes(b"\xffcustom local\n")
        files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
        malformed = self.root / "contradictory-binary-replace.zip"
        self.write_zip(malformed, files)

        with self.assertRaisesRegex(UPGRADE.UpgradeError, "binary base digests"):
            UPGRADE.load_upgrade(malformed)

    def test_upgrade_schema_four_null_baseline_and_state_are_applicable(self):
        self.base_files.pop(UPGRADE.STARTER_MANIFEST_PATH)
        self.write_zip(self.base_package, self.base_files)
        self.upgrade_package.unlink()
        self.build_upgrade()
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        for path in ("new.txt", UPGRADE.STARTER_MANIFEST_PATH):
            entry = next(e for e in manifest["entries"] if e["path"] == path)
            self.assertIsNone(entry["baseContentKind"])
            self.assertIsNone(entry["baseCanonicalSha256"])
            self.assertIsNone(entry["baseSha256"])
        self.assertTrue(plan["applicable"])
        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)
        self.assertEqual((target / "new.txt").read_bytes(), b"new file\n")
        state = json.loads((target / UPGRADE.STARTER_MANIFEST_PATH).read_bytes())
        self.assertEqual(state["source"]["ref"], "v1.0.0")
        self.assertEqual(state["current"]["ref"], "v2.0.0")

    def test_starter_manifest_requires_integer_schema(self):
        manifest = starter_manifest("v1.0.0")
        self.assertEqual(
            UPGRADE.parse_starter_manifest(json_bytes(manifest), "legacy"), manifest
        )
        for schema in (True, False, 1.0, 1.5, "1", None, [], {}):
            with (
                self.subTest(schema=schema),
                self.assertRaisesRegex(
                    UPGRADE.UpgradeError, "Unsupported starter-kit manifest schema"
                ),
            ):
                UPGRADE.parse_starter_manifest(
                    json_bytes({**manifest, "schemaVersion": schema}), "legacy"
                )

    def test_invalid_adoption_schema_types_return_no_evidence_without_git(self):
        manifest, _ = UPGRADE.load_upgrade(self.upgrade_package)
        adoption_path = self.root / UPGRADE.ADOPTION_PATH
        valid = {
            "starterKit": manifest["target"]["provenance"]["starterKit"],
            "baseArchiveSha256": manifest["target"]["archiveSha256"],
            "repositoryCommit": "a" * 40,
            "acceptedFiles": {},
        }
        planning = importlib.import_module("starter_kit_upgrade.planning")
        for schema in (True, False, [], {}, 1.0, 2.0, "1", None, 0, 3):
            with self.subTest(schema=schema):
                adoption_path.write_bytes(
                    json_bytes({**valid, "schemaVersion": schema})
                )
                with mock.patch.object(
                    planning,
                    "run_git",
                    side_effect=AssertionError("invalid evidence queried Git"),
                ):
                    self.assertIsNone(
                        UPGRADE.validate_adoption(self.root, manifest, adoption_path)
                    )
                    self.assertFalse(
                        UPGRADE.target_adoption_is_current(manifest, self.root)
                    )

    def build_mode_upgrade(self, path="a.txt", mode="100755"):
        self.new_files[path] = self.base_files[path]
        files_manifest = json.loads(self.new_files["_starter-kit-files.json"])
        for entry in files_manifest["files"]:
            if entry["path"] == path:
                entry["mode"] = mode
                entry["sha256"] = UPGRADE.sha256_bytes(self.new_files[path])
                entry["contentKind"], entry["canonicalSha256"] = (
                    UPGRADE.content_metadata(self.new_files[path])
                )
        self.new_files["_starter-kit-files.json"] = json_bytes(files_manifest)
        self.write_zip(self.new_package, self.new_files)
        self.upgrade_package.unlink()
        self.build_upgrade()

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_mode_only_update_enables_execution_and_saves_rollback(self):
        self.build_mode_upgrade()
        target = self.create_target()
        path = target / "a.txt"
        path.chmod(0o640)
        manifest, files, plan = self.load_plan(target)
        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertEqual(action["action"], "update")
        self.assertEqual(action.get("localMode"), 0o640)
        self.assertIs(action.get("modeOnly"), True)
        self.assertIs(action.get("modeAligned"), False)
        self.assertEqual(
            UPGRADE.exact_release_alignment({"actions": [action]}), "NOT_ALIGNED"
        )
        self.assertEqual(UPGRADE.operational_compliance(plan), "NON_COMPLIANT")

        backup = UPGRADE.apply_upgrade(
            manifest, files, target, plan, self.backup_directory
        )

        self.assertEqual(path.read_bytes(), b"base a\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o751)
        with zipfile.ZipFile(backup) as archive:
            self.assertEqual(archive.read("files/a.txt"), b"base a\n")
            self.assertEqual(
                stat.S_IMODE(archive.getinfo("files/a.txt").external_attr >> 16), 0o640
            )
        _, _, post_plan = self.load_plan(target)
        post_action = next(
            item for item in post_plan["actions"] if item["path"] == "a.txt"
        )
        self.assertEqual(post_action["action"], "aligned")
        self.assertIs(post_action["modeAligned"], True)

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_mode_only_update_removes_execution_and_preserves_other_bits(self):
        self.build_mode_upgrade(mode="100644")
        target = self.create_target()
        path = target / "a.txt"
        path.chmod(0o751)
        self.run_git(target, "add", "a.txt")
        self.run_git(target, "commit", "-m", "test: executable baseline")
        manifest, files, plan = self.load_plan(target)
        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertEqual(action["action"], "update")
        self.assertIs(action.get("modeOnly"), True)

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(path.read_bytes(), b"base a\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_mode_only_update_preserves_crlf_bytes(self):
        self.build_mode_upgrade()
        target = self.create_target()
        path = target / "a.txt"
        path.write_bytes(b"base a\r\n")
        self.run_git(target, "add", "a.txt")
        self.run_git(target, "commit", "-m", "test: CRLF baseline")
        manifest, files, plan = self.load_plan(target)
        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertIs(action.get("modeOnly"), True)

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(path.read_bytes(), b"base a\r\n")
        self.assertTrue(path.stat().st_mode & stat.S_IXUSR)

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_mode_only_update_preserves_accepted_merge_customization(self):
        self.build_mode_upgrade(path="merge.txt")
        target = self.create_target()
        path = target / "merge.txt"
        custom = b"first base\r\nstable one\r\nstable two\r\nlast local\r\n"
        path.write_bytes(custom)
        self.run_git(target, "add", "merge.txt")
        self.run_git(target, "commit", "-m", "test: local merge customization")
        manifest, files, plan = self.load_plan(target)
        action = next(item for item in plan["actions"] if item["path"] == "merge.txt")
        self.assertIs(action.get("modeOnly"), True)

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(path.read_bytes(), custom)
        self.assertTrue(path.stat().st_mode & stat.S_IXUSR)

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_matching_git_mode_leaves_custom_execute_bits_unchanged(self):
        self.build_mode_upgrade()
        target = self.create_target()
        path = target / "a.txt"
        path.chmod(0o740)
        self.run_git(target, "add", "a.txt")
        self.run_git(target, "commit", "-m", "test: custom executable permissions")
        manifest, files, plan = self.load_plan(target)
        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertEqual(action["action"], "aligned")
        self.assertIs(action.get("modeOnly"), False)
        self.assertEqual(
            UPGRADE.exact_release_alignment({"actions": [action]}), "ALIGNED"
        )

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o740)

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_permission_change_after_planning_blocks_application(self):
        self.build_mode_upgrade()
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        path = target / "a.txt"
        path.chmod(0o640)

        with self.assertRaisesRegex(
            UPGRADE.UpgradeError, "Target changed after planning: a.txt"
        ):
            UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(path.read_bytes(), b"base a\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
        self.assertEqual(
            (target / "merge.txt").read_bytes(), self.base_files["merge.txt"]
        )

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_failed_or_ineffective_chmod_rolls_back(self):
        self.build_mode_upgrade()
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        path = target / "a.txt"
        chmod = Path.chmod
        for failure in (PermissionError("blocked mode repair"), None):
            with self.subTest(failure=failure):
                blocked = False

                def block_first_repair(destination, mode, **kwargs):
                    nonlocal blocked
                    if destination == path and not blocked:
                        blocked = True
                        if failure is not None:
                            raise failure
                        return
                    chmod(destination, mode, **kwargs)

                with mock.patch.object(Path, "chmod", block_first_repair):
                    with self.assertRaises(
                        PermissionError if failure else UPGRADE.UpgradeError
                    ):
                        UPGRADE.apply_upgrade(
                            manifest, files, target, plan, self.backup_directory
                        )
                self.assertTrue(blocked)
                self.assertEqual(path.read_bytes(), b"base a\n")
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o644)
                for backup in self.backup_directory.glob("*.zip"):
                    backup.unlink()

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_later_write_failure_restores_mode_only_update_exactly(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        self.build_mode_upgrade()
        target = self.create_target()
        path = target / "a.txt"
        path.chmod(0o640)
        manifest, files, plan = self.load_plan(target)

        def fail_new_file(destination, content, mode):
            if destination == target / "new.txt":
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o751)
                raise OSError("blocked later write")
            UPGRADE.write_payload(destination, content, mode)

        with self.assertRaisesRegex(OSError, "blocked later write"):
            application.apply_upgrade(
                manifest,
                files,
                target,
                plan,
                self.backup_directory,
                payload_writer=fail_new_file,
            )

        self.assertEqual(path.read_bytes(), b"base a\n")
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_mode_only_drift_preserves_initialize_only_and_delegated_files(self):
        self.build_mode_upgrade(path="README.md")
        self.build_mode_upgrade(path="AGENTS.md")
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        readme = next(item for item in plan["actions"] if item["path"] == "README.md")
        self.assertEqual(readme["action"], "review-initialize-only")
        self.assertIs(readme.get("modeOnly"), False)
        agents = next(item for item in plan["actions"] if item["path"] == "AGENTS.md")
        self.assertEqual(agents["action"], "delegate-agent-rules")
        self.assertIs(agents.get("modeAligned"), False)

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual((target / "README.md").read_bytes(), b"base readme\n")
        self.assertFalse((target / "README.md").stat().st_mode & stat.S_IXUSR)
        self.assertEqual((target / "AGENTS.md").read_bytes(), b"base agents\n")

    @unittest.skipUnless(os.name == "nt", "Windows mode enforcement contract")
    def test_windows_mode_only_difference_does_not_schedule_repair(self):
        self.build_mode_upgrade()
        target = self.create_target()
        _, _, plan = self.load_plan(target)
        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertEqual(action["action"], "aligned")
        self.assertIn("localMode", action)
        self.assertIsNone(action["localMode"])
        self.assertIs(action.get("modeAligned"), True)
        self.assertIs(action.get("modeOnly"), False)

    def test_exact_alignment_accepts_legacy_actions_without_mode_fields(self):
        self.assertEqual(
            UPGRADE.exact_release_alignment(
                {
                    "actions": [
                        {
                            "localCanonicalSha256": "same",
                            "newCanonicalSha256": "same",
                        }
                    ]
                }
            ),
            "ALIGNED",
        )

    def run_main(self, arguments):
        stdout = io.StringIO()
        stderr = io.StringIO()
        previous_directory = Path.cwd()
        try:
            os.chdir(self.root)
            with redirect_stdout(stdout), redirect_stderr(stderr):
                exit_code = UPGRADE.main(arguments)
        finally:
            os.chdir(previous_directory)
        return exit_code, stdout.getvalue(), stderr.getvalue()

    def single_log(self):
        logs = list((self.root / "logs").glob("*.log"))
        self.assertEqual(len(logs), 1)
        return logs[0]

    def assert_timestamped_log(self, path):
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(
                line,
                r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} "
                r"\[(INFO|WARNING|ERROR)\] \[[a-z-]+\] ",
            )
        return "\n".join(lines)

    def test_tool_version_is_0_3_1(self):
        self.assertEqual(UPGRADE.VERSION, "0.3.1")

    def test_facade_re_exports_the_exact_supported_public_surface(self):
        expected_names = [
            "ADOPTION_PATH",
            "BASE_PAYLOAD_PREFIX",
            "FILES_MANIFEST_PATH",
            "FileSnapshot",
            "LOG_DIRECTORY",
            "LOG_FILENAME_TIMESTAMP_FORMAT",
            "LOG_TIMESTAMP_FORMAT",
            "MAX_ARCHIVE_SIZE",
            "PAYLOAD_PREFIX",
            "PROVENANCE_PATH",
            "RunJournal",
            "SEMVER_TAG_PATTERN",
            "STARTER_MANIFEST_PATH",
            "TOOLKIT_MODULE_NAMES",
            "UPGRADE_MANIFEST_PATH",
            "UpgradeError",
            "VERSION",
            "apply_upgrade",
            "build_parser",
            "build_toolkit",
            "build_upgrade",
            "canonical_sha256",
            "canonicalize_text",
            "content_metadata",
            "create_rollback_archive",
            "evaluate_target",
            "exact_release_alignment",
            "load_json_bytes",
            "load_upgrade",
            "local_now",
            "log_archive_contents",
            "log_managed_entries",
            "main",
            "merge_text_payload",
            "normalized_starter_manifest",
            "operational_compliance",
            "os",
            "parse_starter_manifest",
            "plan_or_apply",
            "print_plan",
            "read_archive",
            "require_package_provenance",
            "require_planned_file_state",
            "restore_snapshot",
            "run_git",
            "sha256_bytes",
            "sha256_file",
            "snapshot_file",
            "starter_commit",
            "starter_manifest_action",
            "starter_release_from_provenance",
            "starter_release_tag",
            "target_adoption_is_current",
            "target_path",
            "time",
            "updated_agent_rules_provenance",
            "updated_starter_manifest",
            "validate_adoption",
            "validate_new_package",
            "validate_relative_path",
            "write_json",
            "write_payload",
        ]

        self.assertEqual(UPGRADE.__all__, expected_names)

    def test_facade_imports_from_an_unrelated_isolated_working_directory(self):
        program = f"""
import importlib.util
from pathlib import Path

script_path = Path({str(SCRIPT_PATH)!r})
spec = importlib.util.spec_from_file_location("isolated_upgrade", script_path)
assert spec is not None
assert spec.loader is not None
upgrade = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upgrade)
print(upgrade.VERSION)
"""

        result = subprocess.run(
            ["python", "-I", "-c", program],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "0.3.1\n")

    def test_facade_patches_do_not_mutate_implementation_dependencies(self):
        application_module = importlib.import_module(UPGRADE.write_payload.__module__)
        common_module = importlib.import_module(UPGRADE.local_now.__module__)
        implementation_writer = application_module.write_payload
        implementation_clock = common_module.local_now
        restored = self.root / "restored.txt"
        snapshot = UPGRADE.FileSnapshot(b"restored\n", 0o644)

        def facade_writer(path, content, mode):
            self.assertIs(application_module.write_payload, implementation_writer)
            implementation_writer(path, content, mode)

        fixed_time = datetime(2026, 8, 2, 12, 34, 56).astimezone()

        def facade_clock():
            self.assertIs(common_module.local_now, implementation_clock)
            return fixed_time

        with mock.patch.object(UPGRADE, "write_payload", side_effect=facade_writer):
            UPGRADE.restore_snapshot(restored, snapshot)
        with mock.patch.object(UPGRADE, "local_now", side_effect=facade_clock):
            journal = UPGRADE.RunJournal("plan", ["plan"])
            journal.write("INFO", "test", "clock")

        self.assertEqual(restored.read_bytes(), snapshot.content)

    def test_upgrade_package_exposes_responsibility_modules(self):
        module_contracts = {
            "common": ("RunJournal", "UpgradeError"),
            "archive": ("build_toolkit", "build_upgrade", "load_upgrade"),
            "planning": ("evaluate_target", "operational_compliance"),
            "application": ("apply_upgrade", "write_payload"),
            "cli": ("build_parser", "main"),
        }

        for module_name, public_names in module_contracts.items():
            module = importlib.import_module(f"tools.starter_kit_upgrade.{module_name}")
            for public_name in public_names:
                self.assertIn(public_name, module.__all__)

    def test_plan_rejects_subdirectory_even_with_valid_starter_files(self):
        target = self.create_target()
        nested = target / "nested"
        nested.mkdir()
        for path, content in self.base_files.items():
            (nested / path).write_bytes(content)

        for directory in (nested, target / ".git"):
            with self.subTest(directory=directory):
                with self.assertRaisesRegex(UPGRADE.UpgradeError, "Git worktree root"):
                    self.load_plan(directory)

    def test_plan_accepts_main_and_linked_worktree_roots(self):
        target = self.create_target("dépôt principal")
        linked = self.root / "linked worktree"
        self.run_git(target, "worktree", "add", "--detach", str(linked), "HEAD")

        for root in (target, linked):
            with self.subTest(root=root):
                _, _, plan = self.load_plan(root)
                self.assertTrue(plan["applicable"])
                self.assertEqual(plan["target"], str(root))

    def test_build_plan_and_apply_preserve_local_repository_files(self):
        local_provenance = json.loads(self.base_provenance)
        local_provenance["agentRules"]["ref"] = "v1.0.1-local"
        local_provenance["preservedFiles"] = [
            {"path": "AGENTS.md", "canonicalSha256": "f" * 64}
        ]
        local_provenance["localMetadata"] = {"owner": "repository"}
        original_provenance = self.base_files["_agent-rules-source.json"]
        self.base_files["_agent-rules-source.json"] = json_bytes(local_provenance)
        try:
            target = self.create_target()
        finally:
            self.base_files["_agent-rules-source.json"] = original_provenance
        manifest, files, plan = self.load_plan(target)

        self.assertTrue(plan["applicable"])
        self.assertEqual(plan["provenance"], "base")
        actions = {entry["path"]: entry["action"] for entry in plan["actions"]}
        self.assertEqual(actions["a.txt"], "update")
        self.assertEqual(actions["merge.txt"], "update")
        self.assertEqual(actions["new.txt"], "add")
        self.assertEqual(actions["README.md"], "review-initialize-only")
        self.assertEqual(plan["summary"]["review-initialize-only"], 1)
        self.assertEqual(actions["BRANCH_RULES.md"], "delegate-agent-rules")
        self.assertEqual(actions["_agent-rules-source.json"], "update")
        self.assertIn("removed.txt", plan["obsoletePaths"])

        backup = UPGRADE.apply_upgrade(
            manifest, files, target, plan, self.backup_directory
        )

        self.assertTrue(backup.is_file())
        self.assertEqual((target / "a.txt").read_bytes(), b"new a\n")
        self.assertEqual(
            (target / "merge.txt").read_bytes(),
            b"first new\nstable one\nstable two\nlast base\n",
        )
        self.assertEqual((target / "new.txt").read_bytes(), b"new file\n")
        self.assertEqual((target / "README.md").read_bytes(), b"base readme\n")
        self.assertFalse((target / "BRANCH_RULES.md").exists())
        for rule_path in (
            "AGENTS.md",
            "CODING_RULES.md",
            "COMMIT_RULES.md",
            "DOCUMENTATION_RULES.md",
            "LANGUAGE_RULES.md",
            "RELEASE_RULES.md",
        ):
            self.assertEqual(
                (target / rule_path).read_bytes(), self.base_files[rule_path]
            )
        self.assertEqual((target / "removed.txt").read_bytes(), b"preserve removed\n")
        updated_provenance = json.loads(
            (target / "_agent-rules-source.json").read_text(encoding="utf-8")
        )
        new_provenance = json.loads(self.new_provenance)
        self.assertEqual(updated_provenance["repository"], new_provenance["repository"])
        self.assertEqual(updated_provenance["starterKit"], new_provenance["starterKit"])
        self.assertEqual(
            updated_provenance["agentRules"], local_provenance["agentRules"]
        )
        self.assertEqual(
            updated_provenance["generatedAt"], local_provenance["generatedAt"]
        )
        self.assertEqual(
            updated_provenance["preservedFiles"],
            local_provenance["preservedFiles"],
        )
        self.assertEqual(
            updated_provenance["localMetadata"], local_provenance["localMetadata"]
        )
        self.assertTrue((target / "_starter-kit-files.json").is_file())
        self.assertTrue((target / ".starter-kit-adoption.json").is_file())
        state = json.loads(
            (target / "starter-kit-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["source"]["ref"], "v1.0.0")
        self.assertEqual(state["current"]["ref"], "v2.0.0")

    def test_toolkit_contains_upgrader_and_full_package(self):
        toolkit = self.root / "toolkit.zip"
        arguments = argparse.Namespace(
            new_package=self.new_package,
            output=toolkit,
            dry_run=False,
        )

        with redirect_stdout(io.StringIO()):
            self.assertEqual(UPGRADE.build_toolkit(arguments), 0)

        with zipfile.ZipFile(toolkit) as archive:
            self.assertIn("starter-kit-upgrade.py", archive.namelist())
            self.assertIn("process_runner.py", archive.namelist())
            self.assertIn("packages/new.zip", archive.namelist())
            self.assertIn("README.md", archive.namelist())
            self.assertEqual(
                {
                    name
                    for name in archive.namelist()
                    if name.startswith("starter_kit_upgrade/")
                },
                {
                    "starter_kit_upgrade/__init__.py",
                    "starter_kit_upgrade/application.py",
                    "starter_kit_upgrade/archive.py",
                    "starter_kit_upgrade/cli.py",
                    "starter_kit_upgrade/common.py",
                    "starter_kit_upgrade/planning.py",
                },
            )
            self.assertIn(
                "Every non-dry-run command writes a detailed execution journal",
                archive.read("README.md").decode("utf-8"),
            )

        extracted = self.root / "toolkit"
        with zipfile.ZipFile(toolkit) as archive:
            archive.extractall(extracted)
        result = subprocess.run(
            ["python", str(extracted / "starter-kit-upgrade.py"), "--version"],
            cwd=extracted,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "starter-kit-upgrade.py 0.3.1\n")
        result = subprocess.run(
            [
                "python",
                "-B",
                "-c",
                "from pathlib import Path; "
                "from starter_kit_upgrade.planning import run_git; "
                "result = run_git(Path.cwd(), '--version'); "
                "print(result.stdout, end=''); raise SystemExit(result.returncode)",
            ],
            cwd=extracted,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.startswith("git version "))

    def test_upgrade_hashes_each_input_archive_once_when_logging(self):
        archive = importlib.import_module("starter_kit_upgrade.archive")
        common = importlib.import_module("starter_kit_upgrade.common")
        arguments = argparse.Namespace(
            base_package=self.base_package,
            new_package=self.new_package,
            output=self.root / "logged.zip",
            dry_run=False,
        )
        digest = mock.Mock(wraps=common.sha256_file)
        with (
            mock.patch.object(common, "sha256_file", digest),
            mock.patch.object(archive, "sha256_file", digest),
            redirect_stdout(io.StringIO()),
        ):
            UPGRADE.build_upgrade(arguments, mock.Mock())
        self.assertCountEqual(
            [call.args[0].resolve(strict=True) for call in digest.call_args_list],
            [
                path.resolve(strict=True)
                for path in (self.base_package, self.new_package, arguments.output)
            ],
        )
        self.assertEqual(
            UPGRADE.read_archive(arguments.output),
            UPGRADE.read_archive(self.upgrade_package),
        )

    def test_upgrade_computes_each_managed_canonical_digest_once(self):
        archive = importlib.import_module("starter_kit_upgrade.archive")
        with mock.patch.object(
            archive, "content_metadata", wraps=archive.content_metadata
        ) as metadata:
            _, managed = UPGRADE.validate_new_package(self.new_files)
        self.assertEqual(metadata.call_count, len(managed))

    def test_upgrade_minimal_archive_at_exact_uncompressed_limit(self):
        archive = importlib.import_module("starter_kit_upgrade.archive")
        inventory = json.loads(self.new_files[UPGRADE.FILES_MANIFEST_PATH])
        inventory["files"] = [
            e for e in inventory["files"] if e["path"] == UPGRADE.PROVENANCE_PATH
        ]
        self.write_zip(
            self.base_package, {UPGRADE.PROVENANCE_PATH: self.base_provenance}
        )
        self.write_zip(
            self.new_package,
            {
                UPGRADE.PROVENANCE_PATH: self.new_provenance,
                UPGRADE.FILES_MANIFEST_PATH: json_bytes(inventory),
            },
        )
        self.upgrade_package.unlink()
        self.build_upgrade()
        expected = UPGRADE.read_archive(self.upgrade_package)
        limit = sum(map(len, expected.values()))
        self.upgrade_package.unlink()
        with mock.patch.object(archive, "MAX_ARCHIVE_SIZE", limit):
            self.build_upgrade()
            self.assertEqual(UPGRADE.read_archive(self.upgrade_package), expected)
        self.upgrade_package.unlink()
        with (
            mock.patch.object(archive, "MAX_ARCHIVE_SIZE", limit - 1),
            self.assertRaisesRegex(UPGRADE.UpgradeError, "expands beyond"),
        ):
            self.build_upgrade()
        self.assertFalse(self.upgrade_package.exists())

    def test_toolkit_rebuild_ignores_clock_and_package_mtime(self):
        outputs = []
        for timestamp in (1609459200, 1704067200):
            os.utime(self.new_package, (timestamp, timestamp))
            output = self.root / f"toolkit-{timestamp}.zip"
            arguments = argparse.Namespace(
                new_package=self.new_package, output=output, dry_run=False
            )
            with (
                mock.patch("time.time", return_value=timestamp),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(UPGRADE.build_toolkit(arguments), 0)
            outputs.append(output.read_bytes())
        self.assertEqual(outputs[0], outputs[1])

    def create_rollback(self, directory=None):
        target = self.root / "target"
        target.mkdir(exist_ok=True)
        (target / "a.txt").write_bytes(self.base_files["a.txt"])
        (target / "merge.txt").write_bytes(self.base_files["merge.txt"])
        return UPGRADE.create_rollback_archive(
            target,
            directory or self.backup_directory,
            [
                {"path": "a.txt", "action": "update"},
                {"path": "merge.txt", "action": "merge"},
                {"path": "new.txt", "action": "add"},
            ],
        )

    def test_rollback_archive_cleans_up_on_second_member_failure(self):
        write = zipfile.ZipFile.write

        def fail_second(archive, path, name):
            if name == "files/merge.txt":
                raise OSError("second member")
            write(archive, path, name)

        with (
            mock.patch.object(zipfile.ZipFile, "write", fail_second),
            self.assertRaisesRegex(OSError, "second member"),
        ):
            self.create_rollback()
        self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_rollback_archive_cleans_up_on_close_failure(self):
        close = zipfile.ZipFile.close

        def fail_close(archive):
            writing = archive.fp is not None and archive.mode != "r"
            close(archive)
            if writing:
                raise OSError("close failed")

        with (
            mock.patch.object(zipfile.ZipFile, "close", fail_close),
            self.assertRaisesRegex(OSError, "close failed"),
        ):
            self.create_rollback()
        self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_rollback_archive_preserves_concurrent_publication(self):
        output = self.backup_directory / f"target-starter-upgrade-{os.getpid()}.zip"
        close = zipfile.ZipFile.close

        def publish_on_close(archive):
            writing = archive.fp is not None and archive.mode != "r"
            close(archive)
            if writing:
                output.write_bytes(b"winner")

        with (
            mock.patch.object(zipfile.ZipFile, "close", publish_on_close),
            self.assertRaisesRegex(UPGRADE.UpgradeError, "already exists"),
        ):
            self.create_rollback()
        self.assertEqual(list(self.backup_directory.iterdir()), [output])
        self.assertEqual(output.read_bytes(), b"winner")

    def test_rollback_archive_requires_complete_manifest(self):
        write = zipfile.ZipFile.writestr
        for index, manifest in enumerate((None, b'{"schemaVersion": 2}')):
            with self.subTest(manifest=manifest):
                directory = self.backup_directory / str(index)
                directory.mkdir()

                def damage_manifest(archive, name, data):
                    if manifest is not None:
                        write(archive, name, manifest)

                with (
                    mock.patch.object(zipfile.ZipFile, "writestr", damage_manifest),
                    self.assertRaisesRegex(UPGRADE.UpgradeError, "Invalid rollback"),
                ):
                    self.create_rollback(directory)
                self.assertEqual(list(directory.iterdir()), [])

    def test_rollback_archive_requires_all_saved_members(self):
        with (
            mock.patch.object(zipfile.ZipFile, "write"),
            self.assertRaisesRegex(UPGRADE.UpgradeError, "Invalid rollback"),
        ):
            self.create_rollback()
        self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_rollback_archive_rejects_lost_source(self):
        target = self.root / "target"
        target.mkdir()
        with self.assertRaisesRegex(UPGRADE.UpgradeError, "changed after planning"):
            UPGRADE.create_rollback_archive(
                target, self.backup_directory, [{"path": "a.txt", "action": "update"}]
            )
        self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_rollback_archive_rejects_damaged_content(self):
        for error in (zipfile.BadZipFile("corrupt ZIP"), "files/a.txt"):
            with (
                self.subTest(error=error),
                mock.patch.object(zipfile.ZipFile, "testzip", side_effect=[error]),
                self.assertRaisesRegex(UPGRADE.UpgradeError, "Invalid rollback"),
            ):
                self.create_rollback()
            self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_rollback_archive_records_saved_and_created_paths(self):
        output = self.create_rollback()
        with zipfile.ZipFile(output) as archive:
            self.assertEqual(
                json.loads(archive.read("rollback-manifest.json")),
                {
                    "schemaVersion": 2,
                    "savedPaths": ["a.txt", "merge.txt"],
                    "createdPaths": ["new.txt"],
                },
            )
            for name in ("a.txt", "merge.txt"):
                self.assertEqual(archive.read("files/" + name), self.base_files[name])

    def test_archive_builders_preserve_raced_output_and_clean_temporary_files(self):
        close_zip = zipfile.ZipFile.close
        winner = b"concurrent archive winner\x00\xff"
        for command in ("build", "toolkit"):
            for platform in ("win32", "linux"):
                with self.subTest(command=command, platform=platform):
                    if platform == "win32" and os.name != "nt":
                        self.skipTest("Windows no-overwrite rename requires Windows.")
                    output = self.root / f"{command}-{platform}.zip"

                    def close_with_race(archive, output=output):
                        was_open = archive.fp is not None
                        close_zip(archive)
                        if was_open and archive.mode == "w":
                            output.write_bytes(winner)

                    arguments = argparse.Namespace(
                        base_package=self.base_package,
                        new_package=self.new_package,
                        output=output,
                        dry_run=False,
                    )
                    builder = (
                        UPGRADE.build_upgrade
                        if command == "build"
                        else UPGRADE.build_toolkit
                    )
                    with (
                        mock.patch.object(sys, "platform", platform),
                        mock.patch.object(zipfile.ZipFile, "close", close_with_race),
                        self.assertRaisesRegex(UPGRADE.UpgradeError, "already exists"),
                    ):
                        builder(arguments)
                    self.assertEqual(output.read_bytes(), winner)
                    self.assertEqual(list(self.root.glob(output.name + ".*.tmp")), [])

    def test_archive_builders_publish_complete_archives_on_each_platform(self):
        for command in ("build", "toolkit"):
            for platform in ("win32", "linux"):
                with self.subTest(command=command, platform=platform):
                    output = self.root / f"{command}-{platform}.zip"
                    arguments = argparse.Namespace(
                        base_package=self.base_package,
                        new_package=self.new_package,
                        output=output,
                        dry_run=False,
                    )
                    builder = (
                        UPGRADE.build_upgrade
                        if command == "build"
                        else UPGRADE.build_toolkit
                    )
                    with (
                        mock.patch.object(sys, "platform", platform),
                        redirect_stdout(io.StringIO()),
                    ):
                        self.assertEqual(builder(arguments), 0)
                    with zipfile.ZipFile(output) as archive:
                        member = (
                            "payload/a.txt"
                            if command == "build"
                            else "packages/new.zip"
                        )
                        expected = (
                            b"new a\n"
                            if command == "build"
                            else self.new_package.read_bytes()
                        )
                        self.assertEqual(archive.read(member), expected)
                    self.assertEqual(list(self.root.glob(output.name + ".*.tmp")), [])

    def test_archive_builders_never_publish_outputs_exceeding_the_read_limit(self):
        archive_module = importlib.import_module("starter_kit_upgrade.archive")
        limit = max(
            sum(map(len, files.values())) for files in (self.base_files, self.new_files)
        )
        for builder in (UPGRADE.build_upgrade, UPGRADE.build_toolkit):
            with self.subTest(builder=builder.__name__):
                output = self.root / f"{builder.__name__}.zip"
                arguments = argparse.Namespace(
                    base_package=self.base_package,
                    new_package=self.new_package,
                    output=output,
                    dry_run=False,
                )
                with (
                    mock.patch.object(archive_module, "MAX_ARCHIVE_SIZE", limit),
                    self.assertRaisesRegex(UPGRADE.UpgradeError, "expands beyond"),
                ):
                    builder(arguments)
                self.assertFalse(output.exists())
                self.assertEqual(list(self.root.glob(output.name + ".*.tmp")), [])

    def test_archive_builders_clean_temporary_files_when_publication_fails(self):
        archive_module = importlib.import_module("starter_kit_upgrade.archive")
        for command in ("build", "toolkit"):
            for platform, operation in (("win32", "rename"), ("linux", "link")):
                with self.subTest(command=command, platform=platform):
                    output = self.root / f"{command}-{platform}.zip"
                    arguments = argparse.Namespace(
                        base_package=self.base_package,
                        new_package=self.new_package,
                        output=output,
                        dry_run=False,
                    )
                    builder = (
                        UPGRADE.build_upgrade
                        if command == "build"
                        else UPGRADE.build_toolkit
                    )
                    with (
                        mock.patch.object(sys, "platform", platform),
                        mock.patch.object(
                            archive_module.os,
                            operation,
                            side_effect=OSError("atomic publication unavailable"),
                        ),
                        self.assertRaisesRegex(OSError, "atomic publication"),
                    ):
                        builder(arguments)
                    self.assertFalse(output.exists())
                    self.assertEqual(list(self.root.glob(output.name + ".*.tmp")), [])

    def test_oversized_json_integer_is_a_domain_error(self):
        content = b'{"schemaVersion":' + b"9" * 5000 + b"}"
        with self.assertRaisesRegex(UPGRADE.UpgradeError, "Invalid JSON") as raised:
            UPGRADE.load_json_bytes(content, "oversized input")
        self.assertIsInstance(raised.exception.__cause__, ValueError)

    def test_oversized_json_integer_cli_fails_without_target_writes(self):
        target = self.root / "target"
        target.mkdir()
        marker = target / "keep.txt"
        marker.write_bytes(b"preserve target\x00\xff")
        self.write_zip(
            self.upgrade_package,
            {"upgrade-manifest.json": b'{"schemaVersion":' + b"9" * 5000 + b"}"},
        )
        arguments = [
            "apply",
            "--upgrade-package",
            str(self.upgrade_package),
            "--target",
            str(target),
            "--backup-directory",
            str(self.backup_directory),
        ]
        code, stdout, stderr = self.run_main(arguments)
        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("Error: Invalid JSON", stderr)
        self.assertNotIn("Traceback", stderr)
        with self.assertRaisesRegex(UPGRADE.UpgradeError, "Invalid JSON"):
            self.run_main(["--verbose", *arguments])
        self.assertEqual(list(target.iterdir()), [marker])
        self.assertEqual(marker.read_bytes(), b"preserve target\x00\xff")
        self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_toolkit_matches_release_skill_inventory(self):
        reference_path = (
            SCRIPT_PATH.parents[1]
            / ".agents/skills/git-commit-push-tag/references"
            / "git-starter-kit-release-package.txt"
        )
        inventories = re.findall(
            r"```json\n(.*?)\n```",
            reference_path.read_text(encoding="utf-8"),
            flags=re.DOTALL,
        )
        self.assertEqual(len(inventories), 1, "Expected one toolkit inventory")
        expected_members = [
            name.replace("<tag>", "v2.0.0") for name in json.loads(inventories[0])
        ]
        package = self.root / "git-starter-kit-v2.0.0-with-agent-rules.zip"
        package.write_bytes(self.new_package.read_bytes())
        toolkit = self.root / "toolkit.zip"
        arguments = argparse.Namespace(
            new_package=package,
            output=toolkit,
            dry_run=False,
        )

        with redirect_stdout(io.StringIO()):
            self.assertEqual(UPGRADE.build_toolkit(arguments), 0)

        with zipfile.ZipFile(toolkit) as archive:
            self.assertCountEqual(archive.namelist(), expected_members)
            self.assertEqual(
                archive.read(f"packages/{package.name}"), package.read_bytes()
            )

    def test_modified_managed_file_is_a_conflict(self):
        target = self.create_target()
        (target / "merge.txt").write_text("local merge\n", encoding="utf-8")
        self.run_git(target, "add", "merge.txt")
        self.run_git(target, "commit", "-m", "test: customize managed file")

        _, _, plan = self.load_plan(target)

        action = next(item for item in plan["actions"] if item["path"] == "merge.txt")
        self.assertEqual(action["action"], "conflict-merge")
        self.assertFalse(plan["applicable"])

    def test_invalid_utf8_local_text_follows_each_file_policy(self):
        target = self.create_target()
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        cases = (
            ("a.txt", "conflict-modified"),
            ("new.txt", "conflict-modified"),
            ("merge.txt", "conflict-modified"),
            ("README.md", "review-initialize-only"),
            ("AGENTS.md", "delegate-agent-rules"),
            ("_agent-rules-source.json", "conflict-modified"),
            ("starter-kit-manifest.json", "conflict-modified"),
        )
        planning = importlib.import_module("starter_kit_upgrade.planning")
        for relative, expected in cases:
            with self.subTest(path=relative):
                path = target / relative
                original = path.read_bytes() if path.is_file() else None
                path.write_bytes(b"\xffinvalid text\n")
                try:
                    with mock.patch.object(planning, "merge_text_payload") as merge:
                        plan = UPGRADE.evaluate_target(manifest, files, target)
                    action = next(a for a in plan["actions"] if a["path"] == relative)
                    self.assertEqual(action["action"], expected)
                    self.assertIsNone(action["localCanonicalSha256"])
                    self.assertEqual(
                        action["localRawSha256"],
                        "81ff9b87286348a90c4391f71d6d259b752c15326c963036a2388baf62b5a715",
                    )
                    merge.assert_not_called()
                finally:
                    if original is None:
                        path.unlink()
                    else:
                        path.write_bytes(original)
        readme = next(e for e in manifest["entries"] if e["path"] == "README.md")
        readme["baseCanonicalSha256"] = readme["newCanonicalSha256"]
        (target / "README.md").write_bytes(b"\xff")
        plan = UPGRADE.evaluate_target(manifest, files, target)
        action = next(a for a in plan["actions"] if a["path"] == "README.md")
        self.assertEqual(action["action"], "preserve")

    def test_valid_local_text_does_not_add_raw_hash_to_plan(self):
        target = self.create_target()
        _, _, plan = self.load_plan(target)
        self.assertTrue(all("localRawSha256" not in a for a in plan["actions"]))

    def test_planned_invalid_text_uses_raw_state_and_rejects_concurrent_change(self):
        path = self.root / "invalid.txt"
        path.write_bytes(b"\xff")
        action = {
            "path": "invalid.txt",
            "localCanonicalSha256": None,
            "localRawSha256": "a8100ae6aa1940d0b663bb31cd466142ebbdbd5187131b92d93818987832eb89",
        }
        entry = {"contentKind": "text"}
        snapshot = UPGRADE.require_planned_file_state(path, action, entry, 2)
        self.assertEqual(snapshot.content, b"\xff")
        for content in (b"\xfe", b"valid\n", None):
            with self.subTest(content=content):
                if content is None:
                    path.unlink()
                else:
                    path.write_bytes(content)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError, "changed after planning"
                ):
                    UPGRADE.require_planned_file_state(path, action, entry, 2)

    def test_valid_planned_text_changed_to_invalid_utf8_is_controlled(self):
        path = self.root / "invalid.txt"
        path.write_bytes(b"\xff")
        with self.assertRaisesRegex(UPGRADE.UpgradeError, "changed after planning"):
            UPGRADE.require_planned_file_state(
                path,
                {"path": "invalid.txt", "localCanonicalSha256": "a" * 64},
                {"contentKind": "text"},
                2,
            )

    def test_current_adoption_rejects_invalid_local_merge_text(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)
        (target / "merge.txt").write_bytes(b"\xff")
        self.assertFalse(UPGRADE.target_adoption_is_current(manifest, target))

    def test_invalid_merge_text_during_acceptance_is_controlled_and_rolls_back(self):
        target = self.create_target()
        (target / "merge.txt").write_bytes(self.new_files["merge.txt"])
        self.run_git(target, "add", "merge.txt")
        self.run_git(target, "commit", "-m", "test: align merge text")
        manifest, files, plan = self.load_plan(target)
        original_a = (target / "a.txt").read_bytes()
        application = importlib.import_module("starter_kit_upgrade.application")
        mutated = False

        def concurrent_write(path, content, mode):
            nonlocal mutated
            application.write_payload(path, content, mode)
            if path.name == "a.txt" and not mutated:
                (target / "merge.txt").write_bytes(b"\xff")
                mutated = True

        with self.assertRaisesRegex(UPGRADE.UpgradeError, "merge.txt"):
            application.apply_upgrade(
                manifest,
                files,
                target,
                plan,
                self.backup_directory,
                payload_writer=concurrent_write,
            )
        self.assertEqual((target / "a.txt").read_bytes(), original_a)
        self.assertEqual((target / "merge.txt").read_bytes(), b"\xff")
        self.assertFalse((target / ".starter-kit-adoption.json").exists())

    def test_non_overlapping_merge_customization_is_preserved(self):
        target = self.create_target()
        (target / "merge.txt").write_text(
            "first base\nstable one\nstable two\nlast local\n",
            encoding="utf-8",
        )
        self.run_git(target, "add", "merge.txt")
        self.run_git(target, "commit", "-m", "test: customize merge file")
        manifest, files, plan = self.load_plan(target)

        action = next(item for item in plan["actions"] if item["path"] == "merge.txt")
        self.assertEqual(action["action"], "merge")
        self.assertTrue(plan["applicable"])

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(
            (target / "merge.txt").read_text(encoding="utf-8"),
            "first new\nstable one\nstable two\nlast local\n",
        )

    def test_missing_managed_file_is_a_conflict(self):
        target = self.create_target()
        (target / "a.txt").unlink()
        self.run_git(target, "add", "--all")
        self.run_git(target, "commit", "-m", "test: remove managed file")

        _, _, plan = self.load_plan(target)

        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertEqual(action["action"], "conflict-missing")
        self.assertFalse(plan["applicable"])

    def test_modified_starter_manifest_current_release_is_a_conflict(self):
        target = self.create_target()
        path = target / "starter-kit-manifest.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["current"]["ref"] = "v9.9.9"
        value["current"]["releaseUrl"] = (
            "https://github.com/example/git-starter-kit/releases/tag/v9.9.9"
        )
        path.write_bytes(json_bytes(value))
        self.run_git(target, "add", "starter-kit-manifest.json")
        self.run_git(target, "commit", "-m", "test: modify starter state")

        _, _, plan = self.load_plan(target)

        action = next(
            item
            for item in plan["actions"]
            if item["path"] == "starter-kit-manifest.json"
        )
        self.assertEqual(action["action"], "conflict-modified")
        self.assertFalse(plan["applicable"])

    def test_modified_starter_manifest_source_release_is_a_conflict(self):
        target = self.create_target()
        path = target / "starter-kit-manifest.json"
        value = json.loads(path.read_text(encoding="utf-8"))
        value["source"]["ref"] = "v0.9.0"
        value["source"]["releaseUrl"] = (
            "https://github.com/example/git-starter-kit/releases/tag/v0.9.0"
        )
        path.write_bytes(json_bytes(value))
        self.run_git(target, "add", "starter-kit-manifest.json")
        self.run_git(target, "commit", "-m", "test: modify starter source")

        _, _, plan = self.load_plan(target)

        action = next(
            item
            for item in plan["actions"]
            if item["path"] == "starter-kit-manifest.json"
        )
        self.assertEqual(action["action"], "conflict-modified")
        self.assertFalse(plan["applicable"])

    def test_legacy_package_adds_manifest_with_original_source(self):
        legacy_base = self.root / "legacy-base.zip"
        legacy_upgrade = self.root / "legacy-upgrade.zip"
        legacy_files = dict(self.base_files)
        legacy_files.pop("starter-kit-manifest.json")
        self.write_zip(legacy_base, legacy_files)
        arguments = argparse.Namespace(
            base_package=legacy_base,
            new_package=self.new_package,
            output=legacy_upgrade,
            dry_run=False,
        )
        with redirect_stdout(io.StringIO()):
            self.assertEqual(UPGRADE.build_upgrade(arguments), 0)

        target = self.create_target()
        (target / "starter-kit-manifest.json").unlink()
        self.run_git(target, "add", "--all")
        self.run_git(target, "commit", "-m", "test: remove unavailable state")
        manifest, files = UPGRADE.load_upgrade(legacy_upgrade)
        plan = UPGRADE.evaluate_target(manifest, files, target)

        state_action = next(
            item
            for item in plan["actions"]
            if item["path"] == "starter-kit-manifest.json"
        )
        self.assertEqual(state_action["action"], "add")
        self.assertTrue(plan["applicable"])

        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        state = json.loads(
            (target / "starter-kit-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["source"]["ref"], "v1.0.0")
        self.assertEqual(state["current"]["ref"], "v2.0.0")

    def test_successive_upgrades_preserve_source_and_advance_current(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)
        self.run_git(target, "add", "--all")
        self.run_git(target, "commit", "-m", "test: apply second release")

        third_package = self.root / "third.zip"
        second_upgrade = self.root / "second-upgrade.zip"
        third_files = dict(self.new_files)
        third_files["_agent-rules-source.json"] = json_bytes(
            provenance("e" * 40, "f" * 40, "v3.0.0")
        )
        third_files["a.txt"] = b"third a\n"
        third_files["starter-kit-manifest.json"] = json_bytes(
            starter_manifest("v3.0.0")
        )
        managed_manifest = json.loads(
            third_files["_starter-kit-files.json"].decode("utf-8")
        )
        managed_manifest["starterKit"] = provenance("e" * 40, "f" * 40, "v3.0.0")[
            "starterKit"
        ]
        managed_manifest["agentRules"] = provenance("e" * 40, "f" * 40, "v3.0.0")[
            "agentRules"
        ]
        for entry in managed_manifest["files"]:
            content = third_files[entry["path"]]
            content_kind, canonical_digest = UPGRADE.content_metadata(content)
            entry["sha256"] = UPGRADE.sha256_bytes(content)
            entry["canonicalSha256"] = canonical_digest
            entry["contentKind"] = content_kind
        third_files["_starter-kit-files.json"] = json_bytes(managed_manifest)
        self.write_zip(third_package, third_files)

        arguments = argparse.Namespace(
            base_package=self.new_package,
            new_package=third_package,
            output=second_upgrade,
            dry_run=False,
        )
        with redirect_stdout(io.StringIO()):
            self.assertEqual(UPGRADE.build_upgrade(arguments), 0)
        second_manifest, second_files = UPGRADE.load_upgrade(second_upgrade)
        second_plan = UPGRADE.evaluate_target(second_manifest, second_files, target)

        state_action = next(
            item
            for item in second_plan["actions"]
            if item["path"] == "starter-kit-manifest.json"
        )
        self.assertEqual(state_action["action"], "update")
        self.assertTrue(second_plan["applicable"])
        second_backup_directory = self.root / "backups-2"
        second_backup_directory.mkdir()
        UPGRADE.apply_upgrade(
            second_manifest,
            second_files,
            target,
            second_plan,
            second_backup_directory,
        )

        state = json.loads(
            (target / "starter-kit-manifest.json").read_text(encoding="utf-8")
        )
        self.assertEqual(state["source"]["ref"], "v1.0.0")
        self.assertEqual(state["current"]["ref"], "v3.0.0")
        adoption = json.loads(
            (target / ".starter-kit-adoption.json").read_text(encoding="utf-8")
        )
        self.assertEqual(adoption["starterKitSource"]["ref"], "v1.0.0")
        self.run_git(target, "add", "--all")
        self.run_git(target, "commit", "-m", "test: commit third release")

        post_plan = UPGRADE.evaluate_target(second_manifest, second_files, target)
        state_action = next(
            item
            for item in post_plan["actions"]
            if item["path"] == "starter-kit-manifest.json"
        )
        self.assertEqual(state_action["action"], "aligned")
        adoption_is_current = UPGRADE.target_adoption_is_current(
            second_manifest, target
        )
        self.assertTrue(adoption_is_current)
        self.assertEqual(
            UPGRADE.operational_compliance(post_plan, adoption_is_current),
            "COMPLIANT_WITH_FOLLOW_UP",
        )

    def test_adoption_requires_full_commit_ids_at_both_validation_steps(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)
        unrelated_commit = subprocess.run(
            [
                "git",
                "-C",
                str(target),
                "commit-tree",
                "HEAD^{tree}",
                "-m",
                "unrelated evidence",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        adoption_path = target / UPGRADE.ADOPTION_PATH
        adoption = json.loads(adoption_path.read_text(encoding="utf-8"))
        commit = adoption["repositoryCommit"]
        self.assertEqual(
            UPGRADE.validate_adoption(target, manifest, adoption_path), adoption
        )
        self.assertTrue(UPGRADE.target_adoption_is_current(manifest, target))
        tag = (
            f"object {commit}\ntype commit\ntag evidence\n"
            "tagger Test <test@example.com> 1700000000 +0000\n\nevidence\n"
        )
        tag_id = subprocess.check_output(
            ["git", "-C", str(target), "mktag"], input=tag.encode("ascii")
        )
        for evidence in (
            "HEAD",
            "HEAD^{commit}",
            commit[:12],
            commit[:40] if len(commit) == 64 else commit[:-1],
            "x" * len(commit),
            tag_id.decode("ascii").strip(),
            unrelated_commit,
        ):
            adoption["repositoryCommit"] = evidence
            adoption_path.write_bytes(json_bytes(adoption))
            with self.subTest(evidence=evidence, phase="plan"):
                self.assertIsNone(
                    UPGRADE.validate_adoption(target, manifest, adoption_path)
                )
            with self.subTest(evidence=evidence, phase="post-verification"):
                self.assertFalse(UPGRADE.target_adoption_is_current(manifest, target))

    def test_invalid_provenance_blocks_application(self):
        target = self.create_target()
        (target / "_agent-rules-source.json").write_text("{}\n", encoding="utf-8")
        self.run_git(target, "add", "_agent-rules-source.json")
        self.run_git(target, "commit", "-m", "test: replace provenance")

        _, _, plan = self.load_plan(target)

        self.assertEqual(plan["provenance"], "invalid")
        self.assertFalse(plan["applicable"])

    def test_agent_rules_provenance_drift_does_not_hide_starter_baseline(self):
        target = self.create_target()
        changed = provenance("a" * 40, "e" * 40)
        changed["generatedAt"] = "2026-07-31T00:00:00Z"
        (target / "_agent-rules-source.json").write_bytes(
            json.dumps(changed, indent=2).replace("\n", "\r\n").encode("utf-8")
        )
        self.run_git(target, "add", "_agent-rules-source.json")
        self.run_git(target, "commit", "-m", "test: update agent rules")

        _, _, plan = self.load_plan(target)

        self.assertEqual(plan["provenance"], "base")
        self.assertTrue(plan["applicable"])

    def test_untracked_project_file_is_preserved_and_does_not_block(self):
        target = self.create_target()
        extra = target / "project-only.txt"
        extra.write_text("keep\n", encoding="utf-8")

        _, _, plan = self.load_plan(target)

        self.assertTrue(plan["clean"])
        self.assertTrue(plan["applicable"])
        self.assertEqual(plan["preservedUntrackedPaths"], ["project-only.txt"])
        self.assertEqual(extra.read_text(encoding="utf-8"), "keep\n")

    def test_tracked_worktree_change_blocks_application(self):
        target = self.create_target()
        (target / "a.txt").write_text("dirty\n", encoding="utf-8")

        _, _, plan = self.load_plan(target)

        self.assertFalse(plan["clean"])
        self.assertFalse(plan["applicable"])

    def test_adoption_manifest_cannot_replace_invalid_agent_rules_provenance(self):
        target = self.create_target()
        baseline_commit = subprocess.run(
            ["git", "-C", str(target), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        (target / "_agent-rules-source.json").write_text("{}\n", encoding="utf-8")
        adoption = {
            "schemaVersion": 1,
            "baseArchiveSha256": UPGRADE.sha256_file(self.base_package),
            "starterKit": {"commit": "a" * 40},
            "repositoryCommit": baseline_commit,
        }
        (target / ".starter-kit-adoption.json").write_bytes(json_bytes(adoption))
        self.run_git(target, "add", "--all")
        self.run_git(target, "commit", "-m", "test: adopt starter baseline")

        _, _, plan = self.load_plan(target)

        self.assertEqual(plan["provenance"], "adopted")
        provenance_action = next(
            item
            for item in plan["actions"]
            if item["path"] == "_agent-rules-source.json"
        )
        self.assertEqual(provenance_action["action"], "conflict-modified")
        self.assertFalse(plan["applicable"])

    def test_text_line_endings_do_not_create_false_drift(self):
        target = self.create_target()
        (target / "a.txt").write_bytes(b"base a\r\n\r\n")
        self.run_git(target, "add", "a.txt")
        self.run_git(target, "commit", "-m", "test: use Windows line endings")

        _, _, plan = self.load_plan(target)

        action = next(item for item in plan["actions"] if item["path"] == "a.txt")
        self.assertEqual(action["action"], "update")
        self.assertTrue(plan["applicable"])

    def test_archive_path_traversal_is_rejected(self):
        malicious = self.root / "malicious.zip"
        with zipfile.ZipFile(malicious, "w") as archive:
            archive.writestr("../outside.txt", b"unsafe")

        with self.assertRaises(UPGRADE.UpgradeError):
            UPGRADE.read_archive(malicious)

    def test_unsafe_portable_paths_are_rejected(self):
        for path in (
            "D:/x",
            "D:x",
            "safe/D:/x",
            ".git/config",
            "safe/.GiT/config",
            "x:stream",
            "CON.txt",
            "aux",
            "COM1",
            "LPT9.log",
            "COM¹.txt",
            "a./b",
            "a /b",
            "a\x01b",
            "a\x7fb",
            "a//b",
            "./a",
            "/a",
            "a/../b",
            "a\\b",
            "a?b",
            "a*b",
            42,
            None,
        ):
            with self.subTest(path=path), self.assertRaises(UPGRADE.UpgradeError):
                UPGRADE.validate_relative_path(path)
        self.assertEqual(
            UPGRADE.validate_relative_path("données/my file.txt"),
            "données/my file.txt",
        )

    def test_reserved_device_stems_with_spaces_are_rejected(self):
        for path in (
            "CON .txt",
            "NUL .log",
            "COM1 .txt",
            "LPT1 .foo",
            "nested/aux  .txt",
        ):
            with self.subTest(path=path), self.assertRaises(UPGRADE.UpgradeError):
                UPGRADE.validate_relative_path(path)
        for path in ("data file.txt", "config .txt", "nested/my document.txt"):
            with self.subTest(path=path):
                self.assertEqual(UPGRADE.validate_relative_path(path), path)

    def test_state_manifest_rejects_malformed_release_records(self):
        valid = starter_manifest("v1.0.0")
        self.assertEqual(
            UPGRADE.parse_starter_manifest(json_bytes(valid), "state"), valid
        )
        invalid_values = [[], {**valid, "schemaVersion": 2}, {**valid, "files": {}}]
        for release_name in ("source", "current"):
            invalid_values.append({**valid, release_name: None})
            for field in ("repository", "ref", "releaseUrl", "generatedAt"):
                invalid_values.append(
                    {**valid, release_name: {**valid[release_name], field: ""}}
                )
            invalid_values.append(
                {
                    **valid,
                    release_name: {
                        **valid[release_name],
                        "releaseUrl": "https://github.com/example/foreign/releases/tag/v1.0.0",
                    },
                }
            )
        for value in invalid_values:
            with self.subTest(value=value), self.assertRaises(UPGRADE.UpgradeError):
                UPGRADE.parse_starter_manifest(json_bytes(value), "state")

    def test_untrusted_adoption_is_not_evidence_of_a_known_release(self):
        target = self.create_target()
        manifest, _ = UPGRADE.load_upgrade(self.upgrade_package)
        adoption_path = target / UPGRADE.ADOPTION_PATH
        commit = subprocess.check_output(
            ["git", "-C", str(target), "rev-parse", "HEAD"], text=True
        ).strip()
        valid = {
            "schemaVersion": 2,
            "starterKit": manifest["base"]["provenance"]["starterKit"],
            "baseArchiveSha256": manifest["base"]["archiveSha256"],
            "repositoryCommit": commit,
        }
        adoption_path.write_bytes(json_bytes(valid))
        self.assertEqual(
            UPGRADE.validate_adoption(target, manifest, adoption_path), valid
        )
        for fields in (
            {"schemaVersion": 3},
            {"starterKit": None},
            {"baseArchiveSha256": "0" * 64},
            {"starterKit": {"commit": "0" * 40}},
            {"repositoryCommit": ""},
            {"repositoryCommit": None},
        ):
            with self.subTest(fields=fields):
                adoption_path.write_bytes(json_bytes({**valid, **fields}))
                self.assertIsNone(
                    UPGRADE.validate_adoption(target, manifest, adoption_path)
                )

    def test_ambiguous_local_state_is_preserved_as_a_conflict(self):
        old = starter_manifest("v1.0.0")
        new = starter_manifest("v2.0.0")
        foreign = copy.deepcopy(old)
        foreign["source"]["repository"] = "https://github.com/example/foreign"
        foreign["source"]["releaseUrl"] = (
            "https://github.com/example/foreign/releases/tag/v1.0.0"
        )
        cases = (
            (json_bytes(foreign), json_bytes(old)),
            (json_bytes(old), b"invalid JSON"),
            (json_bytes(old), None),
        )
        for local_content, base_content in cases:
            with self.subTest(local=local_content, base=base_content):
                self.assertEqual(
                    UPGRADE.starter_manifest_action(
                        local_content, base_content, json_bytes(new), None
                    ),
                    "conflict-modified",
                )

    def test_archive_read_failures_are_concise_and_preserve_verbose_cause(self):
        member = "file.txt"
        self.write_zip(self.upgrade_package, {member: b"content"})
        original = self.upgrade_package.read_bytes()
        directory = original.index(b"PK\x01\x02")
        # Set the flags and method in both the local and central headers.
        encrypted = bytearray(original)
        encrypted[6] |= 1
        encrypted[directory + 8] |= 1
        unsupported = bytearray(original)
        unsupported[8] = unsupported[directory + 10] = 99
        unsupported_version = bytearray(original)
        unsupported_version[directory + 6] = 255
        damaged = bytearray(original)
        damaged[30 + len(member)] = 7  # Reserved DEFLATE block type.
        arguments = [
            "--dry-run",
            "plan",
            "--upgrade-package",
            str(self.upgrade_package),
            "--target",
            str(self.root),
        ]
        for data, message, cause in (
            (encrypted, "Encrypted ZIP", RuntimeError),
            (unsupported, "Unsupported ZIP", NotImplementedError),
            (unsupported_version, "Unsupported ZIP", NotImplementedError),
            (damaged, "Invalid ZIP", zlib.error),
            (original[:-22], "Invalid ZIP", zipfile.BadZipFile),
        ):
            with self.subTest(cause=cause):
                self.upgrade_package.write_bytes(data)
                code, stdout, stderr = self.run_main(arguments)
                self.assertEqual((code, stdout), (1, ""))
                self.assertIn(f"Error: {message}", stderr)
                self.assertIn(str(self.upgrade_package.resolve()), stderr)
                self.assertNotIn("Traceback", stderr)
                with self.assertRaises(UPGRADE.UpgradeError) as raised:
                    self.run_main(["--verbose", *arguments])
                self.assertIsInstance(raised.exception.__cause__, cause)
                self.assertEqual(self.upgrade_package.read_bytes(), data)
                self.assertFalse((self.root / "logs").exists())

    def test_archive_read_reports_corrupt_optional_codec_streams(self):
        for codec, method, offset in (
            ("bz2", zipfile.ZIP_BZIP2, 0),
            ("lzma", zipfile.ZIP_LZMA, 4),  # Skip ZIP's LZMA properties header.
            ("zstd", getattr(zipfile, "ZIP_ZSTANDARD", None), 0),
        ):
            if getattr(zipfile, codec, None) is None:
                continue
            with self.subTest(codec=codec):
                with zipfile.ZipFile(self.upgrade_package, "w", method) as archive:
                    archive.writestr("a", b"sample")
                damaged = bytearray(self.upgrade_package.read_bytes())
                damaged[31 + offset] = 255
                self.upgrade_package.write_bytes(damaged)
                with self.assertRaisesRegex(UPGRADE.UpgradeError, "Invalid ZIP"):
                    UPGRADE.read_archive(self.upgrade_package)

    def test_archive_read_reports_missing_codec_and_preserves_unexpected_errors(self):
        with (
            mock.patch.object(zipfile, "zlib", None),
            self.assertRaisesRegex(UPGRADE.UpgradeError, "Unsupported ZIP"),
        ):
            UPGRADE.read_archive(self.upgrade_package)
        for failure in (RuntimeError("unexpected reader failure"), PermissionError()):
            with (
                self.subTest(failure=failure),
                mock.patch.object(zipfile.ZipFile, "read", side_effect=failure),
                self.assertRaises(type(failure)) as raised,
            ):
                UPGRADE.read_archive(self.upgrade_package)
            self.assertIs(raised.exception, failure)

    def test_archive_rejects_canonical_duplicates_and_special_members(self):
        for index, names in enumerate((("A.txt", "a.txt"), ("a/", "A/"), ("a/", "a"))):
            with self.subTest(names=names):
                unsafe = self.root / f"duplicate-{index}.zip"
                self.write_zip(unsafe, dict.fromkeys(names, b""))
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.read_archive(unsafe)
        for kind in (stat.S_IFLNK, stat.S_IFIFO, stat.S_IFSOCK):
            with self.subTest(kind=kind):
                member = zipfile.ZipInfo("special")
                member.create_system = 3
                member.external_attr = (kind | 0o644) << 16
                unsafe = self.root / f"special-{kind}.zip"
                with zipfile.ZipFile(unsafe, "w") as archive:
                    archive.writestr(member, b"outside")
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.read_archive(unsafe)

    def test_archive_member_limit_counts_empty_directories_before_content(self):
        path = self.root / "many.zip"
        with zipfile.ZipFile(path, "w") as archive:
            for index in range(10000):
                archive.writestr(f"directory-{index}/", b"")
        self.assertEqual(UPGRADE.read_archive(path), {})
        with zipfile.ZipFile(path, "a") as archive:
            archive.writestr("extra.txt", b"")
        with (
            mock.patch.object(
                zipfile.ZipFile,
                "read",
                side_effect=AssertionError(
                    "Member content must not be read before count validation"
                ),
            ),
            self.assertRaises(UPGRADE.UpgradeError),
        ):
            UPGRADE.read_archive(path)

    def test_archive_rejects_nul_member_name_and_file_parent_collision(self):
        nul_path = self.root / "nul.zip"
        self.write_zip(nul_path, {"badXname": b"content"})
        nul_path.write_bytes(nul_path.read_bytes().replace(b"badXname", b"bad\0name"))
        with self.assertRaises(UPGRADE.UpgradeError):
            UPGRADE.read_archive(nul_path)
        conflict = self.root / "parent-conflict.zip"
        self.write_zip(conflict, {"Parent": b"file", "parent/child": b"child"})
        with self.assertRaises(UPGRADE.UpgradeError):
            UPGRADE.read_archive(conflict)

    def test_reserved_strategies_are_enforced_in_packages_and_upgrades(self):
        original, files = UPGRADE.load_upgrade(self.upgrade_package)
        inventory = json.loads(self.new_files[UPGRADE.FILES_MANIFEST_PATH])
        cases = [
            (entry["path"], "replace")
            for entry in inventory["files"]
            if entry["strategy"] in {"agent-rules", "starter-kit-state"}
        ]
        cases.extend([("a.txt", "agent-rules"), (UPGRADE.PROVENANCE_PATH, "merge")])
        for path, strategy in cases:
            diagnostic = re.escape(f"Invalid upgrade strategy for {path}")
            with self.subTest(path=path, strategy=strategy, source="package"):
                managed = copy.deepcopy(inventory)
                item = next(e for e in managed["files"] if e["path"] == path)
                item["strategy"] = strategy
                package = dict(self.new_files)
                package[UPGRADE.FILES_MANIFEST_PATH] = json_bytes(managed)
                with self.assertRaisesRegex(UPGRADE.UpgradeError, diagnostic):
                    UPGRADE.validate_new_package(package)
            with self.subTest(path=path, strategy=strategy, source="upgrade"):
                manifest = copy.deepcopy(original)
                item = next(e for e in manifest["entries"] if e["path"] == path)
                item["strategy"] = strategy
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / "invalid-strategy.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(UPGRADE.UpgradeError, diagnostic):
                    UPGRADE.load_upgrade(invalid)

    def test_reserved_strategies_reject_case_aliases_and_legacy_state(self):
        for path, alias, version in (
            ("AGENTS.md", "Agents.md", 3),
            (UPGRADE.STARTER_MANIFEST_PATH, UPGRADE.STARTER_MANIFEST_PATH, 2),
            (UPGRADE.PROVENANCE_PATH, UPGRADE.PROVENANCE_PATH, 2),
        ):
            with self.subTest(path=path):
                package = dict(self.new_files)
                inventory = json.loads(package[UPGRADE.FILES_MANIFEST_PATH])
                item = next(e for e in inventory["files"] if e["path"] == path)
                package[alias] = package.pop(path)
                item.update(path=alias, strategy="replace")
                inventory.update(files=[item], schemaVersion=version)
                package[UPGRADE.FILES_MANIFEST_PATH] = json_bytes(inventory)
                with self.assertRaisesRegex(UPGRADE.UpgradeError, re.escape(alias)):
                    UPGRADE.validate_new_package(package)

    def legacy_rule_replacements(self):
        inventory = json.loads(self.new_files[UPGRADE.FILES_MANIFEST_PATH])
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        for document, key in ((inventory, "files"), (manifest, "entries")):
            document[key] = [
                e for e in document[key] if e["strategy"] != "starter-kit-state"
            ]
            for entry in document[key]:
                if entry["strategy"] == "agent-rules":
                    entry["strategy"] = "replace"
        inventory["schemaVersion"] = 1
        for item in inventory["files"]:
            item.pop("canonicalSha256")
            item.pop("contentKind")
        return inventory, manifest, files

    def write_legacy_rule_upgrade(self, inventory, manifest, files):
        content = json_bytes(inventory)
        item = next(
            e for e in manifest["entries"] if e["path"] == UPGRADE.FILES_MANIFEST_PATH
        )
        files[item["payload"]] = content
        item["newSha256"] = UPGRADE.sha256_bytes(content)
        item["newCanonicalSha256"] = UPGRADE.content_metadata(content)[1]
        files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
        legacy = self.root / "legacy-rules.zip"
        self.write_zip(legacy, files)
        return legacy

    def test_reserved_strategies_for_legacy_rule_replacements(self):
        inventory, manifest, files = self.legacy_rule_replacements()
        package = dict(self.new_files)
        package[UPGRADE.FILES_MANIFEST_PATH] = json_bytes(inventory)
        _, managed = UPGRADE.validate_new_package(package)
        for version in (1, 2, 3, 4):
            with self.subTest(version=version):
                manifest["schemaVersion"] = version
                legacy = self.write_legacy_rule_upgrade(inventory, manifest, files)
                loaded, payloads = UPGRADE.load_upgrade(legacy)
                self.assertEqual(payloads, files)
                self.assertEqual(
                    {e["path"]: e["strategy"] for e in loaded["entries"]},
                    {
                        **{e["path"]: e["strategy"] for e in managed},
                        UPGRADE.FILES_MANIFEST_PATH: "replace",
                    },
                )
        strategies = {e["path"]: e["strategy"] for e in managed}
        self.assertEqual(strategies["AGENTS.md"], "agent-rules")
        self.assertEqual(strategies[UPGRADE.PROVENANCE_PATH], "agent-rules")
        self.assertEqual(strategies["a.txt"], "replace")
        self.assertEqual(strategies["README.md"], "initialize-only")

    def test_reserved_strategies_reject_inconsistent_legacy_inventory(self):
        for field, value in (
            ("sha256", "0" * 64),
            ("strategy", "agent-rules"),
            ("mode", "100755"),
            ("path", "other.md"),
            ("schemaVersion", True),
            ("schemaVersion", 2),
        ):
            with self.subTest(field=field, value=value):
                inventory, manifest, files = self.legacy_rule_replacements()
                item = next(e for e in inventory["files"] if e["path"] == "AGENTS.md")
                if field == "schemaVersion":
                    inventory[field] = value
                else:
                    item[field] = value
                legacy = self.write_legacy_rule_upgrade(inventory, manifest, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(legacy)

    def test_reserved_strategies_require_complete_legacy_inventory(self):
        for defect in ("missing", "duplicate", "invalid", "absent", "undeclared"):
            with self.subTest(defect=defect):
                inventory, manifest, files = self.legacy_rule_replacements()
                records = inventory["files"]
                if defect == "missing":
                    records.pop()
                elif defect == "duplicate":
                    records.append(records[0])
                elif defect == "invalid":
                    records[0] = None
                legacy = self.write_legacy_rule_upgrade(inventory, manifest, files)
                if defect == "absent":
                    files.pop(UPGRADE.PAYLOAD_PREFIX + UPGRADE.FILES_MANIFEST_PATH)
                elif defect == "undeclared":
                    manifest["entries"] = [
                        e
                        for e in manifest["entries"]
                        if e["path"] != UPGRADE.FILES_MANIFEST_PATH
                    ]
                    files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                self.write_zip(legacy, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(legacy)

    def test_upgrade_manifest_rejects_invalid_consumed_fields(self):
        original, files = UPGRADE.load_upgrade(self.upgrade_package)
        invalid_entries = (
            ("path", 42),
            ("strategy", "invalid"),
            ("mode", 100644),
            ("mode", "120000"),
            ("contentKind", []),
            ("baseSha256", "invalid"),
            ("baseCanonicalSha256", "0" * 64),
            ("strategy", "starter-kit-state"),
        )
        for index, (field, value) in enumerate(invalid_entries):
            with self.subTest(field=field, value=value):
                manifest = copy.deepcopy(original)
                entry = next(e for e in manifest["entries"] if e["path"] == "merge.txt")
                entry[field] = value
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-entry-{index}.zip"
                self.write_zip(invalid, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(invalid)
        for index, (field, value) in enumerate(
            (
                ("base", None),
                ("target", {}),
                ("schemaVersion", True),
                ("schemaVersion", []),
                ("obsoletePaths", "removed.txt"),
            )
        ):
            with self.subTest(field=field):
                manifest = copy.deepcopy(original)
                manifest[field] = value
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-manifest-{index}.zip"
                self.write_zip(invalid, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_requires_an_object_catalogue_and_object_entries(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        cases = (
            (None, "Upgrade package is missing upgrade-manifest.json."),
            ([], "upgrade-manifest.json must contain a JSON object."),
            ({**original, "entries": {}}, "Unsupported upgrade package schema."),
            (
                {**original, "entries": ["merge.txt"]},
                "Upgrade entries must be JSON objects.",
            ),
            (
                {**original, "obsoletePaths": ["removed.txt", "REMOVED.txt"]},
                "Duplicate obsolete path.",
            ),
        )
        for index, (manifest, diagnostic) in enumerate(cases):
            with self.subTest(diagnostic=diagnostic):
                files = dict(original_files)
                if manifest is None:
                    files.pop(UPGRADE.UPGRADE_MANIFEST_PATH)
                else:
                    files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-catalogue-{index}.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError, re.escape(diagnostic)
                ):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_rejects_missing_misdirected_and_tampered_new_payloads(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for defect in ("missing", "misdirected", "tampered"):
            with self.subTest(defect=defect):
                manifest = copy.deepcopy(original)
                files = dict(original_files)
                entry = next(e for e in manifest["entries"] if e["path"] == "merge.txt")
                if defect == "missing":
                    files.pop(entry["payload"])
                elif defect == "misdirected":
                    entry["payload"] = UPGRADE.PAYLOAD_PREFIX + "a.txt"
                else:
                    files[entry["payload"]] = b"unauthorized replacement\n"
                diagnostic = (
                    "Upgrade payload digest mismatch: merge.txt"
                    if defect == "tampered"
                    else "Missing upgrade payload for merge.txt."
                )
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-new-payload-{defect}.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError, re.escape(diagnostic)
                ):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_requires_consistent_base_digest_presence(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for field in ("baseSha256", "baseCanonicalSha256"):
            with self.subTest(field=field):
                manifest = copy.deepcopy(original)
                entry = next(e for e in manifest["entries"] if e["path"] == "merge.txt")
                entry[field] = None
                files = dict(original_files)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"inconsistent-{field}.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError, r"Inconsistent base digests: merge\.txt"
                ):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_requires_authentic_decodable_merge_base_payloads(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        cases = (
            ("undeclared", "Missing base payload for merge.txt."),
            ("misdirected", "Missing base payload for merge.txt."),
            ("missing", "Missing base payload for merge.txt."),
            ("tampered", "Base payload digest mismatch: merge.txt"),
            ("non-text", "Content kind mismatch: merge.txt"),
        )
        for defect, diagnostic in cases:
            with self.subTest(defect=defect):
                manifest = copy.deepcopy(original)
                files = dict(original_files)
                entry = next(e for e in manifest["entries"] if e["path"] == "merge.txt")
                if defect == "undeclared":
                    entry["basePayload"] = None
                elif defect == "misdirected":
                    entry["basePayload"] = entry["payload"]
                elif defect == "missing":
                    files.pop(entry["basePayload"])
                elif defect == "tampered":
                    files[entry["basePayload"]] = b"unauthorized baseline\n"
                elif defect == "non-text":
                    files[entry["basePayload"]] = b"\xff\xfe"
                    entry["baseSha256"] = UPGRADE.sha256_bytes(b"\xff\xfe")
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-base-payload-{defect}.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError, re.escape(diagnostic)
                ):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_requires_target_provenance_payload_and_inventory_entry(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for retain_payload in (False, True):
            with self.subTest(retain_payload=retain_payload):
                manifest = copy.deepcopy(original)
                manifest["entries"] = [
                    e
                    for e in manifest["entries"]
                    if e["path"] != UPGRADE.PROVENANCE_PATH
                ]
                files = dict(original_files)
                if not retain_payload:
                    files.pop(UPGRADE.PAYLOAD_PREFIX + UPGRADE.PROVENANCE_PATH)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"unattested-provenance-{retain_payload}.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError,
                    r"Upgrade package is missing its target provenance payload\.",
                ):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_binds_target_release_metadata_to_provenance_payload(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for defect in ("digest", "identity"):
            with self.subTest(defect=defect):
                manifest = copy.deepcopy(original)
                if defect == "digest":
                    manifest["target"]["provenanceSha256"] = "0" * 64
                else:
                    manifest["target"]["provenance"]["agentRules"]["commit"] = "e" * 40
                files = dict(original_files)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"mismatched-provenance-{defect}.zip"
                self.write_zip(invalid, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError,
                    r"Target provenance payload does not match release metadata\.",
                ):
                    UPGRADE.load_upgrade(invalid)

    def test_upgrade_manifest_rejects_duplicate_target_paths(self):
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        duplicate = dict(next(e for e in manifest["entries"] if e["path"] == "a.txt"))
        duplicate["path"] = "A.txt"
        manifest["entries"].append(duplicate)
        files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
        self.write_zip(self.root / "invalid.zip", files)
        with self.assertRaises(UPGRADE.UpgradeError):
            UPGRADE.load_upgrade(self.root / "invalid.zip")

    def test_plan_rejects_duplicate_canonical_destinations(self):
        target = self.create_target()
        manifest, files = UPGRADE.load_upgrade(self.upgrade_package)
        duplicate = dict(next(e for e in manifest["entries"] if e["path"] == "a.txt"))
        duplicate["path"] = "A.txt"
        manifest["entries"].append(duplicate)
        with self.assertRaises(UPGRADE.UpgradeError):
            UPGRADE.evaluate_target(manifest, files, target)

    def test_historical_upgrade_schemas_remain_readable(self):
        original, files = UPGRADE.load_upgrade(self.upgrade_package)
        target = self.create_target()
        for version in (1, 2, 3):
            with self.subTest(version=version):
                manifest = copy.deepcopy(original)
                manifest["schemaVersion"] = version
                if version < 3:
                    manifest["entries"] = [
                        e
                        for e in manifest["entries"]
                        if e["strategy"] != "starter-kit-state"
                    ]
                for entry in manifest["entries"]:
                    entry.pop("baseContentKind")
                if version == 1:
                    for entry in manifest["entries"]:
                        for field in (
                            "contentKind",
                            "baseCanonicalSha256",
                            "newCanonicalSha256",
                            "basePayload",
                        ):
                            entry.pop(field)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                legacy = self.root / f"legacy-{version}.zip"
                self.write_zip(legacy, files)
                loaded, payloads = UPGRADE.load_upgrade(legacy)
                self.assertEqual(loaded["schemaVersion"], version)
                self.assertTrue(
                    UPGRADE.evaluate_target(loaded, payloads, target)["applicable"]
                )

    def test_legacy_upgrade_rejects_invalid_utf8_baseline_without_reclassification(
        self,
    ):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for schema in (2, 3):
            with self.subTest(schema=schema):
                manifest = copy.deepcopy(original)
                manifest["schemaVersion"] = schema
                manifest["entries"] = [
                    e
                    for e in manifest["entries"]
                    if e["strategy"] != "starter-kit-state"
                ]
                entry = next(e for e in manifest["entries"] if e["path"] == "merge.txt")
                content = b"\xffinvalid legacy text"
                entry["baseSha256"] = UPGRADE.sha256_bytes(content)
                entry["baseCanonicalSha256"] = UPGRADE.sha256_bytes(content)
                files = dict(original_files)
                files[entry["basePayload"]] = content
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                legacy = self.root / f"invalid-legacy-text-{schema}.zip"
                self.write_zip(legacy, files)
                with self.assertRaisesRegex(
                    UPGRADE.UpgradeError, "Invalid base text payload"
                ):
                    UPGRADE.load_upgrade(legacy)

    def test_upgrade_rejects_invalid_provenance_and_state_payload_before_plan(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for index, (relative, replacement) in enumerate(
            (
                (
                    UPGRADE.PROVENANCE_PATH,
                    {**provenance("c" * 40, "d" * 40, "v2.0.0"), "repository": []},
                ),
                (UPGRADE.STARTER_MANIFEST_PATH, {"schemaVersion": 1}),
            )
        ):
            with self.subTest(relative=relative):
                manifest = copy.deepcopy(original)
                files = dict(original_files)
                entry = next(e for e in manifest["entries"] if e["path"] == relative)
                content = json_bytes(replacement)
                files[entry["payload"]] = content
                entry["newSha256"] = UPGRADE.sha256_bytes(content)
                entry["newCanonicalSha256"] = UPGRADE.content_metadata(content)[1]
                if relative == UPGRADE.PROVENANCE_PATH:
                    manifest["target"]["provenance"] = replacement
                    manifest["target"]["provenanceSha256"] = entry["newSha256"]
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"invalid-payload-{index}.zip"
                self.write_zip(invalid, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(invalid)

    def test_state_upgrade_rejects_incomplete_base_provenance_during_load(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for field in ("generatedAt", "repository"):
            for index, value in enumerate((None, "", [], 42)):
                with self.subTest(field=field, value=value):
                    manifest = copy.deepcopy(original)
                    provenance = manifest["base"]["provenance"]
                    owner = (
                        provenance
                        if field == "generatedAt"
                        else provenance["starterKit"]
                    )
                    if value is None:
                        owner.pop(field)
                    else:
                        owner[field] = value
                    state = next(
                        e
                        for e in manifest["entries"]
                        if e["strategy"] == "starter-kit-state"
                    )
                    state["basePayload"] = None
                    state["baseSha256"] = None
                    state["baseCanonicalSha256"] = None
                    files = dict(original_files)
                    files.pop(
                        UPGRADE.BASE_PAYLOAD_PREFIX + UPGRADE.STARTER_MANIFEST_PATH
                    )
                    files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                    invalid = self.root / f"incomplete-state-{field}-{index}.zip"
                    self.write_zip(invalid, files)
                    with self.assertRaises(UPGRADE.UpgradeError):
                        UPGRADE.load_upgrade(invalid)
                    self.assertEqual(list(self.backup_directory.iterdir()), [])

    def test_legacy_upgrade_does_not_require_state_provenance_fields(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        for schema in (1, 2):
            with self.subTest(schema=schema):
                manifest = copy.deepcopy(original)
                manifest["schemaVersion"] = schema
                manifest["entries"] = [
                    e
                    for e in manifest["entries"]
                    if e["strategy"] != "starter-kit-state"
                ]
                manifest["base"]["provenance"].pop("generatedAt")
                manifest["base"]["provenance"]["starterKit"].pop("repository")
                if schema == 1:
                    for entry in manifest["entries"]:
                        for field in (
                            "contentKind",
                            "baseCanonicalSha256",
                            "newCanonicalSha256",
                            "basePayload",
                        ):
                            entry.pop(field)
                files = dict(original_files)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                legacy = self.root / f"legacy-provenance-{schema}.zip"
                self.write_zip(legacy, files)
                loaded, _ = UPGRADE.load_upgrade(legacy)
                self.assertEqual(loaded["schemaVersion"], schema)

    def test_upgrade_requires_historical_entry_fields_and_provenance_digests(self):
        original, original_files = UPGRADE.load_upgrade(self.upgrade_package)
        entry_fields = (
            "strategy",
            "mode",
            "baseSha256",
            "baseCanonicalSha256",
            "newCanonicalSha256",
            "basePayload",
        )
        for field in entry_fields:
            with self.subTest(field=field):
                manifest = copy.deepcopy(original)
                manifest["entries"][0].pop(field)
                files = dict(original_files)
                files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                invalid = self.root / f"missing-{field}.zip"
                self.write_zip(invalid, files)
                with self.assertRaises(UPGRADE.UpgradeError):
                    UPGRADE.load_upgrade(invalid)
        for label in ("base", "target"):
            for field in ("archiveSha256", "provenanceSha256", "provenance"):
                with self.subTest(label=label, field=field):
                    manifest = copy.deepcopy(original)
                    manifest[label].pop(field)
                    files = dict(original_files)
                    files[UPGRADE.UPGRADE_MANIFEST_PATH] = json_bytes(manifest)
                    invalid = self.root / f"missing-{label}-{field}.zip"
                    self.write_zip(invalid, files)
                    with self.assertRaises(UPGRADE.UpgradeError):
                        UPGRADE.load_upgrade(invalid)

    def test_interruption_before_or_after_adoption_write_restores_all_originals(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        target = self.create_target()
        if os.name != "nt":
            (target / "a.txt").chmod(0o751)
            self.run_git(target, "add", "a.txt")
            self.run_git(target, "commit", "-m", "test: executable rollback baseline")
        manifest, files, plan = self.load_plan(target)
        adoption_path = target / UPGRADE.ADOPTION_PATH
        for existing in (False, True):
            if existing:
                adoption_path.write_bytes(b'{"original": true}\n')
                if os.name != "nt":
                    adoption_path.chmod(0o600)
            before = {
                p: UPGRADE.snapshot_file(target / p)
                for p in (*self.base_files, UPGRADE.ADOPTION_PATH)
            }
            for after_replace in (False, True):
                for exception_type in (OSError, KeyboardInterrupt, SystemExit):
                    with self.subTest(
                        existing=existing,
                        after_replace=after_replace,
                        exception_type=exception_type,
                    ):
                        error = exception_type("interrupted adoption replacement")
                        interrupted = False
                        adoption_writes = 0

                        def interrupt_write(path, content, mode, error=error):
                            nonlocal interrupted, adoption_writes
                            if path == adoption_path:
                                adoption_writes += 1
                            if path == adoption_path and not interrupted:
                                interrupted = True
                                if after_replace:
                                    UPGRADE.write_payload(path, content, mode)
                                raise error
                            UPGRADE.write_payload(path, content, mode)

                        with self.assertRaises(exception_type) as raised:
                            application.apply_upgrade(
                                manifest,
                                files,
                                target,
                                plan,
                                self.backup_directory,
                                payload_writer=interrupt_write,
                            )
                        self.assertIs(raised.exception, error)
                        self.assertEqual(
                            adoption_writes, 2 if existing and after_replace else 1
                        )
                        for relative, snapshot in before.items():
                            self.assertEqual(
                                UPGRADE.snapshot_file(target / relative), snapshot
                            )
                        self.assertFalse((target / "new.txt").exists())
                        self.assertFalse(
                            (target / UPGRADE.FILES_MANIFEST_PATH).exists()
                        )
                        backups = list(self.backup_directory.glob("*.zip"))
                        self.assertEqual(len(backups), 1)
                        backups[0].unlink()

    def test_rollback_preserves_concurrent_content_or_deletion(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        cases = (
            ("updated", "a.txt", b"concurrent update\n"),
            ("added", "new.txt", b"concurrent addition\n"),
            ("deleted", "a.txt", None),
            ("crlf", "a.txt", b"new a\r\n"),
        )
        for name, relative, concurrent in cases:
            with self.subTest(name=name):
                target = self.create_target(name)
                manifest, files, plan = self.load_plan(target)
                backup_directory = self.backup_directory / name
                backup_directory.mkdir()
                changed_path = target / relative
                error = OSError("later write failed")
                interrupted = False

                def concurrent_write(path, content, mode):
                    nonlocal interrupted
                    if path.name == "starter-kit-manifest.json" and not interrupted:
                        interrupted = True
                        if concurrent is None:
                            changed_path.unlink()
                        else:
                            changed_path.write_bytes(concurrent)
                        raise error
                    UPGRADE.write_payload(path, content, mode)

                stderr = io.StringIO()
                with redirect_stderr(stderr), self.assertRaises(OSError) as raised:
                    application.apply_upgrade(
                        manifest,
                        files,
                        target,
                        plan,
                        backup_directory,
                        payload_writer=concurrent_write,
                    )
                self.assertIs(raised.exception, error)
                if concurrent is None:
                    self.assertFalse(changed_path.exists())
                else:
                    self.assertTrue(changed_path.is_file())
                    self.assertEqual(changed_path.read_bytes(), concurrent)
                self.assertEqual(
                    (target / "merge.txt").read_bytes(), self.base_files["merge.txt"]
                )
                self.assertFalse((target / UPGRADE.ADOPTION_PATH).exists())
                backups = list(backup_directory.glob("*.zip"))
                self.assertEqual(len(backups), 1)
                with zipfile.ZipFile(backups[0]) as archive:
                    self.assertEqual(archive.read("files/a.txt"), b"base a\n")
                self.assertIn("Rollback incomplete", stderr.getvalue())
                self.assertIn(relative, stderr.getvalue())
                self.assertIn(str(backups[0].resolve()), "\n".join(error.__notes__))

    @unittest.skipIf(os.name == "nt", "Requires POSIX executable permissions")
    def test_rollback_preserves_concurrent_mode_only_change(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        self.build_mode_upgrade()
        target = self.create_target()
        changed_path = target / "a.txt"
        changed_path.chmod(0o640)
        manifest, files, plan = self.load_plan(target)
        error = OSError("later write failed")
        interrupted = False

        def concurrent_chmod(path, content, mode):
            nonlocal interrupted
            if path.name == "starter-kit-manifest.json" and not interrupted:
                interrupted = True
                self.assertEqual(stat.S_IMODE(changed_path.stat().st_mode), 0o751)
                changed_path.chmod(0o700)
                raise error
            UPGRADE.write_payload(path, content, mode)

        with redirect_stderr(io.StringIO()), self.assertRaises(OSError) as raised:
            application.apply_upgrade(
                manifest,
                files,
                target,
                plan,
                self.backup_directory,
                payload_writer=concurrent_chmod,
            )
        self.assertIs(raised.exception, error)
        self.assertEqual(changed_path.read_bytes(), b"base a\n")
        self.assertEqual(stat.S_IMODE(changed_path.stat().st_mode), 0o700)
        self.assertEqual(
            (target / "merge.txt").read_bytes(), self.base_files["merge.txt"]
        )
        self.assertIn("a.txt", "\n".join(error.__notes__))

    def test_rollback_preserves_concurrent_adoption_content(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        for existing in (False, True):
            with self.subTest(existing=existing):
                target = self.create_target(f"adoption-{existing}")
                manifest, files, plan = self.load_plan(target)
                adoption_path = target / UPGRADE.ADOPTION_PATH
                if existing:
                    adoption_path.write_bytes(b'{"original": true}\n')
                backup_directory = self.backup_directory / str(existing)
                backup_directory.mkdir()
                error = OSError("interrupted after adoption replacement")
                interrupted = False

                def concurrent_adoption(path, content, mode):
                    nonlocal interrupted
                    UPGRADE.write_payload(path, content, mode)
                    if path == adoption_path and not interrupted:
                        interrupted = True
                        path.write_bytes(b'{"concurrent": true}\n')
                        raise error

                with (
                    redirect_stderr(io.StringIO()),
                    self.assertRaises(OSError) as raised,
                ):
                    application.apply_upgrade(
                        manifest,
                        files,
                        target,
                        plan,
                        backup_directory,
                        payload_writer=concurrent_adoption,
                    )
                self.assertIs(raised.exception, error)
                self.assertTrue(adoption_path.is_file())
                self.assertEqual(adoption_path.read_bytes(), b'{"concurrent": true}\n')
                self.assertEqual((target / "a.txt").read_bytes(), b"base a\n")
                self.assertFalse((target / "new.txt").exists())
                self.assertEqual(len(list(backup_directory.glob("*.zip"))), 1)
                self.assertIn(UPGRADE.ADOPTION_PATH, "\n".join(error.__notes__))

    def test_restored_files_are_not_reported_as_failures_when_logging_fails(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        for action in ("ROLLBACK_DELETE", "ROLLBACK_RESTORE"):
            with self.subTest(action=action):
                target = self.create_target(action)
                manifest, files, plan = self.load_plan(target)
                error = OSError("write failed")

                class FailingJournal(UPGRADE.RunJournal):
                    def write(self, level, phase, message):
                        if f"action={action} result=RESTORED" in message:
                            raise OSError("disk full")
                        super().write(level, phase, message)

                def failing_writer(path, content, mode):
                    if path.name == "starter-kit-manifest.json":
                        raise error
                    UPGRADE.write_payload(path, content, mode)

                stderr = io.StringIO()
                with redirect_stderr(stderr), self.assertRaises(OSError) as raised:
                    application.apply_upgrade(
                        manifest,
                        files,
                        target,
                        plan,
                        self.backup_directory,
                        FailingJournal("apply", []),
                        payload_writer=failing_writer,
                    )
                self.assertIs(raised.exception, error)
                self.assertFalse((target / "new.txt").exists())
                for relative, content in self.base_files.items():
                    self.assertEqual((target / relative).read_bytes(), content)
                for diagnostic in (stderr.getvalue(), "\n".join(error.__notes__)):
                    self.assertIn("Rollback journal unavailable", diagnostic)
                    self.assertIn("disk full", diagnostic)
                    self.assertNotIn("Rollback incomplete", diagnostic)

    def test_rollback_diagnostic_failures_preserve_primary_error_and_other_files(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        error = KeyboardInterrupt("interrupted replacement")
        interrupted = False

        class FailingJournal(UPGRADE.RunJournal):
            def write(self, level, phase, message):
                if interrupted and phase == "file":
                    raise OSError("journal unavailable")
                super().write(level, phase, message)

        class FailingStderr(io.StringIO):
            def write(self, message):
                raise OSError("stderr unavailable")

        def failing_writer(path, content, mode):
            nonlocal interrupted
            if interrupted and path.name == "merge.txt":
                raise OSError("restoration denied")
            if path.name == "starter-kit-manifest.json" and not interrupted:
                interrupted = True
                (target / "a.txt").write_bytes(b"concurrent content\n")
                raise error
            UPGRADE.write_payload(path, content, mode)

        with (
            redirect_stderr(FailingStderr()),
            self.assertRaises(BaseException) as raised,
        ):
            application.apply_upgrade(
                manifest,
                files,
                target,
                plan,
                self.backup_directory,
                FailingJournal("apply", []),
                payload_writer=failing_writer,
            )
        self.assertIs(raised.exception, error)
        self.assertEqual((target / "a.txt").read_bytes(), b"concurrent content\n")
        self.assertEqual(
            (target / "merge.txt").read_bytes(), self.new_files["merge.txt"]
        )
        self.assertFalse((target / "new.txt").exists())
        self.assertFalse((target / UPGRADE.FILES_MANIFEST_PATH).exists())
        self.assertEqual(
            (target / UPGRADE.PROVENANCE_PATH).read_bytes(), self.base_provenance
        )
        self.assertEqual(len(list(self.backup_directory.glob("*.zip"))), 1)
        notes = "\n".join(error.__notes__)
        incomplete = next(
            note for note in error.__notes__ if note.startswith("Rollback incomplete")
        )
        self.assertIn("restoration denied", incomplete)
        self.assertNotIn("journal unavailable", incomplete)
        for diagnostic in (
            "a.txt",
            "restoration denied",
            "journal unavailable",
            "stderr unavailable",
        ):
            self.assertIn(diagnostic, notes)

    def test_failed_restoration_attempts_remaining_files_and_reports_paths(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        error = KeyboardInterrupt("interrupted replacement")
        interrupted = False

        def failing_writer(path, content, mode):
            nonlocal interrupted
            if interrupted and path.name == "a.txt":
                raise OSError("restoration denied")
            UPGRADE.write_payload(path, content, mode)
            if path.name == "merge.txt" and not interrupted:
                interrupted = True
                raise error

        stderr = io.StringIO()
        with redirect_stderr(stderr), self.assertRaises(KeyboardInterrupt) as raised:
            application.apply_upgrade(
                manifest,
                files,
                target,
                plan,
                self.backup_directory,
                payload_writer=failing_writer,
            )
        self.assertIs(raised.exception, error)
        self.assertEqual(
            (target / "merge.txt").read_bytes(), self.base_files["merge.txt"]
        )
        self.assertEqual(
            (target / UPGRADE.PROVENANCE_PATH).read_bytes(), self.base_provenance
        )
        self.assertFalse((target / UPGRADE.FILES_MANIFEST_PATH).exists())
        self.assertIn("a.txt", stderr.getvalue())
        self.assertIn("restoration denied", stderr.getvalue())
        self.assertIn("Rollback incomplete", stderr.getvalue())
        self.assertNotIn("journal unavailable", stderr.getvalue())
        self.assertEqual(len(list(self.backup_directory.glob("*.zip"))), 1)

    @unittest.skipUnless(os.name == "nt", "Windows junction regression")
    def test_target_rejects_existing_junction_before_reading(self):
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "private.txt").write_bytes(b"unchanged")
        target = self.root / "junction-target"
        target.mkdir()
        junction = target / "linked"
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(junction), str(outside)],
            capture_output=True,
            check=True,
        )
        try:
            with self.assertRaises(UPGRADE.UpgradeError):
                UPGRADE.target_path(target, "linked/private.txt")
            with self.assertRaises(UPGRADE.UpgradeError):
                UPGRADE.target_path(target, "linked")
        finally:
            junction.rmdir()
        self.assertEqual((outside / "private.txt").read_bytes(), b"unchanged")

    def test_apply_requires_valid_adoption_even_with_target_provenance(self):
        target = self.create_target()
        real_write = UPGRADE.write_payload

        def invalidate_adoption(path, content, mode):
            if path.name == UPGRADE.ADOPTION_PATH:
                adoption = json.loads(content)
                adoption["acceptedFiles"] = {"merge.txt": "unexpected"}
                content = json_bytes(adoption)
            real_write(path, content, mode)

        with mock.patch.object(
            UPGRADE, "write_payload", side_effect=invalidate_adoption
        ):
            code, stdout, _ = self.run_main(
                [
                    "apply",
                    "--upgrade-package",
                    str(self.upgrade_package),
                    "--target",
                    str(target),
                    "--backup-directory",
                    str(self.backup_directory),
                ]
            )
        result = json.loads(stdout)
        self.assertEqual(result["provenance"], "target")
        self.assertNotEqual(code, 0)
        self.assertTrue(Path(result["backup"]).is_file())
        log = self.assert_timestamped_log(self.single_log())
        self.assertIn("ADOPTION_STATUS=INVALID", log)
        self.assertIn("UPDATE_STATUS=FAILED", log)
        self.assertIn("OPERATIONAL_COMPLIANCE=NON_COMPLIANT", log)

    def test_plan_and_final_verification_distinguish_unchecked_adoption(self):
        plan = {"provenance": "target", "actions": []}
        self.assertEqual(UPGRADE.operational_compliance(plan), "COMPLIANT")
        self.assertEqual(UPGRADE.operational_compliance(plan, False), "NON_COMPLIANT")
        plan["provenance"] = "adopted"
        self.assertEqual(UPGRADE.operational_compliance(plan, True), "COMPLIANT")

    def test_final_non_compliance_fails_without_reverting_concurrent_content(self):
        target = self.create_target()
        real_write = UPGRADE.write_payload

        def concurrent_change_after_adoption(path, content, mode):
            real_write(path, content, mode)
            if path.name == UPGRADE.ADOPTION_PATH:
                (target / "a.txt").write_bytes(b"concurrent content\n")

        with mock.patch.object(
            UPGRADE, "write_payload", side_effect=concurrent_change_after_adoption
        ):
            code, _, _ = self.run_main(
                [
                    "apply",
                    "--upgrade-package",
                    str(self.upgrade_package),
                    "--target",
                    str(target),
                    "--backup-directory",
                    str(self.backup_directory),
                ]
            )
        self.assertNotEqual(code, 0)
        self.assertEqual((target / "a.txt").read_bytes(), b"concurrent content\n")
        log = next((self.root / "logs").glob("*.log")).read_text(encoding="utf-8")
        self.assertIn("UPDATE_STATUS=FAILED", log)
        self.assertIn("OPERATIONAL_COMPLIANCE=NON_COMPLIANT", log)

    def test_git_timeout_is_bounded_and_merge_cleans_temporary_files(self):
        planning = importlib.import_module("starter_kit_upgrade.planning")
        observed = []

        def timeout(command, **kwargs):
            observed.append((command, kwargs.get("timeout")))
            raise subprocess.TimeoutExpired(
                command, kwargs.get("timeout"), stderr=b"slow" * 1000
            )

        with mock.patch.object(planning.process_runner, "run", side_effect=timeout):
            with self.assertRaises(UPGRADE.UpgradeError) as raised:
                planning.run_git(self.root, "rev-parse", "HEAD")
            self.assertLess(len(str(raised.exception)), 1200)
            self.assertEqual(observed[-1][1], 30)
            with self.assertRaises(UPGRADE.UpgradeError):
                planning.run_git(self.root, "status", "--porcelain=v1")
            self.assertEqual(observed[-1][1], 300)
            with self.assertRaises(UPGRADE.UpgradeError):
                planning.merge_text_payload(b"local\n", b"base\n", b"new\n")
            command, limit = observed[-1]
            self.assertEqual(limit, 300)
            self.assertFalse(Path(command[-1]).parent.exists())

    def test_git_and_merge_deadlines_contain_started_descendants(self):
        planning = importlib.import_module("starter_kit_upgrade.planning")
        marker = self.root / "descendant.pid"
        descendant = (
            "import os,pathlib,time; "
            f"pathlib.Path({str(marker)!r}).write_text(str(os.getpid())); "
            "time.sleep(6)"
        )
        parent = (
            "import pathlib,subprocess,sys,time; "
            f"subprocess.Popen([sys.executable,'-B','-c',{descendant!r}]); "
            f"marker=pathlib.Path({str(marker)!r}); "
            "exec('while not marker.exists(): time.sleep(0.01)')"
        )
        native_popen = subprocess.Popen
        real_run = planning.process_runner.run
        commands = []

        def bounded_run(command, **options):
            commands.append(command)
            options["timeout"] = 3
            return real_run(command, **options)

        for operation in (
            lambda: planning.run_git(self.root, "rev-parse", "HEAD"),
            lambda: planning.merge_text_payload(b"local\n", b"base\n", b"new\n"),
        ):
            marker.unlink(missing_ok=True)
            started = time.monotonic()
            with (
                mock.patch.object(planning.process_runner, "run", bounded_run),
                mock.patch.object(
                    subprocess,
                    "Popen",
                    side_effect=lambda *args, **kwargs: native_popen(
                        [sys.executable, "-B", "-c", parent], **kwargs
                    ),
                ),
                self.assertRaisesRegex(UPGRADE.UpgradeError, "timed out"),
            ):
                operation()
            self.assertTrue(marker.is_file())
            self.assertLess(time.monotonic() - started, 4)
        self.assertFalse(Path(commands[-1][-1]).parent.exists())

    def test_rollback_continues_when_the_journal_fails(self):
        application = importlib.import_module("starter_kit_upgrade.application")
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)

        class FailingJournal(UPGRADE.RunJournal):
            def write(self, level, phase, message):
                if getattr(self, "broken", False):
                    raise OSError("journal unavailable")
                super().write(level, phase, message)

        journal = FailingJournal("apply", [])

        def fail_after_replace(path, content, mode):
            UPGRADE.write_payload(path, content, mode)
            if path.name == "a.txt":
                journal.broken = True

        with redirect_stderr(io.StringIO()), self.assertRaises(OSError):
            application.apply_upgrade(
                manifest,
                files,
                target,
                plan,
                self.backup_directory,
                journal,
                payload_writer=fail_after_replace,
            )
        self.assertEqual((target / "a.txt").read_bytes(), self.base_files["a.txt"])
        self.assertFalse((target / UPGRADE.FILES_MANIFEST_PATH).exists())

    def test_failed_write_restores_already_updated_files(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        before = {
            path: (target / path).read_bytes()
            for path in ("_agent-rules-source.json", "a.txt", "merge.txt")
        }
        real_write = UPGRADE.write_payload
        calls = 0

        def fail_second_write(path, content, mode):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("synthetic write failure")
            real_write(path, content, mode)

        with mock.patch.object(UPGRADE, "write_payload", side_effect=fail_second_write):
            with self.assertRaises(OSError):
                UPGRADE.apply_upgrade(
                    manifest, files, target, plan, self.backup_directory
                )

        for path, content in before.items():
            self.assertEqual((target / path).read_bytes(), content)
        self.assertFalse((target / "new.txt").exists())

    def test_apply_rejects_a_file_changed_after_planning(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        changed = b"changed after planning\n"
        (target / "a.txt").write_bytes(changed)

        with self.assertRaisesRegex(
            UPGRADE.UpgradeError, "Target changed after planning: a.txt"
        ):
            UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual((target / "a.txt").read_bytes(), changed)
        self.assertFalse((target / "_starter-kit-files.json").exists())

    def test_apply_preserves_an_add_path_occupied_after_planning(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        concurrent = b"concurrent local file\n"
        (target / "new.txt").write_bytes(concurrent)

        with self.assertRaisesRegex(
            UPGRADE.UpgradeError, "Target changed after planning: new.txt"
        ):
            UPGRADE.apply_upgrade(manifest, files, target, plan, self.backup_directory)

        self.assertEqual(list(self.backup_directory.iterdir()), [])
        self.assertEqual((target / "new.txt").read_bytes(), concurrent)
        self.assertEqual((target / "a.txt").read_bytes(), self.base_files["a.txt"])
        self.assertEqual(
            (target / "merge.txt").read_bytes(), self.base_files["merge.txt"]
        )

    def test_apply_preserves_a_concurrently_modified_adoption_manifest(self):
        target = self.create_target()
        manifest, files, plan = self.load_plan(target)
        adoption_path = target / ".starter-kit-adoption.json"
        adoption_path.write_bytes(b'{"initial": true}\n')
        concurrent = b'{"concurrent": true}\n'
        real_write = UPGRADE.write_payload
        modified = False

        def modify_adoption_after_first_write(path, content, mode):
            nonlocal modified
            real_write(path, content, mode)
            if not modified and path != adoption_path:
                adoption_path.write_bytes(concurrent)
                modified = True

        with mock.patch.object(
            UPGRADE,
            "write_payload",
            side_effect=modify_adoption_after_first_write,
        ):
            with self.assertRaisesRegex(
                UPGRADE.UpgradeError,
                r"Target changed after planning: \.starter-kit-adoption\.json",
            ):
                UPGRADE.apply_upgrade(
                    manifest, files, target, plan, self.backup_directory
                )

        self.assertEqual(adoption_path.read_bytes(), concurrent)
        self.assertEqual((target / "a.txt").read_bytes(), self.base_files["a.txt"])
        self.assertFalse((target / "new.txt").exists())

    def test_restore_snapshot_reapplies_executable_mode(self):
        path = self.root / "restored.sh"
        snapshot = UPGRADE.FileSnapshot(b"#!/bin/sh\n", 0o751)

        with (
            mock.patch.object(UPGRADE, "write_payload") as write_mock,
            mock.patch.object(UPGRADE.os, "name", "posix"),
            mock.patch.object(Path, "chmod") as chmod_mock,
        ):
            UPGRADE.restore_snapshot(path, snapshot)

        write_mock.assert_called_once_with(path, snapshot.content, "100755")
        chmod_mock.assert_called_once_with(snapshot.mode)

    @unittest.skipIf(os.name == "nt", "POSIX file modes are unavailable on Windows")
    def test_failed_write_restores_exact_posix_mode(self):
        target = self.create_target()
        path = target / "a.txt"
        path.chmod(0o751)
        self.run_git(target, "add", "a.txt")
        self.run_git(target, "commit", "-m", "test: executable rollback baseline")
        manifest, files, plan = self.load_plan(target)
        real_write = UPGRADE.write_payload
        calls = 0

        def fail_third_write(destination, content, mode):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("synthetic write failure after executable update")
            real_write(destination, content, mode)

        with mock.patch.object(UPGRADE, "write_payload", side_effect=fail_third_write):
            with self.assertRaises(OSError):
                UPGRADE.apply_upgrade(
                    manifest, files, target, plan, self.backup_directory
                )

        self.assertEqual(path.read_bytes(), self.base_files["a.txt"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o751)

    def test_main_build_writes_a_detailed_release_log(self):
        output = self.root / "main-upgrade.zip"

        exit_code, stdout, stderr = self.run_main(
            [
                "build",
                "--base-package",
                str(self.base_package),
                "--new-package",
                str(self.new_package),
                "--output",
                str(output),
            ]
        )

        self.assertEqual(exit_code, 0)
        self.assertIn("Created cumulative upgrade package", stdout)
        self.assertRegex(
            stderr,
            r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} Log file: ",
        )
        log = self.single_log()
        self.assertRegex(
            log.name,
            r"^starter-kit-upgrade-v2\.0\.0-\d{8}-\d{6}\.log$",
        )
        content = self.assert_timestamped_log(log)
        self.assertIn("PHASE_START", content)
        self.assertIn("BASE_RELEASE=v1.0.0", content)
        self.assertIn("TARGET_RELEASE=v2.0.0", content)
        self.assertIn("path=a.txt action=INCLUDE_UPGRADE_PAYLOAD", content)
        self.assertIn("path=removed.txt action=PRESERVE_OBSOLETE_FILE", content)
        self.assertIn("UPDATE_STATUS=ARTIFACT_CREATED", content)
        self.assertIn("OPERATIONAL_COMPLIANCE=ARTIFACT_COMPLIANT", content)
        self.assertIn("EXACT_RELEASE_ALIGNMENT=NOT_APPLICABLE", content)
        self.assertIn("EXIT_CODE=0", content)

    def test_main_toolkit_logs_each_created_member(self):
        output = self.root / "toolkit-main.zip"

        exit_code, _, _ = self.run_main(
            [
                "toolkit",
                "--new-package",
                str(self.new_package),
                "--output",
                str(output),
            ]
        )

        self.assertEqual(exit_code, 0)
        content = self.assert_timestamped_log(self.single_log())
        self.assertIn("path=starter-kit-upgrade.py action=ADD_TOOLKIT_MEMBER", content)
        self.assertIn("path=packages/new.zip action=ADD_TOOLKIT_MEMBER", content)
        self.assertIn("path=README.md action=ADD_TOOLKIT_MEMBER", content)
        self.assertIn("archive=created-toolkit", content)

    def test_main_plan_preserves_json_stdout_and_logs_readiness(self):
        target = self.create_target()

        exit_code, stdout, _ = self.run_main(
            [
                "plan",
                "--upgrade-package",
                str(self.upgrade_package),
                "--target",
                str(target),
            ]
        )

        self.assertEqual(exit_code, 0)
        plan = json.loads(stdout)
        self.assertTrue(plan["applicable"])
        content = self.assert_timestamped_log(self.single_log())
        for path in sorted(self.new_files):
            self.assertIn(f"path={path}", content)
        self.assertIn("PLAN_STATUS=READY", content)
        self.assertIn("UPDATE_STATUS=NOT_APPLIED", content)
        self.assertIn("OPERATIONAL_COMPLIANCE=READY", content)
        self.assertIn("EXACT_RELEASE_ALIGNMENT=NOT_ALIGNED", content)

    def test_main_apply_logs_writes_rollback_and_double_verdict(self):
        target = self.create_target()

        exit_code, stdout, _ = self.run_main(
            [
                "apply",
                "--upgrade-package",
                str(self.upgrade_package),
                "--target",
                str(target),
                "--backup-directory",
                str(self.backup_directory),
            ]
        )

        self.assertEqual(exit_code, 0)
        result = json.loads(stdout)
        self.assertIn("backup", result)
        content = self.assert_timestamped_log(self.single_log())
        self.assertIn("action=SAVE_ROLLBACK_COPY", content)
        self.assertIn("path=a.txt action=UPDATE result=WRITTEN", content)
        self.assertIn("path=new.txt action=ADD result=WRITTEN", content)
        self.assertIn("path=.starter-kit-adoption.json", content)
        self.assertIn("ADOPTION_STATUS=CURRENT", content)
        self.assertIn("UPDATE_STATUS=SUCCEEDED", content)
        self.assertIn("OPERATIONAL_COMPLIANCE=COMPLIANT_WITH_FOLLOW_UP", content)
        self.assertIn("EXACT_RELEASE_ALIGNMENT=NOT_ALIGNED", content)

    def test_main_plan_logs_a_blocked_non_compliant_target(self):
        target = self.create_target()
        (target / "a.txt").write_text("locally changed\n", encoding="utf-8")
        self.run_git(target, "add", "a.txt")
        self.run_git(target, "commit", "-m", "test: diverge managed file")

        exit_code, stdout, _ = self.run_main(
            [
                "plan",
                "--upgrade-package",
                str(self.upgrade_package),
                "--target",
                str(target),
            ]
        )

        self.assertEqual(exit_code, 1)
        self.assertFalse(json.loads(stdout)["applicable"])
        content = self.assert_timestamped_log(self.single_log())
        self.assertIn("path=a.txt action=conflict-modified", content)
        self.assertIn("PLAN_STATUS=BLOCKED", content)
        self.assertIn("UPDATE_STATUS=NOT_APPLIED", content)
        self.assertIn("OPERATIONAL_COMPLIANCE=NON_COMPLIANT", content)
        self.assertIn("EXIT_CODE=1", content)

    def test_main_apply_failure_logs_automatic_restoration(self):
        target = self.create_target()
        before = (target / "a.txt").read_bytes()
        real_write = UPGRADE.write_payload
        calls = 0

        def fail_third_write(path, content, mode):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("synthetic journaled write failure")
            real_write(path, content, mode)

        with mock.patch.object(UPGRADE, "write_payload", side_effect=fail_third_write):
            exit_code, _, _ = self.run_main(
                [
                    "apply",
                    "--upgrade-package",
                    str(self.upgrade_package),
                    "--target",
                    str(target),
                    "--backup-directory",
                    str(self.backup_directory),
                ]
            )

        self.assertEqual(exit_code, 1)
        self.assertEqual((target / "a.txt").read_bytes(), before)
        self.assertFalse((target / "new.txt").exists())
        content = self.assert_timestamped_log(self.single_log())
        self.assertIn("WRITE_FAILURE detected", content)
        self.assertIn("action=ROLLBACK_RESTORE result=RESTORED", content)
        self.assertIn("EXCEPTION_TYPE=OSError", content)
        self.assertIn("UPDATE_STATUS=FAILED", content)
        self.assertIn("EXIT_CODE=1", content)

    def test_failure_after_release_resolution_is_finalized_in_log(self):
        output = self.root / "already-exists.zip"
        output.write_bytes(b"existing")

        exit_code, _, stderr = self.run_main(
            [
                "build",
                "--base-package",
                str(self.base_package),
                "--new-package",
                str(self.new_package),
                "--output",
                str(output),
            ]
        )

        self.assertEqual(exit_code, 1)
        self.assertIn("Error: Output already exists", stderr)
        content = self.assert_timestamped_log(self.single_log())
        self.assertIn("EXCEPTION_TYPE=UpgradeError", content)
        self.assertIn("TRACEBACK_BEGIN", content)
        self.assertIn("UPDATE_STATUS=FAILED", content)
        self.assertIn("OPERATIONAL_COMPLIANCE=NON_COMPLIANT", content)
        self.assertIn("EXIT_CODE=1", content)

    def test_dry_run_help_version_and_parser_errors_do_not_write_logs(self):
        output = self.root / "dry-run-upgrade.zip"

        exit_code, stdout, stderr = self.run_main(
            [
                "--dry-run",
                "build",
                "--base-package",
                str(self.base_package),
                "--new-package",
                str(self.new_package),
                "--output",
                str(output),
            ]
        )

        self.assertEqual(exit_code, 0)
        self.assertFalse(output.exists())
        self.assertEqual(stderr, "")
        self.assertFalse((self.root / "logs").exists())
        self.assertFalse(json.loads(stdout)["wouldWrite"])

        previous_directory = Path.cwd()
        try:
            os.chdir(self.root)
            for arguments in (["--help"], ["--version"], ["build"]):
                with self.subTest(arguments=arguments):
                    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                        with self.assertRaises(SystemExit):
                            UPGRADE.main(arguments)
        finally:
            os.chdir(previous_directory)
        self.assertFalse((self.root / "logs").exists())

        exit_code, _, _ = self.run_main(
            [
                "plan",
                "--upgrade-package",
                str(self.root / "missing.zip"),
                "--target",
                str(self.root),
            ]
        )
        self.assertEqual(exit_code, 1)
        self.assertFalse((self.root / "logs").exists())

    def test_log_name_collision_waits_for_the_next_second(self):
        logs = self.root / "logs"
        logs.mkdir()
        first = datetime(2026, 8, 2, 12, 34, 56).astimezone()
        second = datetime(2026, 8, 2, 12, 34, 57).astimezone()
        occupied = logs / "starter-kit-upgrade-v2.0.0-20260802-123456.log"
        occupied.write_text("existing\n", encoding="utf-8")
        previous_directory = Path.cwd()
        stderr = io.StringIO()
        try:
            os.chdir(self.root)
            with (
                mock.patch.object(
                    UPGRADE,
                    "local_now",
                    side_effect=[first] * 6 + [second] * 20,
                ),
                mock.patch.object(UPGRADE.time, "sleep") as sleep_mock,
            ):
                journal = UPGRADE.RunJournal("plan", ["plan"])
                created = journal.bind_target_release("v2.0.0")
                journal.set_outcome("NOT_APPLIED", "READY", "NOT_ALIGNED")
                with redirect_stderr(stderr):
                    journal.finalize(0)
        finally:
            os.chdir(previous_directory)

        self.assertEqual(
            created.name,
            "starter-kit-upgrade-v2.0.0-20260802-123457.log",
        )
        sleep_mock.assert_called()
        self.assertEqual(occupied.read_text(encoding="utf-8"), "existing\n")
        self.assertIn("2026-08-02 12:34:57 Log file:", stderr.getvalue())

    def test_journal_finalization_always_attempts_close(self):
        common = importlib.import_module("starter_kit_upgrade.common")
        for stage in ("summary", "write", "flush", "fsync", "close"):
            with self.subTest(stage=stage):
                error = OSError(f"failed {stage}")

                class FailingStream(io.StringIO):
                    close_attempted = False

                    def write(self, value):
                        if stage == "write":
                            raise error
                        return super().write(value)

                    def flush(self):
                        if stage == "flush":
                            raise error
                        return super().flush()

                    def fileno(self):
                        return 99

                    def close(self):
                        self.close_attempted = True
                        super().close()
                        if stage == "close":
                            raise error

                journal = UPGRADE.RunJournal("plan", ["plan"])
                stream = FailingStream()
                journal._stream = stream
                try:
                    with mock.patch.object(
                        common.os,
                        "fsync",
                        side_effect=error if stage == "fsync" else None,
                    ):
                        if stage == "summary":
                            journal.phase = mock.Mock(side_effect=error)
                        with self.assertRaises(OSError) as raised:
                            journal.finalize(0)
                    self.assertIs(raised.exception, error)
                    self.assertTrue(stream.close_attempted)
                    self.assertIsNone(journal._stream)
                finally:
                    io.StringIO.close(stream)

    def test_cli_journal_failures_preserve_business_error_and_interrupt(self):
        cli = importlib.import_module("starter_kit_upgrade.cli")

        class FailingJournal(UPGRADE.RunJournal):
            def record_exception(self, error):
                raise OSError("record unavailable")

            def finalize(self, exit_code):
                raise OSError("finalize unavailable")

        for business in (UPGRADE.UpgradeError("original failure"), KeyboardInterrupt()):
            with self.subTest(error=type(business).__name__):
                stdout = io.StringIO()
                stderr = io.StringIO()
                with (
                    mock.patch.object(cli, "build_upgrade", side_effect=business),
                    redirect_stdout(stdout),
                    redirect_stderr(stderr),
                ):
                    if isinstance(business, KeyboardInterrupt):
                        with self.assertRaises(KeyboardInterrupt) as raised:
                            cli.main(
                                [
                                    "build",
                                    "--base-package",
                                    "base.zip",
                                    "--new-package",
                                    "new.zip",
                                    "--output",
                                    "out.zip",
                                ],
                                journal_factory=FailingJournal,
                            )
                        self.assertIs(raised.exception, business)
                    else:
                        self.assertEqual(
                            cli.main(
                                [
                                    "build",
                                    "--base-package",
                                    "base.zip",
                                    "--new-package",
                                    "new.zip",
                                    "--output",
                                    "out.zip",
                                ],
                                journal_factory=FailingJournal,
                            ),
                            1,
                        )
                        self.assertIn("original failure", stderr.getvalue())
                self.assertEqual(stdout.getvalue(), "")
                self.assertIn("record unavailable", stderr.getvalue())
                self.assertIn("finalize unavailable", stderr.getvalue())
                self.assertTrue(
                    any("record unavailable" in n for n in business.__notes__)
                )
                self.assertTrue(
                    any("finalize unavailable" in n for n in business.__notes__)
                )

    def test_finalization_only_failure_returns_nonzero_after_applied_upgrade(self):
        target = self.create_target()

        class FailingJournal(UPGRADE.RunJournal):
            def finalize(self, exit_code):
                super().finalize(exit_code)
                raise OSError("finalize unavailable")

        with mock.patch.object(UPGRADE, "RunJournal", FailingJournal):
            exit_code, stdout, stderr = self.run_main(
                [
                    "apply",
                    "--upgrade-package",
                    str(self.upgrade_package),
                    "--target",
                    str(target),
                    "--backup-directory",
                    str(self.backup_directory),
                ]
            )
        self.assertEqual(exit_code, 1)
        self.assertIn("backup", json.loads(stdout))
        self.assertEqual((target / "a.txt").read_bytes(), b"new a\n")
        self.assertIn("apply", stderr)
        self.assertIn("finalize unavailable", stderr)
        self.assertNotIn("restoring", stderr)

    def test_finalization_interrupt_propagates_after_closing_journal(self):
        cli = importlib.import_module("starter_kit_upgrade.cli")
        target = self.create_target()
        previous_directory = Path.cwd()
        try:
            os.chdir(self.root)
            for interruption in (KeyboardInterrupt(), SystemExit(7)):
                with self.subTest(interruption=type(interruption).__name__):
                    stdout, stderr = io.StringIO(), io.StringIO()

                    class InterruptedJournal(UPGRADE.RunJournal):
                        def phase(self, name, state):
                            if name == "summary":
                                self.final_stream = self._stream
                                raise interruption
                            return super().phase(name, state)

                    journal = InterruptedJournal("plan", [])
                    with (
                        redirect_stdout(stdout),
                        redirect_stderr(stderr),
                        self.assertRaises(type(interruption)) as raised,
                    ):
                        cli.main(
                            [
                                "plan",
                                "--upgrade-package",
                                str(self.upgrade_package),
                                "--target",
                                str(target),
                            ],
                            journal_factory=lambda *_: journal,
                        )
                    self.assertIs(raised.exception, interruption)
                    self.assertTrue(journal.final_stream.closed)
                    self.assertIsNone(journal._stream)
                    self.assertTrue(json.loads(stdout.getvalue())["applicable"])
                    self.assertIn("journal finalization failed", stderr.getvalue())
        finally:
            os.chdir(previous_directory)

    def test_cli_journal_secondary_notes_reach_stderr_and_business_error(self):
        cli = importlib.import_module("starter_kit_upgrade.cli")
        common = importlib.import_module("starter_kit_upgrade.common")

        class FailingStream(io.StringIO):
            def flush(self):
                raise OSError("flush unavailable")

            def fileno(self):
                return 99

            def close(self):
                super().close()
                raise OSError("close unavailable")

        for business_failure in (False, True):
            for verbose in (False, True):
                with self.subTest(business=business_failure, verbose=verbose):
                    business = (
                        UPGRADE.UpgradeError("business failure")
                        if business_failure
                        else None
                    )
                    journal = UPGRADE.RunJournal("build", [])
                    stream = FailingStream()
                    journal._stream = stream
                    journal.phase = mock.Mock(
                        side_effect=OSError("summary unavailable")
                    )
                    arguments = (["--verbose"] if verbose else []) + [
                        "build",
                        "--base-package",
                        "base.zip",
                        "--new-package",
                        "new.zip",
                        "--output",
                        "out.zip",
                    ]
                    stdout, stderr = io.StringIO(), io.StringIO()
                    with (
                        mock.patch.object(
                            cli, "build_upgrade", return_value=0, side_effect=business
                        ),
                        mock.patch.object(
                            common.os, "fsync", side_effect=OSError("fsync unavailable")
                        ),
                        redirect_stdout(stdout),
                        redirect_stderr(stderr),
                    ):
                        if business_failure and verbose:
                            with self.assertRaises(UPGRADE.UpgradeError) as raised:
                                cli.main(arguments, journal_factory=lambda *_: journal)
                            self.assertIs(raised.exception, business)
                        else:
                            self.assertEqual(
                                cli.main(arguments, journal_factory=lambda *_: journal),
                                1,
                            )
                    self.assertTrue(stream.closed)
                    self.assertIsNone(journal._stream)
                    self.assertEqual(stdout.getvalue(), "")
                    for failure in ("summary", "flush", "fsync", "close"):
                        self.assertIn(f"{failure} unavailable", stderr.getvalue())
                        if business is not None:
                            self.assertTrue(
                                any(
                                    f"{failure} unavailable" in note
                                    for note in business.__notes__
                                )
                            )

    def test_dry_run_apply_preserves_target_backup_logs_and_cleans_merge_files(self):
        target = self.create_target()
        (target / "merge.txt").write_bytes(
            b"first base\nstable one\nstable two\nlast local\n"
        )
        self.run_git(target, "add", "merge.txt")
        self.run_git(target, "commit", "-m", "test: customize merge")
        before = {
            p.relative_to(target): p.read_bytes()
            for p in target.rglob("*")
            if p.is_file()
        }
        merge_tmp = self.root / "merge-tmp"
        merge_tmp.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(merge_tmp)):
            exit_code, stdout, stderr = self.run_main(
                [
                    "--dry-run",
                    "apply",
                    "--upgrade-package",
                    str(self.upgrade_package),
                    "--target",
                    str(target),
                    "--backup-directory",
                    str(self.backup_directory),
                ]
            )
        self.assertEqual(exit_code, 0)
        action = next(
            a for a in json.loads(stdout)["actions"] if a["path"] == "merge.txt"
        )
        self.assertEqual(action["action"], "merge")
        self.assertEqual(stderr, "")
        self.assertEqual(list(merge_tmp.iterdir()), [])
        self.assertEqual(list(self.backup_directory.iterdir()), [])
        self.assertFalse((self.root / "logs").exists())
        self.assertEqual(
            {
                p.relative_to(target): p.read_bytes()
                for p in target.rglob("*")
                if p.is_file()
            },
            before,
        )


if __name__ == "__main__":
    unittest.main()
