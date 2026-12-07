## What this changes

<!-- One or two sentences. If it fixes a finding, quote the line from the report. -->

## Checks

- [ ] `python -m unittest discover -s tests` passes
- [ ] `python tools/i18n_audit.py` passes — required if I touched anything a user reads
- [ ] `python gov.py check .` — the score did not drop, or the drop is explained below

<!-- If the score dropped: what got worse. "The number is lower but the code is
     better" is a real answer; deleting the finding is not. -->

## The four things this project refuses

- [ ] I did **not** edit `criteria.json` or `redlines.json` to make the number look better
- [ ] I did **not** claim a fix without a command that fails before it and passes after
- [ ] I did **not** touch a red-line file without registering it (`gov.py claim`)
- [ ] I did **not** bundle unrelated fixes — one pull request, one reason

## New user-visible strings

- [ ] Every new string goes through `tr('中文', 'English')` — both arguments, not just the Chinese one
- [ ] If I added a state, a stuck-on code or an officer, I added both columns to `lib/labels.py`

<!-- A half-translated string is worse than an untranslated one: the reader cannot
     tell whether the tool is broken or the translation is. `tools/i18n_audit.py`
     runs the real commands and fails on any Chinese in `--lang en` output. -->
