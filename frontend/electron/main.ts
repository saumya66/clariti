import { app, BrowserWindow, ipcMain, shell, systemPreferences } from 'electron';
import path from 'path';
import fs from 'fs';
import net from 'net';
import { spawn, ChildProcess } from 'child_process';
import { initializeRecordings } from './recordings';
import { requestScreenRecordingPermission } from './screen-permission';
import { initializeComputerUse } from './computer-use';

// ─── State ────────────────────────────────────────────────────────────────────

let mainWindow: BrowserWindow | null = null;
let backendProcess: ChildProcess | null = null;
let backendPort = 8000;           // resolved at startup (may change if 8000 is busy)
let restartCount = 0;
let appIsQuitting = false;
let computerUse: { close(): void } | null = null;
const MAX_RESTARTS = 3;

const isDev = !app.isPackaged;
// Keep Chromium's profile locks and development storage away from the installed app.
if (isDev) app.setPath('userData', process.env.CLARITI_DEV_DATA_DIR || app.getPath('userData') + '-dev');

// ─── Free-port finder ────────────────────────────────────────────────────────

function findFreePort(preferred: number): Promise<number> {
  return new Promise((resolve) => {
    const server = net.createServer();
    server.listen(preferred, '127.0.0.1', () => {
      const { port } = server.address() as net.AddressInfo;
      server.close(() => resolve(port));
    });
    server.on('error', () => {
      // preferred port is taken — let the OS pick one
      const fallback = net.createServer();
      fallback.listen(0, '127.0.0.1', () => {
        const { port } = fallback.address() as net.AddressInfo;
        fallback.close(() => resolve(port));
      });
    });
  });
}

// ─── Backend spawn + ready detection ─────────────────────────────────────────
// Returns a Promise that resolves when Uvicorn prints "Application startup
// complete." — the only reliable signal that THIS specific process is listening.
// Polling a port is unreliable because a stale instance from a previous session
// can answer the health-check before the new backend even starts.

// A cold PyInstaller launch can spend over a minute loading native libraries.
function startBackend(timeoutMs = 120_000): Promise<void> {
  return new Promise((resolve, reject) => {
    const backendBin = path.join(process.resourcesPath, 'backend', 'clariti-backend');

    // Write all backend output to a persistent log file for diagnostics
    const logPath = path.join(app.getPath('userData'), 'backend.log');
    fs.appendFileSync(logPath, `\n\n=== Launch ${new Date().toISOString()} port=${backendPort} ===\n`);
    const logStream = fs.createWriteStream(logPath, { flags: 'a' });

    backendProcess = spawn(backendBin, [], {
      env: {
        ...process.env,
        HOST: '127.0.0.1',
        PORT: String(backendPort),
        CLARITI_DATA_DIR: path.join(app.getPath('userData'), 'backend-data'),
        PYTHONUNBUFFERED: '1',   // flush stdout immediately — required for startup detection
        PYTHONFAULTHANDLER: '1', // print traceback on fatal signal
      },
      stdio: 'pipe',
    });

    let resolved = false;
    const timer = setTimeout(() => {
      if (!resolved) {
        resolved = true;
        reject(new Error(`Backend startup timed out after ${Math.round(timeoutMs / 1000)}s`));
      }
    }, timeoutMs);

    let startupOutput = '';
    const onOutput = (chunk: Buffer) => {
      logStream.write(chunk);
      // Uvicorn normally logs readiness to stderr. Keep a small rolling buffer
      // so a readiness line split across pipe chunks is recognized too.
      startupOutput = (startupOutput + chunk.toString()).slice(-4096);

      // Uvicorn prints this line when all startup hooks have run and the
      // server is actually accepting connections.
      if (!resolved && startupOutput.includes('Application startup complete')) {
        resolved = true;
        clearTimeout(timer);
        resolve();
      }
    };
    backendProcess.stdout?.on('data', onOutput);
    backendProcess.stderr?.on('data', onOutput);

    backendProcess.on('exit', (code: number | null, signal: string | null) => {
      logStream.end();
      backendProcess = null;

      // If we haven't resolved yet the backend crashed during startup
      if (!resolved) {
        resolved = true;
        clearTimeout(timer);
        reject(new Error(`Backend exited before startup: code=${code} signal=${signal}`));
      }

      if (appIsQuitting) return;
      if (restartCount >= MAX_RESTARTS) {
        console.error('[electron] Backend max restarts reached — giving up');
        return;
      }

      restartCount += 1;
      const delay = restartCount * 1000;
      console.log(`[electron] Backend restart ${restartCount}/${MAX_RESTARTS} in ${delay}ms…`);
      setTimeout(() => startBackend().catch(console.error), delay);
    });
  });
}

// ─── Window creation ──────────────────────────────────────────────────────────

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 900,
    minWidth: 1000,
    minHeight: 700,
    backgroundColor: '#ffffff',
    // The renderer supplies a white draggable title bar below the traffic
    // lights, keeping the chrome consistent with the login screen.
    titleBarStyle: 'hiddenInset',
    trafficLightPosition: { x: 12, y: 7 },
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js'),
    },
  });

  // Keep privileged preload APIs on the local app document, including after navigation.
  mainWindow.webContents.on('will-navigate', (event, destination) => {
    const current = new URL(mainWindow!.webContents.getURL());
    const next = new URL(destination);
    const allowed = isDev ? next.origin === current.origin : next.protocol === 'file:' && next.pathname === current.pathname;
    if (!allowed) event.preventDefault();
  });
  mainWindow.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));

  if (isDev) {
    mainWindow.webContents.once('did-finish-load', () => { requestScreenRecordingPermission(); });
    const rendererURL = new URL(process.env.VITE_DEV_SERVER_URL || 'http://localhost:5173');
    if (process.env.CLARITI_DEV_PATH?.startsWith('/app/')) rendererURL.pathname = process.env.CLARITI_DEV_PATH;
    mainWindow.loadURL(rendererURL.toString());
    if (process.env.CLARITI_OPEN_DEVTOOLS === '1') mainWindow.webContents.openDevTools();
  } else {
    // Show loading screen immediately while backend warms up
    mainWindow.loadFile(path.join(__dirname, '../dist/loading.html'));
  }

  mainWindow.on('closed', () => {
    mainWindow = null;
  });
}

function navigateToApp() {
  if (!mainWindow) return;
  mainWindow.webContents.once('did-finish-load', () => { requestScreenRecordingPermission(); });
  mainWindow.loadFile(path.join(__dirname, '../dist/index.html'));
}

// ─── App lifecycle ────────────────────────────────────────────────────────────

app.whenReady().then(async () => {
  computerUse = await initializeComputerUse(id => mainWindow?.webContents.id === id);
  try {
    await initializeRecordings(id => mainWindow?.webContents.id === id);
  } catch (error) {
    console.error('[recording] Local recording is unavailable:', error);
  }
  if (!isDev) {
    // 1. Find a free port (falls back from 8000 if busy)
    backendPort = await findFreePort(8000);
    console.log(`[electron] Using port ${backendPort} for backend`);

    // 2. Show loading screen immediately so user sees something
    createWindow();

    // 3. Wait for this backend's readiness line on either output pipe.
    try {
      await startBackend();
      console.log(`[electron] Backend ready on port ${backendPort} — loading app`);
    } catch (err) {
      console.error('[electron] Backend failed to start:', err);
      console.log('[electron] Navigating anyway — UI will surface the error');
    }

    // 4. Swap loading screen → real app
    navigateToApp();
  } else {
    // Dev: Vite serves the UI, backend is started manually
    createWindow();
  }
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});

app.on('activate', () => {
  if (mainWindow === null) {
    createWindow();
  }
});

app.on('before-quit', () => {
  appIsQuitting = true;
  computerUse?.close();
  if (backendProcess) {
    backendProcess.kill();
    backendProcess = null;
  }
});

// ─── IPC ──────────────────────────────────────────────────────────────────────

ipcMain.handle('get-backend-url', () => {
  return process.env.CLARITI_BACKEND_URL || `http://127.0.0.1:${backendPort}`;
});

// Draw attention to an operator input request without relying on macOS
// Notification Center (which may be unavailable for unsigned local builds).
ipcMain.handle('request-user-attention', () => {
  if (!mainWindow || mainWindow.isFocused()) return;
  mainWindow.flashFrame(true);
  if (process.platform === 'darwin') {
    app.dock?.bounce('critical');
  }
});

// Permission checking via Electron/macOS APIs
// These check Clariti.app's TCC status directly — accurate and instant,
// no dependency on the backend process being alive or restarted.
ipcMain.handle('check-permissions', () => {
  if (process.platform !== 'darwin') return { screen_recording: true, accessibility: true };
  const screen = systemPreferences.getMediaAccessStatus('screen');
  const accessibility = systemPreferences.isTrustedAccessibilityClient(false);
  return {
    screen_recording: screen === 'granted',
    accessibility,
  };
});

ipcMain.handle('request-accessibility', () => {
  shell.openExternal(
    'x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility',
  );
});

// Register/request access from the actual recording process, not just open Settings.
ipcMain.handle('request-screen-recording', () => requestScreenRecordingPermission(true));
