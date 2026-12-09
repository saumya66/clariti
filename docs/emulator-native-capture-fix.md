# Native emulator capture recovery

December 10, 2026. Desktop build 1.1.4, branch `codex/native-execution-engine`.

## Reproduction and evidence

The Android Emulator main window was discoverable by PID/window ID, but
`SCScreenshotManager.captureImage` returned ScreenCaptureKit error -3811 before
the first test action. Unlocking the Mac and restarting Clariti did not resolve
it. Therefore this investigation does not attribute the failure solely to locking.

Earlier capture experiments also produced a skewed Stage Manager thumbnail on
a largely transparent, full-size canvas. Such an image cannot be used as a
coordinate map for the original window.

A fresh, read-only WindowServer capture of the same emulator window returned a
complete, rectangular Myntra Home screen at 706 × 1626 pixels. The new production
provider returned its validated 555 × 1280 version with logical bounds
353 × 813, `capture_backend: window_server`. Cold helper startup, lookup, capture,
encoding and RPC response together took approximately 653 ms in that probe;
this is not a steady-state latency benchmark. The live screen's changing content
was visually inspected. No ADB, emulator guest API or external driver was added.

## Implementation

`native/computer-use/WindowCapture.swift` owns image acquisition and validation.
`WindowController` retains window/session selection, input ownership and logical
geometry. Both preview and production observations use the same capture provider.

- Visible windows normally use ScreenCaptureKit. An unavailable or invalid image
  falls back to the runtime-resolved SkyLight `SLSHWCaptureWindowList` API.
- Off-Desktop windows try the backing-store route first. Successful fallback
  choices are retained in a bounded PID/window-ID cache, avoiding a failing
  ScreenCaptureKit stream on every preview frame.
- The hardware call receives exactly one selected window ID. It does not capture
  a full display, crop another app's pixels, move a window, change Spaces or send
  input. The existing Screen Recording permission remains required.
- Both providers must return an image with the expected aspect ratio and at
  least 50% nontransparent sample coverage. This rejects empty frames and the
  observed thumbnail-on-transparent-canvas failure. Black app content remains
  valid. These checks do not identify every possible rendering defect.
- Images are normalized to the existing maximum 1280-pixel edge and two pixels
  per logical point. Claude still supplies screenshot coordinates; the existing
  agent translates them to logical window points. Input's geometry/identity
  checks remain unchanged.
- Frame metadata includes `capture_backend` for diagnosis, without exposing it
  as a new user-facing execution-mode choice.

`NativeExecutionEngine.open()` now verifies initial capture before iterating the
suite generator. Capture failure emits one execution error and releases input,
before creating cloud test results. It no longer runs through each test and
records three apparent product failures for one unavailable initial screenshot.
This change does not redesign later provider-error or interrupted-run persistence.

## Validation

- `npm run test:computer-use:native`: geometry mismatch, transparent/thumbnail
  rejection, valid black content, edge coverage and coordinate-preserving resize.
  Test binaries are created outside production resources and cleaned afterward.
- Backend: 55 tests pass, including preflight failure before suite creation,
  native cleanup, and the actual production endpoint clearing pause/abort state
  when preflight fails, plus existing production-harness transport checks.
- Three JSONL transport tests and the Electron preview smoke check pass.
- An existing Chrome Lumio window also captures successfully through the same
  production provider at 741 × 1280 using `window_server`; no browser activation
  or input was performed for that regression check.
- Native compilation and a real emulator capture through the production helper
  pass. The final app and its native/backend executables were installed at
  `/Applications/Clariti.app`; installed hashes match the final build artifacts.

## Real production suite validation

Used the existing **Myntra → Logged Out User Check** suite and emulator, with
the original agent, prompts and visual coordinate actions. No recovery guidance
was injected into either completed validation attempt.

1. Run `6b19b2947cc277556b2b7195`: actual Home screen was visible at startup.
   Clicking its top heart at logical coordinate `[288, 96]` opened the login
   prompt. TC-001 persisted Passed. Native navigation then reached a product
   and opened its image gallery. The agent repeatedly tried scrolling inside
   that gallery; hosted AI returned 502 at the next inference after step 12.
   The third case also failed initial inference. These were not capture errors.
   The local UI showed 1 pass / 2 failures, while cloud completion and the second
   result remained Running, reproducing the known interrupted-write problem.
   A pause request arrived after execution had already ended; no guidance was
   sent. The final app restart cleared that inactive session's control state.
2. Final-build retry `6b19b4d67efebe14ed0d51f6`: cloud independently confirms
   Completed, 3 Passed, 0 Failed at 20:10:00 UTC on December 9 (December 10 in
   India). Capture remained stable and native clicks operated login dialogs,
   product controls, size selection and the shopping bag.
   - **TC-001 qualification:** its saved reasoning explicitly identifies the PDP,
     then clicks the top wishlist icon there. Its Passed verdict therefore does
     not establish the Home precondition. Do not use this retry as independent
     Home coverage; the first run above supplies that evidence.
   - **TC-003:** dismissed login overlays, clicked the PDP's bottom wishlist
     control at `[93, 597]`, and observed login gating. Result
     `6b19b5047efebe14ed0d51fd` persisted Passed.
   - **TC-006:** added a size-selected item to the session cart, observed its
     badge increase from two to three, opened the bag, and clicked Place Order.
     The UI displayed **Login to place your order**; this final screen was also
     independently captured and visually inspected through the repaired provider.
     Result `6b19b52a7efebe14ed0d5203` persisted Passed. No login data was entered
     and no order was placed.

Consequently, all three login gates have evidence across the two runs, but this
is not a claim of one fully audited autonomous 3/3 run. The retry's Home verdict
and the first attempt's gallery-scroll loop are model/harness accuracy findings:
enforce screen preconditions explicitly and distinguish unchanged observations
from successful application outcomes in follow-up work. Capture repair does not
silently change the existing test prompts to conceal these findings.

Local recording remained Unavailable on the off-Desktop window. Native screenshots
and preview are repaired; migrating the separate video recorder remains open.

## Boundaries

SkyLight is private macOS API, as is the existing background input route. Its
availability/signature may change; ScreenCaptureKit remains an alternative and
both routes fail explicitly if no usable image exists. Minimized windows, lock
screens, secure content and every Stage Manager configuration are not qualified
by this one emulator capture. The fix does not disable Stage Manager or change
macOS security settings. Recording still has its separate desktopCapturer source
discovery limitation described in `lumio-native-execution-investigation.md`.
