#!/usr/bin/env bash
set -euo pipefail

script_version="1.0.0"
default_tag="v1.0.0"
commit_message="chore(git): initialize repository"
tag_message="Initialisation du repository Git"
# Keep this pattern aligned with repository-audit SemVer smoke tests.
semver_tag_pattern='^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-((0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*)(\.(0|[1-9][0-9]*|[0-9A-Za-z-]*[A-Za-z-][0-9A-Za-z-]*))*))?(\+([0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*))?$'

show_help=0
show_version=0
verbose_mode=0
dry_run=0
target_path=""
remote=""
tag="$default_tag"
commit_message_file=""
commitlint_command=""
python_command=""
initializer_helper=""
initializer_flags=()

usage() {
  cat <<EOF
git-init.sh $script_version

Usage:
  bash tools/git-init.sh -p <path> [-t <tag>] [-r <remote>] [-v]

Options:
  -h, --help       Show version and help.
      --version    Show version only.
      --dry-run    Validate and show actions without changing the target.
  -v, --verbose    Show additional execution traces.
  -p, --path       Target repository root. Required.
  -r, --remote     Optional origin remote URL.
  -t, --tag        SemVer Git tag. Default: $default_tag.
EOF
}

fail() {
  printf 'Error: %s\n' "$1" >&2
  exit 1
}

trace() {
  if [ "$verbose_mode" -eq 1 ]; then
    printf '%s\n' "$*" >&2
  fi
}

cleanup_commit_message_file() {
  if [ -n "$commit_message_file" ] && [ -f "$commit_message_file" ]; then
    rm -f -- "$commit_message_file"
  fi
}

trap cleanup_commit_message_file EXIT

require_value() {
  option_name="$1"
  value="${2:-}"

  if [ -z "$value" ] || [ "${value#-}" != "$value" ]; then
    fail "$option_name requires a value."
  fi
}

absolute_path() {
  case "$1" in
  /* | [A-Za-z]:/* | [A-Za-z]:\\*)
    printf '%s\n' "$1"
    ;;
  *)
    printf '%s/%s\n' "$(pwd -P)" "$1"
    ;;
  esac
}

run_git() {
  trace "git $*"
  git "$@"
}

require_commit_validation() {
  local commit_hook="$target_path/.githooks/commit-msg"
  local commitlint_config="$target_path/commitlint.config.cjs"

  if [ ! -r "$commit_hook" ]; then
    fail "Required commit-msg hook is unavailable: $commit_hook"
  fi
  if [ ! -r "$commitlint_config" ]; then
    fail "Required Commitlint configuration is unavailable: $commitlint_config"
  fi
  if [ -f "$target_path/tools/quality/node_modules/.bin/commitlint" ]; then
    commitlint_command="$target_path/tools/quality/node_modules/.bin/commitlint"
  elif ! commitlint_command="$(command -v commitlint)"; then
    fail "commitlint is required to validate the initial commit message."
  fi
}

require_initializer() {
  local initializer_script="${BASH_SOURCE[0]//\\//}"
  local initializer_directory="${initializer_script%/*}"
  if [ "$initializer_directory" = "$initializer_script" ]; then
    initializer_directory="."
  fi
  initializer_helper="$(cd -- "$initializer_directory" && pwd -P)/initialize-repository.py"
  if ! python_command="$(command -v python)" &&
    ! python_command="$(command -v python3)"; then
    fail "Python is required to initialize a composed release ZIP."
  fi
  "$python_command" -B "$initializer_helper" validate --path "$target_path" --tag "$tag" "${initializer_flags[@]}"
}

validate_commit_message() {
  local commitlint_config="$target_path/commitlint.config.cjs"

  trace "commitlint --edit $commit_message_file --config $commitlint_config"
  if ! (
    cd "$target_path"
    "$commitlint_command" \
      --edit "$commit_message_file" \
      --config "$commitlint_config"
  ); then
    fail "Commitlint rejected the initial commit message."
  fi
}

assert_readable_git_metadata() {
  local repository_path="$1"
  local git_metadata_path="$2"
  local expected_root
  local actual_root
  local git_root

  trace "git -C $repository_path rev-parse --show-toplevel"
  if ! git_root="$(git -C "$repository_path" rev-parse --show-toplevel 2>/dev/null)"; then
    fail "Target contains .git metadata, but Git cannot read it as a repository. Repair or remove: $git_metadata_path"
  fi

  if ! expected_root="$(cd -- "$repository_path" && pwd -P)"; then
    fail "Target contains .git metadata, but Git cannot read it as a repository. Repair or remove: $git_metadata_path"
  fi

  if ! actual_root="$(cd -- "$git_root" && pwd -P)"; then
    fail "Target contains .git metadata, but Git cannot read it as a repository. Repair or remove: $git_metadata_path"
  fi

  if [ "$actual_root" != "$expected_root" ]; then
    fail "Target contains .git metadata, but Git cannot read it as a repository. Repair or remove: $git_metadata_path"
  fi
}

git_status_files() {
  local preview_git_dir=""
  local status_args
  local status_file

  status_file="$(mktemp)"
  status_args=(
    -C "$target_path"
    --no-optional-locks
    status
    --porcelain=v1
    -z
    --untracked-files=all
  )

  if [ -e "$target_path/.git" ]; then
    assert_readable_git_metadata "$target_path" "$target_path/.git"
  else
    preview_git_dir="$(mktemp -d)"
    run_git init --bare --initial-branch=main "$preview_git_dir" >/dev/null
    status_args=(
      --git-dir="$preview_git_dir"
      --work-tree="$target_path"
      status
      --porcelain=v1
      -z
      --untracked-files=all
    )
  fi

  if ! run_git "${status_args[@]}" >"$status_file"; then
    rm -f -- "$status_file"
    if [ -n "$preview_git_dir" ]; then
      rm -rf -- "$preview_git_dir"
    fi
    return 1
  fi

  while IFS= read -r -d '' entry; do
    if [ "${#entry}" -lt 4 ]; then
      continue
    fi

    printf '%s\0' "${entry:3}"
  done <"$status_file"

  rm -f -- "$status_file"
  if [ -n "$preview_git_dir" ]; then
    rm -rf -- "$preview_git_dir"
  fi
}

is_risky_path() {
  normalized_path="${1//\\//}"
  normalized_path="${normalized_path,,}"

  case "$normalized_path" in
  .env | .env.* | .envrc | */.envrc | *.env | *.env.* | \
    *.secret | *.secrets | \
    .npmrc | */.npmrc | .pypirc | */.pypirc | .netrc | */.netrc | \
    id_rsa | */id_rsa | id_rsa.* | */id_rsa.* | \
    id_ed25519 | */id_ed25519 | id_ed25519.* | */id_ed25519.* | \
    *.key | *.pem | *.p12 | *.pfx | *.jks | *.keystore | \
    *.log | *.err | *.out | *.7z | *.gz | *.rar | *.tar | \
    *.tgz | *.zip)
    return 0
    ;;
  esac

  case "/$normalized_path/" in
  */node_modules/* | */vendor/* | */.venv/* | */venv/* | */env/* | \
    */dist/* | */build/* | */coverage/* | */logs/* | */log/* | \
    */var/* | */.aws/* | */.kube/* | */.ssh/* | */tmp/* | \
    */temp/* | */.tmp/*)
    return 0
    ;;
  esac

  return 1
}

if [ "$#" -eq 0 ]; then
  usage
  exit 0
fi

while [ "$#" -gt 0 ]; do
  case "$1" in
  -h | --help)
    show_help=1
    shift
    ;;
  --version)
    show_version=1
    shift
    ;;
  --dry-run)
    dry_run=1
    shift
    ;;
  -v | --verbose)
    verbose_mode=1
    shift
    ;;
  -p | --path)
    require_value "$1" "${2:-}"
    target_path="$2"
    shift 2
    ;;
  -r | --remote)
    require_value "$1" "${2:-}"
    remote="$2"
    shift 2
    ;;
  -t | --tag)
    require_value "$1" "${2:-}"
    tag="$2"
    shift 2
    ;;
  --remote=* | -r?*)
    fail "--remote requires a separate value."
    ;;
  *)
    fail "Unknown argument: $1"
    ;;
  esac
done

if [ "$verbose_mode" -eq 1 ]; then
  initializer_flags+=(--verbose)
fi

if [ "$show_version" -eq 1 ]; then
  printf '%s\n' "$script_version"
  exit 0
fi

if [ "$show_help" -eq 1 ]; then
  usage
  exit 0
fi

if [ -z "$target_path" ]; then
  fail "--path is required."
fi

if ! [[ "$tag" =~ $semver_tag_pattern ]]; then
  fail "--tag must be a SemVer tag prefixed with v, for example v1.0.0."
fi

ssh_user_pattern='^(ssh|git\+ssh|ssh\+git)://[a-z0-9._-]+@[^/@]+(/|$)'
if [[ "$remote" =~ ://.*[?#] || ("$remote" =~ ://[^/]*@ && ! "${remote,,}" =~ $ssh_user_pattern) ]]; then
  fail "--remote must not contain credentials, a query or a fragment."
fi

for git_variable in GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR; do
  if [[ -n "${!git_variable:-}" ]]; then
    fail "Unset $git_variable before initializing a Git repository."
  fi
done

target_path="$(absolute_path "$target_path")"

if [ ! -d "$target_path" ]; then
  fail "Target path must be an existing directory: $target_path"
fi

target_has_content=0
for entry in "$target_path"/* "$target_path"/.[!.]* "$target_path"/..?*; do
  if [ ! -e "$entry" ]; then
    continue
  fi

  if [ "$(basename "$entry")" = ".git" ]; then
    continue
  fi

  target_has_content=1
  break
done

if [ "$target_has_content" -eq 0 ]; then
  fail "Target directory must contain files before Git initialization: $target_path"
fi

if [ -e "$target_path/.git" ]; then
  assert_readable_git_metadata "$target_path" "$target_path/.git"
fi

remote_display="$remote"
if [ -z "$remote_display" ]; then
  remote_display="(none)"
else
  initializer_flags+=(--require-new-origin)
fi

if [ "$dry_run" -eq 1 ]; then
  require_initializer
  require_commit_validation
  printf 'Dry run: initialize main; prepare system CHANGELOG and staged release artifacts; validate; create the first commit and annotated %s tag.\n' "$tag"
  if [ -n "$remote" ]; then
    printf 'Dry run: add origin and atomically push main and tag %s to %s.\n' "$tag" "$remote"
  fi
  exit 0
fi

printf 'Initialize Git using this information? [y/N]\n'
printf 'Path: %s\n' "$target_path"
printf 'Tag: %s\n' "$tag"
printf 'Remote: %s\n' "$remote_display"
IFS= read -r confirmation
confirmation="${confirmation%$'\r'}"

if [ "$confirmation" != "y" ] && [ "$confirmation" != "Y" ]; then
  printf 'Git initialization cancelled.\n'
  exit 0
fi

mapfile -d '' -t committable_files < <(git_status_files)
if [ "${#committable_files[@]}" -eq 0 ]; then
  fail "No committable files found in target directory: $target_path"
fi

printf 'Files Git can commit:\n'
for file in "${committable_files[@]}"; do
  printf '  %s\n' "$file"
done

printf 'Commit these files? [y/N]\n'
IFS= read -r commit_confirmation
commit_confirmation="${commit_confirmation%$'\r'}"

if [ "$commit_confirmation" != "y" ] && [ "$commit_confirmation" != "Y" ]; then
  printf 'Git commit cancelled.\n'
  exit 0
fi

risky_files=()
for file in "${committable_files[@]}"; do
  if is_risky_path "$file"; then
    risky_files+=("$file")
  fi
done

if [ "${#risky_files[@]}" -gt 0 ]; then
  printf 'Risky paths detected:\n'
  for file in "${risky_files[@]}"; do
    printf '  %s\n' "$file"
  done

  printf 'Continue with risky paths? [y/N]\n'
  IFS= read -r risky_confirmation
  risky_confirmation="${risky_confirmation%$'\r'}"

  if [ "$risky_confirmation" != "y" ] && [ "$risky_confirmation" != "Y" ]; then
    printf 'Git commit cancelled.\n'
    exit 0
  fi
fi

require_initializer
require_commit_validation
commit_message_file="$(
  mktemp "${TMPDIR:-/tmp}/git-init-commit-message.XXXXXX"
)"
printf '%s\n' "$commit_message" >"$commit_message_file"

run_git init --initial-branch=main "$target_path" >/dev/null
run_git -C "$target_path" symbolic-ref HEAD refs/heads/main
run_git -C "$target_path" config core.hooksPath .githooks

"$python_command" -B "$initializer_helper" prepare --path "$target_path" --tag "$tag" "${initializer_flags[@]}"
validate_commit_message
run_git -C "$target_path" \
  -c core.hooksPath=.githooks \
  commit \
  --file="$commit_message_file" \
  --cleanup=verbatim >/dev/null

actual_commit_message="$(run_git -C "$target_path" log -1 --format=%B)"
if [ "$actual_commit_message" != "$commit_message" ]; then
  fail "Recorded commit message differs from the validated message file."
fi

cleanup_commit_message_file
commit_message_file=""
run_git -C "$target_path" tag -a "$tag" -m "$tag_message"

if [ -n "$remote" ]; then
  run_git -C "$target_path" remote add origin "$remote"
  run_git -C "$target_path" push --atomic --no-follow-tags -u origin \
    refs/heads/main:refs/heads/main "refs/tags/${tag}:refs/tags/${tag}" || {
    push_status=$?
    printf 'Initial push failed. Local main and %s retained. Check remote refs before retrying.\n' "$tag" >&2
    exit "$push_status"
  }
fi

printf 'Git repository initialized: %s\n' "$target_path"
