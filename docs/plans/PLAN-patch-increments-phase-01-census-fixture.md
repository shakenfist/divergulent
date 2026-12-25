# Phase 1 — Census write-up & ground-truth fixture

Master plan: [PLAN-patch-increments.md](PLAN-patch-increments.md).

**Planning effort:** high. Not because the code is hard — most of this phase is
a findings document and one fixture — but because two judgement calls in it are
cheap to get wrong and expensive to undo: how a confirmed-malicious fixture is
labelled in a pipeline whose vocabulary has no such label, and whether a
June-2026 corpus is an acceptable basis for a published population count.

## Scope

**In:**

1. A findings document publishing the measured census: 116 collapsed-blob
   packages, 38 multi-patch blob-carriers, with the full package list.
2. A re-runnable measurement script under `tools/`, with its result committed as
   evidence, following the house pattern.
3. The anacron 2.3-46 carried patch as the first file-based, real-world patch
   fixture in the test suite, with provenance recorded.
4. Tests asserting what the pipeline *currently* does with that patch —
   including, truthfully, that `scan_dangerous_constructs` returns zero flags.

**Out:**

- Any change to how packages are scored. The opacity signal is phase 2; this
  phase only measures and records.
- Any fetching. The census is answerable offline and this phase adds no network
  code, no `snapshot.debian.org` entry, nothing.
- Refreshing the corpus to the current bundle. See decision 3.
- Introducing a `malicious` category. See decision 2.
- The 38 multi-patch blob-carriers as a *treated* population — they are counted
  and listed here, and phase 2 decides whether the signal covers them.

## What the survey found

A read-only survey verified every factual claim in the master plan's phase-1
scope against the tree. Findings, with references:

**The census needs no new fetching, and is already answered.**
`divergulent/classify/corpus.py:241-243` records `patch_name` per
`(source_package, version)` into `patches.jsonl`; the names come from the real
`debian/patches/series` read out of the `.debian.tar.*` by
`divergulent/sources/apt_patches.py:251-272`. The work-list is every
`state == 'patched'` package in the divergence bundle
(`divergulent/classify/corpus.py:302-308`), so it is archive-wide by
construction. `divergulent/classify/measure.py:356-367` copies `patch_name` into
a queryable sqlite index. A populated corpus exists at
`shakenfist/divergulent-reviews/corpus/` — 18,821 packages, 61,574 patch rows.
**The answer is 116, reproduced independently from `patches.jsonl` and from
`fingerprints.sqlite`.**

**The published bundle cannot answer it.** A bundle entry is exactly
`{version, format, total, state}` (`divergulent/bundle.py:35-77`, constructed at
`divergulent/cli.py:719-726`) — no patch names.
`DebianPatchesSource.summary()` receives the names array and discards it
(`divergulent/sources/debian_patches.py:165-194`). The master plan's
"Prerequisites" called the bundle the census input; that was wrong about which
artefact does the work, and the corpus is the answer. The bundle is still the
right cross-check for a package's *current* state.

**There is no file-based patch fixture anywhere in the repository.**
`divergulent/tests/fixtures/` holds exactly three files, none a patch body:
`dpkg-query-sample.txt`, `repology-project-sample.json`,
`sources-index-sample.txt`. Every patch body in the suite is an inline Python
string (e.g. `divergulent/tests/test_dep3.py:7`). There is no index, no naming
scheme, and **no notion of a labelled fixture** carrying an expected
classification as data. This phase establishes that convention.

**`malicious` is not a category.** The enum is
`('packaging', 'documentation', 'bugfix', 'security', 'feature', 'unknown')`
(`divergulent/classify/triage.py:84`), plus `test` for the human tier
(`divergulent/classify/review.py:1347-1348`). A live-ledger query over 60k+ real
decisions returns no `malicious`, ever. Further,
`divergulent/tests/test_review_web.py:1026,1043` exists specifically to assert
the word never reaches user-visible output. So the master plan's phrase "the
corpus's first confirmed-malicious fixture" is true of the *patch* and false of
any *label* — see decision 2.

**The measurement convention is well established and directly copyable.**
`tools/generated-marking/measure.py` (648 lines) + `README.md`, run as
`PYTHONPATH=. python3 tools/generated-marking/measure.py <corpus> --output ...`,
with results committed as evidence (`results-full-corpus.json`, 2,825 lines) and
cited by a findings doc. Offline-tested by
`divergulent/tests/tools/test_generated_measure.py`, which builds a tiny fixture
corpus in a tempdir and loads the script via `importlib` — no subprocess, no
real corpus, and the real-corpus run is done by hand. `AGENTS.md:246` states the
scripts-in-`tools/` rule. `corpus` and `measure` are deliberately *not*
`divergulent-classify` verbs (`divergulent/classify/cli.py:27-42`), so a one-off
census belongs in `tools/`, not the dispatcher.

**Already true, needing no work:** the four grounding numbers in the master plan
reproduce exactly against the shipped modules (`content.profile`,
`reviewability.level_for`, `rules.scan_dangerous_constructs`,
`fingerprint.fingerprint`); the corpus already holds a pre-incident anacron blob
(`('anacron','2.3-43')`, fingerprint `6d9a2933…`) whose live ledger state is
`category=unknown, decided_by=substantive, confidence=low` plus one
`reviewability/large` observation — the pipeline already carries an anacron blob
and has nothing to say about it, which is the master plan's point demonstrated;
and `divergulent/dep3.py:62` already treats `debian-changes` as Debian-authored,
with no notion that it is opaque.

**Corrections made at source**, in the master plan and `docs/plans/index.md`, as
part of this phase's planning commit: the ~200 estimate replaced by the measured
116/38; the claim that `security` is unguessable (it is settled by the CVE
cross-reference, `docs/deterministic-rules.md:36-38`); the "per-host interval
table" (there is none — two dict literals at `divergulent/cli.py:70` and
`:785-786`, and an unlisted host already gets 1 req/s from
`divergulent/http.py:37`); and the citation of `PLAN-maintenance-health.md`,
which is not in this tree. A later step should not redo these.

## Decisions

1. **The census is published from the existing June-2026 corpus, not from a
   refreshed one.** A refresh is a full crawl of 18,854 packages. The question
   this phase answers is a population-shape question — is this 100 packages or
   10,000 — and a six-month-old archive answers it fine. The findings doc states
   the corpus date prominently and cross-checks the specific packages that
   matter against the current bundle. *Reviewer most likely to disagree here;
   see Risks.*

2. **The fixture is labelled by provenance, not by category.** It records that
   the patch is from anacron 2.3-46, that it is CVE-2026-159651, and that the
   backdoor is confirmed by Google Security and by Debian's own revert. It does
   **not** introduce a `malicious` category, and the tests assert the pipeline's
   honest current output: `unknown`, band `large`, **zero** dangerous-construct
   flags. Introducing a label the pipeline cannot earn would be the project's
   own cry-wolf failure in miniature, and it would break
   `test_review_web.py:1043` on purpose. The value of this fixture is that it
   proves what the pipeline misses; a label would obscure exactly that.

3. **The fixture is the carried patch, not the upstream commit.** The capture
   holds both. The carried patch (`debian/patches/debian-changes` at 2.3-46) is
   what divergulent actually sees, so it is what the suite must reason about.

4. **The fixture ships as a file, establishing the convention.** A 99,610-byte
   patch cannot be an inline string. Layout:
   `divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch`, with
   a sibling `anacron-2.3-46-debian-changes.provenance.json` recording source
   URL, CVE, SHA-256, capture commit and the expected-outcome fields. Loading
   follows the existing idiom. Note `pyproject.toml:79-81` excludes
   `divergulent.tests*` from the wheel, so the fixture ships in git and the sdist
   but never in the wheel — correct for a test fixture. (Superseded for the sdist:
   `MANIFEST.in` prunes the fixture directory, and the anacron test skips when it is absent.)

5. **The census script reports both populations separately** — `single-blob` and
   `contains-blob` — so phase 2 can choose without re-running it.

6. **Zero network code in this phase.** Stated as a decision because the master
   plan's Prerequisites discuss a snapshot interval, and a well-meaning
   implementer could add it here. It belongs in phase 3.

## Step plan

| Step | Effort | Model | Isolation | Brief for sub-agent |
|------|--------|-------|-----------|---------------------|
| 1a | medium | sonnet | none | Write `tools/blob-shape/measure.py` + `README.md`, mirroring `tools/generated-marking/measure.py` in shape (argparse over a corpus directory, `--output` JSON, `--limit`). It reads `patches.jsonl` from the corpus dir, groups `patch_name` by `source_package`, and emits two lists: `single_blob` (exactly one patch, name starts `debian-changes`) and `contains_blob` (>1 patch, any name starts `debian-changes`), plus counts and the corpus's own build date from `packages.jsonl` mtime. No network, no sqlite requirement — jsonl only, so it runs against a corpus without a built index. House style: single quotes, 120 cols, double-quoted docstrings. |
| 1b | medium | sonnet | none | Add `divergulent/tests/tools/test_blob_shape_measure.py`, mirroring `divergulent/tests/tools/test_generated_measure.py` exactly: build a tiny fixture corpus (a handful of `patches.jsonl` rows covering single-blob, contains-blob, single-genuine-patch and multi-genuine-patch cases) in a tempdir, load `measure.py` via `importlib`, assert the two lists. Fully offline, no subprocess. |
| 1c | low | haiku | none | Run the script against `<data-root>/divergulent-reviews/corpus` and commit the output as `tools/blob-shape/results-trixie-corpus.json`. Do not hand-edit the result. Report the two counts; they must be 116 and 38. |
| 1d | medium | sonnet | none | Add the fixture: copy `debian-changes` for anacron 2.3-46 from the capture at `<divergulent-incidents checkout>/incidents/2026-12-anacron-backdoor/snapshot/unpacked/2.3-46/debian/patches/debian-changes` to `divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch`, and write the sibling `.provenance.json` per decision 4. Record SHA-256 of the patch file and capture commit `bf95562`. Do not alter the patch body in any way — not whitespace, not line endings; the fingerprint depends on it. |
| 1e | high | opus | none | Add `divergulent/tests/test_anacron_fixture.py` asserting the pipeline's current behaviour on that fixture: `content.profile` gives added=2287 / removed=301; `reviewability.classify` gives `large`; `rules.scan_dangerous_constructs` returns **zero** flags; `injection.scan_injection` returns zero; `fingerprint.fingerprint` gives `(1, '32ba33f0da9de0f49f7a0f18ed77df10cd6870732ba28e73e8c914d44ca6dc45')`. The test's docstring must say plainly that the zero-flag assertions are recording a *known miss on real malicious code*, not desired behaviour, and must not use the word `malicious` in any string that could reach user-visible output (see `test_review_web.py:1043`). High effort because the framing of this test is the point of the phase. |
| 1f | high | opus | none | Write `docs/plans/PLAN-patch-increments-phase-01-findings.md` in the house style of `PLAN-prompt-injection-screening-phase-03-findings.md`: corpus size and date, module used, the two populations with the full 116-package list, the maintainer intersection result (anacron only, of 28 packages), what the numbers mean for the plan's scope, and an explicit "what shipped" section. State the June-corpus caveat prominently per decision 1. |
| 1g | medium | sonnet | none | Update `docs/` for the measured facts: a short section in the appropriate existing page on why staleness alone is not a safety signal, using anacron as the worked example (Repology calls 2.3 `newest` in all 42 repositories, on the day it shipped a root backdoor). Do not touch `AGENTS.md` or `ARCHITECTURE.md` — no convention and no system shape changed in this phase. |

Each step is its own commit.

## Risks and mitigations

| Risk | Mitigation |
|---|---|
| **The June corpus misstates the population** (decision 1). The current bundle has 7,592 single-patch packages against the corpus's 7,876, so the snapshots are not interchangeable. | The findings doc states the date and the discrepancy explicitly, and phase 2's predicate runs against live data rather than the frozen count. The count is used to size the work, never as a published archive statistic. Reviewer check: the findings doc says "as of 2026-06-21" next to every count. |
| **The fixture's patch body gets normalised in transit** (line endings, trailing whitespace, an editor's final newline), silently changing the fingerprint and making step 1e's assertion a lie about a different file. | Step 1d records the SHA-256 and step 1e asserts the fingerprint, so any mutation fails the suite rather than passing quietly. Verify with `sha256sum` against the capture's `MANIFEST.sha256` before committing. |
| **A future reader mistakes the zero-flag assertions for desired behaviour** and "fixes" the test when the scan is improved. | The test docstring states it is recording a known miss, and the findings doc explains why widening the pattern table would not have caught it. If the scan is ever improved to catch this, the test *should* fail — that is the signal, and the docstring says so. |
| **Scope creep into phase 2.** The opacity signal is one predicate away and will be tempting. | Decision 6 and the Scope section both forbid it. Review check: the diff touches no scoring code, and `divergulent/score.py` is unmodified. |
| **The 2.3-46 patch contains working malicious code** and is being added to a public repository. | It is a 99KB text diff, inert, already public in Debian's own archive and on salsa, and is the subject of a published CVE. It is not a binary and nothing executes it. Worth stating in the provenance file so nobody is surprised to find it. |

## Definition of done

Falsifiable items only:

- [ ] `tools/blob-shape/measure.py` exists and runs offline against a corpus
      directory with no network access.
- [ ] `tools/blob-shape/results-trixie-corpus.json` is committed and reports
      `single_blob` = 116 and `contains_blob` = 38.
- [ ] `divergulent/tests/tools/test_blob_shape_measure.py` passes with no network, and
      fails if the predicate is changed to match any single patch.
- [ ] `divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch`
      has SHA-256 equal to the value recorded in its `.provenance.json`, and that
      value matches the capture's `MANIFEST.sha256`.
- [ ] `test_anacron_fixture.py` asserts fingerprint
      `32ba33f0da9de0f49f7a0f18ed77df10cd6870732ba28e73e8c914d44ca6dc45` and
      **zero** dangerous-construct flags, and its docstring says that is a known
      miss rather than desired behaviour.
- [ ] No string in any added test that could reach user-visible output contains
      the word `malicious`; `test_review_web.py` still passes unmodified.
- [ ] `git diff --stat` shows no change to `divergulent/score.py`,
      `divergulent/sources/`, or `divergulent/http.py`.
- [ ] The findings doc states the corpus build date next to every count.
- [ ] `pre-commit run --all-files` passes.
- [ ] `AGENTS.md` and `ARCHITECTURE.md` are unmodified.

Runnable check for the fixture integrity, to be included in the findings doc:

```sh
sha256sum divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.patch
python3 -c "import json;print(json.load(open('divergulent/tests/fixtures/patches/anacron-2.3-46-debian-changes.provenance.json'))['sha256'])"
```

## Execution notes

Implemented 2026-12-25 (AEDT).

Back brief answered before any step ran. The fixture carries its
provenance in a sibling JSON file, as decision 4 proposed, rather than in
a shared index or in the test module: it keeps the patch byte-exact,
which the fingerprint assertion depends on, and avoids a single index
file that every future fixture would have to edit. This session was also
authorised to push the branch and open the pull request at the end of
the phase.

Step 1c ran in the management session rather than as a sub-agent. It is
one deterministic command whose output is verified here anyway, so a
delegation would have added a round trip and a trust boundary without
adding judgement. Recorded because the step table assigned it a model,
not because the result differs: the counts are the 116 and 38 the row
required, and a second run produced a byte-identical file.

Step 1a's report was accurate in every particular, but review found that
`total_packages` carried the length of the walk rather than the size of
the corpus, so a `--limit` smoke run printed its own limit under a field
named for the archive. Corpus size and examined count are now separate
fields and step 1b tests the distinction. The fix is recorded here
because the figure would otherwise have reached the findings document in
step 1f as a measurement of Debian.

### Close-out, 2026-12-26 (AEDT)

Recorded while planning phase 2, after the phase-1 completion check re-ran
this plan's definition of done against the merged tree. The deliverables
are on `develop` and work: the measurement re-run is byte-identical to the
committed results JSON (116 and 38), the fixture's SHA-256 matches the
capture manifest, and a loosened blob predicate fails five tests. Three
items did not close cleanly.

**The `AGENTS.md` criterion was breached, and the breach is waived rather
than reverted.** This plan's definition of done froze `AGENTS.md`, and
review commit `e773423` then added three lines to it recording where large
patch bodies and their sibling provenance files live. That is a genuine
convention an agent cannot infer from the code, so it is the right content
for that file under the project's documentation policy; what was wrong was
leaving a done-criterion standing that the phase had deliberately
contradicted. The criterion should have been amended in the same commit.
Phase 2's definition of done therefore names which files are *expected* to
change rather than freezing a list.

**Decision 2's category assertion was not implemented, and is declined.**
Decision 2 says the suite asserts the pipeline's output as `unknown`,
band `large`, zero flags. The suite asserts the band, the content profile,
the fingerprint and the zero flags, but never a category. A category is
assigned by the human and model tiers rather than deterministically, so an
assertion here would be testing the absence of a recorded verdict, not the
pipeline's reading of the patch. The honest statement is the one the tests
already make; decision 2 overstated it.

**The final automated review on pull request #174 arrived nine minutes
after the last commit and the pull request merged without it being
dispositioned.** Its remaining items are carried into the master plan's
*Future work* rather than dropped: the `record.py` header/diff split
duplicated instead of shared, `measure.py` surfacing a `ValueError` as a
traceback, the sdist prune that keeps the backdoor body unpublished being
untested, and the "1.5% of 7,876" figure not being reproducible from
committed evidence. The review's privacy item was acted on immediately and
separately: two third-party contributors' email addresses were redacted
from the public master plan.

## Back brief

Before executing any step, back brief the operator on your understanding of this
phase and how the work aligns with it.

**Gate before step 1d.** Adding the first file-based fixture sets a convention
every later patch fixture will copy, and the layout in decision 4 is cheap to
propose and annoying to migrate. Agree the layout — directory, naming, and
whether provenance is a sibling JSON or a header comment in the patch file —
before any file is written.
