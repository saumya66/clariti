# Background computer use POC

The Computer Use sidebar tab is an independent playground for evaluating native macOS background control before migrating Clariti's test-suite executor. Select an app window, enter a task, and let Claude observe and operate that app. Follow-up messages reuse the conversation. Projects and test cases are not required.

The POC uses Clariti's existing Claude configuration: the signed-in user's hosted inference gateway, or the backend's existing `ANTHROPIC_API_KEY` for local development. It has no Cua, Codex, browser-extension, or external computer-use driver dependency.

## Run locally

Requirements: macOS 14 or newer, Xcode command-line tools with Swift, Node dependencies, and the backend Python environment. The helper builds for the host architecture. Intel and Apple Silicon use the same source; validate the private input path on each intended macOS release.

From `backend`:

```sh
.venv/bin/python main.py
```

From `frontend`:

```sh
npm run electron:dev
```

If the installed app is already using port 8000, run the POC separately:

```sh
# backend
HOST=127.0.0.1 PORT=8107 CLARITI_SKIP_STARTUP_PERMISSIONS=1 .venv/bin/python main.py
# frontend
CLARITI_BACKEND_URL=http://127.0.0.1:8107 CLARITI_DEV_PATH=/app/computer-use npm run electron:dev
```

The optional backend flag suppresses the legacy executor's startup permission prompt; the Computer Use tab still checks and requests its own permissions. Development uses a separate `clariti-desktop-dev` profile so it can run alongside the installed app; sign in there using the same Clariti account. `CLARITI_DEV_DATA_DIR` can override that profile. The Vite plugin starts Electron once. Set `CLARITI_OPEN_DEVTOOLS=1` to open developer tools automatically. macOS may identify the development host as **Electron** in permission settings.

For permission diagnostics, `CLARITI_COMPUTER_USE_DEBUG=1` logs only the helper's permission/availability booleans at launch, without bridge tokens or Claude credentials.

`build:native` compiles the helper into ignored `frontend/native-dist`. Packaged builds include it under `Resources/native`; runtime never depends on the earlier research files in `/tmp` or the separate research app.

Open **Computer Use** in the sidebar. Allow Accessibility and Screen Recording for the app that launches the helper. Click **Check again**, select a window, enter an instruction, and click **Run**. Screen Recording changes can require fully reopening Clariti. Use the existing Clariti sign-in when hosted AI is required; the POC does not add an API-key entry screen.

The preview remains available in the tab and can float above other apps. The blue pointer represents the native command coordinates, independently of the physical cursor. Pause takes effect after the current action. Stop cancels native input immediately; an already submitted Claude request can finish in the background but cannot dispatch further actions. Start a new session after Stop or an execution error.

## Package a local build

From `frontend`, build the native helper, frozen Python backend, frontend, app bundle and Apple Silicon DMG together:

```sh
npm run build -- --mac dmg --arm64 -c.directories.output=release/background-computer-use-poc
```

Outputs:

- `frontend/release/background-computer-use-poc/mac-arm64/Clariti.app`
- `frontend/release/background-computer-use-poc/Clariti-1.0.2-arm64.dmg`

Quit the existing Clariti instance before opening this app, then choose **Computer Use** in the sidebar. Packaged Clariti uses its existing account/storage profile; development uses the separate profile described above. macOS permissions must apply to the packaged app, independently of development Electron. This local package is not Developer ID signed or notarized.

The packaged backend can take around 40 seconds to initialize its extracted native libraries on a fresh launch. The desktop waits up to 90 seconds for that backend's startup signal before reporting a timeout.

Packaging verification checks that the app contains the native arm64 executable, POC frontend/preloads and all `computer_use` Python modules. The bundled backend is started in an isolated temporary data directory and checked for the three POC routes. This verifies packaging and startup; live app control still requires the packaged app's macOS grants.

## Layers and reuse

| Layer | Location | Responsibility |
| --- | --- | --- |
| Native protocol | `native/computer-use/Server.swift` | Concurrent JSONL requests, one active input action, cancellation and input release |
| Window controller | `native/computer-use/Support.swift` | Exact process/window identity, app-owned window transitions, screenshots, scoped AX field lookup |
| Input controller | `native/computer-use/InputController.swift` | Process-directed keyboard and mouse events, gestures, text replacement |
| Electron host | `frontend/electron/native-rpc.ts`, `computer-use.ts` | Native process lifecycle, authenticated loopback bridge, permission ownership, floating preview |
| Native client | `backend/computer_use/native.py` | Validated bridge configuration and Claude-to-native action translation |
| Freeform agent | `backend/computer_use/agent.py` | Existing Claude transport/parser with a task-oriented prompt and no test-suite completion tool |
| Session runner | `backend/computer_use/sessions.py` | Observe/act/observe loop, controls, questions, follow-ups, activity, optional local recording |
| Playground | `frontend/src/routes/app/computer-use.tsx` | Window selection, chat, preview, controls, recordings and log export |

The native layer does not know about Claude, billing, test cases, or React. The session runner uses a small `call(method, **params)` transport contract. `SessionManager` accepts injectable native and agent factories for lifecycle tests. A later test-suite adapter can reuse this transport and action translator without adopting the playground UI or freeform prompt.

The existing suite executor remains on its current input architecture. The shared recording service gained explicit `start` and `mark` methods; its SSE wrapper uses those same methods.

## Native protocol

Requests and responses are newline-delimited JSON on stdin/stdout. Stdout is reserved for protocol messages. Requests have `id`, `method`, and `params`; responses have the same `id`, `ok`, and either `result` or `error: {code, message}`.

| Method | Purpose |
| --- | --- |
| `status` | OS permission state and private input availability |
| `request_permissions` | Request `accessibility` or `screen_recording` through the permission-owning app |
| `windows` | List selectable app windows with process IDs and window IDs |
| `select` | Bind a `session_id` to an exact `(pid, window_id)` |
| `preview_window` | Capture an explicitly chosen window without changing an active session's selection |
| `observe` | Capture the current app-owned window and return PNG, dimensions, window metadata and agent cursor |
| `perform` | Execute one canonical action against an expected window ID |
| `cancel` | Cancel the current session's action and release held buttons/keys |

Coordinates are window-local logical points, including window chrome. Captures can have a higher pixel resolution. The Claude adapter maps model-image coordinates back into logical window coordinates using the current capture dimensions. Both previews map the pointer using the window's logical bounds.

Every action resolves the selected process and validates its expected window identity. If the app opens a different dialog, old coordinates are refused until a fresh observation reaches Claude. The scope is the selected process and its own windows; dialogs implemented by a separate system process are outside that automatic scope. A selected window is never recovered by a fuzzy title match.

`ScreenCaptureKit` captures the window surface independently of desktop occlusion. Input uses an independent Quartz event source with explicit flags. The pointer path uses private SkyLight process-directed delivery, window-local event metadata, and target-only AppKit activation. Chromium's first-mouse state is primed outside content before the real click. There is no global HID posting, physical cursor warping, foreground activation, or fallback to PyAutoGUI in this path.

Keyboard events are process-directed, with the target app's keyboard window checked before sending them. If that window cannot be confirmed, the helper asks for a field click rather than risking input in another document. Text uses Unicode events. Shortcut codes currently use a US virtual-key map; other keyboard layouts and IME behavior need validation.

## Session API

The local backend exposes:

```text
POST /computer-use/sessions
GET  /computer-use/sessions/{id}
POST /computer-use/sessions/{id}/control
```

Creation receives a window identity, instruction, native bridge configuration, optional recording bridge and owner ID, and a model-turn limit (default 60, maximum 200). Creation uses the existing Clariti authorization header for Claude. The response supplies a separate, random session control token. Subsequent controls use that token, not the Claude credential. Controls are `pause`, `resume`, `stop`, `message`, and `answer`.

Only one POC session can actively own input. A stopped session cannot restart; a completed session can receive a follow-up after input release and recording finalization. Runs continue when navigating away from the playground. Preview polling is independent of the agent's model cadence. Capture stops when the run ends; the UI then displays the last observed frame. At most 20 sessions are retained in memory; older finished sessions are evicted as new ones begin.

The native HTTP bridge binds only to `127.0.0.1`, requires a random bearer token, and accepts an allowlisted protocol. Python rejects remote, credential-bearing, or path-bearing bridge URLs. Electron exposes bridge setup and permission/window queries only to its own renderer. The floating view receives captures and session state, never the Claude credential. Its controls work through the local session token.

## Action coverage

These routes are implemented for parity experiments. Implementation is distinct from verified behavior in a particular application.

| Action | Implementation | Validation needed beyond the research fixtures |
| --- | --- | --- |
| Left click / tap-style pointer input | Targeted down/up with first-mouse priming | Simulator touch translation, app-specific hit testing |
| Right/middle/double/triple click | Button type and click count | Context menus, text selection, browser-specific behavior |
| Pointer movement / hover | Targeted mouse move | Hover-triggered menus and tooltips |
| Unicode typing | Process-directed Unicode key events | IME, long/composed graphemes, app-specific editors |
| Whole-field replacement | Scoped writable AX value, then click/select-all/delete/type fallback | Custom controls and rich text |
| Keys, shortcuts, key holds | Explicit key codes, modifier flags and bounded duration | Layouts, app shortcuts and focus transitions |
| Four-direction scrolling | Two-axis pixel scroll events | Nested containers, momentum and app-specific gestures |
| Swipes / drags | Interpolated 2D endpoints, 0.15–1.5 second duration | All directions, flicks, carousels, Simulator and drop targets |
| Wait and screenshots | Bounded wait and exact-window capture | Window resize, minimization and Spaces |

The initial independent research fixtures proved native and Chromium clicks, Unicode text, a horizontal drag and vertical scroll while preserving observed foreground/keyboard focus. The visible research demo also proved a nonactivating preview. These results do not establish that every route above works in every app. Real multi-touch, pinch, rotation, pressure, physical-device touch injection, and background behavior in every graphics/game toolkit are not claimed by this POC.

Private macOS APIs can change. Missing symbols, unsupported actions and unconfirmed window focus produce explicit errors. An accepted input event is not a successful test assertion: Claude must inspect the updated screenshot, and parity testing must verify application-owned outcomes.

Android Emulator capture investigation: the live Qt/qemu main window reproduced ScreenCaptureKit error `-3811` while macOS reported `isOnScreen=false`. Subsequent captures returned a tilted side-preview surface (42 × 144 logical points), while WindowServer's untransformed bounds remained 353 × 813. Alternate capture dimensions, BGRA output, display-filtered capture, and private hardware snapshots did not establish a usable full-window capture in that state. A successful thumbnail capture does not validate Android input. Stage Manager/window-transform handling remains unresolved; do not interpret this error as proof that the user minimized the emulator or that Accessibility is missing.

## Evidence and data lifetime

Conversation, activity, control tokens and the latest frame are held in backend memory for this app session. They are not written into Clariti projects or test runs. Instructions and screenshots still go through the existing Claude inference route.

**Record this experiment locally** is enabled by default and can be disabled before starting. Recordings reuse Clariti's existing local-only recording bridge and library. A followed window starts a new video segment; replay lists the segments in order. Video startup failure is visible but does not pretend the task failed. Export log omits screenshot data; separately export videos from Local recordings. Operator-requested answers are omitted from activity and redacted from displayed agent text. The model retains the values in its in-memory conversation to complete the task.

Do not run the legacy executor and this POC against the same app concurrently. Cross-process system dialogs, off-Space behavior, minimized windows and toolkit-specific event rejection need separate qualification before the main executor is migrated.

## Verification

```sh
# frontend
npm run build:native
npx vite build
npx tsc --noEmit
npm run test:computer-use
npm run test:computer-use:ui

# backend
.venv/bin/python -m unittest discover -s tests
```

Lifecycle tests use fake inference/native transports to prove cancellation, pause boundaries, exclusive input ownership, follow-ups, recording boundaries, tool/schema separation, token checks and answer redaction without spending hosted AI credits. The Node transport tests cover reply correlation, process exit and input cleanup. The Electron UI smoke test uses the real renderer/preloads/bridge and floating window with fake native and inference effects; it never acts on user apps. Run `vite build` before that smoke test. Acceptance on the user's target apps requires real Claude-directed tasks, direct application-state checks, and recordings; do not mark Simulator or an untested gesture as supported merely because a mouse event was posted.
