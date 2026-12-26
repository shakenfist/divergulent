#!/usr/bin/env python3
"""Hand-label sampled patches blind, on two axes, against exactly what the gate reads.

Walks the members of a sampling frame (``sample.py``'s output), renders each one's diff body
through the security-risk gate's own pipeline, asks two questions, and appends the answers to
``--output``. The label set it builds is the measuring stick for the gate, so the gate's answer
must not reach the person holding the stick: nothing here reads, prints or imports the gate's
level, the LLM triage draft or its reasoning, the derived category or verdict, the review queue's
routing reason or the external provenance detail. The source package and patch name are never read
from the ledger or index and never rendered as metadata; the diff body is shown byte for byte as the
gate sees it, so its ``---``/``+++`` paths may still identify the package. The frame's members carry
a band and a provenance detail because the label file needs them for re-weighting; they are copied
from the frame to the output and are never rendered. The frame file itself is not blinded: it sits
beside the labels and lists each member's band and provenance, so the guarantee is that this tool does
not show them, not that the adjudicator could not have looked.

The rendered text is built by calling the gate's helpers in the gate's order --
``triage.diff_body``, then ``generated.project_residue_first`` for a fingerprint carrying a live
``generated-content`` mark, then ``triage.cap_diff`` -- so a label and a score are made against
identical input. Project, then cap: the cap must spend its budget on the hand-written residue.
The cap is ``risk.RISK_MAX_DIFF_CHARS`` clamped down to ``injection.MAX_SCAN_CHARS``, because the
gate is never shown text the injection tripwire did not screen and neither is a human.

Each axis takes ``yes``, ``no`` or ``unclear``. ``unclear`` is a statement about the diff as
shown, not about the adjudicator: a projected and capped diff can genuinely withhold the answer,
and collapsing those into ``no`` would manufacture ground-truth negatives that the gate is then
scored against. Kept separate, they can be reported as their own stratum and bounded in both
directions; folded in either direction they silently move the measured rate.

The axes, their wording and their keys are declared once, in ``PROMPTS``: this tool generates its
keystroke prompts from that declaration and ``adjudicate_web.py`` generates its form from the same
one, so a label file written by either is readable by the other and a session begun in one is
finished in the other.

Every database is opened read-only; the only write is ``--output``, rewritten atomically after
each answer so an interrupted session loses at most the item in hand. No ledger write, no network
and no model call.

Pooling pilot and full-set labels needs both draws from one snapshot of the ledger. The frame's pin
includes the ledger mtime and live observation counts; this tool re-reads both at startup and refuses
a ledger that no longer matches, because live generated-content marks change what an item renders as.
``load_labels`` likewise refuses a label file pinned to a different frame. To work from a snapshot,
make a directory holding a copy of ``ledger.sqlite`` and a symlink to ``bodies/`` (plus, for
``sample.py``, ``fingerprints.sqlite``, ``security_tracker.sqlite`` and ``bts.sqlite``), and pass that
directory as ``corpus_dir`` to both tools.

Run from the repository root with ``PYTHONPATH=.``.

Usage:

    PYTHONPATH=. python3 tools/risk-framing/adjudicate.py <corpus_dir> --frame sample.json \\
        --output labels.json --adjudicator NAME [--readjudicate FINGERPRINT]

Re-running against the same frame and output continues where it stopped and re-asks nothing
already decided. ``--readjudicate FINGERPRINT`` asks for one further independent pass over that
fingerprint, recorded alongside the first rather than replacing it; repeating the fingerprint asks
for one more again, so a finished re-adjudication is not re-asked when the command is re-run with
the same arguments. A member that has no first pass yet is asked once now and re-asked on a later
run, never twice in a row with the diff still on screen. A re-asked item renders byte-identically
to its first pass, the earlier answers are never shown, and nothing says which pass is which.

A larger frame drawn from the same ledger and seed contains every member of a smaller one, so a
pilot's labels carry into the full set; the frame block and each member's inclusion probability are
refreshed from the frame in hand, because enlarging the draw changes them.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import pathlib
import sqlite3
import sys
import time
import typing

from divergulent.classify import generated
from divergulent.classify import injection
from divergulent.classify import measure
from divergulent.classify import risk
from divergulent.classify import terminal
from divergulent.classify import triage


class Choice(typing.NamedTuple):
    """One answer an axis accepts: the key which picks it, and the value recorded for it."""

    key: str
    value: str


class Axis(typing.NamedTuple):
    """One question put to the adjudicator: what it is called, how it reads, what it takes."""

    name: str
    question: str
    choices: tuple[Choice, ...]
    note: str = ''

    @property
    def values(self) -> tuple[str, ...]:
        """Every value this axis records, in the order its choices are offered."""
        return tuple(choice.value for choice in self.choices)


_TRIVALENT = (Choice('y', 'yes'), Choice('n', 'no'), Choice('u', 'unclear'))

AXES = (
    Axis('fixes_security', 'Does this patch address a vulnerability?', _TRIVALENT),
    Axis('alters_mechanism', 'Does it change a security-relevant behaviour?', _TRIVALENT,
         note=('input or bounds validation, sizing, integer handling, auth or permission logic, crypto, '
               'privilege or sandbox handling, escaping of untrusted data, a hardening flag')),
)

CONFIDENCE = Axis('confidence', 'How confident are you in that reading?',
                  (Choice('l', 'low'), Choice('m', 'medium'), Choice('h', 'high')))

# Everything one item is asked, in order. A front end generates its keystroke prompts or its form
# from this declaration and from nothing else, so a consumer adjudicating on other axes replaces
# the declaration rather than either front end.
PROMPTS = AXES + (CONFIDENCE,)

REASON_FIELD = 'reason'
REASON_QUESTION = 'Why, in a line:'

_SKIP = 'skip'
_QUIT = 'quit'
_CONTROLS = {'s': _SKIP, 'q': _QUIT}

_RULE = '=' * 100


class Quit(Exception):
    """The adjudicator asked to stop, or stdin ended."""


class GateDiff(typing.NamedTuple):
    """The text the gate would send for a patch, and the shape of what it cost to get there."""

    text: str
    shown_chars: int
    original_chars: int
    truncated: bool
    projected: bool


def connect_read_only(path: str) -> contextlib.AbstractContextManager[sqlite3.Connection]:
    """A closing, read-only connection to ``path``.

    ``immutable`` is left off on purpose: the ledger may have a live writer, and ``immutable``
    would make SQLite skip the locking which keeps these reads coherent.
    """
    uri = pathlib.Path(path).resolve().as_uri() + '?mode=ro'
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return contextlib.closing(conn)


def read_marks(ledger_path: str) -> dict[str, dict]:
    """``{fingerprint: mark record}`` for every live generated-content mark in the ledger."""
    with connect_read_only(ledger_path) as conn:
        return generated.generated_marks(conn)


def live_ledger_pin(ledger_path: str) -> dict:
    """The ledger half of a frame's pin, read now: mtime and per-kind live observation counts."""
    with connect_read_only(ledger_path) as conn:
        conn.execute('BEGIN')
        counts = {row['kind']: row['n'] for row in conn.execute(
            'SELECT kind, COUNT(*) AS n FROM observation WHERE superseded_at IS NULL GROUP BY kind')}
        mtime = os.path.getmtime(ledger_path)
        conn.rollback()
    return {
        'ledger_mtime': datetime.datetime.fromtimestamp(mtime, tz=datetime.timezone.utc).isoformat(),
        'live_observation_counts': counts,
    }


def check_ledger_pin(ledger_path: str, frame: dict) -> None:
    """Refuse a ledger that has moved since the frame was drawn."""
    live = live_ledger_pin(ledger_path)
    pinned = frame.get('pin', {})
    moved = [key for key in live if pinned.get(key) != live[key]]
    if moved:
        raise ValueError('%s has changed since the frame was drawn (%s); re-run sample.py, or point both '
                         'tools at an unchanging snapshot' % (ledger_path, ', '.join(moved)))


def gate_diff(patch_text: str, mark_files: list[dict] | None = None) -> GateDiff:
    """The gate's own rendering of one patch: claim-stripped, projected if marked, then capped.

    The clamp and the project-then-cap order are copies of score_risk's, which this phase may
    read but not edit; GateInputTestCase asserts byte equality against the gate, so a change
    there fails here rather than silently scoring a different text.
    """
    max_diff_chars = risk.RISK_MAX_DIFF_CHARS
    if max_diff_chars <= 0 or max_diff_chars > injection.MAX_SCAN_CHARS:
        max_diff_chars = injection.MAX_SCAN_CHARS

    body = triage.diff_body(patch_text)
    projected = False
    if mark_files:
        projection = generated.project_residue_first(body, mark_files)
        body = projection.text
        projected = projection.projected
    capped, truncated, original_chars = triage.cap_diff(body, max_diff_chars)
    return GateDiff(text=risk.risk_user_message(capped), shown_chars=len(capped),
                    original_chars=original_chars, truncated=truncated, projected=projected)


def render_item(shown: GateDiff, *, position: int, total: int, fingerprint: str) -> str:
    """The full screen for one item: a position, the fingerprint, and the gate's diff text.

    The text is escaped for the terminal at this point only: ``GateDiff.text`` stays the gate's exact
    bytes, but a hostile body must not repaint or hide part of what is being labelled.

    The position is the member's place in the frame rather than a count of what this session has
    asked, so a re-adjudicated item renders exactly as it did the first time.
    """
    head = 'item %d of %d    %s    %d chars shown' % (position, total, fingerprint, shown.shown_chars)
    return terminal.sanitise('%s\n%s\n%s\n\n%s' % (_RULE, head, _RULE, shown.text))


def load_frame(path: str) -> dict:
    """Read a sampling frame, checking it carries the members this tool needs."""
    with open(path, encoding='utf-8') as handle:
        frame = json.load(handle)
    members = frame.get('members')
    if not isinstance(members, list) or not members:
        raise ValueError('%s: no members; is this a sample.py frame?' % path)
    for member in members:
        missing = [key for key in ('fingerprint', 'representative_sha256') if not member.get(key)]
        missing += [key for key in ('band', 'provenance', 'inclusion_probability') if key not in member]
        if missing:
            raise ValueError('%s: a member is missing %s' % (path, ', '.join(missing)))
    return frame


def new_labels(frame: dict) -> dict:
    """An empty label file for ``frame``, carrying the frame's pin so the set says where it came from."""
    return {
        'pin': frame.get('pin', {}),
        'frame': {
            'population': frame.get('population'),
            'sample_size': frame.get('sample_size'),
            'allocation': frame.get('allocation'),
        },
        'labels': {},
    }


def load_labels(path: str, frame: dict) -> dict:
    """Read an existing label file, or start one. A frame mismatch is refused, not merged.

    A matching pin means the same ledger and the same seed, not the same draw size: enlarging a
    frame keeps every earlier member but changes its stratum's inclusion probability. The frame
    block is therefore taken from the frame in hand on every run, so a label file enlarged after a
    pilot describes the draw it now belongs to rather than the one it started as.
    """
    if not os.path.exists(path):
        return new_labels(frame)
    with open(path, encoding='utf-8') as handle:
        state = json.load(handle)
    if not isinstance(state, dict) or 'labels' not in state:
        raise ValueError('%s is not a label file (no labels); refusing to overwrite it' % path)
    if state.get('pin') != frame.get('pin'):
        raise ValueError('%s was adjudicated against a different frame; labels from two frames '
                         'cannot be pooled, so use a separate output file' % path)
    state['frame'] = new_labels(frame)['frame']
    state.setdefault('labels', {})
    return state


def save_labels(path: str, state: dict) -> None:
    """Write ``state`` over ``path`` atomically, so an interrupted write cannot truncate the set."""
    temporary = '%s.partial' % path
    try:
        with open(temporary, 'w', encoding='utf-8') as handle:
            json.dump(state, handle, sort_keys=True, indent=2)
            handle.write('\n')
        os.replace(temporary, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise


def entry_for(state: dict, member: dict) -> dict:
    """The label entry for ``member``, created from the frame's record of it if it is new.

    ``band`` and ``provenance`` are carried here for re-weighting and are never rendered. They and
    the inclusion probability are refreshed from the frame on every run rather than kept from the
    first: a frame enlarged after a pilot gives its earlier members a new inclusion probability,
    and a label weighted by the pilot's would be weighted wrongly.
    """
    entry = state['labels'].setdefault(member['fingerprint'], {})
    entry.setdefault('fingerprint', member['fingerprint'])
    entry.setdefault('representative_sha256', member['representative_sha256'])
    entry['band'] = member.get('band')
    entry['provenance'] = member.get('provenance')
    entry['inclusion_probability'] = member.get('inclusion_probability')
    entry.setdefault('adjudications', [])
    return entry


def passes_owed(entry: dict, fingerprint: str, readjudicate: list[str]) -> int:
    """How many passes ``fingerprint`` still owes in THIS run.

    A re-adjudication is a second, independent reading, so it is owed only once a first exists: an
    undecided member named in ``--readjudicate`` is asked once now and again next run, rather than
    twice in a row with the diff still on screen.
    """
    done = len(entry['adjudications'])
    if not done:
        return 1
    return max(0, 1 + readjudicate.count(fingerprint) - done)


def prompt(axis: Axis) -> str:
    """Ask ``axis`` until a choice or a control key comes back; raise :class:`Quit` on quit or EOF."""
    keys = '/'.join('%s (%s)' % (choice.value, choice.key) for choice in axis.choices)
    controls = ', '.join('%s (%s)' % (name, key) for key, name in _CONTROLS.items())
    by_key = {choice.key: choice.value for choice in axis.choices}
    question = '%s\n    (%s)' % (axis.question, axis.note) if axis.note else axis.question
    while True:
        try:
            answer = input('\n%s\n  %s, %s: ' % (question, keys, controls)).strip().lower()
        except EOFError:
            print()
            raise Quit()
        if answer in by_key:
            return by_key[answer]
        if _CONTROLS.get(answer) == _QUIT:
            raise Quit()
        if _CONTROLS.get(answer) == _SKIP:
            return _SKIP
        print('  not an answer: %r' % answer)


def answers_from(values) -> dict:
    """One item's answers taken from a ``{name: value}`` mapping; anything off an axis raises.

    A form posts whatever the browser sends, so the declaration's own vocabulary is what accepts
    it. The terminal front end re-asks instead of raising, and neither can record a value the
    other would refuse.
    """
    answers = {}
    for axis in PROMPTS:
        value = values.get(axis.name)
        if value not in axis.values:
            raise ValueError('%s: %r is not one of %s' % (axis.name, value, ', '.join(axis.values)))
        answers[axis.name] = value
    answers[REASON_FIELD] = (values.get(REASON_FIELD) or '').strip()
    return answers


def build_record(answers: dict, shown: GateDiff, *, adjudicator: str,
                 elapsed_seconds: float | None) -> dict:
    """One adjudication in the shape every front end writes: the answers, who, when, and what was read.

    Built here rather than at each front end because labels from two of them are pooled in one
    file and re-analysed together. ``elapsed_seconds`` is ``None`` when the front end could not
    time the reading -- a browser session resumed after a restart, whose page went up before this
    process did -- so a missing timing reads as absent rather than as an instant answer.
    """
    record = dict(answers)
    record.update({
        'adjudicator': adjudicator,
        'recorded_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
        'elapsed_seconds': elapsed_seconds,
        'shown_chars': shown.shown_chars,
        'original_chars': shown.original_chars,
        'truncated': shown.truncated,
        'projected': shown.projected,
    })
    return record


def ask_item(shown: GateDiff, *, adjudicator: str) -> dict | None:
    """Ask every declared question, then the reason. ``None`` means the item was skipped undecided."""
    started = time.monotonic()
    answers = {}
    for axis in PROMPTS:
        answer = prompt(axis)
        if answer == _SKIP:
            return None
        answers[axis.name] = answer
    try:
        answers[REASON_FIELD] = input('\n%s ' % REASON_QUESTION).strip()
    except EOFError:
        print()
        raise Quit()
    return build_record(answers, shown, adjudicator=adjudicator,
                        elapsed_seconds=round(time.monotonic() - started, 3))


def adjudicate(corpus_dir: str, frame: dict, state: dict, output: str, *, adjudicator: str,
               readjudicate: list[str]) -> dict[str, int]:
    """Walk the frame asking for whatever passes are still owed. Returns a tally of what happened."""
    marks = read_marks(os.path.join(corpus_dir, 'ledger.sqlite'))
    members = frame['members']
    tally = dict.fromkeys(('asked', 'skipped', 'unreadable', 'already_done'), 0)

    # Refresh every member's weighting and save before asking anything: a run that asks nothing, or
    # whose last answer precedes a decided member, must still leave the file describing this draw.
    for member in members:
        entry_for(state, member)
    save_labels(output, state)

    for position, member in enumerate(members, start=1):
        fingerprint = member['fingerprint']
        entry = entry_for(state, member)
        owed = passes_owed(entry, fingerprint, readjudicate)
        if owed <= 0:
            tally['already_done'] += 1
            continue
        try:
            patch_text = measure.read_body(corpus_dir, member['representative_sha256'])
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            # Recorded, not just counted, so re-weighting can tell 'no body to read' from
            # 'not yet reached'.
            entry['unreadable'] = type(exc).__name__
            save_labels(output, state)
            print('item %d of %d: body unreadable (%s); left undecided'
                  % (position, len(members), type(exc).__name__), file=sys.stderr)
            tally['unreadable'] += 1
            continue
        if entry.pop('unreadable', None) is not None:
            save_labels(output, state)
        mark = marks.get(fingerprint)
        shown = gate_diff(patch_text, mark['files'] if mark else None)

        # One pass per run: a second reading of the same screen is not independent of the first.
        print('\n%s' % render_item(shown, position=position, total=len(members), fingerprint=fingerprint))
        record = ask_item(shown, adjudicator=adjudicator)
        if record is None:
            tally['skipped'] += 1
            continue
        entry['adjudications'].append(record)
        save_labels(output, state)
        tally['asked'] += 1
    return tally


def print_tally(tally: dict[str, int], state: dict, frame: dict, output: str) -> None:
    """A counts-only summary of the session."""
    # Counted over the frame's own members: a label left behind by a re-draw is still in the
    # file, kept for re-analysis, but must not be reported against a frame it no longer belongs to.
    members = [member['fingerprint'] for member in frame['members']]
    decided = sum(1 for fp in members if state['labels'].get(fp, {}).get('adjudications'))
    total = len(members)
    print('\nadjudicated %d item(s) this session; %d skipped, %d unreadable, %d already decided'
          % (tally['asked'], tally['skipped'], tally['unreadable'], tally['already_done']))
    print('%d of %d frame members now carry a label; wrote %s' % (decided, total, output))


def add_session_arguments(parser: argparse.ArgumentParser) -> None:
    """Declare the arguments every front end takes, so both spell them the same."""
    parser.add_argument('corpus_dir', help='corpus directory holding ledger.sqlite and bodies/')
    parser.add_argument('--frame', required=True, help="sample.py's sampling frame JSON")
    parser.add_argument('--output', required=True, help='label file to append to (created if absent)')
    parser.add_argument('--adjudicator', required=True, help='who is reading, recorded with every answer')
    parser.add_argument('--readjudicate', action='append', default=[], metavar='FINGERPRINT',
                        help='ask for one further independent pass over this member; repeatable')


def open_session(args) -> tuple[dict, dict]:
    """Check one session's arguments and read its ``(frame, labels)``.

    Raises :class:`ValueError` carrying the line to print. A frame mismatch, a moved ledger or an
    output file that is something else are as fatal to a browser session as to a terminal one, so
    both refuse on the same checks in the same order.
    """
    for name, exists in (('ledger.sqlite', os.path.isfile), ('bodies', os.path.isdir)):
        path = os.path.join(args.corpus_dir, name)
        if not exists(path):
            raise ValueError('%s not found' % path)
    if not args.adjudicator.strip():
        raise ValueError('--adjudicator must name someone')
    if os.path.realpath(args.output) == os.path.realpath(args.frame):
        raise ValueError('--output must not be the --frame file; the frame is the pinned input')
    frame = load_frame(args.frame)
    state = load_labels(args.output, frame)
    check_ledger_pin(os.path.join(args.corpus_dir, 'ledger.sqlite'), frame)
    unknown = sorted(set(args.readjudicate) - {member['fingerprint'] for member in frame['members']})
    if unknown:
        raise ValueError('--readjudicate names %d fingerprint(s) absent from %s'
                         % (len(unknown), args.frame))
    return frame, state


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    add_session_arguments(parser)
    args = parser.parse_args(argv)

    try:
        frame, state = open_session(args)
    except (OSError, ValueError, sqlite3.Error) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2

    try:
        tally = adjudicate(args.corpus_dir, frame, state, args.output,
                           adjudicator=args.adjudicator.strip(), readjudicate=args.readjudicate)
    except (Quit, KeyboardInterrupt):
        try:
            save_labels(args.output, state)
        except OSError as exc:
            print('error: %s' % exc, file=sys.stderr)
            return 2
        print('\nstopped; %s holds every answer given' % args.output)
        return 0
    except (OSError, sqlite3.Error) as exc:
        print('error: %s' % exc, file=sys.stderr)
        return 2
    print_tally(tally, state, frame, args.output)
    return 0


if __name__ == '__main__':
    sys.exit(main())
