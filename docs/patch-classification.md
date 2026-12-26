# Patch classification

How divergulent decides what a carried Debian patch actually *does*. The
pipeline runs **curation-side only** — centrally in the builder, never on
a client — and every stage is append-only, so a decision can be
superseded but never rewritten.

The design record is the retired
[`PLAN-patch-classification.md`](https://github.com/shakenfist/divergulent/blob/9f81851f0715292f4a33b15277340310d9c54391/docs/plans/PLAN-patch-classification.md)
and its findings documents, linked below where their numbers are
quoted; this page describes what runs today.

## Corpus crawl

`divergulent/classify/` is **curation-side only** — it runs centrally in
the builder, never on a client. `corpus.py` crawls the
archive's patched packages into a resumable, content-addressed corpus of raw
patch bodies (reusing `apt_patches`' uncapped fetch with per-worker keep-alive
connection reuse so a bulk crawl resolves DNS ~once per worker, not per file; it
also records each package's `debian/changelog` last-upload date and its one-line
`debian/control` description synopsis from the same `.debian.tar.*`, surfaced as
package age and a description line in review); `fingerprint.py`/`measure.py`
deduplicate and count (the index gains a `package` table carrying both).
Every download is checked against the size and SHA256 that
`apt-get source --print-uris` reports from the authenticated `Sources`
index, since the mirror itself is plain HTTP by default: a mismatch is
refused, recorded in `packages.jsonl` as a `fetch-error:` package row, and
retried on resume, so a substituted body never reaches the content-addressed
store. On the client's `--classify` path the same refusal reads as UNKNOWN
for that package and the run continues. The first crawl measured
≈61.5k carried patches → 60,640 distinct (dedup 1.02x), with 99.2% of
distinct patches appearing in exactly one package: carried patches are
overwhelmingly bespoke, so classification leverage must come from category
rules, not deduplication. That falsified the premise the phase was built to
test — that most of the 60k would collapse into shared boilerplate. The
boilerplate is real and cleanly identifiable (quilt `.pc` ignore lines,
permission-only changes, the `node-d3-*` build-patch family, `python3`
shebang sweeps) but it is under 1% of distinct patches, so it is a rounding
error rather than a shortcut.

## Deterministic classification

`claim.py`/`content.py`/`rules.py`/`classify.py` classify each
fingerprint deterministically, keeping the author's **claim** (DEP-3 metadata,
untrusted) strictly separate from the **content** (the diff, ground truth) so
their disagreement is the signal. Content is typed code-vs-prose, and the
dangerous-construct scan runs only over added lines in code files — never
pronouncing malice, only surfacing candidate flags. It measured 29.2% of
patches as deterministically settled (packaging/documentation), ~43k
substantive residue for triage — of which the `test-only` rule (a patch
touching only test files → the structural `test` category, CATEGORY_ENUM v2)
deterministically settles a further ~15%, since test churn cannot change the
shipped artifact. The run surfaced (and the same change then fixed) a
backtick false-positive source by making the dangerous-construct scan
language-aware (shell-only backtick), and showed 58% of patches carry no usable
claim. See [the deterministic-classification
findings](https://github.com/shakenfist/divergulent/blob/137936a6a6593ffa7da940dd0a914afd5cfefa3c/docs/plans/PLAN-patch-classification-phase-02-findings.md).

## The decision ledger

`ledger.py`/`record.py`/`verdict.py` wrap the verdicts in an
append-only decision ledger: a versioned rule registry, an immutable `decision`
table that is only ever *superseded* (never edited or deleted), and an
`observation` table for the dangerous-construct flags (so a flag never becomes
a category). The current verdict is **derived**, never stored — per fingerprint,
the highest-precedence live decision — so it cannot drift, and retiring a rule
re-queues exactly its fingerprints (a surgical redo).
`python -m divergulent.classify.ledger build|record|report|supersede` operates
it; the CLI is the only place that reads a clock. `build` creates from scratch
(and now confirms before WIPING a populated ledger — destroying appended
llm/human work — unless `--force`); `record` is the non-destructive counterpart
that applies current/new rules to an EXISTING ledger, superseding a fingerprint's
stale heuristic decision when its winning rule changed (how the `test-only` rule
is rolled out: it reclassified ~6.4k fingerprints to `test` while preserving all
llm/human decisions). The ledger reproduced the deterministic
distribution exactly with a 42,907-fingerprint derived queue. See
[the ledger-build findings](https://github.com/shakenfist/divergulent/blob/e1bee79cdb79852ea15cebb7f8303d83f40b7b1b/docs/plans/PLAN-patch-classification-phase-03-findings.md).

## LLM and human triage

The reserved llm/human seats are filled here. `triage.py` does the claim-blind LLM
draft + an independent adversarial verification, routing each patch to
`verified` or `needs_human`. A `security` draft is the one exception to that
routing: it goes to `needs_human` unconditionally, even when the verifier agreed
at high confidence, so no `kind='llm'`, `verified=True` decision **written at
`PROMPT_VERSION` 2 or later** can carry that category. This deliberately
increases the human queue — the alternative is letting a model settle the one
call whose cost of being wrong is highest. The routing change arrived with the
version bump because `record_triage_result` skips a fingerprint whose live
decision already matches `(decided_by, rule_version)`: without it, verified
`security` rows written under version 1 would stay live and unreachable by any
re-run. Retiring that generation in an existing ledger is an operator step —
`python -m divergulent.classify.ledger supersede <ledger-path> llm-triage:<model> 1`,
the same module CLI named above — which supersedes those decisions and
re-queues their fingerprints. It is not targeted at `security`: `supersede`
keys on `(rule_id, version)`, so it retires the entire version-1 generation
that rule wrote and re-queues all of it for re-triage, once per model that
was used. `docs/workflow.md` says what that costs and how to size it first. The model-call boundary is
`call(system, user, *, model, schema=None) -> CallResult(text, usage)`: the
**static rubric is the cacheable `system` prompt** and the per-patch diff is the
`user` message, so the rubric is billed once per run and read from cache
thereafter (the rubric is relocated verbatim, so verdicts and the
`(model, prompt_version)` identity are unchanged). The default `claude_cli_call`
backend runs `claude -p --system-prompt <rubric> --tools "" --strict-mcp-config
--setting-sources "" --output-format json` (no new dependency,
subscription-billed) and parses the token-usage block + `total_cost_usd`. **Those
three flags are the cost lever**: a one-shot classification uses none of what
Claude Code injects by default — `--tools ""` drops the built-in tool definitions
(~17k tokens/call), `--strict-mcp-config` ignores local MCP servers, and
`--setting-sources ""` drops project/global `CLAUDE.md` + settings (~2.8k
tokens/call). Together they shrink each request from ~66k to **~640 tokens**
(rubric + diff as plain input, no wasteful cache writes) — API-level efficiency
on the subscription path, ~100× less input. `anthropic_call` sends the rubric as
a 1h-cached `cache_control` block. The driver sums each call's usage into a **Cost
& cache** report section (tokens, cache-hit ratio, reported + at-rates cost per
run and per patch). See [the triage-backend
plan](https://github.com/shakenfist/divergulent/blob/2a6040f66feadb07dc4dd00170d0b39349737829/docs/plans/PLAN-patch-classification-phase-04-triage-backend.md).
The ledger schema is now **v2**, adding a
`verified` flag on `decision`, reserved `signature`/`signed_by` columns for
signed human ManualDecisions (4e), and a `review_queue` worklist table. The
precedence is now `human > verified-llm > heuristic > unverified-llm`
(`verdict.decision_rank`) — an **unverified LLM guess never outranks a
heuristic** (no cry wolf), and only the adversarial pass (or a human) promotes
it. `triage_record.record_triage_result` records a `TriageResult` idempotently:
an `llm` decision keyed `decided_by='llm-triage:<model>'` (a model swap is a new
rule identity) / `rule_version=<prompt_version>` (a prompt bump is a new
version), `verified` set from the routing, the draft+verification kept as JSON
evidence, and a pending `review_queue` item for every `needs_human` result.
`python -m divergulent.classify.triage` (in `triage_driver.py`) triages a
bounded, prioritised slice (never the whole queue by accident) and surfaces
candidate deterministic rules for human approval. `python -m
divergulent.classify.risk` (in `risk.py`) is a **security-risk gate**: a cheap,
claim-blind LLM scores **every** carried patch's security risk on a coarse ordinal
(`none/low/elevated/high`) — the whole corpus, not just the residue, since a
settled `packaging` patch (a `debian/rules` hardening change) can still be
security-relevant — recorded as a supersedable `security-risk`
**observation** (`observed_by='risk-gate:<model>'` / `rule_version=`, the same
`(model, prompt_version)` provenance as triage). It is **advisory** — it feeds
priority (risk is the top component of the work-list and `review_queue.priority`,
so the scariest patches are triaged/reviewed first) but never the verdict, so it
needs no verify. A **security-safe cull** scores provably-benign patches (empty/
whitespace/comment-only, doc-only, translation/changelog) `none` with no LLM call
— narrower than the packaging category (a `debian/rules` hardening-flag change is
NOT culled). Default model Opus (bake-off: 100% recall / 0% false-alarm at
≥elevated vs Sonnet 73%/3%); the cull fires ~7% of the full corpus (mostly
doc-only). Diffs are **capped** before the gate (`RISK_MAX_DIFF_CHARS`, head only,
truncation recorded) and `oversized` patches are skipped entirely, so neither the
context-overflow error nor the giant-diff cost spikes recur. Measured cost is
~$0.02/Opus call (the ~600-token rubric is re-sent uncached every call), so the
whole-corpus pass is **~$1.0–1.2k of subscription quota, one-time** — dominated by
call-count, NOT diff size; the model (Sonnet ≈5× cheaper) / scope / rubric-caching
levers are the real cost dial. A third, **deterministic** axis —
`reviewability.py` — records each fingerprint's size tier
(`normal`/`large`/`oversized`, by changed-line count) as a `reviewability`
observation (`observed_by='size-rule'`) at `ledger build`/`record`; an `oversized`
patch (>5,000 changed lines) is not line-reviewable, so both LLM passes skip it and
the review UI buckets it. A fourth, also **deterministic** axis — `reach.py` —
records each fingerprint's **install-base** as a t-shirt size (`XS`–`XL`, a
`reach` observation, `observed_by='popcon-rule'`) from a pinned Debian popcon
snapshot (`popcon.py`, `python -m divergulent.classify.popcon <corpus_dir>` →
`corpus/popcon.sqlite`) joined against the source's binary names (the `.dsc`
`Binary:` field, captured into `package.binaries` on the corpus rebuild). Reach is
the MAX install count over the binaries of every source carrying the fingerprint,
bucketed relative to the snapshot's `max(inst)` anchor (resilient to t64/soname
renames). It enters priority as a **secondary key WITHIN the security tier** —
`risk_rank * 1e9 + reach_rank * 1e6 + occurrence`, bands non-overlapping so reach
**never crosses a risk boundary** — surfacing "security-impacting AND widely-run"
first; it is opt-in on a pinned snapshot and recorded only when a bucket changes
(no churn on count drift). See
the [security-risk gate](https://github.com/shakenfist/divergulent/blob/91f4a95469b8f6b5a26715b5a049bab5dbac0b29/docs/plans/PLAN-patch-classification-phase-04-risk-gate.md),
[reviewability axis](https://github.com/shakenfist/divergulent/blob/e09706093fee4c8b1cfedfa9dfe50861ccf3e5be/docs/plans/PLAN-patch-classification-phase-04-reviewability-axis.md)
and [reach axis](https://github.com/shakenfist/divergulent/blob/374e1f40411f0118991be5a71f00739ddd64f9c2/docs/plans/PLAN-patch-classification-phase-04-reach-axis.md) plans.
`cross_reference.py`
adds the **external** tier (`purity='external'`): it verifies the CVE/bug
references a patch *claims* against Debian's own bulk-pinned records — the Security
Tracker (`security_tracker.py` → `corpus/security_tracker.sqlite`) and the BTS
(`bts.py` → `corpus/bts.sqlite`, a gzipped `bug→source,status` TSV built weekly from
UDD `bugs ∪ archived_bugs` and hosted on the rolling `bts` prerelease — `bts` works
with no operator URL, `pull` gunzips transparently). A code-touching confirmed
CVE over the `unknown` residue settles a `security` decision with an
`input_snapshot` + `input_fresh_until` freshness horizon (re-verified past the
horizon, retracted when the tracker stops supporting it); a contradicted claim only
records a `claim-unconfirmed` provenance observation (a priority nudge below risk +
a review badge), never a category or malice verdict, and defers to any
high-confidence pure-content verdict. Opt-in on the snapshots
(`divergulent-classify security-tracker` / `bts`); ~10% of real-corpus patches carry
a reference (1.44% a CVE) — a scalpel. See
[the cross-reference
plan](https://github.com/shakenfist/divergulent/blob/91f4a95469b8f6b5a26715b5a049bab5dbac0b29/docs/plans/PLAN-patch-classification-phase-06-cross-reference.md) and
[its findings](https://github.com/shakenfist/divergulent/blob/2cae554ac6273bc1fc8c0c6bb5eebda83e45fdbc/docs/plans/PLAN-patch-classification-phase-06-findings.md).
`python -m divergulent.classify.review` (in `review.py`) is the local, interactive,
Sigstore-signed human tier. It has three subcommands: `review <ledger>
<corpus_dir>` drains the queue (showing a files-changed summary — per-file
added/removed counts, largest first — then each diff in its sources.debian.org
original-source context — fetched per touched file by the file's real path, not
the patch filename, with epoch-stripped version fallback, alongside the source
package(s) carrying the fingerprint — and authenticating to
Sigstore ONCE per session) and records a non-repudiable `kind='human'`
ManualDecision that tops the precedence; `requeue <ledger> <fingerprint>` sends
one fingerprint back for re-review (superseding its settled human verdict, kept
in history, and re-opening its queue item); `history <ledger>` lists recent
verdicts (including superseded ones) so a reviewer can reconsider a past call.
The LLM backends (default `claude -p`, optional Anthropic API) and the signing
are curation-side and injected, so the whole suite is offline; the actual
triage/review pass is the operator's budgeted step. See
[the LLM-triage
plan](https://github.com/shakenfist/divergulent/blob/e0cbdff8f14e12abad25493765cb31426bc3d351/docs/plans/PLAN-patch-classification-phase-04-llm-triage.md).


## The curation CLI

`divergulent-classify` (in `cli.py`, also `python -m divergulent.classify`) is the
**one front** for all of the above: it resolves a **data root** (`workspace.py`:
a `.divergulent` marker beside `corpus/`+`cache/`, discovered git-style via
`--data`/`DIVERGULENT_DATA`/walk-up) and **forwards** to each command's existing
module main with the ledger/corpus paths spliced in — so verbs (`status`,
`record`, `triage`, `risk`, `review`, `web`, `report`, `requeue`, `history`,
`popcon`, `security-tracker`, `bts`, `export`, `import`, `bundle`, `init`) take no
paths (`record` re-applies the deterministic rules to the
existing ledger — the recurring "I changed a rule, re-apply it" pass; `popcon`
pulls the reach axis's install-base snapshot into `corpus/popcon.sqlite`,
`security-tracker` and `bts` pull the CVE/bug snapshots into
`corpus/security_tracker.sqlite` / `corpus/bts.sqlite`, all **corpus-only**,
needing no ledger; `export`/`import` serialise the ledger to/from
the committed JSONL source of truth and `bundle` builds the publishable bundle —
the publish path below; `import` **creates** the ledger, so it needs none
to pre-exist; the one-time corpus/`build` steps stay
longhand, as they create the root's contents). It guards the forgetful operator: a missing ledger or a not-a-root cwd is a
clear error not a crash, and a **stale published cache** is loudly flagged before
data-consuming verbs. `status` is the one-screen orientation (residue, categories,
risk distribution, pending review, cache age); `report` prints the ledger's own
markdown summary (`verdict.render_report`) — verdict/queue/superseded headline
counts, then breakdowns by category, by deciding rule, and by observation detail.
`report` predates `status` and `status` has superseded it for day-to-day
orientation; what `report` still gives that `status` does not is the per-rule and
per-observation-detail breakdown, useful for auditing which rule or LLM pass
produced today's ledger. The old `python -m
divergulent.classify.<x>` forms still work. See
`docs/plans/PLAN-curation-cli-ergonomics.md`.

This page describes how the pipeline is *built*; for the recurring operator loop —
which verb to run in what order, how often, what each one costs, and what CI
already does on a schedule — see
[the classification runbook](classification-runbook.md).


## Publishing the bundle

`export.py`/`classification_bundle.py`, plus the client half, publish the
curation work. The load-bearing decision is **provenance**: the divergence cache
is a pure function of the archive (CI regenerates it), but the classification
ledger embeds irreproducible human + verified-LLM verdicts, so it is the **source
of truth** and reaches CI as a **committed JSONL export** — never the sqlite
(binary: unreviewable diffs, unmergeable, bloats git). The export is a *directory*
of compact JSONL (null columns omitted), with the two big append-only tables
(`decision`, `observation`) **sharded by ISO week** (`observation-2026-W27.jsonl`)
so no file crosses GitHub's 100 MB limit as the ledger grows without bound
(append-only: supersessions keep old rows); the small tables are whole, and a
`manifest.json` lists the shards. The bucket was the calendar month until
2026-08, when one month's observations reached 51 MB — past GitHub's 50 MB push
warning; the week keeps the largest shard near 20 MB at current volume. Moving
that bucket is a **one-time whole-directory re-shard**: `write_export` clears
every `*.jsonl` before writing, so the first weekly export deletes every monthly
shard and adds a weekly one, and because a month's rows split across ~4-5 weeks
the new blobs genuinely differ — git cannot dedupe it as a rename, so it adds a
second full copy of the ledger's bytes to history for good. Commit it as a
standalone "re-shard the ledger export" commit with no verdict changes: the diff
is full-ledger churn that cannot be reviewed line by line, and real verdicts
mixed into it are invisible. Every operator of the reviews repo must upgrade
before their next export — an older checkout exporting into the same directory
rewrites it back to monthly names and churns the whole directory again.
`export.py` serialises every table verbatim (ids preserved, so verdict precedence —
which tie-breaks on `decision.id` — survives) and rebuilds a faithful sqlite via
`ledger.create_schema`; the round-trip (`import(export(L)) == L`, byte-deterministic,
idempotent) is the trust anchor. The operator's `export → commit → push` is the **sole human-in-the-
loop publish gate** — the diff is a reviewable "here are the verdicts I just added"
— with no auto-created PR. `classification_bundle.py` mirrors `bundle.py` (a single
gzipped, key-sorted JSON document, `schema`/`entry_schema`-versioned) and projects
the ledger down to a **lean** fingerprint→verdict map: category + risk/reach/
reviewability axes + a short provenance reason + the deciding rule, but **no raw
LLM evidence** (that stays auditable in the export). CI builds it from the export
(`tools/build-classification.sh`, pure Python — no archive/deb-src), signs it
keyless (reusing `tools/sign-bundle.sh`) and publishes to the rolling
`classification` release (`tools/publish-classification.sh`,
`.github/workflows/build-classification.yml` — a daily schedule that publishes,
like the cache; the human gate stays the export commit/push into the reviews
repo). The **client** pulls it (`cache
pull-classification`, signature-verified against `verify.CLASSIFICATION_SIGNER_IDENTITIES`,
no spot-check — a verdict has no live oracle), and `show` joins it by hashing each
patch body it already fetched (`PatchDetail.fingerprint`, the same normalised-diff
key; hashing ≠ classifying) to render the per-package breakdown + per-patch "why".
The classify import chain the client now pulls in is stdlib-only, so the minimal
install stays minimal. The bundle *grows* as review settles the residue —
re-publishing just enriches it. See
[the bundle plan](https://github.com/shakenfist/divergulent/blob/4b9e4e4813cc94ba808073b110d2d51783febb07/docs/plans/PLAN-patch-classification-phase-05-bundle.md).

## The review web app


`python -m divergulent.classify.review_web` (in `review_web.py`) is a **local
web UI over the same review machinery** — it reuses `build_review_context` and
`record_review_verdict` verbatim, so a web verdict is **byte-identical** to a CLI
verdict and the two front-ends are interchangeable against one ledger. It adds
the slices the linear queue cannot: review **by category**, **cherry-pick by
fingerprint or package**, and an **audit/spot-check view** over settled patches not in the
queue (the derived `current_verdict`, filtered by category and provenance) to
check a deterministic rule and **re-queue** a misfire via `requeue_one` (records
no decision). The queue worklist keys category off the **LLM draft**; the audit
view keys it off the **derived verdict** (the rule's category for rule-classified
patches). It also adds **signed reviewer notes** — append-only, free-text human
annotations on a fingerprint (a third ledger entry type, neither decision nor rule
observation, in an OPTIONAL `note` table that existing ledgers gain via
`ensure_note_table` with no rebuild). A note is signed with the SAME session signer
the verdicts use (`record_note` over `canonical_note`), shown WITH its signer
identity + signature, indicated by a worklist count badge, and never enters the
published bundle. Flask + Jinja2 (autoescaping) are behind the optional **`review`
extra** — `pip install divergulent[review]`, or `[review,verify]` to sign — off
the default scan/report install; it binds **loopback only**, has no auth, is
single-user, and is never run in CI or by clients. Binding loopback is not on its
own enough, because a page in the operator's browser can post to a local server
across origins: every request must also carry a `Host` naming this app (so a
rebound DNS name cannot read the queue), and every state-changing one must carry
this app's `Origin` — scheme, loopback name **and the bound port exactly**, since
a page on another local port is another server — plus a per-process token in both
a `SameSite=Strict` cookie and the form itself. The practical consequence for the
operator is that a tab left open across a restart submits into a **403 page**
rather than a stale process — reload it and the verdict goes through. The other
consequence is for **SSH port-forwarding**: the port the browser sends must be the
port the app was told it is bound to, so `ssh -L 9000:127.0.0.1:8765` sends
`Host: localhost:9000` and is refused with a message about DNS rebinding that does
not describe the situation. Forward the port to itself (`ssh -L
8765:127.0.0.1:8765`), or start the far side with `--port 9000` so the two agree.
Relaxing the check is not the answer — tolerating an unexpected port is what the
rebinding defence exists to prevent. Handlers
test offline through Flask's test client (injected fake `fetch`/`signer`, temp
ledger; no socket). See
[the review web-app
plan](https://github.com/shakenfist/divergulent/blob/e0cbdff8f14e12abad25493765cb31426bc3d351/docs/plans/PLAN-patch-classification-phase-04-review-web.md).

