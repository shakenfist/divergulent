# Security policy

## Reporting a vulnerability

Please report security vulnerabilities privately, through GitHub's
private vulnerability reporting:

<https://github.com/shakenfist/divergulent/security/advisories/new>

The same form is behind the **Report a vulnerability** button on the
repository's **Security** tab. Please do not report a vulnerability in
a public issue, pull request or discussion: those are visible to
everyone the moment they are posted.

A useful report says:

* which release, version or commit you found the problem in;
* what the problem is, and what an attacker could do with it;
* how to reproduce it, as precisely as you can;
* whether anyone else knows about it, and whether you intend to
  publish it yourself; and
* how you would like to be credited, if at all.

If you are not sure whether something is a security problem, report it
privately anyway. We would much rather close a private report than
find a vulnerability described in a public issue.

This policy covers the code in this repository. It does not cover
deployments of that code run by other people: a problem specific to
one of those belongs with whoever operates it.

## What happens next

Shaken Fist is a small project maintained by volunteers, so these are
best-effort commitments rather than guarantees. They are the ones we
work to:

* We will acknowledge your report within five business days.
* Within 14 days of the report we will tell you whether we consider it
  a vulnerability, and how severe we think it is.
* We will keep you informed while we work on a fix, and may ask you to
  help confirm that it works.
* We will develop the fix in private, then publish the fix, a release
  carrying it and a GitHub security advisory together. We request a
  CVE identifier through GitHub for each advisory we publish.
* We will credit you in the advisory, unless you ask us not to.

We follow coordinated disclosure, with a default embargo of 90 days
from the report. If a fix is ready sooner we will publish sooner. If a
fix needs longer, we will tell you before the 90 days are up and agree
a new date with you. If a vulnerability is being actively exploited,
or is already public, we may publish before the embargo ends, and will
tell you first.

If you have heard nothing after five business days, please open a
public issue saying that you have sent a private report and would like
someone to look at it. Say only that a report exists, not what it is
about.

Published advisories are listed at
<https://github.com/shakenfist/divergulent/security/advisories>.

<!-- per-repository section: begin -->
## Supported versions

Security fixes land on the default branch and ship in the next
release. Of the published releases, only the most recent release
series receives security fixes: if you run an older one, please
upgrade.

## Scope

Divergulent reads package metadata and patch content from upstream
archives, and hands some of that content to a language model. Two
trust boundaries follow from that, and a defect in either is a
vulnerability here:

* **A published bundle is untrusted until verified.** `cache pull`
  spot-checks a bundle's entries against the live origin, failing closed
  when two definite answers disagree (an UNKNOWN bundle entry or an
  unresolvable live lookup is inconclusive, not a refusal), and
  checks its Sigstore signature against the publishing workflow's
  identity, fail-closed, when the `verify` extra is installed
  (`pip install divergulent[verify]`). Without the extra the signature
  check is reported as skipped and `cache pull` proceeds on the
  spot-check alone; `--require-signature` makes a skipped or failed
  signature fatal. A way to get unverified bundle data stored or
  trusted, other than by those documented behaviours and the
  `--insecure` and `--spot-check 0` opt-outs, is a vulnerability. See [bundle
  verification](https://github.com/shakenfist/divergulent/blob/develop/docs/usage.md#bundle-verification).
* **Patch text reaching the model is data, never instruction.**
  `divergulent/classify/injection.py` screens LLM-bound patch text for
  injection-shaped content and records what it found against the
  classification. A patch that steers a classification, or that
  reaches the model without the screen recording it, is a
  vulnerability. See [the prompt-injection
  tripwire](https://github.com/shakenfist/divergulent/blob/develop/docs/deterministic-rules.md#prompt-injection-tripwire--injection-scan).

A classification that is merely wrong is a bug, not a vulnerability:
every verdict is advisory and carries its evidence for a human to
check.
<!-- per-repository section: end -->
