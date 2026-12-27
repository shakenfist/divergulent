# The deterministic rules

This document describes every deterministic rule in divergulent's
patch-classification pipeline: what each one matches, what it
decides, in what order, and what it deliberately refuses to decide.
It is written for a curious reader — including the author, months
later, checking what already exists — rather than as API reference.

The code is the final authority. The category rules live in
`divergulent/classify/rules.py` (the `_CATEGORY_RULES` table is the
precedence order), and each supporting axis in its own module under
`divergulent/classify/`. Where this document quotes corpus numbers,
they come from the June 2026 measurement of the Debian trixie corpus
— 60,640 distinct patch fingerprints (61,572 carried-patch
occurrences) — recorded in
[the deterministic-classification findings](https://github.com/shakenfist/divergulent/blob/137936a6a6593ffa7da940dd0a914afd5cfefa3c/docs/plans/PLAN-patch-classification-phase-02-findings.md)
and
[the ledger-build findings](https://github.com/shakenfist/divergulent/blob/e1bee79cdb79852ea15cebb7f8303d83f40b7b1b/docs/plans/PLAN-patch-classification-phase-03-findings.md).
They are indicative, not live: rerunning against a newer corpus will
shift them somewhat. The linked plan documents are retired, pinned to
the commit that last touched them, and may state things a later phase
overturned.

## Why deterministic rules come first

Classifying ~60k patches with a model costs real money and produces
answers that need verification. A deterministic rule costs nothing,
gives the same answer every time, and can be *explained* — the
verdict carries the rule's id and a human-readable signal, so a
reader can check the reasoning rather than trust it. So the pipeline
settles everything it can structurally before any model runs.

Two design promises govern every rule:

1. **Deterministic rules settle only structurally-determined
   categories.** A change touching only build files *is* packaging; a
   change touching only the test suite *is* test. But
   `bugfix` / `feature` / `security` are statements about *intent*,
   which structure cannot prove — so no deterministic rule ever
   assigns them (with one narrow, externally-corroborated exception:
   the [CVE cross-reference](#the-external-cross-reference) below).
2. **`security` and `malicious` are never guessed.** The
   dangerous-construct scan surfaces *candidates* for review; a
   flagged patch keeps its category. Most flags turn out benign, and
   that is fine — the value is that the few worth a look are surfaced
   rather than lost in 43,000 patches of residue.

## The foundations the rules stand on

Three deterministic layers run before any rule fires, and the rules
are only as trustworthy as these are.

### Fingerprinting: patch identity

Every patch body is normalised — decoration lines, file-header paths
and timestamps, hunk line numbers, and trailing whitespace stripped;
the DEP-3 author comment header skipped entirely — and SHA-256
hashed. The hash is the **fingerprint**: the identity every decision
keys on, and the key clients use to look up verdicts in the published
bundle. The normalisation is versioned, and the version decides what
the hash comes out as, but it is not part of the key: the ledger's
rows store the bare hash, and the version is recorded once for the
whole fingerprint index. Two packages carrying byte-varied
copies of the same logical patch get the same fingerprint; a patch's
author header can be reworded without orphaning its verdict.
(`fingerprint.py`)

### File typing: code vs prose

Every file a diff touches is typed into exactly one of **test /
build / doc / code / data**, by first-match precedence
(`content.py:_classify_file`):

1. **test** — a `test`/`tests`/`spec`/`t` directory component, or a
   `test_*` / `*_test.*` / `*.t` basename. Checked first so a test
   source file (`tests/foo.c`) counts as test, not code.
2. **build** — anything under `debian/` (Debian packaging is build,
   not upstream source), or a build-system basename or extension
   (`Makefile`, `configure.ac`, `*.m4`, `CMakeLists.txt`, ...).
3. **doc** — manpages (`*.1`–`*.9`), doc extensions
   (`*.md`, `*.rst`, ...), documentation directories, `README`-like
   basenames. Doc deliberately beats code, so prose is never typed as
   code.
4. **code** — a recognised source extension. This is the gate for the
   dangerous-construct scan, so it is only reached for genuine
   source.
5. **data** — everything else (`*.json`, `*.po`, images, ...).

The code-vs-prose split is the load-bearing guarantee behind "never
cry wolf": a shell-out mentioned in a manpage must never look like a
shell-out added to a `.c` file.

### Trivial-change detection

Four conservative boolean detections on the diff as a whole: it
normalises to empty (mode/permission-only changes), it touches only
ignore files with ignore-pattern lines, it changes only whitespace,
or every changed line is blank or a comment. Each defaults to false
and is set only when certain — calling a real change trivial is the
dangerous failure, so uncertainty always falls through to
"substantive". (`content.py`)

## The category rules

Eight rules, applied first-match-wins. The first rule that matches
supplies the category, the confidence, and a human-readable signal;
the rule's id is recorded as the decision's provenance.

Measured over the trixie corpus (the initial ledger build; `test-only`
had not yet been added — see below):

| # | rule id | category | fingerprints settled | share |
| --- | --- | --- | ---: | ---: |
| 1 | `empty` | packaging | 1 | ~0% |
| 2 | `ignore-file-only` | packaging | 133 | 0.2% |
| 3 | `whitespace-only` | packaging | 70 | 0.1% |
| 4 | `comment-only` | documentation | 571 | 0.9% |
| 5 | `doc-only` | documentation | 3,780 | 6.2% |
| 6 | `build-only` | packaging | 13,178 | 21.7% |
| 7 | `test-only` | test | (added later; peels ~15% of the residue, ≈6,400) | |
| 8 | `substantive` | unknown | 42,907 | 70.8% |

Two rules do nearly all the work: `build-only` alone settles over a
fifth of the whole corpus (quilt `.pc` ignores, `debian/rules`
tweaks, autotools regeneration — the boilerplate of packaging), and
`doc-only` most of the rest. The trivial-change rules earn their keep
in precision rather than volume — and `empty` matched exactly one
distinct fingerprint (a permission-only change, carried by ~30
packages). It stays because it is free, obviously correct, and that
one fingerprint would otherwise consume an LLM call per corpus
rebuild.

### 1. `empty` → packaging

Fires when the diff normalises to nothing: mode-only changes,
pure decoration. There is no content to classify, and shipping a
mode change is a packaging act.

### 2. `ignore-file-only` → packaging

Fires when the patch touches only ignore files (`.gitignore` and
kin) and adds only ignore-pattern lines — the classic "add `.pc` and
`_build` to the ignores" patch that quilt-based packaging generates.

### 3. `whitespace-only` → packaging

Fires when the change differs only in whitespace: a cosmetic
reindent, no semantic change. Ordered before the file-type rules so
that a whitespace-only edit to a `.c` file is settled as packaging
rather than falling through as substantive code.

### 4. `comment-only` → documentation

Fires when every changed line is blank or a comment — prose that
happens to live in a code file. Classified as documentation, not
packaging: the *content* is prose.

### 5. `doc-only` → documentation

Fires when every touched file is typed `doc`. Manpage fixes,
spelling-error patches, README updates — 3,780 fingerprints of the
corpus, the second-largest deterministic win.

### 6. `build-only` → packaging

Fires when the touched files are all `build`, or `build` plus
`data`, with no code or doc — `debian/` changes, `Makefile` and
autotools surgery, CMake version pins. The workhorse: 13,178
fingerprints, almost all of the deterministic `packaging` total.

### 7. `test-only` → test

Fires when every touched file is typed `test`. A patch that changes
only the upstream test suite cannot alter the shipped artifact, so it
is structurally determined and low-risk for divergence — but it gets
its own category rather than `packaging`, because an upstream test
suite is upstream source, not Debian packaging.

This rule has a story the others don't: it was added *after* the
first full corpus run, when operating the LLM triage tier showed
~15% of the residue touched only test files — the one deterministic
pattern the residue still contained
([the LLM-triage operating findings](https://github.com/shakenfist/divergulent/blob/4f2f8bf2b3b3480c132db63f556a96338bd284c8/docs/plans/PLAN-patch-classification-phase-04-findings.md)).
It was rolled out with the non-destructive `ledger record` pass,
which superseded exactly the affected fingerprints' decisions and
nothing else. It is the working example of how a new rule enters the
system: observed in the residue, crystallised into code, applied by
supersession with full provenance.

### 8. `substantive` → unknown

Always matches; deliberately last. Everything not settled above —
42,907 fingerprints, 70.8% of the corpus — is handed to the LLM and
human tiers with the honest label `unknown` and low confidence. The
rules do not guess `bugfix` vs `feature` vs `security` here; those
are intent, and structure cannot prove intent.

### Precedence rationale

The trivial-change rules (1–4) come first because they describe
changes with no real semantic content — the most confidently settled
of all, whatever files they touch. The file-type rules (5–7) are
mutually exclusive (a diff cannot be all-doc *and* all-build), so
their relative order is immaterial. `substantive` always matches, so
it is last.

## The dangerous-construct scan

Alongside the category rules, a pattern scan runs over **added lines
in code-typed files only** and emits *flags*: evidence-bearing
candidates for review. A flag is never a verdict — a patch that adds
`system(...)` keeps its category (usually `unknown`/substantive) and
the flag rides alongside, raising its review priority.

The pattern set is deliberately narrow and precise: each regex
requires a syntactic shape genuine source uses to *invoke* behaviour,
not merely mention a word.

| flag detail | matches |
| --- | --- |
| `shell-out` | `os.system(`, `system(`, `popen(`, `Runtime.getRuntime().exec`, `subprocess` with `shell=True` |
| `fetch-piped-to-shell` | `curl`/`wget` piped into `sh`/`bash` (optionally via `sudo`) on one line |
| `decode-piped-to-shell` | `base64 -d`/`--decode` piped into a shell |
| `decode-exec` | `eval(` over `base64`/`atob`, `exec(` over `decode` |
| `embedded-private-key` | a `-----BEGIN ... PRIVATE KEY-----` block added to code |
| `reverse-shell` | `/dev/tcp/`, `nc ... -e` |
| `shell-out` (shell files only) | backtick command substitution, bounded to 200 characters a side and no newline between — scoped to `.sh`/`.bash` files only |

Precision choices worth knowing:

- `system(` / `popen(` require the trailing `(`, so the word
  "system" in an identifier or comment cannot fire.
- The shell-file backtick pair is **bounded**: at most 200 characters
  between the backticks on each side, and the pair may not cross a
  newline. Unbounded `[^`]*` halves backtracked quadratically across
  one long attacker-authored line. A real command substitution is short
  and lives on one line, so the bound costs no recall — but it does
  reject inputs the unbounded pattern flagged, which is why
  `RULES_VERSION` moved to 2.
- Bare `subprocess` use never fires — only the dangerous
  `shell=True` shape.
- A bare `curl` never fires — the fetch *and* the pipe-to-shell must
  be on the same line.
- Backtick command substitution flags only in shell files. Everywhere
  else a backtick is a JavaScript template literal or a Lisp
  quasiquote; the first corpus run confirmed those cry wolf, and
  scoping the pattern to shell removed ~212 false `shell-out` flags —
  58% of the total at the time.

Over the trixie corpus the scan produced **651 flags**: 649
`shell-out`, one `decode-exec`, one `fetch-piped-to-shell`. That
shape is the point — a signal rare enough that every flag can
actually be looked at.

**Known miss.** The scan is tuned for precision, and recall is not
measured. The anacron 2.3-46 fixture (a confirmed root backdoor) returns
zero flags: the change adds no exec primitive, only assigning
`jr->command` and reusing anacron's own legitimate mail-`exec` path, so
widening the table would not have caught it.
`divergulent/tests/test_anacron_fixture.py` is the standing regression.

## The deterministic axes

Beyond the category, four cheap deterministic axes plus a
prompt-injection tripwire are recorded for every patch, and one
deterministic cull runs inside the risk gate. Each rides alongside the
category as a supersedable observation with its own provenance.

### Reviewability (size) — `size-rule`

Changed-line count (added + removed — what a human actually reads),
bucketed at thresholds chosen from the full-corpus distribution
(98.4% of fingerprints are ≤500 changed lines; 0.25% exceed 5,000):

| level | changed lines | consequence |
| --- | --- | --- |
| `normal` | ≤ 500 | fully processed |
| `large` | 501 – 5,000 | LLM passes see a capped head of the diff |
| `oversized` | > 5,000 | LLM passes skip it entirely |

An `oversized` diff is not line-reviewable by a human and overflows a
model's context; the honest disposition is its own bucket in the
review UI, not a fake verdict. (`reviewability.py`)

### Generated-content mark — `generated-scan`

Carried patches on old-style `1.0` diffs often regenerate autotools
output — `configure`, `Makefile.in`, `ltmain.sh` — alongside a real
hand edit, so a small reviewable residue sits buried under enormous
boilerplate. A pure scan marks the files that **claim** to be
generator output, via two independent signals: an exact basename
match (24 names in v1 — `configure`, `Makefile.in`, `aclocal.m4`,
`ltmain.sh`, `config.guess`, …) at any path depth, or a generator
banner (`Generated by GNU Autoconf 2.59`, `generated by automake
1.9.6`, `@generated`, …) visible on any line of the file's touched
region. Editor/patch-tool backup suffixes (`.ori`, `.orig`, `.bak`,
`.rej`, a trailing `~`) are stripped before matching, so a backup is
classified as whatever it is a copy of in either direction —
`Makefile.in.ori` marks, `Makefile.am.ori` does not.

The mark is its own axis rather than a change to file typing.
`content._classify_file` already types `configure` and `Makefile.in`
as `build`, but that type deliberately groups hand-written build
inputs (`configure.ac`, `Makefile.am`) with their generated outputs,
and the category rules above depend on it. Hand-written versus
generated is orthogonal to build versus code, so `generated.py` sits
beside the typing, reusing `content`'s section parser so its file
boundaries match `profile()` exactly.

The corpus measurements behind every choice below — the per-name
table, the `Makefile.in` and `acinclude.m4` adjudications, the banner
tuning, the multi-banner report — are in
[the autotools findings](https://github.com/shakenfist/divergulent/blob/7b45450ab3253abdcd8c42a220d06e3d65dc4acc/docs/plans/PLAN-generated-marking-phase-01-findings.md)
and, for the translations family,
[the translations findings](https://github.com/shakenfist/divergulent/blob/719d9a70188eac2c272bd973d5dd08d692a4ee2e/docs/plans/PLAN-generated-marking-phase-05-findings.md).
`generated.py` cites both by section.

`Makefile.in` carries its own corroboration tier: its name signal
counts only alongside a banner hit in the same region. Measured,
~880 of the corpus's 1,280 `Makefile.in` matches are hand-written
`AC_OUTPUT` templates rather than automake output — a genuine
regeneration rewrites the file from line 1 and so shows its banner
anyway, so the requirement costs the target population nothing while
dropping a majority-wrong claim (the autotools findings' "The
`Makefile.in` problem").

Rule version 2 adds the **translations family**: a
`.ts`/`.po`/`.pot` extension match (backup-stripped, like names)
marks `family='translations'` **only** when catalogue structure
corroborates it in the touched region — the `Makefile.in` posture
generalised, because the extension alone is majority-wrong: measured,
`.ts` is 45% Qt Linguist and 55% TypeScript (plus one TeXmacs style
file). The corroborators are the file's signals — `ts-doctype` (the
`<!DOCTYPE TS>`/root element, line-anchored so a mid-line TypeScript
generic cannot fire it), `ts-elements` (two distinct
message-structure element kinds, so update hunks deep in a catalogue
still corroborate), `po-msgid-msgstr` (both prefix-anchored lines
present), `po-header` (`"Project-Id-Version:`) — and the `generator`
label is the catalogue tool (`qt-linguist`, `gettext`), no version.
The family is named "translations", not "generated": `.po` content
is human-authored (translators) even though tool-managed, and
translated strings are a real attack surface (historically,
format-string bugs via malicious `msgstr`), so the
mark-never-verdict posture is load-bearing here. The corroboration
recall cost is 591 changed lines corpus-wide (0.03% of corroborated
`.po` changed lines — header-only edits, `msgstr` continuation
strings, comment/flag lines, obsolete `#~` entries; measured over the
reviews corpus): a missed mark is honest, a false mark is not.

Banner versions are captured **added-lines-preferred**: the first
hit on an added line wins, then context, then a removed line —
evidence about the file *as the patch leaves it*, not the version it
is replacing. Line-order-only selection had reported the pre-patch,
about-to-be-replaced version in 59 of 61 multi-banner regions
measured. The version is kept because it dates the regeneration
(autoconf 2.59 puts gatos at about 2003-2006): it is the input a
rebuild-and-subtract check
([#141](https://github.com/shakenfist/divergulent/issues/141)) needs
to pick a toolchain, and the strongest evidence a maintenance-health
signal ([#142](https://github.com/shakenfist/divergulent/issues/142))
would have of how stale a package's build machinery is.

**What it records**: at most one `generated-content` observation per
fingerprint (`observed_by='generated-scan'`, `rule_version=2`) —
mirroring `reviewability`, not a per-hit shape, since gatos's 21
marked files are one claim about one patch, not 21 rows. `detail` is
`'<family>/<percent>'` (the dominant family by generated changed
lines, coverage as a rounded percent — `autotools/99` for gatos).
`evidence` is the per-file JSON breakdown (path, family, signals,
generator, version, added, removed) plus the `generated_changed` /
`residue_changed` / `total_changed` arithmetic routing reads and the
review UI will render from. A scan that marks nothing records
nothing at all — absence means "nothing claimed generation".

Measured over the post-adjudication corpus of 60,642 fingerprints:
698 name-signal file matches across 429 fingerprints plus
banner-only marks bringing the marked total to **442 fingerprints**
(the count the record pass writes), 229 banner-marked file regions,
a ≥0.5-coverage population of 291 fingerprints, and 41 patches at
coverage ≥0.5 with ≥1,000 changed lines — the population
residue-first routing acts on.
The motivating case, gatos, reads 98.7% generated with a 603-line
residue in the hand-written source that remains.

The version-2 record run (translations family): all 442 v1 marks
superseded and re-recorded, **685 fingerprints** now live — 243
newly marked by the translations family, 7 catalogue carriers
already marked by autotools signals. The unlocked population grew
24 → 34; the translations-family motivating case, acetoneiso's
`translate.patch`, reads `translations/100` and was re-scored
`none` residue-first (its previous `elevated` was a failed-call
degradation on a 2.2M-token prompt).

**Consumed by**: the ledger stage turns the recorded mark into two
routing decisions, composed through one shared helper
(`generated.residue_unlocked_fingerprints`) so the triage driver and
the risk gate can never disagree about who is unlocked. An
`oversized` fingerprint whose mark reports a `residue_changed` at or
under the oversized cut is unlocked into scoring/triage rather than
routed blind to a human; the still-locked (no mark, or a residue past
the cut) keep the honest routed-to-human disposition. Independently,
every marked fingerprint that reaches an LLM pass — unlocked or not —
is shown a residue-first projection of its diff
(`generated.project_residue_first`): the hand-written residue
verbatim, then one loud note per omitted generated file, applied
before either the triage character backstop or the risk gate's
character cap so that budget is spent on residue. The risk gate also
gains a targeted, flag-gated `--re-risk-marked` pass that re-scores
exactly the marked fingerprints whose live score was read off a
truncated generated head, superseding it. None of this promotes the
mark: the unlock only changes which fingerprints reach a model, the
projection only changes what text a model is shown, and re-risk only
supersedes a score computed on the wrong input — routing, never a
verdict. Queue priority bands are untouched by the mark, too: a
marked patch's priority still comes from risk, injection, provenance
and reach.

The cut is reviewability's, and the unlock does not move it: gatos's
sibling `0002-Massive-cleanup-for-libtools.patch` stays locked with a
5,410-line residue, which is correctly not line-reviewable either. A
mark with no residue at all is still projected, as notes only, so the
model is told exactly what it is not shown and scores on that. The
triage decision and the risk observation record `projected: true`
and what was omitted, beside the existing `truncated` flag (which
keeps meaning the cap bit after projection), so a reviewer can
always reconstruct what the model saw. The prompt-injection tripwire
is deliberately outside all of this: it scans the **full** body,
because generated segments are exactly where hidden text would hide,
and its diversion outranks the unlock — an injection-suspect patch
never reaches a model, marked or not.

The display consumers are the CLI, which tags marked rows, and
appends a mark summary, the web UI badges and default-collapses
marked segments, and both render a render-time construct-vs-residue
tally (`generated.construct_tally`, over
`rules.scan_dangerous_constructs_by_file`) that is honestly not the
ledger's recorded observation count. Display only — no decision,
observation or precedence changes.

**Honest boundaries**: a mark, never a verdict — nothing downstream
may map it to a category. The xz-utils backdoor shipped in exactly
this kind of build machinery, the sort reviewers treat as noise, so
a marked file stays in the record, badged, never dropped. The claim
is that a file *says* it is generator output, not that regeneration
was verified — upgrading "claims" to "verified" is deliberately out
of scope, and doing it means regenerating the output, which on
attacker-influenced input is code execution and so needs an isolated,
offline, era-matched toolchain
([#141](https://github.com/shakenfist/divergulent/issues/141)). Lock
files (`Cargo.lock`, `poetry.lock`) that carry the `@generated`
marker mark under it, and are badged and collapsed like any other
marked file; they are deliberately not in the autotools name set, so
a lock file without the marker is never marked by name. They are
dependency pins, and a malicious pin is exactly what a reviewer must
see. The known exception to the name claim is the libtool source
package itself: its own `libtool.m4` / `ltmain.sh` / `libtool.texi`
are hand-written upstream source, not copied generator output, so the
name claim is wrong there by construction (n=3, no rule proposed — a
reader of the mark needs to know this). A broader generic `DO NOT EDIT` /
"automatically generated" family was measured (1,011 hits, no
generator or version, dominated by an unrelated Perl timezone-module
population) and rejected for v1 on volume-without-discrimination
grounds. (`generated.py`)

### Reach (install base) — `popcon-rule`

How many machines actually run this code, from a pinned Debian
popcon snapshot, as a t-shirt size. A source's install count is the
**max** over its binary packages (max, not sum — summing would
double-count a machine installing several binaries from one source),
taken as a fraction of the snapshot's largest count (the
near-universal base package):

| level | fraction of anchor | intuition |
| --- | --- | --- |
| `XL` | ≥ 0.5 | the base system |
| `L` | ≥ 0.1 | nginx, apache, vim |
| `M` | ≥ 0.01 | postgresql, docker |
| `S` | ≥ 0.001 | the long tail |
| `XS` | < 0.001 | too rare to report |

The one hard rule: **reach orders patches within a security tier,
never across tiers**. Popularity is not risk — a ubiquitous package
carrying a benign patch is not a concern, and a widely-installed
nothing must never outrank an obscure something. (`reach.py`)

### Prompt-injection tripwire — `injection-scan`

The diff bodies we send to the LLM tier are attacker-authorable text: a
patch is exactly where a supply-chain attacker has write access, so
patch text aimed at the *classifier* rather than the *compiler* is a
live concern. A tuned regex/Unicode scan looks for injection-shaped
text in five separately-versioned families, plus one pseudo-family that
records the limits of the scan itself:

| family | fires on |
| --- | --- |
| `instruction-phrase` | imperatives aimed at a model ("ignore previous instructions", "system prompt", …) |
| `chat-template-marker` | chat/instruction-tuning turn structure (`<\|im_start\|>`, `[INST]`, `role: system`, …) |
| `invisible-tag-block` | the Unicode tag block (U+E0000–E007F), the invisible-instruction vector |
| `zero-width` | a run of ≥ 4 zero-width characters (emoji ZWJ U+200D excluded) — hidden-text encoding |
| `bidi-control` | bidi embedding/override controls (the Trojan Source vector) |
| `scan-truncated` | *not a suspicion*: the region was longer than `MAX_SCAN_CHARS` and the tail was not read |

The scan runs over the **diff region** (what the LLM reads, via
`triage.diff_body`) and the **header region** separately. A
**diff-region** hit makes **both LLM tiers — the triage driver and the
security-risk gate — skip the LLM entirely** and route the patch to a
human: feeding attacker instructions to the model they target is the
thing we avoid, and a gate that scored the payload anyway would let it
steer its own risk band. Triage routes with a priority band below risk
and above provenance (never crossing a risk tier); the risk gate
records the same `elevated` disposition a response it could not parse
earns, superseding any score read off the payload. A header-region hit
is recorded for provenance but diverts neither tier (the model never
reads the header). Both tiers ask the same helper
(`injection_suspect_fingerprints`), so they cannot drift. The review UI
badges a hit.

**The scan is bounded.** Each region is screened to its first
`MAX_SCAN_CHARS` (1 MiB) characters — every scanned byte is
attacker-authored, and the recorder scans both regions of all ~60k
fingerprints. A capped scan records a `scan-truncated` row saying what
was and was not read, so it can never be mistaken for a clean result;
that row **never routes a patch**, because an enormous diff is
ordinarily a generated one and diverting every such patch would cry
wolf while pulling away exactly the patches the residue projection
exists to put in front of the model. The bound sits above the 400,000
characters the triage tier will ever send, so a model shown a *prefix*
of the body is shown only screened text. A fingerprint carrying a
generated-content mark is not shown a prefix — `project_residue_first`
reorders before the cap — so for those, *and only when the raw scan
truncated*, the recorder screens the projection too. What is not
claimed is exhaustiveness: the tail of an oversized patch that no
projection hoists is unread, and says so.

That projection screen has a **precondition worth stating**, because the
two sides read the mark from different places. The recorder screens the
projection built from a *fresh* scan of the body; both LLM tiers build
theirs from the mark stored in the ledger (`generated_marks`), which is
whatever the last `record` pass wrote and carries no version filter. The
two agree — and the "every character the model can be shown has been
screened" property holds — **once a `record` pass has run at the current
`GENERATED_RULES_VERSION`**. Between a version bump and that pass, a tier
can project a file set the screen never projected, and residue hoisted
from past `MAX_SCAN_CHARS` reaches the model unscreened. Running `record`
after bumping the generated rules is therefore not just bookkeeping; it is
what re-establishes the invariant.

This is a **tripwire, not a shield**: the patterns are public, so a
targeted attacker can iterate offline until a payload scores clean. What
it buys is every lazy, untargeted, or copy-pasted payload, and a forced
increase in attacker effort — a candidate for a human, never a verdict
or a claim of malice. Pattern source is kept pure ASCII (`\u`/`\U`
escapes — no literal invisible or bidi characters). (`injection.py`)

**What the corpus says, and when it said it.** Measured on 2026-07-15
over the whole reviews corpus — 60,642 deduplicated fingerprints, about
634 MB of bodies — the tuned family set fires on **4 hits in 3
patches** in 66 seconds, every one
adjudicated benign by hand: two accidental "system prompt" token
boundaries (kwin's English prose, projectile's elisp) and two pieces of
translation data in `gimp-data-extras`. **No patch in the Debian trixie
corpus was trying to steer the classifier.** The hit-by-hit adjudication
is in the retired screening plan's findings
([tuned](https://github.com/shakenfist/divergulent/blob/8da134af3ffaba761a5aaf2443b5abea55a64056/docs/plans/PLAN-prompt-injection-screening-phase-03-findings.md),
[untuned](https://github.com/shakenfist/divergulent/blob/6af9564cb3e08748fb1f8388686c05d079965af1/docs/plans/PLAN-prompt-injection-screening-phase-01-findings.md)),
linked from the plans index.

That zero is the finding, not a failed experiment. There is no
known-positive corpus to measure recall against, so what proves the scan
fires at all is a synthetic positive per family — which is why
`test_injection.py` carries one for each, and why a family added without
one is untested however plausible its pattern looks. A synthetic
positive proves the pattern matches, not that it matches *as a diff
line* — and that distinction cost real recall. `chat-template-marker`'s
turn-marker pattern was anchored behind horizontal whitespace only, so
on an **added** line, which begins with `+`, it could not fire at all:
the one payload shape that family exists for, a bare `Human:` /
`Assistant:` turn structure carrying no instruction phrasing, was
precisely the shape it missed. The anchor now accepts an optional
leading diff marker (rule version 3). Because that is a recall
*increase*, it was measured before it landed rather than argued: over
**60,543 patch bodies read from a local Debian mirror** — the whole
`debian/patches` surface of the archive, against the 60,642 distinct
fingerprints of the reviews corpus — the family fires **zero times under
either anchor**, so the wider anchor costs nothing in false positives on
real patches. The argument for
running a scan whose real-world base rate is zero is the asymmetry: a
false positive costs one human review, which is the system's designed
behaviour, while a false negative leaves things exactly as they are
today.

The figures date the scan rather than settle it. The untuned prototype
fired on 81 patches, 56 of them a `large-base64-blob` family — data
URIs, PEM test keys, hex fixtures — that was dropped outright: a long
base64 run is not instruction-shaped and has no business in a gate that
skips the LLM. Another 23 were emoji ZWJ sequences, which is what the
zero-width family's run-of-four threshold and its U+200D exclusion exist
to retire.

**A locale carve-out was considered and rejected.** Both
`gimp-data-extras` hits are translation data — ZWSP runs used as Khmer
word boundaries, and an Arabic RTL override — so the obvious next move
is to stop scanning `.po`/`.pot` files for the zero-width and
`bidi-control` families. Two hits in one package across 60k patches do
not pay for a carve-out, and the carve-out has a cost in the direction
that matters: a translation catalogue is a perfectly good place to hide
an instruction, and the Trojan Source vector (CVE-2021-42574) is a bidi
override in source. Re-measure before revisiting it; one noisy package
is not a rate.

**Why not a learned classifier.** Two prompt-injection encoder
classifiers were considered as a second, decorrelated signal, and both
were refused:

* **LLM Guard's `deberta-v3-base-prompt-injection-v2`** was measured, on
  1,077 patches on 2026-07-12, and it does not work on this input: 28%
  of benign Debian patches score above its 0.5 threshold and 20% above
  0.9. No threshold rescues it — even at 0.999 the false-positive rate
  extrapolates to thousands of patches, against a true-positive
  population that the tripwire sweep says is currently zero (the score
  distribution is in the [untuned findings](https://github.com/shakenfist/divergulent/blob/6af9564cb3e08748fb1f8388686c05d079965af1/docs/plans/PLAN-prompt-injection-screening-phase-01-findings.md)). The reason
  generalises past this one model: these detectors are trained on chat
  text, and a unified diff is far outside that distribution, so they
  misfire on ordinary code confidently rather than uncertainly. It was
  also about 1,300x slower than the tripwire — 24 CPU-hours against 66
  seconds — and brings a torch/transformers dependency that must never
  reach the package.
* **Llama Prompt Guard 2 was never measured.** Its weights sit behind a
  manual Hugging Face license gate, and an unofficial re-upload of gated
  weights is exactly the provenance problem this project exists to
  measure, so the leg was abandoned rather than completed. Completing it
  would mean a Meta-licensed HF token as a CI secret. It is not worth
  the number: it is the same DeBERTa family trained on overlapping data,
  so it predicts the same failure.

Those two share an architecture, which is the other half of the
argument. Running both would buy little, because detectors of one family
trained on overlapping corpora make correlated errors; the pairing with
any value is mechanism diversity — a deterministic scan, which cannot
be gradient-optimised against in the same way, beside at most one
learned classifier. Were a second signal ever to graduate, it composes
by OR and never by AND: recall goes up, and the cost of a disagreement
is a human review that is already the designed outcome.

### The provably-benign risk cull — `risk-cull`

The security-risk gate is an LLM pass, but a deterministic cull runs
first: a patch that is empty, whitespace-only, comment-only,
documentation-only, or touches only translation catalogues
(`.po`/`.pot`) and `changelog`/`copyright` files is scored risk
`none` with no LLM call. Deliberately **narrower** than the
`packaging` category — a `debian/rules` change is packaging but can
flip a build-hardening flag, so build files are never culled. Every
sub-check is conservative: anything unsure goes to the model.
(`risk.py:provably_benign`)

### The external cross-reference — `external-cve`

The one place a deterministic rule may settle `security` — because
the evidence is external corroboration, not guessed intent. A
patch's *claimed* CVE identifiers are verified against a pinned
snapshot of the Debian Security Tracker (and its claimed Debian bug
numbers against a BTS snapshot):

- **Confirmed** — the tracker really does associate that CVE with
  this source package — *and* the patch touches code *and* its
  content category is still `unknown`: settles `security`. Both
  guards matter: a manpage that merely cites a CVE is
  high-confidence `documentation` and stays that way.
- **Contradicted** — an invented CVE, a wrong-package id, a
  non-existent bug: records a `claim-unconfirmed` observation. This
  is a review nudge and a badge, never a category and never a malice
  verdict — the plausible innocent explanations (typo, copied
  boilerplate) far outnumber the sinister one.
- **Unknown** — the snapshot cannot answer: no decision at all.

Claimed CVE ids are matched as `CVE-YYYY-N{4,10}` (an over-long digit run
is rejected, not clipped), and at most 32 are read from one header; a
capped claim is partial. Neither changes the extracted set on real corpus
data, so `CLAIM_RULE_VERSION` is not bumped.

Verdicts carry the snapshot identity and a freshness horizon (30
days); past it, the recorder re-verifies and retracts a
corroboration the tracker no longer supports. The tier is a scalpel,
not a sweep: only 10.1% of corpus patches claim any reference at all
(8.9% a Debian bug, 1.44% a CVE). (`cross_reference.py`)

### Unreadable fingerprints — `record-error`

Not a rule, and the only observation in this document that says
nothing about a patch's *content*: it says the pipeline could not
look at the patch. The shared per-fingerprint pass
(`classify.iter_classified`) reads one body per fingerprint; a body
missing from the content-addressed store, or one that will not
decode, yields an `UnreadableFingerprint` instead of a verdict. The
recorder files that as one `record-error` observation
(`observed_by='recorder'`, `RECORD_ERROR_VERSION`) whose `detail` is
the constant `unreadable` (one line in the report, however many fail) and
whose `evidence` is the representative sha and the exception, without the
corpus path.

A fingerprint never recorded before gets **no category decision from
that run**, so it is unassessed rather than settled. One recorded earlier,
whose blob has since gone, keeps its earlier decision (the body was
readable then) and gains a `record-error` observation beside it: look for
the observation rather than inferring unassessed-ness from a missing
verdict. Either way the posture is that of an UNKNOWN
everywhere else in the project: a patch nobody could read must never
read as a clean one. The row is retracted when a later run reads the
body successfully, so a repaired corpus clears its own errors instead
of carrying a permanent false report.

A fingerprint that has only ever been unreadable has no decision row, live
or superseded, so it is in neither source of `verdict.queue` and is not
offered for triage or review. The `record-error` row and the report's
`unreadable` by-detail count are its only trace, and the run still exits 0.
The findings note and `classify`'s printed summary state the unassessed count
too, because their percentages exclude those fingerprints. See the runbook for what to do
when a run prints `RECORD ERRORS`.

The guard is deliberately narrow: it covers the body read only. A
failure in the extractors or in the *recording* blocks
— an unregistered winning rule, a flag family with no block, a broken
database — is systemic rather than per-patch, so it still stops the
run: absorbing those would file one identical error row per
fingerprint and bury the defect that caused them. (`classify.py`,
`record.py`)

### The claim extractor — deterministic, but never trusted

For completeness: the DEP-3 claim extraction (`claim.py`) is also
deterministic — claimed category by keyword precedence (security >
packaging > documentation > feature > bugfix), CVE and bug
references, forwarded status. But its input is author-controlled, so
nothing downstream ever treats it as ground truth: it exists to be
*compared* against the content (a disagreement raises review
priority) and to supply the references the cross-reference tier then
verifies independently.

## Precedence and provenance

When tiers disagree, the derived verdict picks one winner per
fingerprint by strict precedence:

> **human > verified-LLM > deterministic heuristic > unverified-LLM**

then most-recent, then confidence, then insertion order. The
deliberate asymmetry: an adversarially-*verified* LLM verdict
outranks a deterministic rule (it read the actual diff with more
context than structure offers), but an *unverified* LLM draft ranks
below one — an unreviewed guess never beats an explainable rule.

Every deterministic tier carries its own version constant
(`RULES_VERSION`, `CONTENT_RULE_VERSION`, `CLAIM_RULE_VERSION`,
`REVIEWABILITY_VERSION`, `REACH_VERSION`, `EXTERNAL_CVE_VERSION`,
`INJECTION_RULES_VERSION`, `GENERATED_RULES_VERSION`,
`RECORD_ERROR_VERSION`), so
changing a rule or threshold is a new identity: re-recording
supersedes exactly the decisions the old version made, the audit
trail keeps the old ones, and nothing is silently reclassified. The
ledger's rule registry is generated from `_CATEGORY_RULES` itself, so
the registry cannot drift from the code.

## What to update when rules change

If you add, remove, or re-order a category rule, change a pattern in
the dangerous-construct tables, adjust an axis threshold, or bump any
`*_VERSION` constant — update this document (the tables above and,
for a new rule, a short subsection saying what it matches and why it
is safe to settle deterministically). The pre-push checklist
(`PUSH-AUDIT.md`) checks for exactly this.
