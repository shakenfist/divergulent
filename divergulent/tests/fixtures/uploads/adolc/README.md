# Upload fixtures: adolc

Two `.dsc` files from consecutive adolc uploads, `1.8.7-11` and `1.10.1-1`.
They are here for one property: both are `Format: 1.0`, which has no
`Checksums-Sha256` field at all and carries its checksums in the legacy `Files`
field as MD5s. A reader that knows only the newer field learns nothing about
either upload's upstream tarball, and two uploads about which nothing is known
look alike -- so this pair, whose upstream tarball plainly moved from 1.8.7 to
1.10.1, was measured as a 144,154-line increment until the reader was taught
the older field.

Only the `.dsc` files are kept: the pair is settled from them alone, with
neither upload's tarballs fetched or unpacked. Each file's provenance and
SHA-256 live in the sibling `<filename>.provenance.json`.

These are ordinary signed index files from a 2004 and a 2006 upload, with no
executable content. This directory is pruned from the sdist along with the rest
of `fixtures/uploads` (`MANIFEST.in`), so the tests run from a checkout.
