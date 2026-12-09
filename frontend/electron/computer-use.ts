import { app, BrowserWindow, ipcMain, screen, type IpcMainInvokeEvent } from 'electron';
import http from 'node:http';
import path from 'node:path';
import os from 'node:os';
import { randomBytes, timingSafeEqual } from 'node:crypto';
import { NativeRPC } from './native-rpc';
import { computerUsePreviewHTML } from './computer-use-preview';
import { previewLayout, type PreviewSize } from './preview-layout';
import type { NativeBridge, PreviewConnection } from '../src/types/computer-use';

const METHODS = new Set(['status', 'request_permissions', 'windows', 'preview_window', 'select', 'observe', 'perform', 'cancel']);
const localURL = (base: string) => {
  const url = new URL(base);
  if (url.protocol !== 'http:' || !['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) || url.username || url.password || url.search || url.hash || !['', '/'].includes(url.pathname)) throw new Error('Computer Use requires a local backend.');
  return url;
};

function sessionRequest(connection: PreviewConnection, command?: string): Promise<any> {
  const base = localURL(connection.baseUrl);
  const route = `/computer-use/sessions/${encodeURIComponent(connection.sessionId)}`;
  const url = new URL(command ? route + '/control' : route + '?preview=true', base);
  return new Promise((resolve, reject) => {
    const request = http.request(url, { method: command ? 'POST' : 'GET', headers: {
      Authorization: `Bearer ${connection.controlToken}`, 'Content-Type': 'application/json',
    } }, response => {
      let data = ''; response.setEncoding('utf8');
      response.on('data', chunk => { data += chunk; if (data.length > 12 * 1024 * 1024) request.destroy(new Error('Preview response too large.')); });
      response.on('end', () => {
        try { const value = JSON.parse(data); if ((response.statusCode || 500) >= 400) reject(new Error(value.detail || 'Preview unavailable')); else resolve(value); }
        catch (error) { reject(error); }
      });
    });
    request.setTimeout(5000, () => request.destroy(new Error('Preview backend timed out.')));
    request.on('error', reject); request.end(command ? JSON.stringify({ command }) : undefined);
  });
}

export async function initializeComputerUse(isAppRenderer: (id: number) => boolean, options: { native?: Pick<NativeRPC, 'call' | 'close'> } = {}) {
  const supported = process.platform === 'darwin' && Number(os.release().split('.')[0]) >= 23;
  const binary = app.isPackaged ? path.join(process.resourcesPath, 'native', 'clariti-computer-use') : path.join(app.getAppPath(), 'native-dist', 'clariti-computer-use');
  const native = options.native || new NativeRPC(binary, process.pid);
  const trustedRenderer = (event: IpcMainInvokeEvent) => isAppRenderer(event.sender.id) && event.senderFrame === event.sender.mainFrame;
  if (!app.isPackaged && supported && process.env.CLARITI_COMPUTER_USE_DEBUG === '1') {
    void native.call('status').then(status => console.info('[computer-use] Native permissions:', status)).catch(error => console.warn('[computer-use] Native unavailable:', String(error)));
  }
  const token = randomBytes(32).toString('hex');
  const server = http.createServer(async (request, response) => {
    response.setHeader('Content-Type', 'application/json');
    const supplied = (request.headers.authorization || '').replace(/^Bearer /, '');
    if (!/^[a-f0-9]{64}$/.test(supplied) || !timingSafeEqual(Buffer.from(supplied), Buffer.from(token))) { response.writeHead(401).end('{}'); return; }
    if (request.method !== 'POST' || request.url !== '/rpc') { response.writeHead(404).end('{}'); return; }
    try {
      let body = '';
      for await (const chunk of request) { body += chunk; if (body.length > 1_000_000) throw new Error('Native request too large.'); }
      const value = JSON.parse(body);
      if (!METHODS.has(value.method) || !value.params || typeof value.params !== 'object') throw new Error('Invalid native request.');
      if (!supported) throw new Error('Background Computer Use requires macOS 14 or newer.');
      response.end(JSON.stringify(await native.call(value.method, value.params)));
    } catch (error) {
      response.end(JSON.stringify({ ok: false, error: { code: 'bridge_error', message: String(error instanceof Error ? error.message : error) } }));
    }
  });
  await new Promise<void>((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  const address = server.address();
  if (!address || typeof address === 'string') throw new Error('Could not start native bridge.');
  const bridge: NativeBridge = { base_url: `http://127.0.0.1:${address.port}`, token };
  let preview: BrowserWindow | null = null;
  let previewTimer: ReturnType<typeof setInterval> | null = null;
  let connection: PreviewConnection | null = null;
  let fitPreview: (() => void) | null = null;
  const hide = () => {
    if (previewTimer) clearInterval(previewTimer);
    const previous = preview;
    previewTimer = null; preview = null; connection = null; fitPreview = null;
    previous?.close();
  };
  ipcMain.handle('computer-use-bridge', event => {
    if (!trustedRenderer(event)) throw new Error('Untrusted renderer');
    return bridge;
  });
  ipcMain.handle('computer-use-call', async (event, method: string, params: Record<string, unknown> = {}) => {
    if (!trustedRenderer(event) || !['status', 'windows', 'preview_window', 'request_permissions'].includes(method)) throw new Error('Untrusted native request');
    if (!supported) {
      if (method === 'status') return { supported: false, accessibility: false, screen_recording: false, private_input_available: false };
      throw new Error('Computer Use requires macOS 14 or newer.');
    }
    const response = await native.call(method, params) as { ok: boolean; result?: unknown; error?: { message: string } };
    if (!response.ok) throw new Error(response.error?.message || 'Native command failed.');
    return response.result;
  });
  ipcMain.handle('computer-use-preview-hide', event => { if (trustedRenderer(event)) hide(); });
  ipcMain.handle('computer-use-preview-show', async (event, value: PreviewConnection) => {
    if (!trustedRenderer(event)) throw new Error('Untrusted renderer');
    localURL(value.baseUrl);
    if (!/^[a-f0-9-]{36}$/.test(value.sessionId) || typeof value.controlToken !== 'string' || value.controlToken.length > 200) throw new Error('Invalid preview session.');
    hide();
    const activeConnection = { ...value }; connection = activeConnection;
    const work = screen.getDisplayNearestPoint(screen.getCursorScreenPoint()).workArea;
    const initial = previewLayout({ width: 3, height: 2 }, work, {
      x: work.x + work.width - 380, y: work.y + work.height - 260, width: 360, height: 240,
    }).bounds;
    const panel = new BrowserWindow({ ...initial, minWidth: 1, minHeight: 1,
      frame: false, alwaysOnTop: true, focusable: false, skipTaskbar: true, show: false,
      title: 'Clariti preview', transparent: true, hasShadow: true, roundedCorners: true,
      ...(process.platform === 'darwin' ? { type: 'panel' } : {}),
      backgroundColor: '#00000000', webPreferences: { nodeIntegration: false, contextIsolation: true,
        preload: path.join(__dirname, 'computer-use-preview-preload.js') } });
    preview = panel;
    if (process.platform === 'darwin') {
      panel.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true, skipTransformProcessType: true });
    }
    let frameSize: PreviewSize | null = null;
    let lastRatio = 0;
    const fit = (resetSize = false) => {
      if (preview !== panel || panel.isDestroyed() || !frameSize) return;
      const area = screen.getDisplayMatching(panel.getBounds()).workArea;
      const layout = previewLayout(frameSize, area, lastRatio ? panel.getBounds() : undefined, resetSize);
      panel.setMinimumSize(1, 1);
      panel.setMaximumSize(area.width, area.height);
      panel.setAspectRatio(layout.aspectRatio);
      panel.setBounds(layout.bounds);
      panel.setMinimumSize(layout.minimum.width, layout.minimum.height);
      lastRatio = layout.aspectRatio;
    };
    fitPreview = () => fit(true);
    const displayChanged = () => fit();
    screen.on('display-metrics-changed', displayChanged);
    let timer: ReturnType<typeof setInterval> | null = null;
    panel.once('closed', () => {
      if (timer) clearInterval(timer);
      screen.removeListener('display-metrics-changed', displayChanged);
      if (preview === panel) { previewTimer = null; preview = null; connection = null; fitPreview = null; }
    });
    panel.webContents.on('will-navigate', event => event.preventDefault());
    panel.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
    await panel.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(computerUsePreviewHTML));
    if (preview !== panel || panel.isDestroyed()) return;
    panel.showInactive();
    let busy = false;
    const poll = async () => {
      if (busy || connection !== activeConnection || preview !== panel || panel.isDestroyed()) return;
      busy = true;
      try {
        const state = await sessionRequest(activeConnection);
        if (preview !== panel || panel.isDestroyed()) return;
        if (state.frame) {
          frameSize = { width: state.frame.width, height: state.frame.height };
          const ratio = frameSize.width / frameSize.height;
          if (!lastRatio || Math.abs(ratio / lastRatio - 1) > 0.002) fit();
        }
        panel.webContents.send('computer-use-preview-state', state);
      } catch (error) {
        if (preview === panel && !panel.isDestroyed()) panel.webContents.send('computer-use-preview-state', { status: 'error', phase: String(error) });
      }
      finally { busy = false; }
    };
    timer = setInterval(poll, 500); previewTimer = timer;
    void poll();
  });
  ipcMain.handle('computer-use-preview-control', async (event, command: string) => {
    if (event.sender.id !== preview?.webContents.id) throw new Error('Untrusted preview');
    if (command === 'hide') { hide(); return; }
    if (command === 'fit') { fitPreview?.(); return; }
    if (!['pause', 'resume', 'stop'].includes(command) || !connection) throw new Error('Invalid preview command');
    await sessionRequest(connection, command);
  });
  return { close() { hide(); native.close(); server.close(); } };
}
