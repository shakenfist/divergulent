"""The stored-evidence repair pass: no model calls, append-only, idempotent."""
import json
import os
import tempfile

import testtools

from divergulent.classify import ledger as ledger_mod
from divergulent.classify import reroute
from divergulent.classify import verdict as verdict_mod

WHEN = '2026-06-01T00:00:00Z'
LATER = '2026-12-27T00:00:00Z'
FP = 'a' * 64

# A verifier response the OLD non-greedy parser truncated: the first '{' opens an
# object whose first '}' closes a NESTED one, so '\{.*?\}' yielded a prefix that
# json.loads rejected -- and an unreadable verification degrades to agrees=False.
NESTED_AGREE = ('Here is my answer:\n'
                '{"evidence": {"file": "src/x.c"}, "agrees": true, '
                '"confidence": "high", "reasoning": "matches"}')
NESTED_DRAFT = ('{"signals": {"paths": ["debian/rules"]}, "category": "packaging", '
                '"confidence": "high", "reasoning": "build glue"}')


def _evidence(*, draft_raw, verify_raw, agrees, verify_confidence='low',
              category='unknown', routing='needs_human'):
    return json.dumps({
        'routing': routing,
        'reason': 'verifier refuted the drafted category',
        'draft': {'category': category, 'confidence': 'high', 'model': 'm',
                  'prompt_version': 2, 'raw_response': draft_raw},
        'verification': {'agrees': agrees, 'confidence': verify_confidence,
                         'model': 'm', 'prompt_version': 1,
                         'raw_response': verify_raw},
    }, sort_keys=True)


class RerouteTestCase(testtools.TestCase):

    def test_an_invented_category_is_not_recovered(self):
        draft = json.dumps({'category': 'made-up', 'confidence': 'high'})
        self.assertIsNone(reroute._corrected(
            json.loads(_evidence(draft_raw=draft, verify_raw=NESTED_AGREE, agrees=False)))[0])

    def _ledger(self, *, draft_raw=NESTED_DRAFT, verify_raw=NESTED_AGREE,
                agrees=False, category='unknown', verified=False, queued=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = ledger_mod.create_ledger(os.path.join(tmp.name, 'ledger.sqlite'))
        self.addCleanup(conn.close)
        ledger_mod.register_rules(conn, ledger_mod.default_registry())
        ledger_mod.append_decision(
            conn, fingerprint=FP, category=category, confidence='high',
            decided_by='llm-triage:m', rule_version=2, kind='llm',
            evidence=_evidence(draft_raw=draft_raw, verify_raw=verify_raw,
                               agrees=agrees, category=category),
            decided_at=WHEN, verified=verified, commit=False)
        if queued:
            ledger_mod.append_review_item(
                conn, fingerprint=FP, reason='verifier refuted the drafted category',
                draft_category=category, draft_confidence='high', enqueued_at=WHEN)
        conn.commit()
        verdict_mod.rebuild_current_verdict(conn)
        return conn

    def _live(self, conn):
        # decisions_for is ascending by id, so the LIVE row is the last one.
        rows = [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm']
        return rows[-1]

    def test_a_false_refusal_becomes_a_verified_agreement(self):
        conn = self._ledger()
        stats = reroute.reroute(conn, now=LATER)
        self.assertEqual(1, stats.false_refusals_fixed)
        self.assertEqual(1, stats.rerouted)
        live = self._live(conn)
        self.assertTrue(live['verified'])
        self.assertEqual('packaging', live['category'])
        self.assertTrue(json.loads(live['evidence'])['verification']['agrees'])

    def test_it_appends_and_never_edits_the_original(self):
        """Append-only: the mis-parse must stay readable in the history."""
        conn = self._ledger()
        reroute.reroute(conn, now=LATER)
        rows = [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm']
        self.assertEqual(2, len(rows))
        original = [r for r in rows if r['decided_at'] == WHEN][0]
        self.assertFalse(original['verified'])
        self.assertFalse(json.loads(original['evidence'])['verification']['agrees'])
        corrected = [r for r in rows if r['decided_at'] == LATER][0]
        self.assertIn(reroute.REROUTE_SUFFIX, corrected['decided_by'])
        self.assertEqual(original['id'],
                         json.loads(corrected['evidence'])['reparsed_from_decision_id'])

    def test_a_second_run_changes_nothing(self):
        conn = self._ledger()
        reroute.reroute(conn, now=LATER)
        again = reroute.reroute(conn, now='2027-01-01T00:00:00Z')
        self.assertEqual(0, again.rerouted)
        self.assertEqual(0, again.evidence_corrected)
        self.assertEqual(0, again.verification_recovered)
        rows = [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm']
        self.assertEqual(2, len(rows))

    def test_a_row_the_reparse_does_not_change_is_left_alone(self):
        """The scope guard.

        Re-deriving the routing of an unchanged row re-litigates it against
        today's rules: on the real ledger that moved 2,270 untouched decisions,
        594 of them security drafts that predate the always-human security rule.
        A repair pass must not do that silently.
        """
        clean = json.dumps({'agrees': True, 'confidence': 'high', 'reasoning': 'ok'})
        conn = self._ledger(verify_raw=clean, agrees=True, draft_raw=clean,
                            category='security', verified=True, queued=False)
        stats = reroute.reroute(conn, now=LATER)
        self.assertEqual(0, stats.rerouted)
        self.assertEqual(0, stats.evidence_corrected)
        self.assertEqual(1, len(
            [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm']))

    def test_evidence_is_corrected_even_when_the_routing_stands(self):
        # A security draft routes to a human either way, but its evidence must
        # still stop saying the verifier refused when it agreed -- the calibration
        # pass reads that field.
        conn = self._ledger(draft_raw=NESTED_AGREE.replace(
            '"agrees": true', '"category": "security"'))
        stats = reroute.reroute(conn, now=LATER)
        self.assertEqual(1, stats.evidence_corrected + stats.rerouted)
        self.assertTrue(json.loads(self._live(conn)['evidence'])['verification']['agrees'])

    def test_a_dangerous_construct_still_forces_a_human(self):
        conn = self._ledger()
        stats = reroute.reroute(conn, now=LATER, dangerous={FP})
        self.assertFalse(self._live(conn)['verified'])
        self.assertEqual(1, stats.rerouted)

    def test_a_claim_mismatch_still_forces_a_human(self):
        conn = self._ledger()
        reroute.reroute(conn, now=LATER, claim_lookup=lambda _fp: 'bugfix')
        self.assertFalse(self._live(conn)['verified'])

    def test_dry_run_writes_nothing(self):
        conn = self._ledger()
        stats = reroute.reroute(conn, now=LATER, dry_run=True)
        self.assertEqual(1, stats.rerouted)
        self.assertEqual(1, len(
            [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm']))

    def test_unreadable_evidence_is_skipped_not_crashed_on(self):
        conn = self._ledger()
        conn.execute("UPDATE decision SET evidence = 'not json' WHERE kind = 'llm'")
        conn.commit()
        self.assertEqual(0, reroute.reroute(conn, now=LATER).rerouted)

    def test_a_superseded_row_is_not_resurrected(self):
        """Only the newest llm row per fingerprint is a candidate.

        112 of the 243 recoverable responses on the real ledger sit on rows a
        later re-triage already replaced; repairing those would revive a draft
        that has since been answered.
        """
        conn = self._ledger()
        clean = json.dumps({'agrees': True, 'confidence': 'high', 'reasoning': 'ok'})
        ledger_mod.append_decision(
            conn, fingerprint=FP, category='bugfix', confidence='high',
            decided_by='llm-triage:m', rule_version=2, kind='llm',
            evidence=_evidence(draft_raw=clean, verify_raw=clean, agrees=True,
                               category='bugfix', routing='verified'),
            decided_at='2026-09-01T00:00:00Z', verified=True)
        stats = reroute.reroute(conn, now=LATER)
        self.assertEqual(0, stats.rerouted)
        self.assertEqual(0, stats.verification_recovered)


class RequeueSecurityTestCase(testtools.TestCase):
    """Security verdicts auto-settled before the always-human rule existed."""

    def _ledger(self, *, verified=True, category='security', human=False,
                queued=False):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        conn = ledger_mod.create_ledger(os.path.join(tmp.name, 'ledger.sqlite'))
        self.addCleanup(conn.close)
        ledger_mod.register_rules(conn, ledger_mod.default_registry())
        clean = json.dumps({'agrees': True, 'confidence': 'high', 'reasoning': 'ok'})
        ledger_mod.append_decision(
            conn, fingerprint=FP, category=category, confidence='high',
            decided_by='llm-triage:m', rule_version=2, kind='llm',
            evidence=_evidence(draft_raw=clean, verify_raw=clean, agrees=True,
                               category=category, routing='verified'),
            decided_at=WHEN, verified=verified, commit=False)
        if human:
            ledger_mod.append_decision(
                conn, fingerprint=FP, category='security', confidence='high',
                decided_by='human-review', rule_version=0, kind='human',
                evidence='{}', decided_at=WHEN, commit=False)
        if queued:
            ledger_mod.append_review_item(
                conn, fingerprint=FP, reason='already waiting',
                draft_category=category, draft_confidence='high', enqueued_at=WHEN)
        conn.commit()
        verdict_mod.rebuild_current_verdict(conn)
        return conn

    def _pending(self, conn):
        return conn.execute(
            'SELECT COUNT(*) FROM review_queue WHERE reviewed_at IS NULL '
            'AND fingerprint = ?', (FP,)).fetchone()[0]

    def test_it_reopens_the_verdict_and_queues_it(self):
        conn = self._ledger()
        self.assertEqual(1, reroute.requeue_unconfirmed_security(conn, now=LATER))
        rows = [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm']
        self.assertEqual(2, len(rows))
        self.assertFalse(rows[-1]['verified'])
        self.assertIn(reroute.REQUEUE_SUFFIX, rows[-1]['decided_by'])
        self.assertEqual(1, self._pending(conn))
        evidence = json.loads(rows[-1]['evidence'])
        self.assertEqual('needs_human', evidence['routing'])
        self.assertEqual(rows[0]['id'], evidence['requeued_from_decision_id'])

    def test_the_category_is_preserved_not_reset(self):
        # Re-opening asks for confirmation of 'security'; it does not retract it.
        conn = self._ledger()
        reroute.requeue_unconfirmed_security(conn, now=LATER)
        live = [r for r in ledger_mod.decisions_for(conn, FP) if r['kind'] == 'llm'][-1]
        self.assertEqual('security', live['category'])

    def test_a_second_run_reopens_nothing(self):
        conn = self._ledger()
        reroute.requeue_unconfirmed_security(conn, now=LATER)
        self.assertEqual(0, reroute.requeue_unconfirmed_security(
            conn, now='2027-02-01T00:00:00Z'))
        self.assertEqual(1, self._pending(conn))

    def test_a_human_decided_fingerprint_is_left_alone(self):
        """A human verdict outranks the draft; re-queueing re-asks a settled question."""
        conn = self._ledger(human=True)
        self.assertEqual(0, reroute.requeue_unconfirmed_security(conn, now=LATER))
        self.assertEqual(0, self._pending(conn))

    def test_an_already_pending_fingerprint_is_not_queued_twice(self):
        conn = self._ledger(queued=True)
        self.assertEqual(0, reroute.requeue_unconfirmed_security(conn, now=LATER))
        self.assertEqual(1, self._pending(conn))

    def test_an_unverified_security_draft_is_already_correct(self):
        conn = self._ledger(verified=False)
        self.assertEqual(0, reroute.requeue_unconfirmed_security(conn, now=LATER))

    def test_other_categories_are_untouched(self):
        conn = self._ledger(category='bugfix')
        self.assertEqual(0, reroute.requeue_unconfirmed_security(conn, now=LATER))

    def test_a_following_record_does_not_dequeue_the_reopened_item(self):
        conn = self._ledger()
        reroute.requeue_unconfirmed_security(conn, now=LATER)
        verdict_mod.rebuild_current_verdict(conn)
        ledger_mod.resolve_settled_review_items(conn, now=LATER)
        self.assertEqual(1, self._pending(conn))

    def test_a_superseded_generation_is_not_requeued(self):
        conn = self._ledger()
        ledger_mod.supersede_rule(conn, rule_id='llm-triage:m', version=2, superseded_at=LATER)
        self.assertEqual(0, reroute.requeue_unconfirmed_security(conn, now=LATER))

    def test_the_derived_identity_is_registered_and_supersedable(self):
        conn = self._ledger()
        reroute.requeue_unconfirmed_security(conn, now=LATER)
        rid = 'llm-triage:m' + reroute.REQUEUE_SUFFIX
        self.assertEqual(1, conn.execute(
            'SELECT COUNT(*) FROM rule WHERE rule_id = ?', (rid,)).fetchone()[0])

    def test_dry_run_counts_without_writing(self):
        conn = self._ledger()
        self.assertEqual(1, reroute.requeue_unconfirmed_security(
            conn, now=LATER, dry_run=True))
        self.assertEqual(0, self._pending(conn))
