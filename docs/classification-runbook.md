# The classification runbook

What the curation operator actually types, in what order, how often, and
what is already automated. There is exactly one operator today, and this
document exists so that person — or their successor, or the author six
months from now — does not have to re-derive the loop from the code.

This is procedure only. It does not explain the pipeline: for that read
[the processing workflow](workflow.md) (the ten stages and who decides
what) and [patch classification](patch-classification.md) (the modules,
and why each is shaped the way it is). If a command below does not make
sense, the explanation is in one of those two.

Everything here is curation-side. None of it runs on a client machine,
and no client command imports `divergulent/classify/`.

## The shape of the loop

```
status                     ← always start here
  ├── popcon / security-tracker / bts   refresh the pinned snapshots (free)
  ├── record                            re-apply the deterministic rules (free)
  ├── risk                              LLM risk gate      ($ per call)
  ├── triage                            LLM category pass  ($ per call)
  ├── review  /  web                    signed human verdicts (your time)
  └── export → git commit → git push    the publish gate (free)
                                          │
                                          ▼
                    CI builds and publishes the signed bundle, daily
```

Only the last arrow is automated. Nothing pulls a snapshot, spends LLM
budget, or exports on your behalf.

## Before anything: the data root

Every curation verb operates on one **data root** — a directory holding a
`.divergulent` marker file beside `corpus/` (patch bodies,
`fingerprints.sqlite`, `ledger.sqlite`) and `cache/`. The point of the
marker is that you never type a path: `divergulent-classify` resolves the
root and splices the ledger and corpus paths into each command for you.

Discovery is git-style, in this order:

1. an explicit `--data ROOT` flag (it works before *or* after the verb),
2. the `DIVERGULENT_DATA` environment variable,
3. walking up from the current directory looking for `.divergulent`,
4. a lenient fallback: a directory that directly contains
   `corpus/ledger.sqlite`.

If none of those resolve, the command fails with an actionable error
rather than guessing — which is the whole point, because the failure mode
being prevented is silently classifying into the wrong database.
`divergulent-classify init [DIR]` drops a marker and creates `corpus/`
and `cache/` if you are starting fresh.

In practice the data root **is** the local checkout of
[`shakenfist/divergulent-reviews`](https://github.com/shakenfist/divergulent-reviews):
the big regenerable working files (`corpus/bodies/`, the sqlite ledger
and index, the snapshots) are gitignored, and only the `ledger/` export
directory and the analysis notes are tracked. That is why the export step
below is just `git commit` in the directory you were already working in.

### The stale-cache guardrail

Before any data-consuming verb, the CLI checks the *published bundle this
machine has stored* — what `divergulent cache pull` downloads for the
client half — and prints a loud warning if it is missing or more than 14
days old (`CACHE_STALE_DAYS` in `divergulent/classify/cli.py`). It warns;
it never blocks. This is about your local copy of the published cache
going stale under you, not about the ledger. Silence it for a run with
`--no-pull`.

## Start here: `status`

```
divergulent-classify status
```

One screen, no arguments, no cost. It prints the data root, the residue
(fingerprints with no settled verdict), the verdict counts by category,
how many patches the risk gate has scored and their distribution, how
many `elevated`-or-worse patches are *still in the residue* (the line
that tells you where to point your next hour), and how many items are
pending human review. The last two lines are the cache-freshness report
above and the **corpus-coverage** line — how many of the pulled bundle's
patched packages have actually been crawled, and how many have not:

```
corpus: 18493/18854 patched packages crawled  ⚠ 361 NOT CRAWLED -- run `divergulent-classify corpus`
  a corpus crawl is due; new patches cannot be triaged until it runs
```

Coverage counts only pairs the *current* bundle still asks for. The
manifest is append-only and keeps rows for versions the archive has since
moved past, so counting its rows would report more than 100% and hide a
shortfall behind retired versions.

`status` also nags when a `record` run is due — either because a
fingerprint has a verdict but no size tier (a ledger built before an axis
existed), or because the code's rule registry carries a rule id/version
the ledger has never registered (you bumped or added a rule). If it says
so, do step 2 before spending anything.

Run `status` at the start and end of every session. If you only remember
one command from this document, that is the one.

Its older sibling `divergulent-classify report` is also free, and is the
one other read-only verb worth knowing. It prints the ledger's own
markdown summary (`verdict.render_report`): the verdict, queue and
superseded headline counts, then breakdowns **by deciding rule and by
observation detail**. `status` has superseded it for orientation — what
`report` still gives that `status` does not is that per-rule view, which
is what you want when you are auditing which rule or which LLM pass
produced today's ledger, rather than deciding where to spend the next
hour.

## 1. Refresh the inputs (free)

Four verbs pull external data into the corpus. All four are
**corpus-only**: they need no ledger, write no decisions, and cost
nothing but a polite HTTP request.

```
divergulent-classify popcon            # → corpus/popcon.sqlite
divergulent-classify security-tracker  # → corpus/security_tracker.sqlite
divergulent-classify bts               # → corpus/bts.sqlite
divergulent-classify corpus            # → corpus/bodies/, packages.jsonl
```

**Every input must report its staleness on the `status` screen.** This is
a rule, not a description: the corpus crawl was for six months the only
input refresh that was not a verb and had no status line, and it is the
only one that silently stopped. Intake froze on 2026-06-21 and was not
noticed until 2026-12-27, because nothing on any screen said so while the
other three kept reporting their dates. A new input that cannot say how
stale it is does not belong in this pipeline.

Each pins the snapshot by date (`--date` overrides; `--url` points
somewhere else). They are the inputs to the deterministic reach axis and
the external CVE/bug cross-reference, and every one of them is **opt-in by
presence**: `record` looks for the file and skips the corresponding pass
if it is not there, so an operator who never runs them gets exactly the
old behaviour.

Each download is bounded (`classify/fetch.py`): the stream is refused past
a per-source ceiling sized against the real artifact (128 MB for the
tracker JSON, 64 MB for `by_inst` and for the compressed BTS index, which
is refused again past 256 MB *decompressed*), and a refusal removes the
partial file rather than leaving something that would parse short. `--url`
accepts `http`, `https` and `file` and nothing else (a redirect into any
other scheme is refused too), so a mirrored export on disk still works. The
two are not equal trust decisions: the BTS index is negative evidence, but a
forged Security Tracker row can settle a category, so the default HTTPS origin
is the control there and a hand-mirrored tracker export is the stronger choice. If a pull starts refusing because an artifact has
genuinely outgrown its ceiling, raise that constant in the module rather
than working around it — the ceiling is a statement about the artifact's
size, and growing past it is worth noticing once.

Cadence, honestly:

- `corpus` — before every `record`. It crawls the patched packages in the
  pulled bundle that are not yet in `corpus/`, and it is resumable, so a
  run with nothing new costs one manifest read. This is the pipeline's
  only intake: a patch that was never crawled cannot be triaged, cannot be
  queued, and will never appear in any count — it is absent rather than
  pending, which is why a stall here is invisible unless `status` says so.
- `bts` — no more than weekly. The index it downloads is rebuilt by CI
  once a week (see *What is automated* below), so pulling it daily
  re-downloads the same bytes.
- `security-tracker` — whenever you want the CVE cross-reference current.
  The tracker moves continuously, and a confirmed `security` decision
  carries a freshness horizon that is re-verified once it expires, so
  pulling before a `record` run is the useful habit.
- `popcon` — occasionally. Reach is recorded as a t-shirt bucket anchored
  to the snapshot's own maximum, and only when a fingerprint's *bucket*
  changes, so day-to-day install-count drift produces no churn and
  refreshing often buys nothing.

## 2. `record` — re-apply the deterministic rules (free)

```
divergulent-classify record
```

This is the recurring *"I changed a rule, re-apply it"* pass, and it is
the one to reach for after a snapshot pull. It opens the **existing**
ledger and re-runs every deterministic rule append-only: nothing is
edited or deleted, a heuristic decision whose winning rule changed is
*superseded* by a new one, LLM and human decisions are untouched, and any
queued review item a rule has now settled is dequeued. It also runs the
external CVE/bug cross-reference over whatever snapshots step 1 left in
the corpus.

It is free — no model is called — and non-destructive, so when in doubt,
run it. (Its destructive sibling `ledger build`, which recreates the
ledger from scratch and would throw away appended LLM and human work,
deliberately stays longhand: `python -m divergulent.classify.ledger
build`, and it now demands `--force` to wipe a populated ledger.)

It prints a long stats line — `decisions appended/skipped/superseded`,
the per-axis counts, `external decisions appended/skipped/superseded` —
which is the record of what the pass actually did. Read it; a run that
appended nothing means the ledger already reflected the current rules.

### `RECORD ERRORS` — a patch the pass could not read

Above that stats line the run may print, to stderr:

```
RECORD ERRORS: 3 fingerprint(s) could not be read or classified; they carry
a record-error observation and no category decision from this run
```

That means the body the fingerprint index names is missing from the
content-addressed store, or will not decode. The run **completes**: the
affected fingerprints are skipped individually, each leaves a
`record-error` observation whose evidence names its representative sha and
the exception, and every other fingerprint is recorded as usual. A
fingerprint never recorded before carries no category decision, so it is
*unassessed*, never settled; one recorded earlier keeps its earlier decision
alongside the new observation.

What to do:

1. `divergulent-classify status` to confirm the corpus is the one you
   think it is.
2. Re-run the corpus crawl for the affected packages — the observation's
   evidence starts with the sha, and `patches.jsonl` maps it back to
   `(source_package, version, patch_name)`. A truncated or interrupted
   crawl is the usual cause.
3. `divergulent-classify record` again. A fingerprint that now reads is
   decided normally and its stale error row is **retracted**, so the
   count returns to zero on its own once the corpus is whole. The run
   reports that as `retracted N stale record-error observation(s)`.

4. Do not `export` or commit a ledger built over a corpus that reported
   `RECORD ERRORS`: the export is append-only, so the error rows and their
   later retractions would both land in the published diff. Repair the
   corpus and re-run `record` first.

`record` commits every 2000 fingerprints, so an interrupted run keeps the
decisions already written but leaves the derived `current_verdict` cache and
the category-enum version as they were before the run. Re-run `record`
(idempotent; it resumes at the failure) before reading or exporting the
ledger. `build` instead deletes its partial output.

The `risk` and `triage` passes read bodies straight from the fingerprint
index and do not skip a fingerprint carrying a `record-error`: do not run
them until the corpus is repaired.

A rising count across runs, rather than one that clears, means the corpus
is losing bodies — look at the store, not at the recorder.

## 2a. `reroute` — repair decisions from stored evidence (free)

```
divergulent-classify reroute --dry-run   # report, write nothing
divergulent-classify reroute             # apply
```

A re-READ, never a re-ASK. `triage_record` stores both the drafter's and
the verifier's `raw_response` verbatim, so when a parsing bug has
mis-recorded a response the answer is still on disk and costs nothing to
recover. This verb re-parses that stored text with the current parser,
re-routes through the same rules the driver uses, and appends a corrected
decision where the re-parse changes something. It makes no model calls.

It is **append-only** (the mis-parse stays readable in the history, and the
correction carries `reparsed_from_decision_id`), **idempotent** (a second
run reports zeros), and deliberately **narrow**: it touches only rows whose
stored evidence genuinely re-parses differently. That last property is the
important one. Re-deriving the routing of a row whose inputs have not
changed re-litigates it against today's rules, which on this ledger would
have moved 2,270 decisions the parser never touched — a bulk edit wearing a
repair's name. If you want that, it is a policy decision and belongs in its
own pass.

`--requeue-security` is a second, separate repair behind its own flag. The
rule that a `security` draft always goes to a human post-dates part of this
ledger: 594 decisions were recorded `verified` under the older rules and
settled without anyone looking, stating a security category on the model's
word alone. The flag re-opens them — preserving the category, since it asks
for confirmation rather than retracting the call — and skips any fingerprint
a human has since decided or that is already queued. Applied 2026-12-27.

Re-opening does not change what the bundle publishes, and is not meant to.
Precedence ranks before it compares dates, so the older verified-LLM row still
outranks the unverified row the re-queue appends, and a client goes on reading
`security` from a `verified LLM triage` tier until a human confirms it. That is
deliberate: an unverified LLM row ranks *below* a heuristic, so demoting these
would hand the verdict to whatever rule last spoke, which for 489 of the 594 is
`unknown` — hiding a security signal from every client for as long as the queue
takes to drain. The re-queue buys a human looking; it does not buy a retraction,
and anything that reads the ledger to ask "what has nobody confirmed?" must ask
the `review_queue`, not the verdict.

It corrects the stored evidence even when the routing comes out the same,
because that evidence is what the calibration pass reads: a row claiming the
verifier refused when it agreed would quietly poison the measurement.

## 3. `risk` — the security-risk gate (costs LLM budget)

```
divergulent-classify risk --limit 200
```

A cheap, claim-blind LLM pass that scores un-scored patches' security
risk on a coarse ordinal (`none / low / elevated / high`) and records it
as a supersedable observation. It is **advisory**: it reorders the queue
so triage and human review reach the scariest patches first, and never
sets a category.

What you need to know to drive it:

- `--limit` defaults to **50** — deliberately small, so a stray
  invocation cannot sweep the corpus. Raise it to the size of the batch
  you are willing to pay for.
- `--model` defaults to Opus (chosen in a bake-off: 100% recall / 0%
  false-alarm at `≥elevated`, against Sonnet's 73%/3%). Those figures come
  from a small sample, and the labelling that drew it is not fully
  independent of the gate being measured; confirming the recall and
  false-alarm rate at `≥elevated`, and settling the default, is
  [issue #90](https://github.com/shakenfist/divergulent/issues/90). Read
  them as good enough to choose a default, not as a measured guarantee.
- The deterministic cull scores provably-benign patches (empty,
  whitespace-only, comment-only, doc-only, translation/changelog-only)
  `none` with **no model call at all** — roughly 7% of the corpus.
- Diffs are capped at `--max-diff-chars` (40,000, head only, truncation
  recorded) and `oversized` patches are skipped, so a giant diff can
  neither overflow the context nor spike the bill — **except** those a
  generated-content mark shows have a small hand-written residue, which
  are scored on a residue-first projection of the diff rather than
  skipped. A run's stats line reports both counts (`skipped_oversized`,
  `unlocked_by_residue`), so a corpus with many marked generator outputs
  spends slightly more than the raw oversized count suggests.
- `--re-risk-marked` re-scores exactly those generated-content-marked
  fingerprints whose live score was read off a truncated generator head,
  superseding the old score.

The gate runs over the whole corpus, not just the residue, because a
patch the rules settled as `packaging` can still be security-relevant.
That is why it is the expensive-but-once pass rather than a per-session
one: work through it in batches, and once a fingerprint is scored it
stays scored.

## 4. `triage` — the LLM category pass (costs LLM budget)

```
divergulent-classify triage --limit 100
```

The claim-blind LLM draft plus an independent adversarial verification,
over the substantive residue, in risk-then-flags-then-occurrence
priority order. Each verified result becomes an LLM decision; each
`needs_human` result becomes a pending review-queue item.

- `--limit` defaults to **50**, and the run reports
  `untriaged_remaining` so you can see what the cap did not cover. The
  whole residue is never swept by accident.
- `--model` defaults to Sonnet; `--backend` defaults to `claude`, which
  shells out to the `claude` CLI and is subscription-billed. `--backend
  api` uses the Anthropic API instead (`pip install
  divergulent[triage]`).
- `--findings PATH` writes the markdown findings note (default
  `<corpus_dir>/triage-findings.md`), including the candidate
  deterministic rules the run noticed. Those are *candidates for human
  approval*, never auto-applied: if you approve one, it becomes a real
  rule in the registry and the next `record` rolls it out.

Budget arithmetic worth carrying: each fingerprint costs **two** calls
here, a draft and a verify.

## 5. `review` and `web` — the human tier (costs your attention)

```
divergulent-classify review --limit 20     # the terminal pager
divergulent-classify web                   # the local web UI
```

Both record byte-identical verdicts against the same ledger, so they are
interchangeable; pick whichever suits the session. Human verdicts are
signed with Sigstore and top the precedence order — nothing outranks
them.

**Review is blind by default, from 2026-12-27.** Neither front-end shows
you the LLM's drafted category, its reasoning, the routing reason, or the
author's DEP-3 claim until your verdict is recorded; then all of it is
revealed, including whether the model agreed with you. `--anchored`
restores the old behaviour for a session that wants it.

The reason is measurement. The agreement rates this pipeline is tuned
against were gathered from reviews that *showed* the draft first, with
`accept` offered as the pre-selected default — so they measure agreement
with an anchor present, which is an upper bound on independent agreement
and not the quantity the filter should be tuned on. The claim is withheld
for the same reason: a claim/content mismatch is about a third of the
queue, and the header is the anchor exactly where it matters most.

Every verdict records which regime produced it, in the decision's
evidence as `review_methodology` (`blind` or `anchored`), and the cutover
date is in `meta.human_review_blind_since`. **Verdicts recorded before
the cutover carry no marker and are to be read as `anchored`** — they
are signed and cannot be re-attributed, so absent means anchored. There
are 424 of them.

Two things blinding cannot hide, so do not read it as more than it is: a
patch that touches `debian/changelog` or adds a patch file shows that
text as diff content, and the diff is the thing you are judging. The
leak looks rare: 0 of 400 pending items, from a queue of 6,963, touch
`debian/changelog`, `debian/copyright` (scanned too, to be
conservative) or add under `debian/patches/`. A carried patch almost
always targets upstream source and not packaging, which fits the empty
sample.

**Read that zero as evidence, not as a bound.** The 400 were not drawn
under a recorded method, so it does not follow that the leak is under a
percent of the queue, and the queue is drained in priority order, so a
queue-wide rate is not the rate a reviewer meets in a session. The same
400 diffs were scanned for any filename at all as a control, which found
2,640 filename matches with no diff left unmatched, so the zero is not a
regex that never fires; that does not exercise the path test itself. The
scan was not kept, so the figure cannot be re-run as it stands. The
seeded re-measure, which supplies the real bound, is step 15 of
`docs/plans/PLAN-queue-recalibration.md`.

**Your Sigstore identity becomes public.** Signing binds the decision to
the OIDC identity you authenticated with — an email address — and that
address is stored in the decision row's `signed_by`, exported to JSONL,
and committed to the *public* `shakenfist/divergulent-reviews`
repository. That is the point of it: a human verdict outranks every other
tier, so it carries who stood behind it. It does **not** reach the
published classification bundle, so a client reading a verdict never
sees it. Choose the identity you are willing to have in a public git
history before the first signature, because superseding a decision does
not remove the row that carried it.

- `review` drains the priority queue in the terminal, `--limit`
  defaulting to 10, and authenticates to Sigstore **once** per session.
- `web` binds loopback only, port 8765 by default (`--host`/`--port`),
  and is single-user: there is no login. Loopback alone is not the whole
  guard, because a page in your browser can post to a local server across
  origins, so every request must carry a `Host` naming this app and every
  state-changing one this app's exact `Origin` — scheme, loopback name and
  bound port — plus a per-process token held in a `SameSite=Strict`
  cookie. **The consequence to expect: a tab left open across a UI restart
  submits into a 403 page.** Reload it and the verdict goes through;
  nothing was recorded by the rejected submission. It adds what a linear
  queue cannot: review by category, cherry-pick by fingerprint or package,
  an audit/spot-check view over already-settled patches for confirming a
  deterministic rule is behaving, and signed reviewer notes. It needs the
  optional extras: `pip install divergulent[review]`, or
  `divergulent[review,verify]` to sign.
- Two adjuncts, both free: `divergulent-classify requeue <fingerprint>`
  sends one fingerprint back for re-review (superseding your earlier
  verdict, keeping it in history), and `divergulent-classify history`
  lists recent verdicts including superseded ones, for when you want to
  reconsider a past call.

This step costs no LLM budget. It costs the scarcest input in the whole
system, which is why every cheap tier upstream exists to point it at the
right patches.

## 6. `export`, then commit and push — the publish gate (free)

```
divergulent-classify export
git -C <data-root> add ledger
git -C <data-root> commit -m "Review verdicts for <date>."
git -C <data-root> push
```

`export` serialises the ledger to the committed JSONL export —
`ledger/` at the data root by default — and that commit **is the sole
human-in-the-loop gate for publishing**. The ledger sqlite is never
published, never committed, and never read by CI: it is binary, so its
diffs are unreviewable and unmergeable, and it holds irreproducible human
and verified-LLM verdicts that CI could not regenerate. The text export
exists so that "here are the verdicts I just added" is a diff a human can
read before it goes out.

The layout, as `divergulent/classify/export.py` documents it:
`manifest.json`, the two big append-only tables sharded by **ISO week**
(`decision-2026-W27.jsonl`, `observation-2026-W27.jsonl`), and the small
bounded tables whole (`review_queue.jsonl`, `rule.jsonl`, `note.jsonl`,
`meta.jsonl`). Weekly shards mean a normal session's diff is an append to
the current week's file plus, occasionally, a small edit to an older
shard where something was superseded. The bucket used to be the calendar
month, until one month's observations reached 51 MB — past GitHub's 50 MB
push warning and heading for the hard 100 MB per-file limit.

Two things to expect at the diff:

- **A normal export diff is small.** If you see the entire directory
  churn, stop and find out why before pushing. The usual cause is a
  checkout running older code that re-shards the export back to monthly
  filenames; `write_export` clears every `*.jsonl` and the manifest
  before writing, so every operator of the reviews repo must be on
  current code before their next export.
- **A deliberate re-shard is its own commit.** It is full-ledger churn
  that cannot be reviewed line by line, so never mix real verdicts into
  it — they would be invisible.

`import` is the inverse and is CI's business, not yours: it rebuilds a
throwaway sqlite from the committed export. `bundle` builds the
publishable bundle locally, which is useful for a dry run but is also
what CI does for you.

## What is automated, and when

Two scheduled workflows touch this pipeline. Both times are UTC, and both
are verifiable in one line of YAML:

| Workflow | Schedule | What it does |
| --- | --- | --- |
| `.github/workflows/build-classification.yml` | `cron: '31 4 * * *'` — daily, 04:31 | Clones `shakenfist/divergulent-reviews`, imports the committed JSONL export, builds the lean classification bundle, signs it keyless with Sigstore, and publishes it to the rolling `classification` release. |
| `.github/workflows/build-bts.yml` | `cron: '17 4 * * 1'` — Mondays, 04:17 | Runs one UDD query, builds the gzipped BTS bug index (`bug → source, status`), and publishes it to the rolling `bts` prerelease — which is what your `bts` snapshot pull downloads. |

A **scheduled** run of either publishes; a **manual** `workflow_dispatch`
is a build-only dry run unless you set its `publish` input. Automating
the publish does not weaken the review gate, because the only thing the
job can publish is what your export commit already approved — and the
measured cost of leaving it manual was the published bundle going three
weeks stale while 23 approved exports queued behind a dispatch nobody
sent.

The practical consequence for your session: **an export you push today
reaches clients in the next 04:31 build.** There is nothing else to
trigger.

Nothing else about this pipeline is automated. No cron pulls a snapshot,
runs `record`, spends LLM budget, opens a pull request, or exports the
ledger. (`.github/workflows/build-cache.yml` is also on a daily
schedule, but it builds the *divergence* cache — a different bundle, a
pure function of the archive, no ledger involved.)

## What costs money, and what does not

| Step | Cost |
| --- | --- |
| `status`, `record`, `export`, `report`, `bundle`, `import` | free — deterministic, no model call |
| `popcon`, `security-tracker`, `bts` | free — one polite HTTP request each |
| `review`, `web`, `requeue`, `history` | free of LLM budget; costs human attention |
| `risk` | **LLM budget** — one call per un-culled patch |
| `triage` | **LLM budget** — two calls per fingerprint (draft + verify) |

Only two verbs spend, and the shape of the spend is the thing to
remember: measured at roughly **$0.02 per Opus call**, and dominated by
**call count, not diff size**. The rubric is a few hundred tokens and the
diff is capped, so a 40,000-character patch and a five-line patch cost
about the same. That is why every lever that matters is a lever on how
many calls you make — `--limit`, the deterministic cull, the oversized
skip, choosing Sonnet (roughly 5× cheaper) for the pass that tolerates
it — and why the whole-corpus risk sweep is budgeted as a one-time
~$1.0–1.2k of subscription quota rather than a per-session expense.
[patch classification](patch-classification.md) has the full
cost-and-cache accounting; the `Cost & cache` section each run prints is
the live number.

## A session, end to end

A representative evening, assuming the snapshots are recent:

```
divergulent-classify status                  # where am I? is record due?
divergulent-classify record                  # if it said so (free)
divergulent-classify risk --limit 200        # extend the scored frontier
divergulent-classify triage --limit 100      # draft + verify the residue
divergulent-classify web                     # review, signed, until tired
divergulent-classify status                  # what moved?
divergulent-classify export                  # then commit and push, as above
```

Skip freely. `record` is only due when `status` says so, and a session
that is purely human review — no `risk`, no `triage` — is a perfectly
normal session and the cheapest kind.

## When the published bundle looks wrong

- **A verdict you recorded is not in the published bundle.** Did the
  export get committed *and pushed*? CI reads the committed JSONL in
  `divergulent-reviews`, never your sqlite, so an un-pushed verdict is
  invisible to it. Then check that a daily build has run since the push.
- **The bundle is stale by days.** Look at the last
  `build-classification.yml` run. The publish step only fires on a
  schedule or an explicit `publish: true` dispatch.
- **A CLI warning about a stale cache.** That is about the published
  bundle *this machine* has stored, not about the published
  classification bundle — run `divergulent cache pull`, or pass
  `--no-pull` if you do not care this run.
- **Clients get a 404 for the bundle URL.** The asset is missing from
  the rolling release, not merely stale. Check with `gh release view
  <cache|classification|bts> --repo shakenfist/divergulent --json assets`:
  a release carrying a `.sigstore.json` but no bundle beside it means a
  publish died between deleting the old asset and uploading the new one.
  Re-publish with an explicit dispatch. The publish step is gated on
  each of these workflows, so the `publish` input is **required** — omit
  it and the build runs for nothing. The three differ in name and in
  what else they take:

  ```bash
  gh workflow run "Build classification" --repo shakenfist/divergulent \
      -f publish=true
  gh workflow run "Build cache" --repo shakenfist/divergulent \
      -f publish=true -f refresh=false
  gh workflow run "Build BTS index" --repo shakenfist/divergulent \
      -f publish=true
  ```

  (`Build classification` also takes `release` and `ledger_path`, both
  of which default correctly; only `Build cache` has `refresh`.)

  Clients can ride out the gap in the meantime with `divergulent cache
  pull --keep-existing`, which keeps a bundle they already hold.

- **The bundle covers fewer patches than you expect.** It is supposed to.
  The bundle carries settled verdicts and *grows* as review proceeds;
  clients re-pull to see more of their patches explained. A patch still
  in the residue simply has no entry yet.

## Related documents

- [The processing workflow](workflow.md) — the ten stages, and which tier
  is allowed to decide what.
- [Patch classification](patch-classification.md) — the modules behind
  each verb above, and the design decisions inside them.
- [The deterministic rules](deterministic-rules.md) — every rule and
  axis `record` applies, with corpus hit counts.
- [Status](status.md) — where the pipeline stands, including how much
  residue is left.
- [Development](development.md) — the CI workflows in general, and how
  releases are published.
