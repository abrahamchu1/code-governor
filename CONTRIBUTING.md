# Contributing

The most useful thing you can send is not a feature. It is a **false positive**.

A scorer that cries wolf gets switched off within a week, and then it protects
nothing. Every indicator here ships with the cases where it is wrong — that is
what keeps the number worth reading. So if it flagged something that is fine,
that is a bug in the ruler, and it is worth more than a new ruler.

## The three useful reports

| You have | Open |
|---|---|
| It flagged something that is fine | [False positive](.github/ISSUE_TEMPLATE/false-positive.yml) |
| It crashed, or the output is plainly wrong | [Bug](.github/ISSUE_TEMPLATE/bug.yml) |
| Something else that goes wrong and can be counted | [New indicator](.github/ISSUE_TEMPLATE/indicator.yml) |

For a false positive, two files are enough to reproduce it. Do not clean up the
project first — the whole point is that the tool has to survive messy code.

## What is deliberately out of scope

These come up often. They are not "not yet"; they are "no", with a reason:

- **Competing with SonarQube / CodeQL on "is this code good".** They are better at
  it. This measures whether the code is *sliding*, and whether the standard was
  quietly changed.
- **A seventh indicator.** Six is already more than anyone acts on. A new one has
  to answer "what went wrong that the other six would have shown earlier".
- **Fixing the code.** It reports and files tickets. The decision to change code
  stays with a person — that is the entire premise, and an auto-fixer would break
  it.
- **Calling a model during `check`.** Scoring has to be reproducible offline and
  cost nothing. Model judgment lives in `tune`, where a human reads the output.

## Setup

No dependencies. Standard library only, Python 3.9+.

```bash
git clone https://github.com/abrahamchu1/code-governor.git
cd code-governor
python -m unittest discover -s tests     # 28 tests
python tools/demo.py --en                # generate a rotten project and check it
```

The desktop panel needs PySide6; everything else runs without it.

## Gates

All three run in CI. Run them before opening a pull request:

```bash
python -m unittest discover -s tests     # behaviour
python tools/i18n_audit.py               # no Chinese in --lang en output
python gov.py check .                    # the tool's own score
```

`i18n_audit.py` runs 27 real commands and fails if Chinese appears in stdout or
stderr. It measures what an English reader sees, not how many lines changed —
so adding a string without `tr()` fails the build even though nothing looks
broken.

The third one is unusual: the project scores itself, and a pull request that
lowers its own score has to say why. "The number went down but the code got
better" is a legitimate answer. Deleting the finding is not.

## Code conventions

**Every user-visible string goes through `tr('中文', 'English')`.** Both arguments,
on the same line, always. There is no key table on purpose: a key table drifts —
you change the Chinese, forget the key, and the two outputs stop agreeing with
nobody noticing. With both languages on one line you cannot edit one without
seeing the other.

**States, stuck-on codes, officers and kinds live in `lib/labels.py`**, as
`('中文', 'English')` pairs. Adding a key means filling both cells; a missing
English cell would render as an empty string, which is worse than a raw key.

**Stored data stays Chinese.** Ticket titles, notes and `label_en` are separate
fields for a reason: a ticket outlives the session that filed it, and the
language is a choice made now, not then.

**Do not edit `criteria.json` or `redlines.json` to move a number.** If the
criteria are wrong, say so in the pull request with the incident behind it.
Changing the ruler so the measurement looks better is the exact failure this
project exists to catch.

**Red-line files need registration.** `lib/i18n.py` and the scoring modules are
protected because a wrong edit there is silent. Run `gov.py gate --action edit -p
<path>` first; it will tell you what is required.

## Where things live

```
gov.py                entry point and argument parsing
lib/                  scoring, reports, tickets, gates, i18n, labels
symptoms/             one file per indicator (s1..s6) plus the ticket writer
officers/             the two original tools, kept as they were
tools/                demo generator, i18n audit, maintenance scripts
tests/                smoke tests, run with unittest
DESIGN.md             why each decision was made — read this before a big change
```

`DESIGN.md` is the design record, not a manual. If you are changing a threshold,
a weight or a verdict, the reason belongs there too, otherwise the next person
will "fix" it back.

## One pull request, one reason

Bundled changes are hard to review and impossible to bisect. If you found three
things, send three pull requests — or one, plus issues for the other two.

Commit messages: what changed and why, in that order. No format to follow beyond
that.
