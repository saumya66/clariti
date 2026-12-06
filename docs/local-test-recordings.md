# Local test recordings

Clariti records the selected application window for each executed test. Video and
recording metadata are local only: no cloud schema, upload, bucket, or remote media
URL is used. Existing cloud test results remain unchanged.

## Design

- Electron owns a dedicated hidden capture renderer using `desktopCapturer` and
  `MediaRecorder`. Capture is tied to the OS window ID, never a title guess or a
  full-screen fallback. Windows window listing now returns the native HWND.
- The renderer writes WebM chunks through a narrow preload bridge. The main process
  saves them incrementally under `app.getPath('userData')/recordings`, separated by
  a hash of the local account ID. There is no audio capture.
- The Python execution stream calls an ephemeral, token-protected loopback server.
  It waits for capture readiness before advancing past `test_start`. Only timing
  and step numbers are added to the local video index, not agent thoughts or typed
  values. No recording payload is sent through cloud client functions.
- Each video is indexed by run ID and test ID so the same desktop can reopen it
  from Past Runs after restarting. Results verified incidentally during another
  test reference that source test's recording.
- Settings includes a Local recordings library that reads only local files, so
  playback after restarting does not require cloud run history to be available.
- The result-page player starts collapsed. Its header shows live recording state
  with a blinking red dot (static with reduced-motion preferences). Activity Watch
  links expand the player and seek to the action; collapsing pauses playback.
  Portrait video keeps its aspect ratio inside a bounded-height player.
- Execution content uses normal vertical flow within the page's scroll area.
  Expanding a recording pushes the activity log down without shrinking it. Each
  selected test/run remounts the player closed. The native regression fixture
  mounts the real execution route with cached test data and verifies unchanged
  log height, downward displacement, and closed state after switching tests.
- The permission notice lives inside the app content inset, so it follows the
  sidebar's expanded/collapsed width instead of running underneath the fixed rail.
- A read-only custom protocol serves local video with byte ranges. Finalization
  adds duration to Chromium's streaming WebM using a bounded header buffer and a
  streaming file copy, enabling normal playback and seeking without loading the
  whole recording into memory.
- Test outcome and recording availability are independent. Recording errors do not
  turn a passed product assertion into a failed test.

## Interruption and limits

Electron requests Screen Recording consent when the app opens, using the existing
native permission module. This is independent of the Python sidecar's startup
request for screenshots/input. A passive status check never triggers a prompt.
If access remains missing, the app displays a permission banner with an explicit
request/settings button. After enabling Clariti in System Settings, fully quit
and reopen the app, then rerun the test. Past unavailable recordings cannot be
reconstructed. macOS decides whether to show a fresh prompt or require Settings.

Normal completion closes the recording before emitting `test_complete`. Aborts,
stream disconnects, exceptions, and app shutdown attempt to save partial video.
A heartbeat watchdog stops capture after 35 seconds without the execution process.
Startup marks recording metadata left by a hard crash as partial/unavailable.
Hard-crash video recovery is best effort; a missing final WebM chunk may prevent
playback. The UI reports playback errors and offers the saved file for export.

Each recording is capped at 250 MB or 30 minutes. Exceeding a cap stops capture and
labels the saved evidence partial; it does not silently claim full coverage. There
is no automatic deletion. Users can download or permanently delete individual
recordings in the result page. Deletion retains the existing test result.

The entire selected window is captured, including visible input and waiting for
operator guidance. Automatic redaction is not implemented. A selected-window
capture may omit separate OS dialogs; minimized/closed-window behavior depends on
the OS capture stream. There is no fallback to recording the entire desktop.

## Verification

From the repository root:

```sh
PYTHONPATH=backend backend/.venv/bin/python -m unittest discover -s backend/tests
```

From `frontend`:

```sh
npx tsc --noEmit
npm run test:recordings
npx vite build
npm run test:recordings:native
```

The native smoke requires Screen Recording permission for the Electron executable
and built preload files. It records only its own fixture window, uses an isolated
temporary application-data directory, and makes no AI or cloud requests. It checks
real capture, move/resize, video decoding and seeking, markers, account separation,
unavailable sources, partial finalization, and deletion. Its temporary artifact path
is printed for inspection.

To verify persistence in a fresh Electron process, use the printed smoke directory:

```sh
node_modules/.bin/electron dist-electron/recordings.smoke.cjs --replay-dir=/absolute/path/to/clariti-recording-smoke-directory
```

Validated on macOS during implementation: 29 backend tests, two WebM tests, native
capture with move/resize, playback and seeking, partial/unavailable evidence,
local account separation, the React player and offline library, deletion, and
playback in a fresh Electron process. No real Quickmart suite or Windows capture
run was performed as part of these checks.

To package the feature, run `npm run build` from `frontend`. Verify permission and
real emulator gestures in that installed build; development Electron permission
does not establish that the packaged application's permission is granted.
