# Lumio native execution and macOS Spaces investigation

Date: December 9, 2026. Branch: `codex/native-execution-engine`.

## Scope and method

Investigated the production **Lumio → Wrong Coupon Code Fails → TC-001**
workflow, historical cloud results, the local backend log, the signed-in Render
service event, and the regular desktop window picker. Live execution uses the
existing visual Claude harness and the native transport. Independent, read-only
browser observations check the URL, scroll position and coupon field value;
they do not drive Clariti's test or substitute DOM actions for native input.
No purchase or payment was submitted. Credentials were not added to this document.

## Preview and window picker

The floating preview was an always-on-top ordinary window. Always-on-top does
not by itself make a window belong to every macOS Space. It is now a
nonactivating macOS panel, visible on all workspaces including full-screen
workspaces. Existing `showInactive`, nonfocusable input policy and local
pause/resume/stop controls remain in place. The Electron smoke check verifies
all-workspace visibility and nonfocusability. A physical switch between Spaces
has not yet been independently verified in this investigation.

The normal suite picker still called the legacy backend `/windows` route,
whose macOS implementation uses `kCGWindowListOptionOnScreenOnly`. The native
helper already requests ScreenCaptureKit shareable content with
`onScreenWindowsOnly: false`. The macOS Electron picker now uses that helper.
The installed build's regular Run All Tests modal listed Lumio, Render,
the Android emulator, Terminal and other windows absent from the old picker.
Lumio was selected and executed from that list. This does not promise capture
of minimized, protected, or non-shareable windows; size/system-window filters
still apply.

## Historical runs

Read the five most recent saved runs before starting this investigation:

| Run | Saved state | Evidence |
| --- | --- | --- |
| `6b198b1b66fb2433da83daf3` | Running | 21 saved actions; local execution ended in hosted AI 502. |
| `6b198b0266fb2433da83daf0` | Running | No saved steps; partial local recording. |
| `6b198a1566fb2433da83dad8` | Failed | 15 actions; conclusion mentions unexpected uTorrent page and returning to Lumio. |
| `6b119aff749ce464ce043d8a` | Running | Two saved actions, dating from December 3. |
| `6ae8e4628f2fd75144b68686` | Passed | November 2 legacy execution; 25 actions; invalid coupon popup and unchanged order total reported. |

The latest 502 matches Render's **December 9, 17:12:36 UTC** event for instance
`l6cm9`: the instance exceeded its **512 MB** memory limit. The preceding local
action was at approximately 17:12:24 UTC. This is a confirmed infrastructure
failure, not evidence that Lumio rejected the coupon incorrectly. Event:
<https://dashboard.render.com/web/srv-d8cv413tqb8s739b9190/metrics?event=2026-12-09T17%3A12%3A36.370949Z>.

The allocation responsible for the memory spike has not been profiled. Sending
every historical base64 screenshot and serializing the full request at multiple
gateway layers is a code-backed risk, not a measured allocation diagnosis.

## Fresh production reproduction

Run `6b19920e7cc277556b2b7166`, result `6b1992117cc277556b2b7167`:

- Native scroll changed real page `scrollY` in 200-point increments.
- Clicking Televisions navigated to `/tv`.
- Clicking View navigated to `/vision7-ii-43inch-2026`.
- The coupon input received focus, but `type` and repeated `set_text_field`
  calls left its actual browser value empty. The visual blue focus border was
  also present. This reproduces a transport/input problem independently of
  Claude's visual interpretation.
- Stopped after 24 actions through Abort Run; the live UI marked it aborted /
  skipped. This diagnostic run did not verify the invalid-coupon assertion.

Small scrolls consumed many inference turns before reaching the coupon field.
The transport currently maps `scroll_amount` to `amount * 40` pixel events;
the old engine emits `amount * 3` line units. They are different semantics.
The model, prompts and batching policy were not changed in this investigation.

## Keyboard correction and passing retest

Keyboard events previously used public `CGEvent.postToPid`, unlike the exact
window-bound private route used for mouse events. The candidate correction
routes keys, Unicode text and key cleanup through the same PID/window binding,
retains the focused-window guard, and does not move the physical pointer.
Whole-field AX writes now require a text-control role and matching read-back
value before returning success; otherwise the existing keyboard replacement
path is used.

The installed 1.1.2 build passed the unchanged production test in run
`6b1994087cc277556b2b7180`, result `6b19940c7cc277556b2b7181`:
8 actions, actual coupon value `INVALID123`, invalid-code popup, no coupon
discount in the order summary. Cloud independently persisted **Completed,
1 passed, 0 failed**, completed at 17:48:09 UTC. This retest started at the
already visible coupon section; it is not an eight-action homepage-to-checkout
benchmark. The earlier reproduction separately verified native browsing.

Final package 1.1.3 includes the same native helper plus the startup fix and
Clariti preview label. Native compilation, TypeScript, Vite packaging,
53 backend tests, 3 transport tests and the Electron preview smoke check pass.

## Other findings and proposed remediation

1. **Run persistence:** `_request` swallows transport/JSON errors; completion
   callers do not check a failed write. Step appends are fire-and-forget.
   A cloud restart can lose completion and leave Running forever. Additionally,
   the fresh diagnostic abort was shown as aborted/skipped locally but remained
   Running in the cloud even while the later successful run persisted normally.
   Abort paths need terminal persistence too; this is not solely an outage issue.
   Use a durable
   local result outbox, ordered/idempotent step writes and acknowledged terminal
   updates. Reconcile stale runs as interrupted, preserving the diagnostic reason.
2. **Failure classification:** provider/capture/transport failure currently
   falls through to an ordinary Failed result. Add a distinct execution-error
   reason/status so product defects and infrastructure failures are separable.
3. **Cloud capacity:** profile request-stage RSS and concurrent inference, limit
   request size/concurrency, and right-size the service. Bound screenshots in
   interactive inference requests while preserving full local evidence and
   explicit evidence access for incidental verification. Do not silently remove
   evidence from an assessment that claims to inspect the entire run. No paid
   infrastructure setting was changed here.
4. **Action outcomes:** dispatch success means sent, not UI acknowledgment.
   Retain model/local coordinates and frame geometry in diagnostics, verify
   whole-field writes, and feed sustained unchanged observations back as a
   transport/no-progress condition rather than repeating successful-looking clicks.
5. **Scroll calibration:** define one transport-independent unit matching the
   existing agent tool, validate real deltas in vertical, horizontal and nested
   scroll views, and preserve smaller amounts for precise scrolling. Avoid
   increasing distances blindly or altering test prompts to hide a transport mismatch.
6. **Startup:** Electron only watched stdout for readiness, while Uvicorn logs
   readiness on stderr. The app waited for its 120-second timeout even when the
   backend was ready. The listener now watches both streams with a bounded
   rolling buffer so split lines are recognized. The final packaged app opened
   successfully; precise cold-start timing has not been benchmarked.
7. **Recording across Spaces:** both fresh runs report recording Unavailable,
   with local metadata error `The selected window is not available for recording.`
   `recordings.ts` still looks up the ID through Electron `desktopCapturer`,
   independently of the native capture used successfully for execution/preview.
   Move recording capture to the same native window identity and capture source
   (a native SCStream writer or explicit recording of native frames). Keep the
   current recording availability warning until that path is validated; a
   successful execution screenshot does not imply a video exists.
8. **History timestamps:** observed recent runs labelled about five hours old in
   the Indian desktop timezone. Cloud run timestamps arrive without a timezone
   suffix, and the suite's `relativeTime` passes them directly to `new Date`.
   Normalize UTC at the API boundary (prefer timezone-aware JSON timestamps)
   before formatting. Run ordering itself is newest-first by `created_at`.

These remain app-independent transport changes. Passing one Chromium coupon
test will not qualify Android carousel taps, multi-touch or all macOS toolkits.
