import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createScreenPermissionRequest } from './screen-permission';

test('missing access actually requests consent, once per launch', () => {
  const requests: boolean[] = [];
  const request = createScreenPermissionRequest({ platform: 'darwin', granted: () => false,
    request: openSettings => { requests.push(openSettings); } });
  assert.equal(request(), false);
  assert.deepEqual(requests, [false]);
  request();
  assert.deepEqual(requests, [false], 'recording attempts do not repeatedly prompt');
  request(true);
  assert.deepEqual(requests, [false, true], 'explicit recovery opens Settings');
});

test('request returns permission state after asking, rather than assuming consent', () => {
  let granted = false;
  const request = createScreenPermissionRequest({ platform: 'darwin', granted: () => granted,
    request: () => { granted = true; } });
  assert.equal(request(), true);
});

test('granted access and other platforms never request macOS permission', () => {
  for (const [platform, granted] of [['darwin', true], ['win32', false]] as const) {
    const request = createScreenPermissionRequest({ platform, granted: () => granted,
      request: () => { throw new Error('must not request consent'); } });
    assert.equal(request(), true);
  }
});
