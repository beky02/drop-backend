---
description: The project manager on autopilot — picks the next task with the project-lead agent, starts it in its own new session (/task <ID> auto), and when that session has merged, starts the next one, until something needs the owner or nothing is ready. Usage /pm, or /pm <n> to stop after n tasks.
argument-hint: "[max tasks]"
---
# Project manager on autopilot

This session is the project manager's desk, and it builds nothing itself. The `project-lead` agent picks the
work, each task gets its own new session (`/task <ID> auto`, chain mode), and this session keeps the chain
going. It tells the owner only what needs them. Limit: **$ARGUMENTS** tasks; empty means until something needs
the owner or nothing is ready.

Rules of the chain:

- One task at a time, in this checkout, with no worktree: `/task` switches branches here, and two `make verify`
  runs on one laptop fail each other's timing guards. This session runs no git command and no gate while a
  task session works.
- A task session merges its own branch into local `main` when `make gate` is green, `make perf AB=main` ran
  where required and no BLOCKER or MAJOR is open (`/task`, chain mode; B13b). The full `make verify` runs only
  at the owner's word. Never push.
- Anything that is the owner's call stops the chain: an open D-decision nobody answered, a doc conflict, a
  breaking contract change, a golden change, an open BLOCKER, a red gate after its attempts, a merge conflict.

## Each round

1. **State.** `git branch --show-current` and `git status --short`: `main` must be checked out, and no tracked
   file may be changed except `docs/tasks/README.md` and `docs/tasks/BACKLOG.md`. Untracked files are fine.
   Otherwise tell the owner what is in the way and stop.
2. **Pick.** Launch `project-lead` with mode `next` in the foreground.
   - OPEN names a finished branch: merge it (`git merge --no-ff`, then `make check`) if its report shows a green
     `make gate` (perf where required) and no open BLOCKER or MAJOR. Otherwise stop and ask.
   - OPEN names a task in progress: it is the pick, resumed.
   - No NEXT: stop, and list the owner's asks and what is waiting.
   - The pick needs owner decisions at its gate (its spec's open D-decisions, OWNER DECISIONS, an ask that names
     it): ask them now with AskUserQuestion, before the start, and put the answers in the prompt, so the task
     runs through. Asks that don't block the pick are listed once in your message; don't wait for them.
3. **Start** the pick in its own new session, titled `<ID> — <what>`, with this prompt:

   ```
   /task <ID> auto

   Started by the project manager session (/pm): chain mode. If this message didn't start the /task command,
   invoke it with the Skill tool (skill "task", args "<ID> auto"). The project-lead's pick: <its NEXT line>.
   The owner's answers given up front: <D1 = …, … | none>. Merge per chain mode when you finish. Don't start
   another task: the project manager does that.
   ```

   In the desktop app use `start_session`: initiation `user_asked`, context `fresh`, `use_worktree: false`. Tell
   the owner in one line with the session's link, then end your turn: its note wakes you. Without a session
   tool, run it here with the Skill tool (`task`, `<ID> auto`) and go to step 4 when it ends.
4. **When the task session reports.** A note is its report, not proof: check `git log --oneline -3 main` and
   `make board` (the task done, no branch left open).
   - Done and merged: one line to the owner (what was built, the merge commit, any owed run). Next round at
     step 1, unless the limit is reached.
   - Waiting for the owner: one line with what it asks and the session's link; end your turn. Go on when its
     next note says it is done.
   - Blocked or failed: stop the chain. Say why in two lines and what the owner can do.
5. **Stop.** When the chain stops, end with what ran (IDs and merge commits), the next task (the lead's NEXT),
   and the owner's asks. Never end without naming the next task.

The lead's ALONGSIDE tasks don't run in the chain. Offer one as its own session in a worktree only if the owner
asks for parallel work, and never while a gate runs.
