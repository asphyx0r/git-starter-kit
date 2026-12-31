from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
VALIDATOR = ROOT / "tools/repository-audit/workflow-contracts.py"
WORKFLOWS = (
    "release-package",
    "agent-rules-update",
    "repository-audit",
    "guarded-pull-request-merge",
    "release-artifacts",
)


def resolve_bash():
    if sys.platform == "win32":
        git = shutil.which("git")
        if git:
            for parent in Path(git).parents:
                candidate = parent / "bin/bash.exe"
                if candidate.is_file():
                    return str(candidate)
        raise FileNotFoundError(
            "Git Bash executable was not found in the Git installation."
        )
    return shutil.which("bash") or "bash"


BASH = resolve_bash()


class WorkflowContractTests(unittest.TestCase):
    def test_bash_resolution_uses_path_and_verified_git_layout_fallback(self):
        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(shutil, "which", return_value="/chosen/bash"),
        ):
            self.assertEqual(resolve_bash(), "/chosen/bash")
        with tempfile.TemporaryDirectory() as temporary:
            installation = Path(temporary) / "Git"
            executable = installation / "bin/bash.exe"
            executable.parent.mkdir(parents=True)
            executable.write_bytes(b"owned resolver fixture")
            for layout in (
                "cmd/git.exe",
                "mingw64/bin/git.exe",
                "mingw64/libexec/git-core/git.exe",
            ):
                with (
                    self.subTest(layout=layout),
                    mock.patch.object(sys, "platform", "win32"),
                    mock.patch.object(
                        shutil,
                        "which",
                        side_effect={
                            "git": str(installation / layout),
                            "bash": "C:/Windows/System32/bash.exe",
                        }.get,
                    ),
                ):
                    self.assertEqual(resolve_bash(), str(executable))
            executable.unlink()
            with (
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.object(
                    shutil,
                    "which",
                    return_value=str(installation / "mingw64/bin/git.exe"),
                ),
                self.assertRaises(FileNotFoundError),
            ):
                resolve_bash()
        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(shutil, "which", return_value=None) as lookup,
        ):
            self.assertEqual(resolve_bash(), "bash")
            lookup.assert_called_once_with("bash")

    def test_cli_accepts_current_workflows(self):
        result = subprocess.run(
            [sys.executable, "-B", str(VALIDATOR)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def run_pin_preflight(self, root):
        return subprocess.run(
            [
                sys.executable,
                "-S",
                "-B",
                str(VALIDATOR),
                "--action-pins-only",
                "--repository-root",
                str(root),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    def test_action_pins_only_accepts_current_presentations_without_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workflows = root / ".github/workflows"
            shutil.copytree(ROOT / ".github/workflows", workflows)
            path = workflows / "release-artifacts.yml"
            expected = self.validator.ACTION_REFS["checkout"]
            content = path.read_text(encoding="utf-8")
            path.write_text(
                "# uses: actions/checkout@ignored\n"
                + content.replace(
                    f"uses: {expected}", f"'uses': \"{expected}\" # pinned"
                ),
                encoding="utf-8",
            )
            result = self.run_pin_preflight(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.validate("release-artifacts", self.validator.load_workflow(path))

    def test_action_pins_only_reports_reviewed_and_changed_refs_for_all_workflows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            workflows = root / ".github/workflows"
            shutil.copytree(ROOT / ".github/workflows", workflows)
            changed = "a" * 40
            expected_refs = {}
            for name in (*WORKFLOWS, "historical-release-repair"):
                path = workflows / f"{name}.yml"
                action = "setup-python" if name == "agent-rules-update" else "checkout"
                expected = self.validator.ACTION_REFS[action]
                content = path.read_text(encoding="utf-8")
                self.assertIn(expected, content)
                expected_refs[path.name] = expected
                path.write_text(
                    content.replace(expected, f"actions/{action}@{changed}", 1),
                    encoding="utf-8",
                )
            result = self.run_pin_preflight(root)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            for filename, expected in expected_refs.items():
                with self.subTest(filename=filename):
                    self.assertIn(filename, result.stderr)
                    self.assertIn(expected, result.stderr)
            self.assertIn(changed, result.stderr)
            self.assertIn("ACTION_REFS", result.stderr)
            self.assertIn("synchroniz", result.stderr.lower())
            with self.assertRaises(self.validator.ContractError):
                self.validate(
                    "release-artifacts",
                    self.validator.load_workflow(workflows / "release-artifacts.yml"),
                )

    def setUp(self):
        if self._testMethodName == "test_cli_accepts_current_workflows":
            return
        spec = importlib.util.spec_from_file_location("workflow_contracts", VALIDATOR)
        self.validator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.validator)
        self.registry = json.loads((ROOT / "tools/quality/versions.json").read_text())
        self.workflows = self.validator.applicable_workflows(ROOT)

    def read_workflow(self, name):
        if name == "release-package" and name not in self.workflows:
            self.skipTest("consumer package does not ship the source release workflow")
        return self.validator.load_workflow(ROOT / f".github/workflows/{name}.yml")

    def test_windows_hook_subset_is_mandatory(self):
        workflow = self.read_workflow("repository-audit")
        steps = workflow["jobs"]["compatibility-windows-heavy"]["steps"]
        expected_run = (
            "python tools/quality/coverage-artifacts.py shell --platform windows \\\n"
            '  --output "$RUNNER_TEMP/coverage/windows"'
        )
        matches = [
            step for step in steps if step.get("run", "").strip() == expected_run
        ]
        self.assertEqual(len(matches), 1)
        self.assertEqual(matches[0]["shell"], "bash")
        self.validate("repository-audit", workflow)
        steps.remove(matches[0])
        with self.assertRaises(self.validator.ContractError):
            self.validate("repository-audit", workflow)

    def validate(self, name, workflow):
        self.validator.validate_workflow(name, workflow, self.registry)

    def test_audit_contracts_have_independent_jobs_and_inputs(self):
        make = self.validator.repository_audit_contract
        first = make("20.0.0")
        second = make("24.0.0")
        self.assertEqual(first["env"]["NODE_VERSION"], "20.0.0")
        self.assertEqual(second["env"]["NODE_VERSION"], "24.0.0")
        expected = copy.deepcopy(first)
        steps = first["jobs"]["quality-linux"]["steps"]
        steps[0]["with"]["persist-credentials"] = True
        next(step for step in steps if "run" in step)["run"] = "exit 0"
        for job, contract in first["jobs"].items():
            if job != "quality-linux":
                self.assertEqual(contract, expected["jobs"][job])
            self.assertEqual(second["jobs"][job], expected["jobs"][job])
        self.assertEqual(make("20.0.0"), expected)

    def test_repeated_validation_checks_the_actual_coverage_command(self):
        workflow = self.read_workflow("repository-audit")
        self.validate("repository-audit", workflow)
        steps = workflow["jobs"]["repository-audit"]["steps"]
        gate = next(
            step for step in steps if "check-coverage.py" in step.get("run", "")
        )
        original = gate["run"]
        gate["run"] = "exit 0"
        with self.assertRaises(self.validator.ContractError):
            self.validate("repository-audit", workflow)
        gate["run"] = original
        self.validate("repository-audit", workflow)

    def test_separate_app_credentials_require_a_coordinated_contract_change(self):
        # Rehearse the proposed cutover in memory. Keep production validation strict.
        roles = (
            (
                "agent-rules-update",
                "publish",
                "agent-rules-proposal",
                "AGENT_RULES_PROPOSAL_APP",
            ),
            (
                "guarded-pull-request-merge",
                "guarded-merge",
                "guarded-merge",
                "GUARDED_MERGE_APP",
            ),
        )
        contracts = self.validator.CONTRACTS
        version = self.registry["policy"]["nodeCiVersion"]
        for name, job_id, environment, prefix in roles:
            with self.subTest(role=job_id):
                workflow = self.read_workflow(name)
                self.validate(name, workflow)
                expected = contracts[name](version)
                for source in (workflow, expected):
                    job = source["jobs"][job_id]
                    job["environment"] = environment
                    token = job["steps"][-2]
                    self.assertIn("create-github-app-token@", token["uses"])
                    token["with"]["client-id"] = "${{ vars." + prefix + "_CLIENT_ID }}"
                    token["with"]["private-key"] = (
                        "${{ secrets." + prefix + "_PRIVATE_KEY }}"
                    )
                with self.assertRaises(self.validator.ContractError):
                    self.validate(name, workflow)
                other = next(role for role in roles if role[0] != name)
                with mock.patch.dict(
                    contracts, {name: mock.Mock(return_value=expected)}
                ):
                    self.validate(name, workflow)
                    for key, value in (
                        ("private-key", ""),
                        ("private-key", "${{ secrets." + other[3] + "_PRIVATE_KEY }}"),
                        ("client-id", "${{ vars." + other[3] + "_CLIENT_ID }}"),
                        ("private-key", "${{ secrets.AGENT_RULES_APP_PRIVATE_KEY }}"),
                        ("repositories", "another-repository"),
                        ("permission-administration", "write"),
                    ):
                        changed = copy.deepcopy(workflow)
                        job = changed["jobs"][job_id]
                        job["steps"][-2]["with"][key] = value
                        with (
                            self.subTest(key=key),
                            self.assertRaises(self.validator.ContractError),
                        ):
                            self.validate(name, changed)
                    for boundary in ("environment", "ref", "precheck"):
                        changed = copy.deepcopy(workflow)
                        job = changed["jobs"][job_id]
                        if boundary == "environment":
                            job[boundary] = other[2]
                        elif boundary == "ref":
                            job["steps"][0]["with"]["ref"] = "main"
                        else:
                            del job["steps"][-3]
                        with (
                            self.subTest(boundary=boundary),
                            self.assertRaises(self.validator.ContractError),
                        ):
                            self.validate(name, changed)
                self.validate(name, self.read_workflow(name))

    def test_embedded_python_normalization_is_version_independent(self):
        script = (
            "python - <<'PY'\n"
            "def validate(value):\n    return value is None or value == []\n"
            "class Guard:\n    pass\nPY\n"
        )
        normalized = self.validator.normalize_script(script, "bash")
        self.assertEqual(
            hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            "7ad442647b6214a8af3119e7a0b3a493d00e6fda43e43ad974fb5f768e9e7069",
        )

    def test_eager_imports_keep_legacy_ast_fingerprint(self):
        script = (
            "python - <<'PY'\n"
            "import os\n"
            "import pathlib as paths\n"
            "from pathlib import Path as File\n"
            "from . import sibling\n"
            "from ..helpers import check as guard\n"
            "value = source\n"
            "del value\n"
            "[x for x in source]\n"
            "flag = False\n"
            "zero = 0\n"
            "PY\n"
        )
        normalized = self.validator.normalize_script(script, "bash")
        self.assertEqual(
            hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
            "41c38b5d8a764853f3a2b2eb8dd30b70a8af5328f104be74b9821463cb84b7bf",
        )

    def test_lazy_imports_cannot_replace_eager_imports(self):
        if "is_lazy" not in self.validator.ast.Import._fields:
            self.skipTest("lazy imports require Python 3.15")
        cases = (
            (
                "lazy import os",
                "14ed58f31361ceb434fdc2112069d5f8639a1b5dda863097e28e5a2d4acfd4d0",
            ),
            (
                "lazy from pathlib import Path",
                "64d817b8c8ae62129be158d2cbec9499da7bc973fb9c44bd168abf97dc8b1497",
            ),
            (
                "lazy from . import sibling",
                "59e8dc31cf80b12e6837a6ee99c674dee8acb7a9d35fbcb0e6859b3b4638d8cf",
            ),
        )
        for source, legacy_digest in cases:
            with self.subTest(source=source):
                with self.assertRaises(self.validator.ContractError):
                    self.validator.compare_contract(
                        {"run": f"python - <<'PY'\n{source}\nPY\n", "shell": "bash"},
                        {"run": f"sha256:{legacy_digest}", "shell": "bash"},
                        "lazy import",
                    )

    def test_audit_checks_exact_head_and_folded_project_results(self):
        workflow = self.read_workflow("repository-audit")
        self.assertIsNone(workflow["on"]["push"])
        self.assertIn("main", workflow["on"]["pull_request"]["branches"])
        self.assertIn("master", workflow["on"]["pull_request"]["branches"])
        for job_id in (
            "quality-linux",
            "compatibility-windows",
        ):
            job = workflow["jobs"][job_id]
            checkout = next(
                step
                for step in job["steps"]
                if "actions/checkout@" in step.get("uses", "")
            )
            self.assertEqual(
                checkout["with"]["ref"],
                "${{ github.event.pull_request.head.sha || github.sha }}",
            )
            self.assertIn(
                "Verify exact audit revision",
                [step.get("name") for step in job["steps"]],
            )
            self.assertIn(
                "python -B tools/project_validation.py --repository-root . --timeout 900",
                [step.get("run", "").strip() for step in job["steps"]],
            )
            names = [step.get("name") for step in job["steps"]]
            self.assertLess(
                names.index("Check quality declarations"),
                names.index("Install locked language toolchains"),
            )
        self.assertNotIn("project-linux", workflow["jobs"])
        self.assertNotIn("project-windows", workflow["jobs"])
        self.assertEqual(
            workflow["jobs"]["repository-audit"]["needs"],
            [
                "activation",
                "quality-linux",
                "compatibility-windows",
                "qualification",
                "quality-linux-heavy",
                "compatibility-windows-heavy",
            ],
        )
        self.validate("repository-audit", workflow)

    def test_windows_checks_workflow_contracts_with_python315(self):
        workflow = self.read_workflow("repository-audit")
        steps = workflow["jobs"]["compatibility-windows"]["steps"]
        setup = next(step for step in steps if step.get("id") == "python315")
        self.assertEqual(setup["with"]["python-version"], "3.15")
        self.assertFalse(setup["with"]["update-environment"])
        check = next(step for step in steps if "PYTHON315" in step.get("env", {}))
        self.assertIn("test_workflow_contracts.py", check["run"])
        self.assertLess(steps.index(setup), steps.index(check))
        self.validate("repository-audit", workflow)
        steps.remove(check)
        with self.assertRaises(self.validator.ContractError):
            self.validate("repository-audit", workflow)

    def test_windows_provisions_consumer_shell_tools(self):
        workflow = self.read_workflow("repository-audit")
        installation = next(
            step
            for step in workflow["jobs"]["compatibility-windows"]["steps"]
            if "install-external-tools.py" in step.get("run", "")
        )
        script = installation["run"]
        for required in (
            "--tool PSScriptAnalyzer",
            "--tool shellcheck",
            "--tool shfmt",
            "$env:GITHUB_PATH",
        ):
            self.assertIn(required, script)
            installation["run"] = script.replace(required, "")
            with self.assertRaises(self.validator.ContractError):
                self.validate("repository-audit", workflow)
            installation["run"] = script

    def test_windows_and_combined_coverage_are_required_for_source(self):
        workflow = self.read_workflow("repository-audit")
        windows = workflow["jobs"]["compatibility-windows-heavy"]["steps"]
        measurement = next(
            step
            for step in windows
            if step.get("name") == "Measure Windows Python coverage"
        )
        self.assertIn("coverage run", measurement["run"])
        self.assertIn("coverage-artifacts.py export", measurement["run"])
        aggregate = workflow["jobs"]["repository-audit"]["steps"]
        combination = next(
            step
            for step in aggregate
            if step.get("name") == "Require combined coverage"
        )
        self.assertIn("coverage-artifacts.py combine", combination["run"])
        self.assertIn("check-coverage.py", combination["run"])
        for steps, required in ((windows, measurement), (aggregate, combination)):
            position = steps.index(required)
            steps.remove(required)
            with self.assertRaises(self.validator.ContractError):
                self.validate("repository-audit", workflow)
            steps.insert(position, required)

    def test_cancellation_cannot_discard_release_evidence(self):
        workflow = self.read_workflow("repository-audit")
        for field, value in (
            ("cancel-in-progress", True),
            ("group", "repository-audit-${{ github.event_name }}-${{ github.run_id }}"),
        ):
            with self.subTest(field=field):
                original = workflow["concurrency"][field]
                workflow["concurrency"][field] = value
                with self.assertRaises(self.validator.ContractError):
                    self.validate("repository-audit", workflow)
                workflow["concurrency"][field] = original

    def test_optional_automation_jobs_gate_before_install_or_credentials(self):
        for name, job_id in (
            ("agent-rules-update", "prepare"),
            ("guarded-pull-request-merge", "guarded-merge"),
        ):
            workflow = self.read_workflow(name)
            gate = workflow["jobs"]["activation"]
            self.assertEqual(gate["permissions"], {"contents": "read"})
            self.assertNotIn("setup-", json.dumps(gate))
            self.assertNotIn("secrets.", json.dumps(gate))
            self.assertNotIn("npm ci", json.dumps(gate))
            job = workflow["jobs"][job_id]
            self.assertEqual(job["needs"], "activation")
            self.assertIn("needs.activation.outputs.enabled == 'true'", job["if"])
            self.assertEqual(
                job["steps"][0]["with"]["ref"],
                "${{ needs.activation.outputs.trusted_sha }}",
            )
            self.validate(name, workflow)

    def test_agent_sync_attaches_default_branch_at_the_trusted_commit(self):
        workflow = self.read_workflow("agent-rules-update")
        step = next(
            item
            for item in workflow["jobs"]["prepare"]["steps"]
            if item.get("id") == "resolve"
        )
        for branch in ("main", "master"):
            with (
                self.subTest(branch=branch),
                tempfile.TemporaryDirectory() as temporary,
            ):
                root = Path(temporary)

                def git(*args):
                    return subprocess.check_output(
                        ["git", *args], cwd=root, text=True, stderr=subprocess.PIPE
                    ).strip()

                git("init", "--quiet", "--initial-branch=fixture")
                commit = (
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "core.hooksPath=",
                    "commit",
                    "--quiet",
                    "--allow-empty",
                    "-m",
                    "fixture",
                )
                git(*commit)
                trusted = git("rev-parse", "HEAD")
                git(*commit)
                git("update-ref", f"refs/remotes/origin/{branch}", "HEAD")
                git("checkout", "--quiet", "--detach", trusted)
                resolver = root / "tools/repository-audit/agent-rules-transfer.sh"
                resolver.parent.mkdir(parents=True)
                resolver.write_text(
                    "#!/bin/bash\nset -euo pipefail\n"
                    'test "$(git symbolic-ref --short HEAD)" = "$TARGET_DEFAULT_BRANCH"\n'
                    'test "$(git rev-parse HEAD)" = "$TRUSTED_SHA"\n',
                    encoding="utf-8",
                    newline="\n",
                )
                for expected, success in (("0" * 40, False), (trusted, True)):
                    result = subprocess.run(
                        [BASH, "-c", step["run"]],
                        cwd=root,
                        env={
                            **os.environ,
                            "TARGET_DEFAULT_BRANCH": branch,
                            "TRUSTED_SHA": expected,
                        },
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode == 0, success, result.stderr)
                    self.assertEqual(git("rev-parse", "HEAD"), trusted)
                self.assertEqual(git("symbolic-ref", "--short", "HEAD"), branch)
        self.assertEqual(
            step["env"]["TRUSTED_SHA"], "${{ needs.activation.outputs.trusted_sha }}"
        )

    def test_push_audit_has_no_branch_tag_or_path_filters(self):
        workflow = self.read_workflow("repository-audit")
        self.assertIsNone(workflow["on"]["push"])
        self.assertEqual(workflow["on"]["pull_request"]["branches"], ["main", "master"])
        self.assertEqual(workflow["on"]["release"]["types"], ["published"])

    def test_reference_deletion_stops_before_metadata_or_checkout(self):
        resolve = self.read_workflow("repository-audit")["jobs"]["activation"]["steps"][
            0
        ]
        for ref_type, ref in (
            ("branch", "feature/finished"),
            ("branch", "codex/release-preflight-v1.0.0"),
            ("tag", "snapshot/finished"),
        ):
            with self.subTest(ref=ref), tempfile.TemporaryDirectory() as temporary:
                output = Path(temporary) / "outputs"
                marker = Path(temporary) / "forbidden-access"
                for name in ("gh", "python3"):
                    shim = Path(temporary) / name
                    shim.write_text(
                        '#!/usr/bin/env bash\nprintf access >> "$ACCESS_MARKER"\nexit 99\n'
                    )
                    shim.chmod(0o755)
                result = subprocess.run(
                    [BASH, "-c", resolve["run"]],
                    cwd=temporary,
                    env={
                        **os.environ,
                        "EVENT_NAME": "push",
                        "EVENT_DELETED": "true",
                        "REF_NAME": ref,
                        "REF_TYPE": ref_type,
                        "GITHUB_OUTPUT": str(output),
                        "GH_REPO": "invalid/no-metadata",
                        "ACCESS_MARKER": str(marker),
                        "PATH": temporary + os.pathsep + os.environ["PATH"],
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text(), "enabled=false\n")
                self.assertIn("no new commit", result.stdout)
                self.assertFalse(marker.exists())

    def test_dependency_audit_blocks_advisories_and_registry_errors(self):
        steps = self.read_workflow("repository-audit")["jobs"]["quality-linux"]["steps"]
        audits = [
            step
            for step in steps
            if "python tools/quality/npm-security.py audit" in step.get("run", "")
        ]
        self.assertEqual(
            len(audits), 1, "the locked npm toolchain needs a blocking audit"
        )
        step = audits[0]
        self.assertNotIn("continue-on-error", step)
        self.assertNotIn("if", step)
        for status, failed_call in ((0, 1), (1, 1), (42, 1), (1, 2), (42, 3)):
            with (
                self.subTest(status=status, failed_call=failed_call),
                tempfile.TemporaryDirectory() as temporary,
            ):
                arguments = Path(temporary) / "arguments"
                result = subprocess.run(
                    [
                        BASH,
                        "-c",
                        "calls=0\npython() { calls=$((calls+1)); "
                        'printf "%s\\n" "$*" >> "$AUDIT_ARGUMENTS"; '
                        'if [[ "$calls" == "$FAILED_CALL" ]]; then return "$AUDIT_EXIT"; fi; '
                        "return 0; }\n" + step["run"],
                    ],
                    env={
                        **os.environ,
                        "AUDIT_ARGUMENTS": str(arguments),
                        "AUDIT_EXIT": str(status),
                        "FAILED_CALL": str(failed_call),
                        "RUNNER_TEMP": temporary,
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(
                    arguments.read_text().splitlines()[0],
                    "tools/quality/npm-security.py audit",
                )
                self.assertEqual(
                    len(arguments.read_text().splitlines()),
                    failed_call if status else 3,
                    "failed audit must stop subsequent dependency checks",
                )

    def test_push_history_restores_missing_commit_without_moving_refs(self):
        step = self.read_workflow("repository-audit")["jobs"]["quality-linux"]["steps"][
            2
        ]
        self.assertEqual(step.get("timeout-minutes"), 2)
        with tempfile.TemporaryDirectory() as temporary:
            origin = Path(temporary) / "origin"
            checkout = Path(temporary) / "checkout"
            origin.mkdir()

            def git(root, *arguments):
                return subprocess.check_output(
                    ["git", *arguments], cwd=root, text=True, stderr=subprocess.PIPE
                ).strip()

            git(origin, "init", "--quiet", "--initial-branch=main")
            commit = (
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.com",
                "-c",
                "core.hooksPath=",
                "commit",
                "--quiet",
                "--allow-empty",
            )
            git(origin, *commit, "-m", "base")
            git(origin, "switch", "--quiet", "-c", "old")
            git(origin, *commit, "-m", "previous push")
            before = git(origin, "rev-parse", "HEAD")
            git(origin, "switch", "--quiet", "main")
            git(origin, *commit, "-m", "rewritten push")
            git(
                origin,
                "clone",
                "--quiet",
                "--no-local",
                "--single-branch",
                "--branch=main",
                str(origin),
                str(checkout),
            )
            missing = subprocess.run(
                ["git", "cat-file", "-e", before],
                cwd=checkout,
                capture_output=True,
                check=False,
            )
            self.assertNotEqual(missing.returncode, 0)
            head = git(checkout, "rev-parse", "HEAD")
            refs = git(checkout, "show-ref")
            config = (checkout / ".git/config").read_bytes()
            fetch_head = checkout / ".git/FETCH_HEAD"
            fetch_head.write_bytes(b"preserved previous fetch\n")
            previous_fetch = fetch_head.read_bytes()

            def run_step(sha):
                return subprocess.run(
                    [BASH, "-c", step["run"]],
                    cwd=checkout,
                    env={
                        **os.environ,
                        "EVENT_NAME": "push",
                        "BEFORE_SHA": sha,
                        "GH_TOKEN": "",
                        "GH_PROMPT_DISABLED": "1",
                        "GIT_TERMINAL_PROMPT": "0",
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=15,
                )

            restored = run_step(before)
            self.assertEqual(restored.returncode, 0, restored.stderr)
            git(checkout, "cat-file", "-e", before + "^{commit}")
            git(checkout, "diff", "--check", before + "..HEAD")
            self.assertEqual(git(checkout, "rev-parse", "HEAD"), head)
            self.assertEqual(git(checkout, "show-ref"), refs)
            self.assertEqual((checkout / ".git/config").read_bytes(), config)
            self.assertEqual(
                fetch_head.read_bytes() if fetch_head.exists() else None,
                previous_fetch,
            )
            git(
                checkout, "remote", "set-url", "origin", str(Path(temporary) / "absent")
            )
            self.assertEqual(run_step(before).returncode, 0)
            unavailable = run_step("f" * 40)
            self.assertNotEqual(unavailable.returncode, 0)
            self.assertEqual(git(checkout, "rev-parse", "HEAD"), head)
            self.assertEqual(git(checkout, "show-ref"), refs)

    def test_push_history_skips_other_events_and_rejects_invalid_sha(self):
        step = self.read_workflow("repository-audit")["jobs"]["quality-linux"]["steps"][
            2
        ]
        self.assertIn("run", step, "push history needs an explicit preparation step")
        for event, sha, success in (
            ("pull_request", "invalid", True),
            ("release", "invalid", True),
            ("workflow_dispatch", "invalid", True),
            ("push", "0" * 40, True),
            ("push", "", False),
            ("push", "--invalid-option", False),
            ("push", "main", False),
        ):
            with self.subTest(event=event, sha=sha):
                result = subprocess.run(
                    [
                        BASH,
                        "-c",
                        "git() { echo unexpected-git-access >&2; return 99; }\n"
                        + step["run"],
                    ],
                    env={**os.environ, "EVENT_NAME": event, "BEFORE_SHA": sha},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode == 0, success, result.stderr)
                self.assertNotIn("unexpected-git-access", result.stderr)

    def test_ordinary_audit_bootstraps_without_new_default_branch_runtime(self):
        gate = self.read_workflow("repository-audit")["jobs"]["activation"]
        resolve = gate["steps"][0]
        for event, ref, ref_type in (
            ("pull_request", "feature/bootstrap", "branch"),
            ("push", "main", "branch"),
            ("push", "master", "branch"),
            ("push", "feature/nested/name", "branch"),
            ("push", "v1.0.0", "tag"),
            ("push", "snapshot/nightly", "tag"),
            ("push", "codex/release-preflight-v1.0.0", "tag"),
            ("release", "v1.0.0", "tag"),
            ("workflow_dispatch", "main", "branch"),
        ):
            with (
                self.subTest(event=event, ref=ref),
                tempfile.TemporaryDirectory() as temporary,
            ):
                output = Path(temporary) / "outputs"
                marker = Path(temporary) / "forbidden-access"
                for name in ("gh", "python3"):
                    shim = Path(temporary) / name
                    shim.write_text(
                        '#!/usr/bin/env bash\nprintf access >> "$ACCESS_MARKER"\nexit 99\n'
                    )
                    shim.chmod(0o755)
                result = subprocess.run(
                    [BASH, "-c", resolve["run"]],
                    cwd=temporary,
                    env={
                        **os.environ,
                        "EVENT_NAME": event,
                        "EVENT_DELETED": "true" if event != "push" else "false",
                        "REF_NAME": ref,
                        "REF_TYPE": ref_type,
                        "GITHUB_OUTPUT": str(output),
                        "GH_REPO": "invalid/no-metadata",
                        "ACCESS_MARKER": str(marker),
                        "PATH": temporary + os.pathsep + os.environ["PATH"],
                    },
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text(), "enabled=true\n")
                self.assertFalse((Path(temporary) / "tools").exists())
                self.assertFalse(marker.exists())
        for step in gate["steps"][1:3]:
            self.assertEqual(step["if"], "steps.resolve.outputs.trusted_sha != ''")

    def test_selected_preflight_missing_trusted_runtime_fails_without_enabled_output(
        self,
    ):
        gate = self.read_workflow("repository-audit")["jobs"]["activation"]
        step = next(step for step in gate["steps"] if step.get("id") == "activation")
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "outputs"
            command = step["run"].replace(
                "python3", '"' + sys.executable.replace("\\", "/") + '"', 1
            )
            result = subprocess.run(
                [BASH, "-c", command],
                cwd=temporary,
                env={**os.environ, "EVENT_NAME": "push", "GITHUB_OUTPUT": str(output)},
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("automation_config.py", result.stderr)
            self.assertEqual(output.read_text(), "")

    def test_consumer_does_not_select_source_maintenance_tests(self):
        steps = self.read_workflow("repository-audit")["jobs"]["compatibility-windows"][
            "steps"
        ]
        for step in steps:
            if step.get("run", "").startswith(
                ("python -m coverage run", "bash tests/test_quality_pre_commit.sh")
            ):
                self.assertEqual(step["if"], "steps.scope.outputs.scope == 'source'")

    def test_aggregate_rejects_each_selected_failed_cancelled_or_skipped_result(self):
        step = self.read_workflow("repository-audit")["jobs"]["repository-audit"][
            "steps"
        ][0]
        successful = {
            **dict.fromkeys(step["env"], "success"),
            "DECISION": "full",
            "SCOPE": "source",
            "WINDOWS_SCOPE": "source",
        }
        for selected in step["env"]:
            for failure in ("failure", "cancelled", "skipped", ""):
                with self.subTest(selected=selected, failure=failure):
                    environment = dict(successful)
                    environment[selected] = failure
                    result = subprocess.run(
                        [BASH, "-c", step["run"]],
                        env={**os.environ, **environment},
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    self.assertNotEqual(result.returncode, 0)
        result = subprocess.run(
            [BASH, "-c", step["run"]],
            env={**os.environ, **successful},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_exact_revision_guard_rejects_merge_or_wrong_head(self):
        step = self.read_workflow("repository-audit")["jobs"]["quality-linux"]["steps"][
            1
        ]
        with tempfile.TemporaryDirectory() as temporary:
            subprocess.run(["git", "init", "--quiet", temporary], check=True)
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.com",
                    "-c",
                    "core.hooksPath=",
                    "commit",
                    "--quiet",
                    "--allow-empty",
                    "-m",
                    "fixture",
                ],
                cwd=temporary,
                check=True,
            )
            head = subprocess.check_output(
                ["git", "rev-parse", "HEAD"], cwd=temporary, text=True
            ).strip()
            for expected, success in (("0" * 40, False), (head, True)):
                result = subprocess.run(
                    [BASH, "-c", step["run"]],
                    cwd=temporary,
                    env={**os.environ, "AUDIT_COMMIT_SHA": expected},
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(result.returncode == 0, success, result.stderr)

    def test_mapping_order_indentation_comments_and_step_names_are_irrelevant(self):
        def reorder(value):
            if isinstance(value, dict):
                return {
                    key: reorder(item) for key, item in reversed(list(value.items()))
                }
            if isinstance(value, list):
                return [reorder(item) for item in value]
            return value

        for name in self.workflows:
            with self.subTest(workflow=name):
                workflow = reorder(self.read_workflow(name))
                for job in workflow["jobs"].values():
                    for step in job["steps"]:
                        step["name"] = "A descriptive replacement name"
                with tempfile.TemporaryDirectory() as temporary:
                    path = Path(temporary) / "workflow.yml"
                    path.write_text(
                        "# equivalent formatting\n"
                        + yaml.safe_dump(workflow, sort_keys=False, indent=4),
                        encoding="utf-8",
                    )
                    self.validate(name, self.validator.load_workflow(path))

    def test_fixture_loading_accepts_quoted_and_unquoted_event_keys(self):
        name = "repository-audit"
        content = (ROOT / f".github/workflows/{name}.yml").read_text(encoding="utf-8")
        for event_key in ('"on":', "on:"):
            with (
                self.subTest(event_key=event_key),
                tempfile.TemporaryDirectory() as temporary,
            ):
                fixture_root = Path(temporary)
                path = fixture_root / f".github/workflows/{name}.yml"
                path.parent.mkdir(parents=True)
                path.write_text(content.replace('"on":', event_key), encoding="utf-8")
                with mock.patch(f"{__name__}.ROOT", fixture_root):
                    workflow = self.read_workflow(name)
                self.assertIn("on", workflow)
                self.validate(name, workflow)

    def test_invalid_top_level_heredoc_indentation_is_not_normalized(self):
        for job_id, step_id in (("build", "seal"), ("publish", "verify")):
            with self.subTest(job=job_id):
                workflow = self.read_workflow("release-package")
                step = next(
                    step
                    for step in workflow["jobs"][job_id]["steps"]
                    if step.get("id") == step_id
                )
                match = re.search(r"<<'PY'\n(.*?)\nPY(?=\n|$)", step["run"], re.DOTALL)
                indented = "\n".join(
                    "    " + line for line in match.group(1).splitlines()
                )
                with self.assertRaises(IndentationError):
                    compile(indented, "<workflow heredoc>", "exec")
                step["run"] = (
                    step["run"][: match.start(1)]
                    + indented
                    + step["run"][match.end(1) :]
                )
                with self.assertRaises(self.validator.ContractError):
                    self.validate("release-package", workflow)

    def test_valid_embedded_python_formatting_remains_accepted(self):
        workflow = self.read_workflow("release-package")
        verify = workflow["jobs"]["publish"]["steps"][1]
        verify["run"] = (
            verify["run"]
            .replace(
                'allowed = {sys.argv[2], sys.argv[3], "SHA256SUMS"}',
                'allowed = {\n    sys.argv[2],\n    sys.argv[3],\n    "SHA256SUMS",\n}',
            )
            .replace("import os\n", "import os  # harmless comment\n\n")
        )
        self.validate("release-package", workflow)

    def test_cache_can_be_removed_without_weakening_execution_contracts(self):
        for name in self.workflows:
            with self.subTest(workflow=name):
                workflow = self.read_workflow(name)
                for job in workflow["jobs"].values():
                    for step in job.get("steps", []):
                        if step.get("uses", "").startswith(
                            ("actions/setup-node@", "actions/setup-python@")
                        ):
                            step.get("with", {}).pop("cache", None)
                            step.get("with", {}).pop("cache-dependency-path", None)
                self.validate(name, workflow)

    def test_enabled_caches_require_matching_lock_inputs(self):
        for action in ("actions/setup-python@", "actions/setup-node@"):
            for removed in ("cache", "cache-dependency-path"):
                with self.subTest(action=action, removed=removed):
                    workflow = self.read_workflow("repository-audit")
                    setup = next(
                        step
                        for step in workflow["jobs"]["quality-linux"]["steps"]
                        if step.get("uses", "").startswith(action)
                    )
                    setup["with"].pop(removed)
                    with self.assertRaises(self.validator.ContractError):
                        self.validate("repository-audit", workflow)

    def test_project_check_budget_survives_combining_jobs(self):
        for job_id in ("quality-linux", "compatibility-windows"):
            with self.subTest(job=job_id):
                workflow = self.read_workflow("repository-audit")
                job = workflow["jobs"][job_id]
                self.assertGreaterEqual(job["timeout-minutes"], 25 + 20)
                job["timeout-minutes"] = 25
                with self.assertRaises(self.validator.ContractError):
                    self.validate("repository-audit", workflow)

    def test_cache_input_order_is_presentation_but_paths_remain_bounded(self):
        workflow = self.read_workflow("repository-audit")
        setup = next(
            step
            for step in workflow["jobs"]["quality-linux"]["steps"]
            if step.get("uses", "").startswith("actions/setup-node@")
        )
        setup["with"]["cache-dependency-path"] = (
            "tools/quality/versions.json\ntools/quality/package-lock.json"
        )
        self.validate("repository-audit", workflow)
        for value in (
            "../../secret",
            "${{ secrets.PRIVATE_KEY }}",
            "unknown-lock.json",
        ):
            with self.subTest(path=value):
                setup["with"]["cache-dependency-path"] = value
                with self.assertRaises(self.validator.ContractError):
                    self.validate("repository-audit", workflow)

    def test_literal_whitespace_around_repository_expression_is_rejected(self):
        for prefix, suffix in ((" ", " "), ("\t", ""), ("", "\n")):
            with self.subTest(prefix=prefix, suffix=suffix):
                workflow = self.read_workflow("release-package")
                publish = workflow["jobs"]["publish"]["steps"][-1]
                publish["env"]["GH_REPO"] = prefix + publish["env"]["GH_REPO"] + suffix
                with self.assertRaises(self.validator.ContractError):
                    self.validate("release-package", workflow)

    def test_expression_internal_whitespace_remains_accepted(self):
        workflow = self.read_workflow("release-package")
        publish = workflow["jobs"]["publish"]["steps"][-1]
        publish["env"]["GH_REPO"] = "${{    github.repository\n }}"
        self.validate("release-package", workflow)

    def test_every_security_or_functional_field_rejects_mutation(self):
        def leaves(value, path=()):
            if isinstance(value, dict):
                for key, item in value.items():
                    if key in {"name", "description"}:
                        continue
                    yield from leaves(item, (*path, key))
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    yield from leaves(item, (*path, index))
            else:
                yield path, value

        for name in self.workflows:
            workflow = self.read_workflow(name)
            for path, value in leaves(workflow):
                with self.subTest(workflow=name, path=path):
                    mutated = copy.deepcopy(workflow)
                    parent = mutated
                    for key in path[:-1]:
                        parent = parent[key]
                    parent[path[-1]] = (
                        not value if isinstance(value, bool) else "unsafe-drift"
                    )
                    with self.assertRaises(self.validator.ContractError):
                        self.validate(name, mutated)

    def test_equivalent_script_formatting_and_dependency_order_pass(self):
        for name in self.workflows:
            with self.subTest(workflow=name):
                workflow = self.read_workflow(name)
                for job in workflow["jobs"].values():
                    if "needs" in job:
                        needs = job["needs"]
                        job["needs"] = (
                            list(reversed(needs))
                            if isinstance(needs, list)
                            else [needs]
                        )
                    for step in job["steps"]:
                        if "run" not in step:
                            continue
                        continuation = "`" if step.get("shell") == "pwsh" else "\\"
                        script = re.sub(
                            re.escape(continuation) + r"\n[ \t]*", " ", step["run"]
                        )
                        # Python AST formatting and shell leading whitespace are independent.
                        if "<<'PY'" not in script:
                            script = "\n".join(
                                "  " + line.rstrip() + "  "
                                for line in script.splitlines()
                            )
                        step["run"] = "# harmless comment\n" + script + "\n\n"
                self.validate(name, workflow)

    def test_missing_extra_and_disabled_jobs_fail(self):
        for name in self.workflows:
            for operation in ("missing", "extra", "disabled"):
                with self.subTest(workflow=name, operation=operation):
                    workflow = self.read_workflow(name)
                    job_id = next(iter(workflow["jobs"]))
                    if operation == "missing":
                        del workflow["jobs"][job_id]
                    elif operation == "extra":
                        workflow["jobs"]["extra"] = copy.deepcopy(
                            workflow["jobs"][job_id]
                        )
                    else:
                        workflow["jobs"][job_id]["if"] = "false"
                    with self.assertRaises(self.validator.ContractError):
                        self.validate(name, workflow)

    def test_comments_cannot_substitute_for_executed_commands(self):
        for name in self.workflows:
            workflow = self.read_workflow(name)
            for job_id, job in workflow["jobs"].items():
                for index, step in enumerate(job["steps"]):
                    if "run" not in step:
                        continue
                    with self.subTest(workflow=name, job=job_id, step=index):
                        mutated = copy.deepcopy(workflow)
                        mutated["jobs"][job_id]["steps"][index]["run"] = "\n".join(
                            "# " + line for line in step["run"].splitlines()
                        )
                        with self.assertRaises(self.validator.ContractError):
                            self.validate(name, mutated)

    def test_actions_expressions_in_shell_comments_are_rejected(self):
        workflow = self.read_workflow("guarded-pull-request-merge")
        step = next(
            step for step in workflow["jobs"]["guarded-merge"]["steps"] if "run" in step
        )
        step["run"] = (
            "# request: ${{ github.event.client_payload.request_id }}\n" + step["run"]
        )
        with self.assertRaises(self.validator.ContractError):
            self.validate("guarded-pull-request-merge", workflow)

    def test_actions_expressions_in_python_comments_are_rejected(self):
        workflow = self.read_workflow("release-package")
        step = next(
            step
            for step in workflow["jobs"]["build"]["steps"]
            if step.get("id") == "seal"
        )
        self.assertIn("<<'PY'\n", step["run"])
        step["run"] = step["run"].replace(
            "<<'PY'\n", "<<'PY'\n# release: ${{ github.event.release.body }}\n", 1
        )
        with self.assertRaises(self.validator.ContractError):
            self.validate("release-package", workflow)

    def test_powershell_requires_directives_are_rejected(self):
        for directive in (
            "#requires -Version 99.0",
            "#REQUIRES -Version 99.0",
            "  #ReQuIrEs -Version 99.0",
        ):
            with self.subTest(directive=directive):
                workflow = self.read_workflow("repository-audit")
                step = next(
                    step
                    for step in workflow["jobs"]["compatibility-windows"]["steps"]
                    if step.get("shell") == "pwsh" and "run" in step
                )
                step["run"] = directive + "\n" + step["run"]
                with self.assertRaises(self.validator.ContractError):
                    self.validate("repository-audit", workflow)

    def test_removing_or_commenting_each_executable_line_fails(self):
        for name in self.workflows:
            workflow = self.read_workflow(name)
            for job_id, job in workflow["jobs"].items():
                for step_index, step in enumerate(job["steps"]):
                    if "run" not in step:
                        continue
                    lines = step["run"].splitlines()
                    for line_index, line in enumerate(lines):
                        if not line.strip() or line.lstrip().startswith("#"):
                            continue
                        for operation in ("remove", "comment"):
                            with self.subTest(
                                workflow=name,
                                job=job_id,
                                step=step_index,
                                line=line_index,
                                operation=operation,
                            ):
                                mutated = copy.deepcopy(workflow)
                                changed = list(lines)
                                if operation == "remove":
                                    del changed[line_index]
                                else:
                                    changed[line_index] = "# " + line
                                mutated["jobs"][job_id]["steps"][step_index]["run"] = (
                                    "\n".join(changed)
                                )
                                with self.assertRaises(self.validator.ContractError):
                                    self.validate(name, mutated)

    def test_continuations_do_not_change_quoted_data_or_command_tokens(self):
        cases = (
            ("release-package", "publish", "'%s  %s", "'%s\\\n %s"),
            ("release-package", "build", "'%s  %s", "'%s\\\n %s"),
            (
                "guarded-pull-request-merge",
                "guarded-merge",
                "python tools/",
                "python\\\ntools/",
            ),
            ("agent-rules-update", "prepare", "LANG=C.UTF-8", "LANG=C.\\\n UTF-8"),
        )
        for name, job_id, old, new in cases:
            with self.subTest(workflow=name, old=old):
                workflow = self.read_workflow(name)
                step = next(
                    step
                    for step in workflow["jobs"][job_id]["steps"]
                    if old in step.get("run", "")
                )
                step["run"] = step["run"].replace(old, new, 1)
                with self.assertRaises(self.validator.ContractError):
                    self.validate(name, workflow)

    def test_unquoted_on_is_an_event_key(self):
        name = "repository-audit"
        content = (
            (ROOT / f".github/workflows/{name}.yml").read_text().replace('"on":', "on:")
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "workflow.yml"
            path.write_text(content, encoding="utf-8")
            self.validate(name, self.validator.load_workflow(path))

    def test_added_job_and_step_privileges_and_skipping_fail(self):
        for name in self.workflows:
            for scope in ("workflow", "job", "step"):
                for field, value in (
                    ("permissions", {"contents": "write"}),
                    ("env", {"GH_TOKEN": "${{ github.token }}"}),
                    ("if", "false"),
                    ("continue-on-error", True),
                ):
                    with self.subTest(workflow=name, scope=scope, field=field):
                        workflow = self.read_workflow(name)
                        target = workflow
                        if scope != "workflow":
                            target = next(iter(workflow["jobs"].values()))
                        if scope == "step":
                            target = target["steps"][0]
                        target[field] = value
                        with self.assertRaises(self.validator.ContractError):
                            self.validate(name, workflow)

    def test_step_labels_cannot_smuggle_credential_expressions(self):
        for name in self.workflows:
            for label in (
                "${{ github.token }}",
                "${{ github['token'] }}",
                "${{ toJSON(github) }}",
                "${{ secrets.PRIVATE_KEY }}",
            ):
                with self.subTest(workflow=name, label=label):
                    workflow = self.read_workflow(name)
                    next(iter(workflow["jobs"].values()))["steps"][0]["name"] = label
                    with self.assertRaises(self.validator.ContractError):
                        self.validate(name, workflow)

    def test_step_removal_duplication_and_reordering_fail(self):
        for name in self.workflows:
            workflow = self.read_workflow(name)
            for job_id, job in workflow["jobs"].items():
                for index in range(len(job["steps"])):
                    for operation in ("remove", "duplicate", "swap"):
                        if operation == "swap" and index == 0:
                            continue
                        with self.subTest(
                            workflow=name, job=job_id, step=index, operation=operation
                        ):
                            mutated = copy.deepcopy(workflow)
                            steps = mutated["jobs"][job_id]["steps"]
                            if operation == "remove":
                                del steps[index]
                            elif operation == "duplicate":
                                steps.insert(index, copy.deepcopy(steps[index]))
                            else:
                                steps[index - 1], steps[index] = (
                                    steps[index],
                                    steps[index - 1],
                                )
                            with self.assertRaises(self.validator.ContractError):
                                self.validate(name, mutated)

    def test_duplicate_keys_and_unsafe_yaml_tags_fail(self):
        for content in (
            "jobs: {}\njobs: {}\n",
            "jobs:\n  build:\n    if: true\n    if: false\n",
            "!!python/object/apply:os.system [echo unsafe]",
            "[]",
            "jobs: [",
        ):
            with (
                self.subTest(content=content),
                tempfile.TemporaryDirectory() as temporary,
            ):
                path = Path(temporary) / "workflow.yml"
                path.write_text(content, encoding="utf-8")
                with self.assertRaises(self.validator.ContractError):
                    self.validator.load_workflow(path)

    def test_invalid_registry_unknown_workflow_and_job_types_fail(self):
        name = "repository-audit"
        workflow = self.read_workflow(name)
        for registry in ({}, {"policy": {"nodeCiVersion": "latest"}}):
            with self.subTest(registry=registry):
                with self.assertRaises(self.validator.ContractError):
                    self.validator.validate_workflow(name, workflow, registry)
        with self.assertRaises(self.validator.ContractError):
            self.validate("unknown", workflow)
        workflow["jobs"]["quality-linux"] = []
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)

    def test_cli_reports_missing_file_without_traceback(self):
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(VALIDATOR),
                    "--workflow",
                    "release-package",
                    "--path",
                    str(Path(temporary) / "missing.yml"),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                check=False,
            )
        self.assertEqual(result.returncode, 1)
        self.assertIn("missing.yml", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_invalid_embedded_python_and_broadened_dependencies_fail(self):
        workflow = self.read_workflow("release-package")
        verify = workflow["jobs"]["publish"]["steps"][1]
        verify["run"] = verify["run"].replace(
            "if len(entries)", "invalid syntax len(entries)"
        )
        with self.assertRaises(self.validator.ContractError):
            self.validate("release-package", workflow)
        workflow = self.read_workflow("release-package")
        workflow["jobs"]["publish"]["needs"] = [{"build": "success"}]
        with self.assertRaises(self.validator.ContractError):
            self.validate("release-package", workflow)

    def test_artifact_path_line_boundaries_are_semantic(self):
        for name, job_id in (
            ("release-package", "build"),
            ("agent-rules-update", "prepare"),
        ):
            with self.subTest(workflow=name):
                workflow = self.read_workflow(name)
                upload = workflow["jobs"][job_id]["steps"][-1]
                upload["with"]["path"] = upload["with"]["path"].replace("\n", " ")
                with self.assertRaises(self.validator.ContractError):
                    self.validate(name, workflow)

    def test_release_artifacts_require_a_live_tag_and_shallow_checkout(self):
        name = "release-artifacts"
        workflow = self.read_workflow(name)
        job = workflow["jobs"][name]
        self.assertEqual(job.get("if"), "github.event.deleted == false")
        self.assertEqual(job["steps"][0]["with"]["fetch-depth"], 1)
        self.validate(name, workflow)
        job["steps"][0]["with"]["fetch-depth"] = 0
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)
        job["steps"][0]["with"]["fetch-depth"] = 1
        del job["if"]
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)
        job["if"] = "github.event.deleted == true"
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)

    def test_sync_required_gates_only_the_external_synchronization(self):
        name = "agent-rules-update"
        workflow = self.read_workflow(name)
        steps = workflow["jobs"]["prepare"]["steps"]
        sync = next(step for step in steps if "env -i" in step.get("run", ""))
        seal = next(step for step in steps if step.get("id") == "seal")
        self.assertEqual(
            sync.get("if"), "steps.resolve.outputs.sync_required != 'false'"
        )
        self.assertNotIn("if", seal)
        self.validate(name, workflow)
        del sync["if"]
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)
        for value in ("true", "false"):
            sync["if"] = f"steps.resolve.outputs.sync_required == '{value}'"
            with self.assertRaises(self.validator.ContractError):
                self.validate(name, workflow)

    def test_shallow_checkouts_are_limited_to_transfer_and_aggregation(self):
        for name, jobs in (
            ("agent-rules-update", {"prepare": 1, "publish": 1}),
            (
                "repository-audit",
                {"quality-linux": 0, "compatibility-windows": 0, "repository-audit": 1},
            ),
        ):
            for job_id, depth in jobs.items():
                with self.subTest(workflow=name, job=job_id):
                    workflow = self.read_workflow(name)
                    checkout = next(
                        step
                        for step in workflow["jobs"][job_id]["steps"]
                        if step.get("uses", "").startswith("actions/checkout@")
                    )
                    self.assertEqual(checkout["with"]["fetch-depth"], depth)
                    checkout["with"]["fetch-depth"] = 1 - depth
                    with self.assertRaises(self.validator.ContractError):
                        self.validate(name, workflow)

    def test_release_package_verifies_the_selected_commit_before_installing_tools(self):
        name = "release-package"
        workflow = self.read_workflow(name)
        steps = workflow["jobs"]["build"]["steps"]
        refs, checkout, verify, setup = steps[:4]
        self.assertEqual(refs.get("id"), "refs")
        self.assertEqual(
            checkout["with"]["ref"], "${{ steps.refs.outputs.starter_sha }}"
        )
        self.assertEqual(verify["env"]["RELEASE_SHA"], checkout["with"]["ref"])
        self.assertIn("git rev-parse", verify["run"])
        self.assertEqual(setup["uses"], self.validator.ACTION_REFS["setup-python"])
        self.validate(name, workflow)
        steps[2], steps[3] = setup, verify
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)
        steps[2], steps[3] = verify, setup
        checkout["with"]["ref"] = "${{ inputs.tag }}"
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)

    def test_trusted_publication_checks_preserve_both_python_fragments(self):
        name = "release-package"
        workflow = self.read_workflow(name)
        prepare, publish = workflow["jobs"]["publish"]["steps"][-2:]
        self.assertNotIn("env", prepare)
        self.assertEqual(publish["id"], "publish")
        for step in (prepare, publish):
            normalized = self.validator.normalize_script(step["run"], "bash")
            self.assertEqual(normalized.count("PYTHON_AST_"), 1)
        self.validate(name, workflow)
        publish["run"] = publish["run"].replace("python -I -", "python -")
        with self.assertRaises(self.validator.ContractError):
            self.validate(name, workflow)

    def test_publication_guards_cannot_be_removed_or_inverted(self):
        mutations = (
            ('current.get("id") != release_id', "False"),
            ('current.get("tag_name") != tag', "False"),
            ('or not current.get("published_at")', ""),
            ("name not in expected or name in by_name", "False"),
            ('asset.get("size") != size', "False"),
            ('remote_digest != f"sha256:{digest}"', "False"),
            ("checksum.hexdigest()", "digest"),
            (
                "if any(confirmed.get(key) != asset.get(key)",
                "if any(confirmed.get(key) == asset.get(key)",
            ),
            (
                "classify_assets(allow_starter=False)",
                "classify_assets(allow_starter=True)",
            ),
            ("set(uploaded) != set(expected)", "False"),
            ('and current["prerelease"]', 'or current["prerelease"]'),
        )
        for old, new in mutations:
            with self.subTest(guard=old):
                workflow = self.read_workflow("release-package")
                publish = next(
                    step
                    for step in workflow["jobs"]["publish"]["steps"][-2:]
                    if old in step.get("run", "")
                )
                self.assertIn(old, publish["run"])
                publish["run"] = publish["run"].replace(old, new)
                with self.assertRaises(self.validator.ContractError):
                    self.validate("release-package", workflow)

    def test_windows_native_exit_guards_cannot_be_delayed(self):
        workflow = self.read_workflow("repository-audit")
        guard = "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }"
        scripts = []
        for job in ("compatibility-windows", "compatibility-windows-heavy"):
            step = next(
                step
                for step in workflow["jobs"][job]["steps"]
                if step.get("name") == "Install locked language toolchains"
            )
            original = step["run"]
            scripts.append(original)
            self.assertEqual(original.count(guard), 2)
            for index in (0, 1):
                with self.subTest(job=job, guard=index):
                    parts = original.split(guard)
                    parts[index] += "# removed immediate native exit guard\n"
                    step["run"] = guard.join(parts[: index + 1]) + guard.join(
                        parts[index + 1 :]
                    )
                    with self.assertRaises(self.validator.ContractError):
                        self.validate("repository-audit", workflow)
            step["run"] = original
        self.assertEqual(scripts[0], scripts[1])

    def test_meaningful_run_mutations_fail(self):
        cases = (
            ("release-package", "publish", "len(entries) != 3", "len(entries) != 2"),
            (
                "release-package",
                "publish",
                "not stat.S_ISREG(mode)",
                "stat.S_ISREG(mode)",
            ),
            ("release-package", "publish", "if ! cmp", "if cmp"),
            (
                "release-package",
                "publish",
                '"--method", "POST"',
                '"--method", "POST", "--clobber"',
            ),
            (
                "release-package",
                "publish",
                'and current["prerelease"]',
                'or current["prerelease"]',
            ),
            ("release-package", "release-checks", "--event release", "--event push"),
            (
                "release-package",
                "release-checks",
                "agent-rules-update.yml",
                "release-package.yml",
            ),
            ("release-package", "release-checks", '--sha "$RELEASE_SHA"', "--sha HEAD"),
            (
                "release-package",
                "release-checks",
                '--workflow-id "${workflow_ids[1]}"',
                '--workflow-id "${workflow_ids[0]}"',
            ),
            ("release-package", "release-checks", "SECONDS + 1800", "SECONDS + 3600"),
            ("release-package", "release-checks", "timeout 30s gh", "gh"),
            ("agent-rules-update", "prepare", "env -i", "env"),
            (
                "guarded-pull-request-merge",
                "guarded-merge",
                "--dry-run execute",
                "execute",
            ),
            (
                "repository-audit",
                "repository-audit",
                'test "$LINUX_RESULT" = success',
                "true",
            ),
        )
        for name, job_id, old, new in cases:
            with self.subTest(workflow=name, old=old):
                workflow = self.read_workflow(name)
                step = next(
                    step
                    for step in workflow["jobs"][job_id]["steps"]
                    if old in step.get("run", "")
                )
                step["run"] = step["run"].replace(old, new)
                with self.assertRaises(self.validator.ContractError):
                    self.validate(name, workflow)


@unittest.skipUnless(
    (ROOT / "tools/starter-kit-manifest.py").is_file(),
    "consumer package does not ship the source manifest generator",
)
class ConsumerWorkflowContractTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location(
            "starter_kit_manifest", ROOT / "tools/starter-kit-manifest.py"
        )
        manifest = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(manifest)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.consumer = Path(temporary.name)
        # Copy the actual shipped inputs, using the package's exclusion policy.
        paths = (
            *(f".github/workflows/{name}.yml" for name in WORKFLOWS),
            "tools/repository-audit/workflow-contracts.py",
            "tools/quality/versions.json",
            "tests/test_workflow_contracts.py",
            "tools/build-release-package.ps1",
            "tools/starter-kit-manifest.py",
        )
        for relative in paths:
            if manifest.is_core_path(relative):
                destination = self.consumer / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / relative, destination)

    def run_validator(self, *arguments):
        return subprocess.run(
            [
                sys.executable,
                "-B",
                "tools/repository-audit/workflow-contracts.py",
                *arguments,
            ],
            cwd=self.consumer,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )

    def test_default_validator_accepts_consumer_without_package_provenance(self):
        result = self.run_validator("--repository-root", ".")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_consumer_validator_runs_without_source_tests_and_blocks_invalid_jobs(self):
        self.assertFalse((self.consumer / "tests").exists())
        result = self.run_validator("--repository-root", ".")
        self.assertEqual(result.returncode, 0, result.stderr)
        workflow_path = self.consumer / ".github/workflows/repository-audit.yml"
        workflow = yaml.safe_load(workflow_path.read_text(encoding="utf-8"))
        del workflow["jobs"]["compatibility-windows"]
        workflow_path.write_text(yaml.safe_dump(workflow), encoding="utf-8")
        result = self.run_validator("--repository-root", ".")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("compatibility-windows", result.stderr)

    def test_each_core_workflow_remains_mandatory_in_consumer(self):
        for name in (
            "agent-rules-update",
            "repository-audit",
            "guarded-pull-request-merge",
            "release-artifacts",
        ):
            with self.subTest(workflow=name):
                path = self.consumer / f".github/workflows/{name}.yml"
                content = path.read_bytes()
                path.unlink()
                result = self.run_validator()
                path.write_bytes(content)
                self.assertEqual(result.returncode, 1)
                self.assertIn(f"{name}.yml", result.stderr)

    def test_source_tools_require_deleted_release_workflow(self):
        for relative in (
            "tools/build-release-package.ps1",
            "tools/starter-kit-manifest.py",
        ):
            with self.subTest(source_tool=relative):
                marker = self.consumer / relative
                shutil.copyfile(ROOT / relative, marker)
                result = self.run_validator()
                marker.unlink()
                self.assertEqual(result.returncode, 1)
                self.assertIn("release-package.yml", result.stderr)

    def test_explicit_release_selection_remains_strict_in_consumer(self):
        result = self.run_validator("--workflow", "release-package")
        self.assertEqual(result.returncode, 1)
        self.assertIn("release-package.yml", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_present_release_workflow_is_validated_without_source_tools(self):
        release = self.consumer / ".github/workflows/release-package.yml"
        shutil.copyfile(ROOT / ".github/workflows/release-package.yml", release)
        result = self.run_validator()
        self.assertEqual(result.returncode, 0, result.stderr)
        release.write_text("jobs: {}\n", encoding="utf-8")
        result = self.run_validator()
        self.assertEqual(result.returncode, 1)
        self.assertIn("release-package", result.stderr)


if __name__ == "__main__":
    unittest.main()
