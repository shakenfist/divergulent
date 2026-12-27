# The processing workflow

This document describes how divergulent turns raw data into answers,
end to end. There are two halves with very different postures:

- The **client side** (`divergulent <command>`) runs on a user's
  machine, is local-only by default, and never runs a classifier or
  an LLM.
- The **curation side** (`divergulent-classify <verb>`) runs
  centrally, once, on whoever maintains the published caches. It is
  where all the expensive work happens.

## The client side in one paragraph

The client reads the installed-package set from `dpkg`, maps each
binary package to its Debian source package, and asks two questions
per source: is it behind upstream (staleness, via Repology), and does
it carry distro-only patches (divergence, via sources.debian.org)?
`divergulent score` combines both into a ranked whole-machine report;
`divergulent show <package>` drills into one package's patches. A
cold run is slow (thousands of polite HTTP requests), so the project
publishes a precomputed, Sigstore-signed **cache bundle** per Debian
release — `divergulent cache pull` downloads and verifies it, after
which most lookups resolve instantly from disk. A second published
bundle (`cache pull-classification`) annotates each patch with its
curated classification; the client joins against it by hashing the
patch body it already fetched. Hashing a diff is not classifying it —
the client never classifies anything.

## The curation pipeline

The interesting machinery is curation-side: turning ~60,000 distinct
carried patches into explainable, provenance-carrying classifications
without pretending to more certainty than the evidence supports. The
pipeline is layered by cost: free deterministic passes first, then
metered LLM passes over what remains, then scarce human attention on
the highest-priority residue.

Stages, in order, with who decides what:

```
 1. corpus build      crawl the archive's carried patches      deterministic
 2. fingerprint       normalise + hash each patch body         deterministic
 3. claim + content   what the author SAYS vs what diff DOES   deterministic
 4. category rules    settle structural categories             deterministic
 5. ledger record     append decisions + observations          deterministic
      (+ reviewability, reach, CVE/bug cross-reference axes)
 6. risk gate         benign cull, then LLM risk score         mixed
 7. LLM triage        classify the residue, verified drafts    LLM
 8. human review      signed verdicts on the priority queue    human
 9. derived verdict   precedence over the live decisions       deterministic
10. export + bundle   committed JSONL + published signed map   deterministic
```

The stages below explain what each one decides and why. They are not a
sequence anyone types: several are one-time builds, and the recurring
loop is a much shorter list of verbs, with its own cadence and its own
costs. That loop is
[the classification runbook](classification-runbook.md).

### 1. Corpus build

`divergulent-classify` builds a resumable, content-addressed corpus
of every carried patch in the archive, by fetching each source
package's `.debian.tar.*` from the mirror network (never the upstream
tarball). A measurement pass deduplicates the bodies into a sqlite
fingerprint index. On Debian trixie this found ≈61.5k carried patch
occurrences deduplicating to 60,640 distinct patches — a dedup ratio
of only 1.02x. Carried patches are overwhelmingly bespoke, which
kills any hope of classifying the archive by sharing verdicts across
packages: nearly every patch must be judged on its own.

### 2. Fingerprint

Every patch body is normalised (decoration lines, file-header paths
and timestamps, hunk line numbers, trailing whitespace and line
endings all stripped; the DEP-3 author header is skipped entirely)
and hashed. `sha256(normalised body)` is the **fingerprint** — the
identity every later stage keys on, and the join key clients use
against the published classification bundle. Normalisation is
versioned, but the version is not part of that key: the fingerprint
index records it once, and the ledger stores the bare hash.

### 3. Claim and content extraction

Two independent, deterministic extractions per patch:

- The **claim**: what the author *says* the patch is, parsed from its
  DEP-3 header — claimed category, CVE identifiers, bug references,
  forwarded status. The claim is provenance, never trusted: 58% of
  patches carry no usable claim at all, and a claim that disagrees
  with the content is a signal, not an error.
- The **content profile**: what the diff *does* — every touched file
  typed as test / build / doc / code / data, line counts, and a set
  of conservative "trivial change" detections.

Keeping these separate is load-bearing: the content verdict must
depend on the diff alone, so that claim/content disagreement means
something.

### 4. Deterministic category rules

Eight precedence-ordered rules settle the categories that are
structurally determined — a change touching only build files *is*
packaging; a change touching only the test suite *is* test — and
deliberately refuse to guess the ones that are about intent
(bugfix / feature / security). Roughly a third of the corpus settles
here for free; the rest becomes the "substantive residue". A separate
code-aware scan flags dangerous constructs (shell-outs, fetch-piped-
to-shell, embedded private keys...) as review candidates — never as
verdicts. [The deterministic rules](deterministic-rules.md) documents
every rule, with corpus hit counts.

### 5. The ledger

All decisions land in an **append-only provenance ledger** (sqlite
locally; committed to git as a deterministic JSONL export). Nothing
is ever updated in place: a decision is only ever *superseded* by a
newer one, and the "current verdict" is always derived, never stored,
so it cannot drift from its evidence. Every decision records who
decided it (`rule id + version`, `llm-triage:<model> + prompt
version`, or a human identity) — so retiring a bad rule re-queues
exactly the fingerprints it had settled, and nothing else.

The same recording pass also attaches cheap deterministic **axes**
that ride alongside the category: reviewability (size), reach
(install base), the external CVE/bug cross-reference, and a
generated-content mark for files that claim to be build-system
generator output. The mark is
consumed by both LLM stages below (the oversized unlock, the
residue-first projection, and the risk gate's targeted re-risk);
the badge, collapse and construct tally give the human-review
stage below renders from it. These axes are described with the rules
in [deterministic-rules.md](deterministic-rules.md).

A patch whose body the pass cannot read — missing from the corpus
store, or undecodable — is recorded as a `record-error` observation
with no category decision and the run continues; it is unassessed, and
clears itself once the corpus is repaired. A failure in the recording
itself is systemic and still stops the run.

### 6. The security-risk gate

Before spending the expensive triage pass, a cheap, claim-blind LLM
pass scores *every* patch's security risk on a coarse ordinal
(`none / low / elevated / high`) — the whole corpus, not just the
residue, because a patch the rules settled as `packaging` can still
be security-relevant (a `debian/rules` change can flip a hardening
flag). A deterministic cull first scores provably-benign patches
(empty, whitespace-only, comment-only, doc-only, translation/
changelog-only) as `none` with no LLM call. The gate is **advisory**:
it feeds the priority order so triage and humans reach the scariest
patches first, but it never sets a category and its failures degrade
to `elevated` (recall-safe — a scoring failure makes a patch *more*
visible, not less).

The generated-content mark feeds this gate
too. An `oversized` patch is skipped only when its marked residue is
*also* past the oversized cut — a small hand-written residue unlocks
it into scoring — and every marked fingerprint's diff is projected
residue-first before the gate ever sees it: a loud preamble plus one
note per omitted generated file, standing in for the file itself. The
existing 40k-char cap now applies *after* that projection, so its
budget is spent on residue rather than generator noise. A separate
`--re-risk-marked` pass re-scores exactly the marked fingerprints
whose live score was read off a truncated generated head — gatos
scored `elevated` off 40k characters of `configure` — superseding
those scores and reprioritising the review queue.

### 7. LLM triage

The substantive residue is triaged by a claim-blind LLM pass: the
model sees the diff, never the author's claim. Every draft verdict is
**adversarially verified** by a second pass before it counts; an
unverified draft is recorded for the audit trail but ranks *below*
the deterministic rules in verdict precedence, so an unreviewed guess
can never win. The same mark unlocks triage: an `oversized`
fingerprint whose hand-written residue sits at or under the oversized
cut reaches the LLM after all, shown the identical residue-first
projection the risk gate reads; the still-unreviewable population —
residue also past the cut, or no mark at all — keeps routing to a
human with its honest reason. The injection tripwire screens a bounded
head of the body (1 MiB) regardless — recording a `scan-truncated` note
rather than an unearned clean result when it caps, and screening the
residue-first projection as well when it did — and its skip outranks the
unlock in *both* LLM tiers, triage and the security-risk gate: a
diff-region hit never reaches a model, marked or not. In the risk gate
the skip is not a dead end — a suspect is dispositioned `elevated`
deterministically, and that disposition is *retracted* once its cause
is gone (a rules-version bump, a retired family, or a body the
tightened patterns no longer hit), returning the fingerprint to the
un-scored pending set so the next run scores it normally. The verifier
always reads exactly the same projected text the drafter did, and an
unmarked fingerprint's prompt stays byte-identical to what it was
before that. Triage runs over a bounded, prioritised slice (risk
first, then dangerous-construct flags, then high-occurrence), never
the whole queue by accident. Model and prompt version are part of
each decision's identity, so a model swap or prompt bump is cleanly
supersedable. When triage notices clusters of identical verified
verdicts it surfaces them as *candidate* deterministic rules — for
human approval, never auto-applied.

**What the verify pass is not independent of.** It is independent of the
author's claim and of the draft's reasoning, which is what it was built
for, and that is the whole of what it buys. It is **not** independent
with respect to prompt injection: the drafter and the verifier read the
same untrusted bytes and are the same model, so a payload that evades
the tripwire — whose patterns are public — steers both passes together
and can reach a settled verdict. The tripwire in front of the tier is
what makes that hard, not the verification behind it, and nothing here
claims otherwise. A patch is therefore kept from settling by the human
gate on `security` rather than by the verifier agreeing twice.

One category is never settled by this tier at all: a draft of
**`security` always goes to a human**, however cleanly the verifier
agreed with it. The LLM may propose that a patch is a security fix; only
a person may finalise the call. Expect this to *grow* the review queue
rather than reading the growth as a regression — a verified `security`
draft that would once have settled itself now waits for a reviewer.

This arrived with a triage prompt-version bump, which is what lets a
re-run reach the rows the old routing wrote. A ledger built before it
may still hold live `kind='llm'`, `verified=True`, `security` decisions
at prompt version 1, and those keep outranking the deterministic tiers
until they are superseded: `python -m divergulent.classify.ledger
supersede <ledger-path> llm-triage:<model> 1` retires that generation and
re-queues its fingerprints. That is the ledger module's own CLI, not a
`divergulent-classify` verb — the front CLI forwards `record`, `triage`,
`risk` and friends, but `supersede` is reached through the module. Until an
operator runs it, the guarantee holds for rows written from version 2
onward, not retrospectively.

For the `security` subset alone there is a targeted alternative:
`divergulent-classify reroute <ledger> <corpus-dir> --requeue-security`
appends an unverified decision for each auto-settled `security` verdict a
human has not decided and queues it for confirmation, without
re-triaging anything. It makes no model calls and is idempotent. Re-queued
items enter at priority 0, so run `risk` afterwards for them to be
ordered with the rest.

`reroute` without that flag re-parses each stored raw LLM response with
the current parser and appends a corrected decision only where the
re-read verification or category differs from what the ledger holds
(`--dry-run` reports without writing; `--no-claim` skips the claim rule,
which is faster but can settle rows the driver would have queued). The
`corpus` verb crawls the archive from the dispatcher, and `status`
reports coverage against it. Human review is blind by default in both
front-ends: the draft category and reason are withheld, `accept` is not
offered, and the cutover date is recorded as `review_methodology`.

That command is blunter than the problem it solves, and knowing how much
blunter is the point. `supersede` keys on `(rule_id, version)` alone, so
it retires **every** live decision that rule wrote at version 1 — the
whole version-1 LLM triage generation, not the `security` subset — and
every one of those fingerprints comes back through the queue to be
re-triaged at LLM cost. The rule id carries the model name, so a ledger
triaged with more than one model needs the command run once per model.
Size it before running it: `divergulent-classify status` reports the
current queue, and `python -m divergulent.classify.ledger report
<ledger-path>` breaks the ledger down by decision kind, so the count of
version-1 `llm` decisions is visible in advance rather than discovered as
a bill.

### 8. Human review

The top of the precedence order. A reviewer works the priority queue
through a CLI or a local web UI (both record byte-identical verdicts
against the same ledger), seeing each diff in its original source
context beside the LLM draft. A file carrying the generated-content
mark is tagged in the files-changed list — `[gen]` in the CLI, a
badge in the web UI — and both surfaces add a one-line mark summary
above the diff: how many of the touched files claim generation, the
mark's detail, and the hand-written residue that is what the
reviewer is actually being asked to read. The web UI goes one step
further and renders each marked file's block collapsed by default,
behind a loud, factual summary (path, changed lines, signals,
generator/version) — collapse is presentation, never information
loss, and every block is one click from today's exact render, never
hidden and never presumed benign. Both surfaces also recompute the
dangerous-construct scan per file at display time and split its hits
into the generated-claiming bulk versus the residue, honestly
labelled as read from this diff rather than the ledger's recorded
count, and loud whenever a hit lands in the residue. Human verdicts
are signed with Sigstore and are authoritative. The web UI adds
review-by-category, an audit/spot-check view for confirming the
deterministic rules are classifying correctly, and signed append-only
reviewer notes.

### 9. The derived verdict

The current verdict for a fingerprint is computed, on demand, from
the live decisions by a strict precedence:

> **human > verified-LLM > deterministic heuristic > unverified-LLM**

with recency, confidence, and insertion order as tie-breaks. This
ordering is the pipeline's honesty guarantee in one line: a human
always wins, a machine draft counts only once verified, and an
unverified guess never outranks an explainable rule.

### 10. Export and publish

The ledger's committed source of truth is a deterministic JSONL export,
sharded by ISO week (reviewable diffs, no binary sqlite in git). From
it, CI builds the lean **classification bundle** — a gzipped
fingerprint → verdict map carrying category, the three axes, a short
reason, and the deciding rule, with no raw LLM evidence — signs it
with Sigstore, and publishes it to a rolling release, daily at 04:31
UTC (`.github/workflows/build-classification.yml`). The human publish
gate is the export commit itself, so the schedule only automates the
projection. The bundle *grows* as review settles more of the residue;
clients simply re-pull to see more of their patches explained. What the
operator actually types to reach this point — `export`, then commit and
push — is in [the classification runbook](classification-runbook.md).

## Where the boundaries are

| Tier | Decides | Never does |
| --- | --- | --- |
| Deterministic | structural categories, size, reach, provable benignity, CVE-confirmed `security` | guess intent; pronounce malice |
| LLM | draft categories for the residue; advisory risk scores | count unverified; see the author's claim; finalise a `security` call |
| Human | final verdicts, rule approvals, notes | be bypassed: nothing outranks a signed human verdict |

The published bundle preserves these boundaries: every entry says
which tier decided it and why, so a reader of `divergulent show` can
weigh a rule-settled `packaging` differently from a human-signed
`security` if they choose.
