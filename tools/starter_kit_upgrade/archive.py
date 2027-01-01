"""Build and validate cumulative upgrade archives and toolkits."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
from typing import Any
import zipfile

from .common import (
    ADOPTION_PATH,
    BASE_PAYLOAD_PREFIX,
    FILES_MANIFEST_PATH,
    MAX_ARCHIVE_SIZE,
    MAX_ARCHIVE_MEMBERS,
    PAYLOAD_PREFIX,
    PROVENANCE_PATH,
    STARTER_MANIFEST_PATH,
    UPGRADE_MANIFEST_PATH,
    RunJournal,
    UpgradeError,
    canonical_sha256,
    content_metadata,
    load_json_bytes,
    log_archive_contents,
    log_managed_entries,
    parse_starter_manifest,
    sha256_bytes,
    sha256_file,
    starter_commit,
    starter_release_from_provenance,
    starter_release_tag,
    validate_relative_path,
    write_json,
)

TOOLKIT_MODULE_NAMES = (
    "__init__.py",
    "application.py",
    "archive.py",
    "cli.py",
    "common.py",
    "planning.py",
)

_RESERVED_STRATEGIES = {
    "AGENTS.md": "agent-rules",
    "BRANCH_RULES.md": "agent-rules",
    "CODING_RULES.md": "agent-rules",
    "COMMIT_RULES.md": "agent-rules",
    "DOCUMENTATION_RULES.md": "agent-rules",
    "LANGUAGE_RULES.md": "agent-rules",
    "RELEASE_RULES.md": "agent-rules",
    PROVENANCE_PATH: "agent-rules",
    STARTER_MANIFEST_PATH: "starter-kit-state",
    FILES_MANIFEST_PATH: "replace",
}
_RESERVED_PATHS = {path.casefold(): path for path in _RESERVED_STRATEGIES}

# Match only codecs loaded by zipfile. LZMA and Zstandard can be absent.
_ZIP_DATA_ERRORS: tuple[type[Exception], ...] = (
    zipfile.BadZipFile,
    EOFError,
    UnicodeDecodeError,
)
for _module, _name in (("zlib", "error"), ("lzma", "LZMAError"), ("zstd", "ZstdError")):
    _codec = getattr(zipfile, _module, None)
    if _codec is not None:
        _ZIP_DATA_ERRORS += (getattr(_codec, _name),)


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    try:
        return archive.read(info)
    except RuntimeError as error:
        if info.flag_bits & 1:
            reason = "Encrypted ZIP member"
        elif isinstance(error, NotImplementedError) or str(error).startswith(
            "Compression requires the (missing)"
        ):
            reason = "Unsupported ZIP compression or member format"
        else:
            raise
        raise UpgradeError(
            f"{reason}: {archive.filename} ({info.filename!r})"
        ) from error
    except OSError as error:
        # BZ2 reports invalid compressed data as an OSError with no errno.
        if info.compress_type != zipfile.ZIP_BZIP2 or error.errno is not None:
            raise
        raise UpgradeError(
            f"Invalid ZIP member: {archive.filename} ({info.filename!r})"
        ) from error


def read_archive(path: Path) -> dict[str, bytes]:
    if not path.is_file():
        raise UpgradeError(f"Archive does not exist: {path}")

    files: dict[str, bytes] = {}
    total_size = 0
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
            if len(members) > MAX_ARCHIVE_MEMBERS:
                raise UpgradeError("Archive exceeds the 10000-member safety limit.")
            seen: set[str] = set()
            regular_paths = set()
            for info in members:
                name = validate_relative_path(
                    info.orig_filename[:-1] if info.is_dir() else info.orig_filename
                )
                key = name.casefold()
                if key in seen:
                    raise UpgradeError(f"Duplicate archive path: {name}")
                seen.add(key)
                if not info.is_dir():
                    regular_paths.add(key)
                kind = stat.S_IFMT(info.external_attr >> 16)
                allowed_kind = stat.S_IFDIR if info.is_dir() else stat.S_IFREG
                if kind not in {0, allowed_kind}:
                    raise UpgradeError(f"Unsupported archive member type: {name}")
                total_size += info.file_size
                if total_size > MAX_ARCHIVE_SIZE:
                    raise UpgradeError("Archive expands beyond the safety limit.")
            for key in seen:
                if any(parent in regular_paths for parent in _parent_keys(key)):
                    raise UpgradeError(
                        f"Archive file is also a parent directory: {key}"
                    )
            for info in members:
                if not info.is_dir():
                    files[info.filename] = _read_member(archive, info)
    except NotImplementedError as error:
        raise UpgradeError(f"Unsupported ZIP format: {path}") from error
    except _ZIP_DATA_ERRORS as error:
        raise UpgradeError(f"Invalid ZIP archive: {path}") from error
    return files


def require_package_provenance(files: dict[str, bytes], label: str) -> dict[str, Any]:
    if PROVENANCE_PATH not in files:
        raise UpgradeError(f"{label} is missing {PROVENANCE_PATH}.")
    provenance = load_json_bytes(files[PROVENANCE_PATH], f"{label}/{PROVENANCE_PATH}")
    _validate_provenance(provenance, label)
    return provenance


def _validate_provenance(provenance: Any, label: str) -> None:
    if not isinstance(provenance, dict):
        raise UpgradeError(f"{label} has no provenance object.")
    for field in ("starterKit", "agentRules"):
        release = provenance.get(field)
        if (
            not isinstance(release, dict)
            or not isinstance(release.get("commit"), str)
            or not release["commit"]
        ):
            raise UpgradeError(f"{label} has no {field} commit provenance.")


def _validate_entry_policy(entry: dict[str, Any], path: str, schema: int) -> str:
    strategy = entry.get("strategy")
    allowed = {"agent-rules", "initialize-only", "merge", "replace"}
    if schema in {3, 4}:
        allowed.add("starter-kit-state")
    if not isinstance(strategy, str) or strategy not in allowed:
        raise UpgradeError(f"Invalid upgrade strategy for {path}: {strategy}")
    if path != _RESERVED_PATHS.get(path.casefold(), path):
        raise UpgradeError(f"Invalid case for reserved path: {path}")
    required = _RESERVED_STRATEGIES.get(path)
    if schema == 1 and required == "agent-rules" and strategy == "replace":
        # Schema 1 predates delegated rule ownership. Never replace local rules.
        strategy = "agent-rules"
    if required is not None or strategy in {"agent-rules", "starter-kit-state"}:
        if strategy != required:
            raise UpgradeError(f"Invalid upgrade strategy for {path}: {strategy}")
    mode = entry.get("mode", "100644")
    if not isinstance(mode, str) or mode not in {"100644", "100755"}:
        raise UpgradeError(f"Unsupported Git mode for {path}: {mode}")
    return strategy


def _validate_digest(value: Any, label: str, *, nullable: bool = False) -> None:
    if nullable and value is None:
        return
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value):
        raise UpgradeError(f"Invalid SHA-256 digest: {label}")


def _validate_content(
    content: bytes,
    entry: dict[str, Any],
    path: str,
    digest_field: str,
    kind_field: str = "contentKind",
) -> tuple[str, str]:
    kind, digest = content_metadata(content)
    if entry.get(kind_field) != kind:
        raise UpgradeError(f"Content kind mismatch: {path}")
    if entry.get(digest_field) != digest:
        raise UpgradeError(f"Canonical digest mismatch: {path}")
    return kind, digest


def validate_new_package(
    files: dict[str, bytes],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    provenance = require_package_provenance(files, "new package")
    if FILES_MANIFEST_PATH not in files:
        raise UpgradeError(f"New package is missing {FILES_MANIFEST_PATH}.")
    manifest = load_json_bytes(
        files[FILES_MANIFEST_PATH], f"new package/{FILES_MANIFEST_PATH}"
    )
    schema_version = manifest.get("schemaVersion")
    if (
        type(schema_version) is not int
        or schema_version not in {1, 2, 3}
        or not isinstance(manifest.get("files"), list)
    ):
        raise UpgradeError("Unsupported managed-file manifest schema.")

    managed: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_entry in manifest["files"]:
        if not isinstance(raw_entry, dict):
            raise UpgradeError("Managed-file entries must be JSON objects.")
        path = validate_relative_path(raw_entry.get("path"))
        if path.casefold() in seen or path not in files:
            raise UpgradeError(f"Invalid managed-file entry: {path}")
        seen.add(path.casefold())
        digest = raw_entry.get("sha256")
        if digest != sha256_bytes(files[path]):
            raise UpgradeError(f"Managed-file digest mismatch: {path}")
        strategy = _validate_entry_policy(raw_entry, path, schema_version)
        mode = raw_entry.get("mode", "100644")
        if schema_version >= 2:
            content_kind, canonical_digest = _validate_content(
                files[path], raw_entry, path, "canonicalSha256"
            )
        else:
            content_kind, canonical_digest = content_metadata(files[path])
        if strategy == "starter-kit-state":
            parse_starter_manifest(files[path], "new starter-kit manifest")
        managed.append(
            {
                "path": path,
                "sha256": digest,
                "canonicalSha256": canonical_digest,
                "contentKind": content_kind,
                "strategy": strategy,
                "mode": mode,
            }
        )
    return provenance, managed


def updated_agent_rules_provenance(
    local_content: bytes | None, new_content: bytes
) -> bytes:
    if local_content is None:
        raise UpgradeError(f"Target is missing {PROVENANCE_PATH}.")
    local_value = load_json_bytes(local_content, f"target {PROVENANCE_PATH}")
    if not isinstance(local_value.get("agentRules"), dict):
        raise UpgradeError(f"Target {PROVENANCE_PATH} has no agentRules object.")
    new_value = load_json_bytes(new_content, f"new {PROVENANCE_PATH}")
    for field in ("repository", "starterKit"):
        value = new_value.get(field)
        if not isinstance(value, dict):
            raise UpgradeError(f"New {PROVENANCE_PATH} has no {field} object.")
        local_value[field] = value
    return write_json(local_value)


def _publish_archive(temporary_path: Path, output_path: Path) -> None:
    try:
        if sys.platform == "win32":
            os.rename(temporary_path, output_path)
        else:
            # POSIX rename can overwrite an archive published by another process.
            os.link(temporary_path, output_path)
    except FileExistsError as error:
        raise UpgradeError(f"Output already exists: {output_path}") from error


def build_upgrade(args: argparse.Namespace, journal: RunJournal | None = None) -> int:
    if journal is not None:
        journal.phase("preflight", "START")
    base_path = args.base_package.resolve()
    new_path = args.new_package.resolve()
    output_path = args.output.resolve()
    if journal is not None:
        journal.write("INFO", "preflight", f"BASE_PACKAGE={base_path}")
        journal.write("INFO", "preflight", f"NEW_PACKAGE={new_path}")
        journal.write("INFO", "preflight", f"OUTPUT={output_path}")

    if journal is not None:
        journal.phase("archive-validation", "START")
    base_files = read_archive(base_path)
    new_files = read_archive(new_path)
    base_digest = sha256_file(base_path)
    new_digest = sha256_file(new_path)
    log_archive_contents(
        journal, "base-package", base_path, base_files, archive_sha256=base_digest
    )
    log_archive_contents(
        journal, "new-package", new_path, new_files, archive_sha256=new_digest
    )
    base_provenance = require_package_provenance(base_files, "base package")
    new_provenance, managed = validate_new_package(new_files)
    target_release = starter_release_tag(new_provenance, "New package")
    if journal is not None:
        journal.bind_target_release(target_release)
        journal.write(
            "INFO",
            "provenance",
            ("BASE_RELEASE=" + starter_release_tag(base_provenance, "Base package")),
        )
        journal.write(
            "INFO",
            "provenance",
            f"BASE_STARTER_COMMIT={starter_commit(base_provenance)}",
        )
        journal.write(
            "INFO",
            "provenance",
            f"TARGET_STARTER_COMMIT={starter_commit(new_provenance)}",
        )
        log_managed_entries(journal, managed)
        journal.phase("archive-validation", "END")

    if output_path.exists():
        raise UpgradeError(f"Output already exists: {output_path}")
    if output_path.parent == output_path or not output_path.parent.is_dir():
        raise UpgradeError("Upgrade output directory must already exist.")
    if journal is not None:
        journal.phase("preflight", "END")
        journal.phase("manifest-construction", "START")

    entries: list[dict[str, Any]] = []
    payload: dict[str, bytes] = {}
    managed_paths = {entry["path"] for entry in managed}
    inventory_kind, inventory_digest = content_metadata(new_files[FILES_MANIFEST_PATH])
    managed.append(
        {
            "path": FILES_MANIFEST_PATH,
            "sha256": sha256_bytes(new_files[FILES_MANIFEST_PATH]),
            "canonicalSha256": inventory_digest,
            "contentKind": inventory_kind,
            "strategy": "replace",
            "mode": "100644",
        }
    )
    for entry in sorted(managed, key=lambda item: item["path"]):
        path = entry["path"]
        payload_path = PAYLOAD_PREFIX + path
        payload[payload_path] = new_files[path]
        base_content = base_files.get(path)
        base_payload_path = None
        if (
            entry["strategy"] in {"merge", "starter-kit-state"}
            and base_content is not None
        ):
            base_payload_path = BASE_PAYLOAD_PREFIX + path
            payload[base_payload_path] = base_content
        base_content_kind, base_canonical_digest = (
            content_metadata(base_content) if base_content is not None else (None, None)
        )
        entries.append(
            {
                "path": path,
                "strategy": entry["strategy"],
                "mode": entry["mode"],
                "contentKind": entry["contentKind"],
                "baseContentKind": base_content_kind,
                "baseSha256": (
                    sha256_bytes(base_content) if base_content is not None else None
                ),
                "baseCanonicalSha256": base_canonical_digest,
                "newSha256": entry["sha256"],
                "newCanonicalSha256": entry["canonicalSha256"],
                "payload": payload_path,
                "basePayload": base_payload_path,
            }
        )
        if journal is not None:
            journal.write(
                "INFO",
                "file",
                (
                    f"path={path} action=INCLUDE_UPGRADE_PAYLOAD "
                    f"strategy={entry['strategy']} mode={entry['mode']} "
                    f"basePresent={base_content is not None} "
                    f"baseCanonicalSha256={base_canonical_digest} "
                    f"targetCanonicalSha256={entry['canonicalSha256']}"
                ),
            )

    obsolete = sorted(
        path
        for path in base_files
        if path not in managed_paths and path != FILES_MANIFEST_PATH
    )
    if journal is not None:
        for path in obsolete:
            journal.write(
                "INFO",
                "file",
                f"path={path} action=PRESERVE_OBSOLETE_FILE",
            )
    manifest = {
        "schemaVersion": 4,
        "base": {
            "archiveSha256": base_digest,
            "provenanceSha256": sha256_bytes(base_files[PROVENANCE_PATH]),
            "provenance": base_provenance,
        },
        "target": {
            "archiveSha256": new_digest,
            "provenanceSha256": sha256_bytes(new_files[PROVENANCE_PATH]),
            "provenance": new_provenance,
        },
        "entries": entries,
        "obsoletePaths": obsolete,
    }
    # Keep only the payload until it has been written, then verify from disk.
    del base_files, new_files, base_content
    if journal is not None:
        journal.write(
            "INFO",
            "manifest-construction",
            f"UPGRADE_ENTRIES={len(entries)}",
        )
        journal.write(
            "INFO",
            "manifest-construction",
            f"OBSOLETE_PATHS={len(obsolete)}",
        )
        journal.phase("manifest-construction", "END")

    if args.dry_run:
        print(
            json.dumps(
                {
                    "operation": "build",
                    "output": str(output_path),
                    "entries": len(entries),
                    "obsoletePaths": len(obsolete),
                    "wouldWrite": False,
                },
                indent=2,
            )
        )
        return 0

    if journal is not None:
        journal.phase("artifact-write", "START")
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=output_path.name + ".",
            suffix=".tmp",
            dir=output_path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
        with zipfile.ZipFile(
            temporary_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            archive.writestr(UPGRADE_MANIFEST_PATH, write_json(manifest))
            for path in sorted(payload):
                archive.writestr(path, payload.pop(path))
        if journal is not None:
            journal.phase("post-verification", "START")
        verified_manifest, verified_files = load_upgrade(temporary_path)
        if verified_manifest["target"]["provenance"] != new_provenance:
            raise UpgradeError("Created upgrade target provenance is inconsistent.")
        if journal is not None:
            journal.phase("post-verification", "END")
        _publish_archive(temporary_path, output_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()

    if journal is not None:
        journal.write(
            "INFO",
            "artifact-write",
            f"path={output_path} action=CREATE_UPGRADE_ARCHIVE",
        )
        journal.phase("artifact-write", "END")
    log_archive_contents(journal, "created-upgrade", output_path, verified_files)
    if journal is not None:
        journal.set_outcome("ARTIFACT_CREATED", "ARTIFACT_COMPLIANT", "NOT_APPLICABLE")
    print(f"Created cumulative upgrade package: {output_path}")
    return 0


def build_toolkit(args: argparse.Namespace, journal: RunJournal | None = None) -> int:
    if journal is not None:
        journal.phase("preflight", "START")
    package_path = args.new_package.resolve()
    output_path = args.output.resolve()
    if journal is not None:
        journal.write("INFO", "preflight", f"NEW_PACKAGE={package_path}")
        journal.write("INFO", "preflight", f"OUTPUT={output_path}")
        journal.phase("archive-validation", "START")
    package_files = read_archive(package_path)
    log_archive_contents(journal, "new-package", package_path, package_files)
    new_provenance, managed = validate_new_package(package_files)
    del package_files
    target_release = starter_release_tag(new_provenance, "New package")
    if journal is not None:
        journal.bind_target_release(target_release)
        journal.write(
            "INFO",
            "provenance",
            f"TARGET_STARTER_COMMIT={starter_commit(new_provenance)}",
        )
        log_managed_entries(journal, managed)
        journal.phase("archive-validation", "END")
    if output_path.exists():
        raise UpgradeError(f"Output already exists: {output_path}")
    if not output_path.parent.is_dir():
        raise UpgradeError("Toolkit output directory must already exist.")
    if journal is not None:
        journal.phase("preflight", "END")
    script_path = Path(__file__).resolve().parents[1] / "starter-kit-upgrade.py"
    package_root = Path(__file__).resolve().parent
    package_members = {
        f"starter_kit_upgrade/{name}": package_root / name
        for name in TOOLKIT_MODULE_NAMES
    }
    package_members["process_runner.py"] = package_root.parent / "process_runner.py"
    readme = f"""# Starter Kit Upgrade Toolkit

This toolkit contains:

- `starter-kit-upgrade.py`, the executable compatibility facade;
- `starter_kit_upgrade/`, the updater implementation package;
- `process_runner.py`, the shared bounded native-process helper;
- `packages/{package_path.name}`, the new complete starter-kit package.

Build a cumulative package by supplying the exact full package used to
initialize the target:

```text
python starter-kit-upgrade.py build --base-package BASE.zip --new-package packages/{package_path.name} --output UPGRADE.zip
```

Inspect a target before writing:

```text
python starter-kit-upgrade.py --dry-run plan --upgrade-package UPGRADE.zip --target REPOSITORY
```

Application additionally requires a clean repository, valid provenance, no
conflicts, and an existing backup directory outside the target.

Every non-dry-run command writes a detailed execution journal below `logs/` in
the current directory. The log filename identifies the target release and run
timestamp. Dry-run, help, version, and argument-parser exits do not write logs.
Dry-run leaves target files, output archives, and backups unchanged. Merge
checks may create temporary files, which are cleaned up, and require a writable
system temporary directory.
"""
    if args.dry_run:
        print(
            json.dumps(
                {
                    "operation": "toolkit",
                    "output": str(output_path),
                    "newPackage": str(package_path),
                    "wouldWrite": False,
                },
                indent=2,
            )
        )
        return 0

    if journal is not None:
        journal.phase("artifact-write", "START")
        journal.write(
            "INFO",
            "file",
            f"path={script_path.name} action=ADD_TOOLKIT_MEMBER source={script_path}",
        )
        for member, source in package_members.items():
            journal.write(
                "INFO",
                "file",
                f"path={member} action=ADD_TOOLKIT_MEMBER source={source}",
            )
        journal.write(
            "INFO",
            "file",
            (
                f"path=packages/{package_path.name} "
                f"action=ADD_TOOLKIT_MEMBER source={package_path}"
            ),
        )
        journal.write(
            "INFO",
            "file",
            "path=README.md action=ADD_TOOLKIT_MEMBER source=generated",
        )
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            prefix=output_path.name + ".",
            suffix=".tmp",
            dir=output_path.parent,
            delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
        with zipfile.ZipFile(temporary_path, "w") as archive:
            # ZipInfo uses the ZIP epoch instead of checkout or build timestamps.
            for member, source in (
                (script_path.name, script_path),
                *package_members.items(),
                (f"packages/{package_path.name}", package_path),
            ):
                info = zipfile.ZipInfo(member)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                with source.open("rb") as stream, archive.open(info, "w") as target:
                    shutil.copyfileobj(stream, target)
            archive.writestr(
                zipfile.ZipInfo("README.md"),
                readme.encode("utf-8"),
                zipfile.ZIP_DEFLATED,
            )
        if journal is not None:
            journal.phase("post-verification", "START")
        verified_files = read_archive(temporary_path)
        expected_members = {
            script_path.name,
            *package_members,
            f"packages/{package_path.name}",
            "README.md",
        }
        if set(verified_files) != expected_members:
            raise UpgradeError("Created toolkit contains unexpected members.")
        if verified_files[script_path.name] != script_path.read_bytes():
            raise UpgradeError("Created toolkit contains an invalid updater.")
        for member, source in package_members.items():
            if verified_files[member] != source.read_bytes():
                raise UpgradeError(
                    f"Created toolkit contains an invalid module: {member}"
                )
        if verified_files[f"packages/{package_path.name}"] != package_path.read_bytes():
            raise UpgradeError("Created toolkit contains an invalid full package.")
        if journal is not None:
            journal.phase("post-verification", "END")
        _publish_archive(temporary_path, output_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()
    if journal is not None:
        journal.write(
            "INFO",
            "artifact-write",
            f"path={output_path} action=CREATE_TOOLKIT_ARCHIVE",
        )
        journal.phase("artifact-write", "END")
    log_archive_contents(journal, "created-toolkit", output_path, verified_files)
    if journal is not None:
        journal.set_outcome("ARTIFACT_CREATED", "ARTIFACT_COMPLIANT", "NOT_APPLICABLE")
    print(f"Created upgrade toolkit: {output_path}")
    return 0


def _normalize_legacy_rules(
    entries: dict[str, dict[str, Any]], files: dict[str, bytes]
) -> None:
    # Older builders copied schema 1 strategies even into later upgrade formats.
    replacements = [
        path
        for path, entry in entries.items()
        if _RESERVED_STRATEGIES.get(path) == "agent-rules"
        and entry.get("strategy") == "replace"
    ]
    if not replacements:
        return
    diagnostic = f"Invalid upgrade strategy for {replacements[0]}: replace"
    payload = files.get(PAYLOAD_PREFIX + FILES_MANIFEST_PATH)
    if payload is None or FILES_MANIFEST_PATH not in entries:
        raise UpgradeError(diagnostic)
    inventory = load_json_bytes(payload, FILES_MANIFEST_PATH)
    version = inventory.get("schemaVersion")
    records = inventory.get("files")
    if type(version) is not int or version != 1 or not isinstance(records, list):
        raise UpgradeError(diagnostic)
    remaining = set(entries) - {FILES_MANIFEST_PATH}
    for record in records:
        if not isinstance(record, dict):
            raise UpgradeError(diagnostic)
        path = validate_relative_path(record.get("path"))
        if path not in remaining:
            raise UpgradeError(diagnostic)
        remaining.remove(path)
        entry = entries[path]
        if (
            record.get("sha256") != entry.get("newSha256")
            or record.get("mode", "100644") != entry.get("mode")
            or record.get("strategy") != entry.get("strategy")
        ):
            raise UpgradeError(diagnostic)
    if remaining:
        raise UpgradeError(diagnostic)
    for path in replacements:
        entries[path]["strategy"] = "agent-rules"


def load_upgrade(path: Path) -> tuple[dict[str, Any], dict[str, bytes]]:
    files = read_archive(path)
    if UPGRADE_MANIFEST_PATH not in files:
        raise UpgradeError(f"Upgrade package is missing {UPGRADE_MANIFEST_PATH}.")
    manifest = load_json_bytes(files[UPGRADE_MANIFEST_PATH], UPGRADE_MANIFEST_PATH)
    schema_version = manifest.get("schemaVersion")
    if (
        type(schema_version) is not int
        or schema_version not in {1, 2, 3, 4}
        or not isinstance(manifest.get("entries"), list)
    ):
        raise UpgradeError("Unsupported upgrade package schema.")
    for label in ("base", "target"):
        release = manifest.get(label)
        if not isinstance(release, dict):
            raise UpgradeError(f"Missing {label} release metadata.")
        for field in ("archiveSha256", "provenanceSha256"):
            _validate_digest(release.get(field), f"{label}.{field}")
        _validate_provenance(release.get("provenance"), label)
        starter_release_tag(release["provenance"], label)
    if not isinstance(manifest["target"]["provenance"].get("repository"), dict):
        raise UpgradeError("Target provenance has no repository object.")
    obsolete = manifest.get("obsoletePaths")
    if not isinstance(obsolete, list):
        raise UpgradeError("Invalid obsolete path inventory.")
    obsolete_keys = [validate_relative_path(item).casefold() for item in obsolete]
    if len(set(obsolete_keys)) != len(obsolete_keys):
        raise UpgradeError("Duplicate obsolete path.")
    seen: set[str] = set()
    entries: dict[str, dict[str, Any]] = {}
    for entry in manifest["entries"]:
        if not isinstance(entry, dict):
            raise UpgradeError("Upgrade entries must be JSON objects.")
        entry_path = validate_relative_path(entry.get("path"))
        key = entry_path.casefold()
        if key in seen or key == ADOPTION_PATH.casefold():
            raise UpgradeError(f"Duplicate or reserved upgrade target: {entry_path}")
        seen.add(key)
        entries[entry_path] = entry
    _normalize_legacy_rules(entries, files)
    for entry_path, entry in entries.items():
        _validate_upgrade_entry(entry, entry_path, schema_version, files)
        if entry["strategy"] == "starter-kit-state":
            starter_release_from_provenance(manifest["base"]["provenance"])
    for key in seen:
        if any(parent in seen for parent in _parent_keys(key)):
            raise UpgradeError(f"Overlapping upgrade target: {key}")
    provenance_payload = files.get(PAYLOAD_PREFIX + PROVENANCE_PATH)
    if provenance_payload is None or PROVENANCE_PATH.casefold() not in seen:
        raise UpgradeError("Upgrade package is missing its target provenance payload.")
    if (
        sha256_bytes(provenance_payload) != manifest["target"]["provenanceSha256"]
        or load_json_bytes(provenance_payload, "target provenance")
        != manifest["target"]["provenance"]
    ):
        raise UpgradeError("Target provenance payload does not match release metadata.")
    return manifest, files


def _parent_keys(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:index]) for index in range(1, len(parts))]


def _validate_upgrade_entry(
    entry: dict[str, Any], path: str, schema: int, files: dict[str, bytes]
) -> None:
    required = {"path", "strategy", "mode", "baseSha256", "newSha256", "payload"}
    if schema >= 2:
        required.update(
            {"contentKind", "baseCanonicalSha256", "newCanonicalSha256", "basePayload"}
        )
    if schema == 4:
        required.add("baseContentKind")
    if not required.issubset(entry):
        raise UpgradeError(f"Missing upgrade entry fields: {path}")
    entry["strategy"] = _validate_entry_policy(entry, path, schema)
    _validate_digest(entry["baseSha256"], f"{path}.baseSha256", nullable=True)
    _validate_digest(entry["newSha256"], f"{path}.newSha256")
    payload = validate_relative_path(entry["payload"])
    if payload != PAYLOAD_PREFIX + path or payload not in files:
        raise UpgradeError(f"Missing upgrade payload for {path}.")
    if sha256_bytes(files[payload]) != entry["newSha256"]:
        raise UpgradeError(f"Upgrade payload digest mismatch: {path}")
    if entry["strategy"] == "starter-kit-state":
        parse_starter_manifest(files[payload], "new starter-kit manifest")
    if schema == 1:
        return
    _validate_content(files[payload], entry, path, "newCanonicalSha256")
    _validate_digest(
        entry["baseCanonicalSha256"], f"{path}.baseCanonicalSha256", nullable=True
    )
    if (entry["baseSha256"] is None) != (entry["baseCanonicalSha256"] is None):
        raise UpgradeError(f"Inconsistent base digests: {path}")
    if schema == 4:
        base_kind = entry["baseContentKind"]
        if base_kind is not None and (
            not isinstance(base_kind, str) or base_kind not in {"text", "binary"}
        ):
            raise UpgradeError(f"Invalid base content kind: {path}")
        if (base_kind is None) != (entry["baseSha256"] is None):
            raise UpgradeError(f"Inconsistent base content kind: {path}")
        if base_kind == "binary" and (
            entry["baseCanonicalSha256"] != entry["baseSha256"]
        ):
            raise UpgradeError(f"Inconsistent binary base digests: {path}")
    base_payload = entry["basePayload"]
    needs_base = entry["strategy"] in {"merge", "starter-kit-state"} and (
        entry["baseSha256"] is not None
    )
    if base_payload is None:
        if needs_base:
            raise UpgradeError(f"Missing base payload for {path}.")
        return
    base_payload = validate_relative_path(base_payload)
    if base_payload != BASE_PAYLOAD_PREFIX + path or base_payload not in files:
        raise UpgradeError(f"Missing base payload for {path}.")
    if sha256_bytes(files[base_payload]) != entry["baseSha256"]:
        raise UpgradeError(f"Base payload digest mismatch: {path}")
    if schema == 4:
        _validate_content(
            files[base_payload], entry, path, "baseCanonicalSha256", "baseContentKind"
        )
    else:
        try:
            base_digest = canonical_sha256(files[base_payload], entry["contentKind"])
        except UnicodeDecodeError as error:
            raise UpgradeError(f"Invalid base text payload: {path}") from error
        if base_digest != entry["baseCanonicalSha256"]:
            raise UpgradeError(f"Base canonical digest mismatch: {path}")
    if entry["strategy"] == "starter-kit-state":
        parse_starter_manifest(files[base_payload], "base starter-kit manifest")


__all__ = [
    "TOOLKIT_MODULE_NAMES",
    "build_toolkit",
    "build_upgrade",
    "load_upgrade",
    "read_archive",
    "require_package_provenance",
    "updated_agent_rules_provenance",
    "validate_new_package",
]
