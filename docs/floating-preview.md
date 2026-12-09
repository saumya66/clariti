# Floating preview — Clariti 1.1.5

The floating preview now presents the captured app edge to edge, with rounded
corners and a transparent native window. It has no reserved title bar, footer or
black gutters. White glass controls use Clariti's slate and violet palette.

Hover to reveal the app name, Hide, task status, Fit, Pause/Resume and Stop. Drag
the header to move the panel; resize its edge to change its size. Fit restores a
readable size for the current image. Paused, input-needed and error states keep
their controls visible. Completed/stopped tasks hide Pause and Stop. Hide only
closes the mirror; it does not stop the task.

The preview remains a nonactivating, always-on-top macOS panel on all Desktops and
full-screen Spaces. It has no parent window. Clicking its controls does not
activate the tested app. This preserves the cross-Desktop behavior the user
verified in 1.1.4. The preview is a display mirror: its image does not accept input
for the target application.

## Implementation

- `frontend/electron/preview-layout.ts`: pure geometry calculation for captured
  image dimensions, display work area and existing preview bounds. Initial/Fit
  size is capped at 560 points wide and 640 points high. Subsequent orientation
  changes preserve approximate area and the nearest edges, constrained to the
  display. Ordinary frame updates preserve the user's size.
- `frontend/electron/computer-use.ts`: creates the transparent panel, applies
  native aspect constraints, responds to display metrics and frame aspect changes,
  and handles Fit locally. Each panel owns its polling timer and cleanup. A late
  response from a replaced panel cannot change the new preview or stop its timer.
- `frontend/electron/computer-use-preview.ts`: self-contained renderer with the
  same isolated preload bridge. Controls overlay the image instead of affecting
  its layout. The cursor uses logical captured-window coordinates, including
  Retina and portrait images. Android emulator process names get a readable label.
- `frontend/src/routes/app/computer-use.tsx`: removes the POC badge and terminology
  from the Computer Use screen.

Suite/playground callers, authentication, 500 ms polling, native dispatch,
capture, harness and prompts keep their existing contracts. Source-image content
is preserved; black pixels captured inside an app are not cropped. Small integer
rounding differences can leave a subpixel image-fit gap. Very narrow or short
windows simplify the overlay to retain usable controls.

## Verification

December 10, 2026:

- `npx tsc --noEmit` and `npx vite build` pass.
- `npm run test:computer-use`: eight tests pass (three transport, five geometry).
  Geometry covers portrait, landscape, square, ultrawide and very tall frames,
  manual size preservation, Fit, orientation changes, negative monitor origins,
  small displays, disconnected-display bounds and invalid dimensions.
- `npm run test:computer-use:ui`: real Electron windows with synthetic app frames
  and an isolated local backend. Checks image coverage without scrollbars,
  cursor alignment, portrait/landscape/ultrawide/narrow layouts, Fit, hover and
  idle controls, Pause/Resume, Stop, Hide, all-workspace visibility and
  nonfocusability. Pointer events exercise controls through the actual preload
  and IPC. Reopening with an old snapshot in flight verifies replacement cleanup.
  Screenshots are captured for visual inspection. No AI inference or input to
  customer apps is required for these UI checks.

Build output: `frontend/release/borderless-preview/Clariti-1.1.5-arm64.dmg`.
The native helper and backend are reused byte for byte from verified 1.1.4;
this update changes the preview and its presentation, not test execution.
DMG checksum verification passed. `/Applications/Clariti.app` was updated to
1.1.5 and relaunched; the installed ASAR matches the final Electron bundles,
both helper hashes match 1.1.4, the local backend responds successfully, and
Accessibility/Screen Recording remain granted. Native app UI inspection timed
out, so visual/interaction evidence comes from the isolated Electron checks
above rather than a new customer test run. Preview screenshots are retained in
the build output directory. The previous installed app is backed up there as
`previous-Clariti-1.1.4.app`.

To reproduce with existing backend/native builds, from `frontend`:

```sh
npx tsc --noEmit
npm run test:computer-use
npx vite build
npm run test:computer-use:ui
npx electron-builder --mac dmg --arm64 -c.directories.output=release/borderless-preview
```

A clean checkout should run `npm run build:native` and `npm run build:backend`
before packaging. Existing emulator gesture, hosted-AI memory and off-Desktop
video recording limitations remain in `docs/emulator-native-capture-fix.md`.
