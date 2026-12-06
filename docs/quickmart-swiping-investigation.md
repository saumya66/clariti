# Quickmart swiping failure investigation

Investigated 2026-11-28 using MongoDB, the packaged app's local backend log,
and current inference/client source. No code or database changes were made.

## Scope and timeline

Project: Quickmart. Feature: `swiping_and_clicking`
(`6b09d89e5f79aa3973c421ff`). Target: Android emulator.

Times below are Asia/Kolkata (UTC+05:30), derived from saved UTC timestamps.

- Run `6b09da5f5f79aa3973c4220b`: started Nov 28 at 01:00:39, completed
  01:03:38; recorded 8 passes. Five results were incidental verifications, not
  independently executed cases. These are the recorded verdicts, not a fresh
  verification of their correctness.
- Run `6b09db665f79aa3973c42229`: started Nov 28 at 01:05:02. First swipe
  test passed and pagination was incidentally verified. The next right-swipe
  test executed several actions before hosted inference returned 502.
- The last successful usage ledger entry is at 01:06:21. The account's
  `ai_request_started_at` is 01:06:26 (`2026-11-27T19:36:26.700Z`). At inspection,
  `ai_request_active` remains true with that timestamp. The triggering request
  has no successful ledger entry in the investigated interval.
- Following the first 502, the local log reports JSON parsing failures for
  cloud result writes/creation, then initial inference 502s for subsequent cases.
  Feature/project learning also failed with 502.
- A later attempt in the local log could not create a cloud run or load feature
  context. It failed all eight cases at initial inference: five with the
  account-request conflict and three with 502. No corresponding run was saved.
- At inspection, the cloud root health endpoint returned HTTP 200. This does
  not establish that all authenticated/database/inference operations are healthy.

## Findings

1. **Cloud availability degraded across multiple endpoints.** Inference 502s
   coincided with non-JSON responses on ordinary cloud operations. The gateway's
   generic `Hosted AI request failed (502)` means no usable JSON `detail` was
   extracted. That differs from the cloud service's normal structured mapping
   of Anthropic API errors. A hosting/proxy/service interruption is the leading
   explanation; this does not prove a crash, restart, OOM, or Anthropic outage.
   Cloud host logs at the failing request time are needed to identify the trigger.
2. **The account request lease was not cleared.** The cloud service permits one
   in-flight inference per account, and rejects others with 409. It normally
   releases this flag in `finally`; interruption, an unfinished request, or a
   failed database release can leave it set. The observed old timestamp confirms
   uncleared state, not which of those causes occurred. Leases older than the
   configured duration can be reacquired; a true flag alone does not mean the
   account is permanently blocked. The source default is 300 seconds; deployed
   configuration has not been verified.
3. **Infrastructure failures cascade through the suite.** The executor treats
   initial inference errors as failed tests and immediately tries later tests.
   There is no bounded busy-wait/recovery for 409 in the gateway. A single cloud
   interruption therefore makes many tests appear to fail without evaluating
   their product behavior.
4. **Saved history becomes misleading/incomplete during the interruption.**
   The second run remains `running` with zero aggregate counts. MongoDB contains
   two passes and one running result; later failures are only in the local log
   because writes failed. A later attempt has no saved run at all.
5. **An additional emulator activation error is visible.** AppleScript could
   not activate `qemu-system-aarch64`, but screenshots were still captured. This
   does not explain HTTP 502 or an account lease conflict; investigate window
   activation separately before concluding it affected input delivery.

## Recommended investigation and fix order

1. Inspect hosting logs around Nov 27 19:36:26 UTC and subsequent failures for
   worker exits/restarts, request timeouts, upstream errors, and database errors.
   Determine why cloud CRUD and inference failed together.
2. Make leases ownership-aware: a unique request token, release conditional on
   that token, and expiry aligned with bounded request duration. Current release
   is unconditional by user ID, so a late old request could release a newer
   request's lease after expiry/reacquisition. That race is a code risk, not
   demonstrated as the cause of this run.
3. Handle busy/service-unavailable responses as suite infrastructure state with
   bounded recovery and clear messaging, rather than continuing to fail every
   product test. Avoid blind retries of unknown-outcome inference requests.
4. Preserve HTTP status, request correlation and an explicit stop reason, plus
   reconcile unfinished runs/results after failed writes or process interruption.

No production lease was reset and no automated replay or paid inference was
performed during this investigation.

## Cursor stayed outside emulator — 2026-11-28

User observed that swiping tests did not move the cursor, while another test did.
Latest inspected swipe run: `6b0abdaea59e689e5dc17d19`, started 11:40:30 UTC.
TC-001 stores one `left_click_drag` marked successful with no execution coordinates.
Its conclusion claims carousel movement from 3/9 to 5/9. Pagination TC-005 was
also marked passed incidentally. The run was subsequently aborted during TC-002.

Source defect: `execute_claude_action` only executes a drag if both
`start_coordinate` and `end_coordinate` exist, otherwise silently returning `{}`.
The parser reads `end_coordinate`, whereas the documented computer drag input
uses `coordinate` for the destination. The caller marks any non-raising return as
successful, including this empty no-op. A read-only reproduction executed the
actual handler function extracted with AST using a mocked mouse and an action
with start + coordinate but no end_coordinate: it returned `{}` and made zero
mouse calls. No physical mouse action was performed in this diagnostic.

The database does not preserve raw tool input or both drag endpoints, so the exact
payload for this run cannot be proven. The missing execution coordinates and
user observation are consistent with the reproduced bug. Automatic banner motion
is a plausible source of the observed visual change; screenshots alone here do
not prove causality. Earlier swipe passes should not be treated as validated
gesture behavior until replayed with verified action execution.

Fix direction: map the documented destination correctly, reject missing/invalid
drag inputs explicitly, release the button reliably on exceptions, persist drag
endpoints and execution outcome, and require causal evidence for gesture verdicts
on auto-advancing carousels. No implementation change made for this diagnostic.

### Drag fix implemented

The executor now uses `coordinate` as the destination, retaining `end_coordinate`
as a fallback for older internal actions. Both endpoints must be valid and inside
the target window; otherwise execution raises an error rather than returning a
successful no-op. The mouse button is released in a finally block if movement
fails. Successful suite drag steps persist their global start and end coordinates.

Four regression tests cover horizontal movement and press/release order, vertical
movement, invalid endpoints, and release on movement failure. All 21 backend tests,
Python compilation and whitespace checks passed. Tests mock physical mouse input;
the DMG must be rebuilt and the emulator test replayed to verify actual behavior.
Automatic carousel motion can still complicate verdicts; successful event delivery
alone does not establish that a banner transition was caused by the gesture.

### Adaptive gestures — 2026-11-30

Added a custom `swipe` tool with screenshot-space endpoints and a duration of
0.15–1.5 seconds. The tool maps to the existing drag executor. Built-in drags
keep the 0.4-second default. Duration is validated before input and persisted
with successful drag steps. Release occurs immediately after movement (the
previous post-movement hold could weaken flick velocity), followed by 0.35 seconds
for settling before observation.

Both suite and default prompts instruct the agent to begin with a substantial
stroke inside the target, inspect the result after each gesture, retry a longer
stroke after snap-back, then a faster 0.2-second flick. They limit attempts for
one transition to three and explain boundaries and autoplay ambiguity. This is
agent guidance rather than a hard-coded visual snap-back detector or enforced
per-target attempt counter; the suite's overall turn limit still applies.

All 24 backend tests passed. Added coverage verifies custom-tool parsing and
coordinate scaling, requested speed reaching mouse execution, and rejection of
invalid duration or zero-length strokes. Live emulator behavior and actual
recovery decisions still need verification in a rebuilt app.
