# Myntra Logged Out User Check: December 5 failure

## Confirmed cause

Render killed the cloud instance after it exceeded its **512 MB memory limit**.
The Render Events page reports `Ran out of memory (used over 512MB) while running
your code` for instance `l6cm9` at December 5, 2026, 2:41 PM IST. The application
log records the instance restart at 2:41:59 PM, with startup completed at 2:42:20 PM.
The Events page records recovery at 2:42 PM and another memory failure on December 3.

Source: https://dashboard.render.com/web/srv-d8cv413tqb8s739b9190/events
and the service's Application logs. These were inspected read-only through the
existing browser session. No hosting, billing, deployment, or database state changed.

## Matching execution evidence

- Project: Myntra; feature `6b13d02998117079a1415569`, `Logged Out User Check `.
- Run: `6b13d47f98117079a141557b`, started 2:38:15 PM IST.
- First case (`6b13d20698117079a141556d`) was saved as passed.
- Second case (`6b13d20698117079a141556e`) reached step 18. Its last successful
  inference response was recorded at 2:41:50.727 PM IST; the last saved action is
  timestamped 2:41:51.530 PM. The account request lease was acquired again at
  2:41:57.438 PM. The instance then restarted at 2:41:59 PM.
- The desktop received `Hosted AI request failed (502)` during this request.
  This is the gateway client's fallback when it cannot extract a JSON `detail`.
  It does not establish an Anthropic-originated error.
- Ordinary test-result writes then failed JSON parsing. The second test stayed
  `running` in the cloud; the third test result was not created there, though the
  desktop displayed its failed initial inference. Context learning also failed.
- The cloud run remains `running`. The account's `ai_request_active` flag remains
  true with the pre-crash timestamp. The existing lease timeout allows stale-lease
  recovery on a later request; this flag alone does not mean permanent lockout.
- Local recording for case two spans 2:39:08.990–2:41:58.867 PM IST, with 17 action
  markers. Case three's recording lasts 3.5 seconds and has no action markers.

The sequence confirms a cloud out-of-memory restart, followed by cascading
inference/persistence errors. It does not show a failed Myntra product assertion.

## What is not yet established

The specific allocation responsible for exceeding 512 MB has not been profiled.
The computer-use client retains the full conversation, including screenshot data,
and sends it again on each turn. The gateway serializes that payload; the cloud
parses it and constructs an SDK request. Growing screenshot history and concurrent
requests are code-backed memory-pressure leads, not measured allocation findings.

Next infrastructure work should measure baseline and per-request peak memory,
payload size, screenshot count, and concurrent requests; then bound payload/image
history and memory concurrency. Increasing instance memory can provide headroom
but does not itself establish or fix an allocation leak. Interrupted runs also
need explicit infrastructure-error status and persistence recovery. Those changes
were not part of this diagnosis/UI fix.

## Separate executor findings

The same run reports unsupported `Page_Down` and `swipe` actions before falling
back to other actions. These are separate compatibility issues. They did not
produce the hosted HTTP 502 and were not changed during this investigation.
