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

import json

# The rule identity recorded on the observation. Bump INCREMENT_VERSION when
# what an increment means changes -- a different line ceiling, a different set
# of files compared -- so the old rows are recognisable as the old rule's.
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
