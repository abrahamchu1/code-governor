# Design trade-offs

This document explains *why* it's built this way, not how to use it. Usage is in
the [README](README.md).

**English** · [中文](DESIGN.zh-CN.md)

---

## 1. Why lines are split by symptom, not by check

First, what this thing is: **a health plan for vibe coding, not a grader.**

A grader wants a verdict (pass / fail) that you read and put down. A health plan
wants a few numbers that show which indicator is sliding. Every trade-off below
follows from that — including why there are six lines, why a score is allowed to be
empty, why it doesn't auto-fix, and why it won't declare you passing.

The first version was a checklist: are the hashes right, are the docs fresh, is
there a hardcoded credential, do the tests assert anything. Every item had a clear
pass condition, and the run produced a green table.

The problem was how people used it. Nobody asks "should I run the hash check or the
scan today"; they ask **"is this turning into a pile of duplicate code again"**. The
organisation of the checklist didn't match the question in the user's head, so the
table was green and the person still didn't know what to do.

So the axis changed: six lines by **symptom** — standard, bloat, drift, defects,
red lines, tuning. Each line answers a question someone would actually ask out loud:

| Line | The question |
|---|---|
| Standard | is the AI writing the same thing over and over |
| Bloat | is there a file too big to read anymore |
| Drift | do the docs and the code still say the same thing |
| Defects | when something breaks, can I find out why |
| Red lines | if a critical file changed, would I know |
| Tuning | so much to fix — which one first |

**The axis changed; the criteria did not.** That's deliberate: if you also nudge the
standards while reorganising, then "the score changed" can never be attributed to
the reorganisation or to the ruler. The six lines use the same checks as before;
only the order of telling changed.

## 2. Four self-imposed constraints

**One: every threshold lives in config.** `config.json`'s `check` section holds the
weights, the four grades (85/70/55/40), the target/floor of each scoring curve, how
many lines counts as a long function, how deep counts as deep nesting, and the
ticket cap. Turn a knob without touching code, effective on the next run. Missing
keys fall back to defaults in code — a broken config must not stall a whole line.

**Two: detection is detection; fixing needs a human nod.** Findings become tickets
marked "awaiting review". A human looks, and only on acceptance does anything move.
Rejected items go into rejection memory, and **won't be re-filed unless the count
grows to 1.2× what it was** — without that, rejecting something is the same as not
rejecting it, and the pool only grows.

**Three: every run must be comparable to the last.** The history file records the
total and each line's score, so the report can say "duplication 36 → 34 (−2)"
directly. A history that records line counts but not scores can't answer "did it
actually get better".

**Four: the red-line line gives no advice.** It reports "these hub files have no
protection" and never "you should add a red line". A system that installs its own
gate is the most dangerous failure mode for this class of tool.

## 3. Three lessons about criteria

These were paid for; they're worth more than the code.

### 3.1 Get the units right

"Documentation drift" originally added "functions missing a docstring" to "files with
stale docs" and divided by file count. A 156-file project with 259 undocumented
functions produced a ratio of 1.66, pinned at zero — the line could never recover no
matter how much documentation you wrote. Effectively dead.

Two quantities with different units can't be added. Split into two ratios, scored
separately and weighted, it finally moves when you write more docs.

**A criterion that computes the wrong thing is worse than one that's too lenient.**
Too lenient gets noticed (the score looks inflated, someone objects). Wrong just
makes people give up on the line — it can't move, and a number that can't move stops
being watched.

### 3.2 A line without a score doesn't belong in the score table

The five lines' weights sum to exactly 1. Tuning **isn't in there**. Its output is an
action list — "do this first" — which has no good/bad dimension; forcing a score on
it only makes the total meaningless.

Putting it in the table doesn't just add a row; that row permanently reads "no result
this time", and the reader concludes a tool is broken and goes hunting for a fault
that doesn't exist.

### 3.3 A criterion must be able to say "this isn't mine"

The red-line line originally judged every repo: no red-line list meant 25 points. On
a 156-file project that's right (it really should have one). On a three-file tool it's
wrong — **not having a red-line list isn't a defect, it's a question that doesn't
apply.** 25 says "you did badly"; 100 says "you did well"; both are false.

So the result structure allows an empty score, meaning "not applicable":

- The aggregate drops the whole line and **renormalises the remaining weights**.
  Keeping the original denominator counts "not mine" as "scored zero", and small
  projects can never reach 70.
- Terminal, panel and HTML report all show "—" and sort it last. Using 0 paints it red
  as "rotting" — a small tool seeing its red-line column rotting just concludes it's
  bad.
- A line that doesn't apply produces no suggestions: a criterion that doesn't hold
  shouldn't become a to-do.

The trigger is **project size**, not "has a config": under 10 source files, red lines
aren't discussed; under 5 files, only "has docs" is required rather than naming each
file — a three-file project with a README saying "my little tool" is enough, and
judging it by file mentions would pin it at 0% forever.

**Adjusting thresholds can't fix this.** Moving the bar from 25 to 60 still scores the
small project, just more flatteringly, and lets the big project through with it. A
criterion has to be able to express "not applicable" — that's structural.

## 4. The seven self-constraints

These produce no detection capability at all. They enforce one thing: **don't let the
tool itself become a new dogma.**

The most common mistake a checking tool makes isn't a miss; it's becoming dogma.

On its first successful run it gave itself 92. That felt good for a moment, and then:
a tool giving itself 92 and a person issuing themselves a certificate are the same
thing.

So `criteria.json`'s `total_rules` exists. Seven rules, each with code behind it, not
a slogan on a wall:

| Rule | Enforced by |
|---|---|
| May not add rules, checks or soft vetoes on its own | if the signature field in criteria / red lines is empty, any rule change is void |
| May not declare itself passing | no `pass` / `approve` in the CLI, only `sign`, which records a name |
| Criteria only take effect when signed | empty signature → all output degrades to draft, unusable as a blocking basis |
| Closing a ticket requires answering "which rule does this add" | fixing one instance doesn't close it; choosing "no rule" requires a reason |
| Irreversible actions pass a gate first | `gate` exit 0 allows / 1 refuses; checking afterwards is remediation |
| Anything leaving the machine passes a gate | credentials always refused, even if registered |
| Max 5 pending decisions per officer per day | the rest are folded and counted as noise, so volume can't drown judgment |

The fourth is the most useful. Closing originally only asked "is it fixed", so I
closed a pile of tickets marked "fixed" with no rule changed — and two months later
the same mistake reappeared in a different file. Now closing must answer: **which rule
does this add.** "None" is allowed, with a reason.

The last one came from being annoyed at itself. Once a tool can suggest, it suggests a
lot, and a lot of suggestions equals no suggestions, because nobody reads them.

## 5. Why there is no auto-fix

With an AI available, fixing what you just detected is the obvious next step. This
project doesn't, for two reasons.

**First, a fix hides a detection failure.** If it fixes something wrongly, what you
see is "the problem is gone", not "it was wrong". A detector's credibility comes only
from "everything it reports is real", and auto-fix destroys that signal.

**Second, fixing is the step that needs human judgment most.** Whether to split a
function depends on how you intend to use it; the tool doesn't know. The most it can
say is "here's a 300-line function". Whether and how to split it is a design decision.

So its output is always "here is what was detected", and then it stops and waits.

## The brief never blocks, the map never guesses

`check` looks at what the code became. The brief and the map look at the thirty
seconds before an edit. Three decisions inside them are non-obvious enough to write
down, because each one has an obvious alternative that is worse.

**1. The brief does not judge.** It could: it already knows the levels and the
rules. But a brief that judged would be a ninth officer — one nobody asked for, with
no baseline and no state machine, deciding on the spot. So it only explains:
"absolute" means stop because a human wrote it that way, not because the brief
decided. Blocking stays in `gate`, where there is a signature, an open ticket and a
claim behind it.

**2. The map records what it cannot resolve instead of guessing.** A path assembled
at runtime from `sys.path.insert` goes to `unresolved`. A fuzzy match would make the
graph look complete; it would also be wrong in a way nobody checks, because a filled
graph looks finished. An empty slot gets investigated; a wrong edge does not.

**3. Ambiguous edges do not count toward in-degree.** When one `import foo` matches
nine same-name files, recording nine in-edges turns "1 file imports it" into "9 files
import it" — a number that reads as precise and is fabricated. The edges are kept and
marked, so the *existence* of the problem is visible without its magnitude being
invented. The same reasoning is why copies are decided by content hash rather than by
name: a shared name is a lead, not a conclusion.

**4. Four kinds of copy, not two.** "Duplicate" and "not duplicate" would put a
release-shaped copy (a packaging directory holding the same logic with paths inlined)
in the same bucket as a file that was edited apart from its twin. The first is normal,
the second is the accident this tool exists to catch. Mixing them buries the one you
need to look at.

These four are also why the brief and the map are separate commands rather than two
more lines of `check`: `check` answers "how is this repo", which must stay
reproducible and cheap. The brief and the map answer "what happens if I touch this
line right now", which needs a snapshot that goes stale — and says so when it does.

## What is deliberately absent

Three capabilities exist in the private node this was extracted from and do not ship
here, for the same reason: each would make the tool claim authority it has not been
given.

- **A disk cleaner.** Deleting files needs a recycle bin, a whitelist and a human in
  the loop; it belongs to the operating system layer. A tool whose whole promise is
  "it only reports" should not also hold a delete button — the day it guesses wrong,
  every other verdict it ever gave becomes suspect.
- **A business review.** "Revenue effect / operational efficiency / architecture" is
  the right frame *for that node*, wired to that node's data. The generalisable part
  is `tune`: it assembles the evidence and hands the judgment to a person.
- **A third UI.** `check --html` covers "send it to someone", `panel` covers "look at
  it daily". A single-file web panel would be a third place for the same numbers to
  drift apart, and drift is the thing this tool measures.

## 6. Why tuning goes to a model, and only for judgment

The first five lines can be written as code: duplication is computable, line counts
are countable, doc coverage is comparable. "What to do first" is not writable — it
depends on **what this project is trying to become**.

A real fork: a repo at S1 87, S6 67. Sorted by score, do red lines first. But if that
repo is being handed to someone else next month, red lines are wasted effort — the new
owner doesn't care about red lines, they care whether changing one function breaks
something else. What should come first is splitting that 300-line function. Same
scores, opposite answers; the difference is entirely the goal.

Rules can compute "how far off", not "worth it". That's the boundary of this section,
and the reason it has to go to a model.

But the model only **judges**. It doesn't execute, and it doesn't touch the criteria.
Three roles, drawn hard:

| Who | Owns | What happens if it crosses |
|---|---|---|
| Human | writing goals (`.governor/goals.json`), reviewing suggestions, signing criteria changes | goals written as metrics → the system degrades into threshold sorting |
| Model | reading the work order, deciding what first, why, how to verify | letting it edit criteria → the score becomes downstream of the result, worthless |
| Tool | assembling material, validating, filing tickets, recording rejections | letting it judge → handing a human's seat to a function with no context |

**"Self-evolution" here means precisely**: not that the system gets smarter, but that
it stops repeating a mistake. Rejecting a suggestion requires a reason; the reason
enters rejection memory; the next work order puts it in front of the model. After three
rounds the same mistake can't be raised — that's the tool's memory, not the model's.

Why the criteria don't evolve along with it, section 3 already covered: if the ruler
floats with the goal, the measurement means nothing. So the model may propose "this
criterion doesn't apply here" (`criteria_notes`); whether it changes is a human call.
Between proposal and execution there is a person, and that isn't an efficiency loss —
it's the reason this tool exists.

## 7. Why `tr(zh, en)` and not a key table

Every output string takes two arguments: `tr('中文', 'English')`. Not
`t('s1.summary')` with a table elsewhere.

Key tables drift. You change a Chinese sentence, forget the key, and the English
stays on the old wording — two outputs that no longer say the same thing, and
nobody compares them because each one reads fine on its own. Dual arguments put
both languages on the same line: to change one you have to look at the other.
It cannot drift, because it is in front of you.

The cost is real: one extra argument at every output point, roughly 250 of them.
That cost is deliberate. Translation isn't a one-time task you finish and walk
away from; it's an obligation that comes back every time someone edits a sentence.
The cost has to land at the moment of editing, not somewhere else.

Three consequences worth knowing:

**Missing English falls back to Chinese, it doesn't raise.** A half-Chinese line
beats a crash — but `tools/i18n_audit.py` reports every string that lacks a
translation, so the fallback never quietly becomes the default.

**The gate is dynamic, not static.** The audit actually runs `--lang en` over a
list of commands and fails if any Chinese appears in stdout or stderr. It measures
what an English user sees, not how many lines were changed — the second number is
self-congratulation, the first is a fact. The static AST pass exists too, but only
to locate misses in branches the dynamic run never reaches.

**The covered commands are listed explicitly.** The audit's command list is the
definition of "translated" — 46 command forms across 20 commands today, `officers/align/source_audit.py`
deliberately outside it. A checker that reports "all good" while half the surface
is untranslated is worse than no checker, so the list is written down rather than
implied.

**The audit does not judge your data.** Ticket titles, notes and red-line labels
are written by the person filing them; they keep whatever language they were
written in. That is why the dynamic pass runs against a throwaway state directory
(`GOV_STATE`) instead of the real one — otherwise it would be measuring the
language of someone's data and calling it a translation bug.

Data tables (line names, grades, trend labels) hold both languages in one row
rather than two parallel dicts. Two dicts get out of sync the first time someone
adds a metric and forgets the second file — and the failure is silent, a missing
row rather than an error.

## Appendix: module index

One line per code file. Read this table before changing code; it saves re-deriving.

### Entry point and foundation

| File | What it does |
|---|---|
| `gov.py` | CLI entry. Nineteen subcommands (plus the optional `panel`): init / status / claim / case / ticket / backlog / gate / check / tune / map / brief / redline / criteria / run / report / hourly / align / bloat / adopt. Everything below the entry point lives in `lib/`; `gov.py` stays under the bloat limit it enforces on others |
| `lib/common.py` | Foundation: path resolution, JSON IO, state directory, hashing, time. Everything imports from here; when it breaks, nothing errors — it just computes wrong |
| `lib/tickets.py` | Ticket state machine: intake, five states, four close gates (claim non-empty / regression passed / command not a placeholder / write-back chosen) |
| `lib/gate.py` | In-flight gate. `gate --action edit|send` returns 0 allow / 1 refuse; shares one index with the red-line list |
| `lib/secrets.py` | Credential scanning and sensitive-asset detection. The criterion for `gate --action send`, extracted from the inspection officer because a gate must not depend on the whole inspection framework |
| `lib/intake.py` | Intake: turns inspection and conversation findings into tickets — dedupe, similarity, fingerprinting |
| `lib/check_report.py` | Standalone HTML report. Single file, no external requests, opens offline |
| `lib/i18n.py` | Output language. `tr(zh, en)` dual-argument plus `--lang` / `GOV_LANG`. No key table, on purpose (section 7) |
| `lib/labels.py` | Display names for states, stuck-on codes, kinds, origins and officers — two languages per row, so adding a key cannot leave a half-filled table |
| `lib/tune_plan.py` | Tuning session. `brief` assembles the work order (goals / state / gaps / trend / rejection memory / boundaries / delivery format); `apply` validates the model's decisions and files tickets |

### Before the edit: the brief, the map, the signatures

| File | What it does |
|---|---|
| `lib/map.py` | Dependency graph: AST imports + `.py` literals in strings, resolution strength (exact / suffix / stem / none), copy detection by normalised hash, four kinds of copy. Reports only — never blocks |
| `lib/mapview.py` | The same graph reduced to blocks, layers and coordinates. Pure functions, no Qt: it can be tested, and changing a widget cannot change the layout |
| `lib/brief.py` | Before-you-touch-it brief: what this path hits, which standing rules apply and why, what moves with it. Also writes the managed block of a project's `AGENTS.md` |
| `lib/rsign.py` | Signature state for `criteria.json` and `redlines.json`. The digest covers the content fields only, so adding a ledger row does not invalidate a signature. Code never signs for a human |
| `lib/align.py` | Document anchors: line numbers follow the sentence. hit / moved / fuzzy / lost, and `lost` is never guessed |
| `lib/mdanchor.py` | One sentence: fold (full-width, dashes, whitespace), fingerprint, locate. The basis of `align` and of anything else that has to keep pointing at a line |
| `lib/adopt.py` | Survey a directory before governing it: size, entries, tests, credential-named files (names only, contents never read), overlap with an existing root |
| `lib/bloat.py` | Bloat rules: read, change, log to `state/config_log.jsonl`. Separate from the criteria table because a size limit is a knob, not a rule |
| `officers/redline.py` | Red-line officer: baseline vs. now, deny entries and paired entries, two levels carried through without merging |
| `officers/guard.py` | Gate officer: recently changed files with no claim. The only officer that speaks before the change lands |

### The six lines

| File | What it does |
|---|---|
| `lib/symptoms.py` | Aggregator: runs six, drops inapplicable lines, weights the total, records history, computes the delta |
| `symptoms/common.py` | Shared by all six: source collection, import graph, scoring curves, evidence and result structures |
| `symptoms/thresholds.py` | Threshold layer. Weights, grades, curves and per-line knobs all read from `config.json`, with defaults as fallback |
| `symptoms/s1_standard.py` | Standard: duplicate code, same source different name, same name different meaning, long functions, deep nesting, placeholder names, unused imports |
| `symptoms/s1_js.py` | Frontend supplement for S1: no AST for JS/TS, so regex and structural features |
| `symptoms/s2_bloat.py` | Bloat: file length, files per directory, lines per feature, artifact ratio, dead code |
| `symptoms/s2_deadcode.py` | Dead code under S2: unreachable statements, always-false conditions, zero-reference definitions (counted), guards comparing a field to a value nothing ever produces (evidence only, a human decides) |
| `symptoms/s3_drift.py` | Drift: doc coverage, orphan files, silent files, docstrings, stale docs |
| `symptoms/s5_bug.py` | Defects: TODO debt, swallowed exceptions, skipped tests |
| `symptoms/s6_redline.py` | Red lines: are hub files protected, did red lines ever block anything. Reads `<project>/redlines.json` first, so red lines follow the project rather than the tool; a group that covers none of the project's files counts as no group |
| `symptoms/s4_tune.py` | Tuning line. No score. Two jobs: rank suggestions by leverage (the fallback without a model), and translate project goals into ordering and gaps (goals change order, not scores) |
| `symptoms/to_ticket.py` | Turns findings into tickets. Always "awaiting review"; red lines never produce tickets |

### Reused pieces

| File | What it does |
|---|---|
| `officers/align/source_audit.py` | Python source parser: per-function fingerprints, import graph, clone detection. The standard line reuses it so the criteria stay consistent |
| `tools/i18n_audit.py` | i18n audit: runs the CLI with `--lang en` and fails on any Chinese left in output. The static AST pass only locates misses |

## Why two files for AI

`SKILL.md` and `AGENTS.md` aren't documentation. They're **constraints**.

The main user of this tool isn't a person — the AI is what changes the code. And AI has
a structural flaw: it doesn't go read the README. Put the rule in section ten of
`README.md` and it's forgotten by the eighth file. So the constraints must sit where it
**always** reads: `AGENTS.md` is auto-loaded by Codex / Cursor / Gemini CLI, `SKILL.md`
is loaded by the skill mechanism.

Both say the same thing, and the point isn't the command list — it's the **prohibition
list**: don't edit the criteria yourself, don't declare yourself passing, don't skip
registration to edit a red-line file, don't batch-fix what you detected. These four are
the only place this tool truly needs AI's cooperation; the rest it can just type.

Why these four must be hard constraints rather than advice: each one has a
"looks more efficient" temptation. Loosening a threshold is the fastest way to fix a
dropped score; fixing what you detected is the fastest way to close a ticket; claiming
a red-line file is a single command. **Every shortcut leads to the same place: the
standard becomes downstream of the result.**
