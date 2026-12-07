# Security

## What this tool does with your code

Nothing leaves the machine. There is no network call anywhere in the scoring
path — no telemetry, no upload, no model request. `check` reads files, computes,
and writes to `state/`, `reports/` and `cases/` inside this repository. `tune`
produces a prompt for you to hand to a model yourself; it does not call one.

The HTML report is a single file with no external requests: open it on a plane
and it renders the same.

## What counts as a security bug here

- **A full credential reaching disk.** The scanner is supposed to mask every hit
  to the first four characters plus a length. If you find a path where the
  complete value lands in a report, a ticket, a log or the HTML file, that is a
  vulnerability — not a cosmetic bug.
- **A path traversal or write outside the repository.** The tool writes state and
  reports relative to its own root. Anything that makes it write elsewhere, or
  read files it was not pointed at, is a bug.
- **The gate letting a red-line edit through.** `gov.py gate` is an advisory
  check, not a sandbox — but if it reports "allowed" for a path that is in
  `redlines.json`, that is a correctness bug worth a private report.

Not a security bug: the tool telling you your code has problems, or a scoring
decision you disagree with. That is a [false positive](.github/ISSUE_TEMPLATE/false-positive.yml).

## Reporting

Use **Security → Report a vulnerability** on this repository. It opens a private
advisory only the maintainer can see, so the details never sit in a public issue
while a fix is being written.

Please do not paste real credentials into an issue, a pull request or the demo
project — even masked, and even if you think they are already rotated. If you
need to show the shape of a leak, replace the value with `AKIA…EXAMPLE`.
