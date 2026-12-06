import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { finalizeWebm } from './webm';

test('finalizes a streaming video without changing captured frame bytes', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'clariti-webm-'));
  const file = path.join(dir, 'video.webm');
  // EBML, unknown-length segment, Info containing TimecodeScale, then a Cluster.
  const prefix = Buffer.from('1a45dfa3801853806701ffffffffffffff1549a966872ad7b1830f4240', 'hex');
  const frames = Buffer.from('1f43b67585a383010203', 'hex');
  fs.writeFileSync(file, Buffer.concat([prefix, frames]));
  try {
    await finalizeWebm(file, 5432);
    const result = fs.readFileSync(file);
    const duration = result.indexOf(Buffer.from('448988', 'hex'));
    assert.equal(result.readDoubleBE(duration + 3), 5432);
    assert.deepEqual(result.subarray(-frames.length), frames);
    assert.equal(result.length, prefix.length + frames.length + 11);
    await finalizeWebm(file, 9999);
    assert.deepEqual(fs.readFileSync(file), result, 'finalization is idempotent');
    assert.equal(fs.existsSync(file + '.finalizing'), false);
  } finally { fs.rmSync(dir, { recursive: true }); }
});

test('rejects corrupt input and leaves the original file intact', async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'clariti-webm-'));
  const file = path.join(dir, 'video.webm');
  const original = Buffer.from('not a video');
  fs.writeFileSync(file, original);
  try {
    await assert.rejects(() => finalizeWebm(file, 1000));
    assert.deepEqual(fs.readFileSync(file), original);
  } finally { fs.rmSync(dir, { recursive: true }); }
});
