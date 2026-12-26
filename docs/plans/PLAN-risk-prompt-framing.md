# Validating the security-risk gate, and whether positive assertion beats passive framing

## Why

The security-risk gate (`divergulent/classify/risk.py`) is the cheapest and
widest LLM pass in the system: it scores every carried patch's security risk on
`none < low < elevated < high` and reorders the queue so triage and a human
reader reach the scariest patches first. Its two settings — which model, and
where the review cut falls — rest on a bake-off of about ten patches whose
positive labels were *the LLM's own `security` verdicts*. That circularity is
recorded, not hidden, in
[issue #90](https://github.com/shakenfist/divergulent/issues/90) and in the
retired phase-4 risk-gate plan.

Two things make firming that up worth real effort rather than a footnote.

**The decision governs money.** At the measured rates the full-corpus pass is
roughly $1.0–1.2k one-time on Opus against roughly $245 on Sonnet. Recall is the
metric a security gate cannot trade away, which is why Opus is the default today
— but "why" is currently a ten-patch sample, so the four-figure difference is
being spent on a number nobody has checked.

**The same labelled set answers three open questions at once.** Once a
hand-checked set exists, measuring a second *prompt framing* against it costs
one more run rather than one more project. That is what
[issue #177](https://github.com/shakenfist/divergulent/issues/177) asks: a
commenter on [Hacker News](https://news.ycombinator.com/item?id=51041924)
asserts that positively asserting a patch *contains* a vulnerability and asking
the model to find it outperforms asking for a review in the passive voice. The
gate's v2 rubric is exactly the passive form of that question, so the comparison
is a prompt arm, not a new subsystem. The context question
([#178](https://github.com/shakenfist/divergulent/issues/178)) and the
cross-reference verdict split
([#89](https://github.com/shakenfist/divergulent/issues/89)) want the same set.

So: build the label set once, then run arms against it.

## Grounding evidence

**The project has already run a framing experiment, and it is the reason to be
careful.** `risk.py`'s v1 rubric keyed on *surface* — "touches a sensitive area
→ elevated, generously", plus "round up when unsure". On a representative
sample that framing did two bad things at once: it piled model uncertainty onto
`elevated` *and* still missed real `security` patches (8/10 recall, two scored
`low`). The v2 recalibration keyed on what the change *does* to the code,
restoring recall to 10/10 at `≥elevated` and pulling `high` back from 8 to 4 on
the same slice. The history is in the `risk_system_prompt` docstring
(`divergulent/classify/risk.py:115`), and it is the strongest available prior
about what positive assertion will do: lean on the model to find something and
it finds something.

**The live distribution, which is the false-alarm denominator.** Live in
`corpus/ledger.sqlite` at 2026-12-26 10:30, the ledger holds 19,973 Opus gate
observations plus 1,673 deterministic culls and 2 injection skips:

| level | count | share of scored |
|-------|------:|----------------:|
| `none` | 4,789 | 24.0% |
| `low` | 13,223 | 66.2% |
| `elevated` | 1,861 | 9.3% |
| `high` | 100 | 0.5% |

So the current `≥elevated` rate is 9.82%. An arm that doubles it adds about
1,900 human reviews to a queue nobody is paid to read; an arm that halves it may
be hiding a real one. Both directions have to be measured against labels, which
is the whole point.

**These counts are dated, not fixed.** A gate run is still adding rows: an
earlier draft of this plan quoted 19,796 from the JSONL export written at 08:52
the same morning, and the live database had moved by 177 rows by 10:30. Only 11
`security-risk` rows have ever been superseded, so supersession is not the
cause — the run simply continues. Any phase that needs these figures re-derives
them from the live database and records the pin (see phase 1's decision 9), and
the share is the durable number rather than the count.

**The base rate of the thing #177 asks about is approximately zero.** The gate's
`high` level is "plausibly introduces or worsens a vulnerability". The only
confirmed-malicious specimen available is the anacron carried patch
(CVE-2026-159651), landed by patch-increments phase 1 as a **repository test
fixture** at `divergulent/tests/fixtures/patches/` — it is not a member of the
60,642-fingerprint corpus, carries no ledger row, and has to be read from the
checkout. So the corpus's confirmed malicious base rate is not low, it is zero.
A prompt that asserts a vulnerability is present will therefore be measured
almost entirely in false alarms — which is a real result, not a failed
experiment, and is why precision is a first-class metric here rather than an
afterthought. Phase 1's decision 3 draws the consequence: the `≥elevated` cut is
measurable and the `high` cut is not.

## Design decisions

### The experiment never runs through the live ledger

`RISK_PROMPT_VERSION` is part of the observation's rule identity
(`risk.py:44`, `observed_by='risk-gate:<model>'` / `rule_version`), and the
ledger supersedes on that identity by design. Running an experimental rubric
through `divergulent-classify risk` would therefore supersede 19,796 live
scores with a framing nobody has validated yet, and the re-score to undo it
would cost what the original run cost.

The rig is a standalone `tools/risk-framing/` measurement prototype that calls
`risk.score`-shaped code with its own prompts and writes its own results JSON —
the pattern `tools/blob-shape/` and `tools/generated-marking/` follow, each with
a `measure.py`, a README and its results JSON committed, and
`tools/injection-screening/` follows loosely (two scripts, no `measure.py`, its
results recorded in prose instead). Two of the three carry unit tests under
`divergulent/tests/tools/`, loaded by path because `tools/` is not importable;
this plan's rig carries them too. Only a *promoted* winner bumps
`RISK_PROMPT_VERSION` and supersedes, in its own phase, with the numbers already
recorded.

There is a second reason the labels stay out, which phase 1's survey established:
**a risk level has no human shape in the ledger at all.** The `human` tier exists
and outranks every LLM tier (`classify/verdict.py:83-84`), but the only recording
path writes a *category* decision, requires a pending review-queue row, and signs
each verdict through an interactive Sigstore flow. Bending hand-checked risk
labels into that vocabulary would both ask the wrong question and silently
rewrite production verdicts for every patch labelled.

### The label set is hand-checked, and sampled independently of the gate

The defect in the first bake-off was not its size, it was that the gate helped
choose its own exam. The set must not be drawn from `≥elevated` and called
ground truth.

- **Positives** come from outside the gate: CVE references confirmed against the
  pinned Security Tracker snapshot (`classify/cross_reference.py`, the
  `confirmed` outcome), the DEP-3 `Bug-Debian` confirmations alongside them, the
  anacron fixture, and hand adjudication of a blind sample. The pool is large —
  835 `cve-confirmed` and 4,973 `bug-confirmed` fingerprints, live — so
  availability is not the constraint. **Polarity is**: a confirmed CVE marks a
  patch that *fixes* a vulnerability, while the gate's `high` level is for one
  that *introduces* one. Phase 1 splits the label into two axes for exactly this
  reason.
- **Negatives** are sampled across the whole scored population *and* the
  deterministic cull, not only from the strata the gate called quiet.
- Every included patch carries why it is in the set, so a later reader can see
  which labels are external evidence and which are one person's reading.

Where the frame cannot avoid the gate entirely, the plan says so in the findings
rather than quietly inheriting the old circularity.

### Two different questions, kept apart

The LLM tier asks *what this patch does* — `security` there means "plausibly
**addresses** a vulnerability" (`classify/triage.py:256`). The gate asks whether
the change **introduces or weakens** one. #177's trick belongs to the second
question only; asserting "this patch is a security fix, find how" would just be
a category prior on the first. `triage.py`'s rubric is out of scope for this
plan, and no phase may edit it.

### Every arm is scored on precision as well as recall

Each arm reports a full confusion matrix at each candidate cut (`≥elevated` and
`≥high`), not a headline recall. The expected failure mode of positive
assertion is a precision collapse, and v1's `elevated` pile-up is the precedent
that it can happen while recall also falls. A result of "positive assertion
finds more and is wrong more" is a publishable answer to #177 and closes it.

### The arms see identical inputs

Same fingerprints, same order, same seed; the 40,000-char cap
(`RISK_MAX_DIFF_CHARS`), the generated-content residue projection and the
injection skip all behave identically across arms, so the only variable is the
system prompt. Adjudication of the label set happens *before* any arm runs, and
the adjudicator does not see arm output.

### Spend is ceilinged per phase, in writing

Every phase that spends names its ceiling and its N before it runs. An
operator-budgeted plan that cannot say what a phase costs does not start it.

## Prerequisites

- The reviews corpus and ledger, local and gitignored
  (`../divergulent-reviews/`: 1.2 GB of bodies under `corpus/`, the live
  `corpus/ledger.sqlite`, and `corpus/fingerprints.sqlite`). Complete — the
  labelling and every arm read them offline, so LLM calls are the only cost.
  Note that `ledger/ledger.sqlite` is a 0-byte stub and `ledger/` is the sharded
  JSONL export; the live database is the one under `corpus/`
  (`docs/classification-runbook.md:49`, `classify/ledger.py:231`).
- The pinned Security Tracker snapshot and the BTS index, for external positive
  labels (`classify/security_tracker.py`, `classify/bts.py`). Complete, both
  dated 2026-12-25: 91,132 CVE rows and 1,131,352 bug rows.
- The `claude -p` backend (`triage.claude_cli_call`), billed against the
  operator's subscription, and the lazily-imported `anthropic` alternative.
  Complete.
- The anacron fixture from patch-increments phase 1. Complete.

No new runtime dependency, and nothing here reaches the client: `classify/` and
`tools/` are curation-side only.

## Phases

The order is **labels first**, because every later phase is unmeasurable without
them, and because the label set is the artefact that outlives this plan.

| Phase | Focus |
|-------|-------|
| 1. **Hand-checked label set** | Build and publish the validation set: sampling frame, external positives, blind adjudication, composition recorded. No arm runs. |
| 2. **Baseline at larger N** | Re-measure the v2 rubric on the set, Opus against Sonnet. Settles #90's recall, false-alarm rate, threshold and model default. |
| 3. **Framing arm (#177)** | Positive assertion against v2's passive framing, same set, same inputs. Confusion matrix per cut; answer recorded either way. |
| 4. **Context arm (#178)** | Upstream tree at the applied SHA as additional context. **Gated** — see below. |
| 5. **Promote or decline, in writing** | If an arm wins, bump `RISK_PROMPT_VERSION`, supersede and re-score; otherwise record the decline and update the docs that quote the old numbers. |
| 6. **Push audit** | Run `PUSH-AUDIT.md` over the accumulated diff of phases 1–5. |

**Why this order.** Phase 1 is the only phase whose value does not depend on any
later phase: a hand-checked set is worth having even if every arm ties, and it
is what #89, #90, #177 and #178 are all actually waiting on. Phase 2 before
phase 3 because a framing arm with no trustworthy baseline measures nothing, and
because phase 2 alone discharges the issue that governs the spend.

**Phase 4 is explicitly gated.** #178 suspects, correctly, that maintaining
clones at applied SHAs is an IO problem, and a context arm is far more expensive
than a prompt arm. It starts only if phases 2–3 show that framing and model
choice are *not* the dominant term — if a prompt change already moves recall
more than the headroom a clone could buy, the clone is not worth the IO. If the
gate turns out to be prompt-limited, phase 4 is declined in writing and the plan
runs phase 3 straight into phase 5, then the audit.

**Phase 5 may well be a decline, and that is a successful plan.** The most
likely outcome on the prior evidence is that v2 holds and positive assertion
trades precision for nothing. Recording that, with numbers, retires a question
that would otherwise keep coming back.

## Execution

Each row records, as it lands, the merge commit of the pull request that landed
it (or a direct landing's `first..last` range, read as `<first>^..<last>`).
Phase 6 audits the accumulated diff of phases 1–5 and needs those ranges; they
are not reliably recoverable afterwards.

| Phase | Plan | Outcome | Status | Merged |
|-------|------|---------|--------|--------|
| 1. Hand-checked label set | [PLAN-risk-prompt-framing-phase-01-label-set.md](PLAN-risk-prompt-framing-phase-01-label-set.md) | | In progress | |
| 2. Baseline at larger N | | | Not started | |
| 3. Framing arm (#177) | | | Not started | |
| 4. Context arm (#178) | | | Not started | |
| 5. Promote or decline | | | Not started | |
| 6. Push audit | - | | Not started | |

## Success criteria

* A hand-checked validation set exists, is committed (labels and provenance; the
  bodies stay in the gitignored corpus), and states for every member whether its
  label is external evidence or human reading.
* The gate's recall and false-alarm rate at `≥elevated` are measured at an N the
  findings can defend, for both Opus and Sonnet, with the circularity of the
  2026-06 bake-off removed or named.
* The model default and the review cut are settled **in writing with numbers**,
  and every place that quotes the old figures or names the default is updated.
  The complete list, verified by phase 1's survey:
  `divergulent/classify/risk.py:66-70` (the bake-off comment and
  `DEFAULT_RISK_MODEL`), `risk.py:757-758` (the `--model` CLI default and its
  help text), `docs/classification-runbook.md:182-187`,
  `docs/patch-classification.md:137-145` (which also carries the cost claims),
  `ARCHITECTURE.md:202-204`, `docs/plans/index.md:35` (the retired plan's row),
  and `divergulent/classify/triage_driver.py:798`, which hard-codes
  `'claude-opus-4-8': (5.0, 25.0)` in the cost table.
* `divergulent/tests/test_risk.py:92-94` asserts the default model **against the
  constant, not the literal**, so it cannot fail when the default changes. If
  phase 5 changes the default, that test is tightened to the literal in the same
  commit — a green suite is currently not evidence either way.
* #177 is answered with a confusion matrix per cut, not an impression —
  including the case where the answer is "no, and here is what it costs".
* No live ledger observation is superseded by an experimental rubric. If a
  rubric is promoted, the supersede is its own reviewed change.

## Out of scope / honest boundaries

* **The triage rubric.** `triage.py` classifies what a patch does; no phase here
  touches it.
* **A verdict.** The gate is advisory and stays advisory: it records a
  supersedable `security-risk` observation and never sets a category or a
  precedence. Nothing in this plan changes that.
* **A general "find the vulnerability" detector.** #177 is measured as a framing
  of the existing gate. Building a detector for *introduced* vulnerabilities is
  the patch-increments plan's territory, and its hard problem is the absent base
  rate, not the prompt.
* **Fine-tuning, or a learned classifier.** The prompt-injection plan already
  measured that road and declined it on false-positive and dependency-weight
  grounds; nothing here reopens it.
* **Claiming a guarantee.** Even at a defensible N this is a sample. The
  findings say what was measured and on what, and the runbook keeps reading the
  numbers as "good enough to choose a default".

## Open questions

1. **How large can the set be before adjudication becomes the cost?** The LLM
   spend for an arm is small; a human reading several hundred diffs is not. Phase
   1 answers this by measurement rather than assertion: a 40-item pilot
   establishes the real median seconds-per-diff and the self-disagreement rate,
   and the full N follows from an agreed adjudication budget (phase 1, decision
   8). What the N buys is stated as a confidence interval on recall at
   `≥elevated`, not as "larger".
2. ~~**Can the sampling frame avoid the gate entirely?**~~ **Answered by phase
   1's survey.** It can: 835 `cve-confirmed` and 4,973 `bug-confirmed`
   fingerprints owe the gate nothing, the reviewability bands are deterministic,
   and `fingerprints.sqlite` is a frame the gate never touched. What cannot be
   avoided is the polarity problem below.
3. ~~**Does a confirmed CVE fix even belong in the positives?**~~ **Decided in
   phase 1, decisions 2 and 3.** Two axes: `fixes_security` and
   `alters_mechanism`. A confirmed CVE fix *is* a valid positive for the
   `≥elevated` cut, because `elevated` claims only that the change alters a
   security-relevant behaviour — and it is not a positive for `high`, which
   therefore has one specimen in existence and is recorded as unmeasurable on
   this corpus rather than measured badly.
4. **Is `_PARSE_FAILURE_LEVEL = 'elevated'` distorting the comparison?** A
   failure to parse defaults to `elevated` (`risk.py:74`). If one arm's output
   is less parseable than another's, that difference shows up as risk rather
   than as a parse-rate difference. Each arm must report its parse-failure rate
   separately.
5. **Does the cached rubric prefix survive an arm switch?** The system prompt is
   the cache breakpoint; a run that alternates arms per patch destroys the cache
   and changes the cost picture. Arms should run as separate passes, which the
   rig must enforce rather than leave to the operator.

## Future work

- **#89's verdict split.** The cross-reference tier's confirmed / contradicted /
  unknown split wants measuring on the same set; it is not a prompt question, so
  it is not a phase here, but phase 1's set should be built so it can serve.
- **A standing eval, not a one-off.** If the set proves useful, the natural next
  step is a committed harness that re-runs it whenever a model default or a
  prompt version changes — the thing whose absence made this plan necessary,
  since the 2026-06 bake-off harness was ad hoc and is gone.
- **Re-measure on a model refresh.** `claude-opus-4-8` and `claude-sonnet-4-6`
  are the current defaults; every number here dates rather than settles.

## Relationship to other plans

- **PLAN-patch-classification.md** (retired, pinned) built the gate: R1–R3
  landed, and R4 — this validation — was deferred to #90, which this plan
  executes.
- **PLAN-patch-increments.md** (in progress) supplies the only confirmed
  malicious fixture, and shares the problem that the corpus's malicious base
  rate is zero. Its phase 5 anomaly detector is gated on whether flagged
  material is read at all; the same question governs how much a wider
  `≥elevated` net is worth here.
- **PLAN-prompt-injection-screening.md** (retired, pinned) is the precedent for
  the shape of this work: a measurement prototype in `tools/`, a findings
  document, and a technique declined in writing on its numbers.

## Administration

Created 2026-12-26, from issue #177 and the issue it cannot be measured without,
#90. Spend is operator-budgeted: no phase that calls a model starts without a
stated ceiling.

## Back brief

Before executing any step of this plan, please back brief the operator as to
your understanding of the plan and how the work you intend to do aligns with
that plan.
