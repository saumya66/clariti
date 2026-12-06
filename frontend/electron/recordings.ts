import { app, BrowserWindow, desktopCapturer, dialog, ipcMain, protocol } from 'electron';
import fs from 'fs';
import path from 'path';
import http from 'http';
import { createHash, randomBytes, randomUUID } from 'crypto';
import { Readable } from 'stream';
import type { LocalRecording, RecordingBridge } from '../src/types/recordings';
import { recordingPage } from './recording-page';
import { finalizeWebm } from './webm';
import { requestScreenRecordingPermission } from './screen-permission';

protocol.registerSchemesAsPrivileged([{ scheme: 'clariti-evidence', privileges: {
  standard: true, secure: true, stream: true, supportFetchAPI: true,
} }]);

const ID = /^[a-f0-9-]{36}$/;
const MAX_BYTES = 250 * 1024 * 1024;
const MAX_DURATION_MS = 30 * 60 * 1000;
const ownerKey = (owner: string) => createHash('sha256').update(owner).digest('hex');
const text = (value: unknown): string => {
  if (typeof value !== 'string' || !value.length || value.length > 300) throw new Error('Invalid recording identity');
  return value;
};

export function initializeRecordings(isAppRenderer: (id: number) => boolean): Promise<RecordingBridge> {
  const root = path.join(app.getPath('userData'), 'recordings');
  fs.mkdirSync(root, { recursive: true, mode: 0o700 });
  // file:// is a secure media origin in Electron; data: documents do not expose
  // navigator.mediaDevices. This page contains only bundled recorder code.
  const recorderDocument = path.join(root, 'recorder.html');
  fs.writeFileSync(recorderDocument, recordingPage, { mode: 0o600 });
  const token = randomBytes(32).toString('hex');
  let active: {
    meta: LocalRecording; window: BrowserWindow; fd: number | null;
    heartbeat: number; resolveStart: (meta: LocalRecording) => void;
    resolveStop: () => void; stopped: Promise<void>; finishing: boolean;
  } | null = null;
  let starting = false;

  const directory = (owner: string) => path.join(root, ownerKey(owner));
  const filePath = (meta: LocalRecording) => path.join(directory(meta.ownerId), meta.id + '.webm');
  const save = (meta: LocalRecording) => {
    const dir = directory(meta.ownerId);
    fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
    const target = path.join(dir, meta.id + '.json');
    fs.writeFileSync(target + '.tmp', JSON.stringify(meta), { mode: 0o600 });
    fs.renameSync(target + '.tmp', target);
  };
  const load = (owner: string, id: string): LocalRecording => {
    if (!ID.test(id)) throw new Error('Invalid recording ID');
    const meta = JSON.parse(fs.readFileSync(path.join(directory(owner), id + '.json'), 'utf8'));
    if (meta.id !== id || meta.ownerId !== owner) throw new Error('Recording owner mismatch');
    return meta;
  };
  const publicMeta = (meta: LocalRecording): LocalRecording => ({ ...meta,
    playbackUrl: ['ready', 'partial'].includes(meta.status) && fs.existsSync(filePath(meta))
      ? `clariti-evidence://video/${ownerKey(meta.ownerId)}/${meta.id}` : undefined,
  });
  // Mark recordings left by a terminated app honestly. Partial WebM may still play.
  for (const owner of fs.readdirSync(root, { withFileTypes: true })) {
    if (!owner.isDirectory() || !/^[a-f0-9]{64}$/.test(owner.name)) continue;
    for (const name of fs.readdirSync(path.join(root, owner.name))) {
      if (!name.endsWith('.json')) continue;
      try {
        const target = path.join(root, owner.name, name);
        const meta: LocalRecording = JSON.parse(fs.readFileSync(target, 'utf8'));
        if (!ID.test(meta.id) || ownerKey(meta.ownerId) !== owner.name) continue;
        if (['starting', 'recording', 'finalizing'].includes(meta.status)) {
          const video = filePath(meta);
          meta.sizeBytes = fs.existsSync(video) ? fs.statSync(video).size : 0;
          meta.status = meta.sizeBytes ? 'partial' : 'unavailable';
          meta.error = 'Recording was interrupted when Clariti closed. Playback may be incomplete.';
          save(meta);
        }
      } catch { /* Ignore damaged metadata rather than preventing app startup. */ }
    }
  }

  async function finish(partial: boolean, error?: string) {
    const session = active;
    if (!session || session.finishing) return;
    session.finishing = true;
    try {
      if (session.fd !== null) {
        fs.fsyncSync(session.fd);
        fs.closeSync(session.fd);
        session.fd = null;
      }
      const meta = session.meta;
      meta.durationMs = Math.max(0, Date.now() - meta.startedAt);
      meta.status = meta.sizeBytes ? 'finalizing' : 'unavailable';
      save(meta);
      if (meta.sizeBytes) {
        try {
          await finalizeWebm(filePath(meta), meta.durationMs);
          meta.sizeBytes = fs.statSync(filePath(meta)).size;
        } catch {
          partial = true;
          error = error || 'Recording was saved, but its timeline could not be finalized.';
        }
        meta.status = partial ? 'partial' : 'ready';
      }
      if (error) meta.error = error;
      save(meta);
    } catch (error) {
      session.meta.status = 'unavailable';
      session.meta.error = 'Could not finish saving the recording.';
      try { save(session.meta); } catch { /* Disk may be full. */ }
    } finally {
      if (session.fd !== null) {
        try { fs.closeSync(session.fd); } catch { /* Already closed or disk unavailable. */ }
        session.fd = null;
      }
      session.resolveStart(publicMeta(session.meta));
      session.resolveStop();
      session.window.destroy();
      if (active === session) active = null;
    }
  }

  async function stop(id: string, partial = false) {
    const session = active;
    if (!session || session.meta.id !== id) return;
    if (!session.finishing && !session.window.isDestroyed()) {
      session.window.webContents.send('recording-command', { type: 'stop', partial });
    }
    let timer: ReturnType<typeof setTimeout>;
    await Promise.race([session.stopped, new Promise<void>(resolve => {
      timer = setTimeout(() => {
        void finish(true, 'Recording stopped unexpectedly; the saved video may be incomplete.').then(resolve);
      }, 10000);
    })]);
    clearTimeout(timer!);
  }

  async function start(body: Record<string, unknown>) {
    if (active || starting) throw new Error('Another test recording is already running');
    const meta: LocalRecording = {
      id: randomUUID(), ownerId: text(body.ownerId), featureId: text(body.featureId),
      runId: text(body.runId), testId: text(body.testId), status: 'starting',
      title: typeof body.title === 'string' ? body.title.slice(0, 500) : undefined,
      startedAt: Date.now(), durationMs: 0, sizeBytes: 0, mimeType: 'video/webm', markers: [],
    };
    save(meta);
    starting = true;
    try {
      // Match the OS window ID supplied by the backend. Never fall back to a screen
      // or a similarly titled window (which could capture unrelated content).
      const windowId = text(body.windowId);
      if (!requestScreenRecordingPermission()) {
        throw new Error('Grant Clariti Screen Recording access in System Settings, then restart Clariti.');
      }
      let sourceTimer: ReturnType<typeof setTimeout>;
      const sources = await Promise.race([
        desktopCapturer.getSources({ types: ['window'], thumbnailSize: { width: 0, height: 0 } }),
        new Promise<never>((_resolve, reject) => {
          sourceTimer = setTimeout(() => reject(new Error('Timed out finding the selected window.')), 4000);
        }),
      ]).finally(() => clearTimeout(sourceTimer!));
      const source = sources.find(candidate => candidate.id.split(':')[1] === windowId);
      if (!source) throw new Error('The selected window is not available for recording.');
      const worker = new BrowserWindow({ show: false, webPreferences: {
        preload: path.join(__dirname, 'recording-preload.js'),
        contextIsolation: true, nodeIntegration: false, backgroundThrottling: false,
      } });
      let resolveStart!: (meta: LocalRecording) => void, resolveStop!: () => void;
      const started = new Promise<LocalRecording>(resolve => { resolveStart = resolve; });
      const stopped = new Promise<void>(resolve => { resolveStop = resolve; });
      active = { meta, window: worker, fd: fs.openSync(filePath(meta), 'w', 0o600),
        heartbeat: Date.now(), resolveStart, resolveStop, stopped, finishing: false };
      worker.webContents.on('render-process-gone', () => { void finish(true, 'The recorder was interrupted.'); });
      await worker.loadFile(recorderDocument);
      worker.webContents.send('recording-command', { type: 'start', id: meta.id, sourceId: source.id });
      let timer: ReturnType<typeof setTimeout>;
      const result = await Promise.race([started, new Promise<LocalRecording>(resolve => {
        timer = setTimeout(() => { void finish(true, 'Timed out starting window recording.').then(() => resolve(publicMeta(meta))); }, 12000);
      })]);
      clearTimeout(timer!);
      return result;
    } catch (error) {
      if (active?.meta.id === meta.id) await finish(true, 'Could not start window recording.');
      meta.status = 'unavailable';
      meta.error = error instanceof Error ? error.message : 'Could not start recording.';
      save(meta);
      return publicMeta(meta);
    } finally {
      starting = false;
    }
  }

  ipcMain.handle('recording-worker-event', async (event, body) => {
    const session = active;
    if (!session || event.sender.id !== session.window.webContents.id || body.id !== session.meta.id || session.finishing) return;
    const meta = session.meta;
    if (body.type === 'started') {
      meta.status = 'recording';
      meta.startedAt = body.startedAt;
      meta.mimeType = body.mimeType;
      meta.width = body.width; meta.height = body.height;
      save(meta);
      session.resolveStart(publicMeta(meta));
    } else if (body.type === 'chunk') {
      try {
        const data = Buffer.from(body.data);
        if (data.length > 16 * 1024 * 1024) throw new Error('Recording chunk too large');
        if (meta.sizeBytes + data.length > MAX_BYTES) {
          meta.error = 'Recording reached the 250 MB limit.';
          return { stop: true };
        }
        // writeFileSync with a descriptor completes short writes without closing it.
        fs.writeFileSync(session.fd!, data);
        meta.sizeBytes += data.length;
      } catch {
        meta.error = 'Could not write recording data. Check available disk space.';
        return { stop: true };
      }
    } else if (body.type === 'finished') {
      await finish(Boolean(body.partial), meta.error);
    } else if (body.type === 'failed') {
      await finish(true, String(body.error).slice(0, 300));
    }
    return { stop: false };
  });

  const timer = setInterval(() => {
    if (!active || active.finishing) return;
    if (Date.now() - active.heartbeat > 35000 || Date.now() - active.meta.startedAt > MAX_DURATION_MS) {
      active.meta.error = 'Recording stopped because execution disconnected or the 30 minute limit was reached.';
      void stop(active.meta.id, true);
    }
  }, 5000);
  timer.unref();

  const server = http.createServer(async (request, response) => {
    const reply = (status: number, value: unknown) => {
      response.writeHead(status, { 'Content-Type': 'application/json' });
      response.end(JSON.stringify(value));
    };
    // Loopback only, unguessable process-local token, and no browser CORS access.
    if (request.method !== 'POST' || request.headers.authorization !== 'Bearer ' + token || request.headers.origin) {
      reply(403, { error: 'Forbidden' }); return;
    }
    try {
      let raw = '';
      for await (const chunk of request) {
        raw += chunk.toString();
        if (raw.length > 8192) throw new Error('Request too large');
      }
      const body = JSON.parse(raw);
      if (request.url === '/start') { reply(200, await start(body)); return; }
      if (request.url === '/stop') { await stop(text(body.id), Boolean(body.partial)); reply(200, { ok: true }); return; }
      if (active && body.id === active.meta.id) {
        if (request.url === '/heartbeat') active.heartbeat = Date.now();
        else if (request.url === '/mark' && Number.isInteger(body.stepNumber)) {
          const timestamp = Date.parse(body.timestamp);
          const offsetMs = Math.max(0, Math.min(Date.now(), Number.isFinite(timestamp) ? timestamp : Date.now()) - active.meta.startedAt);
          active.meta.markers.push({ stepNumber: body.stepNumber, offsetMs });
          save(active.meta);
        }
      }
      reply(200, { ok: true });
    } catch (error) { reply(400, { error: error instanceof Error ? error.message : 'Recording failed' }); }
  });

  const requireRenderer = (id: number) => { if (!isAppRenderer(id)) throw new Error('Forbidden'); };
  ipcMain.handle('recordings-list', (event, query) => {
    requireRenderer(event.sender.id);
    const owner = text(query.ownerId), run = query.runId === undefined ? undefined : text(query.runId);
    const dir = directory(owner);
    if (!fs.existsSync(dir)) return [];
    return fs.readdirSync(dir).filter(name => ID.test(name.replace(/\.json$/, '')) && name.endsWith('.json')).flatMap(name => {
      try {
        const meta = load(owner, name.slice(0, -5));
        return run === undefined || meta.runId === run ? [publicMeta(meta)] : [];
      } catch { return []; }
    });
  });
  ipcMain.handle('recordings-delete', (event, { ownerId, id }) => {
    requireRenderer(event.sender.id);
    const meta = load(text(ownerId), text(id));
    if (active?.meta.id === meta.id) throw new Error('Stop recording before deleting it');
    for (const file of [filePath(meta), path.join(directory(meta.ownerId), meta.id + '.json')]) {
      if (fs.existsSync(file)) fs.unlinkSync(file);
    }
  });
  ipcMain.handle('recordings-export', async (event, { ownerId, id }) => {
    requireRenderer(event.sender.id);
    const meta = load(text(ownerId), text(id));
    if (!['ready', 'partial'].includes(meta.status)) throw new Error('Recording is not ready');
    const result = await dialog.showSaveDialog({ defaultPath: `clariti-${meta.id}.webm`,
      filters: [{ name: 'WebM video', extensions: ['webm'] }] });
    if (!result.canceled && result.filePath) await fs.promises.copyFile(filePath(meta), result.filePath);
  });

  // Narrow read-only protocol with byte ranges for native video seeking. Arbitrary
  // filesystem paths are never exposed to the renderer.
  protocol.handle('clariti-evidence', async request => {
    const url = new URL(request.url);
    const [, owner, id] = url.pathname.split('/');
    if (url.host !== 'video' || !/^[a-f0-9]{64}$/.test(owner || '') || !ID.test(id || '')) return new Response(null, { status: 404 });
    const file = path.join(root, owner, id + '.webm');
    const metadata = path.join(root, owner, id + '.json');
    if (!fs.existsSync(file) || !fs.existsSync(metadata)) return new Response(null, { status: 404 });
    const meta: LocalRecording = JSON.parse(fs.readFileSync(metadata, 'utf8'));
    if (!['ready', 'partial'].includes(meta.status)) return new Response(null, { status: 404 });
    const size = fs.statSync(file).size;
    const range = request.headers.get('range');
    let start = 0, end = size - 1;
    if (range) {
      const match = /^bytes=(\d*)-(\d*)$/.exec(range);
      if (!match || (!match[1] && !match[2])) return new Response(null, { status: 416 });
      start = match[1] ? Number(match[1]) : Math.max(0, size - Number(match[2]));
      end = match[1] && match[2] ? Math.min(size - 1, Number(match[2])) : size - 1;
    }
    if (!size || start > end || start >= size) return new Response(null, { status: 416, headers: { 'Content-Range': `bytes */${size}` } });
    const headers: Record<string, string> = { 'Content-Type': 'video/webm', 'Accept-Ranges': 'bytes', 'Content-Length': String(end - start + 1) };
    if (range) headers['Content-Range'] = `bytes ${start}-${end}/${size}`;
    if (request.method === 'HEAD') return new Response(null, { headers });
    return new Response(Readable.toWeb(fs.createReadStream(file, { start, end })) as ReadableStream,
      { status: range ? 206 : 200, headers });
  });

  let quitting = false;
  app.on('before-quit', event => {
    if (!active || quitting) return;
    event.preventDefault();
    quitting = true;
    void stop(active.meta.id, true).finally(() => app.quit());
  });
  app.on('will-quit', () => { clearInterval(timer); server.close(); });
  return new Promise((resolve, reject) => {
    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const port = (server.address() as import('net').AddressInfo).port;
      ipcMain.handle('recording-bridge', event => {
        requireRenderer(event.sender.id);
        return { port, token };
      });
      resolve({ port, token });
    });
  });
}
