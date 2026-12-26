'''Tier 2 divergence: classify carried patches via apt source packages.

Uses the local apt toolchain to download a source package from the configured
mirror, extracts ``debian/patches`` from its ``.debian.tar.*``, and classifies
each patch with ``dep3`` — giving the full Debian-only / forwarded / unknown
breakdown at whole-machine scale without making one web request per patch.

This relies on the Debian mirror network (built for bulk) rather than a single
web service, but it requires source (``deb-src``) indices; ``deb_src_available``
lets callers degrade clearly when they are absent.
'''
from __future__ import annotations

import email.utils
import glob
import hashlib
import http.client
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from debian import deb822  # type: ignore[import-untyped]

from divergulent.http import DEFAULT_USER_AGENT
from divergulent.sources.debian_patches import (
    DivergenceState, PackagePatches, PatchDetail, patch_detail)


_PATCHES_PREFIX = 'debian/patches/'

_FETCH_TIMEOUT = 30
# Read size for digest verification. The packaging files are small (a .dsc is a
# few KB, a .debian.tar.* a few MB), so this is about not reading a surprising
# one whole rather than about throughput.
_HASH_CHUNK_BYTES = 256 * 1024


def _run(args: list[str], cwd: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, text=True, cwd=cwd)


def deb_src_available(run: Callable[..., subprocess.CompletedProcess] = _run) -> bool:
    '''True if apt has source (deb-src) indices configured.'''
    result = run(['apt-get', 'indextargets', '--format', '$(CREATED_BY)'])
    return result.returncode == 0 and 'Sources' in result.stdout


@dataclass(frozen=True)
class _SourceFile:
    '''One file apt named, with the integrity data apt named it with.

    ``size`` and ``sha256`` come from the ``Sources`` index, which apt has
    already authenticated against the archive signature; they are ``None`` only
    when a line does not carry them (see :func:`_source_uris`).
    '''

    url: str
    size: int | None
    sha256: str | None


def _parse_uri_line(line: str) -> _SourceFile | None:
    '''Parse one ``--print-uris`` line into a :class:`_SourceFile`, or None.

    The line is ``'<url>' <filename> <size> <SHA256:hex>``. Only the URL is
    required: a mirror or an apt version that names a different digest (or
    none) still yields a fetchable file, just an unverifiable one, which is
    strictly what we had before this parsed anything at all.
    '''
    line = line.strip()
    if not line.startswith("'"):
        return None
    parts = line.split("'")
    if len(parts) < 3:
        return None
    url = parts[1]
    if not url:
        return None
    fields = parts[2].split()
    size = sha256 = None
    if len(fields) >= 2:
        try:
            size = int(fields[1])
        except ValueError:
            size = None
    for field in fields[2:]:
        if field.lower().startswith('sha256:'):
            sha256 = field.split(':', 1)[1].lower()
            break
    return _SourceFile(url=url, size=size, sha256=sha256)


def _source_uris(source_package: str, version: str,
                 run: Callable[..., subprocess.CompletedProcess] = _run
                 ) -> tuple[_SourceFile | None, _SourceFile | None]:
    '''Resolve the (.dsc, .debian.tar.*) mirror files for a source version.

    Uses ``apt-get source --print-uris`` (the user's configured mirror) without
    downloading, so we can fetch only the small packaging files and skip the
    potentially huge .orig tarball. Returns (None, None) if it cannot resolve.

    Each line carries the size and SHA256 from the ``Sources`` index alongside
    the URL, and those are kept: the mirror is plain HTTP by default, so they
    are the only thing that makes the download something better than whatever
    answered. See :func:`_verify_download`.
    '''
    result = run(['apt-get', 'source', '--print-uris', '--only-source', '%s=%s' % (source_package, version)])
    if result.returncode != 0:
        return None, None
    dsc = debian = None
    for line in result.stdout.splitlines():
        entry = _parse_uri_line(line)
        if entry is None:
            continue
        if entry.url.endswith('.dsc'):
            dsc = entry
        elif '.debian.tar.' in entry.url:
            debian = entry
    return dsc, debian


class _KeepAliveFetcher:
    '''Fetch files reusing one keep-alive HTTP connection per worker thread.

    The corpus crawl fetches ~37k files from a single mirror host. A fresh
    ``urllib.request.urlopen`` per file re-resolves DNS and reopens TCP every
    time, which hammered a home DNS server with ~37k identical lookups. This
    fetcher keeps a per-thread ``http.client.HTTPConnection`` keyed by the
    (host, port) actually connected to -- the proxy when proxied, else the
    target -- so each worker resolves DNS and opens a socket roughly once
    rather than once per file.

    It only handles the plain-HTTP target case (optionally through a plain-HTTP
    proxy); anything else (https targets, non-HTTP/unexpected proxy schemes)
    falls back to ``urllib.request.urlopen`` so correctness never depends on the
    reuse path. The proxy decision uses ``urllib`` semantics
    (``getproxies()``/``proxy_bypass``) so it matches what urllib would do today
    and honours ``HTTP_PROXY``/``http_proxy`` on the CI runner.
    '''

    def __init__(self) -> None:
        # Per-thread connection cache. http.client.HTTPConnection is not
        # thread-safe, but each worker thread gets its own connections, so we
        # never share a connection across threads.
        self._local = threading.local()

    def _connection(self, host: str, port: int) -> http.client.HTTPConnection:
        '''Return a cached connection for (host, port), creating one if needed.'''
        cache = getattr(self._local, 'connections', None)
        if cache is None:
            cache = self._local.connections = {}
        key = (host, port)
        conn = cache.get(key)
        if conn is None:
            conn = cache[key] = http.client.HTTPConnection(host, port, timeout=_FETCH_TIMEOUT)
        return conn

    def _drop(self, host: str, port: int) -> None:
        '''Discard a cached connection that errored, so the next call reconnects.'''
        cache = getattr(self._local, 'connections', None)
        if cache is None:
            return
        conn = cache.pop((host, port), None)
        if conn is not None:
            conn.close()

    def fetch(self, url: str, dest_path: str) -> None:
        parsed = urllib.parse.urlsplit(url)
        # Only the plain-HTTP target case (optionally via a plain-HTTP proxy)
        # uses the keep-alive path; everything else falls back to urllib so
        # correctness never depends on the reuse path.
        if parsed.scheme != 'http' or not parsed.hostname:
            self._fallback(url, dest_path)
            return

        proxies = urllib.request.getproxies()
        proxy = proxies.get('http')
        if proxy and not urllib.request.proxy_bypass(parsed.hostname):
            proxy_parts = urllib.parse.urlsplit(proxy if '://' in proxy else 'http://' + proxy)
            if proxy_parts.scheme not in ('', 'http') or not proxy_parts.hostname:
                self._fallback(url, dest_path)
                return
            # Proxied: reuse the connection to the PROXY and send the absolute
            # URI in the request line (GET http://target/path HTTP/1.1).
            conn_host = proxy_parts.hostname
            conn_port = proxy_parts.port or 80
            request_target = url
        else:
            # Direct: reuse the connection to the TARGET and send origin-form.
            conn_host = parsed.hostname
            conn_port = parsed.port or 80
            request_target = parsed.path or '/'
            if parsed.query:
                request_target += '?' + parsed.query

        target_host = parsed.netloc
        headers = {
            'User-Agent': DEFAULT_USER_AGENT,
            'Host': target_host,
            'Connection': 'keep-alive',
        }
        self._request_with_retry(conn_host, conn_port, request_target, headers, dest_path)

    def _request_with_retry(self, host: str, port: int, request_target: str,
                            headers: dict[str, str], dest_path: str) -> None:
        '''Issue the request, recreating the connection and retrying once.

        A server may close an idle keep-alive connection between requests; that
        surfaces as a connection-level error on the next use. We retry once on a
        fresh connection before giving up so a dropped idle socket is invisible
        to the caller.
        '''
        for attempt in range(2):
            conn = self._connection(host, port)
            try:
                conn.request('GET', request_target, headers=headers)
                response = conn.getresponse()
                if not 200 <= response.status < 300:
                    # Drain the body so the connection stays reusable, then raise
                    # so the caller's existing error handling sees a failed fetch
                    # rather than an error body written to disk.
                    response.read()
                    raise http.client.HTTPException(
                        'GET %s returned HTTP %d' % (request_target, response.status))
                # copyfileobj reads to EOF, leaving the connection reusable.
                with open(dest_path, 'wb') as out:
                    shutil.copyfileobj(response, out)
                return
            except http.client.HTTPException:
                # A non-2xx is a real failure, not a stale socket: drop the
                # connection and propagate without a futile retry.
                self._drop(host, port)
                raise
            except (ConnectionError, OSError):
                # A connection-level error likely means the keep-alive socket
                # was closed; drop it and, on the first attempt, retry fresh.
                self._drop(host, port)
                if attempt == 1:
                    raise

    @staticmethod
    def _fallback(url: str, dest_path: str) -> None:
        request = urllib.request.Request(url, headers={'User-Agent': DEFAULT_USER_AGENT})
        with urllib.request.urlopen(request, timeout=_FETCH_TIMEOUT) as response, open(dest_path, 'wb') as out:
            shutil.copyfileobj(response, out)


_FETCHER = _KeepAliveFetcher()


def _fetch_file(url: str, dest_path: str) -> None:
    '''Fetch ``url`` to ``dest_path``, reusing a per-thread keep-alive connection.

    Preserves the original signature and behaviour (writes the body, raises on
    failure) so ``_download_source`` and the injectable seams are unchanged.
    '''
    _FETCHER.fetch(url, dest_path)


class DownloadVerificationError(ValueError):
    '''A downloaded file did not match the size or digest apt gave for it.'''


def _verify_download(path: str, entry: _SourceFile) -> None:
    '''Check a downloaded file against the size and digest apt gave for it.

    Raises :class:`DownloadVerificationError` on a mismatch, which the corpus crawl records as
    a package-row fetch error (and retries on resume) rather than carrying the
    body into the content-addressed store. Verifies whatever apt provided: a
    line with no SHA256 leaves the file unverified, which is what every
    download was before this check existed, rather than a refusal that would
    turn an unusual-but-honest mirror into an unusable one.

    Size is checked first because it is free and it is what a truncated
    transfer trips; the digest is what a substituted body trips.
    '''
    if entry.size is not None:
        actual_size = os.path.getsize(path)
        if actual_size != entry.size:
            raise DownloadVerificationError('%s is %d bytes, apt said %d'
                                            % (os.path.basename(path), actual_size, entry.size))
    if entry.sha256 is None:
        return
    digest = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(_HASH_CHUNK_BYTES), b''):
            digest.update(chunk)
    actual = digest.hexdigest()
    if actual != entry.sha256:
        raise DownloadVerificationError('%s has sha256 %s, apt said %s'
                                        % (os.path.basename(path), actual, entry.sha256))


def _download_source(source_package: str, version: str, dest_dir: str,
                     run: Callable[..., subprocess.CompletedProcess] = _run,
                     fetch: Callable[[str, str], None] = _fetch_file) -> bool:
    '''Fetch only the .dsc and .debian.tar.* into dest_dir; False if unresolved.

    Deliberately skips the .orig tarball: we only need the packaging to read
    debian/patches, and downloading upstream source per package would be huge.

    Each file is verified against the size and digest from apt's authenticated
    ``Sources`` index before the caller reads it (:func:`_verify_download`); a
    mismatch raises rather than returning False, because "apt could not resolve
    this package" and "the mirror served something else" are not the same
    answer and must not read the same in the manifest.
    '''
    dsc, debian = _source_uris(source_package, version, run=run)
    if dsc is None:
        return False
    for entry in (dsc, debian):
        if entry is None:
            continue
        path = os.path.join(dest_dir, os.path.basename(entry.url))
        fetch(entry.url, path)
        _verify_download(path, entry)
    return True


def _read_format(dest_dir: str) -> str | None:
    dscs = glob.glob(os.path.join(dest_dir, '*.dsc'))
    if not dscs:
        return None
    with open(dscs[0]) as handle:
        return deb822.Dsc(handle).get('Format')


def _member(tar: tarfile.TarFile, path: str):
    for candidate in (path, './' + path):
        try:
            return tar.getmember(candidate)
        except KeyError:
            continue
    return None


def _read(tar: tarfile.TarFile, member) -> str:
    handle = tar.extractfile(member)
    return handle.read().decode('utf-8', 'replace') if handle is not None else ''


def _extract_patches(dest_dir: str) -> dict[str, str] | None:
    '''Return {patch_name: text} from the source's debian/patches, or None.

    None means there is no quilt patch series (e.g. a native or 1.0 source).
    '''
    debian_tars = glob.glob(os.path.join(dest_dir, '*.debian.tar.*'))
    if not debian_tars:
        return None
    texts: dict[str, str] = {}
    with tarfile.open(debian_tars[0], 'r:*') as tar:
        series = _member(tar, _PATCHES_PREFIX + 'series')
        if series is None:
            return {}
        for line in _read(tar, series).splitlines():
            entry = line.strip()
            if not entry or entry.startswith('#'):
                continue
            name = entry.split()[0]  # series entries may carry trailing options
            member = _member(tar, _PATCHES_PREFIX + name)
            if member is not None:
                texts[name] = _read(tar, member)
    return texts


_CHANGELOG_TRAILER = re.compile(r'^ -- .+?  +(.+?)\s*$', re.MULTILINE)


def _changelog_date(text: str) -> str | None:
    '''The ISO ``YYYY-MM-DD`` date of the TOP ``debian/changelog`` entry, or None.

    Reads only the first ``" -- maintainer  <RFC2822 date>"`` trailer (the most
    recent entry's upload date) and normalises it -- no full-history parse. A
    missing or unparseable date yields ``None``.
    '''
    match = _CHANGELOG_TRAILER.search(text)
    if match is None:
        return None
    try:
        when = email.utils.parsedate_to_datetime(match.group(1))
    except (TypeError, ValueError):
        return None
    return when.date().isoformat() if when is not None else None


def _extract_changelog_date(dest_dir: str) -> str | None:
    '''The package's last-upload date from ``debian/changelog`` in the debian tar.

    The same ``.debian.tar.*`` ``_extract_patches`` reads, so no extra download.
    ``None`` when there is no debian tar (native / non-quilt) or no changelog.
    '''
    debian_tars = glob.glob(os.path.join(dest_dir, '*.debian.tar.*'))
    if not debian_tars:
        return None
    with tarfile.open(debian_tars[0], 'r:*') as tar:
        member = _member(tar, 'debian/changelog')
        if member is None:
            return None
        return _changelog_date(_read(tar, member))


def _read_binaries(dest_dir: str) -> list[str]:
    '''The binary package names the source builds, from the ``.dsc`` ``Binary:``.

    The reach axis maps a source to popcon install counts (max over its binaries),
    so it needs the source's binary names -- read for free from the already-
    downloaded ``.dsc`` (the same file ``_read_format`` reads). The ``Binary``
    field is comma-separated and may be folded across lines. Empty list when there
    is no ``.dsc`` or no ``Binary`` field.
    '''
    dscs = glob.glob(os.path.join(dest_dir, '*.dsc'))
    if not dscs:
        return []
    with open(dscs[0]) as handle:
        value = deb822.Dsc(handle).get('Binary') or ''
    return [name.strip() for name in value.replace('\n', ' ').split(',') if name.strip()]


def _control_synopsis(text: str, source_package: str) -> str | None:
    """The one-line description for ``source_package`` from a ``debian/control`` text.

    ``Description:`` is a per-BINARY-package field, but the corpus is keyed by
    source package, so one stanza must speak for the whole source: the binary
    named exactly like the source when there is one (the usual convention), else
    the FIRST binary stanza carrying a description. Only the first line -- the
    short synopsis -- is kept. ``None`` when no binary stanza has a description.
    """
    fallback = None
    for stanza in deb822.Deb822.iter_paragraphs(text.splitlines()):
        description = stanza.get('Description') or ''
        synopsis = description.splitlines()[0].strip() if description else ''
        if not stanza.get('Package') or not synopsis:
            continue
        if stanza['Package'] == source_package:
            return synopsis
        if fallback is None:
            fallback = synopsis
    return fallback


def _extract_description(dest_dir: str, source_package: str) -> str | None:
    """The package's one-line synopsis from ``debian/control`` in the debian tar.

    The same ``.debian.tar.*`` ``_extract_patches`` reads, so no extra download.
    ``None`` when there is no debian tar (native / non-quilt) or no control file.
    """
    debian_tars = glob.glob(os.path.join(dest_dir, '*.debian.tar.*'))
    if not debian_tars:
        return None
    with tarfile.open(debian_tars[0], 'r:*') as tar:
        member = _member(tar, 'debian/control')
        if member is None:
            return None
        return _control_synopsis(_read(tar, member), source_package)


def _fetch_source(source_package: str, version: str, *, download: Callable[..., bool]
                  ) -> tuple[str | None, dict[str, str] | None, str | None, list[str], str | None]:
    '''Download once; return ``(source_format, texts, changelog_date, binaries, description)``.

    The shared core of :func:`fetch_patch_texts` (texts only) and
    :func:`fetch_source_details` (texts + the package's changelog date + binary
    names + description synopsis), so both cost a single ``.dsc`` +
    ``.debian.tar.*`` download.
    '''
    with tempfile.TemporaryDirectory() as dest:
        if not download(source_package, version, dest):
            return None, None, None, [], None
        source_format = _read_format(dest)
        changelog_date = _extract_changelog_date(dest)
        binaries = _read_binaries(dest)
        description = _extract_description(dest, source_package)
        if 'native' in (source_format or '').lower():
            return source_format, None, changelog_date, binaries, description
        return source_format, _extract_patches(dest), changelog_date, binaries, description


def fetch_patch_texts(source_package: str, version: str, *,
                      download: Callable[..., bool] = _download_source) -> tuple[str | None, dict[str, str] | None]:
    '''Fetch a source version and return ``(source_format, {patch_name: raw_text})``.

    This is the reusable acquisition half of ``AptSourcePatches.details()``: it
    downloads only the ``.dsc`` + ``.debian.tar.*`` (never the ``.orig``), reads
    the source format, and extracts the FULL ``debian/patches/series`` as raw
    bodies -- no DEP-3 parsing or classification. It is shared by the divergence
    classifier and the curation-side corpus builder so both see the same texts.

    The returned ``texts`` is:
      * ``{patch_name: raw_text}`` -- a quilt source carrying patches,
      * ``{}`` -- a clean quilt source (series present but empty),
      * ``None`` -- no quilt series (native, ``1.0``, or an unresolved download).

    A ``None`` texts is disambiguated by ``source_format``: a ``native`` format
    means native, ``None`` format means the download could not be resolved, and
    any other format (e.g. ``1.0``) means a non-quilt source. This mirrors the
    distinctions ``details()`` draws today.
    '''
    source_format, texts, _date, _binaries, _description = _fetch_source(source_package, version, download=download)
    return source_format, texts


def fetch_source_details(source_package: str, version: str, *,
                         download: Callable[..., bool] = _download_source
                         ) -> tuple[str | None, dict[str, str] | None, str | None, list[str], str | None]:
    '''Like :func:`fetch_patch_texts` but also returns the changelog date, binaries and description.

    The curation-side corpus builder uses this to record the package's last-upload
    date, its binary package names (for the reach axis) and its one-line
    ``debian/control`` synopsis (review-time orientation) alongside its patches,
    from the SAME download. The client divergence path stays on
    :func:`fetch_patch_texts` (it needs none of them).
    '''
    return _fetch_source(source_package, version, download=download)


class AptSourcePatches:
    '''Classify carried patches by fetching source packages via apt.'''

    name = 'apt-source'

    def __init__(self, *, download: Callable[..., bool] = _download_source,
                 available: Callable[[], bool] = deb_src_available) -> None:
        self._download = download
        self._available = available

    def available(self) -> bool:
        return self._available()

    def details(self, source_package: str, version: str) -> PackagePatches:
        '''Return per-patch detail for an installed source package version.

        A download that fails verification reads as UNKNOWN here rather than
        propagating: a client ``--classify`` run walks every installed source,
        and one mirror-side mismatch must not end the run with a traceback. The
        curation corpus takes the opposite path on purpose -- it calls
        ``fetch_source_details`` directly, so the mismatch reaches its manifest
        as a recorded fetch error and is retried on resume.
        '''
        try:
            source_format, texts = fetch_patch_texts(source_package, version, download=self._download)
        except DownloadVerificationError as error:
            print('divergulent: %s %s: refusing the download: %s'
                  % (source_package, version, error), file=sys.stderr)
            return PackagePatches(source_package, version, None, DivergenceState.UNKNOWN, [])

        if texts is None:
            if source_format is None:
                # The download could not be resolved at all.
                return PackagePatches(source_package, version, None, DivergenceState.UNKNOWN, [])
            if 'native' in source_format.lower():
                return PackagePatches(source_package, version, source_format, DivergenceState.NATIVE, [])
            # No quilt series and not native: cannot classify via patches.
            return PackagePatches(source_package, version, source_format, DivergenceState.UNKNOWN, [])
        if not texts:
            return PackagePatches(source_package, version, source_format, DivergenceState.CLEAN, [])

        patches: list[PatchDetail] = [patch_detail(name, text) for name, text in texts.items()]
        return PackagePatches(source_package, version, source_format, DivergenceState.PATCHED, patches)
