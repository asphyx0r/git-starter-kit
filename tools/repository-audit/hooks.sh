#!/usr/bin/env bash
# Common globals are initialized before this module is sourced.
# shellcheck disable=SC2154

hook_semver_tag_pattern='^v(0|[1-9][0-9]*)\.'
hook_semver_tag_pattern+='(0|[1-9][0-9]*)\.'
hook_semver_tag_pattern+='(0|[1-9][0-9]*)'
hook_semver_tag_pattern+='(-((0|[1-9][0-9]*|[0-9A-Za-z-]*'
hook_semver_tag_pattern+='[A-Za-z-][0-9A-Za-z-]*)'
hook_semver_tag_pattern+='(\.(0|[1-9][0-9]*|[0-9A-Za-z-]*'
hook_semver_tag_pattern+='[A-Za-z-][0-9A-Za-z-]*))*))?'
hook_semver_tag_pattern+='(\+([0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*))?$'
hook_test_timeout_seconds=900

# Both hooks select workflow checks. Only pre-push consumes the test selection.
classify_hook_path() {
  local changed_path="$1"
  if [[ "${hook_selection_scope:-source}" == project ]]; then
    return
  fi
  if [[ -z "${hook_selection_scope:-}" && -n "${repository_root:-}" && -f "${repository_root}/.starter-kit-project.json" ]]; then
    local scope
    scope="$(resolve_validation_scope)" || return
    [[ "${scope}" == source ]] || return 0
  fi
  local module='' shell_module=''
  case "${changed_path}" in
  tools/backup-target-directory.py | tests/test_backup_target_directory.py)
    module=test_backup_target_directory.py
    ;;
  tools/merge-pull-request.py | tests/test_merge_pull_request.py)
    module=test_merge_pull_request.py
    ;;
  tools/verify-repository-audit-runs.py | tests/test_verify_repository_audit_runs.py)
    module=test_verify_repository_audit_runs.py
    ;;
  tools/release-artifacts.py | tests/test_release_artifacts.py)
    module=test_release_artifacts.py
    ;;
  tools/historical-release-repair.py | tests/test_historical_release_repair.py)
    module=test_historical_release_repair.py
    ;;
  tools/starter-kit-manifest.py | tests/test_starter_kit_manifest.py)
    module=test_starter_kit_manifest.py
    ;;
  tools/starter-kit-upgrade.py | tools/starter_kit_upgrade/* | tests/test_starter_kit_upgrade.py)
    module=test_starter_kit_upgrade.py
    ;;
  tools/build-release-package.ps1 | tests/test_build_release_package.py)
    module=test_build_release_package.py
    ;;
  tools/initialize-repository.py)
    module='test_git_init.py test_initialize_repository.py'
    ;;
  tools/git-init.sh | tools/git-init.ps1 | tests/test_git_init.py)
    module=test_git_init.py
    ;;
  tools/quality/npm-security.py | tests/test_npm_security.py)
    module=test_npm_security.py
    ;;
  .githooks/pre-commit)
    shell_module='test_quality_hooks.sh test_quality_pre_commit.sh'
    ;;
  .githooks/pre-push)
    shell_module='test_quality_hooks.sh test_quality_pre_push.sh'
    ;;
  .githooks/commit-msg)
    shell_module='test_quality_hooks.sh test_commit_message_validation.sh'
    ;;
  .github/workflows/historical-release-repair.yml)
    module='test_historical_release_publication.py test_workflow_contracts.py'
    run_workflows=true
    ;;
  .github/workflows/repository-audit.yml)
    module='test_qualification_workflow.py test_workflow_contracts.py'
    run_workflows=true
    ;;
  .github/workflows/release-package.yml)
    module='test_release_publication.py test_workflow_contracts.py'
    run_workflows=true
    ;;
  .github/workflows/* | tools/repository-audit/workflow-contracts.py | tests/test_workflow_contracts.py)
    module=test_workflow_contracts.py
    run_workflows=true
    ;;
  tools/quality/check-coverage.py | tests/test_coverage_policy.py)
    module=test_coverage_policy.py
    ;;
  tests/test_*.py)
    module="${changed_path#tests/}"
    if [[ ! "${module}" =~ ^test_[A-Za-z0-9_]+\.py$ ]]; then
      module='*'
      shell_module='*'
    fi
    ;;
  tests/test_*.sh)
    shell_module="${changed_path#tests/}"
    if [[ ! "${shell_module}" =~ ^test_[A-Za-z0-9_]+\.sh$ ]]; then
      module='*'
      shell_module='*'
    fi
    ;;
  tools/quality/* | tools/git_objects.py | tools/process_runner.py | .codespellrc | \
    tools/repository-audit.sh | tools/repository-audit/* | .githooks/* | \
    .gitleaks.toml | .gitleaksignore | .betterleaks.toml | \
    commitlint.config.cjs | .markdownlint-cli2.yaml | \
    tools/release-artifacts-requirements.txt | VERSION | SHA256SUMS | manifest.json)
    module='*'
    shell_module='*'
    ;;
  *.md) ;;

  *.sh)
    shell_module='*'
    ;;
  *.yml | *.yaml) ;;

  *)
    module='*'
    shell_module='*'
    ;;
  esac
  if [[ -n "${shell_module}" ]]; then
    run_shell=true
    if [[ "${shell_module}" == '*' || "${shell_modules:-}" == '*' ]]; then
      shell_modules='*'
    else
      local selected_shell
      for selected_shell in ${shell_module}; do
        if [[ " ${shell_modules:-} " != *" ${selected_shell} "* ]]; then
          shell_modules="${shell_modules:+${shell_modules} }${selected_shell}"
        fi
      done
    fi
  fi
  if [[ -n "${module}" ]]; then
    run_python=true
    if [[ "${module}" == '*' || "${python_modules:-}" == '*' ]]; then
      python_modules='*'
    else
      local selected_python
      for selected_python in ${module}; do
        if [[ " ${python_modules:-} " != *" ${selected_python} "* ]]; then
          python_modules="${python_modules:+${python_modules} }${selected_python}"
        fi
      done
    fi
  fi
}

is_hook_zero_object_id() {
  local object_id="${1:-}"
  [[ -n "${object_id}" && "${object_id}" != *[!0]* ]]
}

print_python_quality_setup() {
  printf '%s\n' \
    'Install locked Python quality dependencies:' \
    '  python -m pip install --require-hashes --requirement tools/quality/requirements.lock' \
    >&2
}

print_node_quality_setup() {
  printf '%s\n' \
    'Install locked Node quality dependencies:' \
    '  npm ci --ignore-scripts --prefix tools/quality' \
    >&2
}

print_external_quality_setup() {
  printf 'Install the pinned %s version declared in tools/quality/versions.json.\n' \
    "$1" >&2
}

print_system_quality_setup() {
  printf 'Install required %s and ensure it is on PATH.\n' "$1" >&2
}

resolve_hook_command() {
  local setup_kind="$1"
  shift
  local candidate directory executable python_bin=bin suffix=''
  local tool_root="${hook_tool_root:-${repository_root}}"
  local -a directories=()
  case "${OSTYPE}" in
  msys* | cygwin*)
    python_bin=Scripts
    suffix=.exe
    ;;
  esac
  case "${setup_kind}:$1" in
  python:*)
    if [[ -n "${VIRTUAL_ENV:-}" ]]; then
      directories+=("${VIRTUAL_ENV//\\//}/${python_bin}")
    fi
    if [[ -n "${tool_root}" ]]; then
      directories+=("${tool_root}/.venv/${python_bin}")
    fi
    ;;
  registry:* | system:actionlint | system:shellcheck | system:shfmt)
    if [[ -n "${tool_root}" ]]; then
      directories+=("${tool_root}/tools/quality/external/bin")
    fi
    ;;
  esac

  for directory in "${directories[@]}"; do
    [[ -d "${directory}" ]] || continue
    for candidate in "$@"; do
      executable="${directory}/${candidate}"
      # Git Bash also matches a .exe file when the extension is omitted.
      if [[ -n "${suffix}" && -f "${executable}${suffix}" ]]; then
        executable+="${suffix}"
      fi
      [[ -f "${executable}" ]] || continue
      if [[ ! -x "${executable}" ]]; then
        printf 'hook: local command is not executable: %s\n' "${executable}" >&2
        return 1
      fi
      printf '%s\n' "${executable}"
      return
    done
  done

  for candidate in "$@"; do
    if command -v "${candidate}" >/dev/null 2>&1; then
      command -v "${candidate}"
      return
    fi
  done

  printf 'hook: required command not found: %s\n' "$1" >&2
  case "${setup_kind}" in
  node)
    print_node_quality_setup
    ;;
  python)
    print_python_quality_setup
    ;;
  registry)
    print_external_quality_setup "$1"
    ;;
  *)
    print_system_quality_setup "$1"
    ;;
  esac
  return 1
}

resolve_hook_node_tool() {
  local tool_name="$1"
  local local_command="${repository_root}/tools/quality/node_modules/.bin/${tool_name}"

  if [[ -x "${local_command}" || -f "${local_command}" ]]; then
    printf '%s\n' "${local_command}"
    return
  fi
  if [[ -f "${local_command}.cmd" ]]; then
    printf '%s\n' "${local_command}.cmd"
    return
  fi
  resolve_hook_command node "${tool_name}" "${tool_name}.cmd"
}

resolve_hook_python() {
  resolve_hook_command python python python3 python.exe
}

to_hook_host_path() {
  local file_path="$1"
  local command_path="${2:-}"

  if [[ "${file_path}" != /* ]]; then
    printf '%s\n' "${file_path}"
    return
  fi
  if command -v wslpath >/dev/null 2>&1; then
    if [[ -n "${command_path}" && "${command_path}" != *.exe &&
      "${command_path}" != *.cmd ]]; then
      printf '%s\n' "${file_path}"
      return
    fi
    wslpath -w "${file_path}"
    return
  fi
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "${file_path}"
    return
  fi
  printf '%s\n' "${file_path}"
}

run_hook_markdown() {
  local staged_root="$1"
  shift
  local markdownlint_cmd
  markdownlint_cmd="$(resolve_hook_node_tool markdownlint-cli2)" || return
  (
    cd "${staged_root}" || return
    "${markdownlint_cmd}" --config .markdownlint-cli2.yaml "$@"
  )
}

run_hook_yaml() {
  local staged_root="$1"
  shift
  local yamllint_cmd
  yamllint_cmd="$(resolve_hook_command python yamllint yamllint.exe)" || return
  (
    cd "${staged_root}" || return
    "${yamllint_cmd}" -c tools/quality/yamllint.yaml "$@"
  )
}

run_hook_python_static() {
  local staged_root="$1"
  shift
  local mypy_cmd
  local ruff_cmd
  ruff_cmd="$(resolve_hook_command python ruff ruff.exe)" || return
  (
    cd "${staged_root}" || return
    "${ruff_cmd}" check --config tools/quality/pyproject.toml "$@" &&
      "${ruff_cmd}" format --check \
        --config tools/quality/pyproject.toml "$@"
  ) || return

  local -a production_paths=()
  local file_path
  for file_path in "$@"; do
    if [[ "${file_path}" == ./tools/* ]]; then
      production_paths+=("${file_path}")
    fi
  done
  if ((${#production_paths[@]} == 0)); then
    return
  fi
  mypy_cmd="$(resolve_hook_command python mypy mypy.exe)" || return
  (
    cd "${staged_root}" || return
    "${mypy_cmd}" --config-file tools/quality/pyproject.toml \
      "${production_paths[@]}"
  )
}

run_hook_shell_static() {
  local staged_root="$1"
  shift
  local shellcheck_cmd
  local shfmt_cmd
  shellcheck_cmd="$(resolve_hook_command system shellcheck shellcheck.exe)" || return
  shfmt_cmd="$(resolve_hook_command registry shfmt shfmt.exe)" || return
  (
    cd "${staged_root}" || return
    "${shellcheck_cmd}" "$@" && "${shfmt_cmd}" -d -i 2 "$@"
  )
}

run_hook_javascript_static() {
  local staged_root="$1"
  shift
  local node_cmd
  local file_path
  node_cmd="$(resolve_hook_command system node node.exe)" || return
  for file_path in "$@"; do
    "${node_cmd}" --check "${staged_root}/${file_path#./}" || return
  done
}

run_hook_powershell_static() {
  local staged_root="$1"
  shift
  (($# > 0)) || return 0
  local pwsh_cmd
  pwsh_cmd="$(resolve_powershell_command)" || return
  local settings_path
  settings_path="$(to_hook_host_path "${staged_root}/tools/quality/PSScriptAnalyzerSettings.psd1" "${pwsh_cmd}")" || return
  local python_cmd pssa_version
  python_cmd="$(resolve_hook_python)" || return
  pssa_version="$("${python_cmd}" -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["external"]["PSScriptAnalyzer"]["version"])' "${staged_root}/tools/quality/versions.json")" || return
  local host_root
  host_root="$(to_hook_host_path "${staged_root}" "${pwsh_cmd}")" || return
  # Keep paths out of the command line and preserve spaces and newlines.
  # PowerShell expands its environment variables in the single-quoted script.
  # shellcheck disable=SC2016
  printf '%s\0' "${@#./}" |
    WSLENV="${WSLENV:+$WSLENV:}AUDIT_PS_ROOT:AUDIT_PS_SETTINGS:AUDIT_PSSA_VERSION" \
      AUDIT_PS_ROOT="${host_root}" AUDIT_PS_SETTINGS="${settings_path}" AUDIT_PSSA_VERSION="${pssa_version}" \
      "${pwsh_cmd}" -NoProfile -Command '
$ErrorActionPreference = "Stop"
$reader = [System.IO.StreamReader]::new([Console]::OpenStandardInput(), [System.Text.Encoding]::UTF8)
try {
    $paths = $reader.ReadToEnd().TrimEnd([char]0) -split [char]0
} finally {
    $reader.Dispose()
}
Import-Module PSScriptAnalyzer -RequiredVersion $env:AUDIT_PSSA_VERSION -Force -ErrorAction Stop
$null = Get-Content -LiteralPath $env:AUDIT_PS_SETTINGS -Raw
$failed = $false
foreach ($relative in $paths) {
    if ($relative -ceq "tools/quality/PSScriptAnalyzerSettings.psd1") {
        $null = Invoke-ScriptAnalyzer -ScriptDefinition "`$null = `$null" -Settings $env:AUDIT_PS_SETTINGS
        continue
    }
    $path = Join-Path -Path $env:AUDIT_PS_ROOT -ChildPath $relative
    $null = Get-Content -LiteralPath $path -Raw
    $findings = Invoke-ScriptAnalyzer -Path $path -Settings $env:AUDIT_PS_SETTINGS
    foreach ($finding in $findings) {
        $failed = $true
        $message = "{0}:{1} {2} {3}" -f $path, $finding.Line, $finding.RuleName, $finding.Message
        Write-Error -ErrorAction Continue -Message $message
    }
}
if ($failed) { exit 1 }
'
}

run_hook_powershell_settings() {
  run_hook_powershell_static "$1" tools/quality/PSScriptAnalyzerSettings.psd1
}

run_hook_release_artifacts() {
  local staged_root="$1"
  local python_cmd
  python_cmd="$(resolve_hook_python)" || return
  local tool_path="${staged_root}/tools/release-artifacts.py"
  if [[ ! -f "${tool_path}" ]]; then
    printf '%s\n' \
      'pre-commit: staged release artifacts require tools/release-artifacts.py.' \
      >&2
    return 1
  fi
  "${python_cmd}" "${tool_path}" check \
    --index \
    --repository-root "${repository_root}"
}

run_hook_quality_declarations() {
  local staged_root="$1" python_cmd="$2"
  shift 2
  "${python_cmd}" -B "${staged_root}/tools/quality/check-versions.py" \
    --quality-root "${staged_root}/tools/quality" "$@"
}

run_hook_spelling_configuration() {
  local staged_root="$1"
  local codespell_cmd
  codespell_cmd="$(resolve_hook_command python codespell codespell.exe)" || return
  (
    cd "${staged_root}" || return
    "${codespell_cmd}" --config .codespellrc .
  )
}

run_hook_commitlint_configuration() {
  local staged_root="$1"
  local commitlint_cmd
  commitlint_cmd="$(resolve_hook_node_tool commitlint)" || return
  if [[ ! -f "${staged_root}/commitlint.config.cjs" ]]; then
    printf '%s\n' \
      'pre-commit: staged commitlint.config.cjs is required.' >&2
    return 1
  fi
  (
    cd "${staged_root}" || return
    "${commitlint_cmd}" \
      --print-config json \
      --cwd . \
      --config commitlint.config.cjs \
      >/dev/null
  )
}

run_hook_markdown_configuration() {
  local staged_root="$1"
  local markdownlint_cmd
  markdownlint_cmd="$(resolve_hook_node_tool markdownlint-cli2)" || return
  (
    cd "${staged_root}" || return
    printf '%s\n' '# Markdownlint configuration probe' |
      "${markdownlint_cmd}" \
        --config .markdownlint-cli2.yaml \
        --no-globs \
        -
  )
}

run_hook_runtime_preflight() {
  local staged_root="$1" python_cmd="$2"
  local -a selected=() arguments=()
  if ((${#markdown_paths[@]} > 0)) || [[ "${run_markdown_configuration}" == true ]]; then
    selected+=(markdownlint-cli2)
  fi
  if ((${#yaml_paths[@]} > 0)); then selected+=(yamllint); fi
  if ((${#python_paths[@]} > 0)); then
    selected+=(ruff)
    local path
    for path in "${python_paths[@]}"; do
      if [[ "${path}" == ./tools/* ]]; then
        selected+=(mypy)
        break
      fi
    done
  fi
  if ((${#shell_paths[@]} > 0)); then selected+=(shellcheck shfmt); fi
  if ((${#javascript_paths[@]} > 0)); then selected+=(node); fi
  if ((${#powershell_paths[@]} > 0)) || [[ "${run_powershell_settings}" == true ]]; then
    selected+=(PSScriptAnalyzer)
  fi
  if [[ "${run_spelling_configuration}" == true ]]; then selected+=(codespell); fi
  if [[ "${run_commitlint_configuration}" == true ]]; then selected+=('@commitlint/cli'); fi
  if [[ "${run_workflows}" == true ]]; then selected+=(actionlint); fi
  ((${#selected[@]} > 0)) || [[ "${run_quality_declarations}" == true ]] || return 0
  local tool command runtime_root="${repository_root}/tools/quality"
  for tool in "${selected[@]}"; do
    case "${tool}" in
    markdownlint-cli2) command="$(resolve_hook_node_tool markdownlint-cli2)" || return ;;
    '@commitlint/cli') command="$(resolve_hook_node_tool commitlint)" || return ;;
    PSScriptAnalyzer) command="$(resolve_powershell_command)" || return ;;
    ruff | mypy | yamllint | codespell) command="$(resolve_hook_command python "${tool}" "${tool}.exe")" || return ;;
    *) command="$(resolve_hook_command system "${tool}" "${tool}.exe")" || return ;;
    esac
    if [[ "${command}" == */node_modules/.bin/* ]]; then
      runtime_root="${command%/node_modules/.bin/*}"
    fi
    command="$(to_hook_host_path "${command}" "${python_cmd}")" || return
    arguments+=(--tool "${tool}" --executable "${tool}=${command}")
  done
  if ((${#selected[@]} > 0)); then
    arguments=(--runtime --runtime-root "${runtime_root}" "${arguments[@]}")
  fi
  run_hook_quality_declarations "${staged_root}" "${python_cmd}" "${arguments[@]}"
}

is_hook_owned_path() {
  local changed_path="$1"
  shift
  local owned_path
  for owned_path in "$@"; do
    [[ "${changed_path}" == "${owned_path}" ]] && return 0
  done
  return 1
}

run_hook_pre_commit() (
  local staged_file
  local hook_temp
  hook_temp="$(mktemp -d "${TMPDIR:-/tmp}/pre-commit-staged.XXXXXX")"
  # Invoked by the scoped EXIT trap.
  # shellcheck disable=SC2329
  cleanup_hook_pre_commit() {
    case "${hook_temp}" in
    "${TMPDIR:-/tmp}"/pre-commit-staged.*)
      rm -rf -- "${hook_temp}"
      ;;
    *)
      printf 'Refusing to remove unexpected pre-commit path: %s\n' \
        "${hook_temp}" >&2
      return 1
      ;;
    esac
  }
  trap cleanup_hook_pre_commit EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM

  local metadata_root="${hook_temp}/metadata"
  local metadata_names="${hook_temp}/metadata.names"
  mkdir -p "${metadata_root}" || return
  git ls-files -z -- .starter-kit-project.json _starter-kit-files.json >"${metadata_names}" || return
  git checkout-index -z --stdin --prefix="${metadata_root}/" <"${metadata_names}" || return
  local hook_selection_scope
  hook_selection_scope="$(resolve_validation_scope "${metadata_root}")" || return
  local selection_python
  selection_python="$(resolve_hook_python)" || return
  local -a owned_paths=()
  if [[ "${hook_selection_scope}" == project ]]; then
    local owned_names="${hook_temp}/owned.names"
    "${selection_python}" -B "${audit_script_dir}/project_validation.py" \
      --repository-root "${metadata_root}" --list-owned >"${owned_names}" || return
    local owned_path
    while IFS= read -r -d '' owned_path; do
      owned_paths+=("${owned_path}")
    done <"${owned_names}"
  fi
  printf 'Core validation scope: %s (staged configuration)\n' "${hook_selection_scope}"

  local -a markdown_paths=()
  local -a yaml_paths=()
  local -a python_paths=()
  local -a shell_paths=()
  local -a javascript_paths=()
  local -a powershell_paths=()
  local -a release_paths=()
  local run_commitlint_configuration=false
  local run_markdown_configuration=false
  local run_powershell_settings=false
  local run_quality_declarations=false
  local run_spelling_configuration=false
  local -a required_configuration_paths=()
  local -a export_paths=()
  local run_python=false run_shell=false run_workflows=false
  local full_snapshot=false python_modules='' shell_modules=''
  local staged_status selection_names="${hook_temp}/selection.names"

  # A rename is a deletion and an addition, including for required policies.
  git diff --cached --name-status -z --no-renames >"${selection_names}" || return
  [[ -s "${selection_names}" ]] || return 0
  while IFS= read -r -d '' staged_status; do
    if ! IFS= read -r -d '' staged_file || [[ -z "${staged_file}" || ! "${staged_status}" =~ ^[ADMT]$ ]]; then
      printf '%s\n' 'pre-commit: invalid or unresolved staged change.' >&2
      return 1
    fi
    case "${staged_file}" in
    VERSION | SHA256SUMS | manifest.json)
      release_paths+=("${staged_file}")
      ;;
    esac
    if [[ "${hook_selection_scope}" == project ]] &&
      ! is_hook_owned_path "${staged_file}" "${owned_paths[@]}"; then
      continue
    fi
    classify_hook_path "${staged_file}" || return
    # Cross-file checks need the full index regardless of push test selection.
    case "${staged_file}" in
    tools/*.py | tools/quality/* | tools/repository-audit.sh | tools/repository-audit/* | \
      .githooks/* | .gitleaks.toml | .gitleaksignore | .betterleaks.toml | \
      .codespellrc | commitlint.config.cjs | .markdownlint* | */.markdownlint* | \
      .starter-kit-project.json | _starter-kit-files.json | tools/release-artifacts-requirements.txt)
      full_snapshot=true
      ;;
    esac
    case "${staged_file}" in
    tools/quality/PSScriptAnalyzerSettings.psd1 | tools/quality/yamllint.yaml)
      required_configuration_paths+=("${staged_file}")
      run_quality_declarations=true
      ;;
    tools/quality/* | tools/release-artifacts-requirements.txt)
      run_quality_declarations=true
      ;;
    .codespellrc)
      run_spelling_configuration=true
      ;;
    commitlint.config.cjs)
      run_commitlint_configuration=true
      ;;
    .markdownlint-cli2.yaml)
      required_configuration_paths+=("${staged_file}")
      run_markdown_configuration=true
      ;;
    esac
    [[ "${staged_status}" == A || "${staged_status}" == M ]] || continue
    case "${staged_file}" in
    *.md)
      markdown_paths+=("./${staged_file}")
      ;;
    *.yaml | *.yml)
      yaml_paths+=("./${staged_file}")
      ;;
    *.py)
      python_paths+=("./${staged_file}")
      ;;
    *.sh | .githooks/*)
      shell_paths+=("./${staged_file}")
      ;;
    *.js | *.cjs | *.mjs)
      javascript_paths+=("./${staged_file}")
      ;;
    tools/quality/PSScriptAnalyzerSettings.psd1)
      run_powershell_settings=true
      ;;
    *.ps1 | *.psd1 | *.psm1)
      powershell_paths+=("./${staged_file}")
      ;;
    *) continue ;;
    esac
    export_paths+=("${staged_file}")
  done <"${selection_names}"
  if [[ -n "${staged_status}" ]]; then
    printf '%s\n' 'pre-commit: truncated staged change inventory.' >&2
    return 1
  fi

  local staged_root="${hook_temp}/index"
  mkdir -p "${staged_root}" || return
  # Bound Markdownlint ignore and Actionlint project discovery to this index.
  mkdir -p "${staged_root}/.git" || return
  local check_status=0
  if [[ "${full_snapshot}" == true || "${hook_selection_scope}" == project ||
    "${run_workflows}" == true || ${#release_paths[@]} -gt 0 ]]; then
    git checkout-index -a --prefix="${staged_root}/" || check_status=$?
  else
    local export_names="${hook_temp}/export.names"
    local -a export_configs=(.gitleaks.toml .gitleaksignore tools/quality/versions.json
      tools/quality/check-versions.py tools/quality/install-external-tools.py
      tools/process_runner.py tools/quality/requirements.in tools/quality/requirements.lock
      tools/release-artifacts-requirements.txt tools/starter-kit-manifest.py
      tools/build-release-package.ps1
      tools/quality/package.json tools/quality/package-lock.json tools/quality/pyproject.toml)
    if ((${#markdown_paths[@]} > 0)); then
      export_configs+=(.gitignore '**/.gitignore' '.markdownlint*' '**/.markdownlint*')
    fi
    if ((${#yaml_paths[@]} > 0)); then
      export_configs+=(tools/quality/yamllint.yaml)
    fi
    if ((${#shell_paths[@]} > 0)); then
      export_configs+=(.shellcheckrc)
    fi
    if ((${#powershell_paths[@]} > 0)); then
      export_configs+=(tools/quality/PSScriptAnalyzerSettings.psd1)
    fi
    git ls-files -z -- "${export_configs[@]}" \
      >"${export_names}" || return
    if ((${#export_paths[@]} > 0)); then
      printf '%s\0' "${export_paths[@]}" >>"${export_names}" || return
    fi
    sort -zu -o "${export_names}" "${export_names}" || return
    git checkout-index -z --stdin --prefix="${staged_root}/" \
      <"${export_names}" || check_status=$?
  fi
  if ((check_status == 0)); then
    if [[ "${hook_selection_scope}" == project ]]; then
      resolve_validation_scope "${staged_root}" >/dev/null || check_status=$?
    fi
  fi
  if ((check_status == 0)); then
    run_hook_secret_scan "${staged_root}" || check_status=$?
  fi
  if ((check_status == 0)); then
    for staged_file in "${required_configuration_paths[@]}"; do
      if [[ ! -f "${staged_root}/${staged_file}" ]]; then
        printf 'pre-commit: staged %s is required.\n' \
          "${staged_file}" >&2
        check_status=1
        break
      fi
    done
  fi
  if ((check_status == 0)); then
    run_hook_runtime_preflight "${staged_root}" "${selection_python}" || check_status=$?
  fi
  if ((check_status == 0)) && [[ "${run_spelling_configuration}" == true ]]; then
    run_hook_spelling_configuration "${staged_root}" || check_status=$?
  fi
  if ((check_status == 0)) &&
    [[ "${run_commitlint_configuration}" == true ]]; then
    run_hook_commitlint_configuration "${staged_root}" || check_status=$?
  fi
  if ((check_status == 0)) &&
    [[ "${run_markdown_configuration}" == true ]]; then
    run_hook_markdown_configuration "${staged_root}" || check_status=$?
  fi
  if ((check_status == 0 && ${#markdown_paths[@]} > 0)); then
    run_hook_markdown "${staged_root}" "${markdown_paths[@]}" || check_status=$?
  fi
  if ((check_status == 0 && ${#yaml_paths[@]} > 0)); then
    run_hook_yaml "${staged_root}" "${yaml_paths[@]}" || check_status=$?
  fi
  if ((check_status == 0 && ${#python_paths[@]} > 0)); then
    run_hook_python_static "${staged_root}" "${python_paths[@]}" || check_status=$?
  fi
  if ((check_status == 0 && ${#shell_paths[@]} > 0)); then
    run_hook_shell_static "${staged_root}" "${shell_paths[@]}" || check_status=$?
  fi
  if ((check_status == 0 && ${#javascript_paths[@]} > 0)); then
    run_hook_javascript_static "${staged_root}" "${javascript_paths[@]}" || check_status=$?
  fi
  if ((check_status == 0)) && [[ "${run_powershell_settings}" == true ]]; then
    powershell_paths+=(./tools/quality/PSScriptAnalyzerSettings.psd1)
  fi
  if ((check_status == 0 && ${#powershell_paths[@]} > 0)); then
    run_hook_powershell_static "${staged_root}" "${powershell_paths[@]}" || check_status=$?
  fi
  if ((check_status == 0 && ${#release_paths[@]} > 0)); then
    run_hook_release_artifacts "${staged_root}" || check_status=$?
  fi
  if ((check_status == 0)) && [[ "${run_workflows}" == true ]]; then
    run_hook_workflows "${staged_root}" || check_status=$?
  fi
  return "${check_status}"
)

require_commit_message_file() {
  local commit_message_file="$1"
  if [[ -z "${commit_message_file}" ]]; then
    printf '%s\n' 'commit-msg: commit message file path is required.' >&2
    return 1
  fi
  if [[ ! -f "${commit_message_file}" ]]; then
    printf 'commit-msg: commit message file does not exist: %s\n' \
      "${commit_message_file}" >&2
    return 1
  fi
}

run_hook_commitlint() {
  local commit_message_file="$1"
  local expected_root="${2:-${repository_root}}"
  local commitlint_cmd
  commitlint_cmd="$(resolve_hook_node_tool commitlint)" || return
  local commitlint_config="${expected_root}/commitlint.config.cjs"
  if [[ ! -f "${commitlint_config}" ]]; then
    printf 'commit-msg: commitlint config does not exist: %s\n' \
      "${commitlint_config}" >&2
    return 1
  fi
  local python_cmd runtime_root="${repository_root}/tools/quality"
  python_cmd="$(resolve_hook_python)" || return
  if [[ "${commitlint_cmd}" == */node_modules/.bin/* ]]; then
    runtime_root="${commitlint_cmd%/node_modules/.bin/*}"
  fi
  local host_command
  host_command="$(to_hook_host_path "${commitlint_cmd}" "${python_cmd}")" || return
  "${python_cmd}" -B "${expected_root}/tools/quality/check-versions.py" \
    --quality-root "${expected_root}/tools/quality" --runtime \
    --runtime-root "${runtime_root}" --tool '@commitlint/cli' \
    --executable "@commitlint/cli=${host_command}" || return
  printf '%s\n' 'commit-msg: running commitlint on commit message.'
  "${commitlint_cmd}" \
    --edit "${commit_message_file}" \
    --config "${commitlint_config}"
}

run_hook_commit_msg() (
  local commit_message_file="${1:-}"
  require_commit_message_file "${commit_message_file}" || return
  local message_temp
  message_temp="$(mktemp -d "${TMPDIR:-/tmp}/commit-message-index.XXXXXX")" || return
  # The generated path is owned by this subshell's EXIT trap.
  # shellcheck disable=SC2329
  cleanup_message_index() {
    case "${message_temp}" in
    "${TMPDIR:-/tmp}"/commit-message-index.*) rm -rf -- "${message_temp}" ;;
    *)
      printf 'Refusing unexpected message snapshot: %s\n' "${message_temp}" >&2
      return 1
      ;;
    esac
  }
  trap cleanup_message_index EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
  local expected_root="${message_temp}/index"
  mkdir -p "${expected_root}" || return
  # Configurations can import any other tracked file from this index.
  git checkout-index -a --prefix="${expected_root}/" || return
  run_hook_commitlint "${commit_message_file}" "${expected_root}"
)

list_hook_push_changes() {
  local local_object_id="$1"
  local remote_object_id="$2"
  git --no-replace-objects diff --no-renames --name-status -z \
    "${remote_object_id}..${local_object_id}" --
}

# Inspect the pushed tree, never the active checkout. A consumer or a declared
# application check still needs the complete isolated checkout.
hook_documentation_snapshot() {
  local oid="$1" metadata="$2" entry path scope checks python_cmd
  mkdir "${metadata}" || return
  git --no-replace-objects ls-tree --full-tree -z "${oid}^{commit}" >"${metadata}/tree" || return
  while IFS= read -r -d '' entry; do
    path="${entry#*$'\t'}"
    case "${path,,}" in
    _starter-kit-files.json)
      printf 'clone\n'
      return
      ;;
    .starter-kit-project.json)
      if [[ "${path}" != .starter-kit-project.json || ! "${entry}" =~ ^100(644|755)\ blob\  ]]; then
        printf 'clone\n'
        return
      fi
      git --no-replace-objects cat-file blob "${oid}:${path}" >"${metadata}/${path}" || return
      ;;
    esac
  done <"${metadata}/tree"
  scope="$(resolve_validation_scope "${metadata}")" || return
  python_cmd="$(resolve_hook_python)" || return
  checks="$("${python_cmd}" -B "${audit_script_dir}/project_config.py" \
    --repository-root "${metadata}" --get checks)" || return
  if [[ "${scope}" == source && "${checks}" == '[]' ]]; then
    printf 'metadata\n'
  else
    printf 'clone\n'
  fi
}

require_remaining_python_tests() {
  local root="$1" inventory="$2" path
  git -C "${root}" ls-files -z -- ':(glob)tests/test_*.py' >"${inventory}" || return
  if [[ ! -s "${inventory}" ]]; then
    printf '%s\n' 'pre-push: no remaining py tests.' >&2
    return 1
  fi
  while IFS= read -r -d '' path; do
    if [[ ! "${path}" =~ ^tests/test_[A-Za-z0-9_]+\.py$ || ! -f "${root}/${path}" ]]; then
      printf 'pre-push: invalid remaining test: %s\n' "${path}" >&2
      return 1
    fi
  done <"${inventory}"
}

merge_hook_test_update() {
  local object_id="$1"
  local run_python_for_object="$2"
  local run_shell_for_object="$3"
  local modules_for_object="${4-*}"
  local workflows_for_object="${5:-false}"
  local shells_for_object="${6-*}"
  if [[ "${run_shell_for_object}" != true ]]; then
    shells_for_object=''
  fi
  local object_index

  for ((object_index = 0; object_index < ${#test_object_ids[@]}; object_index += 1)); do
    if [[ "${test_object_ids[object_index]}" == "${object_id}" ]]; then
      if [[ "${run_python_for_object}" == true ]]; then
        test_python_flags[object_index]=true
      fi
      if [[ "${run_shell_for_object}" == true ]]; then
        test_shell_flags[object_index]=true
        if [[ "${shells_for_object}" == '*' || "${test_shell_modules[object_index]:-}" == '*' ]]; then
          test_shell_modules[object_index]='*'
        else
          test_shell_modules[object_index]+=" ${shells_for_object}"
        fi
      fi
      if [[ "${workflows_for_object}" == true ]]; then
        test_workflow_flags[object_index]=true
      fi
      if [[ "${modules_for_object}" == '*' || "${test_python_modules[object_index]:-}" == '*' ]]; then
        test_python_modules[object_index]='*'
      else
        test_python_modules[object_index]+=" ${modules_for_object}"
      fi
      return
    fi
  done

  test_object_ids+=("${object_id}")
  test_python_flags+=("${run_python_for_object}")
  test_shell_flags+=("${run_shell_for_object}")
  test_shell_modules+=("${shells_for_object}")
  test_python_modules+=("${modules_for_object}")
  test_workflow_flags+=("${workflows_for_object}")
}

canonical_hook_directory() (
  local directory_path="$1"
  if [[ ! -d "${directory_path}" || -L "${directory_path}" ]]; then
    return 1
  fi
  cd -- "${directory_path}" || return
  pwd -P
)

validate_hook_clone() {
  local clone_root="$1"
  local expected_parent="$2"
  local expected_root
  local expected_git_dir
  local actual_top_level
  local actual_git_dir
  local actual_common_dir

  expected_parent="$(canonical_hook_directory "${expected_parent}")" || return
  expected_root="$(canonical_hook_directory "${clone_root}")" || return
  if [[ "$(dirname "${expected_root}")" != "${expected_parent}" ]]; then
    printf 'pre-push: clone escaped its temporary parent: %s\n' \
      "${expected_root}" >&2
    return 1
  fi
  expected_git_dir="$(canonical_hook_directory "${expected_root}/.git")" || {
    printf 'pre-push: clone Git directory is not local: %s\n' \
      "${expected_root}/.git" >&2
    return 1
  }
  actual_top_level="$(
    unset GIT_COMMON_DIR GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE
    git -C "${expected_root}" rev-parse --path-format=absolute --show-toplevel
  )" || return
  actual_top_level="$(canonical_hook_directory "${actual_top_level}")" || return
  actual_git_dir="$(
    unset GIT_COMMON_DIR GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE
    git -C "${expected_root}" rev-parse --path-format=absolute --absolute-git-dir
  )" || return
  actual_git_dir="$(canonical_hook_directory "${actual_git_dir}")" || return
  actual_common_dir="$(
    unset GIT_COMMON_DIR GIT_DIR GIT_INDEX_FILE GIT_WORK_TREE
    git -C "${expected_root}" rev-parse --path-format=absolute --git-common-dir
  )" || return
  actual_common_dir="$(canonical_hook_directory "${actual_common_dir}")" || return

  # Git Bash can name one directory through both drive and /tmp mounts.
  if [[ ! "${actual_top_level}" -ef "${expected_root}" || ! "${actual_git_dir}" -ef "${expected_git_dir}" || ! "${actual_common_dir}" -ef "${expected_git_dir}" ]]; then
    printf '%s\n' \
      'pre-push: refusing clone with redirected repository paths.' >&2
    return 1
  fi

  validated_hook_root="${expected_root}"
  validated_hook_git_dir="${expected_git_dir}"
}

run_hook_affected_tests() {
  local pushed_root="$1"
  local run_python="$2"
  local run_shell="$3"
  local modules="${4:-*}"
  local run_workflows="${5:-false}"
  local shell_modules="${6-*}"
  local python_cmd
  if [[ "${run_python}" == true ]]; then
    python_cmd="$(resolve_hook_python)" || return
    printf '%s\n' 'pre-push: running affected Python tests.'
    # The child Bash expands its positional arguments.
    # shellcheck disable=SC2016
    run_hook_test_family Python bash -c '
      cd -- "$1" || exit
      python_cmd="$2"
      modules="$3"
      if [[ "${modules}" == "*" ]]; then
        exec "${python_cmd}" -B -m unittest discover -s tests -p "test_*.py"
      fi
      read -r -a selected_modules <<<"${modules}"
      seen_modules=" "
      for module in "${selected_modules[@]}"; do
        [[ "${seen_modules}" != *" ${module} "* ]] || continue
        seen_modules+="${module} "
        [[ -f "tests/${module}" ]] || { printf "Missing affected test: %s\n" "${module}" >&2; exit 1; }
        "${python_cmd}" -B -m unittest discover -s tests -p "${module}" || exit $?
      done
    ' hook-python-family "${pushed_root}" "${python_cmd}" "${modules}" || return
  fi
  if [[ "${run_shell}" == true ]]; then
    if [[ "${shell_modules}" == '*' ]]; then
      shell_modules="$(list_shell_suites "${pushed_root}")" || return
    fi
    if [[ -z "${shell_modules}" ]]; then
      printf '%s\n' 'pre-push: mandatory shell selection is empty.' >&2
      return 1
    fi
    printf '%s\n' 'pre-push: running affected shell tests.'
    # The child Bash expands its positional arguments.
    # shellcheck disable=SC2016
    run_hook_test_family Shell bash -c '
      cd -- "$1" || exit
      modules="$2"
      read -r -a selected_modules <<<"${modules}"
      seen_modules=" "
      for shell_test in "${selected_modules[@]}"; do
        [[ "${seen_modules}" != *" ${shell_test} "* ]] || continue
        seen_modules+="${shell_test} "
        [[ "${shell_test}" =~ ^test_[A-Za-z0-9_]+\.sh$ && ! -L tests && ! -L "tests/${shell_test}" && -f "tests/${shell_test}" ]] ||
          { printf "Invalid or missing affected test: %s\n" "$shell_test" >&2; exit 1; }
        bash "tests/${shell_test}" || exit $?
      done
    ' hook-shell-family "${pushed_root}" "${shell_modules}" || return $?
  fi
  if [[ "${run_workflows}" == true ]]; then
    run_hook_workflows "${pushed_root}" push || return
  fi
}

run_hook_workflows() (
  cd "$1" || return
  local actionlint_cmd python_cmd
  actionlint_cmd="$(resolve_hook_command registry actionlint actionlint.exe)" || return
  python_cmd="$(resolve_hook_python)" || return
  # Pre-commit already checks the selected tools against the index.
  if [[ "${2:-}" == push ]]; then
    local host_command
    host_command="$(to_hook_host_path "${actionlint_cmd}" "${python_cmd}")" || return
    "${python_cmd}" -B "${audit_script_dir}/quality/check-versions.py" \
      --quality-root tools/quality --runtime --tool actionlint \
      --executable "actionlint=${host_command}" || return
  fi
  PATH="${repository_root}/tools/quality/external/bin:${PATH}" "${actionlint_cmd}" || return
  "${python_cmd}" -B tools/repository-audit/workflow-contracts.py --repository-root .
)

run_hook_release_check() {
  local local_ref="$1"
  local remote_ref="$2"
  local tag_name="${remote_ref#refs/tags/}"
  if [[ ! "${tag_name}" =~ ${hook_semver_tag_pattern} ]]; then
    printf 'pre-push: refusing non-SemVer release tag: %s\n' \
      "${tag_name}" >&2
    return 1
  fi
  local python_cmd
  python_cmd="$(resolve_hook_python)" || return
  printf 'pre-push: validating release artifacts for %s.\n' "${tag_name}"
  "${python_cmd}" "${repository_root}/tools/release-artifacts.py" check \
    --expected-ref "${tag_name}" \
    --treeish "${local_ref}^{commit}" \
    --repository-root "${repository_root}"
}

run_hook_test_family() {
  local family_name="$1"
  shift
  local suite_status=0
  local timeout_cmd
  timeout_cmd="$(resolve_hook_command system timeout)" || return

  "${timeout_cmd}" --kill-after=1s "${hook_test_timeout_seconds}s" "$@" ||
    suite_status=$?
  if ((suite_status == 124 || suite_status == 137)); then
    printf 'pre-push: affected %s test family timed out after %s seconds.\n' \
      "${family_name}" "${hook_test_timeout_seconds}" >&2
    return 124
  fi
  return "${suite_status}"
}

run_hook_pre_push() (
  local git_local_variables git_variable
  git_local_variables="$(git rev-parse --local-env-vars)" || return
  # Clone and test commands must discover their own repository from cwd.
  # This subshell keeps the calling push environment unchanged.
  while IFS= read -r git_variable; do
    unset "${git_variable}"
  done <<<"${git_local_variables}"
  local remote_url="${2:-}"
  local local_ref
  local local_object_id
  local remote_ref
  local remote_object_id
  local changed_path
  local change_status
  local update_index=0
  local hook_temp
  local hook_temp_parent
  hook_temp_parent="$(canonical_hook_directory "${TMPDIR:-/tmp}")" || return
  hook_temp="$(mktemp -d "${hook_temp_parent}/pre-push-oid.XXXXXX")" || return
  hook_temp="$(canonical_hook_directory "${hook_temp}")" || return
  if [[ "$(dirname "${hook_temp}")" != "${hook_temp_parent}" ||
  "$(basename "${hook_temp}")" != pre-push-oid.* ]]; then
    printf 'pre-push: invalid temporary directory: %s\n' "${hook_temp}" >&2
    return 1
  fi
  # Invoked by the scoped EXIT trap.
  # shellcheck disable=SC2329
  cleanup_hook_pre_push() {
    local cleanup_root
    cleanup_root="$(canonical_hook_directory "${hook_temp}")" || {
      printf 'Refusing to remove unexpected pre-push path: %s\n' \
        "${hook_temp}" >&2
      return 1
    }
    if [[ "${cleanup_root}" != "${hook_temp}" ||
      "$(dirname "${cleanup_root}")" != "${hook_temp_parent}" ||
      "$(basename "${cleanup_root}")" != pre-push-oid.* ]]; then
      printf 'Refusing to remove unexpected pre-push path: %s\n' \
        "${cleanup_root}" >&2
      return 1
    fi
    rm -rf -- "${cleanup_root}"
  }
  trap cleanup_hook_pre_push EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM

  local -a test_object_ids=()
  local -a test_python_flags=()
  local -a test_shell_flags=()
  local -a test_shell_modules=()
  local -a test_python_modules=()
  local -a test_workflow_flags=()
  local deleted_test_families=''
  local required_snapshots=' '
  local -a release_updates=()
  local hook_selection_scope=source

  while read -r local_ref local_object_id remote_ref remote_object_id; do
    if [[ -z "${local_ref:-}" ]] ||
      is_hook_zero_object_id "${local_object_id}"; then
      continue
    fi
    if [[ "${remote_ref}" == refs/tags/v* ]]; then
      release_updates+=("${local_object_id}" "${remote_ref}")
      local tagged_commit_id
      tagged_commit_id="$(git --no-replace-objects rev-parse --verify "${local_object_id}^{commit}")" || return
      required_snapshots+="${tagged_commit_id} "
      merge_hook_test_update "${tagged_commit_id}" false false '' false
      continue
    fi
    local run_python=false
    local run_shell=false
    local documentation_only=true
    local run_workflows=false python_modules='' shell_modules=''
    if is_hook_zero_object_id "${remote_object_id}"; then
      run_python=true
      run_shell=true
      python_modules='*'
      shell_modules='*'
      run_workflows=true
    else
      local changes_path="${hook_temp}/changes.${update_index}"
      if list_hook_push_changes \
        "${local_object_id}" "${remote_object_id}" >"${changes_path}"; then
        :
      else
        change_status=$?
        return "${change_status}"
      fi
      while IFS= read -r -d '' change_status; do
        IFS= read -r -d '' changed_path || return 1
        [[ "${changed_path}" == *.md ]] || documentation_only=false
        classify_hook_path "${changed_path}"
        if [[ "${change_status}" == D && "${changed_path}" =~ ^tests/test_[^/]*\.(py|sh)$ ]]; then
          deleted_test_families+=" ${local_object_id}.${BASH_REMATCH[1]}"
        fi
      done <"${changes_path}"
    fi
    if [[ "${documentation_only}" != true || "${remote_ref}" != refs/heads/* ]]; then
      required_snapshots+="${local_object_id} "
    fi
    merge_hook_test_update \
      "${local_object_id}" "${run_python}" "${run_shell}" \
      "${python_modules}" "${run_workflows}" "${shell_modules}"
    update_index=$((update_index + 1))
  done

  if ((${#test_object_ids[@]} > 0)); then
    local source_node_bin="${repository_root}/tools/quality/node_modules/.bin"
    if command -v cygpath >/dev/null 2>&1; then
      source_node_bin="$(cygpath -u "${source_node_bin}")"
    fi
    export PATH="${source_node_bin}:${PATH}"
    for ((update_index = 0; update_index < ${#test_object_ids[@]}; update_index += 1)); do
      local pushed_oid="${test_object_ids[update_index]}"
      if [[ "${test_python_flags[update_index]}" == false &&
        "${test_shell_flags[update_index]}" == false &&
        "${test_workflow_flags[update_index]}" == false &&
        "${required_snapshots}" != *" ${pushed_oid} "* ]]; then
        local metadata="${hook_temp}/metadata.${update_index}" snapshot
        snapshot="$(hook_documentation_snapshot "${pushed_oid}" "${metadata}")" || return
        if [[ "${snapshot}" == metadata ]]; then
          printf 'Core validation scope: source (pushed revision %s)\n' "${pushed_oid}"
          run_project_checks "${metadata}" || return
          continue
        fi
      fi
      local pushed_root="${hook_temp}/repository.${update_index}"
      if env GIT_ALLOW_PROTOCOL=file git clone \
        --quiet --local --no-hardlinks --no-checkout -- \
        "${repository_root}" "${pushed_root}"; then
        :
      else
        change_status=$?
        return "${change_status}"
      fi
      local validated_hook_root=''
      local validated_hook_git_dir=''
      validate_hook_clone "${pushed_root}" "${hook_temp}" || return
      if git \
        --git-dir="${validated_hook_git_dir}" \
        --work-tree="${validated_hook_root}" \
        checkout --quiet --detach --force \
        "${test_object_ids[update_index]}"; then
        :
      else
        change_status=$?
        return "${change_status}"
      fi
      if git \
        --git-dir="${validated_hook_git_dir}" \
        --work-tree="${validated_hook_root}" \
        remote set-url origin "${remote_url}"; then
        :
      else
        change_status=$?
        return "${change_status}"
      fi
      local pushed_scope
      pushed_scope="$(resolve_validation_scope "${validated_hook_root}")" || return
      printf 'Core validation scope: %s (pushed revision %s)\n' \
        "${pushed_scope}" "${test_object_ids[update_index]}"
      if [[ "${pushed_scope}" == source ]]; then
        # A rename is a deletion and an addition. Rebuild only the affected family.
        if [[ "${deleted_test_families} " == *" ${pushed_oid}.py "* ]]; then
          require_remaining_python_tests "${validated_hook_root}" "${hook_temp}/remaining" || return
          test_python_modules[update_index]='*'
        fi
        if [[ "${deleted_test_families} " == *" ${pushed_oid}.sh "* ]]; then
          test_shell_modules[update_index]='*'
        fi
        run_hook_affected_tests \
          "${validated_hook_root}" \
          "${test_python_flags[update_index]}" \
          "${test_shell_flags[update_index]}" \
          "${test_python_modules[update_index]}" \
          "${test_workflow_flags[update_index]}" \
          "${test_shell_modules[update_index]}" || return
      else
        (
          # Keep using the caller's installed tools when checking a project clone.
          local hook_tool_root="${repository_root}"
          repository_root="${validated_hook_root}"
          cd "${repository_root}" || return
          run_consumer_core fast
        ) || return
      fi
      run_project_checks "${validated_hook_root}" || return
    done
  fi

  for ((update_index = 0; update_index < ${#release_updates[@]}; update_index += 2)); do
    run_hook_release_check \
      "${release_updates[update_index]}" \
      "${release_updates[update_index + 1]}" || return
  done
)
