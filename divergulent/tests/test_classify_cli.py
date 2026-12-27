"""Tests for divergulent.classify.cli -- the curation dispatcher.

OFFLINE: the underlying module mains are monkeypatched to recorders, so no real
triage / LLM / web server runs. The dispatcher's job is to resolve the data root
and forward the right argv; that is what these assert.
"""
import io
import os
import pathlib
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import testtools

from divergulent.classify import cli, workspace
from divergulent.classify import corpus as corpus_mod


class DispatcherFixture:

    def _root(self, *, with_ledger=True):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = workspace.init(tmp.name)
        if with_ledger:
            ws.ledger.write_text('')  # a stand-in ledger file
        return ws

    def _run(self, argv):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = cli.main(argv)
        return rc, out.getvalue()


class ForwardingTestCase(DispatcherFixture, testtools.TestCase):

    def test_triage_forwards_ledger_corpus_and_rest(self):
        ws = self._root()
        with mock.patch('divergulent.classify.triage.main', return_value=0) as m:
            rc, _ = self._run(['--data', str(ws.root), 'triage', '--limit', '5'])
        self.assertEqual(0, rc)
        m.assert_called_once_with([str(ws.ledger), str(ws.corpus_dir), '--limit', '5'])

    def test_risk_forwards(self):
        ws = self._root()
        with mock.patch('divergulent.classify.risk.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'risk', '--model', 'claude-sonnet-4-6'])
        m.assert_called_once_with(
            [str(ws.ledger), str(ws.corpus_dir), '--model', 'claude-sonnet-4-6'])

    def test_web_forwards_as_flags(self):
        ws = self._root()
        with mock.patch('divergulent.classify.review_web.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'web'])
        m.assert_called_once_with(['--ledger', str(ws.ledger), '--corpus', str(ws.corpus_dir)])

    def test_report_forwards_ledger_only(self):
        ws = self._root()
        with mock.patch('divergulent.classify.ledger.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'report'])
        m.assert_called_once_with(['report', str(ws.ledger)])

    def test_record_forwards_subcommand_ledger_and_corpus(self):
        ws = self._root()
        with mock.patch('divergulent.classify.ledger.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'record'])
        m.assert_called_once_with(['record', str(ws.ledger), str(ws.corpus_dir)])

    def test_requeue_forwards_subcommand_and_fingerprint(self):
        ws = self._root()
        with mock.patch('divergulent.classify.review.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'requeue', 'deadbeef'])
        m.assert_called_once_with(['requeue', str(ws.ledger), 'deadbeef'])

    def test_review_forwards_subcommand(self):
        ws = self._root()
        with mock.patch('divergulent.classify.review.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'review', '--limit', '3'])
        m.assert_called_once_with(['review', str(ws.ledger), str(ws.corpus_dir), '--limit', '3'])

    def test_popcon_forwards_corpus_and_rest(self):
        ws = self._root()
        with mock.patch('divergulent.classify.popcon.main', return_value=0) as m:
            rc, _ = self._run(['--data', str(ws.root), 'popcon', '--date', '2026-06-28'])
        self.assertEqual(0, rc)
        m.assert_called_once_with([str(ws.corpus_dir), '--date', '2026-06-28'])

    def test_security_tracker_forwards_corpus_and_rest(self):
        ws = self._root()
        with mock.patch('divergulent.classify.security_tracker.main', return_value=0) as m:
            rc, _ = self._run(['--data', str(ws.root), 'security-tracker', '--release', 'trixie'])
        self.assertEqual(0, rc)
        m.assert_called_once_with([str(ws.corpus_dir), '--release', 'trixie'])

    def test_security_tracker_does_not_require_a_ledger(self):
        # Like popcon, security-tracker writes a corpus/*.sqlite snapshot and needs
        # no ledger, so a missing ledger must not block it.
        ws = self._root(with_ledger=False)
        with mock.patch('divergulent.classify.security_tracker.main', return_value=0) as m:
            rc, out = self._run(['--data', str(ws.root), 'security-tracker'])
        self.assertEqual(0, rc)
        self.assertNotIn('no ledger', out)
        m.assert_called_once_with([str(ws.corpus_dir)])

    def test_bts_forwards_corpus_and_does_not_require_a_ledger(self):
        ws = self._root(with_ledger=False)
        with mock.patch('divergulent.classify.bts.main', return_value=0) as m:
            rc, out = self._run(['--data', str(ws.root), 'bts', '--url', 'http://x/bugs'])
        self.assertEqual(0, rc)
        self.assertNotIn('no ledger', out)
        m.assert_called_once_with([str(ws.corpus_dir), '--url', 'http://x/bugs'])

    def test_bundle_forwards_ledger_and_rest(self):
        ws = self._root()
        with mock.patch('divergulent.classify.classification_bundle.main', return_value=0) as m:
            rc, _ = self._run(['--data', str(ws.root), 'bundle', '--release', 'trixie'])
        self.assertEqual(0, rc)
        m.assert_called_once_with([str(ws.ledger), '--release', 'trixie'])

    def test_export_forwards_ledger_and_default_output_dir(self):
        # The dispatcher injects a default --output of <root>/ledger (the tracked
        # export dir); an operator --output in rest would override it (last-wins).
        ws = self._root()
        default_out = os.path.join(str(ws.root), 'ledger')
        with mock.patch('divergulent.classify.export.main', return_value=0) as m:
            rc, _ = self._run(['--data', str(ws.root), 'export'])
        self.assertEqual(0, rc)
        m.assert_called_once_with(['export', str(ws.ledger), '--output', default_out])

    def test_import_forwards_input_and_dest_ledger(self):
        # import REBUILDS the ledger, so it must not require one to pre-exist and it
        # forwards the dest ledger as --ledger with the input JSONL as the positional.
        ws = self._root(with_ledger=False)
        with mock.patch('divergulent.classify.export.main', return_value=0) as m:
            rc, out = self._run(['--data', str(ws.root), 'import', 'in.jsonl'])
        self.assertEqual(0, rc)
        self.assertNotIn('no ledger', out)
        m.assert_called_once_with(['import', 'in.jsonl', '--ledger', str(ws.ledger)])

    def test_popcon_does_not_require_a_ledger(self):
        # popcon writes corpus/popcon.sqlite; it is a corpus-only verb, so a missing
        # ledger must NOT block it (unlike the ledger-consuming verbs).
        ws = self._root(with_ledger=False)
        with mock.patch('divergulent.classify.popcon.main', return_value=0) as m:
            rc, out = self._run(['--data', str(ws.root), 'popcon'])
        self.assertEqual(0, rc)
        self.assertNotIn('no ledger', out)
        m.assert_called_once_with([str(ws.corpus_dir)])


class GuardrailTestCase(DispatcherFixture, testtools.TestCase):

    def test_missing_ledger_is_a_clear_error_not_a_crash(self):
        ws = self._root(with_ledger=False)
        with mock.patch('divergulent.classify.triage.main') as m:
            rc, out = self._run(['--data', str(ws.root), 'triage'])
        self.assertEqual(2, rc)
        self.assertIn('no ledger at', out)
        m.assert_not_called()  # never reached the underlying command

    def test_not_in_a_root_is_a_clear_error(self):
        with mock.patch(
                'divergulent.classify.cli.workspace.find',
                side_effect=workspace.WorkspaceNotFound(
                    'not inside a divergulent data root.\n  run "divergulent-classify init"')):
            rc, out = self._run(['triage'])
        self.assertEqual(2, rc)
        self.assertIn('divergulent-classify init', out)

    def test_init_creates_a_root(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        target = os.path.join(tmp.name, 'newdata')
        rc, out = self._run(['init', target])
        self.assertEqual(0, rc)
        self.assertTrue(os.path.isfile(os.path.join(target, workspace.MARKER)))
        self.assertIn('initialised', out)


class StatusTestCase(DispatcherFixture, testtools.TestCase):

    def _seeded_root(self):
        from divergulent.classify import ledger as ledger_mod
        from divergulent.classify import risk
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = workspace.init(tmp.name)
        conn = ledger_mod.create_ledger(str(ws.ledger))
        self.addCleanup(conn.close)
        # fp1 settled as bugfix; fp2 left as residue and scored HIGH risk.
        ledger_mod.append_decision(
            conn, fingerprint='fp1', category='bugfix', confidence='high',
            decided_by='llm-triage:m', rule_version=1, kind='llm', verified=True,
            evidence='', decided_at='2026-06-26T00:00:00Z', commit=False)
        ledger_mod.append_decision(
            conn, fingerprint='fp2', category='unknown', confidence='low',
            decided_by='substantive', rule_version=1, kind='heuristic', evidence=None,
            decided_at='2026-06-26T00:00:00Z', commit=False)
        risk.record_risk_observation(
            conn, 'fp2', risk.RiskScore(level='high', rank=risk.RISK_RANK['high'], reason='r',
                                        model='m', prompt_version=1, raw_response='{}'),
            now='2026-06-26T00:00:00Z', commit=False)
        ledger_mod.append_review_item(
            conn, fingerprint='fp2', reason='r', draft_category='unknown',
            draft_confidence='low', enqueued_at='2026-06-26T00:00:00Z')
        conn.commit()
        return ws

    def test_status_orients_the_operator(self):
        ws = self._seeded_root()
        rc, out = self._run(['--data', str(ws.root), 'status'])
        self.assertEqual(0, rc)
        self.assertIn('residue (un-settled fingerprints): 1', out)   # fp2
        self.assertIn('bugfix', out)                                  # fp1's verdict
        self.assertIn('high', out)                                    # the risk level
        self.assertIn('elevated+ still in the residue', out)
        self.assertIn('pending human review: 1', out)
        self.assertIn('cache:', out)                                  # best-effort cache line

    def test_status_nudges_when_a_record_run_is_due(self):
        # _seeded_root never recorded reviewability (nor registered the rules), so
        # status must flag that a `record` run is due, and say how to run it.
        ws = self._seeded_root()
        _rc, out = self._run(['--data', str(ws.root), 'status'])
        self.assertIn('a `record` run is due', out)
        self.assertIn('no size tier', out)                 # the coverage-gap reason
        self.assertIn('divergulent-classify record', out)  # the actionable fix

    def test_status_quiet_when_up_to_date(self):
        from divergulent.classify import ledger as ledger_mod
        from divergulent.classify import reviewability
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        ws = workspace.init(tmp.name)
        conn = ledger_mod.create_ledger(str(ws.ledger))
        self.addCleanup(conn.close)
        # Rules registered AND every verdict has a reviewability tier -> no drift,
        # no coverage gap, so status stays silent about `record`.
        ledger_mod.register_rules(conn, ledger_mod.default_registry())
        ledger_mod.append_decision(
            conn, fingerprint='fp1', category='bugfix', confidence='high',
            decided_by='substantive', rule_version=1, kind='heuristic', evidence=None,
            decided_at='2026-06-26T00:00:00Z', commit=False)
        ledger_mod.append_observation(
            conn, fingerprint='fp1', kind=reviewability.REVIEWABILITY_KIND, detail='normal',
            evidence='{}', observed_by=reviewability.REVIEWABILITY_OBSERVED_BY,
            rule_version=reviewability.REVIEWABILITY_VERSION, observed_at='2026-06-26T00:00:00Z')
        conn.commit()
        _rc, out = self._run(['--data', str(ws.root), 'status'])
        self.assertNotIn('a `record` run is due', out)


class CacheAgeTestCase(testtools.TestCase):

    def test_age_and_staleness(self):
        import datetime
        now = datetime.datetime(2026, 6, 26, tzinfo=datetime.timezone.utc)
        self.assertEqual(0, cli._age_days('2026-06-26T00:00:00Z', now=now))
        self.assertEqual(30, cli._age_days('2026-05-27T00:00:00Z', now=now))
        self.assertIsNone(cli._age_days('not a timestamp', now=now))
        self.assertGreater(cli._age_days('2026-05-01T00:00:00Z', now=now), cli.CACHE_STALE_DAYS)


class CorpusVerbTestCase(DispatcherFixture, testtools.TestCase):
    """``corpus`` is a verb like every other input refresh.

    It was reachable only as ``python -m divergulent.classify.corpus``, which is
    why intake stopped without anyone noticing: every other input is a verb that
    ~/bin/divergulent-review calls, so only this one could fall out of the loop.
    """

    def test_the_verb_is_offered(self):
        self.assertIn('corpus', cli._ALL_VERBS)
        self.assertIn('corpus', cli._CORPUS_VERBS)

    def test_it_needs_no_ledger(self):
        # Corpus-only, like popcon: a fresh root must be able to crawl.
        self.assertNotIn('corpus', cli._NEEDS_LEDGER)

    def test_it_discovers_the_stored_bundle_and_passes_the_corpus_dir(self):
        # stored_path is declared `-> Path` and returns one, so the mock returns one
        # too. An earlier version of this test handed back a str, which is how a
        # TypeError reached a review run: argparse subscripts argv[0], the str agreed
        # with the assertion, and nothing here ever saw a Path.
        ws = self._root()
        stored = os.path.join(str(ws.cache_dir), 'bundle.json.gz')
        with open(stored, 'w', encoding='utf-8') as handle:
            handle.write('x')
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.bundle.stored_path',
                           return_value=pathlib.Path(stored)), \
                mock.patch('divergulent.classify.corpus.main', return_value=0) as m:
            rc, _ = self._run(['--data', str(ws.root), 'corpus', '--max-workers', '4'])
        self.assertEqual(0, rc)
        m.assert_called_once_with([stored, str(ws.corpus_dir), '--max-workers', '4'])

    def test_every_forwarded_argument_is_a_string(self):
        # The dispatcher builds argv, and argparse requires strings: it indexes
        # arg_string[0] to find the prefix character, which raises TypeError on a
        # Path rather than reading as a positional. Asserting the whole argv rather
        # than the bundle path alone means the next discovered input cannot
        # reintroduce this by being forwarded unconverted.
        ws = self._root()
        stored = os.path.join(str(ws.cache_dir), 'bundle.json.gz')
        with open(stored, 'w', encoding='utf-8') as handle:
            handle.write('x')
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.bundle.stored_path',
                           return_value=pathlib.Path(stored)), \
                mock.patch('divergulent.classify.corpus.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'corpus'])
        forwarded = m.call_args[0][0]
        self.assertTrue(all(isinstance(a, str) for a in forwarded),
                        'non-string forwarded to corpus.main: %r' % (forwarded,))

    def test_an_explicit_bundle_path_wins(self):
        ws = self._root()
        with mock.patch('divergulent.classify.corpus.main', return_value=0) as m:
            self._run(['--data', str(ws.root), 'corpus', '/tmp/other.json.gz', '--quiet'])
        m.assert_called_once_with(['/tmp/other.json.gz', str(ws.corpus_dir), '--quiet'])

    def test_a_missing_bundle_is_an_error_not_a_crawl(self):
        ws = self._root()
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.bundle.stored_path',
                           return_value=os.path.join(str(ws.cache_dir), 'absent.gz')), \
                mock.patch('divergulent.classify.corpus.main', return_value=0) as m:
            rc, out = self._run(['--data', str(ws.root), 'corpus'])
        self.assertEqual(2, rc)
        self.assertIn('no bundle stored', out)
        m.assert_not_called()


class CorpusReportTestCase(testtools.TestCase):
    """The status line that would have shown the stall."""

    def _report(self, total, crawled):
        cov = corpus_mod.CorpusCoverage(total=total, crawled=crawled)
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.bundle.stored_path', return_value=__file__):
            return cli._corpus_report('/nonexistent-corpus', coverage=lambda *a: cov)

    def test_a_shortfall_is_named_with_the_remedy(self):
        line, uncrawled = self._report(18854, 18493)
        self.assertEqual(361, uncrawled)
        self.assertIn('361 NOT CRAWLED', line)
        self.assertIn('divergulent-classify corpus', line)

    def test_a_complete_corpus_reports_quietly(self):
        line, uncrawled = self._report(18854, 18854)
        self.assertEqual(0, uncrawled)
        self.assertNotIn('NOT CRAWLED', line)

    def test_it_never_raises(self):
        # Best-effort: status must not die because an input could not be inspected.
        def boom(*_args):
            raise RuntimeError('bundle unreadable')
        with mock.patch('divergulent.cli._detect_release', return_value='trixie'), \
                mock.patch('divergulent.bundle.stored_path', return_value=__file__):
            line, uncrawled = cli._corpus_report('/x', coverage=boom)
        self.assertIn('unavailable', line)
        self.assertEqual(0, uncrawled)
