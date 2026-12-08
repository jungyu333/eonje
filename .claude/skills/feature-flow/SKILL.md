---
name: feature-flow
description: Use when starting or continuing a feature, fix, or chore in the eonje repo that will become a pull request - the user says "이 작업 하자", "다음 작업 보여줘", "커밋 완료", asks to plan commits, implement the next commit, run a job on dev, or take a change to production.
---

# feature-flow

One pull request, built one commit at a time, with the user deciding at every step.
Code rules live in `CLAUDE.md`; design decisions live in `docs/design.md`. This skill is only the order of work.

**One step per turn.** Finish the step, report, stop, and wait for the user. Keep reports short.
No dates, deadlines, or time estimates in plans; order and priority only.

## 1. Start

0. If the user asks what to work on next, read section 11 (PR order) and section 12 (open items) of
   `docs/design.md` and `git log --oneline -10`, then name the next PR and its first step. Do not start it.
1. Read the sections of `docs/design.md` the work touches. If the doc and the request disagree, say so first.
2. List what is undecided and settle it with the user before any code.
3. If behaviour of a tool is unknown and its docs are unavailable, write a throwaway probe and have the user
   run it. Delete the probe afterwards; never commit it.
4. Propose the commit plan in order: docs (rules) -> settings -> storage -> flow -> job and wiring -> DAG ->
   docs (what was built and measured). Wait for the user to create the branch.

## 2. Each commit

A commit turn has these parts, in this order:

1. **Reason** - why this change, and why this shape, before any code.
2. **Who writes** - the user chooses each time.
    - "보여줘": show complete, copy-pasteable code (no elisions). The user writes it.
    - "너가 해줘": edit the files. Do not commit.
    - Not said: show the code. Never edit unasked. Docs (`docs/`, `README.md`, `CLAUDE.md`) are yours to write.
3. **Code** - run the project's ruff check and format on it before showing or finishing.
4. **Behaviour list** - plain-language cases for `/write-tests`, grouped by test file. No test code.
5. **Verified / not verified** - what you ran and saw, and what only the user's run can show.
6. **Commit message** - one suggested Conventional Commits line. The user commits with `/commit`.

When the user says they wrote or committed it, read the changed files once (read-only) and run ruff:
IDE auto-imports reorder imports and unwrap lines.

## 3. Run on dev

1. Give the exact `make` commands. The user runs them in PowerShell.
2. Ask for result lines only; on failure, the `Caused by:` line and the final summary.
3. A dev run that changes nothing (0 rows, 0 files) proves the call works, not that the logic does. Say which.

## 4. Deliver

1. `/review`, then `/create-pr`. The user merges.
2. New DAGs register paused in production; say so, and say what to check before enabling.
3. **Anything that deletes or rewrites production data runs read-only first** (dry run, list, count),
   and its log must say what was touched, not only how many.
4. State expected results as estimates and label them. If a result differs, say so plainly before explaining.

## 5. Record

1. Put measured numbers in `docs/design.md` next to the rule they belong to, with the date.
2. Mark each number as measured, read from a log, or calculated.
3. Move what is still unknown to section 12, and remove what is now settled.
4. If a prediction was wrong, write what was expected, what happened, and the rule that follows from it.

## Who does what

| Step         | Tool                                                   |
|--------------|--------------------------------------------------------|
| Tests        | `/write-tests` (`test-author`) from the behaviour list |
| Commit       | `/commit` (`committer`)                                |
| Design drift | `/design-sync`                                         |
| Review       | `/review` (`reviewer`)                                 |
| Pull request | `/create-pr` (`pr-author`)                             |
