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

import re

# C0 and C1 control characters, except the tab and newline a diff legitimately
# contains. Everything shown through the pager is patch text somebody else wrote,
# and a terminal acts on these: cursor movement rewrites what the reviewer has
# already read, and an OSC sequence can address the terminal emulator itself.
_CONTROL_CHARS_RE = re.compile(r'[\x00-\x08\x0b-\x1f\x7f-\x9f]')


def sanitise(text: str) -> str:
    """Render control characters as ``<U+XXXX>`` for display.

    The same shape as ``injection._visible``, and for the same reason: a
    reviewer adjudicating a hostile patch must be able to SEE what is in it, so
    the characters are made legible rather than dropped. Tab and newline are
    left alone -- a diff is made of them.
    """
    return _CONTROL_CHARS_RE.sub(lambda match: '<U+%04X>' % ord(match.group(0)), text)


def default_pager(less_path: "str | None") -> str:
    """The pager used when $PAGER is unset: ``less -FX``, or nothing.

    Notably NOT ``-R``, which passes raw control characters from an
    attacker-authored diff to the reviewer's terminal. ``-F`` quits immediately
    when the content fits one screen; ``-X`` leaves the screen alone.
    """
    return 'less -FX' if less_path else ''
