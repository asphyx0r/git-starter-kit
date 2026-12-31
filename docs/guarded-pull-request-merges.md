# Guarded pull request merges

This guide explains how maintainers validate an exact squash message before a
privileged pull request merge. The mechanism is distributed with the starter
kit, but enforcement remains inactive until publication and GitHub repository
activation are separately authorized and completed.

## Safety model

The requester validates the exact UTF-8 message with the repository-pinned
Commitlint, seals the pull request number and 40-character head SHA, and sends a
`guarded-squash-merge` repository dispatch. The workflow correlates the request
with `Guarded merge <UUID>` and checks out only the immutable default-branch
commit resolved by `activation`, with credential persistence disabled.

The workflow never checks out or executes pull request code. Fork pull requests
are therefore supported. Its first pass has only `contents: read` and
`pull-requests: read`; it decodes the event payload, checks the SHA-256 digest,
validates the exact message, re-reads the pull request, and requires all
effective default-branch status-check contexts to be present and successful.
The exact required `Repository audit` check must come from the `Repository
audit` workflow on a `pull_request` event. The tool brackets that check query
with reads of the pull request head SHA so a concurrent head update fails
closed.

Each pass reads the [check results](https://docs.github.com/en/graphql/reference/checks)
for the latest pull request commit through GraphQL and verifies the sealed SHA
on every page. When a rule specifies a positive `integration_id`, every result
for that context must identify the expected GitHub App through
`checkSuite.app.databaseId`. A missing or different App, a legacy commit
status without App identity, or an incomplete response stops validation.
GitHub also enforces the rule when it evaluates the merge.

A null `integration_id` permits any source for that rule. The successful state
and the audit workflow and event requirements still apply. The guard rejects
boolean, string and nonpositive integration IDs.

The final read in each pass uses a dedicated GraphQL query for the pull request
head, base target, auto-merge request, actual merge-queue membership, and
merge-queue availability. GitHub CLI's `pr view --json` does not expose both
merge-queue booleans. This final point-in-time read closes head, base, auto, or
queue changes that occur while checks are inspected. A change after that read
and before the merge API call remains a race, so the exact postcondition below
is still mandatory.

Only after that pass succeeds does the workflow mint the existing GitHub App
token, limited to `contents: write` and `pull-requests: write`. It repeats every
validation with that token. Each pass also requires repository auto-merge to
be disabled, rejects every effective merge-queue rule on the trusted default
branch, and rejects a pull request that already has auto-merge enabled or is
queued. The final command calls the GitHub merge API through `gh api`, with
squash mode, the exact subject/body and the sealed head SHA in a JSON file.
The server evaluates the App's separate update-rule bypass and all ordinary
protections. No administrator, auto-merge or branch-deletion option is used.

Both passes also require squash as the only repository merge method and the
only method allowed by every effective pull-request rule. The repository policy
read uses GraphQL's `autoMergeAllowed`, `mergeCommitAllowed`,
`rebaseMergeAllowed` and `squashMergeAllowed` booleans together, because REST can
omit merge-method settings for the read-only workflow identity. Missing or
non-boolean values fail validation; no additional permissions are requested.
The active branch rules must include a repository-owned `Restrict updates` ruleset, separate from
ordinary protections, with fetch-and-merge disabled. Missing, malformed or
incomplete activation fails before dispatch or merge.

GitHub can omit the update rule's parameters for a repository without an
upstream. The guard accepts that representation only when repository metadata
explicitly identifies a non-fork. Forks still require the explicit disabled
parameter; null or malformed parameters are rejected.

These reads preserve the workflow's existing permissions. They verify active
rules and merge settings, but do not establish who can bypass a ruleset. GitHub
can omit `bypass_actors` when the token cannot write that ruleset. A maintainer
with administrative access must audit the complete bypass lists at activation
and after any governance change; absent data is not evidence of an empty list.
See the [GitHub ruleset API](https://docs.github.com/en/rest/repos/rules#get-a-repository-ruleset).

## Prerequisites

Install the locked Node dependencies and authenticate GitHub CLI:

```bash
npm ci --ignore-scripts --prefix tools/quality
gh auth status
```

The distributed `agent-rules-update.yml` and `guarded-pull-request-merge.yml`
currently share the repository variable `AGENT_RULES_APP_CLIENT_ID` and secret
`AGENT_RULES_APP_PRIVATE_KEY`. Granting this App an update exception also gives
the proposal workflow that authority. Keep new enforcement inactive until the
[separate Apps](#prepare-separate-github-apps) are deployed and verified.
Never put credentials in a message, event file, command, or log.

## Message contract

Write the complete candidate to a file without normalization. It must be
non-empty UTF-8 without BOM or NUL, use LF only, and end in exactly one LF. The
only accepted forms are:

```text
subject
```

or:

```text
subject

body
```

The second form may contain multiple body lines. Commitlint still enforces the
repository limits, including the 72-character body-line maximum. The tool
always supplies both `commit_title` and `commit_message`; subject-only messages
use an explicit empty message so GitHub cannot generate default text.

## Request a merge

Preview validation and the sealed dispatch without sending it:

```bash
python tools/merge-pull-request.py --dry-run request \
  --pull-request 17 \
  --message-file /path/to/merge-message.txt \
  --repository owner/repository
```

Send the request and answer with an uppercase `Y` when prompted:

```bash
python tools/merge-pull-request.py request \
  --pull-request 17 \
  --message-file /path/to/merge-message.txt \
  --repository owner/repository \
  --timeout-seconds 900
```

Use `--force` only when an already approved automation must skip the prompt.
It does not bypass message, pull request, head SHA, or required-check
validation. Omitting `--repository` selects the repository resolved by `gh`.
Immediately before the mutating dispatch POST, the requester prints and flushes
the exact `Guarded merge <UUID>` identity. Preserve it for recovery if the
requester is interrupted.

`--timeout-seconds` must convert to a finite, non-negative value. The requester
rejects an unrepresentable value before it can dispatch anything.

Run correlation accepts only the guarded workflow path as returned by the API,
either bare or suffixed with `@<default-branch>`. It also requires the
repository-dispatch event, exact UUID title, default head branch, and a valid
40-character head SHA before trusting a completed run.

The `execute --event-file` interface is for the repository-owned workflow. A
maintainer should not invoke it with a hand-built payload as a substitute for
the request path.

## Results and recovery

Exit status `0` means the requested operation was confirmed successful. Status
`1` means validation or the operation definitely failed, and status `2` means
the command line was invalid. Status `3` means an irreversible submission may
have started but its exact result is unavailable or conflicting. This includes
a lost repository-dispatch response, an uncorrelated or duplicate workflow
run, a timeout, and a merge whose final state or exact message cannot be read.
Every status-3 diagnostic includes the exact `Guarded merge <UUID>` identity.

A confirmed merge followed by local cleanup failure returns status `1` and
reports the confirmed repository, pull request and head together with the
residual path and cleanup error. The merge remains confirmed. If an earlier
operation also failed, its status or interruption remains primary and cleanup
details accompany it. Inspect the reported state before retrying.

Never automatically repeat a status `3` request. First inspect GitHub Actions
for the exact `Guarded merge <UUID>` run and inspect the pull request. A repeated
dispatch uses a new UUID and can race with the original request; UUID and hash
values provide correlation and integrity, not origin authentication.

After the merge API returns, and after any correlated workflow result including
`success`, the requester or executor requires the pull request to be merged,
still targets the trusted default branch with the sealed head, reads the real
merge commit, validates its message with Commitlint, and compares it
byte-for-byte with the candidate. The only accepted difference is GitHub
omitting the candidate's single final LF. An explicit `OPEN` or `CLOSED` state
without a merge commit proves failure and returns status `1` only when the final
GraphQL read also proves the same base/head identity and inactive auto-merge
and merge-queue state. An unavailable read, changed base or head, active
auto-merge or queue state, or a conflicting merged message returns status `3`
with the request UUID.

## Prepare separate GitHub Apps

This is a proposed migration. It requires separate approval for workflow
publication, GitHub configuration and activation in each repository. Adding
these settings alone leaves the distributed workflows on the shared identity.

### Target identities

- The proposal App pushes `automation/agent-rules-update` and opens or updates
  its pull request. Only the `publish` job of `agent-rules-update.yml` uses the
  `agent-rules-proposal` environment, `vars.AGENT_RULES_PROPOSAL_APP_CLIENT_ID`
  and `secrets.AGENT_RULES_PROPOSAL_APP_PRIVATE_KEY`. It has no bypass.
- The merge App executes the validated squash request. Only the `guarded-merge`
  job of `guarded-pull-request-merge.yml` uses the `guarded-merge` environment,
  `vars.GUARDED_MERGE_APP_CLIENT_ID` and `secrets.GUARDED_MERGE_APP_PRIVATE_KEY`.
  Its numeric App ID is the sole bypass actor on the separate update-only
  ruleset. Neither App may bypass required checks or reviews. Preserve the
  expected check provider's `integration_id`.

### Transition procedure

1. Record both current workflow revisions, enabled automations, the installed
   App ID, repository settings and complete administrative ruleset responses.
   Identify the last verified merge-only configuration, if one exists.
   Pause proposal runs and drain outstanding requests before the switch.
2. Register two distinct Apps with independent client IDs and signing keys.
   Install each only on the target repository. Limit each installation token
   to that repository and the existing `contents: write` and
   `pull-requests: write` permissions. Keep `GITHUB_TOKEN` read-only.
3. Configure both [protected environments][environments] before deploying the
   workflow changes. Scope each variable and private key to its environment.
   Remove any repository or organization fallback for those names. An
   environment name alone proves no restriction. Verify the effective ref
   policies and require independent approval of the expected workflow, job
   and revision before releasing its key. Prevent self-approval and bypass
   of the protection rules. If the repository cannot enforce this separation,
   keep activation paused.
4. Allow the merge dispatch only from the trusted default branch. For
   proposals, test the default branch for scheduled and manual runs and the
   authorized release tags for published releases. The deployment ref comes
   from the triggering event even when checkout uses a different trusted SHA.
   Reject unreviewed workflows and refs requesting either environment.
5. Review the paired workflow and audit contract changes together. Keep
   activation and external synchronization outside both environments. Verify
   the sealed transfer before minting the proposal token. Keep the read-only
   merge pass before token creation and the full revalidation afterwards.
   Reject missing, crossed or shared credentials without a legacy fallback.
   Test the migration and recovery in a disposable repository first.
6. Publish the reviewed change through the existing protected process.
   Confirm the final transition request has completed, pause new requests
   and account for queued runs and outstanding installation tokens. Retire
   access through the shared key, including older workflow revisions.
   For an existing update-only ruleset, replace the sole bypass actor in
   one change. Never add a second actor or disable the rule during handover.
   For first activation, follow the procedure below.
7. With disposable pull requests, prove that the proposal App can publish
   but cannot update the default branch. Prove that a missing or failed
   required check blocks both Apps, and only the merge App can complete
   the guarded squash after all checks pass. Record the two App IDs, job
   identities, run IDs, check results, ruleset evidence and merge SHA.
   Resume only the previously authorized automations.

### Rollback

Before handover, stop the transition and leave the existing protections
intact. After handover, pause both workflows, reconcile any in-flight
dispatch by UUID and inspect the actual merge state before retrying.
Revoke access for the affected identity. If a verified merge-only fallback
exists, restore its credentials in `guarded-merge` and replace the update-only
exception with that App's numeric ID in one change. Keep proposals suspended
until their separate access is verified. Repeat the administrative audit and
disposable checks before resuming. If no verified fallback exists, leave
merges blocked.
Never restore a shared key, relax checks or undo an already confirmed merge
as part of credential recovery.

[environments]: https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments

## Activate enforcement separately

Adding these files does not activate repository enforcement. A separately
authorized publication and GitHub configuration change must complete all of
the following steps for each target repository:

1. Publish a release or cumulative package containing the workflow, CLI,
   audit contract, and this guide. The tests remain source-maintenance assets
   and are not distributed to consumer repositories.
2. Install that package on the repository's default branch and require its
   normal `Repository audit` pull request check.
3. Set `automations.guardedMerge` to `true` in `.starter-kit-project.json` on
   the default branch, then create a distinct default-branch ruleset that
   enables only the GitHub `Restrict updates` rule and grants bypass only to
   the merge App, with `always` mode and fetch-and-merge disabled. Use the
   numeric App ID from its owner settings, not its client ID or bot account ID.
4. Keep the default branch's existing protections without a bypass actor for
   either App, so both remain subject to required checks and review controls.
5. Disable repository auto-merge and ensure that no repository or organization
   ruleset applying to the default branch enables a merge queue. GitHub CLI can
   otherwise implicitly enable auto-merge or enqueue a pull request, as
   documented by [`gh pr merge`](https://cli.github.com/manual/gh_pr_merge).
6. Disable merge-commit and rebase merge methods in repository settings,
   leaving squash merge as the supported method.
7. Use administrative credentials to inspect every applicable ruleset and its
   complete bypass list. The distinct update-only ruleset must have exactly the
   merge App as its sole bypass. Ordinary protections must have no App
   bypass. Record the full responses. Repeat this audit after governance changes;
   the limited workflow tokens cannot prove the bypass configuration each time.
8. Open a disposable pull request and prove that a manual merge is blocked,
   while the merge App succeeds only after the required checks pass.

Record the ruleset identities, App identity, repository settings, disposable
pull request, required-check run, guarded workflow run, and merge commit as the
activation evidence. Do not describe enforcement as active before that proof
exists.

## Distribution

The workflow, CLI, and this guide use the starter kit's default `replace`
package strategy; source-maintenance tests are excluded from consumer packages.
This guide is replace-managed, but a customized consumer copy is protected from
replacement. Cumulative upgrades apply the current distribution policy without
changing generated release-identification artifacts.
