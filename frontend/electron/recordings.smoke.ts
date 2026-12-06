/** Native smoke test, run with Electron after bundling. Uses only its own fixture
 * window and an isolated temporary userData directory; never runs an AI request. */
import { app, BrowserWindow, desktopCapturer, ipcMain, systemPreferences } from 'electron';
import fs from 'fs';
import os from 'os';
import path from 'path';
import assert from 'assert/strict';
import { initializeRecordings } from './recordings';

const replayDirectory = process.argv.find(arg => arg.startsWith('--replay-dir='))?.slice('--replay-dir='.length);
if (replayDirectory && !path.basename(replayDirectory).startsWith('clariti-recording-smoke-')) throw new Error('Use only a smoke-test directory');
const directory = replayDirectory || fs.mkdtempSync(path.join(os.tmpdir(), 'clariti-recording-smoke-'));
app.setPath('userData', directory);
const wait = (ms: number) => new Promise(resolve => setTimeout(resolve, ms));

app.whenReady().then(async () => {
  try {
    console.log('Screen capture permission:', systemPreferences.getMediaAccessStatus('screen'));
    if (process.platform === 'darwin') {
      const permissions = require('node-mac-permissions') as typeof import('node-mac-permissions');
      console.log('Native permission module:', permissions.getAuthStatus('screen'));
    }
    const fixture = new BrowserWindow({ width: 400, height: 720, title: 'Clariti recording fixture',
      webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, nodeIntegration: false } });
    const bridge = await initializeRecordings(id => id === fixture.webContents.id);
    await fixture.loadURL('data:text/html,' + encodeURIComponent('<h1>Clariti recording fixture</h1><p id="counter"></p><script>setInterval(()=>document.querySelector("p").textContent=Date.now(),100)</script>'));
    if (replayDirectory) {
      const saved = await fixture.webContents.executeJavaScript('window.electronAPI.listRecordings({ ownerId: "smoke", runId: "partial-run" })');
      assert.ok(saved[0]?.playbackUrl, 'recording survives restarting the Electron process');
      const duration = await fixture.webContents.executeJavaScript(`new Promise((resolve, reject) => {
        const video = document.createElement('video'); document.body.append(video);
        video.onloadedmetadata = () => resolve(video.duration);
        video.onerror = () => reject(new Error('Saved video failed to decode after restart'));
        video.src = ${JSON.stringify(saved[0].playbackUrl)};
      })`);
      assert.ok(Number.isFinite(duration) && duration > 0);
      console.log('PASS: persisted local recording plays after restarting Electron, without cloud access.');
      app.exit(0); return;
    }
    const sources = await desktopCapturer.getSources({ types: ['window'] });
    const source = sources.find(item => item.name === 'Clariti recording fixture');
    assert.ok(source, 'fixture window appears in capture sources');
    const call = async (route: string, body: unknown, authorized = true) => {
      const response = await fetch(`http://127.0.0.1:${bridge.port}/${route}`, {
        method: 'POST', headers: { Authorization: authorized ? `Bearer ${bridge.token}` : 'invalid' }, body: JSON.stringify(body),
      });
      return { status: response.status, data: await response.json() as any };
    };
    assert.equal((await call('start', {}, false)).status, 403);
    const result = await call('start', { ownerId: 'smoke', featureId: 'feature', runId: 'run', testId: 'test', windowId: source.id.split(':')[1] });
    console.log('Recording startup:', JSON.stringify(result.data));
    assert.equal(result.data.status, 'recording', result.data.error);
    await wait(1400);
    await call('mark', { id: result.data.id, stepNumber: 1, timestamp: new Date().toISOString() });
    fixture.setPosition(100, 100);
    fixture.setSize(450, 780);
    await wait(1400);
    await call('stop', { id: result.data.id });
    const recordings = await fixture.webContents.executeJavaScript('window.electronAPI.listRecordings({ ownerId: "smoke", runId: "run" })');
    assert.equal(recordings.length, 1);
    assert.equal(recordings[0].status, 'ready', recordings[0].error);
    assert.ok(recordings[0].sizeBytes > 1000);
    assert.ok(recordings[0].markers[0].offsetMs > 0);
    const url = recordings[0].playbackUrl;
    const playback = await fixture.webContents.executeJavaScript(`new Promise((resolve, reject) => {
      const video = document.createElement('video'); video.controls = true; document.body.append(video);
      video.onerror = () => reject(new Error('Video decoding failed: ' + (video.error && video.error.message)));
      video.onloadedmetadata = () => {
        const duration = video.duration;
        video.onseeked = () => resolve({ duration, at: video.currentTime });
        video.currentTime = 1;
      };
      video.src = ${JSON.stringify(url)};
    })`);
    assert.ok(Number.isFinite(playback.duration) && playback.duration >= 2);
    assert.equal(playback.at, 1);
    const otherOwner = await fixture.webContents.executeJavaScript('window.electronAPI.listRecordings({ ownerId: "someone-else", runId: "run" })');
    assert.equal(otherOwner.length, 0);
    console.log('PASS: recording, moved/resized window, local playback, seeking, markers, owner separation.');
    console.log('Smoke artifacts:', directory);
    const invalid = await call('start', { ownerId: 'smoke', featureId: 'feature', runId: 'invalid-run', testId: 'invalid-test', windowId: '999999999' });
    assert.equal(invalid.data.status, 'unavailable');
    const interrupted = await call('start', { ownerId: 'smoke', featureId: 'feature', runId: 'partial-run', testId: 'partial-test', windowId: source.id.split(':')[1] });
    assert.equal(interrupted.data.status, 'recording');
    await wait(1500);
    // An old stop command must not accidentally stop the next test's recording.
    await call('stop', { id: result.data.id });
    console.log('PASS: unavailable window, partial recording, idempotent stop.');
    // UI fixture intentionally simulates missing consent without changing TCC.
    ipcMain.handle('check-permissions', () => ({ screen_recording: false, accessibility: true }));
    fixture.setSize(1100, 850);
    await fixture.loadFile(path.join(__dirname, '../electron/recordings-preview.html'));
    const css = fs.readdirSync(path.join(__dirname, '../dist/assets')).find(name => name.endsWith('.css'));
    await fixture.webContents.executeJavaScript(`{
      const link = document.createElement('link'); link.rel = 'stylesheet';
      link.href = ${JSON.stringify('file://' + path.join(__dirname, '../dist/assets', css!))};
      document.head.append(link);
    }`);
    await wait(1200);
    assert.equal(await fixture.webContents.executeJavaScript('document.body.dataset.playable'), 'true');
    const collapsed = await fixture.webContents.executeJavaScript(`{
      const panel = document.querySelector('section[aria-label="Test recording"]');
      ({ expanded: panel.querySelector('button[aria-controls]').getAttribute('aria-expanded'), height: panel.getBoundingClientRect().height });
    }`);
    assert.equal(collapsed.expanded, 'false');
    assert.ok(collapsed.height < 90, 'collapsed recording is a compact row');
    const layout = await fixture.webContents.executeJavaScript(`{
      const banner = document.querySelector('[aria-label="Screen Recording permission"]').getBoundingClientRect();
      const sidebar = document.querySelector('[data-slot="sidebar-container"]').getBoundingClientRect();
      ({ bannerLeft: banner.left, sidebarRight: sidebar.right,
        blink: getComputedStyle(document.querySelector('.recording-indicator')).animationName });
    }`);
    assert.ok(layout.bannerLeft >= layout.sidebarRight, 'permission banner does not run underneath sidebar');
    assert.equal(layout.blink, 'recording-blink');
    fs.writeFileSync(path.join(directory, 'evidence-collapsed.png'), (await fixture.webContents.capturePage()).toPNG());
    await fixture.webContents.executeJavaScript('document.querySelector(\'section[aria-label="Test recording"] button[aria-controls]\').click()');
    await wait(200);
    assert.equal(await fixture.webContents.executeJavaScript('document.querySelector(\'section[aria-label="Test recording"] button[aria-controls]\').getAttribute("aria-expanded")'), 'true');
    await fixture.webContents.executeJavaScript(`{
      const speed = document.querySelector('select'); speed.value = '2'; speed.dispatchEvent(new Event('change', { bubbles: true }));
    }`);
    assert.equal(await fixture.webContents.executeJavaScript('document.querySelector("video").playbackRate'), 2);
    await fixture.webContents.executeJavaScript('document.querySelector("video").play()');
    await wait(300);
    assert.ok(await fixture.webContents.executeJavaScript('document.querySelector("video").currentTime > 0.1'), 'saved video actually plays');
    await fixture.webContents.executeJavaScript('document.querySelector(\'[aria-label="Open recording for Test test"]\').click()');
    await wait(500);
    assert.equal(await fixture.webContents.executeJavaScript('document.querySelectorAll("video").length'), 2);
    const panelImage = await fixture.webContents.capturePage();
    fs.writeFileSync(path.join(directory, 'evidence-panel.png'), panelImage.toPNG());
    console.log('PASS: React evidence panel loads the saved recording and changes playback speed.');
    console.log('PASS: local recordings library opens a saved video without a cloud run.');
    await fixture.webContents.executeJavaScript('document.querySelector(\'section[aria-label="Test recording"] button[aria-controls]\').click()');
    assert.equal(await fixture.webContents.executeJavaScript('document.querySelector("video").paused'), true);
    await fixture.webContents.executeJavaScript('document.querySelector("#watch-step").click()');
    await wait(200);
    assert.equal(await fixture.webContents.executeJavaScript('document.querySelector(\'section[aria-label="Test recording"] button[aria-controls]\').getAttribute("aria-expanded")'), 'true');
    await fixture.webContents.executeJavaScript('document.querySelector(\'[data-sidebar="trigger"]\').click()');
    await wait(300);
    const collapsedSidebar = await fixture.webContents.executeJavaScript(`{
      const banner = document.querySelector('[aria-label="Screen Recording permission"]').getBoundingClientRect();
      const sidebar = document.querySelector('[data-slot="sidebar-container"]').getBoundingClientRect();
      ({ bannerLeft: banner.left, sidebarRight: sidebar.right });
    }`);
    assert.ok(collapsedSidebar.bannerLeft >= collapsedSidebar.sidebarRight, 'banner follows the collapsed sidebar');
    await call('stop', { id: interrupted.data.id, partial: true });
    const partial = await fixture.webContents.executeJavaScript('window.electronAPI.listRecordings({ ownerId: "smoke", runId: "partial-run" })');
    assert.equal(partial[0].status, 'partial');
    assert.ok(partial[0].playbackUrl);
    console.log('PASS: collapsed/expanded recording, blinking live indicator, and banner layout with expanded/collapsed sidebar.');

    // Exercise the real execution route. Its nested flex layout previously made
    // the activity log shrink; a standalone player fixture could not detect it.
    fixture.webContents.session.webRequest.onBeforeRequest({ urls: ['http://*/*', 'https://*/*'] },
      (details, callback) => callback({ cancel: /^https?:/.test(details.url) }));
    await fixture.loadFile(path.join(__dirname, '../electron/execution-preview.html'), {
      hash: '/app/execute?featureId=feature&projectId=project&runId=run&featureName=Regression%20suite',
    });
    await fixture.webContents.insertCSS(fs.readFileSync(path.join(__dirname, '../dist/assets', css!), 'utf8'));
    for (let attempt = 0; attempt < 40; attempt++) {
      if (await fixture.webContents.executeJavaScript('Boolean(document.querySelector(\'[data-testid="activity-log-section"]\') && document.querySelector(\'section[aria-label="Test recording"] button[aria-controls]\'))')) break;
      await wait(100);
    }
    await wait(300);
    const measurements = `(() => {
      const root = document.querySelector('[data-testid="execution-content"]');
      const log = document.querySelector('[data-testid="activity-log-section"]');
      const recording = document.querySelector('section[aria-label="Test recording"]');
      const toggle = recording.querySelector('button[aria-controls]');
      return { expanded: toggle.getAttribute('aria-expanded'), recordingHeight: recording.getBoundingClientRect().height,
        logHeight: log.getBoundingClientRect().height,
        contentDisplay: getComputedStyle(root).display, contentOverflow: getComputedStyle(root).overflowY,
        logOffset: log.getBoundingClientRect().top - root.getBoundingClientRect().top + root.scrollTop };
    })()`;
    const before = await fixture.webContents.executeJavaScript(measurements);
    assert.equal(before.expanded, 'false', 'real execution route starts with recording collapsed');
    assert.equal(before.contentDisplay, 'block');
    assert.equal(before.contentOverflow, 'auto', 'production CSS is applied');
    assert.equal(await fixture.webContents.executeJavaScript(`(() => {
      const entries = document.querySelector('[data-testid="activity-log-entries"]');
      return entries.scrollHeight <= entries.clientHeight + 1;
    })()`), true, 'all activity entries occupy their full height without a nested scrollbar');
    assert.ok(before.recordingHeight < 90);
    fs.writeFileSync(path.join(directory, 'execution-collapsed.png'), (await fixture.webContents.capturePage()).toPNG());
    await fixture.webContents.executeJavaScript('document.querySelector(\'section[aria-label="Test recording"] button[aria-controls]\').click()');
    await wait(300);
    const after = await fixture.webContents.executeJavaScript(measurements);
    console.log('Execution layout measurements:', { before, after });
    assert.equal(after.expanded, 'true');
    assert.ok(after.recordingHeight > before.recordingHeight + 200);
    assert.ok(Math.abs(after.logHeight - before.logHeight) < 1, 'activity log height stays unchanged');
    assert.ok(Math.abs((after.logOffset - before.logOffset) - (after.recordingHeight - before.recordingHeight)) < 2,
      'activity log moves down by the full recording expansion');
    fs.writeFileSync(path.join(directory, 'execution-expanded.png'), (await fixture.webContents.capturePage()).toPNG());
    await fixture.webContents.executeJavaScript(`Array.from(document.querySelectorAll('button')).find(button => button.textContent.includes('Other flow')).click()`);
    await wait(100);
    assert.equal((await fixture.webContents.executeJavaScript(measurements)).expanded, 'false');
    await fixture.webContents.executeJavaScript(`Array.from(document.querySelectorAll('button')).find(button => button.textContent.includes('Checkout flow')).click()`);
    await wait(200);
    assert.equal((await fixture.webContents.executeJavaScript(measurements)).expanded, 'false', 'switching tests resets the player to collapsed');
    console.log('PASS: real execution route defaults closed, resets on test switch, and moves the activity log down without shrinking it.', { before, after });

    await fixture.webContents.executeJavaScript(`window.electronAPI.deleteRecording({ ownerId: "smoke", id: ${JSON.stringify(result.data.id)} })`);
    const afterDelete = await fixture.webContents.executeJavaScript('window.electronAPI.listRecordings({ ownerId: "smoke", runId: "run" })');
    assert.equal(afterDelete.length, 0);
    console.log('PASS: local deletion.');
    app.exit(0);
  } catch (error) {
    console.error(error);
    console.log('Smoke artifacts:', directory);
    app.exit(1);
  }
});
