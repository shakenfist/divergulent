# Development

Tests and linting run through `tox`:

```bash
tox -epy3      # unit tests (stestr + testtools)
tox -eflake8   # style checks on the current change
```

Everything the project gates on is a pre-commit hook — actionlint over
the workflows, shellcheck over `tools/`, skillsaw over the agent
context files, the source size ratchet described below, the release-lib
shell tests over the publish path, and the two `tox` environments above — so the local run is the same gate CI
applies:

```bash
pre-commit install       # once, per clone
pre-commit run --all-files
```

CI runs `pre-commit run --all-files` on pull requests and merge queue
entries (`.github/workflows/unit-tests.yml`), which is what makes the
hooks enforced rather than advisory: a commit made with `--no-verify`,
or from a clone that never ran `pre-commit install`, is still checked.

### Source size

`tools/source-size-ratchet.py` is the fleet's source size ratchet,
copied byte for byte from `templates/source-size-ratchet/` in
[shakenfist/development](https://github.com/shakenfist/development).
Change it there and re-sync; a locally edited copy fails the
consistency audit. It runs as a pre-commit hook, so
`pre-commit run --all-files` in CI is what makes it gate a merge.

It measures two things against baselines in `tools/`, and a file fails
only when it grows past what its own entry allows:

| Baseline | What it holds |
|----------|---------------|
| `tools/source-size-baseline` | Every source file over 1,500 lines, with its length |
| `tools/comment-block-baseline` | Every file with a comment block over 15 lines, with the total of its oversize blocks and its longest |

A listed file may stay that size for ever. It may grow by up to 5% of
its entry (truncated to a whole line) without an edit, because an exact
entry is a merge conflict between any two pull requests that grow the
file; the check names every file inside that headroom on every run.
Past the headroom, or for anything new crossing a threshold, the same
pull request must edit the baseline by hand — a one-line diff a
reviewer cannot scroll past, which is the whole point: a file gets long
a few dozen lines at a time, and no single diff is the one that made it
long. So growing one past its headroom is a decision to argue for in
the pull request description, not a thing to regenerate. The comment
block baseline takes no headroom. `--update` only ever lowers an entry,
and `--report` lists the oversize comment blocks without reading either
baseline. The headroom does not compound: `--update` never raises an
entry, so untracked growth stays bounded at 5% of the entry. The
reasoning and measurements behind the 5% are in `README.md`, section
Headroom, of `templates/source-size-ratchet/` in shakenfist/development
(the tool's own comments cite it as "README.md, Headroom"). `--init
[both|comments|length]` is the adoption mode, writing a baseline from
the current tree. Generated trees are excluded through the optional,
root-anchored glob files `tools/source-size-exclude` and
`tools/comment-block-exclude`; neither exists here today, so do not
raise a baseline entry to cover generated code.

The comment baseline is the enforcement half of the
`comment-proportion` rule, and the `trim-comments` skill is the way to
come back under it. Note that the comment detector matches a marker at
the start of a line and parses nothing else, so a `#` line inside a
heredoc counts as a comment; a false positive is already in the
baseline and surfaces only if someone lengthens the block. For the same
reason docstrings, `/* */` blocks and doc comments are not measured at
all: the rule still applies to them, by review rather than by the hook.

### Human review tracking

Whole-file human review is tracked with weAudit marks in `.vscode/`,
summarised in the generated `REVIEWS.md`. `.vscode/review-scope.toml`
decides which files are in scope; every tracked file must be either
included or excluded by name, which
`tools/review-tracking.sh scope-orphans` checks. Typical use is
`tools/review-tracking.sh next` to pick a file and `stamp` before
committing the marks (signed). It needs a clone of
[shakenfist/development](https://github.com/shakenfist/development)
beside this one; the workflow is described in that repository's
[code review tracking](https://github.com/shakenfist/development/blob/main/docs/code-review-tracking.md).

`.github/workflows/prune-reviews.yml` discards marks on files that have
changed, and imports reviews of byte-identical files from
shakenfist/development. It, `tools/ci-prune-reviews.sh` and
`tools/review-tracking.sh` are byte-identical copies of
`templates/review-tracking/` there: change the template, not the copy.
A pull request that touches only review state skips the checks job,
CodeQL and the sample output, but not the secret scan.

The workflow pushes straight to `develop`, which the ruleset protects, so
it needs one-time setup that lives outside the repository: the
shakenfist-review-marks GitHub App installed here and added as a bypass
actor on the develop ruleset, and a `review-marks` environment limited
to the default branch holding `REVIEW_MARKS_APP_KEY` and
`REVIEW_MARKS_APP_CLIENT_ID`. Without them every run fails red at the
push step. See `templates/review-tracking/README.md` in
shakenfist/development.

### Dependency updates

Renovate does not run from a workflow in this repository. It runs
centrally, from `shakenfist/development`'s fleet runner, over every
repository in the organisation, and `renovate.json` extends that
repository's `renovate-fleet` preset, which holds the shared policy: the
schedule, the 3-day `minimumReleaseAge`, automerge off, the pre-commit
manager and SHA pins for third-party actions. [The Renovate
audit](https://github.com/shakenfist/development/blob/main/docs/audits/renovate.md)
describes the runner, its cadence and the preset. `renovate.json`
carries nothing beyond the preset. Do not add a per-repository Renovate
workflow back: two Renovate instances over one repository race on branch
creation.

### Merging

Pull requests merge through a merge queue on `develop`, not with the
merge button directly. A pull request can be queued once its "Can
enqueue" check passes. The queue then runs `unit-tests.yml` again on
the commit it is about to merge, and merges only when "Can merge"
passes. That second run is the one a release counts (see "Releasing"
below), so a change merged around the queue, by an administrator
bypassing it, cannot be released until a later commit has gone through
the queue.

The queue builds one entry at a time (a serial queue is what the
consistency audit's `merge-queue-config` criterion accepts, and
RELEASE-SETUP.md describes the ruleset). `unit-tests.yml` has no
`concurrency` groups today, so nothing depends on that yet. A group
added to a job that a queue run reaches must key a first attempt on
`github.event.merge_group.base_ref` and a re-run on `github.ref`, as
client-python-ova's `ci.yml` does, and it would then depend on the
queue being serial: raising the build concurrency would make each
entry cancel the one ahead of it. A re-run keeps its original event,
so the `github.run_attempt == '1'` test is what stops a "Re-run jobs"
on an old queue run from cancelling the live entry or being cancelled
by it.

The two checks are the `can-enqueue` and `can-merge` jobs at the bottom
of `unit-tests.yml`. A job added to that workflow goes in the `needs:`
of both, or the queue will not wait for it. The automated reviewer
stays out of them: it is advisory and must not block a merge.

### Fork pull requests

**Every pull request from a fork waits for a maintainer before any of
it runs.** This repository sets the Actions contributor-approval policy
to `all_external_contributors`, not just first-time contributors, so
the gate stands in front of every external run rather than lapsing once
someone has had one pull request merged. GitHub creates the workflow
runs and holds them at `action_required`; releasing them is a
maintainer deciding to execute a contributor's code.

That decision is the whole guard, so it is worth knowing what it buys.
Every CI job here runs on this fleet's self-hosted runners, which hold
credentials reaching the rest of the CI mesh, and `unit-tests.yml`
executes the checkout's own `tox` environments and pre-commit hooks.
Approving a fork's run therefore runs that fork's code on those
runners. The policy applies per run, not per contributor, so an
approval granted for one commit does not carry to the next one pushed.

Individual jobs are not separately fork-guarded, and a job added to a
workflow here does not need to be: the gate is ahead of all of them.
The exception is the bot automation -- `pr-retest.yml` and
`pr-re-review.yml` run on `issue_comment`, which no approval gate
covers, and carry their own fork guards for that reason.

`.github/fork-exposure.json` and `.github/fork-posture.json` are the
machine-readable form of this section, read by the fleet consistency
audit. `fork-posture.json` names the posture (`approval`) and points
here. `fork-exposure.json` has one entry per job in a
`pull_request`-triggered workflow, keyed `workflow.yml:job`, with an
`exposure` of `RUNS_PR_CODE` (executes code the branch authored),
`READS_PR_CODE` (checks it out and parses it as data) or `NO_CHECKOUT`
(never checks the branch out), and a `reason`. A job added to such a
workflow needs an entry. `pr-retest.yml` and `pr-re-review.yml` are
deliberately absent: they run on `issue_comment`, not `pull_request`,
and are covered by their own fork guards.

### Installing packages in workflows

Workflows install Debian packages through `shakenfist/actions/apt-install`
(which waits for apt's locks) rather than inline `sudo apt-get`. Each such
step carries its own `timeout-minutes` to bound that wait. A script that needs
apt itself reads the action's `apt-get` output, as `tools/build-cache.sh` does
via `APT_GET_SH`, and refuses to run under Actions without it.

### Automated review

Once CI passes on a pull request, `shakenfist-bot` posts an automated
review. The reviewer itself lives in
[shakenfist/actions](https://github.com/shakenfist/actions); this
repository only carries the calling job in `unit-tests.yml`, just
above `can-enqueue` and `can-merge`. Its `needs:` list is the
CI-passed gate. It reviews a pull request once. Two bot commands are
available to anyone with write access, as comments on the pull
request:

| Comment | Effect |
|---------|--------|
| `@shakenfist-bot please re-review` | Request a fresh review of a pull request the bot has already reviewed |
| `@shakenfist-bot please retest` | Re-run the CI checks without pushing a commit |

`pr-retest.yml` and `pr-re-review.yml` are copied byte-for-byte from
`templates/ci-review-automation/` in
[shakenfist/development](https://github.com/shakenfist/development), so
neither names a workflow of this repository's. A retest dispatches the
workflow the `RETEST_WORKFLOW` repository variable names, which here is
`unit-tests.yml` -- the CI gate, running every pre-commit hook and the
unit suite. That is why `unit-tests.yml` carries a `workflow_dispatch`
trigger, and why the trigger has to be on `develop`: `gh workflow run`
reads it from the copy on the default branch.

Neither runs on a pull request from a fork: the reviewer runs Claude
Code with a write-capable token over a diff it did not write, so fork
pull requests are reviewed only on an explicit human request.

`.github/workflows/secret-scan.yml` scans the history for leaked
credentials with `gitleaks`, on pull requests and on pushes to
`develop`. It is not a pre-commit hook and it carries no path filter: a
credential pasted into a documentation example is a credential, so the
scan deliberately reads the prose a filter would skip. Reproduce it locally with `tools/gitleaks-scan.sh`, which runs
the same scan the workflow does — including the positive control that
plants a key and fails if `gitleaks` does not report it, so a clean
result means the scanner ran rather than that it was broken. Accepted
findings go in `.gitleaks.toml` when the content recurs (a test
fixture, a documentation placeholder) or in `.gitleaksignore` as a
fingerprint when a specific historical commit is being forgiven; never
suppress a finding for a credential that still authorises something.

`.github/workflows/sample-output.yml` runs a full `divergulent score`
on a Debian 13 runner and uploads the rendered report as a build
artifact, so reviewers can see how the output looks on a real machine
(and as a live end-to-end check). It deliberately runs without `--limit`:
a full run that cannot be done politely is a defect in the tool, and
limiting the job would hide it rather than fix it. A scheduled workflow
(`.github/workflows/build-cache.yml`) builds the whole-archive bundle on
a Debian 13 runner (`tools/build-cache.sh`), signs it
(`tools/sign-bundle.sh`), and publishes it (`tools/publish-cache.sh`) to
the rolling `cache` prerelease daily — incremental each day, a full
rebuild weekly — so `divergulent cache pull` serves a fresh, signed
bundle. All three publish scripts share `tools/release-lib.sh`, which
retries the GitHub API calls and then confirms each published asset is
reachable at its public download URL, at the size of the file just
uploaded, before reporting success — `gh release upload --clobber`
deletes the old asset before writing the new one, so an unretried
failure mid-call can leave a rolling release with neither.

Three things about that schedule are decisions rather than defaults.
**The publish target is a fixed `cache` tag marked prerelease, never
`/releases/latest`**: that URL resolves to the newest *software*
release, and a daily cache upload pointed at it would shadow the
tag-driven PyPI release. A prerelease on a fixed tag gives the client a
rolling URL without ever becoming the project's "latest". **The daily
run is incremental and the weekly one passes `--refresh`**, because an
only-ever-incremental builder would republish a once-bad cached value
indefinitely, while an always-clean one would pay the full crawl every
day: measured on the trixie archive, a cold build is about 95 minutes
and a cache-restored incremental build about 66 seconds. **The crawl
runs at the default 8 workers with no added per-request interval**, and
the schedule is what makes that polite — the 95-minute crawl at 8
concurrent connections to sources.debian.org is paid weekly, not daily.
Multiplying concurrent crawls, as a multi-release build matrix would,
is where that balance needs revisiting.

The signing jobs share a self-hosted runner label with workflows that a
`pull_request` can reach, and that was examined and accepted rather than
overlooked: a pull request job could only reach a signing job by
persisting state into it, and it cannot, because these runners are
ephemeral and a fork pull request gets no CI at all until a maintainer
approves it. Both halves are properties of the runner estate rather than
of this repository, so neither is visible in the tree — which is why the
reasoning is written here. A change to either, a long-lived runner or a
relaxed approval policy, puts the signing path back in question.

**Do not read politeness off a run's duration.** Scheduled
`build-cache.yml` runs report wall-clock durations from four minutes to
over seven hours, and almost none of it is crawling. A run of the
04:17 cron was created by GitHub at 08:54 (its own scheduled-dispatch
delay), picked up by the self-hosted runner at 11:52, and its build step
took 66 seconds. The cron time, the run's `created_at` and the moment
the build ran are three different things; the build *step* time is the
only one that says anything about the crawl.

Software releases are tag-driven (`v*`) and publish to PyPI via
Sigstore-signed tags and PyPI trusted publishing — see
[RELEASE-SETUP.md](https://github.com/shakenfist/divergulent/blob/develop/RELEASE-SETUP.md)
for the one-time configuration.

### Releasing

Pushing a `v*` tag triggers `release.yml`. Its jobs, in order:

1. `ci-gate` checks that `unit-tests.yml` succeeded on the tagged
   commit, in its merge queue run. A run started by hand, as
   `pr-retest.yml` does with `workflow_dispatch`, does not count. A
   queue run that fails, flaky or not, ejects its entry, so the commit
   it built never reaches `develop` and re-running that run cannot make
   any tag pass: re-queue the pull request and tag the commit that
   merges. Re-running a queue run helps only when the tagged commit's
   run was re-run after it merged and that later attempt failed,
   because the gate judges each run at its latest attempt; then use
   "Re-run jobs" on it. How the gate decides is documented with the
   action, as
   [`require-ci-success`](https://github.com/shakenfist/actions/blob/main/docs/actions.md#require-ci-success).
   It has no override.
2. `build` builds the sdist and wheel, then runs `twine check` and
   [`check-dist`](https://github.com/shakenfist/actions/blob/main/docs/actions.md#check-dist),
   which fails if the wheel holds a test directory. It runs only if the
   gate passed.
3. The publishing jobs wait for approval in the `release`
   environment, re-sign the tag with gitsign, and publish to PyPI with
   attestations.

So tag a commit that is on `develop` and went through the merge
queue, and wait for its `unit-tests.yml` run to finish first. A gate
failure means nothing was signed or published, so every failure is
recoverable: the template's
[recovery table](https://github.com/shakenfist/development/blob/main/templates/release-automation/README.md#recovering-from-a-gate-failure)
says what to do for each cause, which is usually moving the tag or
re-running CI and then the `ci-gate` job.

Running `release.yml` by hand with `workflow_dispatch` skips the gate
and the publishing jobs, and only builds and checks the packages.

The wheel ships the `divergulent` package and its subpackages but not
`divergulent.tests`, and ships no data files: nothing in the package
reads one at runtime. `[tool.setuptools] include-package-data` is
`false` in `pyproject.toml` because setuptools_scm would otherwise
offer every tracked file, tests and fixtures included, as package data.
A data file the code starts to load needs an explicit `package-data`
entry.

Process documents live at the repository root:
[PLAN-TEMPLATE.md](https://github.com/shakenfist/divergulent/blob/develop/PLAN-TEMPLATE.md)
(the starting point for new plan files) and
[PUSH-AUDIT.md](https://github.com/shakenfist/divergulent/blob/develop/PUSH-AUDIT.md)
(the pre-push audit runbook). For build, test, and style conventions
see
[AGENTS.md](https://github.com/shakenfist/divergulent/blob/develop/AGENTS.md);
for a module-by-module tour of the code see
[ARCHITECTURE.md](https://github.com/shakenfist/divergulent/blob/develop/ARCHITECTURE.md).
