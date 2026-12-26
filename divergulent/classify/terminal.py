"""Making attacker-authored text safe to show in a terminal.

Everything the review tools display is patch text somebody else wrote, and a
terminal ACTS on control characters: cursor movement rewrites what the reviewer
has already read, and an OSC sequence addresses the terminal emulator itself. A
reviewer adjudicating a hostile patch is the one person who must not be shown a
doctored rendering of it.

Separate from ``review.py`` because it is a property of the output device, not
of the review flow, and because ``$PAGER`` is a choice this module should state
in one place.
"""
from __future__ import annotations

# Tab and newline are what a diff is made of; everything else that is not
# printable is escaped. That is wider than C0/C1: bidi overrides (U+202A-202E,
# U+2066-2069, the Trojan Source vector), zero-width characters and the tag block
# reorder or hide text without moving the cursor.
_KEEP = frozenset('\t\n')


def sanitise(text: str) -> str:
    """Render control characters as ``<U+XXXX>`` for display.

    Escapes every character for which ``str.isprintable()`` is false, as
    ``injection._visible`` does, and for the same reason: a reviewer
    adjudicating a hostile patch must be able to SEE what is in it, so the
    characters are made legible rather than dropped. Tab and newline are left
    alone -- a diff is made of them. CR is escaped deliberately, since it
    rewrites the current line; a CRLF diff therefore shows a marker per line.
    """
    return ''.join(char if char in _KEEP or char.isprintable() else '<U+%04X>' % ord(char) for char in text)


def default_pager(less_path: "str | None") -> str:
    """The pager used when $PAGER is unset: ``less -FX``, or nothing.

    Notably NOT ``-R``, which passes raw control characters from an
    attacker-authored diff to the reviewer's terminal. ``-F`` quits immediately
    when the content fits one screen; ``-X`` leaves the screen alone.
    """
    return 'less -FX' if less_path else ''
