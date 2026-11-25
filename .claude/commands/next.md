---
description: Where drop-backend stands and what to do next — the next task with its reason and size, what is open, what can run alongside, what waits on the owner, drop-frontend or someone outside. Read-only. Use when the user asks what's next, where things stand or what to work on.
---
# What's next

1. Launch the `project-lead` agent with mode `next` in the foreground. Don't read the board yourself: the agent
   reads it in its own context.
2. Show the user only this, in this order, one line per item (skip an empty one):
   - **Open:** what must be finished first (a finished branch to merge, a task to resume).
   - **Next:** the ID, what it is, its size, why it is next, and how to start it: `/task next` (or
     `/task <ID>`).
   - **Then:** the two tasks after it.
   - **Alongside:** a task that can run in its own session, with its conflict risk.
   - **Your asks:** the few-minute items that unblock something (a merge, a D-decision, a runbook review, a
     drop-frontend contract request).
   - **Owed:** runs and reviews owed before the next milestone.
   - **Board drift:** one line, if the agent found any. The next `/task` fixes it.
3. Change nothing, commit nothing and start no task. End with the two ways to start: `/pm` runs the queue (each
   task in its own new session, merged when green, then the next one), and `/task next` runs just this one
   here.
