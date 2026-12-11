# AGENTS.md

This repo contains a governor (`gov.py`). Use it before and after changing code.
The full manual is **[SKILL.md](SKILL.md)** — read that first. This file is only
the hardest part.

## Three hard rules

1. **Never change the criteria yourself.** `criteria.json`, `redlines.json` and
   `symptoms/thresholds.py` are standards, not code. Editing them is editing the
   ruler, and whether the ruler should move is a human judgment.
2. **Never declare yourself passing.** You may say "check is 85, S1 is 65, because
   X". You may not say "it's fine now". Only a human declares that.
3. **Never edit a red-line file without registering.** The order is always:
   `gate` → `claim` → edit.

## Before changing

```bash
python gov.py status                                  # what state is this repo in
python gov.py check . --json > /tmp/before.json       # a baseline to compare against
python gov.py brief <file>                            # what this path hits, and what it drags
python gov.py gate --action edit -p <file>            # exit 0 allows / 1 refuses
```

`brief` is the only command that puts the red lines and the blast radius in front of
you **before** the edit; everything else tells you afterwards, when the only choices
left are undo and explain. Read "absolute" as stop and "advisory" as a hint — they
are not two severities of one thing.

No map yet? Build it once per project: `python gov.py map build -p .`
After changing imports, rebuild it: the map is a snapshot, not a live view.

If refused, stop and tell the human "this file is inside a red line". **Do not
claim it yourself and carry on.**

## After changing

```bash
python gov.py check . --json > /tmp/after.json
python gov.py check . --to-ticket      # findings become tickets, marked "awaiting review"
```

If the score dropped, first determine whether the code got worse or the criteria
changed. Criteria live in `criteria.json` and `symptoms/thresholds.py`; if someone
else moved a threshold, you will find no corresponding regression in the code.

## Two ways to misread the output

- `score: null` means "this line doesn't apply to this repo", not 0. A small
  project with no red-line list is not defective. Don't "fix" a `—`.
- `evidence` is a coordinate (`file.py:12`). Read that line; don't guess from the
  `summary`.

## If you find a problem

File a ticket; don't decide whether to fix it:

```bash
python gov.py ticket note -t "title" -p <path>
```

The ticket is marked "awaiting review". You may write the suggestion and its cost
on the ticket, but wait for a human before acting.
