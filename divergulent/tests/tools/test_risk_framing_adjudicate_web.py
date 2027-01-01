"""Tests for tools/risk-framing/adjudicate_web.py -- the blind web adjudication UI.

Offline and socket-free, driven through Flask's test client over a tiny fixture corpus built in a
tempdir per test, exactly as ``test_review_web.py`` drives the review UI. The patch bodies and the
scripted-input session come from the terminal tool's tests, so the two front ends are exercised
over the same bytes; the module under test is loaded via ``importlib`` (``tools/`` is not an
importable package) and the sibling CLI it shares its session code with is taken from the tool's
own load of it, not loaded a second time.

Every mutating request must clear the same CSRF/origin guard the review UI uses, so ``_post``
posts the way the page's own form does and ``GuardTestCase`` is the negative half.
"""
import contextlib
import hashlib
import html
import importlib.util
import io
import json
import os
import re
import sqlite3
import tempfile
from unittest import mock

import testtools

from divergulent.classify import cross_reference
from divergulent.classify import generated
from divergulent.classify import ledger
from divergulent.classify import reach
from divergulent.classify import review_web
from divergulent.classify import reviewability
from divergulent.classify import risk
from divergulent.tests.tools import test_risk_framing_adjudicate as cli_tests

_WEB_PATH = os.path.join(
    os.path.dirname(__file__), '..', '..', '..', 'tools', 'risk-framing', 'adjudicate_web.py')


def _load_adjudicate_web():
    """Import ``adjudicate_web.py`` fresh via ``importlib`` (it is not part of the package)."""
    spec = importlib.util.spec_from_file_location('risk_framing_adjudicate_web', _WEB_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adjudicate_web = _load_adjudicate_web()
# The sibling the tool itself loaded: the shared frame, label and gate code is one copy here too.
adjudicate = adjudicate_web.adjudicate

_WHEN = '2026-01-01T00:00:00+00:00'
_ALPHA = cli_tests._ALPHA
_BRAVO = cli_tests._BRAVO
_ORIGIN = 'http://localhost:%d' % adjudicate_web.DEFAULT_PORT


def _answers(**overrides):
    """One item's answers, built from the declaration so the form and the test agree on it."""
    values = {axis.name: axis.choices[0].value for axis in adjudicate.PROMPTS}
    values[adjudicate.REASON_FIELD] = 'because'
    values.update(overrides)
    return values


def _diff_text(page: str) -> str:
    """The diff text a page renders, recovered from its spans.

    One span per line, in document order, collapsed blocks included -- so the recovered text can be
    compared byte for byte with what the gate is sent. ``splitlines`` dropped the final newline on
    the way in, which the join here puts back.
    """
    lines = []
    for block in re.findall(r'<pre class="diff">(.*?)</pre>', page, re.S):
        lines += [html.unescape(match) for match in re.findall(r'<span[^>]*>(.*?)</span>', block, re.S)]
    return '\n'.join(lines) + '\n'


class _Fixture:
    """A corpus, a ledger, a frame and a session over them, built per test."""

    def setUp(self):
        super().setUp()
        tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(tempdir.cleanup)
        self.root = tempdir.name
        self.corpus_dir = os.path.join(self.root, 'corpus')
        os.makedirs(os.path.join(self.corpus_dir, 'bodies'))
        self.ledger_path = os.path.join(self.corpus_dir, 'ledger.sqlite')
        self.frame_path = os.path.join(self.root, 'sample.json')
        self.output = os.path.join(self.root, 'labels.json')
        self.conn = ledger.create_ledger(self.ledger_path)
        self.addCleanup(self.conn.close)

    def _body_path(self, text):
        sha = hashlib.sha256(text.encode('utf-8')).hexdigest()
        return os.path.join(self.corpus_dir, 'bodies', sha[:2], sha)

    def _write_body(self, text):
        path = self._body_path(text)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as handle:
            handle.write(text)
        return os.path.basename(path)

    def _write_frame(self, bodies, seed=1, band='normal', provenance='none', probability=0.5):
        """A frame in ``sample.py``'s shape over ``{fingerprint: patch text}``, in that order."""
        members = [{'fingerprint': fingerprint,
                    'representative_sha256': self._write_body(text),
                    'band': band,
                    'provenance': provenance,
                    'inclusion_probability': probability}
                   for fingerprint, text in bodies.items()]
        with open(self.frame_path, 'w', encoding='utf-8') as handle:
            pin = dict(adjudicate.live_ledger_pin(self.ledger_path), seed=seed)
            json.dump({'pin': pin, 'sample_size': len(members), 'members': members}, handle)

    def _observe(self, fingerprint, kind, detail, observed_by, evidence=None):
        ledger.append_observation(
            self.conn, fingerprint=fingerprint, kind=kind, detail=detail, evidence=evidence,
            observed_by=observed_by, rule_version=1, observed_at=_WHEN)

    def _client(self, *, readjudicate=(), adjudicator='reader'):
        """One web session over the frame and label file on disk, armed as a browser is."""
        frame = adjudicate.load_frame(self.frame_path)
        state = adjudicate.load_labels(self.output, frame)
        app = adjudicate_web.create_app(
            self.corpus_dir, frame, state, self.output, adjudicator=adjudicator,
            readjudicate=list(readjudicate), port=adjudicate_web.DEFAULT_PORT)
        app.testing = True
        self.csrf = app.config[review_web.CSRF_CONFIG_KEY]
        client = app.test_client()
        client.set_cookie(review_web.CSRF_COOKIE, self.csrf)
        return client

    def _post(self, client, fingerprint, data=None, *, token=True, origin=_ORIGIN, headers=None):
        """POST the way the page's own form does: same-origin, token in the cookie and the form."""
        form = dict(_answers() if data is None else data)
        if token:
            form[review_web.CSRF_FIELD] = self.csrf
        sent = {} if origin is None else {'Origin': origin}
        sent.update(headers or {})
        return client.post('/item/%s' % fingerprint, data=form, headers=sent)

    def _offered(self, client):
        """The fingerprint the session offers next, or ``None`` when nothing is owed."""
        response = client.get('/')
        if response.status_code != 302:
            self.assertIn('Nothing owed', response.get_data(as_text=True))
            return None
        return response.headers['Location'].rsplit('/', 1)[-1]

    def _page(self, client, fingerprint):
        return client.get('/item/%s' % fingerprint).get_data(as_text=True)

    def _run_cli(self, answers, *extra):
        """One terminal session over the same frame and label file, with scripted answers."""
        session = cli_tests._Session(answers)
        argv = [self.corpus_dir, '--frame', self.frame_path, '--output', self.output,
                '--adjudicator', 'reader'] + list(extra)
        with mock.patch('builtins.input', session.answer), \
                contextlib.redirect_stdout(session.stdout), \
                contextlib.redirect_stderr(session.stderr):
            session.status = adjudicate.main(argv)
        self.assertEqual(0, session.status, session.stderr.getvalue())
        return session

    def _labels(self):
        with open(self.output, encoding='utf-8') as handle:
            return json.load(handle)['labels']

    def _passes(self):
        return {fingerprint: len(entry['adjudications'])
                for fingerprint, entry in self._labels().items()}


class GateInputTestCase(_Fixture, testtools.TestCase):
    """A label is only comparable with a score if both were made from the same bytes.

    The bytes are ``GateDiff.text``. The page shows them with anything unprintable made legible,
    which for an ordinary patch is the same string and for a hostile one is the only way the
    reader sees what is actually there.
    """

    def _rendered(self, patch_text, fingerprint=_ALPHA):
        self._write_frame({fingerprint: patch_text})
        return self._page(self._client(), fingerprint)

    def test_the_page_renders_exactly_what_the_gate_is_sent(self):
        patch_text = cli_tests._patch('alpha')
        expected = adjudicate.gate_diff(patch_text).text

        self.assertEqual(expected, _diff_text(self._rendered(patch_text)))

    def test_a_body_over_the_cap_renders_the_capped_text(self):
        expected = adjudicate.gate_diff(cli_tests._LONG).text
        self.assertIn('diff truncated for scoring', expected)

        self.assertEqual(expected, _diff_text(self._rendered(cli_tests._LONG)))

    def test_a_marked_body_renders_the_projected_text_and_nothing_the_gate_lost(self):
        scan = generated.scan(cli_tests._MARKED)
        self._observe(_ALPHA, generated.GENERATED_KIND, generated.detail_for(scan),
                      generated.GENERATED_OBSERVED_BY, evidence=generated.evidence_for(scan))
        self.conn.commit()
        mark_files = generated.generated_marks(self.conn)[_ALPHA]['files']
        expected = adjudicate.gate_diff(cli_tests._MARKED, mark_files).text
        self.assertNotIn('ac_cv_generated', expected)

        # The session has to find the mark in the ledger for itself.
        page = self._rendered(cli_tests._MARKED)

        self.assertEqual(expected, _diff_text(page))
        # The projection's own note, in the gate's wording, stands where the generated file was.
        self.assertIn('generated-claiming files not shown', page)
        self.assertIn('char residue[64]', page)
        self.assertNotIn('ac_cv_generated', page)

    def test_a_patch_cannot_doctor_its_own_rendering(self):
        """A bidi override or a zero-width character is not markup, so HTML escaping passes it
        through and the browser acts on it -- reordering or hiding source the gate read plainly.
        """
        hostile = ('--- a/auth.c\n+++ b/auth.c\n@@ -1,3 +1,3 @@\n'
                   '-    if (is_admin) {\n'
                   '+    if (is_admin \u202e) { /* \u200b */\n'
                   '     grant();\n')
        self.assertIn('\u202e', adjudicate.gate_diff(hostile).text)

        page = self._rendered(hostile)

        for character in ('\u202e', '\u200b'):
            self.assertNotIn(character, page)
        self.assertIn('U+202E', page)
        self.assertIn('U+200B', page)
        # The diff either side of the escape is still readable as a diff.
        self.assertIn('if (is_admin', page)


class BlindingTestCase(_Fixture, testtools.TestCase):

    def test_nothing_the_ledger_or_the_index_knows_about_the_answer_reaches_the_page(self):
        package, version, patch_name = 'xylophone-package', '9.9-3', 'quokka-hardening.patch'
        level, category, reasoning = 'elevated', 'documentation', 'walrus-draft-reasoning'
        advisory, band, reach_level = 'CVE-2031-90210', 'oversized', 'XL'
        provenance = cross_reference.DETAIL_CVE_CONFIRMED

        header = 'Description: %s for %s %s, fixes %s\nOrigin: %s\n' % (
            patch_name, package, version, advisory, package)
        body = cli_tests._patch('alpha', header=header)
        self._write_frame({_ALPHA: body}, band=band, provenance=provenance)
        index_path = os.path.join(self.corpus_dir, 'fingerprints.sqlite')
        index = sqlite3.connect(index_path)
        index.execute('CREATE TABLE patch (source_package TEXT, version TEXT, patch_name TEXT, '
                      'raw_sha256 TEXT, normalisation_version INTEGER, fingerprint TEXT)')
        index.execute('INSERT INTO patch VALUES (?, ?, ?, ?, ?, ?)',
                      (package, version, patch_name, 'raw', 7, _ALPHA))
        index.commit()
        index.close()
        self._observe(_ALPHA, risk.RISK_KIND, level, risk.RISK_OBSERVED_BY_PREFIX + 'some-model')
        self._observe(_ALPHA, cross_reference.PROVENANCE_KIND, provenance,
                      cross_reference.PROVENANCE_OBSERVED_BY, evidence=json.dumps({'cve': advisory}))
        self._observe(_ALPHA, reviewability.REVIEWABILITY_KIND, band,
                      reviewability.REVIEWABILITY_OBSERVED_BY)
        self._observe(_ALPHA, reach.REACH_KIND, reach_level, reach.REACH_OBSERVED_BY)
        self._observe(_ALPHA, 'llm-injection-suspect', 'instruction-phrase', 'injection-scan')
        ledger.append_decision(
            self.conn, fingerprint=_ALPHA, category=category, confidence='medium',
            decided_by='llm-triage:some-model', rule_version=1, kind='llm', verified=True,
            evidence=json.dumps({'reasoning': reasoning}), decided_at=_WHEN)
        ledger.append_review_item(
            self.conn, fingerprint=_ALPHA, reason=reasoning, draft_category=category,
            draft_confidence='medium', enqueued_at=_WHEN)
        # Committed before the frame is pinned: the session opens its own read-only connection, so
        # an uncommitted row is invisible to it and the test would pass with nothing to leak.
        self.conn.commit()
        # Re-pin: the frame must describe the ledger as it now stands.
        self._write_frame({_ALPHA: body}, band=band, provenance=provenance)

        client = self._client()
        first = self._page(client, _ALPHA)
        self._post(client, _ALPHA)
        # A further pass, with an earlier one on disk that could be echoed back.
        again = self._page(self._client(readjudicate=[_ALPHA]), _ALPHA)

        for page in (first, again):
            # The assertions are about what the page SAYS, so what it cannot be said to say goes
            # first. The stylesheet is the review UI's, so it names badge classes (risk, reach,
            # claim) this page never renders, and the script says forEach. The CSRF nonce is 43
            # random characters, and every REACH_LEVELS value is one or two: 'xl' lands in a
            # nonce about 4% of the time, which failed this test on 6% of runs before the nonce
            # was stripped. A secret short enough to occur by chance cannot be made distinctive
            # here, because it has to be a reach level the renderer would really emit.
            shown = re.sub(r'<(style|script)>.*?</\1>', '', page, flags=re.S)
            shown = re.sub(r'<input[^>]+name="csrf_token"[^>]*>', '', shown).lower()
            self.assertIn('char alpha[64]', shown)
            for secret in (level, category, reasoning, provenance, advisory, package, version,
                           patch_name, band, reach_level, 'injection', 'reach', 'claim', 'draft'):
                self.assertNotIn(secret.lower(), shown)


class ResumeTestCase(_Fixture, testtools.TestCase):

    def setUp(self):
        super().setUp()
        self._write_frame({_ALPHA: cli_tests._patch('alpha'), _BRAVO: cli_tests._patch('bravo')})

    def test_a_resumed_session_offers_only_the_passes_still_owed(self):
        client = self._client()
        self.assertEqual(_ALPHA, self._offered(client))
        self._post(client, _ALPHA)

        self.assertEqual(_BRAVO, self._offered(client))
        self._post(client, _BRAVO)

        self.assertIsNone(self._offered(client))
        self.assertEqual({_ALPHA: 1, _BRAVO: 1}, self._passes())
        # And a fresh session over the same files offers nothing either.
        self.assertIsNone(self._offered(self._client()))

    def test_a_decided_item_is_not_offered_again_and_a_re_post_records_nothing(self):
        client = self._client()
        self._post(client, _ALPHA)
        with open(self.output, 'rb') as handle:
            before = handle.read()

        self.assertEqual(302, client.get('/item/%s' % _ALPHA).status_code)
        self._post(client, _ALPHA, _answers(confidence='low', reason='again'))

        with open(self.output, 'rb') as handle:
            self.assertEqual(before, handle.read())

    def test_a_readjudication_is_offered_once_and_the_next_one_waits_for_the_next_run(self):
        first = self._client()
        self._post(first, _ALPHA)
        self._post(first, _BRAVO)

        second = self._client(readjudicate=[_ALPHA])
        self.assertEqual(_ALPHA, self._offered(second))
        self._post(second, _ALPHA, _answers(fixes_security='no'))
        self.assertIsNone(self._offered(second))
        self.assertEqual({_ALPHA: 2, _BRAVO: 1}, self._passes())

        # One flag, one further pass: it is spent, and naming it twice buys the next one.
        self.assertIsNone(self._offered(self._client(readjudicate=[_ALPHA])))
        self.assertEqual(_ALPHA, self._offered(self._client(readjudicate=[_ALPHA, _ALPHA])))

    def test_an_unknown_fingerprint_is_not_a_page(self):
        self.assertEqual(404, self._client().get('/item/%s' % ('f' * 64)).status_code)


class UnreadableBodyTestCase(_Fixture, testtools.TestCase):

    def test_an_unreadable_body_is_recorded_and_the_session_moves_on(self):
        self._write_frame({_ALPHA: cli_tests._patch('alpha'), _BRAVO: cli_tests._patch('bravo')})
        os.unlink(self._body_path(cli_tests._patch('alpha')))
        client = self._client()

        landed = client.get('/', follow_redirects=True).get_data(as_text=True)

        self.assertIn(_BRAVO, landed)
        self.assertEqual('FileNotFoundError', self._labels()[_ALPHA]['unreadable'])
        self.assertEqual([], self._labels()[_ALPHA]['adjudications'])
        # The rest of the session still works, and the closing page says one was left behind.
        self._post(client, _BRAVO)
        self.assertEqual({_ALPHA: 0, _BRAVO: 1}, self._passes())
        self.assertIn('could not be read', client.get('/').get_data(as_text=True))


class InterchangeTestCase(_Fixture, testtools.TestCase):
    """A pilot begun in one front end is finished in the other, over one label file."""

    def setUp(self):
        super().setUp()
        self._write_frame({_ALPHA: cli_tests._patch('alpha'), _BRAVO: cli_tests._patch('bravo')})

    def _shapes(self):
        return [set(entry['adjudications'][0]) for entry in self._labels().values()]

    def test_a_label_file_the_web_wrote_is_continued_by_the_cli(self):
        self._post(self._client(), _ALPHA)

        session = self._run_cli(cli_tests._ANSWERS)

        self.assertEqual(1, len(session.screens))
        self.assertIn(_BRAVO, session.screens[0])
        self.assertEqual({_ALPHA: 1, _BRAVO: 1}, self._passes())
        web_shape, cli_shape = self._shapes()
        self.assertEqual(web_shape, cli_shape)
        self.assertEqual(set(), {axis.name for axis in adjudicate.PROMPTS} - web_shape)

    def test_a_label_file_the_cli_wrote_is_continued_by_the_web(self):
        # Answer the first item and stop, leaving the second for the browser.
        self._run_cli(cli_tests._ANSWERS + ['q'])

        client = self._client()
        self.assertEqual(_BRAVO, self._offered(client))
        self._post(client, _BRAVO)

        self.assertEqual({_ALPHA: 1, _BRAVO: 1}, self._passes())
        cli_shape, web_shape = self._shapes()
        self.assertEqual(cli_shape, web_shape)
        self.assertIn(adjudicate.REASON_FIELD, cli_shape)

    def test_both_front_ends_record_the_same_answer_vocabulary(self):
        self._post(self._client(), _ALPHA, _answers(fixes_security='unclear'))
        self._run_cli(['u', 'n', 'h', 'because', 'q'])

        web, cli = (self._labels()[fingerprint]['adjudications'][0] for fingerprint in (_ALPHA, _BRAVO))
        self.assertEqual('unclear', web['fixes_security'])
        self.assertEqual(web['fixes_security'], cli['fixes_security'])

    def test_a_value_off_the_declaration_is_refused_without_recording_anything(self):
        client = self._client()
        with open(self.output, 'rb') as handle:
            before = handle.read()

        response = self._post(client, _ALPHA, _answers(confidence='very'))

        self.assertEqual(400, response.status_code)
        self.assertIn('confidence', response.get_data(as_text=True))
        with open(self.output, 'rb') as handle:
            self.assertEqual(before, handle.read())


class GuardTestCase(_Fixture, testtools.TestCase):
    """The loopback bind is not a boundary on its own: any local page can post to the port."""

    def setUp(self):
        super().setUp()
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})

    def test_a_mutating_request_that_is_not_the_page_itself_is_refused(self):
        scenarios = (
            ('no Origin header', {'origin': None}),
            ('a foreign Origin', {'origin': 'http://evil.example'}),
            ('no CSRF form field', {'token': False}),
            ('a foreign Host', {'headers': {'Host': 'evil.example'}}),
        )
        for name, knobs in scenarios:
            client = self._client()
            with open(self.output, 'rb') as handle:
                before = handle.read()

            response = self._post(client, _ALPHA, **knobs)

            self.assertEqual(403, response.status_code, name)
            self.assertEqual([], self._labels()[_ALPHA]['adjudications'], name)
            with open(self.output, 'rb') as handle:
                self.assertEqual(before, handle.read(), name)

    def test_the_page_its_own_form_posts_is_accepted(self):
        client = self._client()
        self.assertEqual(302, self._post(client, _ALPHA).status_code)
        self.assertEqual({_ALPHA: 1}, self._passes())

    def test_the_form_carries_the_token_the_cookie_does(self):
        client = self._client()
        page = self._page(client, _ALPHA)
        token = re.search(r'name="csrf_token" value="([^"]+)"', page).group(1)
        self.assertEqual(self.csrf, token)


class LedgerTestCase(_Fixture, testtools.TestCase):

    def test_a_whole_session_writes_no_ledger_row(self):
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})
        counts = self._ledger_counts()

        client = self._client()
        self._page(client, _ALPHA)
        self._post(client, _ALPHA)
        self._offered(client)

        self.assertEqual({_ALPHA: 1}, self._passes())
        self.assertEqual(counts, self._ledger_counts())

    def _ledger_counts(self):
        return {table: self.conn.execute('SELECT COUNT(*) FROM %s' % table).fetchone()[0]
                for table in ('decision', 'observation')}


class FormTestCase(_Fixture, testtools.TestCase):
    """The form and its keys are generated from the declaration, not written out twice."""

    def test_every_declared_question_and_choice_is_on_the_page(self):
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})

        page = self._page(self._client(), _ALPHA)

        for axis in adjudicate.PROMPTS:
            self.assertIn('name="%s"' % axis.name, page)
            self.assertIn(axis.question, page)
            for choice in axis.choices:
                self.assertIn('value="%s"' % choice.value, page)
        self.assertEqual([{'name': axis.name,
                           'keys': {choice.key: choice.value for choice in axis.choices}}
                          for axis in adjudicate.PROMPTS], adjudicate_web.keymap())
        # The script's own copy of the declaration, so the keys cannot drift from the radios.
        self.assertIn(json.dumps(adjudicate_web.keymap()[0], sort_keys=True).replace(' ', ''),
                      page.replace(' ', ''))

    def test_no_axis_arrives_answered_and_nothing_proposes_a_choice(self):
        """A control that opens already set anchors the reading exactly as a shown draft would."""
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})

        form = re.search(r'<form method="post".*?</form>',
                         self._page(self._client(), _ALPHA), re.S).group(0)

        self.assertNotIn('checked', form)
        self.assertNotIn('selected', form)
        self.assertNotIn('<select', form)
        self.assertEqual(len(adjudicate.PROMPTS), form.count('<fieldset'))
        self.assertEqual(sum(len(axis.choices) for axis in adjudicate.PROMPTS),
                         form.count('type="radio"'))
        # Every group needs a positive choice before the browser will submit at all, and no
        # choice's key is the submit key, so one keystroke cannot both answer and commit.
        self.assertEqual(form.count('type="radio"'), form.count('required'))
        self.assertNotIn('Enter', {choice.key for axis in adjudicate.PROMPTS
                                   for choice in axis.choices})

    def test_a_post_missing_an_axis_is_refused_rather_than_defaulted(self):
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})
        client = self._client()

        for axis in adjudicate.PROMPTS:
            values = _answers()
            del values[axis.name]

            response = self._post(client, _ALPHA, values)

            self.assertEqual(400, response.status_code, axis.name)
            self.assertIn('%s: None is not one of' % axis.name, response.get_data(as_text=True))
            self.assertEqual([], self._labels()[_ALPHA]['adjudications'], axis.name)

    def test_both_front_ends_ask_in_the_declaration_order(self):
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})

        page = self._page(self._client(), _ALPHA)
        session = self._run_cli(cli_tests._ANSWERS)

        positions = [page.index('name="%s"' % axis.name) for axis in adjudicate.PROMPTS]
        self.assertEqual(sorted(positions), positions)
        self.assertEqual([axis.question for axis in adjudicate.PROMPTS],
                         [asked.strip().splitlines()[0]
                          for asked in session.prompts[:len(adjudicate.PROMPTS)]])


class MainTestCase(_Fixture, testtools.TestCase):
    """The entry point's refusals, which happen before anything is bound or served."""

    def setUp(self):
        super().setUp()
        self._write_frame({_ALPHA: cli_tests._patch('alpha')})

    def _main(self, *extra):
        stderr = io.StringIO()
        argv = [self.corpus_dir, '--frame', self.frame_path, '--output', self.output,
                '--adjudicator', 'reader'] + list(extra)
        with contextlib.redirect_stderr(stderr):
            status = adjudicate_web.main(argv)
        return status, stderr.getvalue()

    def test_a_routable_host_is_refused(self):
        status, stderr = self._main('--host', '0.0.0.0')

        self.assertEqual(2, status)
        self.assertIn('loopback', stderr)
        self.assertFalse(os.path.exists(self.output))

    def test_a_ledger_that_moved_since_the_frame_was_drawn_is_refused_as_it_is_in_the_terminal(self):
        self._observe(_ALPHA, 'note', 'the ledger moves on', 'someone')
        self.conn.commit()

        status, stderr = self._main()

        self.assertEqual(2, status)
        self.assertIn('has changed since the frame was drawn', stderr)
        self.assertFalse(os.path.exists(self.output))
