---
name: code-governor
description: Use the governor to check and record AI-modified code. Use it when you are about to change a repo of non-trivial size (especially one you didn't write, or when touching core modules), when you need to answer "may this file be changed", when you need to explain "why did the score drop", or when you found a problem that needs a ticket. Six symptom lines: standard, bloat, drift, defects, red lines, tuning. The point is not code quality — it is recording whether the standard was quietly changed.
---

# code-governor · operating manual for AI agents

**Run every command from the repo root** (the directory containing `gov.py`).
Running `python gov.py` from a subdirectory won't find its files.

You are working in a repo that has a governor (`gov.py`) installed. It isn't
smarter than your judgment; what it does is **compare across time** — it puts
"the code now" next to "the standard last time".

The one sentence to remember: **after you finish, every line is reasonable, the
tests are green, and the docs match — three layers corroborating each other, which
is exactly the deviation that is hardest to catch.** So look at the baseline
before you start, and compare once after.

## When you must run it

| Situation | Command |
|---|---|
| About to touch a file, unsure if you may | `python gov.py gate --action edit -p <path>` |
| Taking over an unfamiliar repo, need the lay of the land | `python gov.py check .` |
| Changed a batch of files, want to know if you broke something | `python gov.py check .` and compare with the pre-change score |
| Need to change a file inside a red line | `claim` first, then edit — never the other way |
| Found a problem but shouldn't decide whether to fix it | `ticket note` or `check --to-ticket` |
| About to send a file / push a repo | `python gov.py gate --action send -p <file>` |

`gate` exit codes: **0 allows, 1 refuses**. It chains directly:
`python gov.py gate --action edit -p x.py && your-edit-script`.

## Command reference (these flags are real; don't invent your own)

Add `--lang en` anywhere on the line to get English output. It is not a
per-command flag — it applies to the whole run, including `--help` and the HTML
report. Everything a user reads is covered — `check`, `tune`, `status`, `init`,
`claim`, `case`, `backlog`, `ticket`, `gate` and the tickets `--to-ticket` files.
The one exception is `officers/align/source_audit.py`, a separate entry point;
say so if a user asks, don't claim otherwise. Ticket titles and notes keep the
language they were written in — they are the user's data, not our strings.


```bash
python gov.py check [path]              # six-line check, path defaults to cwd
python gov.py check . --json            # full data — use this if you need to parse
python gov.py check . --changed         # only git-changed .py (fast, for pre-commit)
python gov.py check . --to-ticket       # findings become tickets, all "awaiting review"
python gov.py check . --html            # standalone HTML report into reports/
python gov.py check . --goal "s1=90"    # temporary target scores; ordering only, not scores

python gov.py tune brief                # tuning work order (a prompt for a model)
python gov.py tune brief --out .governor/brief.md
python gov.py tune apply plan.json      # validate the model's decisions, create tickets
python gov.py tune status               # where the goals stand, what last round said

python gov.py status                    # what's sealed / ticket pool / last score

python gov.py init                      # seal the red-line baseline (fingerprints now)
python gov.py init --only core          # re-seal one group, keep the others

python gov.py claim -m "what changed" --impact "blast radius" --ran "actual result" -p <path>
                                        # register a change; valid 24h by default

python gov.py gate --action edit -p <path>   # may this file change
python gov.py gate --action pack             # before packaging
python gov.py gate --action send -p <file>   # credential scan before sending, refuse on hit

python gov.py ticket new -t "title" -p <path> -s high|mid|low
python gov.py ticket note -t "something found in conversation" -p <path>
python gov.py ticket list                # board
python gov.py ticket show T-0001
python gov.py ticket block T-0001 --as ready|review|external|rule|record -m "what's blocking"
python gov.py ticket start T-0001
python gov.py ticket submit T-0001 --claim c<id>
python gov.py ticket verify T-0001 --cmd "repro command" --run
python gov.py ticket close T-0001 --rule criteria --entry "the rule text written into the criteria"
python gov.py ticket close T-0001 --rule none --reason "why no rule is needed and this is accepted"
python gov.py ticket wontfix T-0001 -m "why this cost is acceptable"
python gov.py backlog                    # which closed tickets never reached the criteria

python gov.py case -t "incident title" -s high -m "symptom/cause/loss" --regress "regression command"
```

## How to read `check` output

```
score 79 / 100 · fair
  S1   standard   85   clone groups 3, same-name-different-meaning 2
  S3   drift      89   ...
```

Six lines: five score, one only advises.

| Line | Asks | Weight |
|---|---|---|
| S1 standard | duplication, verbosity, bad names | .28 |
| S3 drift | docs say one thing, code another | .28 |
| S2 bloat | a single file too big to read | .17 |
| S6 red lines | are key files protected, were they changed | .17 |
| S5 defects | TODO markers, swallowed exceptions | .10 |
| S4 tuning | advises only, no score | — |

Three easy misreadings:

1. **`score: null` means "this line doesn't apply to this repo", not 0.** A small
   project with no red-line list is not defective, so S6 returns `null`; the
   aggregate drops the whole line and renormalizes the remaining weights. Seeing
   `—` doesn't mean go "fix" it.
2. **`gaps` are gaps, not errors.** Each is `{metric, now, target, label}` — "this
   metric is here, it should be there" — not "you made a mistake".
3. **`evidence` is a coordinate.** Like `file.py:12`. Go read that line before
   acting; don't infer from the summary.

The `prev` field is the last score for the same root. **When the score drops,
separate two things first**: did the code get worse, or did the criteria change?
Criteria live in `criteria.json` and `symptoms/thresholds.py` — if someone else
moved a threshold, you will find no corresponding regression in the code. That is
precisely why this tool exists.

## Prohibitions (this part matters more than the commands)

**1. Never change the criteria yourself.** `criteria.json` (criteria table),
`redlines.json` (red-line list), `symptoms/thresholds.py` (thresholds) are
**data and standards, not code**. Editing them is editing the ruler. You have no
authority to decide "this rule should be loosened" — that is a human judgment.

**2. Never declare yourself passing.** This isn't etiquette; it's pinned in
`criteria.json`'s `total_rules`: the governor may not declare itself passing, only
a human can. You may say "check is 85 this time, S1 is 65, because X". You may not
say "it's fine now".

**3. Never touch the criteria to make the score look better.** Score drops →
loosen a threshold → score comes back. This is the most dangerous failure mode of
the whole design, worse than doing nothing, because it turns the standard into a
downstream function of the result.

**4. Never edit a red-line file without `claim`.** The order is `gate` → `claim` →
edit → report. Done backwards, it's retrofitting a justification, which is the
same as not registering at all.

**5. Never batch-fix everything `check` reported.** Detection creates a ticket
marked "awaiting review"; a human agrees before anything moves. You may write
"I suggest this change, at this cost" on the ticket — but wait before acting.

**6. Never use `--force` to bypass the close gates.** Closing has four conditions,
all required: a `claim` registration, a regression that actually ran and passed, a
regression command that isn't a placeholder, and a rule write-back choice (choosing
`none` requires a reason; choosing `criteria`/`redlines` requires the rule text).
Plus one more: **if the problem still shows up in the latest check, it cannot be
closed.** `--force` is for "I'm closing something else", not for getting through.

**7. Never add checks, gates or soft vetoes.** If you find a missing protection,
report it and let a human decide. Quietly adding "just a small validation" looks
harmless and takes the judgment out of human hands.

## Ticket state machine (don't skip steps)

```
new ──block --as ready──> fixing ──start──> (edit) ──submit --claim──> verifying
                                                                       │
                                             verify --cmd ... --run ───┤
                                                                       ▼
                                                     close --rule ... or wontfix
```

- `block` has five states: `ready` (can start now) / `review` (waiting on a human) /
  `external` (waiting outside) / `rule` (waiting on a decision) / `record` (waiting
  on registration).
- The claim id in `submit --claim` must exist in the registry and not be expired —
  you can't make one up.
- `verify --cmd` must be a command that **reproduces the original problem**:
  `rc!=0` before the fix, `rc==0` after. A placeholder like
  `python -c "print(1)"` is refused on the spot, not at close time.

## A complete work sequence

```bash
# 1. Lay of the land
python gov.py status
python gov.py check . --json > /tmp/before.json

# 2. Ask the gate before touching anything
python gov.py gate --action edit -p src/core.py
#   refused → stop, tell the human "this file is inside a red line, it needs
#   registration first". Do not claim it yourself and continue.

# 3. Allowed → edit. Inside a red line → register first
python gov.py claim -m "extract X into its own function" --impact "core.py and its 3 callers" -p src/core.py

# 4. Edit

# 5. Check again, compare with before
python gov.py check . --json > /tmp/after.json

# 6. Turn findings into tickets; do not fix them yourself
python gov.py check . --to-ticket
```

## Tuning session: when you're called in to judge

When a human asks "what should I fix first", what they need is judgment, not
sorting. This is your job, not the script's.

```bash
python gov.py tune brief --out .governor/brief.md
```

The work order has seven sections: goals, current state, gaps, trend, existing
tickets and rejection memory, what you may not do, and what you must deliver.
**Read all seven before writing anything**, especially the fifth — it holds
suggestions a human already rejected, and repeating one destroys the report's
credibility.

Order of judgment (the order matters more than the conclusion):

1. **Look for one action that narrows several lines at once.** If it exists, it
   goes first. Merging clones lowers duplication, line count and reading difficulty
   together — worth far more than "fix whichever line scores lowest".
2. **Then look for small gaps with very low cost.** A rename, a one-line
   docstring: ten minutes, worth a slot.
3. **Big gap, high cost, needs a rewrite → put it in `withheld` and say why you
   held back.** `withheld` demonstrates your judgment better than `items`: what you
   saw and chose not to do yet.
4. **Don't mention what's already met. Don't repeat what someone is already doing.**
5. **If there really is nothing worth doing, `items` is an empty array.** Padding to
   three is worse than delivering one.

Four self-checks before you hand it back:

- Does each `title` name a concrete object? "Improve duplication" fails;
  "merge the three collect implementations under lib/" passes.
- Is each `accept` a command you can run, or a state you can count? "Clearer code"
  is not acceptance.
- Is each `evidence.path` a file that really exists on disk? Fabricated ones are
  rejected by `apply`, and the whole item is rejected with them.
- More than 5 items? Only the first 5 are kept; the rest are wasted.

**Criteria can be proposed, never changed.** If you think a criterion doesn't
apply to this project, write it in `criteria_notes`, one sentence on why. Do not
edit `criteria.json`, `redlines.json` or `symptoms/thresholds.py` — that's the
ruler, and making the score look good by moving the ruler is exactly what this
tool exists to prevent.

## The tool's own constraints

Some entries in `criteria.json`'s `total_rules` are **constraints on AI**, not
judgments about your project. Reading them is more useful than reading the feature
list:

- It may not add rules, checks or soft vetoes. Missing protection is reported, not added.
- It may not declare itself passing.
- Fixing one instance doesn't close a ticket; it must answer "which rule does this add".
- It only files tickets; it doesn't decide whether to fix.
- Red lines are a human judgment; the tool never generates them.

An empty red-line list is **a normal state**, not a to-do. A tool that installs its
own gate is the most dangerous way this kind of thing fails.

## Common misconceptions

- **"100 means good code."** No. It measures six kinds of measurable degradation. It
  can't tell whether the design is right or the requirements are right.
- **"Low score → fix the lowest line first."** Not necessarily. Low S6 usually means
  a missing baseline (run `init`), not bad code; low S3 usually means the docs don't
  name files, not that the docs are wrong.
- **"Stale docs are my fault for changing code."** Not always. A freshly cloned repo
  writes every file in the same second; the mtime comparison already leaves margin,
  but a toolchain that rewrites mtimes in bulk will produce false positives.
- **"Local and CI scores should match."** Not necessarily. S3's staleness compares
  mtimes; the same code on different machines has different mtime histories, so
  scores can differ by a few points. Before comparing scores, make sure you're
  comparing the same tree.

## When not to use it

- One-off scripts and tiny tools: S6 returns `null`, S3 only asks for a README — it
  runs, but says little.
- Pure frontend / non-Python projects: S1 only has a regex-level supplement for
  JS/TS, far shallower than the Python analysis.
- Wanting it to judge whether the design is right: it doesn't judge design, only
  measurable degradation.
- You have 30 seconds: `check` is fast, but `init` scans the whole tree on a large
  repo. Use `check --changed` first.
