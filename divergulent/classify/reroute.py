"""Re-route LLM triage decisions from STORED evidence, with no new model calls.

A truncating JSON parser (``\\{.*?\\}``, non-greedy) silently mis-read every
verifier and drafter response whose first JSON object contained a nested brace:
the regex stopped at the first ``}``, so ``json.loads`` saw a prefix and failed.
``_parse_verification`` degrades an unreadable answer to ``agrees=False``, which
is the right default for a response that genuinely cannot be read -- but these
could be read, and 243 of them said ``agrees: true``.  They were recorded as
refusals and queued for a human who never needed to see them.  The drafter's
parse failures became ``category='unknown'``.

The responses are still on disk: ``triage_record`` stores both ``raw_response``
values verbatim in the decision's evidence, for exactly this case.  So the repair
is a re-READ, never a re-ASK: it re-parses the stored text with the fixed parser,
re-routes through :func:`triage.route_draft` (the same rules the driver uses, not
a copy of them), and appends a corrected decision where the routing changes.

Three properties this pass must have, since it rewrites verdicts in bulk:

* **Append-only.**  No stored row is edited and no evidence is rewritten.  A
  correction is a NEW decision that supersedes by being later, so the mistake and
  its repair both stay in the history.
* **Idempotent.**  A second run finds the live decision already agrees with the
  re-parse and does nothing.  Safe to re-run after a partial run.
* **No model calls.**  Nothing here imports a backend or spends a token.
"""
from __future__ import annotations

import argparse
import dataclasses
import json
import sqlite3

from divergulent.classify import ledger as ledger_mod
from divergulent.classify import triage as triage_mod

# What a repaired decision records as its author, so the corrected rows are
# findable later and never confused with a fresh model run.
REROUTE_SUFFIX = '+reparsed'

# A re-queued security verdict records its own suffix, so the two repair passes
# stay distinguishable in the history: one fixes a parser, the other a rule that
# post-dates the decision.
REQUEUE_SUFFIX = '+requeued'


@dataclasses.dataclass(frozen=True)
class RerouteStats:
    """Counts for one re-route pass."""

    scanned: int = 0
    verification_recovered: int = 0
    false_refusals_fixed: int = 0
    draft_recovered: int = 0
    rerouted: int = 0
    dequeued: int = 0
    unchanged: int = 0
    evidence_corrected: int = 0


def _reparse(raw) -> dict | None:
    """The fixed parser over a stored raw response; ``None`` if unreadable."""
    if not isinstance(raw, str):
        return None
    return triage_mod._first_json_object(raw)


def _corrected(evidence: dict) -> tuple[str | None, bool | None, str | None, str | None]:
    """Re-read ``(category, agrees, verify_confidence, draft_confidence)``.

    Each element is ``None`` when the stored response does not yield a usable
    value, so the caller keeps what the ledger already holds rather than inventing
    one.  Only fields the response really carries are returned: a recovered object
    with no ``category`` key corrects nothing.
    """
    draft = _reparse((evidence.get('draft') or {}).get('raw_response'))
    verification = _reparse((evidence.get('verification') or {}).get('raw_response'))

    category = draft.get('category') if isinstance(draft, dict) else None
    category = category if category in triage_mod.TRIAGE_CATEGORIES else None
    draft_confidence = draft.get('confidence') if isinstance(draft, dict) else None
    draft_confidence = (draft_confidence
                        if draft_confidence in triage_mod._CONFIDENCES else None)

    agrees = verification.get('agrees') if isinstance(verification, dict) else None
    agrees = agrees if isinstance(agrees, bool) else None
    verify_confidence = verification.get('confidence') if isinstance(verification, dict) else None
    verify_confidence = (verify_confidence
                         if verify_confidence in triage_mod._CONFIDENCES else None)
    return category, agrees, verify_confidence, draft_confidence


def _register_derived_rule(conn: sqlite3.Connection, row: sqlite3.Row, suffix: str) -> str:
    """Register ``<rule>+<suffix>`` at the original's version; return its id.

    An unregistered identity could not be retired by ``ledger supersede``.
    """
    rule_id = row['decided_by'] + suffix
    ledger_mod.register_rules(conn, [ledger_mod.RegisteredRule(
        rule_id=rule_id, version=row['rule_version'], kind='llm', purity='pure',
        description='%s, corrected from stored evidence (%s)' % (row['decided_by'], suffix[1:]),
        category_enum_version=ledger_mod.CATEGORY_ENUM_VERSION)])
    return rule_id


def _live_llm_decisions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The newest LIVE ``llm`` decision per fingerprint, with its evidence.

    A superseded row is retired history: re-routing it would resurrect it.
    """
    return conn.execute(
        'SELECT d.id, d.fingerprint, d.category, d.confidence, d.decided_by, '
        '       d.rule_version, d.verified, d.evidence '
        '  FROM decision d '
        '  JOIN (SELECT fingerprint, MAX(id) AS newest FROM decision '
        "        WHERE kind = 'llm' AND superseded_at IS NULL "
        '        GROUP BY fingerprint) latest '
        '    ON latest.newest = d.id '
        ' WHERE d.evidence IS NOT NULL').fetchall()


def reroute(conn: sqlite3.Connection, *, now: str, claim_lookup=None,
            dangerous: set[str] | None = None, dry_run: bool = False,
            progress=None) -> RerouteStats:
    """Re-route every LLM decision whose stored evidence re-parses differently.

    ``claim_lookup`` maps a fingerprint to its author-claimed category (or None);
    omitted, the claim rule is skipped, which can only route an item to a human
    LESS often than the driver would have, so a settled row may be one the driver
    would have queued.  ``dangerous`` is the set
    of fingerprints with a live dangerous-construct observation.
    """
    stats = {'scanned': 0, 'verification_recovered': 0, 'false_refusals_fixed': 0,
             'draft_recovered': 0, 'rerouted': 0, 'dequeued': 0, 'unchanged': 0,
             'evidence_corrected': 0}
    dangerous = dangerous or set()

    for row in _live_llm_decisions(conn):
        stats['scanned'] += 1
        if progress is not None:
            progress(stats['scanned'])
        try:
            evidence = json.loads(row['evidence'])
        except (TypeError, ValueError):
            continue
        if not isinstance(evidence, dict):
            continue

        stored_agrees = (evidence.get('verification') or {}).get('agrees')
        category, agrees, verify_confidence, draft_confidence = _corrected(evidence)

        # What the ledger holds now, with any re-read value replacing it.
        new_category = category or row['category']
        new_confidence = draft_confidence or row['confidence']
        new_agrees = stored_agrees if agrees is None else agrees
        # Fall back to the RECORDED confidence, never to a guess.
        stored_verify_confidence = (evidence.get('verification') or {}).get('confidence')
        new_verify_confidence = (
            verify_confidence
            or (stored_verify_confidence
                if stored_verify_confidence in triage_mod._CONFIDENCES else 'low'))

        verification_changed = agrees is not None and agrees != stored_agrees
        category_changed = category is not None and category != row['category']
        if verification_changed:
            stats['verification_recovered'] += 1
            if agrees and not stored_agrees:
                stats['false_refusals_fixed'] += 1
        if category_changed:
            stats['draft_recovered'] += 1

        # ONLY rows the re-parse actually changes.  Re-deriving the routing of a
        # row whose inputs are unchanged re-litigates it against today's rules and
        # today's claim extraction, which is a bulk edit wearing a repair's name:
        # on this ledger it would have moved 2,270 decisions the parser never
        # touched, 594 of them security drafts that predate the rule sending every
        # security draft to a human.  Those are a real finding and a policy
        # decision, not this pass's business.
        if not (verification_changed or category_changed):
            stats['unchanged'] += 1
            continue

        # Note the gate below is on the EVIDENCE, not the routing.  A row whose
        # routing happens to come out the same still has evidence recording
        # 'agrees': false for a verifier that said true, and that evidence is what
        # the calibration pass reads to measure agreement -- leaving it standing
        # would quietly poison the measurement this whole exercise exists for.
        routing, reason = triage_mod.route_draft(
            new_category, new_confidence, bool(new_agrees), new_verify_confidence,
            claim_category=(claim_lookup(row['fingerprint'])
                            if claim_lookup is not None else None),
            has_dangerous_construct=row['fingerprint'] in dangerous)
        verified = routing == 'verified'

        if verified != bool(row['verified']) or new_category != row['category']:
            stats['rerouted'] += 1
        else:
            stats['evidence_corrected'] += 1
        if dry_run:
            continue

        # Append, never edit: the corrected row supersedes by being later, and the
        # original mis-parse stays readable in the history.
        corrected = dict(evidence)
        corrected['verification'] = dict(evidence.get('verification') or {})
        corrected['verification']['agrees'] = bool(new_agrees)
        corrected['verification']['confidence'] = new_verify_confidence
        if category_changed or draft_confidence:
            corrected['draft'] = dict(evidence.get('draft') or {})
            corrected['draft']['category'] = new_category
            corrected['draft']['confidence'] = new_confidence
        corrected['routing'] = routing
        corrected['reason'] = reason or (
            'verifier confirmed the drafted category at sufficient confidence')
        corrected['reparsed_from_decision_id'] = row['id']
        ledger_mod.append_decision(
            conn, fingerprint=row['fingerprint'], category=new_category,
            confidence=new_confidence,
            decided_by=_register_derived_rule(conn, row, REROUTE_SUFFIX),
            rule_version=row['rule_version'], kind='llm',
            evidence=json.dumps(corrected, sort_keys=True), decided_at=now,
            verified=verified, commit=False)

    if not dry_run:
        conn.commit()
    return RerouteStats(**stats)


SECURITY_RULE_REASON = (
    'a security draft is only ever a candidate for human confirmation')


def requeue_unconfirmed_security(conn: sqlite3.Connection, *, now: str,
                                 dry_run: bool = False) -> int:
    """Re-queue LLM ``security`` verdicts that were auto-settled before the rule.

    ``triage_and_verify`` sends every ``security`` draft to a human however
    cleanly the verifier confirms it: the LLM never finalises a security call.
    Decisions recorded BEFORE that rule existed carry ``verified=1`` and settled
    without anyone looking, so the ledger states a security category on the
    model's word alone.  This re-opens them.

    Deliberately narrow -- it matches on the recorded category and verified flag,
    not on a general re-derivation of the routing rules, for the reason given in
    :func:`reroute`.  A fingerprint a human has since decided is left alone: a
    human verdict outranks the draft and re-queueing it would spend the scarcest
    resource re-answering a settled question.  Append-only and idempotent: the
    correction sets ``verified=0``, so a second run matches nothing.
    """
    rows = conn.execute(
        'SELECT d.id, d.fingerprint, d.category, d.confidence, d.decided_by, '
        '       d.rule_version, d.evidence '
        '  FROM decision d '
        '  JOIN (SELECT fingerprint, MAX(id) AS newest FROM decision '
        "        WHERE kind = 'llm' AND superseded_at IS NULL "
        '        GROUP BY fingerprint) latest '
        '    ON latest.newest = d.id '
        " WHERE d.category = 'security' AND d.verified = 1 "
        '   AND NOT EXISTS (SELECT 1 FROM decision h '
        "                    WHERE h.fingerprint = d.fingerprint AND h.kind = 'human') "
        '   AND NOT EXISTS (SELECT 1 FROM review_queue q '
        '                    WHERE q.fingerprint = d.fingerprint '
        '                      AND q.reviewed_at IS NULL)').fetchall()
    if dry_run:
        return len(rows)

    for row in rows:
        try:
            evidence = json.loads(row['evidence']) if row['evidence'] else {}
        except (TypeError, ValueError):
            evidence = {}
        if not isinstance(evidence, dict):
            evidence = {}
        corrected = dict(evidence)
        corrected['routing'] = 'needs_human'
        corrected['reason'] = SECURITY_RULE_REASON
        corrected['requeued_from_decision_id'] = row['id']
        corrected['requeue_cause'] = (
            'recorded verified before the always-human security rule existed')
        ledger_mod.append_decision(
            conn, fingerprint=row['fingerprint'], category=row['category'],
            confidence=row['confidence'],
            decided_by=_register_derived_rule(conn, row, REQUEUE_SUFFIX),
            rule_version=row['rule_version'], kind='llm',
            evidence=json.dumps(corrected, sort_keys=True), decided_at=now,
            verified=False, commit=False)
        ledger_mod.append_review_item(
            conn, fingerprint=row['fingerprint'], reason=SECURITY_RULE_REASON,
            draft_category=row['category'], draft_confidence=row['confidence'],
            enqueued_at=now, commit=False)  # priority 0 until the next `risk` run
    conn.commit()
    return len(rows)


def main(argv: list[str] | None = None) -> int:
    """``divergulent-classify reroute``: repair decisions from stored evidence."""
    parser = argparse.ArgumentParser(
        prog='divergulent-classify reroute',
        description='Re-parse stored LLM responses with the current parser and '
                    're-route any decision whose routing changes. Makes no model '
                    'calls and edits no stored row.')
    parser.add_argument('ledger', help='path to the ledger sqlite')
    parser.add_argument('corpus_dir', help='corpus directory (for the author claim)')
    parser.add_argument('--dry-run', action='store_true',
                        help='report what would change and write nothing')
    parser.add_argument('--no-claim', action='store_true',
                        help='skip the claim/content mismatch rule (no corpus reads); faster, but '
                             'less conservative: it can settle rows the driver would queue')
    parser.add_argument('--requeue-security', action='store_true',
                        help='also re-open LLM security verdicts that were settled '
                             'before the rule sending every security draft to a human')
    args = parser.parse_args(argv)

    from divergulent.classify import triage_driver
    from divergulent.classify import verdict as verdict_mod

    conn = ledger_mod.open_ledger(args.ledger)
    try:
        dangerous = triage_driver._fingerprints_with_dangerous_construct(conn)
        claim_lookup = None
        if not args.no_claim:
            claim_lookup = _claim_lookup(args.corpus_dir)
        now = ledger_mod._cli_now()
        stats = reroute(conn, now=now, claim_lookup=claim_lookup,
                        dangerous=dangerous, dry_run=args.dry_run)
        if not args.dry_run and (stats.rerouted or stats.evidence_corrected):
            verdict_mod.rebuild_current_verdict(conn)
            dequeued = ledger_mod.resolve_settled_review_items(conn, now=now)
            stats = dataclasses.replace(stats, dequeued=dequeued or 0)
        requeued = 0
        if args.requeue_security:
            requeued = requeue_unconfirmed_security(
                conn, now=now, dry_run=args.dry_run)
            if not args.dry_run and requeued:
                # Rebuild AFTER the re-queue, never resolve_settled: these are
                # deliberately un-settled now, and re-resolving would undo it.
                verdict_mod.rebuild_current_verdict(conn)
    finally:
        conn.close()

    print('live llm decisions scanned: %d' % stats.scanned)
    print('verifier answers re-read differently: %d' % stats.verification_recovered)
    print('  of those, refusals that were really agreements: %d' % stats.false_refusals_fixed)
    print('draft categories recovered from "unknown": %d' % stats.draft_recovered)
    print('decisions re-routed (routing changed): %d%s' % (
        stats.rerouted, ' (dry run -- nothing written)' if args.dry_run else ''))
    print('evidence corrected only (routing unchanged): %d' % stats.evidence_corrected)
    if not args.dry_run:
        print('review items dequeued: %d' % stats.dequeued)
    if args.requeue_security:
        print('security verdicts re-opened for human confirmation: %d%s' % (
            requeued, ' (dry run -- nothing written)' if args.dry_run else ''))
    return 0


def _claim_lookup(corpus_dir: str):
    """A fingerprint -> claimed-category lookup backed by the corpus index.

    Built lazily per fingerprint and memoised: the repair touches a few hundred
    fingerprints out of tens of thousands, so reading every body up front would be
    almost entirely wasted.
    """
    import os

    from divergulent.classify import measure
    from divergulent.classify.claim import extract_claim
    from divergulent.classify.review import _representative_patch

    index_path = os.path.join(corpus_dir, 'fingerprints.sqlite')
    cache: dict[str, str | None] = {}

    def lookup(fingerprint: str) -> str | None:
        if fingerprint in cache:
            return cache[fingerprint]
        value = None
        try:
            info = _representative_patch(index_path, fingerprint)
            if info is not None:
                _pkg, _version, patch_name, raw_sha = info
                body = measure.read_body(corpus_dir, raw_sha)
                value = extract_claim(patch_name, body).claimed_category
        except Exception:  # noqa: BLE001 -- a missing body must not abort the repair
            value = None
        cache[fingerprint] = value
        return value

    return lookup


if __name__ == '__main__':
    raise SystemExit(main())
