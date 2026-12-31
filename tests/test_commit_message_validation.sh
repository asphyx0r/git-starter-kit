#!/usr/bin/env bash
set -euo pipefail

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source_root="$(git -C "$script_dir" rev-parse --show-toplevel)"

# shellcheck disable=SC1091
source "$source_root/tools/repository-audit.sh"
initialize_repository_root
audit_all_commits_marker="${audit_all_commits_marker:-__all_commits__}"

test_temp="$(mktemp -d "${TMPDIR:-/tmp}/commit-message-validation.XXXXXX")"

cleanup_test() {
  case "$(basename "$test_temp")" in
  commit-message-validation.*)
    rm -rf -- "$test_temp"
    ;;
  *)
    printf 'Refusing to remove unexpected test path: %s\n' "$test_temp" >&2
    return 1
    ;;
  esac
}

trap cleanup_test EXIT

fail() {
  printf 'FAIL: %s\n' "$1" >&2
  exit 1
}

require_test_command() {
  if ! command -v "$1" >/dev/null 2>&1; then
    fail "required command not found: $1"
  fi
}

initialize_fixture() {
  local fixture_root="$1"

  git init -q "$fixture_root"
  git -C "$fixture_root" branch -m main
  git -C "$fixture_root" config user.name "Commit Validation Test"
  git -C "$fixture_root" config user.email "commit-validation@example.com"
  git -C "$fixture_root" config core.autocrlf false
  mkdir -p "$fixture_root/.githooks" "$fixture_root/.disabled-hooks"
  cp "$source_root/.githooks/commit-msg" "$fixture_root/.githooks/commit-msg"
  mkdir -p "$fixture_root/tools"
  cp "$source_root/tools/repository-audit.sh" \
    "$fixture_root/tools/repository-audit.sh"
  cp -R "$source_root/tools/repository-audit" \
    "$fixture_root/tools/repository-audit"
  cp "$source_root/commitlint.config.cjs" "$fixture_root/commitlint.config.cjs"
  mkdir -p "$fixture_root/tools/quality"
  find "$source_root/tools/quality" -maxdepth 1 -type f \
    -exec cp -- {} "$fixture_root/tools/quality/" \;
  cp "$source_root/tools/process_runner.py" "$fixture_root/tools/process_runner.py"
  # The real CLI proxy uses test metadata derived from the tracked lock.
  python -B - "$fixture_root/tools/quality" <<'PYTHON_METADATA'
import json
from pathlib import Path
import sys

quality = Path(sys.argv[1])
lock = json.loads((quality / "package-lock.json").read_text(encoding="utf-8"))
versions = json.loads((quality / "versions.json").read_text(encoding="utf-8"))
for name in ("@commitlint/cli", "markdownlint-cli2", *versions["nodeOverrides"]):
    package = quality / "node_modules" / name / "package.json"
    package.parent.mkdir(parents=True, exist_ok=True)
    version = lock["packages"][f"node_modules/{name}"]["version"]
    package.write_text(json.dumps({"version": version}), encoding="utf-8")
PYTHON_METADATA
  chmod +x "$fixture_root/.githooks/commit-msg"
  git -C "$fixture_root" add -- commitlint.config.cjs tools .githooks
}

commit_without_repository_hooks() {
  local fixture_root="$1"
  local message_file="$2"

  git -c core.hooksPath="$fixture_root/.disabled-hooks" \
    -C "$fixture_root" commit \
    --file="$message_file" \
    --cleanup=verbatim \
    --quiet
}

write_initial_message() {
  printf '%s\n' 'chore(config): initialize fixture' >"$1"
}

write_invalid_message() {
  {
    printf '%s\n\n' 'feat(agents): use canonical rule source'
    printf '%s\n' 'Adopt the universal repository-owned update workflow, preserve local rule customizations, and validate release packages from tracked rules.'
  } >"$1"
}

write_valid_message() {
  {
    printf '%s\n\n' 'feat(agents): use canonical rule source'
    printf '%s\n' 'Adopt the universal repository-owned update workflow, preserve local'
    printf '%s\n' 'rule customizations, and validate release packages from tracked rules.'
  } >"$1"
}

require_test_command git
require_test_command python
locked_commitlint_command="$(resolve_hook_node_tool commitlint)"

source_without_install="$test_temp/source without install"
git clone -q --no-hardlinks -- "$source_root" "$source_without_install"
source_root="$source_without_install"

test_bin="$test_temp/bin"
mkdir -p "$test_bin"
export NPM_CONFIG_CACHE="$test_temp/npm-cache"
cat >"$test_bin/commitlint" <<'COMMITLINT'
#!/usr/bin/env bash
set -euo pipefail
exec "$AUDIT_COMMITLINT_COMMAND" "$@"
COMMITLINT
chmod +x "$test_bin/commitlint"
export AUDIT_COMMITLINT_COMMAND="$locked_commitlint_command"
export PATH="$test_bin:$PATH"
commitlint_command="$test_bin/commitlint"
unset AUDIT_COMMIT_SHA

historical_valid_server_message="$test_temp/pr-17-valid-server-message.txt"
historical_invalid_server_message="$test_temp/pr-17-invalid-server-message.txt"
historical_valid_message="$test_temp/pr-17-valid-cli-message.txt"
historical_invalid_message="$test_temp/pr-17-invalid-cli-message.txt"
historical_valid_commit='8582877'
historical_invalid_commit='25ec213'
historical_invalid_run='33954012383'
{
  printf '%s\n' \
    'fix(release): invoke Codespell CLI' \
    '' \
    'Use the console entry point installed by the locked Python dependency' \
    'when validating composed release packages.' \
    '' \
    'Reject the unsupported module invocation in the repository audit'
  printf '%s' 'contract.'
} >"$historical_valid_server_message"
{
  printf '%s\n' \
    'fix(release): invoke Codespell CLI' \
    '' \
    'Use the Codespell console entry point installed by the locked dependency when validating composed release packages.' \
    ''
  printf '%s' \
    'Reject the unsupported module invocation in the repository self-audit contract.'
} >"$historical_invalid_server_message"
cp "$historical_valid_server_message" "$historical_valid_message"
cp "$historical_invalid_server_message" "$historical_invalid_message"
printf '\n' >>"$historical_valid_message"
printf '\n' >>"$historical_invalid_message"

if [[ "$historical_valid_commit" != '8582877' ]] ||
  [[ "$historical_invalid_commit" != '25ec213' ]] ||
  [[ "$historical_invalid_run" != '33954012383' ]]; then
  fail "PR #17 historical fixture provenance changed"
fi
if [[ "$(wc -c <"$historical_valid_server_message" | tr -d ' ')" != 224 ]] ||
  [[ "$(wc -c <"$historical_invalid_server_message" | tr -d ' ')" != 232 ]] ||
  [[ "$(wc -c <"$historical_valid_message" | tr -d ' ')" != 225 ]] ||
  [[ "$(wc -c <"$historical_invalid_message" | tr -d ' ')" != 233 ]]; then
  fail "PR #17 server messages do not preserve their exact byte lengths"
fi

"$commitlint_command" --edit "$historical_valid_server_message" \
  --config "$source_root/commitlint.config.cjs"
historical_failure_output="$test_temp/pr-17-invalid.out"
if "$commitlint_command" --edit "$historical_invalid_server_message" \
  --config "$source_root/commitlint.config.cjs" \
  >"$historical_failure_output" 2>&1; then
  fail "historical invalid squash message was accepted"
fi
if ! grep -F 'body-max-line-length' "$historical_failure_output" >/dev/null; then
  sed 's/^/  /' "$historical_failure_output" >&2
  fail "historical squash failure did not report body-max-line-length"
fi
"$commitlint_command" --edit "$historical_valid_message" \
  --config "$source_root/commitlint.config.cjs"

body_72="$(printf '%072d' 0 | tr '0' x)"
body_73="${body_72}x"
body_72_message="$test_temp/body-72-message.txt"
body_73_message="$test_temp/body-73-message.txt"
printf 'fix(git): accept boundary\n\n%s\n' "$body_72" >"$body_72_message"
printf 'fix(git): reject boundary\n\n%s\n' "$body_73" >"$body_73_message"
"$commitlint_command" --edit "$body_72_message" \
  --config "$source_root/commitlint.config.cjs"
body_73_output="$test_temp/body-73.out"
if "$commitlint_command" --edit "$body_73_message" \
  --config "$source_root/commitlint.config.cjs" \
  >"$body_73_output" 2>&1; then
  fail "Commitlint accepted a 73-character body line"
fi
if ! grep -F 'body-max-line-length' "$body_73_output" >/dev/null; then
  sed 's/^/  /' "$body_73_output" >&2
  fail "73-character body failure did not report body-max-line-length"
fi
if [[ "$(sed -n '3p' "$historical_invalid_message" | wc -c | tr -d ' ')" != 116 ]] ||
  [[ "$(sed -n '5p' "$historical_invalid_message" | wc -c | tr -d ' ')" != 80 ]]; then
  fail "historical invalid body lines are not 115 and 79 characters"
fi

historical_gh_trace="$test_temp/pr-17-gh.trace"
: >"$historical_gh_trace"
cat >"$test_bin/gh" <<'HISTORICAL_GH'
#!/usr/bin/env bash
set -euo pipefail
printf '%s\n' "$*" >>"$HISTORICAL_GH_TRACE"
case "$*" in
  'repo view asphyx0r/git-starter-kit --json nameWithOwner,defaultBranchRef')
    printf '%s\n' '{"nameWithOwner":"asphyx0r/git-starter-kit","defaultBranchRef":{"name":"main"}}'
    ;;
  'api repos/asphyx0r/git-starter-kit/commits/main')
    printf '%s\n' '{"sha":"1111111111111111111111111111111111111111","commit":{"tree":{"sha":"2222222222222222222222222222222222222222"}}}'
    ;;
  'api repos/asphyx0r/git-starter-kit/git/trees/2222222222222222222222222222222222222222')
    printf '%s\n' '{"sha":"2222222222222222222222222222222222222222","truncated":false,"tree":[]}'
    ;;
  *) exit 99 ;;
esac
exit 0
HISTORICAL_GH
chmod +x "$test_bin/gh"
if command -v cygpath >/dev/null 2>&1; then
  export HISTORICAL_GH_BASH HISTORICAL_GH_SCRIPT
  HISTORICAL_GH_BASH="$(cygpath -w "$(command -v bash)")"
  HISTORICAL_GH_SCRIPT="$(cygpath -w "$test_bin/gh")"
  cat >"$test_bin/gh.cmd" <<'HISTORICAL_GH_CMD'
@ECHO OFF
"%HISTORICAL_GH_BASH%" "%HISTORICAL_GH_SCRIPT%" %*
EXIT /B %ERRORLEVEL%
HISTORICAL_GH_CMD
fi
export HISTORICAL_GH_TRACE="$historical_gh_trace"
historical_cli_root="$test_temp/guarded-cli"
historical_cli_bin="$historical_cli_root/tools/quality/node_modules/.bin"
mkdir -p "$historical_cli_root/tools"
cp "$source_root/tools/merge-pull-request.py" "$historical_cli_root/tools/"
cp "$source_root/tools/automation_config.py" \
  "$source_root/tools/project_config.py" "$historical_cli_root/tools/"
cp "$source_root/commitlint.config.cjs" "$historical_cli_root/"

missing_local_output="$test_temp/missing-local-commitlint.out"
if python "$historical_cli_root/tools/merge-pull-request.py" \
  request --force --pull-request 17 \
  --message-file "$historical_invalid_message" \
  --repository asphyx0r/git-starter-kit >"$missing_local_output" 2>&1; then
  fail "guarded merge CLI accepted missing repository-local Commitlint"
fi
if ! grep -F 'Repository-pinned Commitlint is unavailable' \
  "$missing_local_output" >/dev/null; then
  sed 's/^/  /' "$missing_local_output" >&2
  fail "guarded merge CLI did not require repository-local Commitlint"
fi

# Pre-push clones omit node_modules; the fixture delegates to the real linter.
mkdir -p "$historical_cli_bin"
cp "$test_bin/commitlint" "$historical_cli_bin/commitlint"
if command -v cygpath >/dev/null 2>&1; then
  export HISTORICAL_COMMITLINT_NATIVE
  HISTORICAL_COMMITLINT_NATIVE="$(
    cygpath -w "${locked_commitlint_command%.cmd}.cmd"
  )"
  cat >"$historical_cli_bin/commitlint.cmd" <<'HISTORICAL_COMMITLINT'
@ECHO OFF
CALL "%HISTORICAL_COMMITLINT_NATIVE%" %*
EXIT /B %ERRORLEVEL%
HISTORICAL_COMMITLINT
fi
historical_cli_output="$test_temp/pr-17-cli.out"
historical_cli_status=0
python "$historical_cli_root/tools/merge-pull-request.py" \
  request \
  --force \
  --pull-request 17 \
  --message-file "$historical_invalid_message" \
  --repository asphyx0r/git-starter-kit \
  >"$historical_cli_output" 2>&1 || historical_cli_status=$?
if ((historical_cli_status != 1)); then
  sed 's/^/  /' "$historical_cli_output" >&2
  fail "historical invalid squash message returned ${historical_cli_status} instead of 1"
fi
if ! grep -F 'body-max-line-length' "$historical_cli_output" >/dev/null; then
  sed 's/^/  /' "$historical_cli_output" >&2
  fail "guarded merge CLI did not preserve the Commitlint diagnostic"
fi
cat >"$test_temp/expected-historical-gh.trace" <<'EXPECTED_GH'
repo view asphyx0r/git-starter-kit --json nameWithOwner,defaultBranchRef
api repos/asphyx0r/git-starter-kit/commits/main
api repos/asphyx0r/git-starter-kit/git/trees/2222222222222222222222222222222222222222
repo view asphyx0r/git-starter-kit --json nameWithOwner,defaultBranchRef
api repos/asphyx0r/git-starter-kit/commits/main
api repos/asphyx0r/git-starter-kit/git/trees/2222222222222222222222222222222222222222
EXPECTED_GH
if ! cmp -s "$test_temp/expected-historical-gh.trace" "$historical_gh_trace"; then
  fail "guarded merge CLI called gh beyond immutable configuration reads before rejecting the historical message"
fi

range_fixture="$test_temp/range-fixture"
initialize_fixture "$range_fixture"

initial_message="$test_temp/initial-message.txt"
invalid_message="$test_temp/invalid-message.txt"
valid_message="$test_temp/valid-message.txt"
write_initial_message "$initial_message"
write_invalid_message "$invalid_message"
write_valid_message "$valid_message"

printf 'base\n' >"$range_fixture/tracked.txt"
git -C "$range_fixture" add tracked.txt
commit_without_repository_hooks "$range_fixture" "$initial_message"
git -C "$range_fixture" tag -a v1.0.0 -m 'Release v1.0.0'

printf 'invalid\n' >>"$range_fixture/tracked.txt"
git -C "$range_fixture" add tracked.txt
commit_without_repository_hooks "$range_fixture" "$invalid_message"
invalid_commit="$(git -C "$range_fixture" rev-parse HEAD)"

printf 'valid\n' >>"$range_fixture/tracked.txt"
git -C "$range_fixture" add tracked.txt
commit_without_repository_hooks "$range_fixture" "$valid_message"

zero_sha="0000000000000000000000000000000000000000"
export GITHUB_EVENT_NAME=push
export GITHUB_REF_TYPE=branch
export GITHUB_REF_NAME=codex/release-preflight-v1.1.0
export BEFORE_SHA="$zero_sha"

cd "$range_fixture"
resolved_base="$(resolve_audit_from_ref)"
if [ "$resolved_base" != "v1.0.0" ]; then
  fail "preflight range did not resolve the previous stable tag"
fi

if ! git rev-list "$resolved_base..HEAD" | grep -Fx "$invalid_commit" >/dev/null; then
  fail "preflight range omitted the invalid intermediate commit"
fi

range_failure_output="$test_temp/range-failure.out"
if run_commitlint_readonly "$commitlint_command" \
  >"$range_failure_output" 2>&1; then
  fail "release range accepted the invalid intermediate commit"
fi
if ! grep -F 'body-max-line-length' "$range_failure_output" >/dev/null; then
  sed 's/^/  /' "$range_failure_output" >&2
  fail "release range failure did not report body-max-line-length"
fi

git tag -a v1.1.0 -m 'Release v1.1.0'
export GITHUB_EVENT_NAME=release
export GITHUB_REF_TYPE=tag
export GITHUB_REF_NAME=v1.1.0
resolved_base="$(resolve_audit_from_ref)"
if [ "$resolved_base" != "v1.0.0" ]; then
  fail "release range did not exclude the tag being audited"
fi

printf 'future\n' >>tracked.txt
git add tracked.txt
commit_without_repository_hooks "$range_fixture" "$valid_message"
export GITHUB_REF_NAME=v1.1.1
resolved_base="$(resolve_audit_from_ref)"
if [ "$resolved_base" != "v1.1.0" ]; then
  fail "future release did not use the immediately previous stable tag"
fi
run_commitlint_readonly "$commitlint_command" >/dev/null

pull_request_fixture="$test_temp/pull-request-fixture"
initialize_fixture "$pull_request_fixture"
printf 'base\n' >"$pull_request_fixture/tracked.txt"
git -C "$pull_request_fixture" add tracked.txt
commit_without_repository_hooks "$pull_request_fixture" "$initial_message"
git -C "$pull_request_fixture" checkout -q -b feature
printf 'feature\n' >>"$pull_request_fixture/tracked.txt"
git -C "$pull_request_fixture" add tracked.txt
commit_without_repository_hooks "$pull_request_fixture" "$valid_message"
pull_request_head="$(git -C "$pull_request_fixture" rev-parse HEAD)"
git -C "$pull_request_fixture" checkout -q main
printf 'base change\n' >"$pull_request_fixture/base.txt"
git -C "$pull_request_fixture" add base.txt
commit_without_repository_hooks "$pull_request_fixture" "$valid_message"
pull_request_base="$(git -C "$pull_request_fixture" rev-parse HEAD)"
git -C "$pull_request_fixture" update-ref \
  refs/remotes/origin/main "$pull_request_base"
git -c core.hooksPath="$pull_request_fixture/.disabled-hooks" \
  -C "$pull_request_fixture" merge --no-ff feature \
  -m 'Merge feature into main' --quiet
pull_request_merge="$(git -C "$pull_request_fixture" rev-parse HEAD)"

cd "$pull_request_fixture"
export GITHUB_EVENT_NAME=pull_request
export GITHUB_BASE_REF=main
export AUDIT_COMMIT_SHA="$pull_request_head"
if [ "$pull_request_merge" = "$AUDIT_COMMIT_SHA" ]; then
  fail "pull request fixture did not retain the synthetic merge checkout"
fi
run_commitlint_readonly "$commitlint_command" >/dev/null

unset AUDIT_COMMIT_SHA
if run_commitlint_readonly "$commitlint_command" >/dev/null 2>&1; then
  fail "pull request merge message was unexpectedly accepted"
fi
unset GITHUB_BASE_REF

first_release_fixture="$test_temp/first-release-fixture"
initialize_fixture "$first_release_fixture"
printf 'first\n' >"$first_release_fixture/tracked.txt"
git -C "$first_release_fixture" add tracked.txt
commit_without_repository_hooks "$first_release_fixture" "$initial_message"
cd "$first_release_fixture"
export GITHUB_REF_TYPE=branch
export GITHUB_REF_NAME=codex/release-preflight-v1.0.0
resolved_base="$(resolve_audit_from_ref)"
if [ "$resolved_base" != "$audit_all_commits_marker" ]; then
  fail "first release did not select all reachable commits"
fi
run_commitlint_readonly "$commitlint_command" >/dev/null

hook_fixture="$test_temp/hook-fixture"
initialize_fixture "$hook_fixture"
printf 'base\n' >"$hook_fixture/tracked.txt"
git -C "$hook_fixture" add tracked.txt
commit_without_repository_hooks "$hook_fixture" "$initial_message"

if git -C "$hook_fixture" config --local --get core.hooksPath >/dev/null; then
  fail "hook fixture unexpectedly configured core.hooksPath"
fi

printf 'candidate\n' >>"$hook_fixture/tracked.txt"
git -C "$hook_fixture" add tracked.txt
head_before="$(git -C "$hook_fixture" rev-parse HEAD)"
hook_failure_output="$test_temp/hook-failure.out"
if git -c core.hooksPath=.githooks -C "$hook_fixture" commit \
  --file="$invalid_message" \
  --cleanup=verbatim >"$hook_failure_output" 2>&1; then
  fail "forced commit-msg hook accepted the invalid message"
fi
if ! grep -F 'body-max-line-length' "$hook_failure_output" >/dev/null; then
  sed 's/^/  /' "$hook_failure_output" >&2
  fail "forced hook failure did not report body-max-line-length"
fi
if [ "$(git -C "$hook_fixture" rev-parse HEAD)" != "$head_before" ]; then
  fail "failed commit moved HEAD"
fi

git -c core.hooksPath=.githooks -C "$hook_fixture" commit \
  --file="$valid_message" \
  --cleanup=verbatim \
  --quiet

expected_message="$(tr -d '\r' <"$valid_message")"
actual_message="$(git -C "$hook_fixture" log -1 --format=%B | tr -d '\r')"
if [ "$actual_message" != "$expected_message" ]; then
  fail "committed message differs from the validated file"
fi

relative_fixture="$test_temp/relative-config-fixture"
initialize_fixture "$relative_fixture"
cp "$script_dir/../tools/repository-audit/hooks.sh" \
  "$relative_fixture/tools/repository-audit/hooks.sh"
mkdir -p "$relative_fixture/config"
printf '["hooks"]\n' >"$relative_fixture/config/commit-scopes.json"
git -C "$relative_fixture" add -- config/commit-scopes.json
commit_without_repository_hooks "$relative_fixture" "$initial_message"
cat >"$relative_fixture/commitlint.config.cjs" <<'RELATIVE_CONFIG'
module.exports = {
  rules: { 'scope-enum': [2, 'always', require('./config/commit-scopes.json')] },
};
RELATIVE_CONFIG
git -C "$relative_fixture" add -- commitlint.config.cjs
printf 'throw new Error("unstaged configuration must not run");\n' \
  >"$relative_fixture/commitlint.config.cjs"
printf '["worktree"]\n' >"$relative_fixture/config/commit-scopes.json"
printf 'raise SystemExit("unstaged version checker must not run")\n' \
  >"$relative_fixture/tools/quality/check-versions.py"
relative_message="$test_temp/relative-config-message.txt"
printf 'fix(hooks): validate indexed helper\n' >"$relative_message"
relative_output="$test_temp/relative-config.out"
if ! git -c core.hooksPath=.githooks -C "$relative_fixture" commit \
  --file="$relative_message" --cleanup=verbatim --quiet \
  >"$relative_output" 2>&1; then
  cat "$relative_output" >&2
  fail "commit-msg lost a tracked relative helper or used unstaged content"
fi
printf '["other"]\n' >"$relative_fixture/config/commit-scopes.json"
git -C "$relative_fixture" add -- config/commit-scopes.json
printf '["hooks"]\n' >"$relative_fixture/config/commit-scopes.json"
relative_head="$(git -C "$relative_fixture" rev-parse HEAD)"
relative_index="$(git -C "$relative_fixture" write-tree)"
if git -c core.hooksPath=.githooks -C "$relative_fixture" commit \
  --file="$relative_message" --cleanup=verbatim --quiet \
  >"$relative_output" 2>&1; then
  fail "commit-msg accepted a message forbidden by the indexed relative helper"
fi
grep -F 'scope-enum' "$relative_output" >/dev/null ||
  fail "indexed relative helper rejection did not report scope-enum"
[[ "$(git -C "$relative_fixture" rev-parse HEAD)" == "$relative_head" ]] ||
  fail "relative helper rejection changed HEAD"
[[ "$(git -C "$relative_fixture" write-tree)" == "$relative_index" ]] ||
  fail "relative helper rejection changed the index"

printf '%s\n' 'PASS: commit message and release range validation'
