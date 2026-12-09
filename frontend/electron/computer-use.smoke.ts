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
const windowInfo = { id: '42', pid: process.pid, title: 'Isolated UI fixture', app_name: 'Fixture', bundle_id: 'fixture', bounds: { left: 0, top: 0, width: 640, height: 480 } };
const frame = { window: windowInfo, image: 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', width: 640, height: 480, cursor: { x: 100, y: 100 } };
const session = { id: '00000000-0000-4000-8000-000000000001', status: 'completed', phase: 'Mocked task completed', window: windowInfo, frame, question: null, turns: 1, max_turns: 60, activity: [{ id: 'step', label: 'Click', success: true, timestamp: 0 }], messages: [{ role: 'assistant', text: 'Mocked inference completed the UI smoke check.' }] };
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));
let created: any;

app.whenReady().then(async () => {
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
    assert.match(await preview.webContents.executeJavaScript('document.body.innerText'), /Mocked task completed/);
    // Portrait app captures must fit without pushing Pause/Stop outside the window.
    frame.width = 400; frame.height = 900;
    await wait(650);
    assert.equal(await preview.webContents.executeJavaScript(`(() => {
      const screen=document.getElementById('screen').getBoundingClientRect();
      const stop=document.getElementById('stop').getBoundingClientRect();
      return screen.bottom<=stop.top && stop.bottom<=innerHeight;
    })()`), true);
    const image = await ui.webContents.capturePage(); fs.writeFileSync(path.join(directory, 'playground.png'), image.toPNG());
    console.log('PASS: playground route, selection, instruction submission, session token, native bridge authentication, floating preview, and completion UI.');
    console.log('UI screenshot:', path.join(directory, 'playground.png'));
    host.close(); backend.close(); ui.destroy(); app.exit(0);
  } catch (error) { console.error(error); host.close(); backend.close(); app.exit(1); }
});
