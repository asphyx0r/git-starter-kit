"""Apply verified upgrade plans with rollback protection."""

from __future__ import annotations

import os
from pathlib import Path
import stat
import sys
import tempfile
from typing import Any, Callable, NamedTuple
import zipfile

from .archive import _publish_archive, updated_agent_rules_provenance
from .common import (
    ADOPTION_PATH,
    PROVENANCE_PATH,
    STARTER_MANIFEST_PATH,
    FileSnapshot,
    RunJournal,
    UpgradeError,
    canonical_sha256,
    content_metadata,
    parse_starter_manifest,
    reject_link_or_reparse_point,
    sha256_bytes,
    sha256_file,
    write_json,
)
from .planning import (
    merge_text_payload,
    run_git,
    target_path,
    updated_starter_manifest,
)


class _RollbackState(NamedTuple):
    original: FileSnapshot | None
    expected: FileSnapshot


def _verify_rollback_archive(path: Path, saved: list[str], manifest: bytes) -> None:
    expected = ["files/" + relative for relative in saved] + ["rollback-manifest.json"]
    try:
        with zipfile.ZipFile(path) as archive:
            if (
                archive.namelist() != expected
                or archive.read("rollback-manifest.json") != manifest
                or archive.testzip() is not None
            ):
                raise UpgradeError("Invalid rollback archive contents.")
    except zipfile.BadZipFile as error:
        raise UpgradeError("Invalid rollback archive.") from error


def create_rollback_archive(
    root: Path,
    backup_directory: Path,
    actions: list[dict[str, Any]],
    journal: RunJournal | None = None,
) -> Path:
    if journal is not None:
        journal.phase("rollback", "START")
    backup_root = backup_directory.resolve()
    target_root = root.resolve()
    if not backup_root.is_dir():
        raise UpgradeError(f"Backup directory does not exist: {backup_root}")
    try:
        backup_root.relative_to(target_root)
    except ValueError:
        pass
    else:
        raise UpgradeError("Backup directory must stay outside the target.")

    name = f"{root.name}-starter-upgrade-{os.getpid()}.zip"
    backup_path = backup_root / name
    if backup_path.exists():
        raise UpgradeError(f"Backup already exists: {backup_path}")
    saved: list[str] = []
    created: list[str] = []
    with tempfile.TemporaryDirectory(dir=backup_root) as staging:
        temporary = Path(staging) / "rollback.tmp"
        with zipfile.ZipFile(
            temporary, "x", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for action in actions:
                relative = action["path"]
                existing = target_path(root, relative)
                if action["action"] in {"merge", "update"}:
                    if not existing.is_file():
                        raise UpgradeError(f"Target changed after planning: {relative}")
                    archive.write(existing, "files/" + relative)
                    saved.append(relative)
                    operation = "SAVE_ROLLBACK_COPY"
                elif action["action"] == "add":
                    if existing.exists():
                        raise UpgradeError(f"Target changed after planning: {relative}")
                    created.append(relative)
                    operation = "RECORD_ROLLBACK_DELETE"
                else:
                    continue
                if journal is not None:
                    journal.write(
                        "INFO",
                        "file",
                        f"path={relative} action={operation} rollback={backup_path}",
                    )
            manifest = write_json(
                {
                    "schemaVersion": 2,
                    "savedPaths": saved,
                    "createdPaths": created,
                }
            )
            archive.writestr("rollback-manifest.json", manifest)
        _verify_rollback_archive(temporary, saved, manifest)
        _publish_archive(temporary, backup_path)
    if journal is not None:
        journal.write(
            "INFO",
            "rollback",
            (
                f"ROLLBACK_ARCHIVE={backup_path} saved={len(saved)} "
                f"created={len(created)} sha256={sha256_file(backup_path)}"
            ),
        )
        journal.phase("rollback", "END")
    return backup_path


def _payload_permissions(mode: str) -> int:
    return 0o755 if mode == "100755" else 0o644


def write_payload(path: Path, content: bytes, mode: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=path.name + ".", suffix=".tmp", dir=path.parent
    )
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name != "nt":
            temporary.chmod(_payload_permissions(mode))
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def snapshot_file(path: Path) -> FileSnapshot | None:
    for ancestor in reversed((path, *path.parents)):
        reject_link_or_reparse_point(ancestor)
    if not path.exists():
        return None
    if not path.is_file():
        raise UpgradeError(f"Target path is not a regular file: {path}")
    with path.open("rb") as stream:
        content = stream.read()
        mode = stat.S_IMODE(os.fstat(stream.fileno()).st_mode)
    return FileSnapshot(content=content, mode=mode)


def require_planned_file_state(
    path: Path,
    action: dict[str, Any],
    entry: dict[str, Any],
    schema_version: int,
) -> FileSnapshot | None:
    snapshot = snapshot_file(path)
    digest_field = (
        "localRawSha256" if "localRawSha256" in action else "localCanonicalSha256"
    )
    actual_digest = None
    if snapshot is not None:
        try:
            actual_digest = (
                canonical_sha256(snapshot.content, entry.get("contentKind", "binary"))
                if schema_version >= 2 and digest_field == "localCanonicalSha256"
                else sha256_bytes(snapshot.content)
            )
        except UnicodeDecodeError as error:
            raise UpgradeError(
                f"Target changed after planning: {action['path']}"
            ) from error
    if actual_digest != action.get(digest_field):
        raise UpgradeError(f"Target changed after planning: {action['path']}")
    if os.name != "nt" and "localMode" in action:
        actual_mode = snapshot.mode if snapshot is not None else None
        if actual_mode != action["localMode"]:
            raise UpgradeError(f"Target changed after planning: {action['path']}")
    return snapshot


def restore_snapshot(
    path: Path,
    snapshot: FileSnapshot,
    *,
    payload_writer: Callable[[Path, bytes, str], None] | None = None,
) -> None:
    git_mode = "100755" if snapshot.mode & 0o111 else "100644"
    writer = write_payload if payload_writer is None else payload_writer
    writer(path, snapshot.content, git_mode)
    if os.name != "nt":
        path.chmod(snapshot.mode)


def apply_upgrade(
    manifest: dict[str, Any],
    files: dict[str, bytes],
    root: Path,
    plan: dict[str, Any],
    backup_directory: Path,
    journal: RunJournal | None = None,
    *,
    payload_writer: Callable[[Path, bytes, str], None] | None = None,
) -> Path:
    writer = write_payload if payload_writer is None else payload_writer
    if not plan["applicable"]:
        raise UpgradeError("Upgrade is not applicable; inspect the plan.")
    changes = [
        action
        for action in plan["actions"]
        if action["action"] in {"add", "merge", "update"}
    ]
    adoption_path = target_path(root, ADOPTION_PATH)
    adoption_snapshot = snapshot_file(adoption_path)
    adoption_action = {
        "path": ADOPTION_PATH,
        "action": "update" if adoption_snapshot is not None else "add",
    }
    backup_path = create_rollback_archive(
        root,
        backup_directory,
        changes + [adoption_action],
        journal,
    )
    if snapshot_file(adoption_path) != adoption_snapshot:
        raise UpgradeError(f"Target changed after planning: {ADOPTION_PATH}")
    states: dict[str, _RollbackState] = {}
    try:
        if journal is not None:
            journal.phase("target-write", "START")
        entries = {entry["path"]: entry for entry in manifest["entries"]}
        for action in changes:
            relative = action["path"]
            destination = target_path(root, relative)
            entry = entries[relative]
            original = require_planned_file_state(
                destination,
                action,
                entry,
                int(manifest.get("schemaVersion", 1)),
            )
            local_content = original.content if original is not None else None
            content = files[entry["payload"]]
            if action.get("modeOnly", False):
                assert original is not None
                content = original.content
            elif action["action"] == "merge":
                base_payload = entry.get("basePayload")
                if not isinstance(base_payload, str) or local_content is None:
                    raise UpgradeError(f"Missing merge baseline for {relative}.")
                merged_content = merge_text_payload(
                    local_content,
                    files[base_payload],
                    content,
                )
                if merged_content is None:
                    raise UpgradeError(f"Merge became conflicted for {relative}.")
                content = merged_content
            elif entry["strategy"] == "starter-kit-state":
                content = updated_starter_manifest(
                    local_content,
                    manifest["base"]["provenance"],
                    content,
                )
            elif entry["strategy"] == "agent-rules" and relative == PROVENANCE_PATH:
                content = updated_agent_rules_provenance(local_content, content)
            expected_mode = _payload_permissions(entry["mode"])
            if action.get("modeOnly", False):
                assert original is not None
                expected_mode = (
                    original.mode | 0o111
                    if entry["mode"] == "100755"
                    else original.mode & ~0o111
                )
            states[relative] = _RollbackState(
                original, FileSnapshot(content, expected_mode)
            )
            if action.get("modeOnly", False):
                destination.chmod(expected_mode)
                if bool(destination.stat().st_mode & stat.S_IXUSR) != (
                    entry["mode"] == "100755"
                ):
                    raise UpgradeError(f"Executable mode was not applied: {relative}")
            else:
                writer(destination, content, entry["mode"])
            if journal is not None:
                written_kind, written_canonical_digest = content_metadata(content)
                written_mode = (
                    stat.S_IMODE(destination.stat().st_mode)
                    if os.name != "nt"
                    else None
                )
                journal.write(
                    "INFO",
                    "file",
                    (
                        f"path={relative} action={action['action'].upper()} "
                        f"result=WRITTEN mode={entry['mode']} "
                        f"modeOnly={action.get('modeOnly', False)} "
                        f"localMode={written_mode} "
                        f"contentKind={written_kind} size={len(content)} "
                        f"sha256={sha256_bytes(content)} "
                        f"canonicalSha256={written_canonical_digest}"
                    ),
                )

        head = run_git(root, "rev-parse", "HEAD")
        if head.returncode != 0:
            raise UpgradeError("Unable to resolve the target Git commit.")
        accepted_files: dict[str, str] = {}
        for entry in manifest["entries"]:
            if entry["strategy"] != "merge":
                continue
            destination = target_path(root, entry["path"])
            if not destination.is_file():
                continue
            try:
                current_digest = canonical_sha256(
                    destination.read_bytes(), entry.get("contentKind", "binary")
                )
            except UnicodeDecodeError as error:
                raise UpgradeError(
                    f"Invalid UTF-8 text in target file: {entry['path']}"
                ) from error
            if current_digest != entry.get("newCanonicalSha256"):
                accepted_files[entry["path"]] = current_digest
        next_adoption = {
            "schemaVersion": 2,
            "baseArchiveSha256": manifest["target"]["archiveSha256"],
            "starterKit": manifest["target"]["provenance"]["starterKit"],
            "repositoryCommit": head.stdout.strip(),
            "acceptedFiles": accepted_files,
        }
        starter_manifest_path = target_path(root, STARTER_MANIFEST_PATH)
        if starter_manifest_path.is_file():
            starter_manifest = parse_starter_manifest(
                starter_manifest_path.read_bytes(),
                str(starter_manifest_path),
            )
            next_adoption["starterKitSource"] = starter_manifest["source"]
        if snapshot_file(adoption_path) != adoption_snapshot:
            raise UpgradeError(f"Target changed after planning: {ADOPTION_PATH}")
        adoption_content = write_json(next_adoption)
        states[ADOPTION_PATH] = _RollbackState(
            adoption_snapshot,
            FileSnapshot(adoption_content, _payload_permissions("100644")),
        )
        writer(target_path(root, ADOPTION_PATH), adoption_content, "100644")
        if journal is not None:
            adoption_content = adoption_path.read_bytes()
            journal.write(
                "INFO",
                "file",
                (
                    f"path={ADOPTION_PATH} action={adoption_action['action'].upper()} "
                    f"result=WRITTEN size={len(adoption_content)} "
                    f"sha256={sha256_bytes(adoption_content)}"
                ),
            )
            journal.phase("target-write", "END")
    except BaseException as error:
        if journal is not None:
            try:
                journal.write(
                    "ERROR",
                    "rollback",
                    "WRITE_FAILURE detected; restoring in-memory originals",
                )
            except BaseException as journal_error:
                _report_rollback_issue(
                    error, f"Rollback journal unavailable: {journal_error}"
                )
                journal = None
        failures = _restore_originals(root, states, writer, journal, error)
        if failures:
            diagnostic = (
                f"Rollback incomplete; retained archive: {backup_path}\n"
                + "\n".join(failures)
            )
            _report_rollback_issue(error, diagnostic)
            if journal is not None:
                try:
                    journal.write("ERROR", "rollback", diagnostic)
                except BaseException as journal_error:
                    _report_rollback_issue(
                        error, f"Rollback journal unavailable: {journal_error}"
                    )
        raise
    return backup_path


def _report_rollback_issue(error: BaseException, diagnostic: str) -> None:
    error.add_note(diagnostic)
    try:
        print(diagnostic, file=sys.stderr)
    except BaseException as diagnostic_error:
        error.add_note(f"Rollback diagnostics unavailable: {diagnostic_error}")


def _same_file_state(
    actual: FileSnapshot | None, expected: FileSnapshot | None
) -> bool:
    if actual is None or expected is None:
        return actual is expected
    return actual.content == expected.content and (
        os.name == "nt" or actual.mode == expected.mode
    )


def _restore_originals(
    root: Path,
    states: dict[str, _RollbackState],
    writer: Callable[[Path, bytes, str], None],
    journal: RunJournal | None,
    primary_error: BaseException,
) -> list[str]:
    failures = []
    for relative, state in reversed(list(states.items())):
        try:
            destination = target_path(root, relative)
            current = snapshot_file(destination)
            if _same_file_state(current, state.original):
                continue
            if not _same_file_state(current, state.expected):
                raise UpgradeError(
                    f"Concurrent change preserved during rollback: {relative}"
                )
            snapshot = state.original
            if snapshot is None:
                destination.unlink()
            else:
                restore_snapshot(
                    destination,
                    snapshot,
                    payload_writer=writer,
                )
        except BaseException as error:
            failures.append(f"{root / relative}: {type(error).__name__}: {error}")
            continue

        if journal is not None:
            try:
                message = (
                    f"path={relative} action=ROLLBACK_DELETE result=RESTORED"
                    if snapshot is None
                    else (
                        f"path={relative} action=ROLLBACK_RESTORE "
                        f"result=RESTORED mode={snapshot.mode:04o} "
                        f"sha256={sha256_bytes(snapshot.content)}"
                    )
                )
                journal.write("WARNING", "file", message)
            except BaseException as journal_error:
                _report_rollback_issue(
                    primary_error, f"Rollback journal unavailable: {journal_error}"
                )
                journal = None
    return failures


__all__ = [
    "apply_upgrade",
    "create_rollback_archive",
    "require_planned_file_state",
    "restore_snapshot",
    "snapshot_file",
    "write_payload",
]
