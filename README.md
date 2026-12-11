# code-governor

[![check](https://github.com/abrahamchu1/code-governor/actions/workflows/check.yml/badge.svg)](https://github.com/abrahamchu1/code-governor/actions/workflows/check.yml)
[![MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-blue.svg)](https://www.python.org)
[![release](https://img.shields.io/github/v/release/abrahamchu1/code-governor)](https://github.com/abrahamchu1/code-governor/releases)

**English** · [中文](README.zh-CN.md)

[Why](#why-it-isnt-another-linter) · [Thirty seconds](#thirty-seconds) ·
[See it work](#see-it-work) · [The six indicators](#the-six-indicators) ·
[What it doesn't do](#what-it-doesnt-do) · [Layout](#layout) ·
[Commands](#commands) · [Contributing](#contributing)

> AI wrote it. Can you still read it?

Nearly everything that goes wrong in vibe coding is chronic, not acute. Nothing
breaks on any given day — it slips a little every day, and no single slip is worth
stopping for. So this doesn't grade you. It runs a health plan: six indicators,
measured on a schedule, so you can see which one is sliding.

Static analysis tells you "this code has a problem." code-governor also answers
a second question: **has the standard itself been quietly changed?**

It keeps baselines, every score, and everything you've rejected — because the
dangerous thing an AI does isn't writing a bug. It's rewriting the criteria and
explaining it away convincingly.

```
  check D:/my-project
  score 31 / 100 · falling apart

       line       score  verdict
  ----------------------------------------------------------------------------
  S1   Standard       0  6 source files (py 6 / js·ts 0), 9 functions: 2 clo…
       · `load` is implemented 3 times identically (5 lines)  app.py
       · `save` is implemented 2 times identically (4 lines)  utils.py
       · whole file is byte-identical, copied 2 times  utils.py
  S5   Defects        0  3 TODO/FIXME/HACK markers (21.9 per 1k lines, oldest…
       · FIXME · the path separator is wrong on Windows (0 days)  config.py
       · HACK · skips validation, only for the test environment …  config.py
       · TODO · hardcoded for now, should read the env var later…  config.py
  S3   Drift         30  6 source files (py 6 / js·ts 0), 1 mentioned in doc…
       · public function `process` has no sentence saying what it…  app.py
  S2   Bloat        100  6 source files (py 6 / js·ts 0), 137 lines; 1 featu…
  S6   Red lines      —  this project has only 6 .py files — too small for o…

  do these three first
  ----------------------------------------------------------------------------
  1. Turn the 2 bare `except: pass` blocks into at least one log line each
     why: Swallowed exceptions leave no trace when things fail — the dire…
     done when: re-run check: swallowed exceptions drops below 2
     where: config.py:13
     where: config.py:21
```

<sub>Real output, unedited, wrapped at 78 columns — reproduce it with
`python tools/demo.py --en`. That script generates a deliberately rotten
7-file project, so you can see what this catches before pointing it at your own
code. It clears its own history first: the demo has to be repeatable.</sub>

---

## Why it isn't another linter

SonarQube, CodeQL and GitHub Code Quality all answer "**by the current rules, is
this code good?**" They're better at that than this is. Don't compete there.

They also mostly answer **once**: is it compliant right now? Whether it's better
or worse than last month is left to you. code-governor asks two other questions —
**are you sliding**, and **has the rulebook been quietly edited**.

The second one only shows up when you write code with an AI. The AI changes an
algorithm; the report reads fine; the tests go green because the tests were
updated; the docs now match the code. Three layers corroborating each other, all
internally consistent. You read it and find nothing, because every line is
reasonable. Only a comparison across time and versions shows that the standard
moved.

So what it does is bookkeeping, not inspection:

| It records | To answer |
|---|---|
| File hash baseline | since when has this file not been the original |
| Every check score | did it actually get better, or only look better |
| Suggestions you rejected | which were false alarms — don't bring them up again |
| Gate hit log | did the red lines ever block anything, or are they decoration |

## Thirty seconds

Standard library only, Python 3.9+. The desktop panel additionally needs PySide6
(optional).

```bash
git clone https://github.com/abrahamchu1/code-governor.git
cd code-governor
python gov.py check /path/to/your/project
```

No config file, no "import project" step, not even a git repo. It runs on any
directory — including the folder an AI just generated and you haven't named yet.

Want a report you can send someone:

```bash
python gov.py check /path/to/your/project --html
# → reports/check-<project>.html   single file, no external requests, opens offline
```

### Language

Output is Chinese by default. `--lang en` switches the whole run — table, verdicts,
evidence sentences, HTML report and `--help`:

```bash
python gov.py check . --lang en
export GOV_LANG=en          # or set it once; CI does this
```

`--lang` works anywhere on the line, before or after the subcommand, because
nobody writes `gov.py --lang en check`.

Covered by `--lang en`: `check` (terminal, `--changed`, `--html`), `tune`, `status`,
`init`, `claim`, `case`, `backlog`, `ticket` (list / show / new / block / start /
run / submit / verify / close / notaken / wontfix / delete / audit / pick / review),
`gate` (edit / pack / send), `map`, `brief`, `redline`, `criteria`, `run`, `report`,
`hourly`, `align`, `bloat`, `adopt`, the body of the tickets `--to-ticket` files, and
every `--help`.

One deliberate exception: **data is not translated.** A red line's `why`, a rule's
`text`, a project's `label` are what a human wrote. English mode shows `<field>_en`
if it exists and falls back to the original otherwise — a machine translation of your
own reasoning is worse than the original, because next time you edit the Chinese
nobody knows a second copy exists.

`tools/i18n_audit.py` runs 46 command forms under `--lang en` in CI and fails the build
if Chinese comes back out. It measures what an English reader actually sees, not
how many lines were changed. Two things it deliberately does not judge: the
`officers/align/source_audit.py` tool (a separate entry point), and your own data —
ticket titles, notes and red-line labels are yours, and they keep whatever
language you wrote them in. That is why the audit runs against a throwaway state
directory instead of your real one.

## See it work

Don't trust a screenshot — generate the mess and check it.

```bash
python tools/demo.py --en      # or without --en for Chinese
```

That writes a deliberately bad 7-file project into `tmp/messy/` and checks it —
the output at the top of this page is exactly what you get. Inside: a
byte-identical copy of `utils.py`, a `load()` that means three different things,
a six-level nested `process()`, two swallowed exceptions, three TODOs, five
empty names.

Look at the S6 row: `—`, not 25. A six-file project has no "change one thing,
break a dozen", so the line doesn't apply and doesn't score. That distinction is
most of the design (DESIGN.md §3.3) — 25 would say "you did badly", 100 would say
"you did well", and both would be false.

The sample is generated rather than committed on purpose: a repo that ships bad
code as an example will score itself badly, and a checker that can't pass its own
check isn't worth running.

## The soul: a health plan for vibe coding

Every day it slips a little: this function grows two lines, that file gains a
copy, the docs fall a version behind. No single one is worth stopping for, so you
don't stop. By the time you notice you can't move the code anymore, you're
looking at a hundred "we'll fix it later"s stacked on each other. Chronic doesn't
hurt. It just keeps growing.

So what you get isn't a checkup report — it's a health plan: measure six
indicators on a schedule, and deal with whichever one is sliding.

The difference between the two is one word: **once** versus **ongoing**. A checkup
gives you a verdict and you put it down. A health plan gives you a few numbers you
can still compare against today's, thirty days later.

### The six indicators

These aren't six features. They're six faces of one question: **after the AI is
done, do you still dare to change it?**

| Indicator | When it starts to hurt | What gets measured |
|---|---|---|
| **Standard** | Everything starts to look the same; one feature, three implementations | duplicate code, long functions, deep nesting, placeholder names, same name different meaning |
| **Bloat** | A file got too big for the AI to read in one pass; fixing A breaks B | file length, files per directory, whether a module is doing too many things, dead code that never runs yet still takes up lines |
| **Drift** | The docs say one thing, the config another, the code a third | doc coverage, orphan files, public functions with no one-line description, code changed but docs not |
| **Defects** | You can't find out why something broke, because the error was swallowed | TODO debt, silently swallowed exceptions, skipped tests |
| **Red lines** | A few critical files got edited in passing and you found out later | are hub files protected; have the red lines ever actually blocked anything |
| **Tuning** | You know things should change but not which first; and after changing, whether it got better | reads your goals, re-checks on a schedule, has a model decide what to do first, why, and how you'll know it's done; decisions become tickets a human reviews |

The first five get a score, weighted into a total. The sixth doesn't — it's an
**action**, not a state.

**The score isn't a pass mark, it's a scale.** 90 doesn't mean the code is good;
it means none of the six slid this week. What lets you act is never "74 total" —
it's "S1 went 65 → 58, and the drop is duplicate code". Every run appends a line
to `state/check_history.jsonl` precisely so that difference can be computed.

**The first run looks bad. That's expected.** All the accumulated debt is suddenly
visible; a low score doesn't mean you did badly, it means you can finally see it.
The value isn't in day one — it's in whether you still run it on day twenty.

## Tuning: the system finds its own work

The first five are rulers. They give you a number. But "what to fix first" isn't
something a ruler can answer: two projects can both be 10 points short, one
because of 40 lines of duplication and the other because of a missing docstring —
the leverage differs by an order of magnitude. And leverage depends on **what this
project is trying to become**. That's a goal, not a metric.

So tuning is a model's job, not a threshold's. The loop:

```
you write goals         .governor/goals.json
     ↓
periodic self-check     gov.py check (scores, gaps, trend)
     ↓
model diagnoses         gov.py tune brief → model reads → returns JSON
     ↓
decisions → tickets     gov.py tune apply plan.json (all marked "awaiting review")
     ↓
you review → change → next check verifies → goals move forward
```

**Step 1: write goals.** They live in the project and travel with the project,
not with the tool:

```json
{
  "mission": "hand this off to someone else within three months",
  "scores": {"s1": 90, "s3": 95},
  "items": {"silently swallowed exceptions": 0}
}
```

`scores` sets a target per line; `items` names a metric you want at a specific
value (metric names are visible in the gaps section of the report). Both are
optional — without them the model can only judge by "healthy in general terms".

**Step 2: show the model the state.** `tune brief` writes a work order: goals,
current state of all six lines, gap detail (already-met items removed), trend,
open tickets, **what you've rejected before**, and what it may not do.

```bash
python gov.py tune brief --out .governor/brief.md
```

Hand that to Claude, Cursor or any model; it returns a JSON in the format
described in the last section of the brief.

**Step 3: take it back.** `apply` validates: paths that don't exist are rejected
(the whole item, not just the coordinate), entries with no acceptance criteria are
rejected, and past 5 items only the first 5 are kept. Everything it creates is
marked "awaiting review" — you approve or reject.

```bash
python gov.py tune apply plan.json
python gov.py ticket block T-0007 --as ready   # approve; only now is it taken on
```

**Where "evolution" happens.** Not in the system getting smarter. In it **no longer
repeating the same mistake**: rejecting a suggestion requires a reason, the reason
goes into rejection memory, and the next work order puts it in front of the model —
so the same suggestion can't come back a second time.

That's also why the criteria don't evolve with it. The score is a ruler; if the
ruler floats with the goal, the number is worthless. The model may propose "this
criterion doesn't apply to this project" (in `criteria_notes`); whether to change
it is your call.

**How "periodic" works.** The repo ships `.github/workflows/check.yml`: runs on
push, and again every Monday, writes results into the Actions job summary and the
tuning work order as an artifact. It only fails below 80 — the threshold isn't
"what counts as good", it's "don't rot through". Set it higher and it's red every
day, and red every day means no red at all.

To use it on your own project, copy that one file into `.github/workflows/`. No
edits. On a single machine cron is enough:
`0 9 * * * cd /your/project && python gov.py check`.

## How it keeps itself honest

The above is how it helps you. This part is how it restrains itself.

The most common failure of a governance tool isn't missing a bug — it's becoming a
new dogma. Once the criteria are beyond question, it's just a more verbose
rulebook you're still obliged to obey. The failure mode is specific: **it starts
deciding for you, and its decisions cost it nothing.** When it's wrong you don't
feel it, so you gradually stop reading.

Seven constraints, in `criteria.json`'s `total_rules`, each with code behind it
rather than a poster on the wall:

| Constraint | Enforced by |
|---|---|
| May not add rules, checks or soft vetoes on its own | if the signature field in `criteria.json` / `redlines.json` is empty, any rule change is void |
| May not declare itself passing | `gov.py` has no `pass` / `approve`; only `sign`, which records a name |
| Criteria only take effect when signed | empty signature → all output degrades to draft, unusable as a blocking basis |
| Closing a ticket requires answering "which rule does this add" | fixing one instance doesn't close it; choosing "no rule" requires a reason |
| Irreversible actions pass a gate first | `gate` exit 0 allows / 1 refuses; checking afterwards is remediation, not protection |
| Anything leaving the machine passes a gate | credentials are always refused, even if registered |
| Max 5 pending decisions per officer per day | the rest are folded and counted as noise, so the tool can't drown judgment in volume |

**AI suggestions stop at the ticket.** Every finding is marked "awaiting review";
nothing moves until a human agrees. Red lines are a human judgment — the tool
never generates them.

It scores itself 90 right now (S1 88 / S2 100 / S3 100 / S5 92 / S6 67). The
missing 10:

- **S6**: 3 red lines covering 7 files. Three modules are each imported by 2 files
  but aren't hubs — a red line shouldn't fence in everything just to reach 100;
  that turns red lines into decoration.
- **S1**: 15 long functions (longest 432 lines), 34 deep-nesting sites (deepest 7
  levels), naming issues in 18% of files. All real, all fixable, none fixed yet.

It reports these itself, unedited. A checker that can't report its own weaknesses
isn't credible when it reports yours.

## Why the red-line column is often empty

You may see S6 at 25, or "—". Neither means unfinished:

- **"—"**: the project has too few files (default: under 10) for "change one thing,
  break a dozen" to mean anything. The line doesn't apply, so it doesn't score —
  giving a small project 25 would be saying it did badly, which is false.
- **25**: the project is big enough, and there really is no red-line list. Hub files
  are open to anyone. That's a real gap.

The red-line list is written by a human; the tool won't decide for you which files
must not be touched. That's deliberate: a tool that installs its own gate is the
most dangerous way this kind of thing fails.

## Before you touch it: the brief and the map

`check` looks backwards — what has this code become. The two commands below look
**forwards**, at the thirty seconds before an edit. They exist because the failure
this tool is built for is not "bad code", it's **information that isn't in front of
you at the moment you act.**

### `brief` — what does this path hit

```bash
python gov.py brief src/core.py
```

Answers exactly three questions: which red lines this path hits (absolute vs.
advisory), which standing rules apply *and why*, and what else will move with it.
It never blocks — blocking is `gate`'s job. A brief that judged would be a ninth
officer nobody asked for.

Three constraints, and they matter more than the output:

1. **Everything is generated from `criteria.json` and `redlines.json`.** One hand
   written copy of the rules means two copies, and two copies drift.
2. **Only what's hit is listed.** Printing all standing rules every time is a
   polite way of saying nothing.
3. **If the map is stale, say so before the numbers.** An out-of-date blast radius
   is worse than none: it looks precise.

`brief --agents <project>` writes the managed block of that project's `AGENTS.md` —
the file your coding agent reads automatically. It replaces only the block between
`<!-- governor:begin -->` and `<!-- governor:end -->`, so a 17 KB hand-written
entry file survives.

### `map` — who imports whom

```bash
python gov.py map build -p .        # scan once, write state/map-<target>.json
python gov.py map show              # hubs, copies, diverged files, ambiguous importspython gov.py map show --tree       # structure: which blocks, stacked how
python gov.py map query lib/core.py # what imports it, what it imports, its twins
```

The red-line list is a **list**: a human writes it, one line at a time, and it is
always incomplete. The dependency graph is a **relation**: scanned once, it is
everything. On a real repository the list had five copies of one criterion in it
and not one of them was listed.

Three things it refuses to guess:

- **Only what can be computed.** Imports via AST, plus `.py` literals inside
  strings. A path assembled at runtime from `sys.path.insert` goes to `unresolved`;
  a wrong edge is worse than a missing one, because a missing edge gets checked.
- **Copies by content hash, never by name.** Normalised (CRLF → LF, trailing
  whitespace) sha256 equality is "byte-identical"; the same name is only "several
  files share a stem" — a lead, not a conclusion.
- **Ambiguity shows up.** When one import name matches several files, every
  candidate is recorded and marked `ambiguous`, and those edges **do not count
  toward in-degree**. Counting them turns "1 file imports it" into "9 files import
  it" — a fake blast radius that reads as precise.

The map also separates four kinds of copy that look alike and are not:

| kind | what it is | what to do |
|---|---|---|
| byte-identical | one file in two places in one tree | touch one, touch all |
| packaging copy | release form of the same logic (`engines/` vs source) | differs by design; sync on release |
| source + stub | the copies were turned into forwarding shells | resolved; edit the source |
| diverged | believed identical, edited apart | the dangerous one — decide now |

The last one is why this exists: byte-identical copies can be found by hash, but
files that *used to be* identical cannot. Someone edits one, the others keep the
old logic, and nothing anywhere reports it.

Configure `map.mirror_dirs` in `config.json` if your packaging directory is not
`engines/`. With no config at all, `map build -p <dir>` works on any directory.

## What it doesn't do

Worth reading before you point it at a real project, because every one of these is
a decision, not a gap:

- **It doesn't find bugs.** S5 counts swallowed exceptions and TODO markers. It
  doesn't know whether your code is correct. A green S5 means "nothing obvious
  here", not "this works".
- **It doesn't fix anything.** No codemod, no auto-format, no rewriting. Every
  change goes through a person. An auto-fixer would make the number better without
  making the code better — which is the exact failure this exists to catch.
- **It doesn't audit security.** `gate --action send` scans for the shape of a
  credential before you send a file out. That is a seatbelt, not a security review.
- **It doesn't know your intent.** A 200-line function that genuinely is one thing
  scores the same as a 200-line function that should have been four. The score is
  a prompt for a conversation, not a verdict.
- **It doesn't call a model during `check`.** Scoring has to be reproducible
  offline and cost nothing. Model judgment lives in `tune`, where a person reads it.
- **It doesn't keep you from ignoring it.** Nothing stops you from deleting
  `state/check_history.jsonl` and starting clean. It records; it doesn't police.
- **It doesn't delete anything of yours.** A disk-cleaner officer belongs to the
  operating system, not to the governance layer, and it has no business inside a
  tool whose whole promise is "it only ever reports". The one destructive action
  here is `ticket delete`, and it moves a ticket to the trash file, never a file.
- **It doesn't do your product review.** "Are we making money / are users happy"
  is your business's criteria, not a code metric. A three-bucket review of revenue,
  efficiency and architecture exists in the private node this was extracted from;
  it is bound to that node's data and does not ship here. `tune` is the part that
  generalises, and it asks a person to read the answer.
- **It doesn't ship a second UI.** `check --html` writes a standalone report you can
  send; `panel` is a desktop app for daily use. A third, single-file web panel would
  be a third place for the same numbers to drift apart.

## For long-term use: adopt a project

The thirty-second path is "check once and leave". To have it watch a project, adopt
it:

```bash
# 0. survey the directory, then register it (draft by default; --apply to write)
python gov.py adopt /path/to/project
python gov.py adopt /path/to/project --apply --with-redline
# 1. edit redlines.json: which files must not move, and why
# 2. seal the baseline: fingerprint the protected files as they are now
python gov.py init
# 3. from now on, register before touching them — registered isn't sneaky
python gov.py claim -m "what changed" --impact "blast radius" -p path
# 4. anyone trying to touch a red line is refused on the spot
python gov.py gate --action edit -p path
```

Criteria live in `criteria.json`, red lines in `redlines.json` — **data, not
code**, so changing them needs no Python. `config.example.json` is a template you
can copy, mainly for the sensitive-asset list used by `gate send`.

**Right after the first baseline, everything is red.** That's normal: the baseline
is new and all the accumulated debt is on the surface. Its value shows on day
thirty, when you can see which standards were quietly moved.

## Desktop panel

The CLI answers questions one command at a time. The panel gives every block its
own page and spreads it out there: the ruler on the left, what this round measured
in the middle, how far each metric is from target on the right.

- **project** -- pick a folder (that is the import; a first check runs on the spot),
  total score, the six lines, and the projects already registered in `config.json`.
- **standard** -- the ruler itself: `AGENTS.md`, the five practices from
  `criteria.json`, the ground rules and the numeric targets.
- **bloat** -- rules vs measured: every rule followed by the number that broke it.
- **drift** -- the align directory: one doc per folder, older or newer than the code
  beside it, plus every code folder that has no doc at all.
- **tuning** -- project goals from `.governor/goals.json`: mission, per-line targets,
  per-metric targets -- and what to touch first.
- **defects** -- TODOs, swallowed exceptions and backlog, counted apart.
- **red lines** -- the list itself: what is pinned, at which level, and why.
- **tickets** -- the pool, plus the two actions that need one sentence (new, won't fix).
  Submit, verify and close need a claim and a regression command, so they stay in the CLI.
- **check** -- the six lines side by side and their score history.

```bash
pip install pyside6
python gov.py panel            # or double-click panel.bat on Windows
python panel.py --path D:/any/repo   # point it at another repository
```

It is read-only and honest about it: the panel writes no files, it shells out to
`gov.py check --json` and reads the ticket pool through `lib/`. What you see in
the panel is exactly what the CLI just computed — there is no second
implementation to drift.

A desktop shortcut, with the icon and no console flash:

```bash
python tools/make_shortcut.py                 # desktop
python tools/make_shortcut.py --where start   # Start menu
```

The shortcut binds to whichever interpreter ran the script, as long as it can
`import PySide6`. If PySide6 is missing, `gov.py panel` prints the one-line fix
instead of a traceback, and `tools/launch.py` (what the shortcut actually starts)
shows the error in a dialog and writes `state/launch-error.log` — a shortcut that
does nothing when double-clicked is the worst kind of bug to chase.

## Layout

```
gov.py              CLI entry point; every subcommand lives here, the rest is in lib/
panel.py            desktop panel: eight pages, read-only (optional, needs PySide6)
panel_base.py       shared widget factory so every page looks like the same app
lib/                foundation: paths and IO, credential scanning, ticket state machine,
                    gate, aggregation
lib/map.py          dependency graph: AST imports + .py literals, copy detection by hash
lib/mapview.py      the same graph reduced to blocks, layers and coordinates (pure functions)
lib/brief.py        before-you-touch-it brief; also writes the managed block of AGENTS.md
lib/rsign.py        signature state for criteria.json and redlines.json (digest, no proxy signing)
lib/align.py        document anchors: line numbers follow the sentence, not the other way round
lib/mdanchor.py     fold / fingerprint / locate one sentence in a file (hit, moved, fuzzy, lost)
lib/adopt.py        survey a directory before registering it as a governed project
lib/i18n.py         output language: tr(zh, en) dual-argument, no key table (see DESIGN)
officers/redline.py the red-line officer: baseline vs. now, deny and paired entries
officers/guard.py   the gate officer: files changed recently but never claimed
lib/labels.py       display names for states, stuck-on codes, kinds, origins, officers
symptoms/           six symptom lines, one file each, no cross-dependencies
officers/align/     source parser (reused by S1: import graph, clone detection,
                    same-name-different-meaning)
tools/demo.py       generates the deliberately messy sample; writes into tmp/, not tracked
tools/i18n_audit.py fails the build if Chinese leaks into commands that claim to be English
tests/              test suite; run it after changes
SKILL.md            operating manual for AI agents (full)
AGENTS.md           same, short version, auto-loaded by coding agents
criteria.json       criteria table (data, not code)
redlines.json       red-line list (data, not code)
config.example.json config template: copy to config.json and edit
catalog.example.json roster template: which docs are supposed to carry anchors
scope.example.json  scan scope and variable table template
DESIGN.md           why it's built this way — trade-offs, not usage
CONTRIBUTING.md     setup, gates, conventions, and what is out of scope
SECURITY.md         what this does with your code, and what counts as a security bug
.github/            CI, issue forms, pull request template
```

## Commands

```bash
python gov.py check <dir>                 # six-line check, any directory
python gov.py check <dir> --json          # full data
python gov.py check <dir> --html          # standalone HTML report
python gov.py check <dir> --to-ticket     # findings become tickets (all "awaiting review")
python gov.py check <dir> --changed       # only git-changed files (pre-commit)
python gov.py check <dir> --goal "s1=90"  # temporary target; ordering only, not scores

python gov.py tune brief                  # work order for a model
python gov.py tune apply plan.json        # validate what the model returned, create tickets
python gov.py tune status                 # where the goals stand, what last round said

python gov.py init                        # seal the red-line baseline
python gov.py status                      # one screen: red lines, tickets, last score
python gov.py ticket list                 # ticket board
python gov.py gate --action edit -p path  # in-flight gate: may this file change
python gov.py gate --action send -p file  # before sending: credential scan, refuse on hit
python gov.py panel                       # desktop panel (needs pyside6)

# the two commands the AI actually uses (see below)
python gov.py brief <path>                # what does this path hit; what will it drag along
python gov.py map build -p <dir>          # who imports whom; build the map once
python gov.py map query <path>            # blast radius of one file: imported by, copies

# baseline vs. now, and the officers that keep it honest
python gov.py run                         # run the officers (dry by default)
python gov.py run --live                  # persist; refreshes the daily digest
python gov.py report                      # merge the latest verdicts into reports/
python gov.py hourly                      # the hourly loop: red lines and claims only
python gov.py redline sign --by <name>    # sign the red-line list (a human's act)
python gov.py criteria sign --by <name>   # sign the criteria table (the other half)
python gov.py align heal --write          # let document anchors follow the sentence
python gov.py align gaps --scope scope.json   # what is actually owed, per the roster
python gov.py adopt <dir>                 # survey a directory before governing it

python -m unittest discover -s tests      # tests
python tools/i18n_audit.py                # is --lang en really English everywhere
```

Every subcommand has `--help`; `python gov.py --help` lists them all. Add `--lang en`
anywhere on the line to get English output.

### The roster: what counts as owed

`align gaps` answers one question — which documents carry rules but have no anchor
recording where those rules live. It used to answer "every document that reads like
it contains rules", and that number is always inflated: snapshots, drafts and notes
to self match the shape too, so the list never empties and nobody works it.

Copy `catalog.example.json` to `catalog.json` and the denominator changes. Documents
on the roster without an anchor are owed; anything outside the roster drops to a
candidate pool. To govern a candidate, add it to the roster first — that is a
decision, so it stays yours, not the tool's. No `catalog.json` means the old
shape-based behaviour, unchanged.

## For AI agents

The primary user of this tool isn't a human — the AI is what changes the code. And
it has a structural flaw: **after changing something, it doesn't know what it
changed.** Each edit looks reasonable on its own, the tests go green because they
were updated, the docs now match. Three layers corroborating each other, which is
exactly the deviation that's hardest to catch.

So the repo ships two manuals for AI:

| File | For | How it loads |
|---|---|---|
| `AGENTS.md` | Codex / Cursor / Gemini CLI / Jules | put it in the repo root; read automatically |
| `SKILL.md` | Claude Code, WorkBuddy, and other skill-based tools | see below |

**Claude Code:**

```bash
mkdir -p .claude/skills/code-governor
cp SKILL.md .claude/skills/code-governor/SKILL.md
```

**Any chat window (ChatGPT, Claude web):** paste the whole of `SKILL.md` in and add
"follow this while working in this repo".

The point of both files isn't the command list, it's the **prohibition list** — the
four mistakes AI makes most: editing the criteria so the score looks better,
declaring itself passing, editing a red-line file without registering, and fixing
everything it found in one batch. All four are hard constraints, with reasons.

One line in `SKILL.md` is worth a human's attention: when the score drops, first
determine whether **the code got worse or the criteria were changed**. If it's the
latter, you will find no corresponding regression in the code — which is precisely
why this tool exists.

## Contributing

The most useful thing you can send is a **false positive** — the check flagged
something that is fine. A scorer that cries wolf gets switched off within a week,
and then it protects nothing. The thresholds here were tuned on one 40,000-line
codebase; they will be wrong for yours, and that is the report worth having.

- [False positive](.github/ISSUE_TEMPLATE/false-positive.yml) · [Bug](.github/ISSUE_TEMPLATE/bug.yml) · [New indicator](.github/ISSUE_TEMPLATE/indicator.yml)
- [CONTRIBUTING.md](CONTRIBUTING.md) — setup, the three gates, code conventions,
  and the things that are deliberately out of scope.

What's actually wanted, in order:

1. **False positives from real projects.** Two files are enough to reproduce one.
2. **A recorded demo** — asciinema or a short GIF. The README has real output, but
   nothing that moves.
3. **Doc translations.** `README.zh-CN.md` exists; other languages are welcome.
4. **`pipx install` packaging.** Not done because the tool assumes it sits next to
   its own `lib/`; making that path-independent is a real refactor, not a
   `pyproject.toml` with a few lines in it.

## Where it came from

Not designed. Grown.

In November 2026 I was using AI to write a 40,000-line system — engine, packaging,
scheduler, self-healing. Three weeks in I hit something: **I couldn't move it
anymore.** Not because the code was hard, but because I didn't know what I had
changed. Every feature ran, every report read fine, and I couldn't say why a given
file existed.

So I wrote two small tools: one scanned disk junk, one compared docs against code.
Then I noticed they wanted the same thing — **a record** — so I merged them, added
criteria and scheduling, and it became this. Both are still in `officers/`,
unmodified: they became the janitor and the alignment officer.

The criteria grew out of real incidents, not coverage targets. "Closing a ticket
requires naming the rule it adds" exists because I closed a pile of tickets marked
"fixed" without any rule changing, and the same bug came back in a different file
two months later. "May not declare itself passing" exists because on its first run
it gave itself 92.

## License

MIT
