# The database host's clock jumped

The database clock decides every bid, deadline and close, and each bid's time goes into the public bid log
(ADR-002). A bid's time is never earlier than the drop's last bid (B15), so a clock that steps **back** can't
put a later bid before an earlier one. But:
- a step **back** of Δ stops the drop's time for up to Δ (bids carry the last bid's millisecond), and a close
  waits up to Δ longer;
- a step **forward** of Δ shortens every live drop's clock by Δ, and no rule in the code can catch it.

So the database host must **slew** its clock, never step it, while drops run (`infra/README.md`, "Database host
clock"): chrony with `makestep 1.0 3` (step only at boot), one time source policy for every host, the
hypervisor's PTP clock on VMs, and no live migration during a drop.

## How you notice
- chronyd logs `System clock wrong by …` or `System clock was stepped by …`; or `chronyc tracking` shows the
  system time more than 50 ms off, or not synchronised.
- `bids.clock_behind` in an API's log: the database clock went back during a drop; `behind_ms` is the size of
  the step. (B12a turns both into alerts.)
- Viewers saying the clock "froze" for a moment (a step back), or a drop ending sooner than its clock said (a
  step forward).

## Act
1. Find out which way and how much: chronyd's log line, or the largest `behind_ms`.
2. **Step back:** nothing to repair: the order of bids held, and the drop's time catches up by itself. Note
   it in the incident note.
3. **Step forward during a live drop:** the drops LIVE at that moment lost Δ of clock. If Δ is more than a
   second or two, treat each as a fairness incident: look at its bid log around the step, and decide with two
   admins whether its result stands (a support case for users who say they were cut short). Don't edit any time
   in the database.
4. Fix the cause: the chrony configuration, the VM migration, a manual `date -s`. Then check every host against
   one time source.
5. **A poll (B34a):** a poll closes at its `endsAt` by the database clock with no job, so a step **back** across
   an open poll's end makes it current and votable again until the clock passes the end once more. If
   `GET /admin/polls` shows a poll CLOSED by its end whose stored status is still OPEN, close it
   (`POST /admin/polls/{pollId}/close`: it closes at its `endsAt`); before a planned step, close any ended poll.

## Confirm
- `chronyc tracking`: synchronised, offset in milliseconds.
- No new `bids.clock_behind` lines.
- `make invariants`: no `bid_hash_chain` (times never decrease along a chain) and no `ledger_time_backwards`
  (a warning: the compliance pack buckets by ledger time).
