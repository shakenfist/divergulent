"""The decision recorder — drive the registered rules into the ledger.

This is the bridge between the deterministic rules (``rules.py``) and the
append-only decision ledger (``ledger.py``).  It runs the shared
per-fingerprint pass (``classify.iter_classified``) over the fingerprint index
and writes its verdicts into the ledger, honouring the two structural promises
the ledger encodes:

1. **A category verdict is a decision; a dangerous-construct flag is an
   observation.**  For each distinct fingerprint the recorder appends exactly
   ONE category ``decision`` (the winning content-category rule's verdict) and,
   separately, an ``observation`` per dangerous-construct flag.  A flagged patch
   is still ``unknown``/substantive -- the flag rides alongside the category
   decision, never becomes one.

2. **Recording is idempotent.**  A pure decision is reproducible from
   ``(fingerprint, decided_by, rule_version)``, so the recorder never appends a
   decision that already exists LIVE for that triple; likewise an observation is
   skipped when an identical live one already exists.  A second run over the
   same corpus therefore appends nothing and duplicates no rows -- the
   append-only ledger stays a clean audit trail.

A decision records the WINNING category rule's OWN version (looked up from the
registry), not the module-level ``RULES_VERSION``: superseding that rule later
must key on the exact ``(rule_id, version)`` it decided under.  The
dangerous-construct observations, which come from the single whole-scan rule,
carry ``RULES_VERSION``.

Timestamps are **caller-supplied**: ``now`` is an ISO-8601 string the caller
(e.g. the ledger CLI) passes in.  This module never reads a clock, keeping the
build deterministic and re-runnable.

Curation-side only: no client command imports ``classify/``; nothing here runs
an LLM.
"""
from __future__ import annotations

import json
from dataclasses import dataclass

from divergulent.classify import bts as bts_mod
from divergulent.classify import cross_reference as xref_mod
from divergulent.classify import generated as generated_mod
from divergulent.classify import injection as injection_mod
from divergulent.classify import ledger as ledger_mod
from divergulent.classify import reach as reach_mod
from divergulent.classify import reviewability as reviewability_mod
from divergulent.classify import security_tracker as tracker_mod
from divergulent.classify import triage as triage_mod
from divergulent.classify.classify import UnreadableFingerprint, iter_classified
from divergulent.classify.rules import RULES_VERSION

# The observation source: the single dangerous-construct scan rule.  All
# dangerous-construct flags are recorded under this id at ``RULES_VERSION``.
_SCAN_RULE_ID = 'dangerous-construct-scan'

# The kind those flags carry (``rules.Flag.kind``).  Named here because the
# desired-vs-live reconcile has to supersede the fingerprint's live rows BEFORE
# it knows what this run's flags are -- including the case where the scan now
# finds nothing and the whole live set must be retired.
_SCAN_KIND = 'dangerous-construct'

# The observation source for the prompt-injection tripwire.  All
# ``llm-injection-suspect`` flags are recorded under this id at
# ``injection.INJECTION_RULES_VERSION``.
_INJECTION_RULE_ID = 'injection-scan'

# The observation kind and source for a fingerprint the shared pass could not
# read or classify.  Not a rule: it records an operational fact about the corpus
# (a missing or unreadable body), which is why it is an observation and can never
# settle a category.  Versioned like the rules so a later change to what the
# recorder files for a failure supersedes the old rows rather than stacking.
_RECORD_ERROR_KIND = 'record-error'
_RECORD_ERROR_RULE_ID = 'recorder'
RECORD_ERROR_VERSION = 1

# How many fingerprints one transaction covers.  A compromise between the fsync
# cost that made the whole run one transaction and the work an exception
# discards: at ~60k fingerprints this is ~30 commits, which is noise next to the
# inserts, and it bounds the loss to the current batch.
COMMIT_EVERY = 2000


@dataclass
class RecordStats:
    """What a :func:`record_to_ledger` run did.

    ``*_appended`` and ``*_superseded`` count ledger ROWS -- newly written, and
    retired.  ``*_skipped`` counts FINGERPRINTS whose live set was already
    exactly right and so was left untouched (idempotency): a block that
    reconciles a whole set at a time has no per-row skip to count.  The two
    units coincide wherever a fingerprint carries at most one row and diverge
    where it can carry several.  ``decisions_superseded`` counts
    heuristic decisions a ``reconcile`` run retired because the winning rule for
    that fingerprint changed.  ``reviewability_*`` counts the deterministic size
    (reviewability) observation, one per fingerprint.  ``fingerprints`` is the
    number of distinct fingerprints the pass yielded, including the unreadable
    ones counted by ``record_errors`` -- so it is the denominator of the run,
    not a count of successes.
    """

    decisions_appended: int = 0
    decisions_skipped: int = 0
    decisions_superseded: int = 0
    # The dangerous-construct scan.  ``observations_appended`` counts rows newly
    # written (one per firing pattern); ``observations_skipped`` counts fingerprints
    # whose live set was already exactly right; ``observations_superseded`` counts
    # stale rows retired when the set changed (a version bump, or a body whose flags
    # the tightened patterns no longer produce).
    observations_appended: int = 0
    observations_skipped: int = 0
    observations_superseded: int = 0
    reviewability_appended: int = 0
    reviewability_skipped: int = 0
    reach_appended: int = 0
    reach_skipped: int = 0
    reach_unknown: int = 0
    # The deterministic prompt-injection tripwire observation. ``injection_appended``
    # counts rows newly written (one per firing family/region); ``injection_skipped``
    # counts fingerprints whose live injection set was already exactly right;
    # ``injection_superseded`` counts stale rows retired when the hit set changed
    # (e.g. a version bump or a body that no longer hits).
    injection_appended: int = 0
    injection_skipped: int = 0
    injection_superseded: int = 0
    # The deterministic generated-content mark, at most ONE row per fingerprint.
    # ``generated_appended`` counts marks newly written; ``generated_skipped`` counts
    # fingerprints whose live mark was already exactly right -- including the common case
    # of a scan that marks nothing and so records nothing; ``generated_superseded``
    # counts stale rows retired when the mark changed (a version bump, or a scan that no
    # longer marks and whose prior row must be retracted).
    generated_appended: int = 0
    generated_skipped: int = 0
    generated_superseded: int = 0
    # The external CVE cross-reference (only when a Security Tracker
    # snapshot is supplied). ``external_decisions_*`` count the settled ``security``
    # category decision; ``external_obs_*`` count the provenance observation
    # (confirmed / unconfirmed) recorded alongside it.
    external_decisions_appended: int = 0
    external_decisions_skipped: int = 0
    external_decisions_superseded: int = 0
    external_obs_appended: int = 0
    external_obs_skipped: int = 0
    # Fingerprints the shared pass could not read or classify, recorded as
    # ``record-error`` observations. ``record_errors`` counts the fingerprints
    # this run failed on (whether or not a row was appended for them);
    # ``record_errors_healed`` counts stale error rows retracted because the
    # fingerprint now reads.
    record_errors: int = 0
    record_errors_healed: int = 0
    fingerprints: int = 0


def _category_rule_versions(registry: list[ledger_mod.RegisteredRule]) -> dict[str, int]:
    """Map each content-category rule id to its registered version.

    Built from the registry so a decision records the WINNING rule's own
    version.  Only ``kind='heuristic'``, ``purity='pure'`` content rules are
    relevant here, but the map is keyed by id over the whole registry; the
    recorder only ever looks up a content-category ``decided_by`` in it.
    """
    return {rule.rule_id: rule.version for rule in registry}


def _commit_periodically(conn, stats):
    """Checkpoint the batch every ``COMMIT_EVERY`` fingerprints.

    A run records ~60k fingerprints in one transaction for speed.  That made an
    exception anywhere in the run discard every row before it, and because the
    input is deterministic the retry failed in exactly the same place -- so the
    work could never be made, only lost.  Checkpointing keeps nearly all of the
    single-transaction speed (one fsync per ``COMMIT_EVERY``) and makes the
    recorder's idempotency do the rest: a re-run skips the committed prefix and
    resumes where the failure was, rather than starting over.

    A partial run is a valid ledger state, not a torn one: every decision and
    observation it wrote is individually true and individually reconciled, so
    committing between fingerprints cannot leave a half-recorded one.
    """
    if stats.fingerprints % COMMIT_EVERY == 0:
        conn.commit()


def _record_error(conn, record, now, stats):
    """File a ``record-error`` observation for a fingerprint that would not read.

    The failure is made VISIBLE rather than counted and forgotten: the ledger is
    the audit trail, so a patch the pipeline could not look at leaves a row
    saying so, carrying the representative sha and the exception.  Idempotent
    like every other block -- a re-run over a corpus still missing the same blob
    finds its own row live and appends nothing.
    """
    stats.record_errors += 1
    detail = record.representative_sha
    evidence = record.error
    if ledger_mod.live_observation_exists(
            conn, fingerprint=record.fingerprint, observed_by=_RECORD_ERROR_RULE_ID,
            rule_version=RECORD_ERROR_VERSION, detail=detail, evidence=evidence):
        return
    # Retire any earlier error row for this fingerprint before appending: the
    # exception text is part of the row, so a blob that now fails differently
    # must supersede its predecessor instead of stacking a second live row.
    ledger_mod.supersede_observations_for_fingerprint(
        conn, fingerprint=record.fingerprint, kind=_RECORD_ERROR_KIND,
        observed_by=_RECORD_ERROR_RULE_ID, superseded_at=now, commit=False)
    ledger_mod.append_observation(
        conn, fingerprint=record.fingerprint, kind=_RECORD_ERROR_KIND,
        detail=detail, evidence=evidence, observed_by=_RECORD_ERROR_RULE_ID,
        rule_version=RECORD_ERROR_VERSION, observed_at=now, commit=False)


def _heal_record_error(conn, record, observations, now, stats):
    """Retract a stale ``record-error`` row for a fingerprint that now reads.

    Without this a blob restored to the corpus would carry its error row
    forever, so the ledger would keep reporting a patch as unreadable after the
    pipeline had read and classified it.  Reads the per-fingerprint observation
    snapshot the caller already took rather than issuing its own query, so the
    ~60k fingerprints that never failed cost nothing.
    """
    if not any(obs['kind'] == _RECORD_ERROR_KIND and obs['observed_by'] == _RECORD_ERROR_RULE_ID
               and obs['superseded_at'] is None for obs in observations):
        return
    stats.record_errors_healed += ledger_mod.supersede_observations_for_fingerprint(
        conn, fingerprint=record.fingerprint, kind=_RECORD_ERROR_KIND,
        observed_by=_RECORD_ERROR_RULE_ID, superseded_at=now, commit=False)


def _record_external_cve(conn, record, tracker_conn, tracker_date, now, stats,
                         bts_conn=None, bts_date=None):
    """Record the external CVE (and BTS bug) cross-reference for one fingerprint.

    Two outputs, both supersede-on-change so a re-run over an unchanged snapshot
    writes nothing:

    * a ``provenance`` observation -- ``cve-confirmed`` or ``claim-unconfirmed`` --
      whenever the fingerprint carries a CVE reference (retracted when it no longer
      does, or when there is nothing to say);
    * a settled ``security`` DECISION, but only for a code-touching confirmed CVE
      over the ``unknown`` residue (the deference + code-touch guards). It carries
      the compact ``input_snapshot`` and the ``input_fresh_until`` horizon; a stale
      (past-horizon) or changed verdict supersedes the prior one, and a corroboration
      the tracker no longer supports is retracted.
    """
    verdict = (xref_mod.verify_cve(record.claim.cves, record.representative_package,
                                   tracker_conn, snapshot_date=tracker_date)
               if tracker_conn is not None else None)

    # 1. The provenance observation (annotates every CVE/bug-referencing fingerprint).
    # The CVE signal (from the Security Tracker) is preferred; the BTS bug check is
    # a fallback for a patch that cites a bug but no CVE.
    if verdict is not None and verdict.outcome == xref_mod.CONFIRMED:
        detail, evidence = xref_mod.DETAIL_CVE_CONFIRMED, verdict.reason
    elif verdict is not None and verdict.outcome == xref_mod.CONTRADICTED:
        detail, evidence = xref_mod.DETAIL_CLAIM_UNCONFIRMED, verdict.reason
    else:
        detail, evidence = None, None
        # No CVE signal: fall back to the BTS bug check (E5). A bug reference maps
        # to no category, so this only ever produces a provenance signal.
        if bts_conn is not None:
            bug_verdict = xref_mod.verify_bugs(
                record.claim.bugs, record.representative_package, bts_conn, snapshot_date=bts_date)
            if bug_verdict.outcome != xref_mod.UNKNOWN:
                detail, evidence = bug_verdict.detail, bug_verdict.reason
    if detail is None:
        # No signal now: retract any stale provenance observation (no-op if none).
        ledger_mod.supersede_observations_for_fingerprint(
            conn, fingerprint=record.fingerprint, kind=xref_mod.PROVENANCE_KIND,
            observed_by=xref_mod.PROVENANCE_OBSERVED_BY, superseded_at=now, commit=False)
    elif ledger_mod.live_observation_exists(
            conn, fingerprint=record.fingerprint, observed_by=xref_mod.PROVENANCE_OBSERVED_BY,
            rule_version=xref_mod.EXTERNAL_CVE_VERSION, detail=detail, evidence=evidence):
        stats.external_obs_skipped += 1
    else:
        ledger_mod.supersede_observations_for_fingerprint(
            conn, fingerprint=record.fingerprint, kind=xref_mod.PROVENANCE_KIND,
            observed_by=xref_mod.PROVENANCE_OBSERVED_BY, superseded_at=now, commit=False)
        ledger_mod.append_observation(
            conn, fingerprint=record.fingerprint, kind=xref_mod.PROVENANCE_KIND,
            detail=detail, evidence=evidence, observed_by=xref_mod.PROVENANCE_OBSERVED_BY,
            rule_version=xref_mod.EXTERNAL_CVE_VERSION, observed_at=now, commit=False)
        stats.external_obs_appended += 1

    # 2. The settled ``security`` decision (confirmed + deference + code-touch).
    # Only the CVE tier settles a category, so this is skipped entirely without a
    # Security Tracker snapshot (a BTS-only run never touches security decisions).
    if tracker_conn is None:
        return
    settle = (verdict.outcome == xref_mod.CONFIRMED and xref_mod.should_settle_security(
        record.verdict.content_category, record.profile.touches_code))
    live = ledger_mod.live_decision_for_rule(
        conn, fingerprint=record.fingerprint, decided_by=xref_mod.EXTERNAL_CVE_RULE_ID,
        rule_version=xref_mod.EXTERNAL_CVE_VERSION)
    if settle:
        snapshot_json = json.dumps(verdict.input_snapshot, sort_keys=True)
        stale = live is not None and now[:10] >= (live['input_fresh_until'] or '')
        changed = live is not None and (live['input_snapshot'] or '') != snapshot_json
        if live is not None and not stale and not changed:
            stats.external_decisions_skipped += 1
            return
        if live is not None:
            ledger_mod.supersede_rule_decisions_for_fingerprint(
                conn, fingerprint=record.fingerprint, decided_by=xref_mod.EXTERNAL_CVE_RULE_ID,
                rule_version=xref_mod.EXTERNAL_CVE_VERSION, superseded_at=now, commit=False)
            stats.external_decisions_superseded += 1
        ledger_mod.append_decision(
            conn, fingerprint=record.fingerprint, category=xref_mod.EXTERNAL_CVE_CATEGORY,
            confidence=verdict.confidence, decided_by=xref_mod.EXTERNAL_CVE_RULE_ID,
            rule_version=xref_mod.EXTERNAL_CVE_VERSION, kind=xref_mod.EXTERNAL_CVE_KIND,
            evidence=verdict.reason, decided_at=now, input_snapshot=snapshot_json,
            input_fresh_until=verdict.fresh_until, commit=False)
        stats.external_decisions_appended += 1
    elif live is not None:
        # No longer a settle-able corroboration: retract the stale security verdict.
        ledger_mod.supersede_rule_decisions_for_fingerprint(
            conn, fingerprint=record.fingerprint, decided_by=xref_mod.EXTERNAL_CVE_RULE_ID,
            rule_version=xref_mod.EXTERNAL_CVE_VERSION, superseded_at=now, commit=False)
        stats.external_decisions_superseded += 1


def record_to_ledger(conn, corpus_dir, index_path, *, now, registry=None, progress=None,
                     reconcile=False, popcon_path=None, security_tracker_path=None,
                     bts_path=None):
    """Record the deterministic verdicts for a corpus into ``conn``; idempotent.

    Registers ``registry`` (or :func:`ledger.default_registry`) into the
    ledger, then for every distinct fingerprint in ``index_path``:

    * appends ONE category ``decision`` -- ``category`` is the content verdict,
      ``decided_by`` the winning content-category rule (``verdict.rule_ids[0]``),
      ``rule_version`` that rule's own registered version, ``confidence`` the
      verdict's confidence, ``evidence`` the ``' | '``-joined verdict signals,
      ``kind='heuristic'``, ``decided_at=now``;
    * appends one ``observation`` per ``verdict.flags`` entry --
      ``kind=flag.kind`` (e.g. ``'dangerous-construct'``), ``detail``/``evidence``
      from the flag, ``observed_by='dangerous-construct-scan'``,
      ``rule_version=RULES_VERSION``, ``observed_at=now``.

    A fingerprint the shared pass could not read gets neither: it is recorded as
    one ``record-error`` observation carrying the representative sha and the
    exception, counted in ``stats.record_errors``, and the run continues.  The
    row is retracted by a later run that reads the blob successfully, so a
    restored corpus does not keep reporting a patch as unreadable.

    Idempotent: a decision is skipped when a LIVE decision already exists for
    ``(fingerprint, decided_by, rule_version)``; the deterministic observation
    blocks each compare the fingerprint's DESIRED set against its LIVE one and
    skip when they match.  A second run therefore appends nothing -- and, unlike
    an exists-then-append loop, a run at a NEW ``rule_version`` supersedes the
    previous generation instead of stacking a second one beside it.

    ``reconcile`` (the ``ledger record`` path, default off so ``build``'s
    behaviour is unchanged): when the WINNING rule for a fingerprint has changed
    -- e.g. a newly-added ``test-only`` rule now outranks ``substantive``, or a
    rule's version bumped -- the fingerprint's existing live ``heuristic``
    decision is from a DIFFERENT ``(rule, version)``, so a plain append would
    leave two live heuristic decisions.  With ``reconcile`` on, that stale
    heuristic decision is SUPERSEDED before the new one is appended, keeping
    exactly one live deterministic decision per fingerprint.  ``llm`` / ``human``
    decisions are never touched (different ``kind``), so review work is
    preserved.  On a fresh ledger (``build``) there is no prior decision, so
    ``reconcile`` is a no-op.

    Returns a :class:`RecordStats`.  ``now`` is a caller-supplied ISO-8601
    string; this module never reads a clock.
    """
    rules = registry if registry is not None else ledger_mod.default_registry()
    ledger_mod.register_rules(conn, rules)
    rule_versions = _category_rule_versions(rules)

    # The deterministic reach (install-base) levels, joined once over the whole
    # corpus from the popcon snapshot + the index's binary lists. Empty (the reach
    # pass is skipped) when no snapshot is supplied -- reach is opt-in on a pinned
    # snapshot, so an operator who has not pulled one records exactly as before.
    # ``existing_reach`` is the prior run's levels: the skip key is the BUCKET, not
    # the evidence, so a fresh snapshot whose counts drift but whose bucket is
    # unchanged does NOT churn ~60k rows -- reach only re-records when a bucket moves.
    reach_levels = (reach_mod.reach_levels_for_index(index_path, popcon_path)
                    if popcon_path else {})
    existing_reach = reach_mod.reach_by_fingerprint(conn) if popcon_path else {}

    # The external CVE cross-reference is opt-in on a pinned Security
    # Tracker snapshot, exactly like reach is opt-in on a popcon snapshot: with no
    # snapshot the pass is skipped and the recorder behaves exactly as before. When
    # supplied, open the snapshot once and register the external rule so its
    # decisions reference a known (rule_id, version).
    tracker_conn = None
    tracker_date = None
    if security_tracker_path:
        tracker_conn = tracker_mod.open_snapshot(security_tracker_path)
        tracker_date = tracker_mod.snapshot_meta(tracker_conn).get('snapshot_date', now[:10])
        ledger_mod.register_rules(conn, [xref_mod.registered_rule()])

    # The BTS bug index (E5) is opt-in on its own pinned snapshot, layered onto the
    # CVE pass: it only ever adds a provenance signal (a bug maps to no category),
    # for a patch that cites a Debian bug but no CVE.
    bts_conn = None
    bts_date = None
    if bts_path:
        bts_conn = bts_mod.open_snapshot(bts_path)
        bts_date = bts_mod.snapshot_meta(bts_conn).get('snapshot_date', now[:10])

    stats = RecordStats()
    for record in iter_classified(corpus_dir, index_path):
        stats.fingerprints += 1
        if progress is not None:
            progress.step(record.fingerprint[:12])

        # A fingerprint the shared pass could not read: file the failure and carry
        # on. There is nothing to classify -- no claim, profile or verdict exists --
        # so every block below is skipped for it. This is the only per-patch failure
        # the recorder absorbs; a failure in the blocks below is systemic (an
        # unregistered rule, a flag family with no block, a broken database) and
        # still stops the run, because absorbing those would file ~60k identical
        # error rows and bury the defect that caused them.
        if isinstance(record, UnreadableFingerprint):
            _record_error(conn, record, now, stats)
            _commit_periodically(conn, stats)
            continue

        verdict = record.verdict

        # ONE read of this fingerprint's observations, filtered four ways below
        # (record-error, dangerous-construct, injection, generated) instead of the same indexed
        # SELECT issued three times per fingerprint -- ~180k queries over the corpus
        # where the clean 93% used to issue none. Safe to snapshot ahead of the
        # writes because each block reads only its OWN kind/observed_by and writes
        # only that same slice, so no block can invalidate another's view. That
        # invariant is what makes the snapshot correct rather than merely faster:
        # a future block that writes ANOTHER block's rows must re-read instead.
        observations = ledger_mod.observations_for(conn, record.fingerprint)

        # This fingerprint read cleanly, so any error row from an earlier run over
        # a corpus that was missing its blob is now stale and must be retracted.
        _heal_record_error(conn, record, observations, now, stats)

        # The winning content-category rule decided this fingerprint; record its
        # id and its OWN registered version so a later supersede keys exactly.
        decided_by = verdict.rule_ids[0]
        rule_version = rule_versions[decided_by]

        if ledger_mod.live_decision_exists(
                conn, fingerprint=record.fingerprint, decided_by=decided_by,
                rule_version=rule_version):
            stats.decisions_skipped += 1
        else:
            if reconcile:
                # The winning rule changed: retire the fingerprint's stale
                # heuristic decision(s) so exactly one stays live. Only heuristic
                # rows -- llm/human verdicts are a different tier and outrank.
                stats.decisions_superseded += ledger_mod.supersede_decisions_for_fingerprint(
                    conn, fingerprint=record.fingerprint, kind='heuristic',
                    superseded_at=now, commit=False)
            ledger_mod.append_decision(
                conn, fingerprint=record.fingerprint,
                category=verdict.content_category, confidence=verdict.confidence,
                decided_by=decided_by, rule_version=rule_version, kind='heuristic',
                evidence=' | '.join(verdict.signals), decided_at=now, commit=False)
            stats.decisions_appended += 1

        # Desired-vs-live over the WHOLE set, the same shape the injection block
        # below uses, and for the same reason: an exists-then-append loop keyed on
        # the current RULES_VERSION can only ever ADD. It cannot retire a row the
        # scan no longer produces, so a version bump -- the mechanism this project
        # uses to make a rule change auditable -- left the old generation live
        # beside the new one, and a flag the tightened pattern now rejects lived
        # forever. The body is fingerprint-stable and the scan is pure, so an
        # unchanged set still skips and the ~60k clean fingerprints see no churn.
        # Every flag this block files belongs to its own family, and nothing in
        # the tree emits another -- which is exactly why a new one has to fail
        # here rather than be caught by a test of the current scanner. A flag of
        # some other kind would be counted in the desired set below, keyed OUT of
        # ``live_scan`` and out of the supersede, and so never leave the live set:
        # the block would supersede-and-re-append the whole set on every run over
        # ~60k fingerprints. Silently dropping it instead would lose the finding.
        # A genuinely different family needs its own rule id and its own block.
        foreign = sorted({flag.kind for flag in verdict.flags if flag.kind != _SCAN_KIND})
        if foreign:
            raise ValueError(
                'the dangerous-construct scan emitted flag kind(s) %s, which %s has no '
                'block for; give them their own rule id rather than filing them here'
                % (', '.join(foreign), _SCAN_RULE_ID))
        desired_scan = {(flag.detail, flag.evidence, RULES_VERSION) for flag in verdict.flags}
        # Keyed EXACTLY as the supersede below is (kind AND observed_by): a row this
        # comprehension counts but that supersede would not retire could never leave
        # the live set, so the block would supersede-and-re-append forever on every
        # run. The two filters have to stay in lockstep for the reconcile to converge.
        live_scan = {(obs['detail'], obs['evidence'], obs['rule_version'])
                     for obs in observations
                     if obs['kind'] == _SCAN_KIND and obs['observed_by'] == _SCAN_RULE_ID
                     and obs['superseded_at'] is None}
        if desired_scan == live_scan:
            stats.observations_skipped += 1
        else:
            stats.observations_superseded += ledger_mod.supersede_observations_for_fingerprint(
                conn, fingerprint=record.fingerprint, kind=_SCAN_KIND,
                observed_by=_SCAN_RULE_ID, superseded_at=now, commit=False)
            # Append the RECONCILED set, not the raw flag list. The scan dedupes only
            # within a line, so a body that adds the same dangerous line twice yields
            # two byte-identical flags -- and the old exists-then-append loop absorbed
            # that by construction (the second append saw the first on the same
            # connection). Comparing a set and then appending a list dropped that
            # dedupe, writing duplicate live rows that no later run can retire,
            # because the very next comparison finds the set already correct. Appending
            # what was compared is what makes the block idempotent in one step.
            for detail, evidence, version in sorted(desired_scan):
                ledger_mod.append_observation(
                    conn, fingerprint=record.fingerprint, kind=_SCAN_KIND,
                    detail=detail, evidence=evidence,
                    observed_by=_SCAN_RULE_ID, rule_version=version,
                    observed_at=now, commit=False)
                stats.observations_appended += 1

        # The deterministic reviewability (size) observation -- its own rule
        # identity, recorded once per fingerprint. The level is stable (the body
        # is content-addressed), so an unchanged re-record skips; a threshold
        # (version) change supersedes the prior level before appending the new.
        level = reviewability_mod.classify(record.profile)
        review_evidence = reviewability_mod.evidence_for(record.profile)
        if ledger_mod.live_observation_exists(
                conn, fingerprint=record.fingerprint,
                observed_by=reviewability_mod.REVIEWABILITY_OBSERVED_BY,
                rule_version=reviewability_mod.REVIEWABILITY_VERSION,
                detail=level, evidence=review_evidence):
            stats.reviewability_skipped += 1
        else:
            ledger_mod.supersede_observations_for_fingerprint(
                conn, fingerprint=record.fingerprint,
                kind=reviewability_mod.REVIEWABILITY_KIND, superseded_at=now, commit=False)
            ledger_mod.append_observation(
                conn, fingerprint=record.fingerprint,
                kind=reviewability_mod.REVIEWABILITY_KIND, detail=level, evidence=review_evidence,
                observed_by=reviewability_mod.REVIEWABILITY_OBSERVED_BY,
                rule_version=reviewability_mod.REVIEWABILITY_VERSION,
                observed_at=now, commit=False)
            stats.reviewability_appended += 1

        # The generated-content scan is computed HERE, above the tripwire, because the
        # tripwire's screen needs the mark: the residue-first projection it drives is
        # what an oversized marked patch actually shows a model. Its OBSERVATION is
        # still written below, with the rest of its block.
        generated_scan = generated_mod.scan(record.body)

        # The deterministic prompt-injection tripwire -- its own rule identity.
        # Scans the LLM-visible diff body and, separately, the author-controlled
        # header for injection-shaped text; each firing family/region becomes an
        # ``llm-injection-suspect`` observation. The body is fingerprint-stable, so
        # the hit set is stable at a fixed version: an unchanged set skips (no
        # churn on the ~60k clean fingerprints); a changed set (a version bump, or
        # a body that no longer hits) supersedes the fingerprint's prior injection
        # rows before appending the current ones. A diff-region hit later skips the
        # LLM in the triage driver; a header-region hit is recorded for provenance
        # only. NEVER a verdict -- an evidence-bearing candidate for a human.
        diff_region = triage_mod.diff_body(record.body)
        header_region = (record.body[:len(record.body) - len(diff_region)]
                         if diff_region else record.body)
        diff_flags = injection_mod.scan_injection(diff_region, region=injection_mod.DIFF_REGION)

        # The screen reads a PREFIX of each region, and both LLM tiers read a prefix
        # of the diff body too -- a shorter one -- so a prefix screen ordinarily
        # covers everything the model can be shown. A MARKED fingerprint breaks that
        # ordering: ``project_residue_first`` REORDERS the body before the cap, so
        # hand-written residue from anywhere in a multi-megabyte diff is hoisted into
        # the head the model reads. When the raw scan was TRUNCATED, that hoisted text
        # may never have been looked at -- and the residue-unlocked population is
        # exactly the oversized one. So the projection is screened too, in that case
        # only: below the cap the projection is a permutation of already-screened text
        # (its segments are verbatim; the preamble and notes are ours), so re-scanning
        # it could not find anything the raw scan missed. Hits ride the same
        # diff-region detail -- one ledger fact, one skip, no second decision point --
        # and a family the raw scan already found is not duplicated.
        #
        # PRECONDITION, because the two sides read the mark from different places:
        # this screens a projection built from the FRESH scan above, while both LLM
        # tiers build theirs from ``generated_marks(conn)`` -- the ledger's stored
        # mark, which carries no rule_version filter. They agree, and "every
        # character the model can be shown has been screened" holds, only once a
        # record pass has run at the current GENERATED_RULES_VERSION. Between a bump
        # and that pass a tier can project a file set this never projected.
        if len(diff_region) > injection_mod.MAX_SCAN_CHARS and generated_scan.files:
            projected = generated_mod.project_residue_first(
                diff_region, generated_mod.mark_files_for(generated_scan)).text
            seen = {flag.detail for flag in diff_flags}
            diff_flags += [
                flag for flag in injection_mod.scan_injection(
                    projected, region=injection_mod.DIFF_REGION)
                if flag.detail not in seen]

        injection_flags = (diff_flags
                           + injection_mod.scan_injection(header_region, region=injection_mod.HEADER_REGION))
        desired_injection = {(flag.detail, flag.evidence, injection_mod.INJECTION_RULES_VERSION)
                             for flag in injection_flags}
        live_injection = {(obs['detail'], obs['evidence'], obs['rule_version'])
                          for obs in observations
                          if obs['kind'] == injection_mod.INJECTION_KIND and obs['superseded_at'] is None}
        if desired_injection == live_injection:
            stats.injection_skipped += 1
        else:
            stats.injection_superseded += ledger_mod.supersede_observations_for_fingerprint(
                conn, fingerprint=record.fingerprint, kind=injection_mod.INJECTION_KIND,
                superseded_at=now, commit=False)
            for flag in injection_flags:
                ledger_mod.append_observation(
                    conn, fingerprint=record.fingerprint, kind=injection_mod.INJECTION_KIND,
                    detail=flag.detail, evidence=flag.evidence,
                    observed_by=_INJECTION_RULE_ID, rule_version=injection_mod.INJECTION_RULES_VERSION,
                    observed_at=now, commit=False)
                stats.injection_appended += 1

        # The deterministic generated-content mark -- its own rule identity. ONE
        # observation per fingerprint that carries any file CLAIMING to be generator
        # output, never one per file: gatos's 21 regenerated files are a single claim
        # about a single patch. The detail is the compact ``<family>/<percent>`` badge and
        # the evidence the canonical-JSON per-file breakdown plus the residue arithmetic
        # later stages route on. A fingerprint whose scan marks nothing records NOTHING --
        # absence means "nothing claimed generation", which keeps the ledger quiet for the
        # overwhelming majority of the corpus. Desired-vs-live, exactly as the injection
        # block above: the body is fingerprint-stable and the helpers are pure, so an
        # unchanged mark skips, and every transition converges through the one mechanism --
        # a new mark, a mark that changes under a version bump, and a mark that DISAPPEARS
        # because a tightened rule un-marked its files (retraction supersedes the prior row
        # and appends nothing). NEVER a verdict -- nothing downstream may map this mark to
        # a category.
        desired_generated = set() if not generated_scan.files else {
            (generated_mod.detail_for(generated_scan), generated_mod.evidence_for(generated_scan),
             generated_mod.GENERATED_RULES_VERSION)}
        live_generated = {(obs['detail'], obs['evidence'], obs['rule_version'])
                          for obs in observations
                          if obs['kind'] == generated_mod.GENERATED_KIND and obs['superseded_at'] is None}
        if desired_generated == live_generated:
            stats.generated_skipped += 1
        else:
            stats.generated_superseded += ledger_mod.supersede_observations_for_fingerprint(
                conn, fingerprint=record.fingerprint, kind=generated_mod.GENERATED_KIND,
                superseded_at=now, commit=False)
            for detail, evidence, mark_version in desired_generated:
                ledger_mod.append_observation(
                    conn, fingerprint=record.fingerprint, kind=generated_mod.GENERATED_KIND,
                    detail=detail, evidence=evidence,
                    observed_by=generated_mod.GENERATED_OBSERVED_BY, rule_version=mark_version,
                    observed_at=now, commit=False)
                stats.generated_appended += 1

        # The deterministic reach (install-base) observation -- its own rule
        # identity, recorded only when a popcon snapshot was supplied. A
        # fingerprint with no binary list to rank is counted as a gap, not
        # recorded (unknown is unrankable, so a row would be pure churn). An
        # unchanged level skips; a changed level (new snapshot/binaries or a
        # version bump) supersedes the prior before appending.
        if popcon_path:
            reach_level, reach_evidence = reach_levels.get(
                record.fingerprint, (reach_mod.REACH_UNKNOWN, None))
            if reach_level == reach_mod.REACH_UNKNOWN:
                stats.reach_unknown += 1
            elif existing_reach.get(record.fingerprint) == reach_level:
                stats.reach_skipped += 1
            else:
                ledger_mod.supersede_observations_for_fingerprint(
                    conn, fingerprint=record.fingerprint,
                    kind=reach_mod.REACH_KIND, superseded_at=now, commit=False)
                ledger_mod.append_observation(
                    conn, fingerprint=record.fingerprint,
                    kind=reach_mod.REACH_KIND, detail=reach_level, evidence=reach_evidence,
                    observed_by=reach_mod.REACH_OBSERVED_BY,
                    rule_version=reach_mod.REACH_VERSION, observed_at=now, commit=False)
                stats.reach_appended += 1

        # The external CVE cross-reference -- only when a Security Tracker
        # snapshot was supplied. Verifies the fingerprint's claimed CVEs against the
        # snapshot and records the outcome as a provenance observation (always) plus,
        # for a code-touching confirmed CVE over the unknown residue, a settled
        # ``security`` decision carrying the input snapshot + freshness horizon.
        if tracker_conn is not None or bts_conn is not None:
            _record_external_cve(conn, record, tracker_conn, tracker_date, now, stats,
                                 bts_conn=bts_conn, bts_date=bts_date)

        _commit_periodically(conn, stats)

    if tracker_conn is not None:
        tracker_conn.close()
    if bts_conn is not None:
        bts_conn.close()

    if progress is not None:
        progress.finish()

    # The final partial checkpoint. The appends above ran ``commit=False`` and
    # ``_commit_periodically`` groups them into transactions of COMMIT_EVERY
    # fingerprints -- one fsync per ~2k rather than one per row, which is what
    # keeps an ~11-minute build at seconds, while bounding what an exception
    # throws away to the current batch instead of the whole run. Same-connection
    # reads during the loop see the uncommitted rows either way, so idempotency
    # is unaffected by where the boundaries fall.
    conn.commit()
    return stats
