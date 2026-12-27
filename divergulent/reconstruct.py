"""Rebuild a source tree from one upload's files, and measure what two uploads differ by.

A collapsed-blob source package carries its whole distro delta as a single
patch, so the patch itself says nothing about which upload changed what. The
answer is recoverable: each upload's ``.dsc``, upstream tarball and packaging
tarball rebuild that upload's tree exactly, and two consecutive trees differ by
what that upload changed.

``dpkg-source -x`` does the rebuilding. It is what Debian itself unpacks with,
so it handles ``3.0 (quilt)``, ``1.0`` and native sources without this module
knowing the difference, applies the series in the order and at the strip level
``debian/patches/series`` asks for, and checks every file against the
``.dsc``'s checksums before it unpacks anything. ``diff`` does the comparing,
twice over: counting asks for one line per change, so that nothing has to be
parsed out of a unified diff, and reading asks for the unified diff itself,
because a reviewer needs the content the counts discard. Both run through an
injectable seam, which dispatches on the program name, so tests need neither
tool nor archives.

The archives are third-party downloads and one captured upload carries a
working backdoor, so nothing here builds or runs what it unpacks, and the
unpacked size is bounded from the tar headers before a single member is
written. Each upload is unpacked into its own empty directory, which is
removed when the comparison is done.

The measurement is lines of upstream source: ``debian/`` is left out entirely,
because a packaging-only upload changes nothing upstream and should read as
nothing. Two uploads built from different upstream tarballs are not comparable
at all -- telling an upstream release apart from a distro change across such a
pair is a different question -- so that pair is reported as what it is, with no
number invented for it.
"""
from __future__ import annotations

import gzip
import io
import json
import lzma
import os
import shutil
import subprocess
import tarfile
import tempfile
import zlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import ClassVar


from divergulent.sources.snapshot import is_orig_name, read_dsc_checksums


# dpkg-dev provides the unpacker and diffutils the comparer; both are present
# wherever a Debian source package can be unpacked at all.
DPKG_SOURCE = 'dpkg-source'
DIFF = 'diff'
DPKG_SOURCE_TIMEOUT_SECONDS = 600
DIFF_TIMEOUT_SECONDS = 120

# What one upload is allowed to unpack to. A tarball from the archive declares
# its own contents' sizes, so this is answered before anything is written.
MAX_UNPACK_BYTES = 256 * 1024 * 1024

# Headers are walked before anything is unpacked, and members declaring no size
# never raise the byte total, so the walk needs its own bound.
MAX_ARCHIVE_MEMBERS = 500_000
# Read a bounded payload in pieces, so a stream built to expand costs this much
# memory at a time and no more.
EXPAND_CHUNK_BYTES = 1024 * 1024

# How many lines of increment text are worth emitting. It matches
# ``REVIEWABILITY_OVERSIZED_LINES`` in ``divergulent/classify/reviewability.py``,
# where this codebase already draws the line past which a diff is not reviewed
# by a human: text beyond it buys no review and costs whatever stores it. The
# counts remain exact when the text is cut, because they are measured from the
# trees rather than read back out of this.
MAX_INCREMENT_LINES = 5000

# The packaging directory is the distro's own rather than upstream source, and
# the quilt state directory is the unpacker's working copy of files the series
# touches. Both are read at the top of the tree only: a `debian` directory
# further down belongs to upstream.
_EXCLUDED_FROM_TREE = frozenset(['debian', '.pc'])

# Decoders raise their own errors on a truncated or corrupt body, and these are
# untrusted downloads, so reading tar headers can fail in any of these ways.
_ARCHIVE_ERRORS = (tarfile.TarError, lzma.LZMAError, zlib.error, EOFError, OSError)

# Strongest first. Which of these an upload records depends on when it was
# made, so a pair is compared on the strongest the two have in common.
_DIGEST_PREFERENCE = ('sha256', 'sha1', 'md5sum')

# Enough of a file to recognise one that is not text, as the comparer does.
_SNIFF_BYTES = 64 * 1024
_COMPARE_CHUNK_BYTES = 1 << 20

_EMPTY_FILE = '/dev/null'


def _run(args: list[str], timeout: int = DPKG_SOURCE_TIMEOUT_SECONDS) -> subprocess.CompletedProcess:
    return subprocess.run(args, capture_output=True, timeout=timeout)


@dataclass(frozen=True)
class ReconstructionFailure:
    """An upload that could not be rebuilt or compared, as a results row can hold it.

    ``operation`` names what was being attempted, ``target`` the upload it was
    attempted on and ``detail`` what went wrong.
    """

    operation: str
    target: str
    detail: str

    def __str__(self) -> str:
        return '%s %s: %s' % (self.operation, self.target, self.detail)


@dataclass(frozen=True)
class TreeDelta:
    """How many lines of upstream source one upload added and removed.

    ``changed`` is the two summed, which is the figure a package's uploads are
    compared with each other by. ``binary_files`` counts the files that differ
    but have no lines to count, so that an upload which changed only such a
    file does not read as an upload that changed nothing.
    """

    kind: ClassVar[str] = 'delta'

    added: int
    removed: int
    binary_files: int = 0

    @property
    def changed(self) -> int:
        return self.added + self.removed


@dataclass(frozen=True)
class TreeIncrement:
    """What one upload changed upstream, as text a reviewer can read.

    ``text`` is the concatenated unified diff of the files that differ, one
    ``diff -u`` per file and nothing between them, so it carries no record a
    normaliser would not recognise -- in particular no ``Only in`` line, which
    a per-file comparison never produces and which a normaliser would fold into
    a hash as though it were a line of changed source.

    ``binary_files`` holds the names of the files that differ but have no text
    to show, and it holds names only. Their bodies are not diffable and a
    ``Binary files ... differ`` record in ``text`` would be read as content by
    anything hashing it, so the fact that such a file changed is reported
    beside the text rather than inside it. The names are complete even when the
    text was cut.

    ``truncated`` says the text stops short of the whole difference. The line
    counts in ``TreeDelta`` do not, which is why size is asked of them and not
    of this.
    """

    text: str
    binary_files: tuple[str, ...] = ()
    truncated: bool = False


@dataclass(frozen=True)
class OrigChanged:
    """A pair of uploads built from different upstream tarballs.

    Each entry is a ``(file name, checksum)`` from the upload's own ``.dsc``:
    the checksum of the algorithm the two uploads were compared on where they
    name the same tarballs, and the strongest each one records where they do
    not. It is a SHA-256 for an upload recent enough to carry one and an MD5
    for an older one, so the two sides of one of these are comparable with each
    other and not with another pair's.

    There is deliberately no line count: the two trees hold different upstream
    code, so a diff between them measures an upstream release rather than what
    the upload changed.
    """

    kind: ClassVar[str] = 'orig-changed'

    from_origs: tuple[tuple[str, str], ...]
    to_origs: tuple[tuple[str, str], ...]


def orig_digests(dsc_path: str) -> dict[str, dict[str, str]] | ReconstructionFailure:
    """The upstream tarballs a ``.dsc`` names, each with every checksum it records.

    An empty result and a failure are different answers, and the difference is
    what keeps a pair from being measured that should not be. A native source
    lists no upstream tarball at all, and two such uploads are comparable, so
    that is the empty result. A ``.dsc`` whose checksums could not be read is
    the failure: nothing is known about its tarballs, and "nothing known" must
    not compare equal to itself.
    """
    listed = read_dsc_checksums(dsc_path)
    if listed is None:
        return ReconstructionFailure('checksums', dsc_path, 'the .dsc lists no file checksums')
    return {name: digests for name, digests in listed.items() if is_orig_name(name)}


def compare_origs(from_dsc: str, to_dsc: str) -> OrigChanged | ReconstructionFailure | None:
    """Whether two uploads were built from the same upstream tarballs.

    None says they were, so what they differ by is the upload's own doing and
    the pair can be measured. A multi-tarball source has several tarballs and
    all of them have to match.

    The comparison is made on an algorithm *both* uploads record, strongest
    first, never on each one's own best: the stronger checksum fields arrived
    in the archive partway through the history being read, so a pair that
    spans their arrival holds a SHA-256 on one side and only an MD5 on the
    other, and comparing those two would report every such pair as a new
    upstream release. Where the two share no algorithm at all, nothing can be
    said and the pair fails rather than being guessed at.
    """
    from_digests = orig_digests(from_dsc)
    if isinstance(from_digests, ReconstructionFailure):
        return from_digests
    to_digests = orig_digests(to_dsc)
    if isinstance(to_digests, ReconstructionFailure):
        return to_digests

    if set(from_digests) != set(to_digests):
        return OrigChanged(from_origs=_one_checksum_each(from_digests),
                           to_origs=_one_checksum_each(to_digests))
    for name in sorted(from_digests):
        shared = [algorithm for algorithm in _DIGEST_PREFERENCE
                  if algorithm in from_digests[name] and algorithm in to_digests[name]]
        if not shared:
            return ReconstructionFailure('checksums', to_dsc,
                                         'the two uploads record no checksum in common for %s' % name)
        if from_digests[name][shared[0]] != to_digests[name][shared[0]]:
            return OrigChanged(from_origs=_one_checksum_each(from_digests, shared[0]),
                               to_origs=_one_checksum_each(to_digests, shared[0]))
    return None


def _one_checksum_each(digests: dict[str, dict[str, str]],
                       algorithm: str | None = None) -> tuple[tuple[str, str], ...]:
    """Each tarball with one checksum: the compared algorithm, or the strongest it has."""
    rendered = []
    for name in sorted(digests):
        held = digests[name]
        key = algorithm if algorithm in held else next(
            (candidate for candidate in _DIGEST_PREFERENCE if candidate in held), sorted(held)[0])
        rendered.append((name, held[key]))
    return tuple(rendered)


def source_archive_paths(dsc_path: str) -> list[str] | None:
    """The upload's other source files, as the ``.dsc`` names them, beside it on disk.

    A ``.dsc`` is third-party text, so a name carrying a path separator is
    dropped rather than resolved: the field describes files in one directory,
    and anything else is reaching outside it. A name that is not on disk is
    left to ``dpkg-source``, which reports a missing component better than a
    size check can. None says the ``.dsc`` listed no files to read, which is
    not the same as listing none that are here.
    """
    listed = read_dsc_checksums(dsc_path)
    if listed is None:
        return None
    directory = os.path.dirname(dsc_path) or '.'
    dsc_name = os.path.basename(dsc_path)
    names = sorted(name for name in listed
                   if name != dsc_name and name == os.path.basename(name) and name not in ('.', '..'))
    return [os.path.join(directory, name) for name in names
            if os.path.isfile(os.path.join(directory, name))]


def _expanded_bytes(path: str, *, ceiling: int | None) -> int:
    """How many bytes a file no tar reader can open expands to, by reading it.

    Nothing in a gzip stream declares its expanded size, so the only way to
    bound one is to decompress it and stop at the ceiling. Reading stops there,
    so a payload built to expand costs the ceiling rather than the disk. A file
    that is not compressed at all falls back to its size, which is then exact.
    """
    try:
        with gzip.open(path, 'rb') as stream:
            total = 0
            while True:
                chunk = stream.read(EXPAND_CHUNK_BYTES)
                if not chunk:
                    return total
                total += len(chunk)
                if ceiling is not None and total > ceiling:
                    return total
    except (OSError, EOFError, zlib.error):
        return os.path.getsize(path)


def declared_unpacked_bytes(paths: Iterable[str], *, limit: int | None = None) -> int:
    """Total size the members of these archives declare, read from their headers.

    This is asked before anything is unpacked, which is the only point at which
    an over-large upload can still be refused: ``dpkg-source`` bounds nothing
    and Python's own extraction filters are not on by default at the version
    this project requires.

    With a ``limit``, reading stops as soon as the running total passes it, so
    the figure returned is exact only while it is within the limit -- past it,
    it is a lower bound, which is all a caller about to refuse the upload
    needs. A file no tar reader can open is decompressed and counted, because a
    gzip member declares nothing about its expanded size: the ``1.0`` format's
    diff is 64 MiB of gzip at most on the wire and gigabytes once expanded, so
    counting it at its size on disk would leave it unbounded.
    """
    total = 0
    for path in paths:
        try:
            archive = tarfile.open(path, 'r:*')
        except _ARCHIVE_ERRORS:
            total += _expanded_bytes(path, ceiling=None if limit is None else max(limit - total, 0))
            if limit is not None and total > limit:
                return total
            continue
        members = 0
        with archive:
            for members, member in enumerate(archive, 1):
                if members > MAX_ARCHIVE_MEMBERS:
                    raise tarfile.TarError('more than %d members' % MAX_ARCHIVE_MEMBERS)
                total += member.size
                if limit is not None and total > limit:
                    return total
        if not members:
            # A tar reader accepts a stream of zero bytes as an empty archive,
            # because a zero block is how a tar ends. Such a stream declares
            # nothing, so it is measured by what it expands to instead.
            total += _expanded_bytes(path, ceiling=None if limit is None else max(limit - total, 0))
            if limit is not None and total > limit:
                return total
    return total


def reconstruct(dsc_path: str, tree_path: str, *,
                run: Callable[..., subprocess.CompletedProcess] = _run,
                max_unpack_bytes: int | None = MAX_UNPACK_BYTES) -> str | ReconstructionFailure:
    """Unpack one upload into ``tree_path``, returning that path or a failure.

    ``tree_path`` must not exist: ``dpkg-source`` creates it, and an existing
    directory would mix two uploads' files. A partial tree left behind by a
    failed unpack is removed, so the caller is never handed half an upload.

    ``--no-copy`` keeps the upstream tarball from being duplicated beside the
    tree, and the checksum check is deliberately left on.

    An unreadable archive, a refused size, a non-zero exit and a timeout all
    return a failure. A missing ``dpkg-source`` is not caught: that is this
    host lacking a tool rather than this upload being unreadable, and a crawl
    should stop on it rather than record every upload as unavailable.
    """
    if os.path.exists(tree_path):
        return ReconstructionFailure('unpack', dsc_path, '%s already exists' % tree_path)

    if max_unpack_bytes is not None:
        archives = source_archive_paths(dsc_path)
        if archives is None:
            return ReconstructionFailure('bound', dsc_path,
                                         'the .dsc lists no file checksums, so what it unpacks to is unknown')
        try:
            declared = declared_unpacked_bytes(archives, limit=max_unpack_bytes)
        except _ARCHIVE_ERRORS as error:
            return ReconstructionFailure('bound', dsc_path, 'could not read archive sizes: %s' % error)
        if declared > max_unpack_bytes:
            return ReconstructionFailure(
                'bound', dsc_path,
                'declared contents of at least %d bytes exceed the %d byte limit' % (declared, max_unpack_bytes))

    os.makedirs(os.path.dirname(tree_path) or '.', exist_ok=True)
    try:
        result = run([DPKG_SOURCE, '--no-copy', '-x', '--', dsc_path, tree_path],
                     timeout=DPKG_SOURCE_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        remove_tree(tree_path)
        return ReconstructionFailure('unpack', dsc_path, 'dpkg-source timed out')
    if result.returncode != 0:
        remove_tree(tree_path)
        return ReconstructionFailure('unpack', dsc_path, _failure_detail(result))
    return tree_path


def tree_delta(from_tree: str, to_tree: str, *,
               run: Callable[..., subprocess.CompletedProcess] = _run) -> TreeDelta | ReconstructionFailure:
    """Lines of upstream source added and removed between two unpacked uploads.

    A file one upload does not have is compared against an empty one, so a
    whole file arriving counts as its lines and a whole file going counts as
    its lines going. An empty line does not count on either side. A line of
    only whitespace does count: ``diff`` reports it as a changed line, and the
    measurement this reproduces counted it as one.

    Files whose bytes are identical -- which in a packaging-only upload is all
    of them -- are recognised without being compared line by line.
    """
    added = removed = binary = 0
    names = set(_source_files(from_tree)) | set(_source_files(to_tree))
    for name in sorted(names):
        before = _regular_or_empty(os.path.join(from_tree, name))
        after = _regular_or_empty(os.path.join(to_tree, name))
        if _same_bytes(before, after):
            continue
        if _has_nul(before) or _has_nul(after):
            binary += 1
            continue
        outcome = _changed_lines(before, after, run=run)
        if isinstance(outcome, ReconstructionFailure):
            return outcome
        added += outcome[0]
        removed += outcome[1]
        binary += outcome[2]
    return TreeDelta(added=added, removed=removed, binary_files=binary)


def tree_increment(from_tree: str, to_tree: str, *,
                   run: Callable[..., subprocess.CompletedProcess] = _run,
                   max_lines: int | None = MAX_INCREMENT_LINES) -> TreeIncrement | ReconstructionFailure:
    """The unified diff of two unpacked uploads, under the rules ``tree_delta`` counts by.

    The same files are compared, in the same order, with ``debian/`` and the
    unpacker's state directory left out and links neither followed nor shown,
    so the text and the counts describe one difference and not two. A file only
    one upload has is diffed against an empty one and so reads as the whole file
    arriving or going.

    The output is a reviewer's artefact and a normaliser's input at once, which
    is what keeps it to the unified diff alone: every record in it is a header,
    a hunk marker, a change line, a context line or the no-trailing-newline
    marker, each of which a normaliser recognises and handles. Anything else
    would survive normalisation verbatim and be hashed as though it were
    changed source. A line of source that itself begins ``--- `` or ``+++ ``
    is the one record a normaliser reads as a header rather than as content,
    which is why counting does not read a unified diff at all; here it costs a
    little fidelity and nothing in the stability a hash needs.

    ``max_lines`` cuts the text once it has grown past what a human will read;
    the cut never lands on a file header, so no file is announced without any
    of its difference. ``None`` asks for the whole thing.
    """
    lines: list[str] = []
    binary: list[str] = []
    truncated = False
    names = set(_source_files(from_tree)) | set(_source_files(to_tree))
    for name in sorted(names):
        before = _regular_or_empty(os.path.join(from_tree, name))
        after = _regular_or_empty(os.path.join(to_tree, name))
        if _same_bytes(before, after):
            continue
        if _has_nul(before) or _has_nul(after):
            binary.append(name)
            continue
        outcome = _unified_diff(name, before, after, run=run)
        if isinstance(outcome, ReconstructionFailure):
            return outcome
        if outcome is None:
            binary.append(name)
            continue
        if truncated:
            # Still compared, because only diff can say whether it is binary
            # and those names are reported whole.
            continue
        if max_lines is not None and len(lines) + len(outcome) > max_lines:
            lines.extend(outcome[:max(max_lines - len(lines), 0)])
            lines = _without_a_contentless_tail(lines)
            truncated = True
            continue
        lines.extend(outcome)
    return TreeIncrement(text='\n'.join(lines) + '\n' if lines else '',
                         binary_files=tuple(binary), truncated=truncated)


def upload_delta(from_dsc: str, to_dsc: str, *,
                 run: Callable[..., subprocess.CompletedProcess] = _run,
                 max_unpack_bytes: int | None = MAX_UNPACK_BYTES,
                 workspace: str | None = None) -> TreeDelta | OrigChanged | ReconstructionFailure:
    """What one upload changed, measured against the upload before it.

    The upstream tarballs are compared first, from the two ``.dsc`` files
    alone: a pair that does not share them is reported as such without either
    upload being unpacked at all, and a ``.dsc`` whose tarballs cannot be
    identified stops the pair rather than being read as sharing them.

    Both trees are unpacked under ``workspace`` and removed before this
    returns, whatever it returns.
    """
    comparison = compare_origs(from_dsc, to_dsc)
    if comparison is not None:
        return comparison

    scratch = tempfile.mkdtemp(dir=workspace, prefix='divergulent-reconstruct-')
    try:
        trees = []
        for index, dsc_path in enumerate((from_dsc, to_dsc)):
            outcome = reconstruct(dsc_path, os.path.join(scratch, 'upload-%d' % index),
                                  run=run, max_unpack_bytes=max_unpack_bytes)
            if isinstance(outcome, ReconstructionFailure):
                return outcome
            trees.append(outcome)
        return tree_delta(trees[0], trees[1], run=run)
    finally:
        remove_tree(scratch)


def remove_tree(path: str) -> bool:
    """Delete an unpacked tree, returning whether it is gone.

    Including one an archive made read-only.

    A tarball may carry a directory with no write permission, which an
    ordinary delete cannot enter, so every directory is made writable first.
    Links are left alone, so one planted in the tree cannot redirect that to a
    directory outside it. Anything that still survives is left where it is
    rather than raised in place of a result: a crawl's next upload does not
    depend on this one's files being gone. The caller is told, because a tree
    that keeps surviving fills the disk the store shares and would otherwise do
    it silently.
    """
    if os.path.islink(path) or not os.path.isdir(path):
        return not os.path.lexists(path)
    for root, directories, _names in os.walk(path):
        for name in directories:
            target = os.path.join(root, name)
            if os.path.islink(target):
                continue
            try:
                os.chmod(target, 0o700)
            except OSError:
                pass
    shutil.rmtree(path, ignore_errors=True)
    return not os.path.lexists(path)


def _changed_lines(before: str, after: str, *,
                   run: Callable[..., subprocess.CompletedProcess]) -> tuple[int, int, int] | ReconstructionFailure:
    """Added lines, removed lines and whether ``diff`` judged the files binary.

    ``diff`` decides text from binary on its own buffer, which can disagree
    with the sniff in ``_has_nul``; its ``Binary files ... differ`` message is
    the last word, so a file it reports that way is a binary file here too.

    The line formats ask for one record per changed line, marked with its side
    and holding the line itself without its newline, so splitting the output
    on newlines cannot confuse a record with a line of content -- which reading
    a unified diff's ``---`` and ``+++`` headers back out of its body can. A
    record of one character is an empty line, which neither side counts; a line
    holding only whitespace is a character longer and does count.
    """
    arguments = [DIFF,
                 '--old-line-format=-%l\n',
                 '--new-line-format=+%l\n',
                 '--unchanged-line-format=',
                 '--', _path_or_empty(before), _path_or_empty(after)]
    try:
        result = run(arguments, timeout=DIFF_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return ReconstructionFailure('compare', after, 'diff timed out')
    # diff exits 0 when the files match and 1 when they differ; anything else
    # is diff reporting that it could not do the comparison.
    if result.returncode not in (0, 1):
        return ReconstructionFailure('compare', after, _failure_detail(result))

    added = removed = 0
    for record in (result.stdout or b'').split(b'\n'):
        # Every line record starts with its side, so only diff's own message starts this way.
        if record.startswith(b'Binary files '):
            return 0, 0, 1
        if len(record) < 2:
            continue
        if record.startswith(b'+'):
            added += 1
        elif record.startswith(b'-'):
            removed += 1
    return added, removed, 0


def _unified_diff(name: str, before: str, after: str, *,
                  run: Callable[..., subprocess.CompletedProcess]) -> list[str] | None | ReconstructionFailure:
    """One file's unified diff as a list of lines, or None if ``diff`` called it binary.

    The labels replace the paths ``diff`` would otherwise print, which are a
    scratch directory's and a timestamp. Each side is labelled with the file's
    path in the upload, or ``/dev/null`` where that upload does not have it,
    which is the convention a reader already knows and is what a normaliser
    strips. The path is the archive's to choose, so it is made printable first.

    The bytes are decoded rather than carried, because the text is destined for
    a normaliser and a hash, both of which work on characters. An undecodable
    byte that the null-byte sniff did not catch becomes a replacement
    character: the same bytes always produce the same text, so a hash taken
    over it is still stable, and the alternative is losing the whole file's
    difference over one byte of it.
    """
    label = _printable_name(name)
    arguments = [DIFF, '-u',
                 '--label', label if before != _EMPTY_FILE else _EMPTY_FILE,
                 '--label', label if after != _EMPTY_FILE else _EMPTY_FILE,
                 '--', before, after]
    try:
        result = run(arguments, timeout=DIFF_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        return ReconstructionFailure('compare', after, 'diff timed out')
    if result.returncode not in (0, 1):
        return ReconstructionFailure('compare', after, _failure_detail(result))

    body = (result.stdout or b'').decode('utf-8', 'replace')
    lines = body.split('\n')
    if lines and lines[-1] == '':
        lines.pop()
    # Every line of a unified diff's body carries a marker, so only diff's own
    # message about a file it would not compare begins this way. It is the last
    # word on whether a file is binary, as it is for the counts.
    if any(line.startswith('Binary files ') for line in lines):
        return None
    return lines


def _printable_name(name: str) -> str:
    """``name`` as it can stand on one line, quoted and escaped if it could not otherwise.

    ``diff`` prints a label verbatim, so a line break in a file's name would
    forge records of the diff: change lines under another file's header, or the
    message that marks a file binary. Every unprintable character is escaped
    and not only the newline, because a normaliser also breaks lines at the
    likes of a form feed or U+2028.
    """
    return name if name.isprintable() else json.dumps(name)


def _without_a_contentless_tail(lines: list[str]) -> list[str]:
    """``lines`` with any header it ends on removed.

    A cut can land between a ``---`` header and the ``+++`` that belongs with
    it, which leaves a normaliser a marker whose pair it never meets, and a
    reader a file announced with nothing to show; it can equally land after a
    hunk header, which announces a hunk the same way. Dropping those ends the
    text on content or on nothing.
    """
    while lines and (lines[-1].startswith(('--- ', '+++ ')) or lines[-1].startswith('@@')):
        lines.pop()
    return lines


def _path_or_empty(path: str) -> str:
    """``path``, or an empty file in place of one this upload does not have."""
    return path if os.path.exists(path) else _EMPTY_FILE


def _regular_or_empty(path: str) -> str:
    """``path`` if it is a regular file, else an empty file.

    A name can be a file in one upload and a link or directory in the other;
    the side that is not a regular file counts as absent, so nothing is read
    through a link.
    """
    return path if os.path.isfile(path) and not os.path.islink(path) else _EMPTY_FILE


def _source_files(tree: str) -> Iterator[str]:
    """Every regular file of upstream source in an unpacked tree, by relative path.

    Symbolic links are not followed and not compared: a link in an untrusted
    archive can name any path on this machine, and reading through one would
    compare that file rather than the upload's.
    """
    for root, directories, names in os.walk(tree):
        if os.path.relpath(root, tree) == '.':
            directories[:] = [name for name in directories if name not in _EXCLUDED_FROM_TREE]
        for name in names:
            path = os.path.join(root, name)
            if os.path.isfile(path) and not os.path.islink(path):
                yield os.path.relpath(path, tree)


def _size_of(path: str) -> int:
    """A file's size, or nothing for one this upload does not have."""
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _reader(path: str) -> io.BufferedIOBase:
    try:
        return open(path, 'rb')
    except OSError:
        return io.BytesIO(b'')


def _same_bytes(left: str, right: str) -> bool:
    """Whether two files hold the same bytes, read a chunk at a time.

    An upload's largest file can be most of what the unpack limit allows, so
    the comparison streams rather than holding both of them in memory.
    """
    if _size_of(left) != _size_of(right):
        return False
    with _reader(left) as first, _reader(right) as second:
        while True:
            chunk = first.read(_COMPARE_CHUNK_BYTES)
            if chunk != second.read(_COMPARE_CHUNK_BYTES):
                return False
            if not chunk:
                return True


def _has_nul(path: str) -> bool:
    """Whether a file's first block holds a null byte, as ``diff`` tests for text."""
    with _reader(path) as handle:
        return b'\x00' in handle.read(_SNIFF_BYTES)


def _failure_detail(result: subprocess.CompletedProcess) -> str:
    """The most informative line of a failed run, for a results row.

    dpkg-source reports the cause and then says it is giving up, so the useful
    line is rarely the last one; the whole of stderr would carry the unpacking
    progress as well.
    """
    stderr = result.stderr if isinstance(result.stderr, bytes) else (result.stderr or '').encode()
    lines = [line.strip() for line in stderr.decode('utf-8', 'replace').splitlines() if line.strip()]
    interesting = [line for line in lines if 'error' in line.lower()]
    detail = (interesting or lines or ['exit status %d' % result.returncode])[0]
    return detail[:200]
