#!/usr/bin/env python3
"""Hand-label sampled patches blind in a browser, over the same frame and label files as the CLI.

A second front end for ``adjudicate.py`` and nothing more: the frame, the label file, the gate's
rendering of a patch, the resume arithmetic and the record shape are that module's code, loaded
here as a sibling (``tools/`` is not an importable package). A pilot begun in the terminal is
finished here and the other way about, because neither tool owns the file.

The reading conditions are the reason it exists. A capped diff in a terminal pager is harder to
read than the same bytes in the review UI, and the measurement this label set produces is a
reading, so the conditions are a variable of it. The renderer is therefore the review UI's --
``diff_lines``, ``file_rows``, ``generated_entries``, ``diff_segments`` and its stylesheet, all
pure and module-level -- over exactly the text ``gate_diff`` returns and over nothing else.
``review.build_review_context`` is deliberately never called: it fetches the original upstream
file and renders the diff in context, which the gate never saw.

Blinding is the point, so the page states the member's position, its fingerprint and the diff.
It never reads or renders the gate's level, the provenance detail, the reach band, the injection
flag, the reviewability band, the source package or version, the patch filename, the LLM draft
category or its reasoning, or the author's claim -- the claim is structurally absent, since
``gate_diff`` starts at ``triage.diff_body``, which cuts everything above the first diff marker.
The index is never opened at all.

Every database is opened read-only and only at startup; the only write is ``--output``. No ledger
write, no network and no model call.

Bound to loopback, with no authentication, exactly as the review UI is: a loopback bind is not on
its own a boundary, since any page in the browser can post to a local port, so every mutating
request must also clear ``review_web.guard_request`` -- a same-origin ``Origin``, a loopback
``Host`` on the bound port, and the per-process CSRF token in both the cookie and the form.

Run from the repository root with ``PYTHONPATH=.``.

Usage:

    PYTHONPATH=. python3 tools/risk-framing/adjudicate_web.py <corpus_dir> --frame sample.json \\
        --output labels.json --adjudicator NAME [--readjudicate FINGERPRINT] [--port 8766]

One pass per item per run, as in the terminal: answering an item takes it off this session's list,
and a re-adjudication named with ``--readjudicate`` is offered by the next run rather than again
on the spot, because a second reading of a page still on screen is not an independent one. An item
whose body cannot be read is recorded as unreadable and the session moves to the next.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import pathlib
import secrets
import sqlite3
import sys
import time

from divergulent.classify import measure
from divergulent.classify import review_web
from divergulent.classify import terminal

# One past the review UI's port, so an operator can run both at once; the guard checks the Host
# and Origin against whatever this is actually bound to.
DEFAULT_PORT = review_web.DEFAULT_PORT + 1


def _load_adjudicate():
    """Load the sibling CLI as a module, by a path derived from this file rather than the cwd."""
    path = pathlib.Path(__file__).resolve().parent / 'adjudicate.py'
    spec = importlib.util.spec_from_file_location('risk_framing_adjudicate', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


adjudicate = _load_adjudicate()


def keymap() -> list[dict]:
    """The declaration as the page's script wants it: one entry per question, key -> value."""
    return [{'name': axis.name, 'keys': {choice.key: choice.value for choice in axis.choices}}
            for axis in adjudicate.PROMPTS]


def number_files(rows: list[dict]) -> list[dict]:
    """Tag each file's opening marker line with its 1-based position in diff order.

    ``diff_lines`` numbers the ``### <path>`` headers the review UI's context view writes, and a
    raw diff body has none; the gate's text is the raw body, so the numbering the files table
    anchors to comes from the ``--- ``/``+++ `` header pair that opens each file instead -- the
    same rule ``split_diff_by_file`` opens a segment on, so these positions and ``file_rows``'s
    own stay one to one and a row's link reaches its block.
    """
    index = 0
    for position, row in enumerate(rows):
        following = rows[position + 1]['text'] if position + 1 < len(rows) else ''
        if row['text'].startswith('--- ') and following.startswith('+++ '):
            index += 1
            row['file_index'] = index
    return rows


def screen(shown) -> dict:
    """The render chunks for one item: the gate's own bytes, read as a diff.

    No generated-content mark is consulted and nothing is collapsed: the projection the gate
    applies has already replaced every marked file's diff with a one-line note, so no marked path
    survives into this text for the review UI's collapse to find. The note is the gate's own
    wording, in the text, and the reader sees exactly that.

    The text is escaped for display first. HTML escaping stops the page being rewritten, but a
    bidi override or a zero-width character is not markup and survives it, reordering or hiding
    source in the browser exactly as it would in a terminal. The adjudicator has to see what the
    patch contains, so the characters are made legible here; ``GateDiff.text`` is untouched, and
    it is that, not this, which must match the gate byte for byte.
    """
    text = terminal.sanitise(shown.text)
    files = review_web.file_rows(text)
    rows = number_files(review_web.diff_lines(text))
    return {'files': files, 'segments': review_web.diff_segments(rows, files, {})}


def create_app(corpus_dir: str, frame: dict, state: dict, output: str, *, adjudicator: str,
               readjudicate: list[str] | None = None, port: int = DEFAULT_PORT):
    """Build the Flask app for one adjudication session over ``frame``, writing ``output``.

    ``state`` is a loaded label file (``adjudicate.load_labels``) and is mutated in place and
    rewritten after every answer, so an interrupted session loses at most the item in hand. The
    ledger is read once, here, for the generated-content marks; no request touches a database.
    """
    from flask import Flask, abort, g, redirect, render_template_string, request, url_for

    app = Flask('risk_framing.adjudicate_web')
    app.config['MAX_CONTENT_LENGTH'] = review_web.MAX_REQUEST_BYTES
    csrf_token = secrets.token_urlsafe(32)
    app.config[review_web.CSRF_CONFIG_KEY] = csrf_token
    app.jinja_env.globals[review_web.CSRF_FIELD] = csrf_token

    readjudicate = list(readjudicate or [])
    members = frame['members']
    positions = {member['fingerprint']: position for position, member in enumerate(members, start=1)}
    by_fingerprint = {member['fingerprint']: member for member in members}
    marks = adjudicate.read_marks(os.path.join(corpus_dir, 'ledger.sqlite'))
    # Fingerprints this run has put on screen, and those whose body it could not read: both are
    # off the list until the next run, the first so a second pass is independent of the first.
    answered: set[str] = set()
    unreadable: set[str] = set()
    served: dict[str, float] = {}

    @app.before_request
    def _guard():
        """Refuse anything that is not this UI talking to itself; see ``guard_request``.

        A ``before_request`` hook rather than a per-route decorator, so a route added later is
        guarded by default: the decorator's failure mode is the mutating route nobody annotated.
        """
        refusal = review_web.guard_request(
            method=request.method, host=request.headers.get('Host'),
            origin=request.headers.get('Origin'),
            cookie_token=request.cookies.get(review_web.CSRF_COOKIE),
            form_token=lambda: request.form.get(review_web.CSRF_FIELD),
            expected_token=csrf_token, port=port)
        if refusal is not None:
            return render_template_string(review_web.FORBIDDEN_TEMPLATE, reason=refusal, port=port), 403
        g.request_is_ours = True
        return None

    @app.after_request
    def _issue_csrf_cookie(response):
        """Plant the CSRF cookie on an accepted request that did not carry it; never on a refused one."""
        if not g.get('request_is_ours'):
            return response
        if request.cookies.get(review_web.CSRF_COOKIE) != csrf_token:
            response.set_cookie(review_web.CSRF_COOKIE, csrf_token, path='/', httponly=True,
                                samesite='Strict')
        return response

    def _owed(fingerprint: str) -> bool:
        """Does ``fingerprint`` still owe this run a pass?"""
        if fingerprint in answered or fingerprint in unreadable:
            return False
        entry = adjudicate.entry_for(state, by_fingerprint[fingerprint])
        return adjudicate.passes_owed(entry, fingerprint, readjudicate) > 0

    def _decided() -> int:
        return sum(1 for member in members
                   if state['labels'].get(member['fingerprint'], {}).get('adjudications'))

    def _shown(member: dict):
        """The gate's rendering of ``member``'s patch, or ``None`` if its body cannot be read.

        An unreadable body is recorded as such rather than merely counted, so re-weighting can
        tell 'no body to read' from 'not yet reached', and it does not end the session.
        """
        fingerprint = member['fingerprint']
        entry = adjudicate.entry_for(state, member)
        try:
            patch_text = measure.read_body(corpus_dir, member['representative_sha256'])
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            entry['unreadable'] = type(exc).__name__
            adjudicate.save_labels(output, state)
            unreadable.add(fingerprint)
            return None
        entry.pop('unreadable', None)
        mark = marks.get(fingerprint)
        return adjudicate.gate_diff(patch_text, mark['files'] if mark else None)

    def _page(member: dict, shown, *, error: str | None = None):
        fingerprint = member['fingerprint']
        served.setdefault(fingerprint, time.monotonic())
        return render_template_string(
            ITEM_TEMPLATE, fingerprint=fingerprint, position=positions[fingerprint],
            total=len(members), decided=_decided(), shown_chars=shown.shown_chars,
            prompts=adjudicate.PROMPTS, reason_field=adjudicate.REASON_FIELD,
            reason_question=adjudicate.REASON_QUESTION, keymap=keymap(), error=error,
            **screen(shown))

    @app.get('/')
    def index():
        """Serve the next item owed, or the session's closing counts when none is."""
        for member in members:
            if _owed(member['fingerprint']):
                return redirect(url_for('item', fingerprint=member['fingerprint']))
        return render_template_string(
            DONE_TEMPLATE, decided=_decided(), total=len(members), unreadable=len(unreadable),
            output=output)

    @app.get('/item/<fingerprint>')
    def item(fingerprint):
        if fingerprint not in by_fingerprint:
            abort(404)
        if not _owed(fingerprint):
            return redirect(url_for('index'))
        member = by_fingerprint[fingerprint]
        shown = _shown(member)
        if shown is None:
            return redirect(url_for('index'))
        return _page(member, shown)

    @app.post('/item/<fingerprint>')
    def record(fingerprint):
        """Record one pass over ``fingerprint`` and move on; a re-post of a decided item is ignored."""
        if fingerprint not in by_fingerprint:
            abort(404)
        if not _owed(fingerprint):
            return redirect(url_for('index'))
        member = by_fingerprint[fingerprint]
        shown = _shown(member)
        if shown is None:
            return redirect(url_for('index'))
        try:
            answers = adjudicate.answers_from(request.form)
        except ValueError as exc:
            return _page(member, shown, error=str(exc)), 400
        started = served.pop(fingerprint, None)
        entry = adjudicate.entry_for(state, member)
        entry['adjudications'].append(adjudicate.build_record(
            answers, shown, adjudicator=adjudicator,
            elapsed_seconds=None if started is None else round(time.monotonic() - started, 3)))
        adjudicate.save_labels(output, state)
        answered.add(fingerprint)
        return redirect(url_for('index'))

    # Refresh every member's weighting and save before serving anything: a session that answers
    # nothing, or whose last answer precedes a decided member, must still leave the file
    # describing the draw in hand rather than the one the pilot was drawn at.
    for member in members:
        adjudicate.entry_for(state, member)
    adjudicate.save_labels(output, state)
    return app


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    adjudicate.add_session_arguments(parser)
    parser.add_argument('--host', default='127.0.0.1', help='loopback host to bind (default: 127.0.0.1)')
    parser.add_argument('--port', type=int, default=DEFAULT_PORT,
                        help='port to bind (default: %d)' % DEFAULT_PORT)
    args = parser.parse_args(argv)

    try:
        host = review_web.require_loopback(args.host)
        frame, state = adjudicate.open_session(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2

    app = create_app(args.corpus_dir, frame, state, args.output,
                     adjudicator=args.adjudicator.strip(), readjudicate=args.readjudicate,
                     port=args.port)
    print('blind adjudication on http://%s:%d/' % (host, args.port))
    # Single user, one in-memory session: serve serially so two tabs cannot answer one item twice.
    app.run(host=host, port=args.port, threaded=False)
    return 0


# ---------------------------------------------------------------------------
# Templates.  Inline strings rendered with render_template_string, whose Jinja environment
# autoescapes -- a diff line carrying < or & cannot break the page.
# ---------------------------------------------------------------------------

_HEAD = review_web._HEAD.replace('{{ title }}', 'adjudicate')

ITEM_TEMPLATE = _HEAD + '''{#
  One diff line -> one span, shared by the plain blocks and the collapsed ones, as in review.
#}{% macro spans(lines) %}{% for line in lines %}<span{% if line.file_index
  %} id="file-{{ line.file_index }}"{% endif
  %} class="{{ line.css }}">{{ line.text }}</span>{% endfor %}{% endmacro %}
<p id="top" class="muted">item {{ position }} of {{ total }} &middot; {{ decided }} with a label
  &middot; {{ shown_chars }} chars shown</p>
<h1 class="mono">{{ fingerprint[:16] }}<span class="muted">{{ fingerprint[16:] }}</span></h1>
{% if error %}<p class="error">{{ error }}</p>{% endif %}
<form method="post" action="/item/{{ fingerprint }}">
  <input type="hidden" name="csrf_token" value="{{ csrf_token }}">
  {% for axis in prompts %}
  <fieldset class="verdict">
    <legend>{{ axis.question }}</legend>
    {% if axis.note %}<p class="muted">{{ axis.note }}</p>{% endif %}
    {% for choice in axis.choices %}
      <label><span class="key">{{ choice.key }}</span>
        <input type="radio" name="{{ axis.name }}" value="{{ choice.value }}" required>
        {{ choice.value }}</label>
    {% endfor %}
  </fieldset>
  {% endfor %}
  <p><input type="text" name="{{ reason_field }}" size="70" placeholder="{{ reason_question }}"></p>
  <button type="submit">Record &amp; next</button>
  <span class="muted">keys: each question's own letter, in order &middot;
    <span class="key">Enter</span> submit &middot; <span class="key">[</span>
    <span class="key">]</span> previous/next change</span>
</form>
{% if files %}
<h2>Files changed ({{ files | length }},
  <span class="add">+{{ files | sum(attribute='added') }}</span>
  <span class="del">-{{ files | sum(attribute='removed') }}</span>)</h2>
<table class="files">
  {% for f in files %}
  <tr>
    <td class="n add">+{{ f.added }}</td>
    <td class="n del">-{{ f.removed }}</td>
    <td><a href="#file-{{ f.index }}">{{ f.path }}</a>{% if f.generated %} <span class="gen"
        title="claims to be generator output; its block below is collapsed">[gen]</span>{% endif %}</td>
  </tr>
  {% endfor %}
</table>
{% endif %}
<h2>What the gate reads</h2>
{% for seg in segments %}{% if seg.generated %}<details class="gen-seg"
  id="file-{{ seg.file_index }}"><summary>{{ seg.path }}
  <span class="add">+{{ seg.added }}</span> <span class="del">-{{ seg.removed }}</span>
  &middot; claims generated{% if seg.signals %} ({{ seg.signals }}){% endif %}{%
  if seg.generator %} &middot; {{ seg.generator }}{% if seg.version %} {{ seg.version }}{%
  endif %}{% endif %}</summary><pre class="diff">{{ spans(seg.lines) }}</pre></details>{%
  else %}<pre class="diff">{{ spans(seg.lines) }}</pre>{% endif %}{% endfor %}
<p class="muted"><a href="#top">back to the questions</a></p>
<script>
var QUESTIONS = {{ keymap | tojson }};
(function () {
  var blocks = Array.prototype.slice.call(document.querySelectorAll('pre.diff .block-start'));
  var idx = -1;
  function jump(delta) {
    if (!blocks.length) return;
    idx = Math.max(0, Math.min(blocks.length - 1, (idx < 0 ? 0 : idx + delta)));
    blocks.forEach(function (b) { b.classList.remove('block-current'); });
    blocks[idx].classList.add('block-current');
    blocks[idx].scrollIntoView({block: 'center'});
  }
  function submit() {
    // Only once every question carries a choice of the reader's own: a keystroke must never
    // commit a question they have not looked at.
    for (var i = 0; i < QUESTIONS.length; i++) {
      if (!document.querySelector('input[name="' + QUESTIONS[i].name + '"]:checked')) return;
    }
    document.querySelector('form').submit();
  }
  function pick(key) {
    // The first unanswered question that takes this key, so the keys read in the order the
    // terminal asks them while every question stays visible and clickable.
    for (var i = 0; i < QUESTIONS.length; i++) {
      var question = QUESTIONS[i];
      var value = question.keys[key];
      if (document.querySelector('input[name="' + question.name + '"]:checked')) continue;
      if (value === undefined) continue;
      var radio = document.querySelector(
        'input[name="' + question.name + '"][value="' + value + '"]');
      if (radio) { radio.checked = true; return true; }
    }
    return false;
  }
  document.addEventListener('keydown', function (e) {
    if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA'
      || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === ']') { e.preventDefault(); jump(1); }
    else if (e.key === '[') { e.preventDefault(); jump(-1); }
    else if (e.key === 'Enter') { e.preventDefault(); submit(); }
    else if (pick(e.key)) e.preventDefault();
  });
})();
</script>
''' + review_web._FOOT

DONE_TEMPLATE = _HEAD + '''
<h1>Nothing owed</h1>
<p>{{ decided }} of {{ total }} frame members carry a label; {{ output }} holds every answer.</p>
{% if unreadable %}<p class="muted">{{ unreadable }} member(s) were left undecided this session
because their body could not be read; the label file records which.</p>{% endif %}
<p class="muted">A further independent pass is asked for with --readjudicate, by the next run: a
second reading of a page still on screen is not an independent one.</p>
''' + review_web._FOOT


if __name__ == '__main__':
    sys.exit(main())
