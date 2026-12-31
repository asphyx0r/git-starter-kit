"""Run the common CI decision boundaries with controlled job outcomes."""

import copy
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml

from test_workflow_contracts import BASH


ROOT = Path(__file__).resolve().parents[1]


class QualificationWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.workflow = yaml.safe_load(
            (ROOT / ".github/workflows/repository-audit.yml").read_text()
        )

    def step(self, job, name):
        matches = [
            s for s in self.workflow["jobs"][job]["steps"] if s.get("name") == name
        ]
        self.assertEqual(len(matches), 1, f"missing executable boundary {job}/{name}")
        return matches[0]

    def run_step(self, step, directory, environment):
        return subprocess.run(
            [BASH, "-c", step["run"]],
            cwd=directory,
            env={**os.environ, **environment},
            text=True,
            capture_output=True,
            timeout=30,
        )

    def test_dependency_preflight_stops_drift_before_hosted_installations(self):
        source = self.step("activation", "Check out internal dependency update")
        check = self.step("activation", "Check dependency update consistency")
        self.assertIn("github.event.pull_request.head.repo.full_name", source["if"])
        self.assertIn("dependabot/", source["if"])
        self.assertIs(source["with"]["persist-credentials"], False)
        self.assertEqual(check["if"], "steps.dependency_source.outcome == 'success'")
        self.assertNotIn("GH_TOKEN", check["env"])
        self.assertFalse(check.get("continue-on-error"))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("tools/quality", "tools/repository-audit"):
                (root / name).mkdir(parents=True)
            versions = root / "tools/quality/check-versions.py"
            pins = root / "tools/repository-audit/workflow-contracts.py"
            command = dict(check)
            command["run"] = command["run"].replace(
                "python3", '"' + sys.executable.replace("\\", "/") + '"'
            )
            sha = "1" * 40
            command["run"] = f"git() {{ echo {sha}; }}\n" + command["run"]
            for revision, declarations, actions, expected in (
                ("0" * 40, 0, 0, 1),
                (sha, 12, 0, 12),
                (sha, 0, 13, 13),
                (sha, 0, 0, 0),
            ):
                versions.write_text(f"raise SystemExit({declarations})")
                pins.write_text(
                    "import sys\nassert '--action-pins-only' in sys.argv\n"
                    f"raise SystemExit({actions})"
                )
                result = self.run_step(command, root, {"AUDIT_COMMIT_SHA": revision})
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_only_eligible_source_events_transfer_environment_and_seal(self):
        steps = self.workflow["jobs"]["activation"]["outputs"]
        self.assertIn("github.event.repository.default_branch", steps["producer"])
        self.assertIn("steps.candidate.outputs.decision", steps["consumer"])
        for platform in ("quality-linux", "compatibility-windows"):
            upload = self.step(platform, "Upload fresh environment")
            for predicate in (
                "steps.scope.outputs.scope == 'source'",
                "needs.activation.outputs.producer == 'true'",
                "needs.activation.outputs.consumer == 'true'",
            ):
                self.assertIn(predicate, upload["if"])
        seal = self.step("repository-audit", "Seal eligible full producer")
        self.assertIn("needs.activation.outputs.producer == 'true'", seal["if"])
        self.assertIn("decision == 'full'", seal["if"])
        for job in ("repository-audit", "qualification"):
            install = self.step(job, "Install locked coverage runtime")
            self.assertIn("coverage-artifacts.py requirements", install["run"])
            self.assertIn("--require-hashes", install["run"])
            self.assertIn("--no-deps", install["run"])
            self.assertIn("--only-binary=:all:", install["run"])

    def test_internal_push_needs_one_exact_open_request_and_never_reverses_roles(self):
        activation = self.workflow["jobs"]["activation"]
        lookup = self.step("activation", "Find a matching internal pull request")
        self.assertIn("github.event_name == 'push'", lookup["if"])
        self.assertIn(
            "!startsWith(github.ref_name, 'codex/release-preflight-')", lookup["if"]
        )
        self.assertIn(
            "github.ref_name != github.event.repository.default_branch", lookup["if"]
        )
        self.assertIn(
            "steps.matching_pr.outputs.number", activation["outputs"]["consumer"]
        )
        self.assertIn(
            "github.event.pull_request.head.repo.id", activation["outputs"]["producer"]
        )
        for job in ("activation", "qualification"):
            self.assertEqual(
                self.workflow["jobs"][job]["permissions"]["pull-requests"], "read"
            )
        context = {
            "GH_REPO": "asphyx0r/git-starter-kit",
            "SCOPE": "source",
            "CANDIDATE": "true",
            "EVENT_NAME": "push",
            "REF_TYPE": "branch",
            "PULL_NUMBER": "17",
        }
        self.assertEqual(self.reuse_prefilter(context), "true")
        for changed in (
            {"EVENT_NAME": "pull_request"},
            {"PULL_NUMBER": ""},
            {"CANDIDATE": "false"},
            {"GH_REPO": "other/repository"},
        ):
            self.assertEqual(self.reuse_prefilter({**context, **changed}), "false")
        step = self.step("qualification", "Choose one qualification path")
        self.assertEqual(
            step["env"]["QUALIFICATION_PR_NUMBER"],
            "${{ needs.activation.outputs.pull_number }}",
        )
        self.assertIn(
            "needs.activation.outputs.pull_number == ''",
            self.step("qualification", "Download selected candidate")["if"],
        )

    def test_pull_lookup_checks_api_result_before_emitting_any_number(self):
        step = dict(self.step("activation", "Find a matching internal pull request"))
        step["run"] = (
            'timeout() { shift; "$@"; }\n'
            'gh() { printf "%s" "$REPLY_JSON"; return "$GH_STATUS"; }\n'
            + step["run"].replace(
                "python3", '"' + sys.executable.replace("\\", "/") + '"'
            )
        )
        identity = {"full_name": "asphyx0r/git-starter-kit"}
        head = {"sha": "1" * 40, "ref": "fix/a+b&c", "repo": identity}
        request = {
            "number": 17,
            "state": "open",
            "base": {"ref": "main", "repo": identity},
            "head": head,
        }
        for response, code, expected in (
            ([request], 0, "number=17\n"),
            ([request], 1, ""),
            ([], 0, ""),
            ([request, request], 0, ""),
            ([{**request, "state": "closed"}], 0, ""),
            ([{**request, "head": {**head, "sha": "2" * 40}}], 0, ""),
            (
                [{**request, "head": {**head, "repo": {"full_name": "fork/repo"}}}],
                0,
                "",
            ),
        ):
            with (
                self.subTest(data=response, code=code),
                tempfile.TemporaryDirectory() as root,
            ):
                output = Path(root) / "outputs"
                output.touch()
                result = self.run_step(
                    step,
                    root,
                    {
                        "GITHUB_REPOSITORY": identity["full_name"],
                        "GITHUB_REPOSITORY_OWNER": "asphyx0r",
                        "GITHUB_REF_NAME": head["ref"],
                        "GITHUB_SHA": head["sha"],
                        "AFTER": head["sha"],
                        "GITHUB_OUTPUT": str(output),
                        "BASE": "main",
                        "GH_STATUS": str(code),
                        "REPLY_JSON": json.dumps(response),
                    },
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text(), expected)

    def reuse_prefilter(self, environment):
        self.assertIn(
            "VERIFY_REUSE", self.workflow["jobs"]["qualification"].get("env", {})
        )
        expression = self.workflow["jobs"]["qualification"]["env"]["VERIFY_REUSE"]
        expression = expression.removeprefix("${{").removesuffix("}}")
        for context, variable in (
            ("github.repository", "GH_REPO"),
            ("needs.quality-linux.outputs.scope", "SCOPE"),
            ("needs.activation.outputs.consumer", "CANDIDATE"),
            ("needs.activation.outputs.pull_number", "PULL_NUMBER"),
            ("github.event_name", "EVENT_NAME"),
            ("github.ref_type", "REF_TYPE"),
        ):
            expression = expression.replace(context, f'"${variable}"')
        result = self.run_step(
            {"run": f"if [[ {expression} ]]; then printf true; else printf false; fi"},
            ROOT,
            environment,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_decision_prefilter_skips_reuse_preparation_for_ineligible_events(self):
        job = self.workflow["jobs"]["qualification"]
        self.assertEqual(
            job["outputs"]["decision"], "${{ steps.decision.outputs.decision }}"
        )
        for name in (
            "Checkout repository",
            "Verify exact audit revision",
            "Set up Python",
            "Install locked coverage runtime",
            "Download fresh linux",
            "Download fresh windows",
        ):
            self.assertEqual(
                self.step("qualification", name)["if"], "env.VERIFY_REUSE == 'true'"
            )
        step = copy.deepcopy(
            self.step("qualification", "Choose one qualification path")
        )
        step["run"] = (
            "python() { printf 'Unexpected Python call' >&2; return 99; }\n"
            + step["run"]
        )
        for event, ref_type, ref, repository, scope in (
            (
                "pull_request",
                "branch",
                "refs/pull/17/merge",
                "asphyx0r/git-starter-kit",
                "source",
            ),
            (
                "push",
                "branch",
                "refs/heads/fix/example",
                "asphyx0r/git-starter-kit",
                "source",
            ),
            ("push", "branch", "refs/heads/main", "asphyx0r/git-starter-kit", "source"),
            (
                "workflow_dispatch",
                "branch",
                "refs/heads/main",
                "asphyx0r/git-starter-kit",
                "source",
            ),
            ("push", "tag", "refs/tags/v1.2.3", "example/consumer", "project"),
            ("push", "tag", "refs/tags/v1.2.3", "example/consumer", "source"),
            (
                "release",
                "tag",
                "refs/tags/v1.2.3",
                "asphyx0r/git-starter-kit",
                "project",
            ),
        ):
            with self.subTest(event=event, ref=ref, repository=repository, scope=scope):
                environment = {
                    "GH_REPO": repository,
                    "SCOPE": scope,
                    "WINDOWS_SCOPE": scope,
                    "CANDIDATE": "true",
                    "EVENT_NAME": event,
                    "REF_TYPE": ref_type,
                }
                self.assertEqual(self.reuse_prefilter(environment), "false")
                with tempfile.TemporaryDirectory() as temporary:
                    output = Path(temporary) / "outputs"
                    result = self.run_step(
                        step,
                        temporary,
                        {
                            **environment,
                            "VERIFY_REUSE": "false",
                            "GITHUB_OUTPUT": str(output),
                            "RUNNER_TEMP": temporary,
                            "GITHUB_REF": ref,
                        },
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(output.read_text(), "decision=full\n")

    def test_eligible_decision_runs_real_verifier_and_keeps_full_fallback(self):
        step = copy.deepcopy(
            self.step("qualification", "Choose one qualification path")
        )
        step["run"] = 'python() { "$PYTHON_EXECUTABLE" "$@"; }\n' + step["run"]
        for event in ("push", "release"):
            with self.subTest(event=event), tempfile.TemporaryDirectory() as temporary:
                environment = {
                    "GH_REPO": "asphyx0r/git-starter-kit",
                    "SCOPE": "source",
                    "WINDOWS_SCOPE": "source",
                    "CANDIDATE": "true",
                    "EVENT_NAME": event,
                    "REF_TYPE": "tag",
                }
                self.assertEqual(self.reuse_prefilter(environment), "true")
                self.assertEqual(
                    self.reuse_prefilter({**environment, "CANDIDATE": "false"}), "false"
                )
                event_path = Path(temporary) / "event.json"
                event_path.write_text(
                    json.dumps({"action": "published" if event == "release" else ""})
                )
                output = Path(temporary) / "outputs"
                result = self.run_step(
                    step,
                    ROOT,
                    {
                        **environment,
                        "VERIFY_REUSE": "true",
                        "RUNNER_TEMP": temporary,
                        "PYTHON_EXECUTABLE": sys.executable,
                        "GITHUB_OUTPUT": str(output),
                        "GITHUB_REPOSITORY": "asphyx0r/git-starter-kit",
                        "GITHUB_EVENT_NAME": event,
                        "GITHUB_EVENT_PATH": str(event_path),
                        "GITHUB_REF": "refs/tags/v1.2.3",
                        "AUDIT_COMMIT_SHA": "a" * 40,
                        "GITHUB_RUN_ID": "50",
                        "GITHUB_RUN_ATTEMPT": "1",
                    },
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(output.read_text(), "decision=full\n")
                self.assertEqual(
                    json.loads((Path(temporary) / "decision.json").read_text()),
                    {
                        "decision": "full",
                        "reason": "candidate is missing or invalid",
                    },
                )

    def test_aggregate_never_accepts_partial_heavy_or_failed_fresh_checks(self):
        step = self.step("repository-audit", "Require selected checks to succeed")
        base = {
            "ACTIVATION_RESULT": "success",
            "LINUX_RESULT": "success",
            "WINDOWS_RESULT": "success",
            "DECISION_RESULT": "success",
            "DECISION": "full",
            "SCOPE": "source",
            "WINDOWS_SCOPE": "source",
            "HEAVY_LINUX_RESULT": "success",
            "HEAVY_WINDOWS_RESULT": "success",
        }
        for key in (
            "ACTIVATION_RESULT",
            "LINUX_RESULT",
            "WINDOWS_RESULT",
            "DECISION_RESULT",
            "HEAVY_LINUX_RESULT",
            "HEAVY_WINDOWS_RESULT",
        ):
            for result in ("failure", "skipped", "cancelled"):
                with self.subTest(key=key, result=result):
                    self.assertNotEqual(
                        self.run_step(step, ROOT, {**base, key: result}).returncode, 0
                    )
        self.assertEqual(self.run_step(step, ROOT, base).returncode, 0)
        for value in ("project", "", "unexpected"):
            self.assertNotEqual(
                self.run_step(step, ROOT, {**base, "WINDOWS_SCOPE": value}).returncode,
                0,
            )
        reuse = {
            **base,
            "DECISION": "reuse",
            "HEAVY_LINUX_RESULT": "skipped",
            "HEAVY_WINDOWS_RESULT": "skipped",
        }
        self.assertEqual(self.run_step(step, ROOT, reuse).returncode, 0)
        project = {**reuse, "SCOPE": "project", "WINDOWS_SCOPE": "project"}
        self.assertNotEqual(self.run_step(step, ROOT, project).returncode, 0)
        self.assertEqual(
            self.run_step(step, ROOT, {**project, "DECISION": "full"}).returncode, 0
        )
        for key in ("LINUX_RESULT", "WINDOWS_RESULT", "DECISION_RESULT"):
            self.assertNotEqual(
                self.run_step(step, ROOT, {**reuse, key: "failure"}).returncode, 0
            )
        self.assertNotEqual(
            self.run_step(step, ROOT, {**base, "DECISION": "unexpected"}).returncode, 0
        )

    def test_exported_consumer_decision_runs_without_source_helper(self):
        self.assertIn(
            "qualification", self.workflow["jobs"], "common decision is missing"
        )
        step = self.step("qualification", "Choose one qualification path")
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "outputs"
            result = self.run_step(
                step,
                temporary,
                {
                    "GH_REPO": "example/consumer",
                    "SCOPE": "project",
                    "WINDOWS_SCOPE": "project",
                    "VERIFY_REUSE": "false",
                    "GITHUB_OUTPUT": str(output),
                    "RUNNER_TEMP": temporary,
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("decision=full", output.read_text())

    def test_only_optional_predecision_transfers_can_fail_without_blocking_full(self):
        for job, name in (
            ("activation", "Retain candidate identity"),
            ("quality-linux", "Upload fresh environment"),
            ("compatibility-windows", "Upload fresh environment"),
        ):
            with self.subTest(job=job):
                self.assertIs(self.step(job, name).get("continue-on-error"), True)
        for job, name in (
            ("qualification", "Retain verified original pair"),
            ("quality-linux-heavy", "Upload measured linux qualification"),
            ("compatibility-windows-heavy", "Upload measured windows qualification"),
        ):
            with self.subTest(job=job):
                self.assertFalse(self.step(job, name).get("continue-on-error", False))
        for platform in ("linux", "windows"):
            self.assertIs(
                self.step("qualification", f"Download fresh {platform}")[
                    "continue-on-error"
                ],
                True,
            )
            self.assertEqual(
                self.step("repository-audit", f"Download fresh {platform}")[
                    "continue-on-error"
                ],
                "${{ needs.qualification.outputs.decision == 'full' }}",
            )

    def test_contract_rejects_independent_reuse_or_missing_fresh_dependency(self):
        self.assertEqual(len(self.workflow["jobs"]), 9)
        path = ROOT / "tools/repository-audit/workflow-contracts.py"
        spec = importlib.util.spec_from_file_location("qualification_contract", path)
        validator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        registry = json.loads((ROOT / "tools/quality/versions.json").read_text())
        for job in ("quality-linux-heavy", "compatibility-windows-heavy"):
            for change in ({"if": "true"}, {"needs": ["activation"]}):
                with self.subTest(job=job, change=change):
                    changed = copy.deepcopy(self.workflow)
                    changed["jobs"][job].update(change)
                    with self.assertRaises(validator.ContractError):
                        validator.validate_workflow(
                            "repository-audit", changed, registry
                        )

    def test_experiment_is_opt_in_and_keeps_the_required_gate_independent(self):
        inputs = self.workflow["on"].get("workflow_dispatch") or {}
        self.assertEqual(
            inputs.get("inputs", {}).get("qualification_experiment"),
            {
                "description": "Measure the experimental qualification protocol",
                "type": "boolean",
                "required": False,
                "default": False,
            },
        )
        gate = self.workflow["jobs"]["repository-audit"]
        for name in ("qualification-experiment", "experiment-aggregate"):
            self.assertIn(name, self.workflow["jobs"].keys())
            self.assertNotIn(name, gate["needs"])
        bench = self.workflow["jobs"]["qualification-experiment"]
        self.assertIn("repository-audit", bench["needs"])
        self.assertEqual(bench["strategy"]["matrix"]["sample"], [1, 2, 3])
        self.assertEqual(bench["strategy"]["matrix"]["platform"], ["linux", "windows"])
        self.assertIs(bench["strategy"]["fail-fast"], False)

    def test_experiment_contract_rejects_bypassed_gates_and_unbound_artifacts(self):
        self.assertIn("qualification-experiment", self.workflow["jobs"].keys())
        path = ROOT / "tools/repository-audit/workflow-contracts.py"
        spec = importlib.util.spec_from_file_location("experiment_contract", path)
        validator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        registry = json.loads((ROOT / "tools/quality/versions.json").read_text())
        validator.validate_workflow("repository-audit", self.workflow, registry)
        for job in ("qualification-experiment", "experiment-aggregate"):
            for change in (
                {"if": "true"},
                {"permissions": {"contents": "write", "actions": "read"}},
                {"needs": ["activation"]},
            ):
                with self.subTest(job=job, change=change):
                    changed = copy.deepcopy(self.workflow)
                    changed["jobs"][job].update(change)
                    with self.assertRaises(validator.ContractError):
                        validator.validate_workflow(
                            "repository-audit", changed, registry
                        )
        for job in ("qualification-experiment", "experiment-aggregate"):
            changed = copy.deepcopy(self.workflow)
            upload = next(
                step
                for step in changed["jobs"][job]["steps"]
                if step.get("uses", "").startswith("actions/upload-artifact@")
            )
            upload["with"]["name"] = "qualification-unbound"
            with self.subTest(job=job), self.assertRaises(validator.ContractError):
                validator.validate_workflow("repository-audit", changed, registry)

    def test_experiment_passes_current_artifacts_and_sample_to_the_cli(self):
        self.assertIn("qualification-experiment", self.workflow["jobs"].keys())
        step = copy.deepcopy(
            self.step("qualification-experiment", "Measure experimental paths")
        )
        step["run"] = 'python() { printf "%s\\0" "$@" > "$TRACE"; }\n' + step["run"]
        with tempfile.TemporaryDirectory(
            prefix="qualification experiment "
        ) as temporary:
            trace = Path(temporary) / "trace"
            result = self.run_step(
                step,
                ROOT,
                {
                    "RUNNER_TEMP": temporary,
                    "EXPERIMENT_PLATFORM": "windows",
                    "EXPERIMENT_SAMPLE": "3",
                    "TRACE": str(trace),
                },
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(
                trace.read_bytes().decode().split("\0")[:-1],
                [
                    "-B",
                    "tests/qualification_experiment.py",
                    "run",
                    "--platform",
                    "windows",
                    "--sample",
                    "3",
                    "--measurements",
                    temporary + "/coverage",
                    "--fresh",
                    temporary + "/fresh",
                    "--output",
                    temporary + "/experiment",
                ],
            )

    def test_local_modes_keep_complete_order_without_hosted_environment(self):
        script = """set -euo pipefail
source tools/repository-audit.sh
run_static_before() { printf 'fresh\\n'; }
run_python_coverage() { printf 'python\\n'; }
run_shell_behavior_tests() { printf 'shell\\n'; }
run_static_after() { printf 'smoke-commitlint\\n'; }
run_project_checks() { printf 'project\\n'; }
main "$MODE"
"""
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GITHUB_")
            and key not in {"AUDIT_COMMIT_SHA", "ImageVersion", "AUDIT_COVERAGE_DIR"}
        }
        for mode in ("all", "full", "static"):
            result = subprocess.run(
                [BASH, "-c", script],
                cwd=ROOT,
                env={**environment, "MODE": mode},
                text=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            stages = [
                line
                for line in result.stdout.splitlines()
                if line in {"fresh", "python", "shell", "smoke-commitlint", "project"}
            ]
            self.assertEqual(
                stages, ["fresh", "python", "shell", "smoke-commitlint", "project"]
            )

    def test_real_test_reporter_cli_needs_no_hosted_identity(self):
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("GITHUB_")
            and key not in {"AUDIT_COMMIT_SHA", "ImageVersion"}
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "tests").mkdir()
            test = root / "tests/test_sample.py"
            test.write_text(
                "import unittest\nclass Sample(unittest.TestCase):\n    def test_value(self):\n        self.assertEqual(2 + 2, 4)\n"
            )
            output = root / "tests.json"
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(ROOT / "tools/quality/coverage-artifacts.py"),
                    "tests",
                    "--output",
                    str(output),
                ],
                cwd=root,
                env=environment,
                text=True,
                capture_output=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(output.read_text())["run"], 1)

    def test_partial_rerun_is_diagnosed_before_downloading_any_coverage(self):
        aggregate = self.workflow["jobs"]["repository-audit"]
        step = self.step("repository-audit", "Require one qualification attempt")
        self.assertEqual(step["if"], "needs.quality-linux.outputs.scope == 'source'")
        self.assertLess(
            aggregate["steps"].index(step),
            aggregate["steps"].index(
                self.step("repository-audit", "Checkout repository")
            ),
        )
        for variable, job in (
            ("DECISION_ATTEMPT", "qualification"),
            ("LINUX_ATTEMPT", "quality-linux-heavy"),
            ("WINDOWS_ATTEMPT", "compatibility-windows-heavy"),
        ):
            self.assertEqual(
                self.workflow["jobs"][job]["outputs"]["attempt"],
                "${{ github.run_attempt }}",
            )
            self.assertEqual(
                step["env"][variable], "${{ needs." + job + ".outputs.attempt }}"
            )
        for decision, selected, linux, windows, expected in (
            ("full", "2", "2", "2", 0),
            ("full", "2", "1", "2", 1),
            ("full", "2", "2", "1", 1),
            ("full", "2", "", "2", 1),
            ("full", "2", "1", "1", 1),
            ("reuse", "2", "", "", 0),
            ("reuse", "1", "", "", 1),
        ):
            with self.subTest(path=decision, attempt=selected, pair=(linux, windows)):
                result = self.run_step(
                    step,
                    ROOT,
                    {
                        "GITHUB_RUN_ATTEMPT": "2",
                        "DECISION": decision,
                        "DECISION_ATTEMPT": selected,
                        "LINUX_ATTEMPT": linux,
                        "WINDOWS_ATTEMPT": windows,
                    },
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected:
                    self.assertIn("Re-run all jobs", result.stderr)

    def test_proof_lost_after_common_decision_fails_aggregate(self):
        step = self.step(
            "repository-audit", "Recheck transported original qualification"
        )
        with tempfile.TemporaryDirectory() as temporary:
            result = self.run_step(step, ROOT, {"RUNNER_TEMP": temporary})
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("packet.json", result.stderr)


if __name__ == "__main__":
    unittest.main()
