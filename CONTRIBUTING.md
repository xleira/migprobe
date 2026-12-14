# Contributing

Bug reports and pull requests are welcome. The most useful report is a small
migration that `migprobe` gets wrong: the SQL, the schema before it, and what you
expected instead.

## Setting up

```
python -m pip install -e . pytest
python -m pytest -q
```

## Adding a rule

1. Add it to `migprobe/rules.py` with the next free `MS0xx` code, a severity and
   a paragraph explaining the failure mode.
2. Emit it from `migprobe/runner.py`, using a snapshot diff rather than parsing
   the statement. If the finding depends on rows, it must be skipped when there
   are none.
3. Add a test to `tests/test_runner.py` that builds a real SQLite database and
   asserts both the finding and the line it points at.
4. Add a row to the table in `README.md`.

## Ground rules

- No dependencies. The standard library is enough, and a checker people run in
  CI should install in a second.
- Findings must be reproducible: same input, same output, same line numbers.
- A false positive is worse than a missed check. If a rule cannot tell a
  deliberate change from an accident, make it a note, not an error.
