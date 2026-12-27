"""The increment observation -- what one upload changed upstream, recorded on its blob.

A collapsed-blob upload carries the whole Debian delta as one patch, so the blob
restates every upload's work and says nothing about which upload did what. The
*increment* is the part one upload changed, and it is what makes a re-reviewed
blob readable: the median upstream change is a couple of lines against a blob
that routinely runs thousands.

An increment describes a patch and does not adjudicate it, so it is an
``observation`` and never a decision; a fingerprint carrying one stays whatever
category its blob was decided to be.

It is keyed on the fingerprint of the *to*-side upload's blob. The observation
table has no package or version column, and for consecutive uploads it needs
none: a blob whose normalised text changed has a different fingerprint from the
upload before it, so within a pair the fingerprint says which upload is meant.
Two consecutive uploads sharing a blob fingerprint have no blob change to review
and get no increment.

Across a whole history that is not quite an identity. A revert restores an
earlier blob exactly, so one fingerprint is then the to-side of two uploads with
two different increments -- measured at two of 395 candidates, both reverts of
the upload immediately before. A fingerprint already carrying a different live
increment is therefore left alone and reported, never superseded or piled on:
the key cannot say which increment is whose, and guessing would make the
ledger's record of one of them wrong.

The counts in ``detail`` are measured from the two unpacked trees rather than
read back out of the diff in ``evidence``, so they stay exact when the diff is
cut at the line ceiling past which a human stops reading. ``truncated`` says the
cut happened and ``max_lines`` says where.

The identity is declared here, in the package, rather than beside the tool that
writes the rows, because the reviewer-facing side reads them back: a kind
spelled in two places is a pair of filters that can fall out of step with each
other, which is the fault the dangerous-construct reconcile in ``record.py``
carries a long warning about.

Curation-side only: no client command imports ``classify/``, and the bundle
exporter drops raw evidence, so no increment reaches a published artefact.
"""
from __future__ import annotations

import dataclasses
import json

# The rule identity recorded on the observation. Bump INCREMENT_VERSION when
# what an increment means changes -- a different line ceiling, a different set
# of files compared -- so the old rows are recognisable as the old rule's.
# Bumping it needs a migration written first: the recorder keys its
# already-recorded check on the version and supersedes nothing, while the read
# below ignores the version on purpose, so a bump on its own appends a second
# row beside a live first one and every re-recorded fingerprint then reads as
# ambiguous.
INCREMENT_VERSION = 1
INCREMENT_KIND = 'increment'
INCREMENT_OBSERVED_BY = 'increment-crawl'


def detail_for(*, source_package: str, from_version: str, to_version: str, added: int, removed: int,
               binary_files: int, max_lines: int | None, truncated: bool) -> str:
    """Canonical JSON detail for one increment observation.

    Stable for one pair measured under one ceiling, which is what lets a second
    run recognise its own row instead of appending beside it.
    """
    return json.dumps(
        {'source_package': source_package,
         'from_version': from_version,
         'to_version': to_version,
         'added': added,
         'removed': removed,
         'changed': added + removed,
         'binary_files': binary_files,
         'max_lines': max_lines,
         'truncated': truncated},
        sort_keys=True)


def detail_fields(detail: str) -> dict:
    """The fields of an increment observation's ``detail``, or ``{}`` if it is not one.

    A reader meets whatever is in the column. An unparseable or non-object
    detail is reported as no fields rather than raised, so one malformed row
    cannot stop a reviewer seeing the rest.
    """
    try:
        fields = json.loads(detail)
    except (TypeError, ValueError):
        return {}
    return fields if isinstance(fields, dict) else {}


@dataclasses.dataclass(frozen=True)
class IncrementObservation:
    """One live increment row, read back for a reviewer.

    ``fields`` is the parsed ``detail`` and is ``{}`` when the column does not
    parse; ``diff`` is the row's ``evidence``, which is the increment text
    itself and may be absent.
    """
    fingerprint: str
    fields: dict
    diff: str | None
    observed_by: str
    rule_version: int
    observed_at: str | None


@dataclasses.dataclass(frozen=True)
class IncrementReport:
    """Every live increment a fingerprint carries, in ledger order.

    A list rather than a single row because a revert can restore an earlier
    blob exactly, putting two uploads with different increments behind one
    fingerprint. The recorder refuses the second, so the table holds one today
    -- but a later run or an imported export can put more there, and the key
    cannot say which upload each belongs to. There is deliberately no accessor
    for "the" increment: a reader that took one would show a reviewer an
    increment belonging to some other upload, with nothing on screen to say so.
    """
    fingerprint: str
    observations: tuple[IncrementObservation, ...]

    @property
    def ambiguous(self) -> bool:
        """Whether the fingerprint carries more than one live increment."""
        return len(self.observations) > 1


def live_increment_for(conn, fingerprint: str) -> IncrementReport | None:
    """The live increment observations on ``fingerprint``, or ``None`` if it carries none.

    Filtered on kind and ``observed_by`` together, which is what an increment is
    appended under: either half alone would match another rule's rows on the
    same fingerprint. ``rule_version`` is deliberately not part of the filter --
    an increment measured under an older rule is still the increment that was
    measured, and hiding it would show a reviewer nothing where there is
    something. The version travels with each row instead.
    """
    from divergulent.classify import ledger as ledger_mod  # lazy: keep this module import-light
    found = []
    for obs in ledger_mod.observations_for(conn, fingerprint):
        if (obs['kind'] == INCREMENT_KIND and obs['observed_by'] == INCREMENT_OBSERVED_BY
                and obs['superseded_at'] is None):
            found.append(IncrementObservation(
                fingerprint=obs['fingerprint'],
                fields=detail_fields(obs['detail']),
                diff=obs['evidence'],
                observed_by=obs['observed_by'],
                rule_version=obs['rule_version'],
                observed_at=obs['observed_at']))
    if not found:
        return None
    return IncrementReport(fingerprint=fingerprint, observations=tuple(found))


def _count(fields: dict, key: str) -> str:
    """One count from a ``detail``, or ``?`` where the row does not carry it as a number."""
    value = fields.get(key)
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else '?'


def _version_pair(fields: dict) -> str:
    """The upload pair a row names, as ``package from..to``, with ``?`` for what it omits."""
    parts = [fields.get(key) for key in ('source_package', 'from_version', 'to_version')]
    package, from_version, to_version = ['?' if not isinstance(part, str) else part for part in parts]
    return '%s %s..%s' % (package, from_version, to_version)


def size_line(observation: IncrementObservation) -> str:
    """One line of an increment's size: the upload pair, its counts, and whether the diff was cut.

    Says what it cannot read rather than guessing: a ``detail`` that did not
    parse, or one missing a count, renders as a line that reports the gap.
    """
    if not observation.fields:
        return 'increment on %s: detail unreadable' % observation.fingerprint
    line = '%s: +%s -%s (%s changed), %s binary files' % (
        _version_pair(observation.fields),
        _count(observation.fields, 'added'), _count(observation.fields, 'removed'),
        _count(observation.fields, 'changed'), _count(observation.fields, 'binary_files'))
    if observation.fields.get('truncated'):
        line += ', diff cut at %s lines' % _count(observation.fields, 'max_lines')
    return line


def ambiguity_note(report: IncrementReport | None) -> str | None:
    """What a reviewer must be told when one fingerprint carries several live increments.

    ``None`` when there is nothing to warn about, which is every fingerprint with
    one increment and every fingerprint with none. One wording for every
    front-end: a reviewer who meets this case in the pager and in the web UI is
    told the same thing, because the two renderings cannot differ about whether
    the ledger knows which upload an increment belongs to.
    """
    if report is None or not report.ambiguous:
        return None
    return ('%d live increments share this fingerprint; the ledger cannot say which upload each '
            'belongs to' % len(report.observations))


def review_blocks(report: IncrementReport | None) -> tuple[dict, ...]:
    """One block per live increment -- its size line and its diff -- for a front-end to render.

    Empty for a fingerprint carrying no increment, so a front-end that iterates
    this renders nothing at all for the common case. Every row is a block:
    iterating is what keeps a reviewer from being shown one increment out of
    several as though it were the increment, which is why no accessor picks one.

    ``diff`` is the increment text or ``None`` where the row carries no evidence;
    a front-end says so rather than rendering an empty reading pane.
    """
    if report is None:
        return ()
    return tuple({'size': size_line(observation),
                  'diff': observation.diff,
                  'rule_version': observation.rule_version,
                  'observed_at': observation.observed_at}
                 for observation in report.observations)


def size_summary(report: IncrementReport) -> str:
    """An increment report as text: one size line, or several under a line naming the ambiguity.

    Rendering is kept apart from retrieval so a caller that wants the diff, or
    the counts as numbers, does not go through text to reach them.
    """
    note = ambiguity_note(report)
    if note is None:
        return size_line(report.observations[0])
    lines = [note]
    lines.extend('  ' + size_line(observation) for observation in report.observations)
    return '\n'.join(lines)
