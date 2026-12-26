"""Bounded, scheme-restricted fetching for the pinned curation snapshots.

The three snapshot pullers (``security_tracker``, ``bts``, ``popcon``) each
download one large artifact from the public internet and then parse the whole
thing into memory. They deliberately do not use :class:`divergulent.http.HttpClient`
-- these are one-shot multi-megabyte artifacts, and caching a snapshot in the
response cache would store it twice -- but that also meant they inherited none of
its limits. This module is the piece they were missing: a streaming download with
a per-source ceiling, and a decompression that stops at a ceiling of its own.

Why a ceiling matters even for data we then refuse to believe: the BTS index is
NEGATIVE evidence (see ``bts.py``), so the attack worth bounding is not a forged
row, it is the response that never ends. A snapshot is pulled by an operator at
a terminal, so a bomb costs them a filled disk or a killed process rather than a
silent corruption -- which is why these are ceilings with headroom, not tight
budgets, and why exceeding one is a hard refusal rather than a truncated read.
A truncated snapshot would parse, and a short snapshot is exactly the "silently
replaced good data with bad" failure each puller's refuse-to-write-empty guard
already exists to stop.

``file://`` is deliberately still accepted: an operator pointing ``--url`` at
their own mirrored export is a documented affordance, the URL comes from their
own argv, and the tests use it. What the scheme check buys is everything else
urllib's handlers would otherwise open -- ``ftp:``, and whatever a future handler
registers -- for a value that only ever names an HTTP artifact or a local file.
"""
from __future__ import annotations

import gzip
import os
import urllib.parse
import urllib.request

from divergulent.http import DEFAULT_USER_AGENT

# Schemes a snapshot URL may name. See the module docstring for why ``file`` is
# in the set.
ALLOWED_SCHEMES = frozenset({'http', 'https', 'file'})

# Read size for the streaming copy. Large enough that a 30 MB artifact is a few
# hundred reads, small enough that the overshoot past a ceiling is bounded.
_CHUNK_BYTES = 256 * 1024


class _SchemeRestrictedRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse a redirect whose target scheme is not in :data:`ALLOWED_SCHEMES`."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        scheme = urllib.parse.urlsplit(newurl).scheme.lower()
        if scheme not in ALLOWED_SCHEMES:
            raise ValueError('refusing %r: it redirected to scheme %r' % (req.full_url, scheme))
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_SchemeRestrictedRedirect)


def download(url: str, dest_path: str, *, max_bytes: int, timeout: float,
             user_agent: str = DEFAULT_USER_AGENT) -> int:
    """Stream ``url`` into ``dest_path``; return the byte count.

    Raises :class:`ValueError` for a scheme outside :data:`ALLOWED_SCHEMES`, and
    for a body that reaches ``max_bytes`` -- the partial file is removed, so a
    caller that ignores the exception cannot go on to parse a truncated snapshot.
    The limit is checked against what has been WRITTEN rather than a declared
    ``Content-Length``, which the sender chooses.

    ``dest_path`` must be a scratch path the caller owns: any file there is
    removed on failure. A redirect to a scheme outside the allowed set is refused
    by the opener before it is followed, since urllib would otherwise follow one
    into ``ftp``.
    """
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ALLOWED_SCHEMES:
        raise ValueError('refusing to fetch %r: scheme %r is not one of %s'
                         % (url, scheme, ', '.join(sorted(ALLOWED_SCHEMES))))

    request = urllib.request.Request(url, headers={'User-Agent': user_agent})
    written = 0
    try:
        with _OPENER.open(request, timeout=timeout) as response, \
                open(dest_path, 'wb') as out:
            final_scheme = urllib.parse.urlsplit(response.geturl()).scheme.lower()
            if final_scheme not in ALLOWED_SCHEMES:
                raise ValueError('refusing %r: it redirected to scheme %r' % (url, final_scheme))
            while True:
                chunk = response.read(_CHUNK_BYTES)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError(
                        'refusing %r: body exceeds the %d byte ceiling for this source' % (url, max_bytes))
                out.write(chunk)
    except BaseException:
        # Any failure leaves no file behind: a half-written snapshot that parses
        # is worse than no snapshot at all.
        if os.path.exists(dest_path):
            os.unlink(dest_path)
        raise
    return written


def read_maybe_gzip(path: str, *, max_bytes: int) -> str:
    """Read ``path`` as text, transparently decompressing a gzipped file.

    Detects gzip by its ``\\x1f\\x8b`` magic, so a caller accepts either form
    without saying which. ``max_bytes`` bounds the DECOMPRESSED size: a small
    gzip member expands to as much as the sender chose, so the on-disk ceiling
    the download enforced says nothing about what decompressing it costs. Raises
    :class:`ValueError` past the ceiling rather than returning a prefix.
    """
    with open(path, 'rb') as handle:
        magic = handle.read(2)
        handle.seek(0)
        if magic != b'\x1f\x8b':
            raw = handle.read(max_bytes + 1)
            if len(raw) > max_bytes:
                raise ValueError('refusing %r: it exceeds the %d byte ceiling for this source'
                                 % (path, max_bytes))
            return raw.decode('utf-8', errors='replace')

    with gzip.open(path, 'rb') as gz:
        # One byte past the ceiling is enough to know it was exceeded, and is all
        # that is ever decompressed beyond it.
        raw = gz.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError('refusing %r: it decompresses past the %d byte ceiling for this source'
                         % (path, max_bytes))
    return raw.decode('utf-8', errors='replace')
