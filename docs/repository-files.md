# Repository files

## Purpose

This document lists the files and directories that belong to this repository
template.

## Scope

This inventory describes the tracked files and directories of the starter
repository. It also documents `_starter-kit-files.json`, which the builder
generates in the initialization ZIP. See
[Consumer package composition](#consumer-package-composition) for the files
the builder replaces or excludes.

## Status definitions

- `required`: included in the base template.
- `optional`: included in the template, but safe to remove or adapt in
  downstream projects.
- `deferred`: intentionally postponed until a concrete need is confirmed.
- `rejected`: intentionally excluded from the template.
- `duplicate`: excluded because another path owns the same responsibility.

## File and directory records

### `.agents/`

- Type: `directory`
- Status: `optional`
- Goal: Stores repository-scoped Codex agent assets.
- Usage: Codex discovers checked-in skills from `.agents/skills` when working
  in this repository.
- Notes: Keep agent assets generic, explicit, and documented in this
  inventory.

### `.agents/skills/`

- Type: `directory`
- Status: `optional`
- Goal: Stores reusable Codex skills for repository workflows.
- Usage: Invoke skills explicitly when their workflow is requested.
- Notes: Keep each skill focused and avoid auxiliary documentation files.

### `.agents/skills/git-commit-push-tag/`

- Type: `directory`
- Status: `optional`
- Goal: Provides the canonical guarded SemVer analysis and publication
  workflow.
- Usage: Use through `$git-commit-push-tag` only when explicitly requested.
- Notes: Repository mutation requires an explicit bump. GitHub Release
  publication requires a separate explicit parameter and a successful
  preflight of common release workflows and GitHub App configuration. Package
  CI applies only when the exact `asphyx0r/git-starter-kit` remote is active.

### `.agents/skills/git-commit-push-tag/SKILL.md`

- Type: `file`
- Status: `optional`
- Goal: Loads the canonical guarded Git workflow instructions.
- Usage: Codex loads this file after explicit skill invocation.
- Notes: The canonical reference is the generic behavioral source of truth and
  loads a separate starter-only release extension when applicable.

### `.agents/skills/git-commit-push-tag/agents/`

- Type: `directory`
- Status: `optional`
- Goal: Stores Codex app metadata for the `git-commit-push-tag` skill.
- Usage: Keep machine-facing metadata separate from the skill instructions.
- Notes: Include only metadata needed for discovery, policy, or dependencies.

### `.agents/skills/git-commit-push-tag/agents/openai.yaml`

- Type: `file`
- Status: `optional`
- Goal: Configures display metadata and explicit-invocation policy for the
  `git-commit-push-tag` skill.
- Usage: Codex uses this metadata in skill UI and invocation policy handling.
- Notes: Advertises the guarded release flow while
  `allow_implicit_invocation` remains `false`.

### `.agents/skills/git-commit-push-tag/references/`

- Type: `directory`
- Status: `optional`
- Goal: Stores the canonical workflow loaded by the skill.
- Usage: Keep behavioral reference files beside the skill that consumes them.
- Notes: Do not duplicate the canonical workflow in `SKILL.md`.

### `.agents/skills/git-commit-push-tag/references/git-commit-push-tag.txt`

- Type: `file`
- Status: `optional`
- Goal: Defines canonical bump analysis, exact-file commit validation, explicit
  release-artifact preparation, remote audit preflight, tag, atomic final push,
  synchronization, and generic GitHub Release behavior.
- Usage: Read completely before the skill takes any action or runs Git.
- Notes: Preserve this file as the generic behavioral source of truth. It
  requires the common `Agent rules update` and `Repository audit` release runs.
  Protected or shared targets use one guarded PR per preparation intention,
  followed by the exact target audit and merged-tree validation. The preflight
  push filter must cover the unique release-preflight ref. The starter-only
  extension adds its package release contract and canonical validation pilot.

### `.agents/skills/git-commit-push-tag/references/git-starter-kit-release-package.txt`

- Type: `file`
- Status: `optional`
- Goal: Defines the canonical validation pilot, orders starter-manifest and
  release-artifact preparation, then adds the package CI and three-asset gate used only by
  `asphyx0r/git-starter-kit`.
- Usage: Load only through the generic skill when its exact remote matches.
- Notes: This source-repository extension adds `Release package`, prerelease
  promotion, sealed build/publication separation, both ZIP digests, the exact
  checksum asset, and provenance checks without duplicating common release-run
  controls. Early prechecks, supplemental evidence validity and single-owner
  monitoring preserve every mandatory gate. It is excluded from packages distributed to derived
  repositories.

### `.betterleaks.toml`

- Type: `file`
- Status: `required`
- Goal: Defines strict Betterleaks secret scanning rules while retaining all
  rules built into the installed scanner.
- Usage: Betterleaks loads it automatically from the target repository root.
- Notes: Keep it byte-for-byte identical to `.gitleaks.toml`. Local rules catch
  credential assignments, authorization headers, and credentials in service
  URIs while allowing only explicit placeholders and variable references.

### `.codespellrc`

- Type: `file`
- Status: `required`
- Goal: Configures Codespell for lightweight spelling checks.
- Usage: Run `codespell` from the repository root.
- Notes: Checks hidden files, file names, and tracked workspace configs while
  skipping generated, dependency, report, cache, runtime, temporary, archive,
  binary, and canonical French reference paths.

### `.editorconfig`

- Type: `file`
- Status: `required`
- Goal: Defines editor-level formatting defaults for a polyglot template.
- Usage: Editors and IDEs that support EditorConfig apply these settings.
- Notes: Keep rules language-family oriented rather than framework-specific,
  with a dedicated Git config rule for tab-indented config templates.

### `.gitattributes`

- Type: `file`
- Status: `required`
- Goal: Defines Git text normalization and common binary formats.
- Usage: Git normalizes text to LF and preserves CRLF for Windows scripts.
- Notes: Keep the binary list focused on common formats.

### `.gitleaks.toml`

- Type: `file`
- Status: `required`
- Goal: Defines strict Gitleaks secret scanning rules while retaining all rules
  built into the installed scanner.
- Usage: Gitleaks loads it automatically from the target repository root.
- Notes: Keep it byte-for-byte identical to `.betterleaks.toml`. The starter-kit
  upgrade strategy merges downstream customizations instead of replacing them.

### `.github/`

- Type: `directory`
- Status: `required`
- Goal: Stores GitHub-specific community and collaboration files.
- Usage: Keep GitHub files here when the platform expects this location.
- Notes: Avoid duplicating root-level files in this directory.

### `.github/CODEOWNERS`

- Type: `file`
- Status: `optional`
- Goal: Assigns ownership of the canonical source repository to its verified
  maintainer.
- Usage: GitHub applies the single catch-all rule to every repository path.
- Notes: Contains exactly `* @asphyx0r`. This repository-specific ownership
  file is source-only and is not distributed to derived repositories.

### `.github/dependabot.yml`

- Type: `file`
- Status: `required`
- Goal: Requests regular dependency updates for maintained automation and
  quality toolchains.
- Usage: Dependabot checks GitHub Actions at the repository root and the Python
  and npm declarations under `tools/quality/` every week.
- Notes: Defines only the three verified ecosystems, directories, and weekly
  schedules. Cumulative upgrades merge downstream customizations instead of
  replacing them.

### `.github/ISSUE_TEMPLATE/`

- Type: `directory`
- Status: `optional`
- Goal: Stores GitHub issue templates for common repository feedback.
- Usage: GitHub uses these files to prefill new issue forms.
- Notes: Keep templates lightweight and avoid project-specific automation.

### `.github/ISSUE_TEMPLATE/bug_report.md`

- Type: `file`
- Status: `optional`
- Goal: Guides issue authors through a clear bug report.
- Usage: Use for reproducible problems with repository files or templates.
- Notes: Keep reproduction and verification prompts concise.

### `.github/ISSUE_TEMPLATE/documentation.md`

- Type: `file`
- Status: `optional`
- Goal: Guides issue authors through documentation feedback.
- Usage: Use for unclear, missing, outdated, or incorrect documentation.
- Notes: Prefer concrete locations and proposed wording.

### `.github/ISSUE_TEMPLATE/feature_request.md`

- Type: `file`
- Status: `optional`
- Goal: Guides issue authors through proposed repository improvements.
- Usage: Use for reusable starter-kit improvements or template additions.
- Notes: Keep proposals scoped and tied to a concrete need.

### `.github/PULL_REQUEST_TEMPLATE.md`

- Type: `file`
- Status: `required`
- Goal: Provides a lightweight GitHub pull request template.
- Usage: GitHub uses this file to prefill pull request descriptions.
- Notes: Guide review without introducing CI/CD requirements.

### `.github/workflows/`

- Type: `directory`
- Status: `optional`
- Goal: Stores GitHub Actions workflows for repository-level automation.
- Usage: Keep only lightweight, generic workflows in this directory.
- Notes: Avoid adding application build, test, deploy, or release pipelines
  unless a concrete project need is approved.

### `.github/workflows/repository-audit.yml`

- Type: `file`
- Status: `optional`
- Goal: Runs the shared repository audit and publishes one aggregate required
  check on GitHub Actions.
- Usage: Executes on every branch and tag push without path filters, pull
  requests targeting `main` or `master`, published releases, and manual dispatch.
  Reference deletions report that no new commit exists and skip content checks.
- Notes: The seven-job graph contains activation, two fresh OS checks, one
  common qualification decision, two conditional heavy OS suites and the
  aggregate. Linux uses Ubuntu 24.04 with Python 3.11. Windows Server 2025
  runs Python 3.14 and also checks selected source workflow contracts on
  Python 3.15. Both platforms use Node.js 24.20.0, actions pinned by SHA,
  locked Python and npm dependencies, and the integrity-pinned external-tool
  installer without a Go bootstrap. Download caches use the dependency locks and runtime
  policy. Installs still verify
  hashes and disable npm lifecycle scripts. Each dependency family is installed
  once per isolated job. Superseded PR and ordinary branch-push runs are cancelled;
  tags, releases, manual runs and release-preflight branches retain their evidence.
  Project checks execute inside both OS jobs, including in consumers. Source
  coverage is measured on both OSes; Linux keeps its floors and the aggregate
  verifies matching artifact inputs before enforcing the combined floors. The
  aggregate requires both environments and uses `Repository audit` for
  automatic events and `Repository audit (manual)` for manual runs. The
  aggregate uses a depth-one checkout; OS jobs retain full commit history.
  A default-disabled manual `qualification_experiment` input adds six native
  samples and their experimental aggregate; ordinary seven-job checks remain
  unchanged. See the accepted F14 protocol in `docs/release-package.md`.
  The narrowly guarded source-only
  [qualification protocol](release-package.md#controlled-ci-qualification)
  can reuse one original OS pair; local exhaustive profiles remain complete.
  Read-only permissions and disabled checkout credential persistence keep
  checked-out audit code unprivileged. Linux also
  runs the `npm-security.py audit` gate and pip-audit on both Python locks:
  all high/critical npm advisories and audit errors block the job, and the
  complete raw npm report remains visible. Ordinary
  branch pushes and PRs have separate runs. Existing branch pushes validate
  the pushed commit range. CI retrieves the exact previous commit if a rewritten
  push left it outside the checkout; retrieval failures block the audit. Local
  profiles remain read-only. New refs and stable tags use the highest reachable
  stable tag as their baseline. The release-preflight activation guard remains
  limited to preflight branches; other tags are audited without publishing a
  release unless they satisfy the release workflow's SemVer contract.

### `.github/workflows/guarded-pull-request-merge.yml`

- Type: `file`
- Status: `optional`
- Goal: Revalidates and squash-merges a sealed pull request without executing
  pull request code.
- Usage: Runs only for the typed `guarded-squash-merge` repository dispatch
  sent by `tools/merge-pull-request.py`.
- Notes: Checks out immutable `github.sha` without credentials, validates with
  the read-only workflow token, and mints the existing App token only for a
  second validation and exact merge. The token is limited to `contents: write`
  and `pull-requests: write`; concurrency is deterministic per pull request and
  does not cancel an active run. Cumulative packages distribute this workflow
  with the default `replace` strategy. Its presence does not activate GitHub
  enforcement.

### `.github/workflows/agent-rules-update.yml`

- Type: `file`
- Status: `required`
- Goal: Keeps each initialized repository aligned with the latest canonical
  agent-rule release without a central repository registry.
- Usage: Runs daily and on published releases when automatic synchronization
  is enabled, or by an allowed manual dispatch on the default branch. Opens a
  repository-local pull request when the seven rule files change.
- Notes: Resolves and seals the exact canonical rule transfer before minting
  the target-repository GitHub App token in the publishing job. The publishing
  phase revalidates source, base, transfer hashes, and the target ref before a
  lease-protected push and pull request update. It restricts changes to the
  seven rules and provenance, preserves customized rule files, and runs in the
  starter kit as well as downstream repositories. Its prepare and publish
  checkouts use depth one; transfer validation binds exact objects and refs. When
  `.starter-kit-project.json` exists, `automations.agentRulesSync` controls
  scheduled and release-triggered synchronization; manual synchronization
  remains available on the default branch even when that flag is `false`.
  Only without this configuration file does `AGENT_RULES_SYNC_ENABLED=false`
  suspend scheduled and manual jobs while published releases still synchronize.
  Cumulative upgrades replace this universal workflow. The guarded release flow
  requires the repository
  variable `AGENT_RULES_APP_CLIENT_ID` and secret
  `AGENT_RULES_APP_PRIVATE_KEY` before publication, then requires the exact
  automatic release run to succeed.

### `.github/workflows/release-package.yml`

- Type: `file`
- Status: `optional`
- Goal: Builds and uploads two release ZIPs plus their checksum manifest, then
  promotes a validated prerelease.
- Usage: Runs when a release is published or manually through workflow
  dispatch.
- Notes: A read-only `build` job validates the canonical repository and release
  inputs, installs each locked quality environment once, and seals exactly the
  full package, upgrade toolkit, and `SHA256SUMS` as three regular files.
  The read-only `release-checks` job verifies the release and passes its ID to
  `publish`. Only `publish` has `contents: write` and the `release` environment.
  It runs without a checkout and never executes downloaded payloads. It checks
  the three names and SHA-256 values before exposing its write-scoped token.
  Before changing assets, it verifies the release ID and confirms that the
  tag still points to the checked commit. It compares all remote assets,
  reuses identical uploads and sends only missing files. It refuses mismatches,
  duplicates and unknown assets; an absent digest is verified by streaming
  the exact asset ID. Only a confirmed empty `starter` residue is repairable.
  Tag-scoped concurrency does not cancel an in-progress run. Automatic runs use
  `latest` and promote a prerelease only after checking the release identity
  and all three remote assets again; manual runs validate an
  explicit release tag and never promote. Actions are pinned by SHA, checkout
  credentials are not persisted, and all three jobs are limited to the exact
  canonical repository. This source-only workflow is excluded from derived
  packages.

### `.github/workflows/historical-release-repair.yml`

- Type: `file`
- Status: `optional`
- Goal: Qualifies and publishes repairs for six allowlisted historical releases.
- Usage: Dispatch from the trusted default branch, review dry-run candidates,
  then publish the exact selected candidate artifact and hash.
- Notes: Separates read-only qualification from isolated publication, preserves
  existing tags and assets, and never promotes a historical repair to latest.
  Read-only `v2.8.0` preparation requires an operator-authenticated draft
  observation; publication still requires live release-state validation.
  This source-only workflow is excluded from consumer packages.

### `.github/workflows/release-artifacts.yml`

- Type: `file`
- Status: `required`
- Goal: Validates the three release-identification artifacts for every pushed
  SemVer tag.
- Usage: Runs automatically on tag pushes matching `v*`.
- Notes: Uses Python 3.11 through `actions/setup-python@v7.0.0` pinned by SHA,
  installs the hash-locked validator without interactive input, reads the exact
  tagged Git tree, and blocks the `Release artifacts` check when `VERSION`,
  `SHA256SUMS`, or `manifest.json` is missing, stale, or inconsistent.

### `.githooks/`

- Type: `directory`
- Status: `optional`
- Goal: Stores versioned Git hooks for local repository validation.
- Usage: Enable with `git config core.hooksPath .githooks` when local hooks are
  desired.
- Notes: Each hook is a minimal wrapper around a repository-audit hook profile;
  it does not duplicate checks, install dependencies, or modify files. The
  initializers activate this directory only in repositories they create. The
  guarded release skill forces this path for every commit independently of
  local Git configuration.

### `.githooks/commit-msg`

- Type: `file`
- Status: `optional`
- Goal: Blocks commits when commit messages fail scoped Conventional Commit
  validation.
- Usage: Runs after local hook activation or through a guarded commit that
  explicitly sets `core.hooksPath=.githooks`.
- Notes: Delegates the message-file argument and exit status to the shared
  `hook-commit-msg` profile, which uses `commitlint.config.cjs`.

### `.githooks/pre-commit`

- Type: `file`
- Status: `optional`
- Goal: Blocks commits when applicable staged source, configuration,
  documentation, or release artifacts fail validation.
- Usage: Runs through Git after `core.hooksPath` points to `.githooks`.
- Notes: Delegates to the shared `hook-pre-commit` profile. It checks only the
  staged snapshot with the applicable Markdown, YAML, Python, Bash, JavaScript,
  PowerShell, quality-declaration, spelling-configuration, Commitlint-
  configuration, and release-artifact validators. It reports formatting drift
  but never formats or installs dependencies. A mandatory pinned Gitleaks scan
  uses the index and its scanner configuration. Simple checks export only
  required indexed paths; checks needing repository context use the full index.

### `.githooks/pre-push`

- Type: `file`
- Status: `required`
- Goal: Runs affected test families against pushed commits and validates every
  pushed SemVer release tag.
- Usage: Runs through Git after `core.hooksPath` points to `.githooks`.
- Notes: Delegates its input and arguments to the shared `hook-pre-push`
  profile. The profile checks out each affected pushed object in a validated
  disposable local clone, assigns that clone the pushed remote URL, runs the
  selected Python and shell suites, and validates each pushed `refs/tags/v*`
  tree with the tracked release artifact tool. A documentation-only source
  change can skip the clone when no checks apply to that revision. Shared and
  unknown paths select all Python tests and the full shell suite inventory.
  Selected test families have a 900-second limit. Workflow changes also run
  the pinned Actionlint and semantic contracts. Historical and non-release
  refs retain their classification.

### `.gitignore`

- Type: `file`
- Status: `required`
- Goal: Prevents common local files and generated artifacts from commits.
- Usage: Git excludes matching paths from normal version control.
- Notes: Excludes active local defaults (editor recovery files, root local
  credentials, and root IntelliJ state) and starter runtime storage. Optional
  project-owned credential, IDE, and generated paths stay commented so shared
  configuration, sanitized fixtures, sources, tests, and lock files remain
  trackable. Generated audit reports and subdirectories under `audits/` are
  ignored; only `audits/.gitkeep` is tracked.

### `.gitmessage`

- Type: `file`
- Status: `required`
- Goal: Provides a reusable commit message template.
- Usage: Copy its structure into the temporary message file that will be
  validated and committed unchanged.
- Notes: Advisory only; it uses scoped Conventional Commit examples and does
  not enforce commit validation.

### `.markdownlint-cli2.yaml`

- Type: `file`
- Status: `required`
- Goal: Defines the portable Markdown lint baseline shared by generated
  repositories.
- Usage: Markdownlint CLI tools load it from the repository root.
- Notes: Keeps the default rules while allowing 120-character lines outside
  code blocks, headings, and tables, and limits duplicate-heading checks to
  sibling sections. Repository-specific proper-name and link-style policies
  remain local extensions.

### `.starter-kit-project.json`

- Type: `file`
- Status: `required`
- Goal: Declares the source repository role, release kind and automation
  settings.
- Usage: Keep the source role and deployment releases enabled for starter
  maintenance.
- Notes: All three automations are enabled. The builder generates separate
  defaults for new projects.

### `.vscode/`

- Type: `directory`
- Status: `optional`
- Goal: Stores Visual Studio Code workspace recommendations.
- Usage: VS Code reads supported workspace files from this directory.
- Notes: Keep only generic recommendations that fit the starter kit.

### `.vscode/extensions.json`

- Type: `file`
- Status: `optional`
- Goal: Recommends VS Code extensions useful for this starter kit.
- Usage: VS Code suggests these extensions when the repository is opened.
- Notes: Keep recommendations generic and avoid personal preferences.

### `.vscode/settings.json`

- Type: `file`
- Status: `optional`
- Goal: Defines shared VS Code workspace defaults for this starter kit.
- Usage: VS Code applies these settings when the repository is opened.
- Notes: Keep settings aligned with `.editorconfig` and generic editor
  recommendations. Format-on-save settings are human VS Code defaults only;
  they do not permit agents to run formatters or automatic fixers.

### `_agent-rules-source.json`

- Type: `file`
- Status: `required`
- Goal: Records repository, upstream starter-kit, and agent-rules provenance.
- Usage: The autonomous synchronization workflow updates agent-rules data. A
  cumulative starter-kit upgrade updates only `repository` and `starterKit`.
  Release packaging validates the combined provenance.
- Notes: Schema 3 retains repository and starter-kit provenance, records source
  file hashes, and lists customized rule files under `preservedFiles`.

### `_starter-kit-files.json`

- Type: `file`
- Status: `optional`
- Goal: Records the managed files in an enriched release package.
- Usage: The builder generates it inside the ZIP. Initialization requires it,
  and cumulative upgrades use it to identify managed files.
- Notes: Schema 3 stores raw and canonical SHA-256 digests, content kinds, Git
  modes, and `agent-rules`, `replace`, `merge`, `initialize-only`, or
  `starter-kit-state` strategies. The manifest does not include its own
  digest. The initializer checks raw SHA-256 values for schemas 1 through 3.
  See [Package integrity before initialization](release-package.md#package-integrity-before-initialization)
  for editable paths and the optional `GSK_TRUSTED_INVENTORY_SHA256` check.

### `starter-kit-manifest.json`

- Type: `file`
- Status: `required`
- Goal: Records the original and current published starter-kit core baselines.
- Usage: Inspect `source` for the release used to derive the repository and
  `current` for the most recent cumulative core upgrade.
- Notes: Generated only in the canonical repository before a release tag and
  distributed to direct clones, forks, and release packages. Its sorted core
  inventory stores raw and canonical SHA-256 digests, content kinds, Git
  modes, and upgrade strategies. Cumulative upgrades preserve `source` and
  replace `current` plus the core inventory.

### `VERSION`

- Type: `file`
- Status: `optional`
- Goal: Stores the exact SemVer number of the release identified by the tag.
- Usage: Read the single UTF-8 line without the tag's leading `v`.
- Notes: Generated in the canonical source repository immediately before each
  release tag. Starter packages omit this source-release state so derived
  repositories generate their own value.

### `SHA256SUMS`

- Type: `file`
- Status: `optional`
- Goal: Records deterministic SHA-256 digests for the tagged release tree.
- Usage: Validate each listed Git blob by its repository-relative path.
- Notes: Includes `VERSION` and excludes gitlinks, untracked or ignored files,
  plus the two self-referential outputs `SHA256SUMS` and `manifest.json`.
  Starter packages omit this source-release state.

### `manifest.json`

- Type: `file`
- Status: `optional`
- Goal: Describes the exact tagged release tree and its explicit release
  metadata.
- Usage: Use the `check` command of `tools/release-artifacts.py` to verify the
  manifest and `SHA256SUMS` against the index or a tagged tree.
- Notes: Repository releases use the Git tree inventory schema. Deployment
  releases use `templates/release/manifest.template.json` and explicit metadata.
  The deployment workflow resolves values from current input, authoritative
  project sources, exact release facts or a compatible previous manifest.
  It requests clarification for missing or contradictory values. Starter
  packages omit this source-release state.

### `AGENTS.md`

- Type: `file`
- Status: `required`
- Goal: Provides repository-level instructions for coding agents.
- Usage: Read before making changes in this repository.
- Notes: Avoid duplicating agent instructions in GitHub-specific files.

### `BRANCH_RULES.md`

- Type: `file`
- Status: `required`
- Goal: Defines universal branch lifecycle and naming rules.
- Usage: Read before the first repository write or any branch operation.

### `CODING_RULES.md`

- Type: `file`
- Status: `required`
- Goal: Provides language-agnostic code-quality rules.
- Usage: Applied through the instruction scope defined in `AGENTS.md`.

### `COMMIT_RULES.md`

- Type: `file`
- Status: `required`
- Goal: Defines repository readiness and commit-message requirements.
- Usage: Read before creating commits.

### `DOCUMENTATION_RULES.md`

- Type: `file`
- Status: `required`
- Goal: Defines documentation and README quality requirements.
- Usage: Read before changing project documentation.

### `LANGUAGE_RULES.md`

- Type: `file`
- Status: `required`
- Goal: Defines language-, dialect-, and framework-specific coding rules.
- Usage: Apply only the sections relevant to files being changed.

### `RELEASE_RULES.md`

- Type: `file`
- Status: `required`
- Goal: Defines SemVer, tag, and release-readiness requirements.
- Usage: Read before creating Git tags or releases.

### `CHANGELOG.md`

- Type: `file`
- Status: `required`
- Goal: Tracks notable changes to this repository.
- Usage: Update with notable repository changes before release commits.
- Notes: Keep release entries aligned with changes since the previous tag.
  Record breaking skill behavior explicitly. Future-project placeholders
  belong in `templates/CHANGELOG.md`.

### `CODE_OF_CONDUCT.md`

- Type: `file`
- Status: `optional`
- Goal: Defines expected behavior for participation in this repository.
- Usage: Read before contributing or participating in project discussions.
- Notes: Keep GitHub-specific duplicates out of `.github/` and document a
  enabled private path for sensitive conduct reports.

### `commitlint.config.cjs`

- Type: `file`
- Status: `required`
- Goal: Defines the default commitlint rules for Conventional Commits.
- Usage: Run `commitlint` from the repository root or from a commit-msg hook.
- Notes: Keeps parser options and strict commit rules explicit to reject
  loosely formatted or unscoped commit messages.

### `CONTRIBUTING.md`

- Type: `file`
- Status: `required`
- Goal: Explains how contributors should propose and verify changes.
- Usage: Read before contributing to the starter kit.
- Notes: Documents local Git hook activation and the required exact-file
  Commitlint sequence for guarded commits, the 900-second pre-push family limit,
  the distinction between full audits and targeted retries, and controlled
  full or reused CI qualification. Future-project placeholders belong
  in `templates/CONTRIBUTING.md`.

### `LICENSE`

- Type: `file`
- Status: `required`
- Goal: Defines the legal terms for using and redistributing this repository.
- Usage: Reference this file from README files.
- Notes: This repository uses the MIT License with `asphyx` as holder.

### `README.md`

- Type: `file`
- Status: `required`
- Goal: Introduces the repository purpose, features, setup, and license.
- Usage: Read first when evaluating or reusing the starter kit.
- Notes: Summarizes audit prerequisites, dependency caches, Windows Git Bash
  checks, conditional source qualification, local Git hook activation,
  release package behavior, the canonical skill invocation contract, generic
  ignore coverage, the maintainer migration record and the canonical validation
  pilot link. Do not leave
  future-project placeholders in the root README.

### `SECURITY.md`

- Type: `file`
- Status: `required`
- Goal: Explains how to report security issues for this repository.
- Usage: Use for suspected vulnerabilities in the starter kit itself.
- Notes: Requires GitHub private vulnerability reporting to remain enabled
  instead of inventing maintainer email addresses or response timelines.

### `SUPPORT.md`

- Type: `file`
- Status: `optional`
- Goal: Explains where users can get help for this repository.
- Usage: Read before opening support questions or asking for help.
- Notes: Keep support scope distinct from security reporting.

### `audits/`

- Type: `directory`
- Status: `required`
- Goal: Stores locally generated audit reports, including Codex usage audits.
- Usage: Save audit results here for local review.
- Notes: Reports and nested directories are ignored by Git and excluded from
  tracked release inventories. Only the empty marker is versioned.

### `audits/.gitkeep`

- Type: `file`
- Status: `required`
- Goal: Preserves the audit directory in Git without versioning its reports.
- Usage: Keep this marker empty so a checkout includes the directory.
- Notes: Explicitly allowed by the root `.gitignore` audit exclusion rules.

### `tools/`

- Type: `directory`
- Status: `optional`
- Goal: Stores small repository management and maintenance tools.
- Usage: Keep tools generic and tied to documented repository workflows.
- Notes: Avoid project-specific build, test, or deploy automation here.

### `tools/automation_config.py`

- Type: `file`
- Status: `required`
- Goal: Decides whether to run an optional automation.
- Usage: Workflows use the shared configuration reader to check activation for
  the current event.
- Notes: Guarded merges read the target configuration from one immutable
  default-branch commit.

### `tools/backup-target-directory.py`

- Type: `file`
- Status: `optional`
- Goal: Creates a staged ZIP backup of a directory tree with Git provenance in
  the archive name.
- Usage: Run with an existing source and external target directory; use
  `--dry-run` before creating the archive.
- Notes: Uses the Python standard library to back up regular files, including
  those in `.git`. It rejects symbolic links, Windows junctions and special
  files. It stages the source in a verified local buffer and checks the staged
  tree and ZIP against the source inventory before transfer. It copies the
  closed ZIP to a temporary target file and publishes it without overwriting
  an existing archive. Windows uses rename, while Linux requires hard-link
  support. See the [backup tool reference](../tools/README.md#backup-target-directorypy)
  for the v2.11.2 publication regression, buffer policy, and integration tests.
  The archive name contains the captured 12-character `HEAD` and only a SemVer
  tag that points to that commit. The copy is not
  transactional and does not preserve every NTFS metadata class or add a
  cryptographic manifest.

### `tools/build-release-package.ps1`

- Type: `file`
- Status: `optional`
- Goal: Generates a starter-kit release package enriched with agent rules.
- Usage: Run from the release package workflow or manually with PowerShell.
- Notes: For SemVer packages, reads tracked paths once and batches Git object
  reads to preserve the selected commit's bytes and file modes. It applies
  explicit CRLF attributes, uses the tagged commit time and fixes ZIP metadata
  for reproducible builds. It resolves `latest` through the public GitHub
  release API by default and verifies tracked rule hashes and
  provenance against that release. It writes repository provenance plus
  per-file raw and canonical SHA-256 hashes, content kinds, modes, and upgrade
  strategies for every distributed file, including dotfiles, validates package
  file names before writing ZIP files, keeps SemVer validation aligned with CI
  smoke cases, and verifies exhaustive manifest coverage and repository-owned
  documentation strategies in the archive. Agent-rule paths use an independent
  strategy so cumulative starter upgrades cannot overwrite them, while the
  tracked core manifest uses `starter-kit-state`. A previously tracked managed
  file manifest is excluded before its replacement is generated. Helper
  functions use ScriptAnalyzer-compatible names and explicit parameters. The
  SemVer path requires the selected tag to resolve to `HEAD` and rejects a
  packaged path whose Git-filtered content differs from `HEAD`. The
  command rejects every repository slug or `origin` except the canonical
  `asphyx0r/git-starter-kit` repository. It validates a sibling temporary ZIP
  before atomic same-volume publication, preserving an existing destination
  on build, validation, or replacement failure. Each temporary cleanup is
  attempted independently without masking an earlier error or deleting a
  validated ZIP already published. The tool is excluded from
  packages distributed to derived repositories.

### `tools/historical-release-repair.py`

- Type: `file`
- Status: `optional`
- Goal: Prepares and verifies sealed historical release repair candidates.
- Usage: Run `prepare` for an allowlisted tag, then `verify` its candidate bundle.
  For the known empty `v2.8.0` draft, `observe-draft --output-file FILE` captures
  a real authenticated GET for explicit `--draft-release-snapshot FILE` input.
- Notes: Binds exact historical source and recipes to exhaustive archive
  inventories and supplemental proof, preserving existing asset bytes. It
  performs no remote writes and is excluded from consumer packages.

### `tools/README.md`

- Type: `file`
- Status: `optional`
- Goal: Documents the repository tools with man-page-style operational
  reference sections.
- Usage: Read before running scripts in `tools/` to understand their purpose,
  command-line interfaces, examples, exit status, and best practices.
- Notes: Keep entries aligned with current tool behavior whenever scripts are
  changed. Documents execution-policy troubleshooting for downloaded
  `git-init.ps1` copies that PowerShell blocks before launch, and records the
  backup and cumulative upgrade tools' provenance, consistency, and
  restoration limits. Explains early locked prechecks and single-verifier
  monitoring without changing audit or hook behavior. Cumulative upgrades treat this repository-specific
  operator reference as initialization-only.

### `tools/quality/`

- Type: `directory`
- Status: `required`
- Goal: Centralizes reproducible declarations and settings for repository
  quality checks.
- Usage: Install the locked Python and npm environments, then use the shared
  audit and hook profiles instead of invoking divergent tool versions.
- Notes: The component contains exactly eleven maintained files. Cumulative
  upgrades replace it as one repository-owned quality baseline.

### `tools/quality/check-coverage.py`

- Type: `file`
- Status: `required`
- Goal: Enforces the registry threshold separately for global and branch
  coverage.
- Usage: Pass a Coverage.py JSON report; the complete audit invokes it after
  collecting measurements.
- Notes: Rejects missing or inconsistent measurements and writes its verdict
  to the GitHub Actions job summary when available.

### `tools/quality/coverage-artifacts.py`

- Type: `file`
- Status: `required`
- Goal: Binds and combines source coverage measurements across Linux and Windows.
- Usage: CI records Python counts, shell outcomes and actual environments,
  exports one successful OS measurement, then combines both matching platform
  directories before running `check-coverage.py`.
- Notes: Source-only tool, excluded from consumer packages. Requires exact
  commit/run/attempt identity, locked Coverage and policy,
  data/source hashes and safe relative source paths. Rejects stale or missing
  inputs and runs with no discovered tests or only skipped tests. Produces
  union and Linux recheck reports without relaxing floors.

### `tools/quality/qualification.py`

- Type: `file`
- Status: `required`
- Goal: Resolves, verifies and seals an indivisible original CI qualification.
- Usage: The source workflow invokes `resolve`, `verify` and `seal` with its
  event identity and immutable evidence paths. Follow the
  [canonical protocol](release-package.md#controlled-ci-qualification).
- Notes: Source-only and excluded from consumer packages. The trusted process
  runner limits archive downloads during transfer. Missing proof before
  the common decision selects both full suites; lost proof after reuse fails
  the aggregate. Consumers cannot renew the producer's identity or lifetime.

### `tools/quality/check-versions.py`

- Type: `file`
- Status: `required`
- Goal: Detects drift between the quality registry, dependency locks, and
  policy settings.
- Usage: Run without options to validate declarations or with `--runtime` to
  validate installed tool versions as well. Repeat `--tool` for selected runtimes;
  `--runtime-root` separates installed packages from expected indexed declarations,
  and `--executable TOOL=PATH` probes the exact selected command.
- Notes: Uses bounded runtime probes and fails on missing, extra, malformed, or
  inconsistent direct declarations.

### `tools/quality/install-external-tools.py`

- Type: `file`
- Status: `required`
- Goal: Installs non-package-manager quality tools from integrity-pinned
  artifacts.
- Usage: Select the declared platform and a new installation root strictly
  below `RUNNER_TEMP`; optionally select individual supported tools. Explicit
  `--local` accepts an absent root with an existing safe parent and requires
  selected `--tool` capabilities without `RUNNER_TEMP`.
- Notes: Requires HTTPS, verifies SHA-256 before extraction, rejects unsafe
  bounded archive layouts, links and junctions, probes staged native tools with
  contained process deadlines, and atomically publishes without overwrite only
  after every selected tool passes. `--dry-run` downloads/writes nothing.

### `tools/quality/package-lock.json`

- Type: `file`
- Status: `required`
- Goal: Locks the complete npm dependency graph used by repository quality
  checks.
- Usage: Install it with `npm ci --ignore-scripts --prefix tools/quality`.
- Notes: Records exact versions and registry integrity values. Keep direct
  dependencies and overrides aligned with `package.json`. Transitive security
  updates can change the lockfile alone.

### `tools/quality/package.json`

- Type: `file`
- Status: `required`
- Goal: Declares the direct Node.js quality tools owned by the repository.
- Usage: Treat it as a private, non-publishable npm project and install through
  its lockfile.
- Notes: Contains only exact Commitlint and Markdownlint CLI development
  dependencies.

### `tools/quality/PSScriptAnalyzerSettings.psd1`

- Type: `file`
- Status: `required`
- Goal: Provides the shared PSScriptAnalyzer settings entry point.
- Usage: Pass it to `Invoke-ScriptAnalyzer` from audit and hook profiles.
- Notes: The empty settings map intentionally retains the analyzer's default
  rules without repository-wide exclusions or suppressions.

### `tools/quality/npm-security.py`

- Type: `file`
- Status: `required`
- Goal: Evaluates the complete npm advisory graph and blocks high/critical
  findings without advisory exclusions.
- Usage: Run `audit` for a bounded registry check. See
  [the tool guide](../tools/README.md#qualitynpm-securitypy).
- Notes: Preserves raw reports and isolates temporary caches. Rejects registry
  errors, inconsistent exit codes and reports that understate advisory severity.
  Clean installations restore upstream package bytes. The retired `patch` and
  `verify` commands are rejected.

### `tools/initialize-repository.py`

- Type: `file`
- Status: `required`
- Goal: Validates generated package ownership and prepares the exact initial
  system index used by the public initializers.
- Usage: Use the public initializer. Both `validate` and `prepare` accept
  `--path`, `--tag` and `--dry-run`.
- Notes: `validate` accepts a fresh extraction or a repository without commits.
  Both operations check the selected tag and inventory. With `--remote`, the
  launchers pass `--require-new-origin` to reject an existing `origin`.
  Even in dry-run mode, `prepare` requires the repository root, an unborn
  `main` branch and no existing history. Only a real run prepares the
  changelog, release artifacts and index modes.

### `tools/quality/pyproject.toml`

- Type: `file`
- Status: `required`
- Goal: Defines scoped Ruff, Mypy, and branch-coverage policy for maintained
  Python code.
- Usage: Pass it explicitly to the corresponding quality commands.
- Notes: Targets Python 3.11 and covers every tracked production Python module,
  including the initializer; a test prevents future omissions from Mypy.
  It enables branch measurement and the 85 percent global threshold;
  `check-coverage.py` additionally enforces the separate 85 percent branch
  threshold across `tools/`.

### `tools/quality/requirements.in`

- Type: `file`
- Status: `required`
- Goal: Declares the exact direct Python dependencies used by quality and
  manifest validation.
- Usage: Update this input and the version registry together when changing a
  direct Python quality dependency, then regenerate the lock with Python 3.11.
- Notes: Contains only exact direct requirements; transitive integrity data
  belongs in `requirements.lock`.

### `tools/quality/requirements.lock`

- Type: `file`
- Status: `required`
- Goal: Locks the complete Python quality dependency graph with artifact
  integrity.
- Usage: Install with pip using both `--require-hashes` and
  `--requirement tools/quality/requirements.lock`.
- Notes: Generated with Python 3.11 from `requirements.in`; every requirement
  block carries accepted SHA-256 hashes. Retain the existing lock when
  regenerating it to preserve unrelated dependency pins.

### `tools/quality/versions.json`

- Type: `file`
- Status: `required`
- Goal: Acts as the single registry for direct quality-tool versions and
  enforced quality policy values.
- Usage: Keep Python and npm declarations aligned with their lockfiles and use
  the external records as installer inputs.
- Notes: Schema 2 records supported platforms, official HTTPS artifact URLs,
  SHA-256 digests, installation contracts, and version probes for Actionlint,
  Shfmt, PSScriptAnalyzer, ShellCheck, and Gitleaks. Optional platform `variants`
  override only artifact fields; version/probe pins remain shared. The updated
  reader accepts old records without variants; distribute reader and registry
  together. Optional `nodeOverrides` pins transitive npm versions; declarations
  and all matching lock entries must agree. Windows executable ZIP variants
  declare exact allowed payloads.

### `tools/quality/yamllint.yaml`

- Type: `file`
- Status: `required`
- Goal: Defines the shared YAML syntax and style baseline.
- Usage: Run Yamllint with this configuration from audit and hook profiles.
- Notes: Extends the default rules while disabling only document-start and
  line-length enforcement.

### `tools/repository-audit.sh`

- Type: `file`
- Status: `optional`
- Goal: Dispatches shared local, hook, and CI repository audit profiles.
- Usage: Run `bash tools/repository-audit.sh` with `full`, `readonly`,
  `markdown`, `spelling`, `static`, `fast`, `powershell-static`, or a supported
  hook profile.
- Notes: This compatibility entry point validates and loads the six audit
  profile modules under `tools/repository-audit/`, then delegates without duplicating
  their checks. `all` remains an alias for `full`. Cumulative upgrades treat
  the dispatcher and its modules as one replace-managed runtime; local changes
  cause a blocking conflict instead of being overwritten.

### `tools/repository-audit/`

- Type: `directory`
- Status: `optional`
- Goal: Separates repository audit policy into focused Bash modules and a
  semantic workflow validator.
- Usage: Load the six audit profile modules through `tools/repository-audit.sh`;
  the agent-rules workflow invokes the autonomous transfer module directly.
- Notes: Contains seven Bash modules for shared infrastructure, contracts,
  hooks, profiles, security, smoke tests, and sealed agent-rule transfer, plus
  the Python workflow validator.
  Cumulative upgrades add or update the complete runtime atomically and block
  rather than overwrite downstream changes.

### `tools/repository-audit/agent-rules-transfer.sh`

- Type: `file`
- Status: `optional`
- Goal: Implements the bounded transfer boundary used by autonomous agent-rule
  synchronization.
- Usage: The workflow invokes its `resolve`, `seal`, `prepare-publish`, and
  `publish` phases with their explicit environment contracts.
- Notes: Preserves canonical tag and commit identity, seals only the allowed
  rule and provenance files, revalidates source and target refs, and uses
  lease-protected publication before creating or updating one pull request.

### `tools/repository-audit/common.sh`

- Type: `file`
- Status: `optional`
- Goal: Provides shared repository, command, temporary-path, Git-range, and
  line-ending helpers.
- Usage: The dispatcher loads it before modules that consume its globals and
  helper functions.
- Notes: Keeps cleanup bounded to audit-owned temporary directories and
  resolves push, pull-request, release, and local audit ranges explicitly.
  Tracked PowerShell paths retain non-ASCII characters and embedded spaces.

### `tools/repository-audit/contracts.sh`

- Type: `file`
- Status: `optional`
- Goal: Enforces repository-owned cross-file and workflow contracts.
- Usage: Static and read-only profiles call its checks for SemVer, initializer,
  release, guarded merge, workflow, skill, and documentation consistency.
- Notes: Contract failures use focused diagnostics and are exercised with
  valid fixtures plus single-cause mutations.

### `tools/repository-audit/hooks.sh`

- Type: `file`
- Status: `optional`
- Goal: Owns the shared `pre-commit`, `commit-msg`, and `pre-push` behavior.
- Usage: Invoke only through the matching dispatcher profiles and versioned
  hook wrappers.
- Notes: Validates staged snapshots without modifying them, resolves locked
  local tools, runs affected pushed-object tests in isolated local clones, and
  retains release-tag artifact validation. Clone guards compare directory
  identities so equivalent Git Bash mount paths remain valid. The staged lint
  snapshot depends on the selected validators. Push test selection is separate.
  Source test edits select their own suite. A deleted or renamed test selects
  the remaining tests in its family from the pushed revision. Initializer
  tools select initializer tests. Hook wrappers select common and focused
  shell suites. Shared or unknown paths retain all Python tests and all six
  shell suites covering common hooks, commit messages, pre-commit, pre-push,
  repository audit and agent rules transfer.
  Missing selections fail.

### `tools/repository-audit/profiles.sh`

- Type: `file`
- Status: `optional`
- Goal: Composes named audit profiles from reusable checks.
- Usage: The dispatcher selects the requested full, read-only, focused, fast,
  platform-specific, or hook profile.
- Notes: The full/static profile owns exhaustive quality, guarded-workflow
  contract, coverage, behavior, smoke and commit-range validation. Bash
  syntax checks, ShellCheck and shfmt share a script inventory. Full and
  read-only audits share Commitlint range checks.

### `tools/repository-audit/security.sh`

- Type: `file`
- Status: `optional`
- Goal: Validates secret-scanner configuration and runs mandatory redacted
  scans with the registry-pinned Gitleaks version.
- Usage: Pre-commit scans the index with indexed policy and ignore files;
  full audits scan all Git history after checking the configuration contract.
  Read-only audits also exercise scanner fixtures.
- Notes: Requires byte-identical Betterleaks and Gitleaks policy, inherited
  default rules, the repository's strict additions, and verified placeholder
  exclusions.

### `tools/repository-audit/smoke.sh`

- Type: `file`
- Status: `optional`
- Goal: Exercises end-to-end initializer, hook, release, package, and upgrade
  behavior in disposable fixtures.
- Usage: The full/static profile invokes it after locked dependencies are
  available.
- Notes: Verifies distribution strategies and package contents against the
  maintained manifests while keeping mutations inside audit-owned temporary
  directories. Initializer fixtures carry the tracked quality declarations and
  checker plus lock-derived test metadata; the real locked host CLI remains the
  executor. Installed-dependency metadata is ignored and excluded from the
  synthetic package inventory. No hook installs dependencies.

### `tools/repository-audit/workflow-contracts.py`

- Type: `file`
- Status: `optional`
- Goal: Checks applicable workflow structures and executable security boundaries.
- Usage: Invoke directly with Python, or through the audit contract wrappers;
  `--workflow` selects one contract and `--path` accepts its fixture file.
- Notes: Uses safe YAML loading with duplicate-key rejection. Presentation
  changes and bounded download-cache edits do not require policy updates;
  permissions, dependencies, action SHAs, credential placement and executed
  guards remain enforced. Named script seals hash normalized shell structure and
  embedded Python syntax trees. Normalization preserves fingerprints for
  ordinary imports across Python versions and distinguishes lazy imports on
  Python 3.15. Runtime versions come from the quality registry. Default
  selection preserves the source-only release workflow boundary. Explicit
  workflow selection remains strict.

### `tools/git-inventory-context/`

- Type: `directory`
- Status: `required`
- Goal: Lets Git list committable files before a project has a `.git`
  directory.
- Usage: The initializer passes this directory to `git ls-files` with the
  target as the work tree.
- Notes: The initializer checks the exact entries and contents and rejects
  links before using the context.

### `tools/git-inventory-context/HEAD`

- Type: `file`
- Status: `required`
- Goal: Identifies `main` as the initial branch in the static Git context.
- Usage: Keep the symbolic reference to `refs/heads/main` intact.
- Notes: This file belongs to the inventory context and does not set the target
  repository's branch.

### `tools/git-inventory-context/objects/`

- Type: `directory`
- Status: `required`
- Goal: Provides the object directory Git expects in the static context.
- Usage: Ship this directory with its empty marker.
- Notes: Stored Git objects would invalidate the context.

### `tools/git-inventory-context/objects/.gitkeep`

- Type: `file`
- Status: `required`
- Goal: Keeps the empty object directory in Git and the initialization ZIP.
- Usage: Leave this marker empty.
- Notes: The initializer verifies its contents before listing files.

### `tools/git-inventory-context/refs/`

- Type: `directory`
- Status: `required`
- Goal: Provides the reference directory Git expects in the static context.
- Usage: Ship this directory with its empty marker.
- Notes: The initial branch has no commit or stored reference.

### `tools/git-inventory-context/refs/.gitkeep`

- Type: `file`
- Status: `required`
- Goal: Keeps the empty reference directory in Git and the initialization ZIP.
- Usage: Leave this marker empty.
- Notes: The initializer rejects additional entries in this directory.

### `tools/git_objects.py`

- Type: `file`
- Status: `required`
- Goal: Shares bounded, incremental Git object reads between release inventory
  tools.
- Usage: Imported by `release-artifacts.py` and `starter-kit-manifest.py`; it
  has no separate command-line interface.
- Notes: Uses the Python standard library, keeps one batch process and bounds
  diagnostics. It is distributed alongside the release artifact validator.

### `tools/process_runner.py`

- Type: `file`
- Status: `required`
- Goal: Applies one process deadline to execution, captured streams and cleanup.
- Usage: Imported by the Git object reader and upgrade planner; no separate
  command-line interface or third-party Python dependency.
- Notes: Contains ordinary child processes in a Windows Job Object or a POSIX
  process group. Distributed with the release validator and standalone toolkit.

### `tools/project_config.py`

- Type: `file`
- Status: `required`
- Goal: Parses `.starter-kit-project.json` and defines defaults for new
  projects.
- Usage: Validation, automation and packaging share the same configuration
  rules.
- Notes: A missing file selects legacy behavior. Invalid content fails
  validation.

### `tools/project_validation.py`

- Type: `file`
- Status: `required`
- Goal: Resolves core ownership and runs declared application checks.
- Usage: Hooks and CI use `--scope`, `--owns`, `--list-core` and `--list-owned`,
  or execute the configured checks for `--repository-root` with a bounded timeout.
- Notes: `--list-owned` validates and emits UTF-8/NUL paths including absent
  managed files. Undecodable command output remains visible as escaped bytes.

### `tools/release-artifacts.py`

- Type: `file`
- Status: `required`
- Goal: Prepares and validates `VERSION`, `SHA256SUMS`, and `manifest.json`
  against an exact Git tree.
- Usage: Run `prepare` with a SemVer tag and one UTC release timestamp.
  The default `--kind deployment` requires `--metadata-file` outside the
  repository. Use `--kind repository` without a metadata file for a Git tree
  inventory. Run `check` against the index or a tagged tree.
- Notes: Reads Git blobs, ignores untracked content and validates the selected
  schema with Draft 2020-12 format checks. Deployment preparation also validates
  the template from the selected snapshot before writing outputs.

### `tools/release-artifacts-requirements.txt`

- Type: `file`
- Status: `required`
- Goal: Selects the minimal hash-locked Python environment required for release
  manifest validation.
- Usage: Install it with pip using `--require-hashes` before running the release
  artifact tool or its tests.
- Notes: Contains `jsonschema[format]` and its transitive dependency closure;
  tests require identical versions and artifact hashes to the quality lock.
  Quality linters are excluded from this release-only installation.

### `tools/merge-pull-request.py`

- Type: `file`
- Status: `optional`
- Goal: Seals, dispatches, revalidates, and confirms exact squash merges.
- Usage: Use `request` with a positive pull request number and exact message
  file; the repository-owned workflow uses `execute --event-file`.
- Notes: Validates Commitlint after immutable configuration reads and before
  dispatch, requires an open
  non-draft default-branch pull request and every effective required check,
  rejects repository auto-merge and applicable merge queues, supports forks
  without running their code, never retries a dispatch, and returns `3` when a
  started dispatch or merge has an indeterminate result. Cumulative packages
  use the default `replace` strategy.

### `tools/verify-repository-audit-runs.py`

- Type: `file`
- Status: `optional`
- Goal: Waits for the exact GitHub Actions push or release runs required by a guarded
  release and rejects every missing, ambiguous, or unsuccessful run.
- Usage: Supply the repository, resolved workflow ID, exact SHA, inclusive UTC
  lower bound, and one `--ref` for every expected branch or tag. Select
  `--event release` for publication checks; existing callers default to `push`.
- Notes: Uses authenticated read-only `gh api` queries, ignores manual and
  unrelated runs, bounds each subprocess by 30 seconds and the remaining
  global timeout, exposes a side-effect-free `--dry-run`, and is included in
  packages for derived repositories.

### `tools/starter-kit-upgrade.py`

- Type: `file`
- Status: `optional`
- Goal: Preserves the executable and import-compatible interface for cumulative
  starter-kit upgrades.
- Usage: Build from exact base and new full packages, inspect with `plan`, and
  use `apply` only with an external backup directory.
- Notes: Re-exports the supported public surface and delegates each
  responsibility to `tools/starter_kit_upgrade/` while retaining patchable
  compatibility adapters. The facade and package sources are excluded from the
  full package and supplied together inside the upgrade toolkit.

### `tools/starter_kit_upgrade/`

- Type: `directory`
- Status: `optional`
- Goal: Implements cumulative starter-kit upgrades as responsibility-focused
  Python modules.
- Usage: Execute the public facade rather than individual package modules.
- Notes: Contains exactly six source-only modules with dependencies flowing
  from shared primitives through archive, planning, application, and CLI
  layers. The complete package accompanies the facade in upgrade toolkits.

### `tools/starter_kit_upgrade/__init__.py`

- Type: `file`
- Status: `optional`
- Goal: Defines the minimal public package entry point.
- Usage: Import `main`, `VERSION`, or `UpgradeError` when package-level access
  is required.
- Notes: Keeps the package surface narrow; compatibility exports remain owned
  by `tools/starter-kit-upgrade.py`.

### `tools/starter_kit_upgrade/application.py`

- Type: `file`
- Status: `optional`
- Goal: Applies validated upgrade plans with rollback protection.
- Usage: The CLI calls it only after archive and target planning succeeds and
  an external backup directory is supplied.
- Notes: Captures file snapshots, writes validated payloads, creates the
  rollback archive, and restores changed paths after a failed application.

### `tools/starter_kit_upgrade/archive.py`

- Type: `file`
- Status: `optional`
- Goal: Reads, validates, and builds full upgrade packages and portable
  toolkits.
- Usage: The CLI uses it for `build` and `toolkit` operations before target
  planning or application.
- Notes: Enforces safe archive paths, exact starter provenance, hashes,
  strategy manifests and the complete source-only module inventory. Uses
  stable ZIP metadata and validates temporary archives before publication.

### `tools/starter_kit_upgrade/cli.py`

- Type: `file`
- Status: `optional`
- Goal: Defines command-line parsing and orchestration for cumulative upgrades.
- Usage: The facade delegates `build`, `toolkit`, `plan`, and `apply` commands
  to this module.
- Notes: Keeps command routing separate from archive, planning, and filesystem
  mutation logic.

### `tools/starter_kit_upgrade/common.py`

- Type: `file`
- Status: `optional`
- Goal: Provides shared constants, validated data primitives, hashing, JSON,
  and run-journal behavior.
- Usage: Other upgrade modules depend on these primitives instead of
  duplicating provenance or content rules.
- Notes: Owns the upgrade error type, path validation, raw and canonical
  SHA-256 helpers, and structured operation logging.

### `tools/starter_kit_upgrade/planning.py`

- Type: `file`
- Status: `optional`
- Goal: Evaluates a target repository and produces a guarded upgrade plan.
- Usage: `plan` and `apply` use it to validate adoption, classify file actions,
  and report operational compliance.
- Notes: Checks the adoption record and its Git evidence before reporting
  compliance. Handles three-way text merges, local ownership, conflicts,
  manifest evolution and exact-release alignment without writing the target.

### `tools/starter-kit-manifest.py`

- Type: `file`
- Status: `optional`
- Goal: Prepares and validates the tracked starter-kit core manifest.
- Usage: Run `prepare` with an exact selected release tag after all other
  release content is committed, then run `check` before tagging.
- Notes: Uses only the Python standard library, hashes Git blobs, requires the
  canonical HTTPS `origin` for preparation, supports a real dry-run, and
  validates existing manifests without mutation. The source tool is excluded
  from distributed packages; its generated root manifest is included.

### `tools/git-init.ps1`

- Type: `file`
- Status: `optional`
- Goal: Initializes a target Git repository from PowerShell after explicit
  user confirmation.
- Usage: Run with `--path <directory>` and optional `--tag <tag>`,
  `--remote <url>`, `--dry-run` and `--verbose`. Run without arguments for help.
- Notes: Requires a non-empty target directory and a SemVer tag with a
  lowercase `v` prefix. Pass the remote as a separate argument. SSH usernames
  are allowed. Embedded credentials, queries and fragments are rejected.
  The initializer previews Git status without creating target metadata,
  rejects invalid Git metadata or existing history and warns about sensitive
  paths and runtime storage. It reads confirmations from standard input
  and separates prompts and traces from command results. Commitlint and
  the repository hooks validate the first commit message from a temporary
  UTF-8 file. The initializer verifies the recorded message, tags the commit
  and pushes only when `--remote` is supplied. This requires a new `origin`
  and an atomic push of `main` and the selected tag only.

### `tools/git-init.sh`

- Type: `file`
- Status: `optional`
- Goal: Initializes a target Git repository from Bash after explicit user
  confirmation.
- Usage: Run with `--path <directory>` and optional `--tag <tag>`,
  `--remote <url>`, `--dry-run` and `--verbose`. Run without arguments for help.
- Notes: Requires Bash 4 or newer, a non-empty target directory and a SemVer
  tag with a lowercase `v` prefix. Pass the remote as a separate argument.
  SSH usernames are allowed. Embedded credentials, queries and fragments
  are rejected. The initializer previews Git status without creating target
  metadata, rejects invalid Git metadata or existing history and warns about
  sensitive paths and runtime storage. Verbose traces go to standard error.
  Commitlint and the repository hooks validate the first commit message from
  a temporary file. The initializer verifies the recorded message, tags the
  commit and pushes only when `--remote` is supplied. This requires a new
  `origin` and an atomic push of `main` and the selected tag only.

### `tests/`

- Type: `directory`
- Status: `optional`
- Goal: Stores focused automated tests for reusable repository tools.
- Usage: Run the Python suite directly or through the repository audit.
- Notes: Tests must isolate filesystem and Git mutations in temporary
  directories and must not leave repository artifacts.

### `tests/test_agent_rules_transfer.sh`

- Type: `file`
- Status: `required`
- Goal: Verifies the sealed, privilege-separated agent-rule transfer contract.
- Usage: Run with Bash from a checkout that provides Git and the test's local
  command fixtures.
- Notes: Covers canonical ref resolution, path and checksum sealing, preserved
  content, source and target races, lease-protected publication, pull request
  handling, signal cleanup, shallow Git clones and exact command boundaries. It is distributed by
  replacement with the universal synchronization workflow.

### `tests/test_automation_config.py`

- Type: `file`
- Status: `optional`
- Goal: Checks event-specific activation and trusted remote configuration.
- Usage: Run
  `python -B -m unittest discover -s tests -p test_automation_config.py`.
- Notes: Covers manual sync, legacy behavior, invalid configuration and
  mismatched Git object identities.

### `tests/test_backup_target_directory.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies the backup tool's CLI, Git provenance, safety checks, staging
  cleanup, archive contents, and readable ZIP output.
- Usage: Run
  `python -B -m unittest discover -s tests -p "test_backup_target_directory.py"`.
- Notes: Uses only `unittest` and the Python standard library. Git-dependent
  and symbolic-link cases skip only when the required platform capability is
  unavailable. The publication fixture retries only Windows cleanup error 145,
  at most three attempts with two 10 ms waits; persistent and other cleanup errors
  still fail. It uses the shared test-only cleanup helper below and does not
  alter production backup publication or cleanup.

### `tests/fixture_cleanup.py`

- Type: `file`
- Status: `required`
- Goal: Cleans owned temporary directories for the backup-publication and npm
  fixtures, preserving persistent and non-Windows deletion errors.
- Usage: Imported by the corresponding unittest suites; no standalone CLI.
- Notes: Retries only Windows error 145, at most three attempts with two 10 ms
  waits. Regression tests exercise the registered cleanup callback and original
  exception propagation. Shared test changes retain the complete hook-test
  fallback. This source-maintenance helper is excluded from consumer packages.

### `tests/test_build_release_package.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies release-package distribution policy and atomic ZIP
  publication.
- Usage: Run with Python where PowerShell 7 is available. On Windows, keep
  Windows PowerShell 5.1 available for the dedicated compatibility case.
- Notes: Builds real packages from alternate Git indexes. Checks reproducible
  ZIP bytes, batched Git reads, stream cleanup and the source-only, merge,
  initialize-only and replace strategies. Build, validation and replacement
  failures must preserve an existing destination. This
  canonical-repository test is source-only. Measures inherited-pipe deadlines
  after synchronous process startup. The historical-builder fixture
  excludes newer empty markers.

### `tests/test_external_tools_local.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies local and CI installation of pinned external tools.
- Usage: Run
  `python -B -m unittest discover -s tests -p test_external_tools_local.py`.
- Notes: Covers platform selection, dry runs, download limits, archive safety
  and cleanup after failed installation.

### `tests/test_git_init.py`

- Type: `file`
- Status: `optional`
- Goal: Exercises the Bash and PowerShell project initializers.
- Usage: Run `python -B -m unittest discover -s tests -p test_git_init.py`.
- Notes: Covers tag and remote validation, previews, cancellation, the first
  commit and publication to a local remote.

### `tests/test_gitignore.py`

- Type: `file`
- Status: `optional`
- Goal: Checks which files the repository and application ignore policies
  exclude.
- Usage: Run `python -B -m unittest discover -s tests -p test_gitignore.py`.
- Notes: Protects source files, fixtures and lockfiles while keeping local
  outputs and secrets out of Git.

### `tests/test_historical_release_distribution.py`

- Type: `file`
- Status: `optional`
- Goal: Keeps historical repair maintenance files out of consumer distributions.
- Usage: Run through Python unittest discovery or the repository audit.
- Notes: Builds a real Git fixture and ZIP, then verifies manifest, archive and
  managed-file exclusions while retaining a distributed tool as a control.

### `tests/test_historical_release_publication.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies the sealed historical repair publication boundary.
- Usage: Run through Python unittest discovery or the repository audit.
- Notes: Executes the workflow publisher against a confined fake GitHub API to
  check drift rejection, preserved assets, resumable uploads and final state.

### `tests/test_historical_release_repair.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies historical candidate preparation and archive provenance checks.
- Usage: Run through Python unittest discovery or the repository audit.
- Notes: Uses Git and ZIP fixtures to check exact source coverage, recipe
  identity, immutable asset reuse and rejection of corrupted candidates.

### `tests/test_commit_message_validation.sh`

- Type: `file`
- Status: `optional`
- Goal: Reproduces overlong commit bodies and verifies forced hooks, exact
  message-file commits, preflight ranges, tag ranges, and first-release ranges.
- Usage: Run `bash tests/test_commit_message_validation.sh` with Git, Bash, Python
  and Node.js after provisioning the locked Commitlint CLI in the host environment.
- Notes: Reproduces PR #17 with the valid branch message and invalid squash
  message; the latter must fail on `body-max-line-length` after bounded immutable
  configuration reads and before dispatch. The source clone has no dependency
  installation; fixture metadata comes from its lock and the proxy invokes the
  real host CLI. Uses only temporary Git repositories and is source-only.

### `tests/test_initialize_repository.py`

- Type: `file`
- Status: `optional`
- Goal: Checks the managed inventory and first-commit preparation.
- Usage: Run
  `python -B -m unittest discover -s tests -p test_initialize_repository.py`.
- Notes: Covers the static Git context, unsafe paths, dry runs and the
  requirement for an unborn `main` at the repository root.

### `tests/test_merge_pull_request.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies exact message, payload, pull request, dispatch, workflow, and
  post-merge behavior for the guarded squash merge CLI.
- Usage: Run
  `python -B -m unittest discover -s tests -p "test_merge_pull_request.py"`.
- Notes: Covers Unicode and message boundaries, malformed event values,
  confirmation and dry-run behavior, forks, stale heads, required checks,
  merge-queue and auto-merge rejection, bounded timeout status `3`, exact merge
  arguments, cleanup, and post-merge recovery or mismatch. Also distinguishes
  command start failures from uncertain outcomes and rejects malformed
  repository identities and commit responses. GitHub operations are replaced
  by deterministic in-memory boundaries.

### `tests/test_project_config.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies strict project configuration parsing and defaults.
- Usage: Run
  `python -B -m unittest discover -s tests -p test_project_config.py`.
- Notes: Covers missing and malformed files, duplicate keys, automation flags
  and working directory boundaries.

### `tests/test_project_validation.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies ownership protocols, declared checks and exact pushed configuration.
- Usage: Run `python -B -m unittest discover -s tests -p test_project_validation.py`.
- Notes: Covers malformed inventories, UTF-8/NUL output, absent managed files,
  invalid command-output bytes, failures, timeouts and Windows link limitations.

### `tests/test_quality_hooks.sh`

- Type: `file`
- Status: `optional`
- Goal: Verifies hook wrappers, dispatcher integration, activation, and shared
  hook helper behavior.
- Usage: Run with Bash from the repository root.
- Notes: Exercises argument, input, output, and failure propagation; missing
  dependency guidance; affected-path classification; initializer-owned hook
  activation and test selection at the pushed commit, including renames and
  deletions. Checks that one ownership listing covers managed, deleted and
  unrelated Unicode paths in disposable repositories.

### `tests/test_quality_pre_commit.sh`

- Type: `file`
- Status: `optional`
- Goal: Verifies staged-only pre-commit selection and validation.
- Usage: Run with Bash after installing the locked quality dependencies.
- Notes: Exercises applicable Markdown, YAML, Python, Bash, JavaScript,
  PowerShell, configuration, and release-artifact paths while proving that
  unstaged working-tree content does not replace the staged snapshot. The
  `--windows` subset covers Git Bash paths, staging and cleanup behavior.
  Real Markdown checks preserve the CLI selected from the host environment
  before isolating the source/fixture repositories; no dependency installation
  in the pushed clone is required.

### `tests/test_quality_pre_push.sh`

- Type: `file`
- Status: `optional`
- Goal: Verifies affected-test and release validation against pushed object
  identities.
- Usage: Run with Bash in an environment that provides the locked test
  dependencies.
- Notes: Uses disposable local repositories to cover new and updated refs,
  multiple object identities, detached pushed-object execution, tag checks,
  failure propagation, and temporary-path cleanup. The `--windows` subset
  verifies the pushed identity, alternate mount paths, and cleanup through Git
  Bash on Windows.

### `tests/test_coverage_policy.py`

- Type: `file`
- Status: `required`
- Goal: Protects the distinct global and branch coverage thresholds.
- Usage: Run through Python unittest discovery or select this module.
- Notes: Covers threshold boundaries, invalid measurements, misleading global
  scores, command exit status, and the CI summary verdict.

### `tests/test_coverage_artifacts.py`

- Type: `file`
- Status: `required`
- Goal: Protects coverage artifact identity and cross-platform branch combination.
- Usage: Run through Python unittest discovery with the locked Coverage runtime.
- Notes: Covers OS path normalization, combined branches, stale or missing
  measurements, mismatched commits, altered source or data, unsafe paths,
  malformed metadata, empty or fully skipped suites and CLI errors.

### `tests/test_qualification.py`

- Type: `file`
- Status: `required`
- Goal: Protects source CI qualification provenance and the shared fallback.
- Usage: Run through Python unittest discovery with the locked quality runtime.
- Notes: Exercises simulated read-only API responses, original-pair integrity,
  eligibility, expiration, changing attempts, oversized downloads, timeouts,
  process runner provenance and the three CLI commands.

### `tests/test_qualification_workflow.py`

- Type: `file`
- Status: `required`
- Goal: Protects the seven-job graph and source/consumer execution boundaries.
- Usage: Run through Python unittest discovery; workflow scripts use local
  fixtures and native command stubs.
- Notes: Checks common heavy-suite decisions, fresh checks, fail-closed
  aggregation, immediate Windows native-exit propagation and the optional
  manual experiment's matrix, token permissions and result boundaries.

### `tests/qualification_experiment.py`

- Type: `file`
- Status: `required`
- Goal: Measures the accepted F14 full, reuse and fallback component experiment.
- Usage: The opt-in manual audit calls its `run` and `aggregate` commands.
- Notes: Source-only harness; runs real native suites and unchanged production
  validators with explicitly simulated API eligibility, preserving original
  measurements and four coverage floors. No tag or release is created.

### `tests/test_qualification_experiment.py`

- Type: `file`
- Status: `required`
- Goal: Protects experimental receipts, raw coverage checks and cost assembly.
- Usage: Run through Python unittest discovery with the locked quality runtime.
- Notes: Exercises complete sample/aggregate fixtures, tag/release identity,
  missing or altered proof refusal and heavy-command failure propagation.

### `tests/test_workflow_contracts.py`

- Type: `file`
- Status: `required`
- Goal: Verifies semantic workflow contracts and their security boundaries.
- Usage: Run with Python unittest discovery and the locked quality dependencies.
- Notes: Covers equivalent YAML presentation and negative mutations of workflow
  fields, job dependencies, commands, privileges and duplicate keys, including
  source and generated-consumer workflow applicability. Tests ordinary and
  lazy imports against the embedded Python normalization rules.

### `tests/test_quality_toolchain.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies the centralized quality registry, integrity locks, policies,
  runtime probes, and external-tool installer.
- Usage: Run with Python's `unittest`; network behavior is replaced by
  deterministic in-memory responses and local artifacts.
- Notes: Covers declaration drift, exact direct dependencies, complete hashes,
  coverage policy, HTTPS redirects, archive safety, symlink rejection,
  staged probes, atomic publication, and bounded diagnostics.

### `tests/test_npm_security.py`

- Type: `file`
- Status: `required`
- Goal: Proves fail-closed advisory validation and bounded npm execution.
- Usage: Run `python -B -m unittest discover -s tests -p test_npm_security.py`.
  Controlled npm responses keep the suite offline and independent of installed
  checkout dependencies.
- Notes: Covers understated severity, stale counts, inconsistent exit codes,
  missing or cyclic advisory references, CLI removal, isolated cache cleanup
  and descendant timeouts. The shared fixture
  helper is tested without hiding persistent cleanup errors.

### `docs/superpowers/`

- Type: `directory`
- Status: `required`
- Goal: Keeps implementation plans and verification reports for the starter.
- Usage: Use the dated records to trace decisions and evidence.
- Notes: The initialization ZIP excludes this source history.

### `docs/superpowers/plans/`

- Type: `directory`
- Status: `required`
- Goal: Groups implementation plans by date and subject.
- Usage: Consult the relevant plan for scope and acceptance criteria.
- Notes: Check the corresponding reports for execution results.

### `docs/superpowers/plans/2026-09-12-universal-template.md`

- Type: `file`
- Status: `required`
- Goal: Records the implementation plan for the thirteen retained findings from
  the v2.10.0 audit.
- Usage: Consult its tasks when tracing the design of the universal template.
- Notes: Covers initialization, upgrades and compatibility with existing
  repositories.

### `docs/superpowers/plans/2026-10-12-audit-remediation.md`

- Type: `file`
- Status: `required`
- Goal: Records the approved remediation scope, decisions and proof requirements.
- Usage: Follow its eight tasks and nineteen finding identifiers; candidate
  preparation remains separate from GitHub activation and publication.
- Notes: A plan alone does not close a finding or attest completed verification.

### `docs/superpowers/reports/`

- Type: `directory`
- Status: `required`
- Goal: Collects audit evidence and qualification results.
- Usage: Match each report to its scope, revision and environment.
- Notes: Results apply to the runs documented in each report.

### `docs/superpowers/reports/2026-10-13-audit-remediation-evidence.md`

- Type: `file`
- Status: `required`
- Goal: Tracks each audit finding, local changes, verification and remaining proof.
- Usage: Read alongside the approved plan before candidate qualification or
  GitHub activation; update it from observed results.
- Notes: Source-only evidence, excluded from consumer packages. Separates focused
  local tests, interrupted suites, hosted evidence and live governance settings.

### `docs/superpowers/plans/2026-10-16-audit-remediation.md`

- Type: `file`
- Status: `required`
- Goal: Records the approved F01-F16 correction scope and compatibility rules.
- Usage: Follow its distinct lots, tests and qualification gates.
- Notes: Source-only plan; it does not attest implementation or verification.

### `docs/superpowers/reports/2026-10-16-audit-remediation-evidence.md`

- Type: `file`
- Status: `required`
- Goal: Tracks F01-F16 corrections, review and verification evidence.
- Usage: Distinguish focused results, failed/interrupted attempts and final
  local or hosted qualification before closing findings.
- Notes: Source-only evidence; preserves the original dated reports.

### `docs/superpowers/reports/2026-10-16-f14-experiment.md`

- Type: `file`
- Status: `required`
- Goal: Records F14 closure under the accepted hosted experimental criterion.
- Usage: Read with the canonical protocol and the companion JSON receipts.
- Notes: Source-only results; distinguishes measured H from its later report
  commit, component costs from actual job durations, and simulated eligibility
  from real production release evidence.

### `docs/superpowers/reports/2026-10-16-f14-experiment.json`

- Type: `file`
- Status: `required`
- Goal: Retains exact experimental metrics, identities and artifact digests.
- Usage: Inspect alongside the human-readable experiment report.
- Notes: Source-only compact evidence; raw databases, ZIPs and logs are omitted.
  Hashes preserve provenance after expiry but cannot reconstruct those inputs.

### `docs/superpowers/plans/2026-10-27-audit-remediation.md`

- Type: `file`
- Status: `required`
- Goal: Records the approved F01-F19 scope, compatibility decisions and gates.
- Usage: Follow its nine tasks and distinguish local implementation from the
  separately authorized draft-PR publication and hosted qualification.
- Notes: Source-only execution contract; a plan does not attest passing checks.

### `docs/superpowers/reports/2026-10-27-audit-remediation.md`

- Type: `file`
- Status: `required`
- Goal: Records F01-F19 implementation, verification, rulings and remaining gates.
- Usage: Read the actual test, review and coverage results with their frozen SHA
  before treating local or hosted qualification as complete.
- Notes: Source-only evidence; preserves failed and interrupted attempts,
  compatibility changes, commit-grouping deviation and historical baselines.

### `docs/superpowers/reports/2026-10-28-windows-local-qualification.md`

- Type: `file`
- Status: `required`
- Goal: Records the two Windows corrections and completed local qualification.
- Usage: Read the frozen source identity, native regression evidence, complete
  platform results and coverage before assessing the corrected tooling.
- Notes: Source-only evidence; retains diagnostic failures and the discarded
  TEMP harness attempt, distinguishes local checks from hosted CI, and records
  cleanup scope without changing historical measurements.

### `tests/test_release_artifacts.py`

- Type: `file`
- Status: `required`
- Goal: Verifies deterministic artifact generation, explicit metadata gates,
  SemVer handling, schema validation, index checks, and tag checks.
- Usage: Install `tools/release-artifacts-requirements.txt`, then run
  `python -B -m unittest tests.test_release_artifacts`.
- Notes: Uses temporary Git repositories and leaves the source repository
  unchanged.

### `tests/test_release_publication.py`

- Type: `file`
- Status: `required`
- Goal: Verifies resumable release publication and native PowerShell exit codes.
- Usage: Run the Python unittest suite with Git Bash and PowerShell available.
- Notes: Executes the actual inline workflow scripts against confined local
  process stubs. Checks moved tags, recreated releases, partial uploads,
  digest and identity failures, empty starter recovery, promotion retries
  and exact pip/npm failure propagation.
  This source-only suite never publishes real release assets.

### `tests/test_repository_audit.sh`

- Type: `file`
- Status: `optional`
- Goal: Verifies dispatcher loading, profile routing, and repository-owned
  audit contracts.
- Usage: Run with Bash from the repository root.
- Notes: Exercises missing, malformed, and failing modules without changing a
  sourcing caller's shell state, plus guarded-merge, workflow, and distribution
  mutations with exact failure diagnostics. `--initializer-fixture` focuses the
  locked fixture inputs and real initial commit-message hook; the full suite
  includes that regression.

### `tests/test_verify_repository_audit_runs.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies exact workflow-run selection and proves that one failed
  required ref blocks a release even when another run for the SHA is green.
- Usage: Run
  `python -B -m unittest discover -s tests -p "test_verify_repository_audit_runs.py"`.
- Notes: Uses in-memory GitHub Actions fixtures, checks the CLI option order,
  version, and dry-run contract, and performs no GitHub queries.

### `tests/test_starter_kit_upgrade.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies facade compatibility, modular cumulative package construction,
  three-state planning, provenance gates, conflict handling, rollback, and
  archive path safety.
- Usage: Run
  `python -B -m unittest discover -s tests -p "test_starter_kit_upgrade.py"`.
- Notes: Uses temporary Git repositories and ZIP files without changing the
  working repository. It verifies the exact six-module topology, public
  re-exports, isolated imports, toolkit execution, adoption evidence and
  archive validation before publication. This starter-only test is excluded
  from the full package.

### `tests/test_starter_kit_manifest.py`

- Type: `file`
- Status: `optional`
- Goal: Verifies manifest generation, validation, identity gates, distribution
  perimeters, dry-run, idempotence, and release-tag inventory checks.
- Usage: Run
  `python -B -m unittest discover -s tests -p "test_starter_kit_manifest.py"`.
- Notes: Uses temporary Git repositories, only the Python standard library,
  and no network access. It checks the exact governance files and source-only,
  merge, initialize-only, and replace policies. This starter-only test is
  excluded from the full package.

### `docs/`

- Type: `directory`
- Status: `required`
- Goal: Stores repository documentation.
- Usage: Keep maintained documentation that supports the starter kit here.
- Notes: Avoid duplicating root-level community files.

### `docs/SKILLS.md`

- Type: `file`
- Status: `optional`
- Goal: Documents repository-scoped Codex skills.
- Usage: Consult to discover available skills, supported invocations,
  capabilities, dependencies, and limitations.
- Notes: This file is documentation-only. Each skill's `SKILL.md` remains the
  authoritative source for its behavior and instructions. Links the canonical
  source-only validation pilot while retaining the generic gates. Cumulative upgrades
  preserve this repository-specific inventory as initialization-only.

### `docs/guarded-pull-request-merges.md`

- Type: `file`
- Status: `optional`
- Goal: Defines the operator procedure and security boundaries for exact
  guarded squash merges.
- Usage: Read before requesting a guarded merge or separately activating its
  GitHub rulesets and repository settings.
- Notes: Documents the message contract, status `3` recovery, privilege split,
  fork safety, distinct rulesets, merge-method settings, and disposable pull
  request proof. Cumulative packages use the default `replace` strategy.

### `docs/quick-start.md`

- Type: `file`
- Status: `optional`
- Goal: Provides a concise English checklist for starting a new project.
- Usage: Follow the Windows PowerShell steps from release ZIP extraction to
  Git initialization, validation and optional GitHub publication.
- Notes: Links to the existing tool reference and explains how to disable
  GitHub Actions while preserving workflow files and local checks.

### `docs/repository-files.md`

- Type: `file`
- Status: `required`
- Goal: Maintains the inventory of repository files and directories.
- Usage: Update whenever repository files or directories are added or changed.
- Notes: This source inventory stays in the starter repository. The builder
  composes a separate project inventory from the packaged paths. Cumulative
  upgrades preserve the project inventory as initialization-only.

### `docs/release-package.md`

- Type: `file`
- Status: `optional`
- Goal: Explains automatic and manual enriched release package generation.
- Usage: Read before publishing or manually regenerating release package
  assets.
- Notes: Covers the rule-freshness gate, prerelease promotion, the mandatory
  automatic CI gate, generated ZIP contents, the sourced validation pilot,
  historical errors and recovery limits, local testing, and
  troubleshooting. Cumulative upgrades preserve this repository-specific
  guide as initialization-only. This operator guide is excluded from the full
  package.

### `docs/upgrade-toolkit.md`

- Type: `file`
- Status: `optional`
- Goal: Explains how to build, review, and apply a cumulative starter-kit
  upgrade.
- Usage: Follow the documented `build`, `plan`, and `apply` sequence when
  aligning a repository derived from an earlier starter-kit release.
- Notes: This source-repository guide is excluded from the full package because
  the toolkit embeds its own usage README.

### `docs/repository-migration.md`

- Type: `file`
- Status: `required`
- Goal: Records the verified migration of the canonical maintainer worktree.
- Usage: Consult before selecting a local worktree for future repository work.
- Notes: Documents the reason, validation evidence, operating decision, and
  safeguards without changing reusable starter-kit behavior.

### `templates/`

- Type: `directory`
- Status: `required`
- Goal: Stores reusable file templates for future projects.
- Usage: Adapt standalone templates to the project. The package builder
  applies the files under `templates/project/` automatically.
- Notes: `templates/release/` contains the release template and schemas.

### `templates/.codex/`

- Type: `directory`
- Status: `optional`
- Goal: Stores reusable Codex configuration templates for future projects.
- Usage: Copy supported files into a trusted project `.codex/` directory.
- Notes: Keep active repository Codex behavior in `AGENTS.md` unless a concrete
  project-level Codex configuration is needed.

### `templates/.codex/config.toml`

- Type: `file`
- Status: `optional`
- Goal: Provides a conservative project-level Codex configuration template.
- Usage: Copy to `.codex/config.toml` inside a trusted repository and adjust
  only project-specific settings.
- Notes: Keeps model, provider, authentication, MCP, hook, and personal
  preferences out of the reusable template. Uses placeholders instead of
  date-sensitive model names, defaults to unelevated Windows sandboxing,
  and documents network and elevation tradeoffs.

### `templates/.env.template`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable environment variable template for future projects.
- Usage: Copy to a project-specific environment template and replace
  placeholders.
- Notes: Intentionally broad checklist for common application settings.
  Contains placeholders and neutral local defaults; keep real environment
  files untracked.

### `templates/project/`

- Type: `directory`
- Status: `required`
- Goal: Supplies the files that replace starter maintenance content in new
  projects.
- Usage: The package builder copies tracked inputs relative to this directory
  into the ZIP root.
- Notes: The builder computes the final inventory after applying these files.

### `templates/project/CHANGELOG.md`

- Type: `file`
- Status: `required`
- Goal: Starts a project changelog without starter release history.
- Usage: The builder installs it as `CHANGELOG.md`.
- Notes: Initialization prepares the first project release entry.

### `templates/project/CODE_OF_CONDUCT.md`

- Type: `file`
- Status: `required`
- Goal: Provides a starting code of conduct for contributors.
- Usage: Project maintainers define the scope, reporting contact and
  enforcement process.
- Notes: The template leaves the contact unset.

### `templates/project/CONTRIBUTING.md`

- Type: `file`
- Status: `required`
- Goal: Introduces the shared quality checks and contribution workflow.
- Usage: Add project runtimes, test commands and review procedures before
  accepting contributions.
- Notes: The starter supplies the hook setup instructions.

### `templates/project/README.md`

- Type: `file`
- Status: `required`
- Goal: Introduces project initialization and the supplied workflows.
- Usage: Replace the introductory text with the project's purpose,
  prerequisites and usage.
- Notes: The builder installs this file as the project README.

### `templates/project/SECURITY.md`

- Type: `file`
- Status: `required`
- Goal: Provides the project's vulnerability reporting policy outline.
- Usage: Define supported versions, a private reporting channel and response
  procedures.
- Notes: Project maintainers own application reports.

### `templates/project/SUPPORT.md`

- Type: `file`
- Status: `required`
- Goal: Lists the support information a new project needs.
- Usage: Supply the issue tracker, documentation, supported versions and help
  channel.
- Notes: The template leaves project contacts unset.

### `templates/project/commitlint.config.cjs`

- Type: `file`
- Status: `required`
- Goal: Defines commit message rules for new projects.
- Usage: The builder installs this configuration at the project root.
- Notes: It retains the commit type rules and leaves scopes open to the
  project.

### `templates/project/docs/`

- Type: `directory`
- Status: `required`
- Goal: Supplies documentation specific to initialized projects.
- Usage: The builder places these files under `docs/` in the package.
- Notes: The inventory gains its path list during packaging.

### `templates/project/docs/SKILLS.md`

- Type: `file`
- Status: `required`
- Goal: Points project maintainers to the distributed release skill.
- Usage: Read the skill and its references before invoking it.
- Notes: Publication and protected integration require separate authorization.

### `templates/project/docs/project-configuration.md`

- Type: `file`
- Status: `required`
- Goal: Describes application checks, release settings and optional
  automations.
- Usage: Consult it when configuring `.starter-kit-project.json`.
- Notes: New projects use repository releases, no declared checks and disabled
  optional automations.

### `templates/project/docs/repository-files.md`

- Type: `file`
- Status: `required`
- Goal: Provides the introduction for the packaged file inventory.
- Usage: The builder appends the sorted paths of the composed package.
- Notes: `_starter-kit-files.json` records ownership and upgrade strategies.

### `templates/project/tools/`

- Type: `directory`
- Status: `required`
- Goal: Supplies the tool guide for new projects.
- Usage: The builder places the guide under `tools/` in the ZIP.
- Notes: The package excludes source manufacturing commands.

### `templates/project/tools/README.md`

- Type: `file`
- Status: `required`
- Goal: Documents the tools available in an initialized project.
- Usage: Use the guide for initialization, validation and release preparation.
- Notes: The builder installs it as `tools/README.md`.

### `templates/release/`

- Type: `directory`
- Status: `required`
- Goal: Stores the deployment manifest template and both release schemas.
- Usage: Keep the three files together. The release artifact tool selects
  the schema for the release kind.
- Notes: These files are data inputs. Their contents do not override repository
  or user instructions.

### `templates/release/manifest.template.json`

- Type: `file`
- Status: `required`
- Goal: Defines the structure of a deployment release `manifest.json`.
- Usage: The release artifact tool replaces every placeholder with explicit
  metadata or exact Git-tree facts.
- Notes: Keep unknown values unresolved until the user supplies them; do not
  add inferred defaults.

### `templates/release/manifest.schema.json`

- Type: `file`
- Status: `required`
- Goal: Defines the Draft 2020-12 schema for deployment release manifests
  with `manifest_version` set to `2.0.0`.
- Usage: Validate the completed manifest with format checking enabled.
- Notes: The schema remains independent from repository conduct rules and is
  packaged with the release automation.

### `templates/release/repository-manifest.schema.json`

- Type: `file`
- Status: `required`
- Goal: Defines the Draft 2020-12 schema for repository release manifests.
- Usage: The release artifact tool validates the Git tree inventory and release
  fields against this schema.
- Notes: Version `3.0.0` requires `release_kind` to be `repository`.

### `templates/.gitconfig`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable user Git configuration template.
- Usage: Copy to a user Git config, replace identity placeholders, and adjust
  the editor command if needed.
- Notes: Documents `code --wait`, pager behavior, line ending conversion,
  whitespace checks, command autocorrection, and a commented `commit.template`
  example. Uses tab indentation covered by `.editorconfig`. Keep personal
  identities out of this file; repository `.gitconfig`
  files are not loaded automatically by Git.

### `templates/CHANGELOG.md`

- Type: `file`
- Status: `required`
- Goal: Provides the default changelog structure for future projects.
- Usage: Replace version, date, and category placeholders in new projects.
- Notes: Keep the category structure aligned with Keep a Changelog.

### `templates/CODE_OF_CONDUCT.md`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable code of conduct structure for future projects.
- Usage: Replace placeholders with project-specific behavior and policy details.
- Notes: Keep the root file concrete and this file generic.

### `templates/CONTRIBUTING.md`

- Type: `file`
- Status: `required`
- Goal: Provides a reusable contribution guide structure.
- Usage: Replace placeholders with project-specific contribution policies.
- Notes: Keep the root file concrete and this file generic.

### `templates/GITHUB_RELEASE_NOTES.md`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable GitHub release notes structure.
- Usage: Copy into a GitHub release draft and replace placeholders.
- Notes: Keep release notes concise and aligned with the project changelog.

### `templates/README.md`

- Type: `file`
- Status: `required`
- Goal: Provides the default README structure for future projects.
- Usage: Replace placeholders with project-specific content.
- Notes: Keep the root README concrete and this file generic.

### `templates/README_TOOLS.md`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable README structure for directories that contain
  scripts, command-line tools, or maintenance utilities.
- Usage: Copy to a tool directory as `README.md`, then replace placeholders
  with exact commands, options, inputs, outputs, side effects, and exit codes.
- Notes: Use for collections such as `tools/`; keep per-tool entries aligned
  with the current implementation and avoid inventing undocumented behavior.

### `templates/SECURITY.md`

- Type: `file`
- Status: `required`
- Goal: Provides a reusable security policy structure.
- Usage: Replace placeholders with project-specific security policy details.
- Notes: Keep the root file concrete and this file generic.

### `templates/SKILLS.md`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable documentation-only inventory structure for Codex
  skills.
- Usage: Copy to a repository documentation directory as `SKILLS.md`, then
  replace placeholders from existing skill source files.
- Notes: Keep the generated inventory in English, source-based, and limited to
  capabilities and paths that actually exist. Each `SKILL.md` file remains
  authoritative.

### `templates/SUPPORT.md`

- Type: `file`
- Status: `optional`
- Goal: Provides a reusable support policy structure for future projects.
- Usage: Replace placeholders with project-specific support channels.
- Notes: Keep the root file concrete and this file generic.

## Consumer package composition

`templates/project/` contains source-owned consumer README, community documents,
tool documentation and project configuration guidance. These inputs replace
source maintenance prose in the initialization ZIP and are themselves excluded.
The builder generates `.starter-kit-project.json` from the shared default reader
as initialize-only, and composes Commitlint without the canonical scope enum.
It computes exact inventories and checksums after all substitutions and verifies
ZIP bytes and modes. `tests/`, `docs/superpowers/`, migration journals and source
manufacturing commands remain source-only. Runtime ownership follows exact
inventory entries rather than every file under `tools/` or `tests/`.
