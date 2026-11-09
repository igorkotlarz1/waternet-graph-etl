---
name: end-session
description: Closes the current HDiSED session. Verifies acceptance criteria, runs tests, updates progress.md, goals.md and decisions.md, commits and points to the next step. Usage /end-session.
disable-model-invocation: true
---

# Close the session

A session ends in a state from which the next one (starting with an empty context) can continue without asking questions.

## 1. Identify the session
Take the number from the branch name `session/NN-...` (`git branch --show-current`). If the branch does not match, ask the user.

## 2. Quality checks
Run and show a short summary of the results:
```bash
uv run ruff check . && uv run ruff format --check .
uv run pytest -q -m "not e2e"
```
If the session changed `dbt/`: `cd dbt && uv run dbt build`.
If the session changed the Neo4j load or `cypher/`: run the relevant `hdised` command.
Do not hide failures. A failing test is recorded in the log as a known issue, never disabled.

## 3. Acceptance criteria
Go through the criteria in the "Session N" section of `docs/goals.md`. Mark each one:
- `[x]` met, with evidence (command, output, test),
- `[ ]` not met, with the reason.
Tick only the met criteria in `goals.md`. If all criteria of the session are met and a G goal is fully achieved, tick the G goal too.

## 4. Update the documentation
- `docs/progress.md`:
  - status table: session N → "done" or "partial", with the date; add a "to do" row for session N+1 if missing,
  - a new entry at the top of the log in this format:
    ```
    ### Session N: <title> (YYYY-MM-DD)
    - Done: ...
    - Not done / known issues: ...
    - Decisions: ADR-xxx or "none"
    - Key files: ...
    - Next step: ...
    ```
  - add new out-of-scope ideas to "Later".
- `docs/decisions.md`: if an architectural decision was made in the session, add an ADR.
- `docs/context.md`: update only if the data model, rule catalog or CLI interface changed.
- Never rewrite earlier log entries.
- Write everything in English.

## 5. Commit
- Show `git status` and `git diff --stat`.
- Commit using Conventional Commits with the session number, e.g. `feat(s07): staging models and rules V01–V05`. Several logical commits are fine.
- Do not push or merge unless the user explicitly asks. Suggest: `git push -u origin session/NN-...` and a merge into `main`.

## 6. Summary for the user
Briefly: what was done, what was not, test results, number and goal of the next session. Suggest `/clear` before `/start-session N+1` so the next session starts with a clean context.
