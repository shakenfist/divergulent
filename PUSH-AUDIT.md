Thanks for your work on this. I appreciate it. Some final
checks before I push.

## How to use this template

The pre-push audit splits into two waves:

**Wave 1 — mechanical.** Build verification, lint, unit and
end-to-end test suites, and the parts of style conformance
that grep can answer. Always run wave 1 first; wave 2 is
only worth spending on if wave 1 passes.

**Wave 2 — judgment.** Code-quality/correctness,
test-coverage, documentation, and security review. Some of
this is mechanical (TODO/FIXME grep, dead-code detection, new
dependencies) and the rest needs sub-agents to read code and
apply judgment. The four judgment agents are independent and
can be spawned in parallel.

The management session reviews all findings, fixes any
issues, and confirms the push.

<!-- shared-block: audit-range-rule v1 -->
Audit range (shared block; do not edit -- the canonical copy lives
in shakenfist/development at
`templates/shared-blocks/audit-range-rule.md`):

- Fetch first. The default range runs from the remote-tracking
  default branch to `HEAD`, with three dots. Never diff against a
  local branch: a stale one silently adds other people's work to the
  audit.
- Write each command's range as
  `"${AUDIT_RANGE:-origin/<default-branch>...HEAD}"`, with this
  repository's default branch spelled out. A bare `$AUDIT_RANGE`
  that is unset leaves `git diff` comparing the working tree with
  the index, which is empty on a clean checkout, so every check
  passes over nothing.
- Work that has already landed is outside the default range. Audit
  it from its recorded landings: `<sha>^1..<sha>` for a merge
  commit, `<first>^..<last>` for commits that landed directly. Read
  several landings one at a time and pool the findings, or read the
  union of their diffs. Never use one span from the first landing to
  the last: it also holds unrelated work.
- A sub-agent's shell inherits nothing. Give every reviewer the
  resolved range, or a patch file made from it, including when
  another document sends a reviewer to a brief in this file.
- Every review reports the insertions and deletions it read. An
  empty diff, or totals that do not match the range, means the work
  was not audited, not that it passed.
<!-- shared-block-end -->

**In this project:** `AUDIT_RANGE` holds one range. For a pull
request that has landed, `export
AUDIT_RANGE='<merge-sha>^1..<merge-sha>'`. Confirm the sha is a
merge commit first (`git rev-list --no-walk --parents <sha>` shows
two parents); on a non-merge commit `^1` resolves anyway and audits
a single commit. For several landings (a
multi-phase plan), run the range-dependent checks in waves 1 and 2
(the greps and the `--stat` line) once per landing and pool the
findings; `pre-commit` and the test suite run once, against the
tree being pushed. Alternatively build one patch for the judgment
reviewers, truncating it first so an earlier audit's diff cannot
leak in:

```
: > /tmp/audit.patch
git diff <sha>^1..<sha> >> /tmp/audit.patch   # once per landing
```

The patch file is for the judgment reviewers only; the wave 1 and
wave 2 greps need a range and are not run over it.
`docs/plans/PLAN-release-1.0.md` (workstream 9) is the worked example
of a union of merge diffs. The `--shortstat` total is the
management session's figure for checking each reviewer's reported
insertions and deletions.

## Wave 1: Mechanical checks

Run the following, stopping on the first failure:

```
pre-commit run --all-files
tox          # or: pytest, if tox is not configured yet
```

`pre-commit` runs the configured lint and the unit tests;
there is no type checker configured in this project. `tox`
runs the full test matrix.

A defining concern for this project is that **tests must not
hit live external services.** Confirm the suite passes with
the network disabled (responses mocked or served from
recorded fixtures):

```
# Should still pass — no Repology / UDD / sources.debian.org calls
tox          # or pytest, run in an environment with no network
```

Prove the range resolves before reading any grep below as clean:

```
git diff --shortstat "${AUDIT_RANGE:-origin/develop...HEAD}" | grep . || echo 'EMPTY OR UNRESOLVED RANGE -- fetch, or set AUDIT_RANGE; do not read the greps below as clean'
```

Empty output is an empty diff, which means the work was not
audited: stop here rather than reading the greps below as clean.

Then a few grep-level style and hygiene checks on the audited
diff:

```
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -nE '^\+[^+].{120,}'  # lines > 120 chars
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -nE '^\+[^+].*\bprint\('  # stray print() in new code
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -nE '^\+[^+].*requests\.(get|post)\(' | grep -v 'timeout'  # network calls missing a timeout
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -nE '^\+[^+].*(subprocess\.|os\.system|shell=True)\b'  # shell-out review
```

Exit condition: wave 1 passes when the audit range resolves to a
non-empty diff, pre-commit, the test suite (including offline),
and the style/hygiene greps all come back clean. If anything fails, fix the cause and re-run
before spending on wave 2.

### Style conformance — judgment portion

The commands above cover what grep can prove. The remaining
style questions need a sub-agent to read code:

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | low |

**Brief for sub-agent (only if wave 1 passes):**

Check `git diff "${AUDIT_RANGE:-origin/develop...HEAD}"` (the management
session replaces this with the resolved range) for adherence to
project conventions in `CLAUDE.md` and `AGENTS.md`:

- Python conventions: import ordering, single quotes for
  strings and double quotes for docstrings, 120-char lines,
  no trailing whitespace.
- Data-source adapter conventions: does every new external
  source follow the shared fetch/normalise interface, go
  through the caching layer, and set a descriptive
  User-Agent? Direct ad-hoc network calls that bypass the
  cache are a finding.
- Politeness discipline (blocking): any new outbound request
  must respect documented rate limits / terms of use, carry
  a timeout, and degrade gracefully when the source is
  down. A new source with no caching or no backoff is a
  finding.
- Version-comparison discipline (blocking): version ordering
  must use Debian version semantics (e.g. `apt_pkg` /
  `dpkg --compare-versions`), never naive string comparison
  or `sorted()` on raw version strings. Epochs and Debian
  revisions must be handled correctly.

State the insertions and deletions you read (`git diff --shortstat <range>`
or `git apply --stat <patch>`, over the range or patch you were
given) before your findings.

Report a short list of any violations found. If none, say
"Style checks passed."

## Wave 2: Deeper review

Only run wave 2 after wave 1 passes.

Start with the mechanical sweep on the diff:

```
# TODO / FIXME / HACK / XXX in changed files
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -nE '^\+.*\b(TODO|FIXME|HACK|XXX)\b'

# New `# noqa`, `# type: ignore`, `pragma: no cover`, `# shellcheck disable` or `audit-ok:`
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' '*.sh' '.github/**' '**/Dockerfile*' '**/Makefile' \
  | grep -nE '^\+.*(# noqa|# type: ignore|pragma: no cover|# audit-ok:|# shellcheck disable)'

# Unsafe parsing of remote data (this tool parses a lot of it)
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -nE '^\+.*\b(yaml\.load\b|pickle\.load|eval\(|exec\()'

# New test functions vs files changed (sanity ratio); this --stat line blocks only via the wave 1 range check
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" --stat | tail -1
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" -- '*.py' | grep -cE '^\+\s*def test_'

# Documentation files touched (warns if none — the diff may have merited doc updates)
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" --name-only -- 'docs/*' '*.md'

# Classifier changed without the classifier docs being touched — if the
# first grep matches and the second is empty, the reader docs probably
# need an update (see 2c below)
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" --name-only -- 'divergulent/classify/*' 'divergulent/dep3.py'
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" --name-only -- 'docs/deterministic-rules.md' 'docs/workflow.md'

# New dependencies (supply-chain surface of the tool itself)
git diff "${AUDIT_RANGE:-origin/develop...HEAD}" --name-only | grep -E 'requirements.*\.txt|pyproject\.toml|setup\.(py|cfg)'
```

These report only — they do not block. Treat the output as
input to the judgment agents below. An added `audit-ok` marker
is read against its documented family: a marker whose family
is not documented in this runbook is itself the finding.

Then spawn the judgment agents. They are independent and
can run in parallel.

### 2a. Code quality and correctness

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | medium |

**Brief for sub-agent:**

The mechanical sweep has already extracted TODO/FIXME
comments, new `# noqa` / `# type: ignore`, and unsafe-parse
patterns. Take that report as input.

Add the judgment-level review on the diff
(`git diff "${AUDIT_RANGE:-origin/develop...HEAD}"`; the management session
replaces this with the resolved range):

- **Duplicated code:** Are there significant blocks of
  duplicated logic the mechanical scan can't see? Look
  especially for copy-paste across data-source adapters that
  should share a base class or helper.
- **Missed abstractions:** Should any new code be extracted
  into a shared module? Look for logic a second data source
  or output format would likely need.
- **Correctness — the heart of the tool (blocking):**
  - Version comparison uses Debian version ordering (epochs,
    `~` pre-release ordering, revisions), not string compare.
  - Staleness determination distinguishes "genuinely behind
    upstream" from "Repology hasn't matched the package" or
    "no upstream feed exists" — the latter must not be
    reported as confirmed staleness.
  - Patch/divergence classification reads DEP-3 headers
    correctly: `Forwarded: yes` / upstream origin is benign
    drift; `Forwarded: no` / vendor origin is real
    divergence; a missing header is *unknown*, not zero.
  - The scoring model does not let a single noisy signal
    dominate, and large trusted patch sets (e.g. the kernel)
    are not flagged as anomalous purely by patch count.
- **Cry-wolf avoidance (blocking):** any place that presents
  a heuristic or unverified signal as a definitive verdict
  is a finding. Uncertainty must remain visible in the
  output.
- **Triage the mechanical findings:** for each
  TODO / noqa / type:ignore / shellcheck disable the sweep flagged, say blocking
  or advisory and why. Skip ones inside test modules unless
  they disable coverage on production code.

<!-- shared-block: python-version-discipline v1 -->
Python version and typing (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/python-version-discipline.md`):

- No syntax or standard library API newer than the floor in
  `requires-python`. Structural pattern matching, `X | Y` unions in
  annotations evaluated at runtime, `tomllib`, and
  `datetime.UTC` each raise on an interpreter the package still
  claims to support, and none of them fail in CI when CI runs only
  the newest version. This is the finding to look for first: it is
  a real break on a real user's machine, not a style point.
- New and modified code carries type hints, and mypy is expected to
  be clean over it. A project part way through a staged rollout is
  held to the new code, not to the whole tree.
- Prefer the walrus operator and f-strings where they make the code
  read better, subject to the floor above.
- Raising the floor in `requires-python` is a supported-platforms
  decision, not a convenience: it drops users. If it is genuinely
  right, the platforms table, `requires-python` and
  `constraints.python` in `renovate.json` all move together.
<!-- shared-block-end -->

**In this project:** `requires-python` is `>=3.11`, so
`tomllib`, structural pattern matching, the walrus operator
and `X | Y` in annotations are all available, while
`datetime.UTC` (3.11) is fine but `itertools.batched` (3.12)
and `Path.copy` (3.14) are not. Note that `renovate.json`
carries no `constraints.python` today, so raising the floor
means adding one rather than editing one. There is no mypy
here either — neither `pre-commit` nor `tox` runs a type
checker — so read the typing bullet as "new code carries
hints", and treat a mypy rollout as its own change rather
than something this audit can expect to already be clean.

<!-- shared-block: comment-proportion v2 -->
Comment proportion (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/comment-proportion.md`):

- A comment or docstring earns its length by saying what the code
  cannot: the contract, the units, the failure modes, the reason a
  surprising choice is correct. Restating the code in prose is not
  documentation.
- A comment describes the code as it is now. What a block replaced,
  what was removed and which fix came when belong in the commit
  message, not the comment.
- The one exception is a previous mistake that must not be made
  again and that the implementation does not make obvious. It is
  written as the lesson ("do not X: Y happens"), not as the story
  of learning it.
- Measurements, figures, comparisons of alternatives and prose
  about user-visible behaviour go stale in a comment: they belong
  in `docs/`, the comment keeping the conclusion and a pointer.
- When the code a comment describes changes, rewrite the comment to
  fit. A paragraph appended to an existing comment is a finding.
- Treat as candidates any added comment or docstring that is longer
  than the code it documents, and any comment block over roughly
  fifteen lines attached to a body under ten. These are candidates,
  not verdicts -- a subtle algorithm, a public API contract, or a
  hard-won bug explanation can justify the length. In configuration
  (a workflow, an action, an Ansible task) the commented code is
  often one line, so the test is whether each sentence is still a
  constraint on that line.
- Where the length is not justified the finding is advisory, and
  the fix is to cut the restatement rather than delete the comment:
  keep the why, drop the line-by-line narration of the what.
- Where a repository's `source-size-ratchet` baselines comment
  blocks, it ratchets their length alone, so a block the length
  rule accepts can still fail the hook. That asks for a baseline
  entry with a reason in the pull request, not a shorter comment.
<!-- shared-block-end -->

<!-- shared-block: source-file-size v3 -->
Source file size (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/source-file-size.md`):

- Where a repository tracks whole-file human review, a file's cost
  is its length times how often it is touched: every change
  discards the review of the whole file, and the next session
  re-reads all of it. That, rather than taste, is why length is
  worth raising in review at all.
- Treat a source file over roughly 800 lines as a candidate to
  split, and one over roughly 1,500 as wanting a stated reason to
  stay whole. These hold whether or not a repository tracks review
  per file: tracking is what makes the cost repeat and become
  measurable, not what makes a long file expensive to read.
- There is no cap, and no file is ever forced to split: a file
  already over 1,500 lines may stay exactly that long. What it may
  not do is grow more than 5% past its baseline entry, and no file
  may cross 1,500, without a reviewed edit to the repository's
  baseline of oversize files -- the ratchet in
  shakenfist/development's `templates/source-size-ratchet/`
  checks that on every commit.
  Raising an entry is allowed: it is the stated reason, asked for
  where a reviewer cannot scroll past it. Where a repository has
  not adopted the ratchet, the push auditor applies the same rule
  by hand.
- The push auditor reads the files the diff touches, not only the
  diff. A branch that grows a file already over 800 lines is a
  finding to raise even when its own addition is small, because
  per-diff review is how slow growth gets past: every step looks
  reasonable on its own. Under 1,500 the finding opens a question
  rather than recording a defect. A raised baseline entry is
  reviewed as the decision it is, and its reason belongs in the
  pull request description.
- Generated files, vendored trees and protocol or data tables are
  exempt: they are not read the way source is, and a tool that
  counts them -- the ratchet included -- is measuring the wrong
  thing, so they belong in its exclusion list, not its baseline.
- Split along a seam that already exists -- one module's public
  entry point, one check, one subcommand, one endpoint -- so that
  a later change touches one of the pieces rather than all of
  them. A file split at a line number rather than at a seam is
  worse than the long file it replaced.
- Length is never reduced by deleting the comments and docstrings
  that explain why the code is the way it is. Those are what make
  a long file reviewable, and trading them for a line count makes
  the review worse while making the number better. A diff that
  shrinks a baselined file by deleting rationale comments or
  docstrings is a finding, not a win: the ratchet counts lines and
  cannot tell the difference, so the reviewer has to. Cut
  duplicated scaffolding first; see `comment-proportion` for what
  earns its length.
<!-- shared-block-end -->

<!-- shared-block: log-context v1 -->
Log context (shared block; do not edit -- the canonical copy
lives in shakenfist/development at
`templates/shared-blocks/log-context.md`):

- A warning or error about a request, connection or object says
  which one it was, and who asked, using what is in scope at that
  point. "Token is invalid, denying connection" with no client
  address is a finding: nobody can act on it.
- Attach the context once, where the request arrives, and log
  through that logger from then on, adding to it as more becomes
  known. Fields repeated at each call are the ones a new call
  forgets.
- Use the logger's structured fields rather than message text
  where it has them, and the names other components already use
  for the same thing, so that one query follows a request across
  all of them.
- Choose fields by name. Never log a whole request or object: it
  may carry a token, ticket or password.
- A message with no requester or object behind it, such as one
  about startup or configuration, needs none of this.
<!-- shared-block-end -->

**In this project:** there is no logger. `divergulent` is a CLI
and every diagnostic goes to stderr as a `divergulent: ...`
line from `cli.py`, so there are no structured fields to bind
and nothing to attach context to once. What the block asks for
still binds on the message itself: a message about a bundle,
a package or an origin names which one, and `cli.py` is the
pattern -- it quotes the path or the package in each of its
refusals. Should the project ever gain a logger, the rest of
the block applies as written.

<!-- shared-block: embedded-languages v1 -->
Embedded languages (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/embedded-languages.md`):

- A program in one language does not live inside a file of another:
  no Python in a shell heredoc or a `python3 -c` string, no shell
  script in a Python string. Linters, type checkers and reviewers
  read a file as the language its name says, so nothing checks the
  embedded program, and the container's quoting rules become traps
  inside it.
- The fix is to do the job in the container's own language, or to
  move the program to a file of its own that takes arguments. Length
  is not a defence: a short program is a short file.
- These are not findings:
  - Shell in a workflow `run:` step, a Makefile recipe or a
    Dockerfile, where the format requires it. More than about five
    lines is a candidate to move into a script, not a finding that
    needs a marker.
  - A short filter in awk, sed or jq, a regular expression or a
    database query: languages made to be written inside another.
  - Inline assembly through a language's own facility for it.
  - Text that is data where it sits: a fixture fed to the tool under
    test, or a template for a file being generated. A program the
    container writes out only in order to run it is not data.
- Anything else needs an exception at the site, in a comment reading
  `audit-ok: embedded-languages -- <reason>`. The reason says why a
  separate file cannot work, such as a script that must reach a host
  as one self-contained file. An embedded program with no marker, or
  a marker whose reason is only brevity or convenience, is a finding.
<!-- shared-block-end -->

**In this project:** the block applies to files the diff touches,
not to the whole tree; an untouched embedded program is backlog,
not a finding against the branch. One is known and baselined here
in the runbook, not by a marker at the site: the `python3 -c`
report parse in `tools/gitleaks-scan.sh`, which interpolates
`$CONTROL` into a Python string. The reason is deferral, which the
block does not accept as an exception, so move it to a file under
`tools/` (or a `jq` filter, only with the same `command -v` guard the
script applies to gitleaks, since the job does not install jq) when
that script is next edited. Non-trivial
workflow shell is expected to live in `tools/` (`AGENTS.md` cites
`tools/generate-sample-output.sh` as the pattern), though the
PR-automation workflows still carry longer inline `run:` blocks;
those are candidates to move, not findings. Reproduction commands
recorded in `docs/` and `docs/plans/` per the evidence-controls block
are records of what was run, not programs inside another file, and
are not in this family.

State the insertions and deletions you read (`git diff --shortstat <range>`
or `git apply --stat <patch>`, over the range or patch you were
given) before your findings.

Report findings as a bullet list. For each finding, state
the file, line, and whether it's blocking (must fix before
push) or advisory (can address later).

### 2b. Test review

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | medium |

**Brief for sub-agent:**

Review the diff (`git diff "${AUDIT_RANGE:-origin/develop...HEAD}"`; the
management session replaces this with the resolved range) for test
coverage:

- Does every new public function or significant code path
  have unit test coverage?
- Is all external access mocked or served from recorded
  fixtures, so the suite is deterministic and offline? Tests
  that hit live Repology / UDD / sources.debian.org are a
  finding.
- Do the tests include adversarial cases for the data the
  tool ingests: malformed version strings, missing epochs,
  empty or malformed `debian/patches/series`, patches with
  no DEP-3 header, truncated JSON, an unreachable source,
  and a source returning an unexpected schema?
- Is version-comparison logic tested against known-tricky
  pairs (epochs, `~rc`, `+dfsg`, native vs non-native)?
- Are there assertions that test implementation details
  rather than behaviour (fragile tests)?
- Are there new modules or functions with zero coverage that
  should have at least basic tests?

<!-- shared-block: functional-test-coverage v1 -->
Functional test coverage (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/functional-test-coverage.md`):

- The standard is "do we run the code to do the real thing, and
  does it work as intended". Every subcommand exposed on the command
  line, and every endpoint exposed by an API, should have a test
  that exercises it for real rather than against a mock of itself.
- For a change that adds or alters user-visible behaviour, the
  question to answer is which functional test would have failed
  before it and passes after. If there is none, that is the finding,
  and it is a finding about this change rather than a note for
  later.
- Unit tests are held to no coverage percentage, but a branch that
  is reachable from outside the process and has no test is worth
  naming. Error paths and argument validation are where this bites:
  they are the code most often written once and never run again.
- Mocking the system under test proves nothing. Mock the boundary --
  the network, the clock, the hypervisor -- and let the code being
  tested actually run.
- Where a gap is real but out of scope for the change in hand, say
  so plainly and record it, rather than silently widening the
  change or silently leaving it unsaid.
<!-- shared-block-end -->

**In this project:** the surfaces that owe a functional test
are the `divergulent` and `divergulent-classify` subcommands.
Exercising one for real means running it end to end against
recorded fixtures with the network boundary mocked -- not
mocking the classifier and asserting it was called.

<!-- shared-block: test-tooling-separation v1 -->
Test and tooling separation (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/test-tooling-separation.md`):

- For each test the change adds or moves, ask what it guards: does
  an operator or user run it, or does only this repository? Tests of
  our own scripts, CI workflows, functional suite helpers, lint
  configuration and documentation checks are of the second kind.
- In a Python package those live in a `tools/` directory beneath the
  package's `tests/`, so that a reader can tell which tests cover
  production code. One among the product tests is a finding.
- What a test guards decides it, not what it imports. A tooling test
  may import product code, and the `test-tooling-separation` audit
  cannot see that it is misplaced, so look for that case.
- Shipped templates, example configuration and deployment roles are
  product. So is a test holding product code and its documentation
  together.
- No product test imports from the tooling tests. A helper both need
  sits above the two.
- This does not apply to a repository whose product is its tooling,
  or to tests which sit outside a Python package.
<!-- shared-block-end -->

**In this project:** the product is the `divergulent` and
`divergulent-classify` commands, so the tooling tests are the
ones covering `tools/`, the workflows and lint configuration.
They live in `divergulent/tests/tools/`, currently
`test_generated_measure.py` covering `tools/generated-marking/`,
and the `test-tooling-separation` criterion is satisfied.
`divergulent/tests/test_documented_commands.py` holds product code
and its documentation together, so it stays with the product tests.

<!-- shared-block: evidence-controls v1 -->
Evidence discipline (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/evidence-controls.md`). This applies both to
the change under review and to the findings you report about it:

- A negative result asserted without a positive control is a
  finding. "Not found" and "the query never ran" are
  indistinguishable from the result alone, so a change that reports
  nothing found must also show something being found through the
  same code path. For a pattern-based check, show the pattern
  matching a line you know is present; a judgment review satisfies
  this by naming the files it read.
- A claim says what was compared, not what kind of check was run.
  "Matches HEAD plus the one staged file" is the claim; "verified
  against HEAD" implies more than was done, and the gap between the
  two is where overclaiming lives.
- Where a document asserts a count drawn from a file, the
  reconciliation is an explicit step and the command that did it is
  recorded. A figure and its evidence in separate files drift
  silently, and a reader cannot repeat a check nobody wrote down.
- A checksum proves the bytes are the ones stored. It cannot prove
  the right bytes were stored, so treat integrity and correctness
  as separate questions with separate evidence.
- Coordinating with other agents or sessions follows `docs/swarm.md`
  in shakenfist/development.
<!-- shared-block-end -->

**In this project:** the wave 1 and wave 2 sweeps are greps, and a
clean result from one is a negative result that owes a positive
control: show the pattern matching a line known to be present before
reporting the sweep clean. Corpus figures asserted in `docs/` (for
example `docs/status.md` and `docs/deterministic-rules.md`) are the
count-reconciliation case: record the command that reproduces each
figure from committed evidence.

State the insertions and deletions you read (`git diff --shortstat <range>`
or `git apply --stat <patch>`, over the range or patch you were
given) before your findings.

Report findings as a bullet list grouped by file.

### 2c. Documentation review

| Setting | Value |
|---------|-------|
| Model | sonnet |
| Effort | medium |

**Brief for sub-agent:**

Check that documentation matches the current code state.
Read the diff (`git diff "${AUDIT_RANGE:-origin/develop...HEAD}"`; the
management session replaces this with the resolved range) and verify:

<!-- shared-block: readme-discipline v2 -->
README discipline (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/readme-discipline.md`):

- New user-visible features are documented in `docs/` (and
  `ARCHITECTURE.md` / `AGENTS.md` where appropriate), not by
  adding bullets to `README.md`.
- `README.md` is a pitch: what the project is, who it is for,
  minimal installation instructions, a small number of usage
  examples, and curated absolute links into `docs/`. It only
  changes when the pitch, the install story, or the
  documentation links change.
- README growth is itself a finding: if the diff adds README
  content that belongs in `docs/`, flag it as blocking and
  move it.
- A short section near the end that says where to arrange
  paid support, commercial development or sponsorship is part
  of the pitch, not growth. Keep it to a few lines and link to
  the page that holds the details, rather than copying them.
<!-- shared-block-end -->

- CLI usage changes are reflected in `docs/usage.md`, and the
  README still briefly mentions any `.claude/skills/` if
  present.
<!-- shared-block: llm-doc-discipline v1 -->
AGENTS.md and ARCHITECTURE.md discipline (shared block; do not
edit -- the canonical copy lives in shakenfist/development at
`templates/shared-blocks/llm-doc-discipline.md`):

- `AGENTS.md` is a working guide: the conventions, invariants and
  gotchas an agent cannot infer by reading the code, plus curated
  links into `docs/`. It is loaded into every session, so every
  line costs context on every task.
- `ARCHITECTURE.md` is a map: the component inventory, how data
  moves between components, and why the shape is the way it is.
  A deep dive on one subsystem belongs in `docs/`, where humans
  benefit from it too.
- One canonical home per fact. If `docs/` covers it, link to it
  instead of restating it -- and the same rule applies between
  `AGENTS.md` and `ARCHITECTURE.md`.
- Neither file is a reference manual, a runbook, or a changelog.
  CLI flags, configuration keys, wire protocols, step-by-step
  procedures and plan history go to `docs/`.
- Growth in either file is itself a finding: if the diff adds
  content that belongs in `docs/`, flag it as blocking and move
  it.
<!-- shared-block-end -->

**In this project:** `ARCHITECTURE.md`'s inventory covers the
data-source adapters, the cache, the scoring model and the
client/server split; `AGENTS.md` carries the polite-API-usage
rules and the build commands. A change to the *shape* of the
first set, or to the *conventions* in the second, belongs
there. A change to how one adapter works belongs in `docs/`.

- `docs/` content is in sync — in particular any description
  of how each data source is queried, what the staleness and
  divergence axes mean, and how the score is computed.
- The reader-facing docs in `docs/` match the classifier
  (blocking — this is how the rules stay documented):
  - Any added, removed, re-ordered, or re-tuned deterministic
    rule — a change to `rules.py`'s `_CATEGORY_RULES` or its
    dangerous-construct pattern tables, `content.py`'s file
    typing, the `reviewability.py`/`reach.py` thresholds,
    `risk.py`'s provably-benign cull, or `cross_reference.py`'s
    settle guards — is reflected in
    `docs/deterministic-rules.md`: the rule tables, the
    precedence rationale, and (for a new rule) a short section
    saying what it matches and why it is safe to settle
    deterministically.
  - Any bump to a `*_VERSION` / `*_RULE_VERSION` /
    `*_PROMPT_VERSION` constant is reflected there too.
  - Pipeline changes (a new tier or axis, a reordering, a new
    `divergulent-classify` verb) are reflected in
    `docs/workflow.md`.
  - New reader-facing documentation lands in `docs/` (not the
    repository root) and is linked from `docs/index.md`.
- Plan files in `docs/plans/` are up to date — completed
  phases marked complete, deferred items listed, and the
  *Plan Status* table in `docs/plans/index.md` reflects
  reality, with its status cells drawn from the shared
  vocabulary in `PLAN-TEMPLATE.md`.

<!-- shared-block: diagram-discipline v1 -->
Diagram discipline (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/diagram-discipline.md`):

- A diagram of *structure or flow* -- components and the arrows
  between them, an ordered exchange of messages, a state machine
  -- is written as a fenced `mermaid` block, not drawn in ASCII.
  GitHub renders those natively and the mkdocs sites render them
  through `pymdownx.superfences`, so the same source is a picture
  in both places.
- Not every box of characters is a diagram. These stay as plain
  code fences, because mermaid cannot express them and would lose
  what they show: directory and file trees; memory maps, address
  space layouts and register or bit-field diagrams, where column
  alignment carries the meaning; wire-format and on-disk byte
  layouts; captured terminal output; and tables. The test is
  whether the picture is nodes and edges. Something that is a
  table with lines drawn on it is a table.
- Pick the diagram type that matches the claim: `flowchart` for
  components and data flow, `sequenceDiagram` for an ordered
  exchange between parties, `stateDiagram-v2` for a state
  machine, `erDiagram` for data relationships. A sequence drawn
  as a flowchart has thrown away the ordering it existed to show.
- A new ASCII box-and-arrow diagram in the diff is a finding.
  Converting one the diff already touches is in scope; converting
  every other diagram in the file is not, because a sweep is its
  own change and its own review.
<!-- shared-block-end -->

**In this project:** the one ASCII box-and-arrow diagram in
the tree is the "Data flow (today)" block in
`ARCHITECTURE.md`. It predates this rule, so it is in scope
only for a diff that already touches it. The numbered stage
list in `docs/workflow.md` is not a second one: it is three
space-aligned columns with no edges, which the rule above
calls a table, and mermaid-ifying it would destroy the
alignment that carries its meaning. It stays in a plain code
fence, as do the recorded fixture layouts and the sample CLI
output elsewhere in `docs/`. Only half the block's rendering
promise holds here: there is no `mkdocs.yml` in this tree and
nothing publishes a docs site, so `docs/` is read on GitHub and
mermaid is rendered by GitHub alone. That is still enough for
the rule to bind — it is noted so nobody goes looking for the
site.

<!-- shared-block: reading-guide-discipline v1 -->
Reading guide discipline (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/reading-guide-discipline.md`):

- Where the project carries a reading guide,
  `docs/reading-guide.md` is an order to read its code in and
  what to look at in each file: the invariants a file keeps,
  where a mistake would be subtle, and what to read beside it.
  The top-level `README.md` links it, so somebody who was never
  told finds it anyway. The `reading-guide` consistency
  criterion decides which projects need one; this is what review
  asks of it once it is there.
- A diff that adds, moves, splits or renames a file the guide
  names leaves the guide wrong, and a guide describing code that
  is not there is worse than none. Fixing it belongs in the same
  branch; leaving it is a finding.
- The guide names code by symbol rather than by line number, and
  states the conventions that hold everywhere once, at the
  front, rather than a file at a time.
- **If the guide has to explain something that makes no sense,
  the finding is in the code and not in the guide.** A seam that
  has to be apologised for, a flow the reader is walked around
  rather than through, a file whose contents can only be
  explained by how it came to be: write the explanation down,
  and then raise the refactor it is asking for. A reading guide
  is the cheapest structural review a project gets -- nothing
  else makes somebody state, in order and in prose, what each
  part of the system is for -- and a design that cannot survive
  being stated that way has already told you something.
- That refactor is a finding, not a blocker on the branch under
  review. Say how large it looks and where it should land --
  here, or as a plan of its own -- and leave the decision with
  the operator.
<!-- shared-block-end -->

**In this project:** there is no `docs/reading-guide.md` yet,
and the `reading-guide` consistency criterion says this
project is one that needs one. Until it exists the block's
first bullet is the only one that bites, and what it asks of a
branch is nothing. Once it exists, a diff that moves or
renames a file it names has to fix it here.

<!-- shared-block: plan-phase-references v1 -->
Plan phase references (shared block; do not edit -- the canonical
copy lives in shakenfist/development at
`templates/shared-blocks/plan-phase-references.md`):

- Documentation outside plans directories describes the current
  state of the software, not the history of how it was built. Do
  not write "implemented in phase 5" or "since phase 3 of the
  two-tier CI plan": a reader wants to know whether a feature
  exists, not which phase of which plan delivered it.
- If a documented behaviour is implemented, describe it plainly.
  If it is planned but not yet implemented, link to the master
  plan in `docs/plans/` instead of citing a phase number.
- Reserve the word "phase" for plan documents. A procedural
  document describing a live multi-stage process (a release
  runbook, say) should call its stages "steps" or "stages", so
  that a phase reference in `docs/` is always a plan smell.
- The consistency audit greps `README.md` and `docs/` (excluding
  plans directories) for "phase <number>". Append
  `<!-- audit-ok: phase-reference -->` to a line only when the
  reference is genuinely not about an implementation plan.
<!-- shared-block-end -->

<!-- shared-block: plan-references-in-code v2 -->
Plan references in code (shared block; do not edit -- the
canonical copy lives in shakenfist/development at
`templates/shared-blocks/plan-references-in-code.md`):

- Code, comments, docstrings, test names, fixture descriptions and
  configuration describe the software as it is now. Which plan,
  phase, step or decision produced a line is history, and the plan
  and the commit log already keep it. Do not write "added in phase
  5", "per decision 3", "pending step 5f" or "the phase-4 leaks
  pass": a reader of the code has not read the plan, and the
  number tells them nothing.
- A bare plan label is the same defect as the spelled-out citation:
  `D13`, `P7` (where a phase plan renumbers its decisions to avoid
  colliding with its master plan's), `F5` and `N1` (a survey's
  findings and its census). The citing file usually does not name its
  plan on the same line, so the pointer does not resolve even with
  every plan still in the tree. Retirement erases the referent
  silently: plan retirement rewrites `PLAN-*.md` pointers because
  they are machine-visible, but nothing machine-visible points at a
  bare `D5`.
- Where a comment cites a plan to explain why the code is the way
  it is, the explanation belongs in the comment. Write the reason
  -- the constraint, the measurement, the failure it prevents --
  and drop the citation. A pointer standing in for the reasoning
  costs every reader a detour, and rots when the plan is archived
  or renumbered.
- A plan link is acceptable only for work that is not built yet: a
  deliberate gap or refusal whose lifting is planned, where
  "deferred; see `PLAN-foo.md`" tells the reader the gap is known.
  The link comes out when the work lands. Prefer an issue link
  where one exists, and write a plan in another repository as an
  absolute URL; the `plan-source-references` audit checks that
  these links resolve.
- Plan documents and commit messages may cite phases and decisions
  freely; recording that history is their job.
- "Phase" in its ordinary sense -- a two-phase commit, a compiler's
  link phase -- is not a plan reference.
- A plan reference a diff adds to code is a finding to fix before
  pushing. References on lines the diff does not touch are backlog,
  not findings against the change.
<!-- shared-block-end -->

- If a new data source was added, the docs state its
  trust level (authoritative vs heuristic vs editable) and
  any rate-limit / terms-of-use obligations.

State the insertions and deletions you read (`git diff --shortstat <range>`
or `git apply --stat <patch>`, over the range or patch you were
given) before your findings.

Report findings as a bullet list. "No documentation gaps
found" is a valid answer.

### 2d. Security and trust review

| Setting | Value |
|---------|-------|
| Model | opus |
| Effort | high |

**Brief for sub-agent:**

Security review of the diff
(`git diff "${AUDIT_RANGE:-origin/develop...HEAD}"`; the management session
replaces this with the resolved range). This requires careful
judgment — read the actual code, not just the diff summary.
Divergulent is a supply-chain *visibility*
tool, so both classic vulnerabilities and trust/integrity
failures matter.

Check for:

- **Untrusted-input parsing:** The tool consumes remote data
  it did not author — JSON from Repology/UDD, patch files and
  `series` files from sources.debian.org, version strings,
  `debian/watch` contents. Is all of it parsed defensively?
  Any `eval`/`exec`, `pickle.load`, or `yaml.load` without
  `SafeLoader` is a finding. Could a malicious/malformed
  response crash the client or the server, or cause
  unbounded memory growth (e.g. a huge patch or version
  list)?
- **Command / shell safety:** Calls to `dpkg-query`, `dpkg`,
  or other local tools must pass arguments as a list, never
  via a shell string with interpolated package names. Any
  `shell=True` with a non-constant command is a finding.
- **SSRF and URL handling:** If any code follows URLs derived
  from package metadata (upstream repos, `debian/watch`
  targets) or accepts a server endpoint from config, is it
  constrained? Could it be coerced into fetching internal /
  link-local addresses or arbitrary schemes (`file://`)?
- **Privacy of the package inventory:** The installed-package
  list is sensitive (it fingerprints the host). Is it ever
  transmitted off-box? If so, is that path opt-in,
  documented, and minimised (e.g. hashed, or only the
  packages being queried)? Silent telemetry is a finding.
- **Cache integrity:** Is the on-disk cache written/read
  safely (no path traversal from a source-derived key, no
  TOCTOU, sane permissions)? Could a poisoned cache entry
  cause the tool to under-report divergence?
- **Trust misrepresentation (project-specific):** Does the
  output ever present an *editable* source (Wikidata) or a
  *heuristic* match (Repology name-matching) as authoritative
  fact? A security tool that confidently says "you're fine"
  on weak evidence is itself a hazard. Mislabelled
  confidence is a finding here.
- **Tool supply chain:** Do new third-party dependencies
  pull their weight, come from a reputable source, and pin
  versions? (Ironic, but a divergence-auditing tool that is
  itself an unaudited dependency sprawl undermines its own
  thesis.)

<!-- shared-block: path-traversal-review v1 -->
Path construction from outside data (shared block; do not edit --
the canonical copy lives in shakenfist/development at
`templates/shared-blocks/path-traversal-review.md`):

- Treat as a candidate any filesystem path built from a value the
  process did not choose: a request parameter, an image name, tag or
  digest, a layer path, an archive member name, a filename out of a
  configuration file or a database row.
- The question is not whether the value looks dangerous but whether
  the resulting path is *proved* to stay inside its intended base
  directory. Resolve the joined path with `os.path.realpath()` and
  verify it still starts with the base; a check on the untrusted
  component alone is defeated by symlinks and by encodings the
  check did not anticipate.
- Prefer a helper that cannot be forgotten at a call site --
  `safe_path_join()` in occystrap, or the framework's own
  (`send_from_directory` in Flask) -- over an inline guard repeated
  at each join.
- Archive extraction is the case most often missed: a member name
  inside a tarball or zip is attacker-controlled in exactly the same
  way as a request parameter.
- Where a bare join is correct because every component is
  process-chosen, say so in a comment rather than leaving the
  reader to re-derive it.
<!-- shared-block-end -->

**In this project:** two joins that look like candidates are
not, and saying so here is meant to stop each auditor
re-deriving them. `divergulent/cache.py` sha256-hashes every
key to form the filename, so a source-derived key never
reaches the path at all. `divergulent/sources/apt_patches.py`
resolves each `debian/patches` `series` entry through
`tar.getmember()` and reads it with `tar.extractfile()`, so no
archive member name is ever joined onto a filesystem path —
the extraction case the block calls the one most often missed
does not arise. The join that looks live is `load_export()` in
`divergulent/classify/export.py`, which opens shard filenames
out of a `manifest.json` it did not write. It is safe today:
`_table_of()` raises for any stem that is not a known table
name, so `../../etc/passwd.jsonl` never reaches the `open()`.
That is an incidental guard in a naming helper rather than a
path check, so re-read it whenever either function changes.
(`write_export()`'s removal loop is not the same case: it is
driven by `os.listdir()` of the destination, not by the
manifest.) `bundle.stored_path()` builds
`cache-<release>.json.gz` by interpolation, which does not
constrain the result to `cache_dir` — but `release` is either
the invoking user's own `--release` or the root-owned
`/etc/os-release`, so an escaping codename crosses no trust
boundary. Re-read that one if the release ever starts arriving
from a bundle or off the network.

**The `header-sanitization` marker:** the fleet consistency
audit checks that every `http.server` request handler subclass
also inherits occystrap's `SafeHeaderMixin`, listed *first* in
the bases, so that CR and LF are stripped from header values
before `send_header()` sees them (CWE-113,
`py/http-response-splitting`). A subclass that genuinely does
not need it — a test fixture serving only literal headers —
instead carries `# audit-ok: header-sanitization -- <reason>`
on the `class` statement or on the line immediately above it.
The marker is read per class, from a view of the file in which
string literals are blanked and comments survive, so it has to
be a real comment and it has to be the last line of any
comment block above the class; reflowing that block silently
un-suppresses the check. `divergulent/tests/test_fetch.py`
carries the project's only two. The one production HTTP surface
here is the Flask review UI in
`divergulent/classify/review_web.py`, and it is outside this
family in both directions: `SafeHeaderMixin` is an
`http.server` mixin and does not apply to a WSGI app, and
Werkzeug rejects CR and LF in header values itself. So a marker
on production code would still be a finding rather than a
suppression — a real `http.server` here would want the mixin,
and therefore the occystrap dependency this project has so far
had no reason to take.

State the insertions and deletions you read (`git diff --shortstat <range>`
or `git apply --stat <patch>`, over the range or patch you were
given) before your findings.

Report findings with severity (critical / high / medium /
low / informational). For each finding, state the file,
line, the vulnerability or trust-failure class, and a
recommended fix.

## Management session checklist

After all agents complete, the management session should:

- [ ] Wave 1 passed (range resolves to a non-empty diff,
      pre-commit, tests incl. offline, style and hygiene greps
      clean).
- [ ] Every spawned reviewer was given a concrete range (or patch file)
      rather than the literal `${AUDIT_RANGE:-...}` text, and its reported insertions and deletions
      match `git diff --shortstat` over that range.
- [ ] Wave 2 findings reviewed.
- [ ] Any blocking findings from 2a/2b/2c have been fixed
      and re-verified.
- [ ] Any security/trust findings from 2d have been assessed
      — critical and high must be fixed before push.
- [ ] The commit history is clean (no fixup commits that
      should be squashed, no accidental files, no WIP
      messages).
- [ ] The branch is up to date with the target branch
      (rebase if needed).
- [ ] Ready to push.
