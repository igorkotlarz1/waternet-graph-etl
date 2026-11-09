---
name: start-session
description: Starts a numbered work session on the HDiSED project. Loads only the context this session needs, prepares a branch and presents a plan for approval. Usage /start-session <n>.
argument-hint: "<session number>"
disable-model-invocation: true
---

# Start session $ARGUMENTS

The goal is a narrow, predictable start: one session, one goal from `docs/goals.md`, a plan approved before any code.

## 1. Determine the session number
- The number is `$ARGUMENTS`. If empty, take the first session marked "to do" in the status table of `docs/progress.md` and confirm it with the user.
- If the previous session has no entry in the `docs/progress.md` log, ask whether to close it first with `/end-session`.

## 2. Load only the context you need
Read in this order and nothing more unless the plan requires it:
1. `docs/goals.md`: **only** the "Session N" section and the G goals it refers to.
2. `docs/progress.md`: the status table, "Later" and the **latest** log entry.
3. `docs/decisions.md`: ADR headings only (full text only when the session touches that topic).
4. `docs/context.md`: only the sections the session scope points to (e.g. §4 data model for loading, §5 for rules).
5. Code: only the files the session changes and their direct dependencies.

Do not read `docs/architecture.html` (it is the version for the instructor; its content is in `context.md`).

## 3. Check repository and environment state
```bash
git status --short && git log --oneline -5
docker compose ps
```
- Dirty working tree: show the changes and ask what to do with them. Never commit someone else's changes on your own.
- Create a branch from `main`: `git switch main && git pull --ff-only && git switch -c session/NN-short-description` (NN with two digits).
- If the session needs the databases and the containers are down, ask the user to run `docker compose up -d` or start them yourself if you have permission.

## 4. Present the plan and wait for approval
Write briefly:
- **Session goal** in one sentence.
- **Acceptance criteria** copied from `goals.md` as a checklist.
- **Plan**: at most 5 steps, each listing the files to create or change.
- **Out of scope**: what you deliberately leave out.
- **Risks or questions**, if any.

Do not write code until the user approves the plan.

## Rules for the session
- Stick to the invariants in `CLAUDE.md`. If a task requires breaking one, stop and propose an ADR in `docs/decisions.md`.
- Out-of-scope ideas go to "Later" in `docs/progress.md`; do not implement them.
- New dependencies in `pyproject.toml` only with the user's approval.
- Everything you write is in English: code, comments, CLI messages, docs, commit messages.
- After each plan step, run the relevant quick check (pytest for the changed module, `dbt build -s <model>+`, `ruff check`).
- When the context grows long or the task grows beyond the plan, propose closing the session (`/end-session`) and continuing in the next one.
