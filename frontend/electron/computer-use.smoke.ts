/** Real Electron UI/IPC smoke test with fake inference and native effects.
 * Uses an isolated profile, no user apps, no API keys, and no AI credit. */
import { app, BrowserWindow, ipcMain } from 'electron';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import os from 'node:os';
import http from 'node:http';
import { initializeComputerUse } from './computer-use';
import { initializeRecordings } from './recordings';

const directory = fs.mkdtempSync(path.join(os.tmpdir(), 'clariti-computer-use-smoke-'));
app.setPath('userData', directory);
app.on('window-all-closed', () => {}); // Fixture windows close before the app UI opens.
const windowInfo = { id: '42', pid: process.pid, title: 'Isolated UI fixture', app_name: 'Fixture', bundle_id: 'fixture', bounds: { left: 0, top: 0, width: 640, height: 480 } };
const frame = { window: windowInfo, image: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', width: 640, height: 480, cursor: { x: 100, y: 100 } };
const session = { id: '00000000-0000-4000-8000-000000000001', status: 'completed', phase: 'Mocked task completed', window: windowInfo, frame, question: null, turns: 1, max_turns: 60, activity: [{ id: 'step', label: 'Click', success: true, timestamp: 0 }], messages: [{ role: 'assistant', text: 'Mocked inference completed the UI smoke check.' }] };
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
let created: any;
const commands: string[] = [];
let deferNextSnapshot = false;
let releaseSnapshot: (() => void) | null = null;

async function fixtureImage(width: number, height: number) {
  const fixture = new BrowserWindow({ width, height, frame: false, show: false, webPreferences: { backgroundThrottling: false } });
  try {
    await fixture.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(`<!doctype html><style>
      *{box-sizing:border-box}body{margin:0;background:#f6f7fb;color:#1e293b;font:16px system-ui}
      header{background:white;padding:20px 24px;font-weight:700;border-bottom:1px solid #e2e8f0}
      main{padding:24px;max-width:1000px;margin:auto}h1{font-size:30px;letter-spacing:-1px;margin:16px 0 8px}
      p{color:#64748b}.hero{padding:32px;border-radius:22px;background:linear-gradient(135deg,#ede9fe,#ddd6fe);margin:24px 0;min-height:190px}
      .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:12px}.card{padding:20px;background:white;border:1px solid #e2e8f0;border-radius:16px;min-height:110px}
      small{color:#8b5cf6;font-weight:600}button{border:0;background:#8b5cf6;color:white;padding:12px 16px;border-radius:10px;font-weight:600}
      </style><header>Northwind <span style="float:right;color:#8b5cf6">◌</span></header><main><small>YOUR WORKSPACE</small><h1>A little more space.</h1><p>Everything you need, in one place.</p><div class="hero"><small>NEW COLLECTION</small><h2>Made for the everyday.</h2><button>Explore collection →</button></div><div class="cards"><div class="card">Recent activity<br><p>All caught up.</p></div><div class="card">Saved items<br><p>Ready when you are.</p></div></div></main>`));
    return (await fixture.webContents.capturePage()).toPNG().toString('base64');
  } finally { fixture.destroy(); }
}

app.whenReady().then(async () => {
  frame.image = await fixtureImage(640, 480);
  const backend = http.createServer(async (request, response) => {
    response.setHeader('Access-Control-Allow-Origin', '*');
    response.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization');
    response.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
    response.setHeader('Content-Type', 'application/json');
    if (request.method === 'OPTIONS') { response.end('{}'); return; }
    if (request.url === '/windows') { response.end('[]'); return; }
    if (request.url === '/computer-use/sessions' && request.method === 'POST') {
      let body = ''; for await (const chunk of request) body += chunk;
      created = JSON.parse(body);
      response.end(JSON.stringify({ ...session, control_token: 'fixture-control-token' })); return;
    }
    if (request.url?.startsWith('/computer-use/sessions/')) {
      assert.equal(request.headers.authorization, 'Bearer fixture-control-token');
      if (request.method === 'GET' && deferNextSnapshot) {
        deferNextSnapshot = false;
        releaseSnapshot = () => response.end(JSON.stringify({ ...session, window: { ...windowInfo, app_name: 'Obsolete preview' } }));
        return;
      }
      if (request.method === 'POST') {
        let body = ''; for await (const chunk of request) body += chunk;
        const { command } = JSON.parse(body); commands.push(command);
        session.status = command === 'pause' ? 'paused' : command === 'resume' ? 'running' : 'stopped';
      }
      response.end(JSON.stringify(session)); return;
    }
    response.end('{}');
  });
  await new Promise<void>(resolve => backend.listen(0, '127.0.0.1', resolve));
  const address = backend.address() as { port: number };
  let ui: BrowserWindow | null = null;
  const host = await initializeComputerUse(id => ui?.webContents.id === id, { native: {
    async call(method: string) { return { ok: true, result: method === 'windows' ? [windowInfo] : method === 'preview_window' ? frame : { supported: true, accessibility: true, screen_recording: true, private_input_available: true } }; }, close() {},
  } });
  await initializeRecordings(id => ui?.webContents.id === id);
  ipcMain.handle('get-backend-url', () => `http://127.0.0.1:${address.port}`);
  ipcMain.handle('check-permissions', () => ({ accessibility: true, screen_recording: true }));
  try {
    ui = new BrowserWindow({ width: 1400, height: 950, show: false, webPreferences: { contextIsolation: true, nodeIntegration: false, preload: path.join(__dirname, 'preload.js') } });
    await ui.loadFile(path.join(__dirname, '../dist/index.html'), { hash: '/app/computer-use' });
    for (let i = 0; i < 100; i++) {
      if (await ui.webContents.executeJavaScript('!!document.querySelector("#target-window option[value=\\"' + process.pid + ':42\\"]")')) break;
      await wait(50);
    }
    assert.match(await ui.webContents.executeJavaScript('document.body.innerText'), /Computer Use/);
    await ui.webContents.executeJavaScript(`(() => {
      const target = document.getElementById('target-window');target.value='${process.pid}:42';target.dispatchEvent(new Event('change',{bubbles:true}));
      const input=document.querySelector('textarea');Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype,'value').set.call(input,'Click the fixture button');input.dispatchEvent(new Event('input',{bubbles:true}));
    })()`);
    await wait(100);
    await ui.webContents.executeJavaScript(`Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='Run').click()`);
    for (let i = 0; i < 100 && !created; i++) await wait(50);
    assert.equal(created.instruction, 'Click the fixture button');
    assert.equal(created.window.id, '42');
    const unauthorized = await fetch(created.bridge.base_url + '/rpc', { method: 'POST', body: '{}' });
    assert.equal(unauthorized.status, 401);
    await wait(800);
    assert.match(await ui.webContents.executeJavaScript('document.body.innerText'), /Mocked inference completed/);
    const preview = BrowserWindow.getAllWindows().find(w => w.id !== ui!.id);
    assert(preview, 'floating preview exists'); assert.equal(preview.isFocusable(), false); assert.equal(preview.isFocused(), false);
    if (process.platform === 'darwin') assert.equal(preview.isVisibleOnAllWorkspaces(), true);
    assert.match(await preview.webContents.executeJavaScript('document.body.innerText'), /Finished/);
    assert.equal(await preview.webContents.executeJavaScript('document.getElementById("stop").hidden'), true);
    // Electron's getBackgroundColor omits alpha. Check the renderer surface instead.
    assert.equal(await preview.webContents.executeJavaScript('getComputedStyle(document.body).backgroundColor'), 'rgba(0, 0, 0, 0)');
    const checkFrame = async (width: number, height: number, name: string) => {
      frame.image = await fixtureImage(width, height);
      frame.width = width; frame.height = height;
      windowInfo.bounds.width = width; windowInfo.bounds.height = height;
      windowInfo.app_name = height > width ? 'qemu-system-aarch64' : 'Google Chrome';
      windowInfo.title = height > width ? 'Android Emulator - Test device' : 'Northwind';
      session.status = 'paused'; // paused controls stay visible for visual inspection
      await wait(750);
      const geometry = await preview.webContents.executeJavaScript(`(() => {
        const rect=id=>{const r=document.getElementById(id).getBoundingClientRect();return {x:r.x,y:r.y,width:r.width,height:r.height,right:r.right,bottom:r.bottom};};
        return {width:innerWidth,height:innerHeight,screen:rect('screen'),stop:rect('stop'),hide:rect('hide'),cursor:rect('cursor'),scroll:document.body.scrollWidth>innerWidth||document.body.scrollHeight>innerHeight};
      })()`);
      assert(Math.abs(geometry.screen.width - geometry.width) <= 2, 'image fills preview width');
      assert(Math.abs(geometry.screen.height - geometry.height) <= 2, 'image fills preview height');
      assert.equal(geometry.scroll, false);
      assert(geometry.stop.right <= geometry.width && geometry.stop.bottom <= geometry.height);
      assert(geometry.hide.right <= geometry.width && geometry.hide.bottom <= geometry.height);
      assert(Math.abs(geometry.cursor.x - (geometry.screen.x + frame.cursor.x / width * geometry.screen.width)) <= 1);
      assert(Math.abs(geometry.cursor.y - (geometry.screen.y + frame.cursor.y / height * geometry.screen.height)) <= 1);
      assert.equal(preview.isFocused(), false);
      const shot = await preview.webContents.capturePage(); fs.writeFileSync(path.join(directory, name + '.png'), shot.toPNG());
      console.log('Preview screenshot:', path.join(directory, name + '.png'));
    };
    await checkFrame(400, 900, 'preview-portrait');
    assert.equal(await preview.webContents.executeJavaScript('document.getElementById("title").textContent'), 'Android Emulator');
    const manuallySized = { ...preview.getBounds(), width: 200, height: 450 };
    preview.setBounds(manuallySized); await wait(650);
    assert.equal(preview.getBounds().width, 200, 'polling preserves user size');
    await preview.webContents.executeJavaScript('document.getElementById("fit").click()');
    await wait(100);
    assert(preview.getBounds().height > 450, 'Fit restores a larger readable preview');
    assert.deepEqual(commands, [], 'Fit is local and must not send a task command');
    await checkFrame(1600, 900, 'preview-landscape');
    await checkFrame(1600, 400, 'preview-ultrawide');
    await checkFrame(240, 900, 'preview-narrow');
    const clickControl = async (panel: BrowserWindow, id: string) => {
      const point = await panel.webContents.executeJavaScript(`(() => {const r=document.getElementById('${id}').getBoundingClientRect();return {x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)};})()`);
      panel.webContents.sendInputEvent({ type: 'mouseMove', ...point }); await wait(200);
      panel.webContents.sendInputEvent({ type: 'mouseDown', button: 'left', clickCount: 1, ...point });
      panel.webContents.sendInputEvent({ type: 'mouseUp', button: 'left', clickCount: 1, ...point });
    };
    // Exercise the real preload/IPC routes without inference or input to user apps.
    session.status = 'running'; await wait(650);
    preview.webContents.sendInputEvent({ type: 'mouseMove', x: 20, y: 100 }); await wait(200);
    assert.equal(await preview.webContents.executeJavaScript('getComputedStyle(document.querySelector("header")).opacity'), '1', 'hover reveals controls');
    preview.webContents.sendInputEvent({ type: 'mouseLeave', x: -1, y: -1 }); await wait(200);
    assert.equal(await preview.webContents.executeJavaScript('getComputedStyle(document.querySelector("header")).opacity'), '0', 'idle preview is borderless');
    fs.writeFileSync(path.join(directory, 'preview-idle.png'), (await preview.webContents.capturePage()).toPNG());
    await clickControl(preview, 'pause'); await wait(650);
    assert.equal(session.status, 'paused');
    assert.equal(await preview.webContents.executeJavaScript('document.getElementById("pause").getAttribute("aria-label")'), 'Resume task');
    await clickControl(preview, 'pause'); await wait(650);
    assert.equal(session.status, 'running');
    preview.webContents.sendInputEvent({ type: 'mouseLeave', x: -1, y: -1 }); await wait(200);
    assert.equal(await preview.webContents.executeJavaScript('getComputedStyle(document.querySelector("header")).opacity'), '0', 'resuming does not pin the controls open');
    await clickControl(preview, 'stop'); await wait(650);
    assert.equal(session.status, 'stopped'); assert.deepEqual(commands, ['pause', 'resume', 'stop']);
    deferNextSnapshot = true; await wait(650); assert(releaseSnapshot);
    await ui.webContents.executeJavaScript(`Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()==='Pop out').click()`);
    await wait(400);
    const replacement = BrowserWindow.getAllWindows().find(w => w.id !== ui!.id && w.id !== preview.id);
    assert(replacement, 'preview can reopen while the old request is pending');
    (releaseSnapshot as () => void)(); await wait(650);
    assert.equal(preview.isDestroyed(), true);
    assert.notEqual(await replacement.webContents.executeJavaScript('document.getElementById("title").textContent'), 'Obsolete preview', 'old captures cannot replace the new window');
    assert.equal(replacement.isFocused(), false);
    if (process.platform === 'darwin') assert.equal(replacement.isVisibleOnAllWorkspaces(), true);
    await clickControl(replacement, 'hide'); await wait(100);
    assert(replacement.isDestroyed(), 'Hide closes only the preview'); assert.equal(ui.isDestroyed(), false);
    const image = await ui.webContents.capturePage(); fs.writeFileSync(path.join(directory, 'playground.png'), image.toPNG());
    console.log('PASS: session UI, native bridge authentication, adaptive borderless preview, all Spaces, nonactivation, Fit, Pause/Resume, Stop and Hide.');
    console.log('UI screenshot:', path.join(directory, 'playground.png'));
    host.close(); backend.close(); ui.destroy(); app.exit(0);
  } catch (error) { console.error(error); host.close(); backend.close(); app.exit(1); }
});
