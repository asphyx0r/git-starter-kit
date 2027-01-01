#!/usr/bin/env bash
# Test overrides are invoked indirectly by sourced hook functions.
# PATH changes in the focused subshell intentionally do not affect later cases.
# shellcheck disable=SC2329,SC2031
set -euo pipefail

# These fixtures select specific executable versions through PATH.
unset VIRTUAL_ENV

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source_root="$(git -C "${script_dir}" rev-parse --show-toplevel)"
test_temp="$(mktemp -d "${TMPDIR:-/tmp}/quality-pre-commit.XXXXXX")"
test_temp_parent="${TMPDIR:-/tmp}"

cleanup_test() {
  case "${test_temp}" in
  "${test_temp_parent}"/quality-pre-commit.*)
    rm -rf -- "${test_temp}"
    ;;
  *)
    printf 'Refusing to remove unexpected test path: %s\n' "${test_temp}" >&2
    return 1
    ;;
  esac
}

trap cleanup_test EXIT HUP INT TERM

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

fixture="${test_temp}/repository"
git init -q "${fixture}"
git -C "${fixture}" config user.name "Pre-commit Test"
git -C "${fixture}" config user.email "pre-commit@example.com"
git -C "${fixture}" config core.autocrlf false
mkdir -p "${fixture}/tools"
mkdir -p "${fixture}/tools/quality"
find "${source_root}/tools/quality" -maxdepth 1 -type f \
  -exec cp -- {} "${fixture}/tools/quality/" \;
cp "${source_root}/tools/process_runner.py" "${fixture}/tools/process_runner.py"
for generated_quality_path in node_modules __pycache__ .ruff_cache; do
  if [[ -e "${fixture}/tools/quality/${generated_quality_path}" ]]; then
    fail "pre-commit fixture copied generated ${generated_quality_path}"
  fi
done
cp "${source_root}/.codespellrc" "${fixture}/.codespellrc"
cp "${source_root}/.markdownlint-cli2.yaml" \
  "${fixture}/.markdownlint-cli2.yaml"
printf 'base\n' >"${fixture}/base.txt"
git -C "${fixture}" add .
git -C "${fixture}" commit -q -m "test: initialize pre-commit fixture"

# shellcheck disable=SC1090,SC1091
source "${source_root}/tools/repository-audit.sh"
repository_root="${source_root}"
locked_markdown_command="$(resolve_hook_node_tool markdownlint-cli2)"
repository_root="${fixture}"
cd "${repository_root}"

# Git exposes a relative worktree in hooks from a linked checkout.
linked_fixture="${test_temp}/linked worktree"
git worktree add -q --detach "${linked_fixture}" HEAD
(
  # Used by initialize_repository_root from the sourced common module.
  # shellcheck disable=SC2030,SC2034
  audit_script_dir="${linked_fixture}/tools"
  GIT_DIR="$(git -C "${linked_fixture}" rev-parse --absolute-git-dir)"
  export GIT_DIR
  export GIT_WORK_TREE=.
  cd "${linked_fixture}"
  initialize_repository_root
  [[ "${repository_root}" -ef "${linked_fixture}" ]] ||
    fail 'linked-worktree hook resolved the tools directory as repository root'
)
git worktree remove "${linked_fixture}"

run_index_inventory_checks() (
  local inventory_fixture="${test_temp}/inventory repository"
  local diff_log="${test_temp}/diff.log" diff_status=0 snapshot=partial
  local renamed='--name [1] with spaces.md'
  if [[ "${1:-}" != --windows ]]; then
    renamed=$'--name [1] with spaces\tand\nnewline.md'
  fi
  git clone -q --no-hardlinks "${repository_root}" "${inventory_fixture}"
  cd "${inventory_fixture}"
  git config user.name 'Pre-commit Test'
  git config user.email 'pre-commit@example.com'
  git config core.autocrlf false
  printf 'unchanged\n' >untouched.bin
  printf '# Original\n' >existing.md
  printf '# Deleted\n' >deleted.md
  printf '# Renamed\n' >renamed.md
  git add .
  git commit -q -m 'test: add inventory fixture'
  local diff_temp="${test_temp}/diff temporary files"
  mkdir -p "${diff_temp}"
  check_inventory() {
    repository_root="${inventory_fixture}" TMPDIR="${diff_temp}" run_hook_pre_commit
  }
  git() {
    if [[ "${1:-}" == diff && "${2:-}" == --cached ]]; then
      printf '%s\n' "$*" >>"${diff_log}"
      if ((diff_status)); then
        printf 'M\0existing.md\0'
        return "${diff_status}"
      fi
    fi
    command git "$@"
  }
  run_hook_runtime_preflight() { return 0; }
  run_hook_secret_scan() {
    if [[ "${snapshot}" == partial ]]; then
      [[ ! -e "$1/untouched.bin" && ! -e "$1/base.txt" ]] ||
        fail 'partial check exported unrelated or unanalyzed content'
    else
      [[ -f "$1/untouched.bin" ]] || fail 'missing full indexed context'
    fi
    printf '%s\n' "${snapshot}" >>"${test_temp}/scan.log"
  }
  run_hook_markdown() {
    [[ $# == 3 && "$2" == "./${renamed}" && "$3" == ./existing.md ]] ||
      fail 'wrong Markdown selection after rename, deletion and edit'
    [[ "$(cat "$1/$2")" == '# Renamed' && "$(cat "$1/$3")" == '# Modified' ]] ||
      fail 'renamed and edited content did not come from the index'
    printf 'checked\n' >"${test_temp}/markdown.log"
  }
  git mv -- renamed.md "${renamed}"
  git rm -q deleted.md
  printf '# Modified\n' >existing.md
  git add existing.md
  printf '# Unstaged\n' >existing.md
  check_inventory || fail 'mixed staged changes rejected'
  [[ -f "${test_temp}/markdown.log" ]] || fail 'mixed Markdown checks skipped'
  [[ "$(cat "${diff_log}")" == 'diff --cached --name-status -z --no-renames' ]] ||
    fail 'pre-commit needs one NUL-delimited inventory without rename detection'
  git reset -q --hard HEAD
  printf 'modified\n' >base.txt
  git add base.txt
  check_inventory || fail 'plain text rejected'
  snapshot=full
  printf 'pass\n' >tools/production.py
  git add tools/production.py
  run_hook_python_static() { return 0; }
  check_inventory || fail 'production Python rejected'
  git reset -q --hard HEAD
  printf '\n' >>.codespellrc
  git add .codespellrc
  run_hook_spelling_configuration() { return 0; }
  check_inventory || fail 'cross-cutting configuration rejected'
  git reset -q --hard HEAD
  printf '%s\n' '{"schemaVersion":1,"files":[{"path":"tools/process_runner.py","mode":"100644"}]}' \
    >_starter-kit-files.json
  git add _starter-kit-files.json
  git commit -q -m 'test: switch to a consumer with a limited ownership list'
  printf 'application\n' >base.txt
  git add base.txt
  check_inventory || fail 'consumer with limited ownership list rejected'
  printf '1.0.0\n' >VERSION
  git add VERSION
  is_hook_owned_path() { return 1; }
  run_hook_release_artifacts() { printf 'checked\n' >"${test_temp}/release.log"; }
  check_inventory || fail 'consumer release change rejected'
  [[ -f "${test_temp}/release.log" ]] || fail 'consumer ownership hid a release change'
  [[ "$(cat "${test_temp}/scan.log")" == $'partial\npartial\nfull\nfull\nfull\nfull' ]] ||
    fail 'wrong indexed snapshots for scanner'
  diff_status=42
  local status=0
  check_inventory || status=$?
  ((status == diff_status)) || fail "git diff failure returned ${status} instead of ${diff_status}"
  [[ -z "$(find "${diff_temp}" -mindepth 1 -print -quit)" ]] || fail 'inventory leaked a staged checkout'
  printf '%s\n' 'PASS: one staged inventory, literal paths, export scope and failures'
)

run_index_inventory_checks "${1:-}"

run_focused_pre_commit_checks() (
  mode="$1"
  fixture="${test_temp}/focused repository"
  git clone -q --no-hardlinks "${repository_root}" "${fixture}"
  git -C "${fixture}" config user.name 'Pre-commit Test'
  git -C "${fixture}" config user.email 'pre-commit@example.com'
  git -C "${fixture}" config core.autocrlf false
  # This fixture root intentionally stays inside the focused subshell.
  # shellcheck disable=SC2030
  repository_root="${fixture}"
  cd "${repository_root}"
  if [[ "${mode}" == --windows ]]; then
    run_hook_secret_scan() {
      [[ -f "$1/.gitleaks.toml" && -f "$1/tools/quality/versions.json" ]] ||
        fail 'scanner did not receive indexed policy and registry'
      printf '%s\n' "$1" >"${test_temp}/scanner-path"
    }
  fi
  cp "${source_root}/.gitleaks.toml" .gitleaks.toml
  git add .gitleaks.toml
  git commit -q -m 'test: add indexed scanner policy'
  mkdir -p "${test_temp}/hook temporary files"
  export TMPDIR="${test_temp}/hook temporary files"
  run_hook_markdown() {
    [[ "$(cat "$1/document with spaces.md")" == '# indexed content' ]] ||
      fail 'validator did not read indexed Markdown'
    [[ ! -e "$1/base.txt" ]] || fail 'Markdown exported unrelated index files'
    printf '%s\n' "$1" >"${test_temp}/snapshot-path"
    return "${fixture_validator_status:-0}"
  }
  run_hook_runtime_preflight() {
    [[ -f "$1/tools/quality/versions.json" ]] ||
      fail 'runtime preflight did not receive indexed pins'
    if [[ -f "$1/document with spaces.md" ]]; then
      [[ "$(cat "$1/document with spaces.md")" == '# indexed content' ]] ||
        fail 'runtime preflight did not receive indexed content'
    fi
    printf '%s\n' "$1" >"${test_temp}/runtime-snapshot-path"
    return "${fixture_runtime_status:-0}"
  }
  printf '# indexed content\n' >'document with spaces.md'
  git add 'document with spaces.md'
  printf '# unstaged content\n' >'document with spaces.md'
  index_before="$(git hash-object "$(git rev-parse --git-path index)")"
  run_hook_pre_commit || fail 'safe partial index rejected'
  cmp -s "${test_temp}/runtime-snapshot-path" "${test_temp}/snapshot-path" ||
    fail 'runtime and validator did not receive the same snapshot'
  if [[ "${mode}" == --windows ]]; then
    cmp -s "${test_temp}/scanner-path" "${test_temp}/snapshot-path" ||
      fail 'scanner and validator did not receive the same indexed snapshot'
  fi
  [[ "$(git hash-object "$(git rev-parse --git-path index)")" == "${index_before}" ]] ||
    fail 'pre-commit changed the source index'
  [[ ! -e "$(cat "${test_temp}/snapshot-path")" ]] || fail 'success leaked snapshot'
  fixture_validator_status=47
  validator_status=0
  run_hook_pre_commit || validator_status=$?
  ((validator_status == 47)) || fail 'validator failure not preserved'
  [[ ! -e "$(cat "${test_temp}/snapshot-path")" ]] || fail 'failure leaked snapshot'
  fixture_validator_status=0
  fixture_runtime_status=48
  runtime_status=0
  run_hook_pre_commit || runtime_status=$?
  ((runtime_status == 48)) || fail 'runtime preflight failure was not preserved'
  [[ ! -e "$(cat "${test_temp}/runtime-snapshot-path")" ]] || fail 'runtime failure leaked snapshot'
  fixture_runtime_status=0
  git reset -q --hard HEAD
  if [[ "${mode}" != --windows ]]; then
    secret_name='API_TO'
    secret_name+='KEN'
    secret_value='abcd'
    secret_value+='efgh'
    secret_value+='1234'
    secret_value+='5678'
    printf '%s="%s"\n' "${secret_name}" "${secret_value}" >'secret with spaces.txt'
    git add 'secret with spaces.txt'
    printf 'safe working tree\n' >'secret with spaces.txt'
    scanner_cmd="$(resolve_pinned_gitleaks "${fixture}")"
    scanner_status=0
    "${scanner_cmd}" git --pre-commit --staged --config .gitleaks.toml \
      --redact --no-banner --no-color --report-format json \
      --report-path "${test_temp}/findings.json" . >/dev/null 2>&1 || scanner_status=$?
    ((scanner_status == 1)) || fail 'real scanner did not produce fixture finding'
    python -B -c 'import json, sys; print("\n".join(f["Fingerprint"] for f in json.load(open(sys.argv[1]))))' \
      "${test_temp}/findings.json" >.gitleaksignore
    printf '[allowlist]\nregexes = [".*"]\n' >.gitleaks.toml
    if run_hook_pre_commit >"${test_temp}/secret.out" 2>"${test_temp}/secret.err"; then
      fail 'staged secret accepted with safe worktree and unstaged policy'
    fi
    if grep -F "${secret_value}" "${test_temp}/secret.out" "${test_temp}/secret.err"; then
      fail 'scanner output disclosed fixture secret'
    fi
    git add 'secret with spaces.txt'
    printf '%s="%s"\n' "${secret_name}" "${secret_value}" >'secret with spaces.txt'
    run_hook_pre_commit || fail 'unstaged secret confused with safe index'
    [[ -z "$(find "${TMPDIR}" -mindepth 1 -print -quit)" ]] || fail 'scanner leaked temporary files'
    git reset -q --hard HEAD
  fi
  printf '#Bad heading\n' >'invalid staged.md'
  git add 'invalid staged.md'
  printf '# Safe heading\n' >'invalid staged.md'
  run_real_markdown_pre_commit() (
    # Restore the real validator after the controlled routing fixtures above.
    # shellcheck disable=SC1090,SC1091
    source "${source_root}/tools/repository-audit/hooks.sh"
    resolve_hook_node_tool() {
      [[ "$1" == markdownlint-cli2 ]] || return 1
      printf '%s\n' "${locked_markdown_command}"
    }
    run_hook_pre_commit
  )
  if run_real_markdown_pre_commit \
    >"${test_temp}/real-markdown.out" 2>"${test_temp}/real-markdown.err"; then
    fail 'real Markdownlint skipped invalid index under ignored temporary parent'
  fi
  grep -F MD018 "${test_temp}/real-markdown.err" >/dev/null || {
    cat "${test_temp}/real-markdown.out" "${test_temp}/real-markdown.err" >&2
    fail 'real Markdown validator did not inspect indexed content'
  }
  git reset -q --hard HEAD
  mkdir -p docs
  printf '{"MD013": false}\n' >docs/.markdownlint.json
  printf 'ignored.md\n' >docs/.gitignore
  git add docs/.markdownlint.json docs/.gitignore
  git commit -q -m 'test: add nested indexed Markdown policy'
  printf '# Nested document\n\n' >docs/example.md
  printf '%160s\n' '' | tr ' ' x >>docs/example.md
  printf '#Bad heading\n' >docs/ignored.md
  git add -f docs/example.md docs/ignored.md
  printf '{"MD013": true}\n' >docs/.markdownlint.json
  printf '' >docs/.gitignore
  run_real_markdown_pre_commit \
    >"${test_temp}/nested-markdown.out" 2>"${test_temp}/nested-markdown.err" || {
    cat "${test_temp}/nested-markdown.err" >&2
    fail 'nested indexed Markdown configuration or ignore file was omitted'
  }
  grep -F 'Linting: 1 file' "${test_temp}/nested-markdown.out" >/dev/null ||
    fail 'nested Markdown fixture did not lint exactly its selected nonignored file'
  git reset -q --hard HEAD
  printf 'MD013: false\n' >docs/.markdownlint.yaml
  printf '# Changed document\n' >docs/example.md
  git add docs/.markdownlint.yaml docs/example.md
  run_real_markdown_pre_commit \
    >"${test_temp}/changed-config.out" 2>"${test_temp}/changed-config.err" || {
    cat "${test_temp}/changed-config.err" >&2
    fail 'selected Markdown configuration was exported more than once'
  }
  [[ -z "$(find "${TMPDIR}" -mindepth 1 -print -quit)" ]] || fail 'real Markdown check leaked snapshots'
  printf '%s\n' 'PASS: focused staged content, spaces, indexed policy and cleanup'
)

run_actual_runtime_preflight_checks() (
  local runtime_fixture="${test_temp}/runtime repository"
  git clone -q --no-hardlinks "${repository_root}" "${runtime_fixture}"
  git -C "${runtime_fixture}" config core.autocrlf false
  # The fixture replaces repository_root only inside this test subshell.
  # shellcheck disable=SC2030
  repository_root="${runtime_fixture}"
  cd "${repository_root}"
  # Reload the production preflight after the focused validator stubs.
  # shellcheck disable=SC1090,SC1091
  source "${source_root}/tools/repository-audit.sh"
  run_hook_secret_scan() { return 0; }
  local_bin="${test_temp}/wrong-runtime"
  mkdir -p "${local_bin}"
  cat >"${local_bin}/ruff" <<'RUFF_VERSION'
#!/usr/bin/env bash
set -euo pipefail
if [[ "$1" == --version ]]; then printf 'ruff 0.0.0\n'; exit 0; fi
touch "$QUALITY_UNEXPECTED_LINT"
RUFF_VERSION
  chmod +x "${local_bin}/ruff"
  mkdir -p tests
  printf 'value = 1\n' >tests/test_runtime_example.py
  git add tests/test_runtime_example.py
  before_index="$(git hash-object "$(git rev-parse --git-path index)")"
  export QUALITY_UNEXPECTED_LINT="${test_temp}/unexpected-lint"
  if PATH="${local_bin}:${PATH}" run_hook_pre_commit \
    >"${test_temp}/runtime.out" 2>"${test_temp}/runtime.err"; then
    fail 'pre-commit accepted a mismatched selected executable'
  fi
  grep -F 'runtime executable: ruff expected' "${test_temp}/runtime.err" >/dev/null || {
    cat "${test_temp}/runtime.err" >&2
    fail 'preflight did not identify the wrong executable'
  }
  [[ ! -e "${QUALITY_UNEXPECTED_LINT}" ]] || fail 'lint ran after runtime failure'
  [[ "$(git hash-object "$(git rev-parse --git-path index)")" == "${before_index}" ]] ||
    fail 'runtime preflight changed the source index'
  printf '%s\n' 'PASS: actual selected runtime fails before lint without index mutation'

  git reset -q --hard HEAD
  printf 'isolated release pin\n' >tools/release-artifacts-requirements.txt
  git add tools/release-artifacts-requirements.txt
  printf 'unstaged pin\n' >tools/release-artifacts-requirements.txt
  (
    run_hook_quality_declarations() {
      cat "$1/tools/release-artifacts-requirements.txt" >"${test_temp}/release-pin"
    }
    run_hook_pre_commit
    grep -Fxq 'isolated release pin' "${test_temp}/release-pin" ||
      fail 'secondary lock did not select its indexed declarations'
  )

  git reset -q --hard HEAD
  printf '\n# staged-quality-marker\n' >>tools/quality/requirements.in
  git add tools/quality/requirements.in
  printf 'invalid unstaged pin\n' >>tools/quality/requirements.in
  trace="${test_temp}/declarations.out"
  run_hook_pre_commit >"${trace}" || fail 'valid indexed declarations rejected'
  [[ "$(grep -cFx 'quality versions: declarations match' "${trace}")" == 1 ]] ||
    fail 'configuration-only change did not check declarations exactly once'
  if grep -F 'quality versions: runtimes match' "${trace}" >/dev/null; then
    fail 'configuration-only change ran a runtime probe'
  fi

  # Distinguish the indexed checker from both the dispatcher and its worktree.
  cat >tools/quality/check-versions.py <<'PYTHON'
from pathlib import Path
import sys

root = Path(sys.argv[sys.argv.index("--quality-root") + 1])
assert root.samefile(Path(__file__).parent)
assert (root / "requirements.in").read_text().endswith("# staged-quality-marker\n")
print("indexed quality check")
if "--runtime" not in sys.argv or "ruff" not in sys.argv or "mypy" not in sys.argv:
    raise SystemExit(49)
PYTHON
  git add tools/quality/check-versions.py
  printf 'raise SystemExit(50)\n' >tools/quality/check-versions.py
  run_hook_python_static() { return 0; }
  run_hook_pre_commit >"${trace}" || fail 'mixed change did not use indexed preflight'
  [[ "$(grep -cFx 'indexed quality check' "${trace}")" == 1 ]] ||
    fail 'mixed change did not invoke the indexed checker exactly once'
  if grep -F 'quality versions: declarations match' "${trace}" >/dev/null; then
    fail 'mixed change also invoked the dispatcher checker'
  fi
  printf '%s\n' 'PASS: one indexed quality invocation for declarations and runtime'
)

run_actual_runtime_preflight_checks

run_powershell_batch_checks() (
  local trace="${test_temp}/analyzer.trace" status=0
  local settings=tools/quality/PSScriptAnalyzerSettings.psd1
  resolve_powershell_command() { printf '%s\n' trace_analyzer; }
  trace_analyzer() {
    local path failed=0
    printf 'session\n' >>"${trace}"
    [[ -n "${AUDIT_PSSA_VERSION}" && "${AUDIT_PS_SETTINGS}" == *PSScriptAnalyzerSettings.psd1 ]] || return 55
    while IFS= read -r -d '' path; do
      printf '%s\n' "${path##*[/\\]}" >>"${trace}"
      if [[ "${path}" == *middle.ps1 ]]; then failed=53; fi
    done
    return "${failed}"
  }
  run_hook_powershell_static "${source_root}" './first script.ps1' "${settings}" final.psm1 </dev/null
  printf '%s\n' session 'first script.ps1' PSScriptAnalyzerSettings.psd1 final.psm1 >"${trace}.expected"
  cmp -s "${trace}.expected" "${trace}" || fail 'scripts and settings did not share one analyzer session'

  : >"${trace}"
  run_hook_powershell_static "${source_root}" first.ps1 middle.ps1 last.ps1 </dev/null || status=$?
  ((status == 53)) || fail 'middle PowerShell failure was lost'
  printf '%s\n' session first.ps1 middle.ps1 last.ps1 >"${trace}.expected"
  cmp -s "${trace}.expected" "${trace}" || fail 'PowerShell batch dropped a path after a failure'
)
run_powershell_batch_checks

if [[ "${1:-}" == --windows ]]; then
  run_focused_pre_commit_checks --windows
  exit 0
fi

run_indexed_workflow_checks() (
  fixture="${test_temp}/workflow repository"
  git clone -q --no-hardlinks "${repository_root}" "${fixture}"
  git -C "${fixture}" config user.name 'Pre-commit Test'
  git -C "${fixture}" config user.email 'pre-commit@example.com'
  git -C "${fixture}" config core.autocrlf false
  repository_root="${fixture}"
  cd "${repository_root}"
  mkdir -p .github/workflows tools/repository-audit
  # Isolate real Actionlint discovery from unrelated scanner/YAML/semantic checks.
  run_hook_secret_scan() { return 0; }
  run_hook_yaml() { return 0; }
  printf 'pass\n' >tools/repository-audit/workflow-contracts.py
  cat >"${test_temp}/safe-workflow.yaml" <<'YAML'
name: Snapshot fixture
on: push
jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - run: echo safe
YAML
  cp "${test_temp}/safe-workflow.yaml" .github/workflows/snapshot.yaml
  git add .
  git commit -q -m 'test: add workflow discovery fixture'
  sed 's/ubuntu-latest/${{ imaginary.context }}/' "${test_temp}/safe-workflow.yaml" \
    >.github/workflows/snapshot.yaml
  git add .github/workflows/snapshot.yaml
  cp "${test_temp}/safe-workflow.yaml" .github/workflows/snapshot.yaml
  if run_hook_pre_commit >"${test_temp}/workflow.out" 2>"${test_temp}/workflow.err"; then
    fail 'real Actionlint accepted invalid indexed workflow with safe worktree'
  fi
  grep -F 'undefined variable "imaginary"' "${test_temp}/workflow.out" >/dev/null || {
    cat "${test_temp}/workflow.out" "${test_temp}/workflow.err" >&2
    fail 'real Actionlint did not report the indexed workflow error'
  }
  printf '\n' >>.github/workflows/snapshot.yaml
  git add .github/workflows/snapshot.yaml
  sed 's/ubuntu-latest/${{ imaginary.context }}/' "${test_temp}/safe-workflow.yaml" \
    >.github/workflows/snapshot.yaml
  run_hook_pre_commit || fail 'real Actionlint read invalid worktree over safe index'
  printf '%s\n' 'PASS: real Actionlint uses indexed workflows in both directions'
)

run_indexed_workflow_checks
run_focused_pre_commit_checks full
run_hook_secret_scan() { return 0; }

release_fixture="${test_temp}/release-artifact-repository"
release_metadata="${test_temp}/release-artifact-metadata.json"
git clone -q --no-hardlinks "${source_root}" "${release_fixture}"
git -C "${release_fixture}" config user.name "Pre-commit Test"
git -C "${release_fixture}" config user.email "pre-commit@example.com"
printf 'release candidate\n' >"${release_fixture}/release-candidate.txt"
git -C "${release_fixture}" add release-candidate.txt
git -C "${release_fixture}" commit -q -m "test: add release candidate"
release_date="$(
  python - "${release_fixture}/manifest.json" "${release_metadata}" <<'PYTHON'
import json
import sys

manifest_path, metadata_path = sys.argv[1:]
manifest = json.load(open(manifest_path, encoding="utf-8"))
metadata = {
    key: manifest[key]
    for key in (
        "program_id",
        "name",
        "channel",
        "critical_update",
        "release_notes",
        "update",
        "metadata",
    )
}
artifact = manifest["artifacts"][0]
metadata["artifact"] = {"id": artifact["id"], "target": artifact["target"]}
with open(metadata_path, "w", encoding="utf-8") as stream:
    json.dump(metadata, stream)
    stream.write("\n")
print(manifest["release_date"])
PYTHON
)"
release_ref="v$(tr -d '\r\n' <"${release_fixture}/VERSION")"
(
  cd "${release_fixture}"
  python tools/release-artifacts.py --force prepare \
    --release-ref "${release_ref}" \
    --release-date "${release_date}" \
    --metadata-file "${release_metadata}" >/dev/null
)
git -C "${release_fixture}" diff --quiet -- VERSION ||
  fail "release artifact preparation changed VERSION"
git -C "${release_fixture}" diff --quiet -- SHA256SUMS &&
  fail "release artifact preparation did not update SHA256SUMS"
git -C "${release_fixture}" diff --quiet -- manifest.json &&
  fail "release artifact preparation did not update manifest.json"
git -C "${release_fixture}" add SHA256SUMS manifest.json
printf '%s\n' SHA256SUMS manifest.json >"${test_temp}/release-paths.expected"
git -C "${release_fixture}" diff --cached --name-only \
  >"${test_temp}/release-paths.actual"
cmp -s "${test_temp}/release-paths.expected" \
  "${test_temp}/release-paths.actual" ||
  fail "release fixture did not stage only coherent artifact updates"
(
  cd "${release_fixture}"
  repository_root="${release_fixture}"
  run_hook_pre_commit
) || fail "pre-commit rejected coherent artifact updates with unchanged VERSION"

quality_bin="${test_temp}/bin"
mkdir -p "${quality_bin}"
# Later cases isolate validator status propagation with trace executables.
run_hook_runtime_preflight() { return 0; }

git reset -q --hard HEAD
cat >"${quality_bin}/codespell" <<'CODESPELL'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$PWD" >"${QUALITY_CODESPELL_TRACE}.cwd"
cat .codespellrc >"${QUALITY_CODESPELL_TRACE}.content"
CODESPELL
chmod +x "${quality_bin}/codespell"
printf '\n# staged-spelling-marker\n' >>.codespellrc
git add .codespellrc
printf '# unstaged-spelling-marker\n' >>.codespellrc
export QUALITY_CODESPELL_TRACE="${test_temp}/codespell"
PATH="${quality_bin}:${PATH}" run_hook_pre_commit
grep -Fx '# staged-spelling-marker' "${QUALITY_CODESPELL_TRACE}.content" \
  >/dev/null || fail "Codespell did not read the staged configuration"
if grep -F 'unstaged-spelling-marker' "${QUALITY_CODESPELL_TRACE}.content" \
  >/dev/null; then
  fail "Codespell read the unstaged configuration"
fi

for required_configuration in \
  tools/quality/PSScriptAnalyzerSettings.psd1 \
  tools/quality/yamllint.yaml \
  .markdownlint-cli2.yaml; do
  git reset -q --hard HEAD
  git rm -q -- "${required_configuration}"
  deleted_configuration_status=0
  if PATH="${quality_bin}:${PATH}" run_hook_pre_commit \
    >"${test_temp}/deleted-config.out" \
    2>"${test_temp}/deleted-config.err"; then
    fail "pre-commit accepted deleted ${required_configuration}"
  else
    deleted_configuration_status=$?
  fi
  if ((deleted_configuration_status == 0)); then
    fail "deleted ${required_configuration} returned success"
  fi
  grep -F -- "${required_configuration}" \
    "${test_temp}/deleted-config.err" >/dev/null ||
    fail "deleted configuration diagnostic omitted ${required_configuration}"
done

git reset -q --hard HEAD
git mv .markdownlint-cli2.yaml markdownlint-config-away.txt
rename_away_status=0
if PATH="${quality_bin}:${PATH}" run_hook_pre_commit \
  >"${test_temp}/rename-away.out" \
  2>"${test_temp}/rename-away.err"; then
  fail "pre-commit accepted a renamed-away Markdownlint configuration"
else
  rename_away_status=$?
fi
if ((rename_away_status == 0)); then
  fail "renamed-away Markdownlint configuration returned success"
fi
grep -F -- '.markdownlint-cli2.yaml' \
  "${test_temp}/rename-away.err" >/dev/null ||
  fail "rename-away diagnostic omitted .markdownlint-cli2.yaml"

invalid_configuration_paths=(
  tools/quality/PSScriptAnalyzerSettings.psd1
  tools/quality/yamllint.yaml
  .markdownlint-cli2.yaml
)
invalid_configuration_statuses=(51 52 53)
cat >"${quality_bin}/powershell.exe" <<'POWERSHELL_CONFIG'
#!/usr/bin/env bash
set -euo pipefail

[[ -z "${AUDIT_PS_PATH:-}" ]] || exit 54
[[ "${AUDIT_PS_SETTINGS}" == *PSScriptAnalyzerSettings.psd1 ]]
[[ "$*" == *'-ScriptDefinition'* ]] || exit 55
[[ "$*" == *'$ErrorActionPreference = "Stop"'* ]] || exit 56
exit 51
POWERSHELL_CONFIG
cp -- "${quality_bin}/powershell.exe" "${quality_bin}/pwsh"
cat >"${quality_bin}/yamllint" <<'YAMLLINT_CONFIG'
#!/usr/bin/env bash
set -euo pipefail

if [[ "${*: -1}" == ./tools/quality/yamllint.yaml ]]; then
  grep -F 'invalid-configuration-marker' \
    tools/quality/yamllint.yaml >/dev/null
  exit 52
fi
exit 0
YAMLLINT_CONFIG
cat >"${quality_bin}/markdownlint-cli2" <<'MARKDOWNLINT_CONFIG'
#!/usr/bin/env bash
set -euo pipefail

config_path=''
saw_no_globs=false
saw_stdin=false
while (($#)); do
  case "$1" in
  --config)
    config_path="$2"
    shift 2
    ;;
  --no-globs)
    saw_no_globs=true
    shift
    ;;
  -)
    saw_stdin=true
    shift
    ;;
  *)
    shift
    ;;
  esac
done
[[ "${config_path}" == .markdownlint-cli2.yaml ]]
[[ "${saw_no_globs}" == true && "${saw_stdin}" == true ]]
cat >/dev/null
grep -F 'invalid-configuration-marker' "${config_path}" >/dev/null
exit 53
MARKDOWNLINT_CONFIG
chmod +x \
  "${quality_bin}/markdownlint-cli2" \
  "${quality_bin}/powershell.exe" \
  "${quality_bin}/pwsh" \
  "${quality_bin}/yamllint"
for configuration_index in 0 1 2; do
  git reset -q --hard HEAD
  invalid_configuration="${invalid_configuration_paths[configuration_index]}"
  printf '%s\n' '# invalid-configuration-marker' \
    >"${invalid_configuration}"
  git add -- "${invalid_configuration}"
  invalid_configuration_status=0
  (
    PATH="${quality_bin}:${PATH}" run_hook_pre_commit
  ) || invalid_configuration_status=$?
  if ((invalid_configuration_status != \
    invalid_configuration_statuses[configuration_index])); then
    fail "invalid ${invalid_configuration} returned ${invalid_configuration_status} instead of ${invalid_configuration_statuses[configuration_index]}"
  fi
done

git reset -q --hard HEAD
cat >"${quality_bin}/markdownlint-cli2" <<'MARKDOWNLINT'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$PWD" >"${QUALITY_SIGNAL_TRACE}"
while [[ ! -s "${QUALITY_SIGNAL_TARGET_FILE}" ]]; do
  sleep 0.05
done
kill -TERM "$(cat "${QUALITY_SIGNAL_TARGET_FILE}")"
MARKDOWNLINT
chmod +x "${quality_bin}/markdownlint-cli2"
printf '# signal\n' >signal.md
git add signal.md
export QUALITY_SIGNAL_TRACE="${test_temp}/signal-root"
export QUALITY_SIGNAL_TARGET_FILE="${test_temp}/signal-target"
PATH="${quality_bin}:${PATH}" run_hook_pre_commit >/dev/null 2>&1 &
signal_hook_pid=$!
printf '%s\n' "${signal_hook_pid}" >"${QUALITY_SIGNAL_TARGET_FILE}"
signal_status=0
if wait "${signal_hook_pid}"; then
  fail "pre-commit accepted a terminated staged check"
else
  signal_status=$?
fi
((signal_status == 143)) ||
  fail "pre-commit returned ${signal_status} instead of 143 after TERM"
signal_root="$(cat "${QUALITY_SIGNAL_TRACE}")"
for _ in {1..40}; do
  [[ ! -e "${signal_root}" ]] && break
  sleep 0.05
done
if [[ -e "${signal_root}" ]]; then
  fail "pre-commit leaked its staged checkout after TERM"
fi

printf '%s\n' 'PASS: staged quality selection and cleanup'
