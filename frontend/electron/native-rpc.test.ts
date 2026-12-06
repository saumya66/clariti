import test from 'node:test';
import assert from 'node:assert/strict';
import { EventEmitter } from 'node:events';
import { PassThrough } from 'node:stream';
import type { spawn } from 'node:child_process';
import { NativeRPC } from './native-rpc';

function fixture() {
  const child = Object.assign(new EventEmitter(), {
    stdin: new PassThrough(), stdout: new PassThrough(), stderr: new PassThrough(),
    kill: () => true,
  });
  const requests: any[] = [];
  child.stdin.on('data', data => requests.push(JSON.parse(String(data))));
  const rpc = new NativeRPC(process.execPath, 42, (() => child) as unknown as typeof spawn);
  return { child, requests, rpc };
}

test('correlates concurrent out-of-order JSONL replies, including split chunks', async () => {
  const { child, requests, rpc } = fixture();
  const a = rpc.call('observe', { session_id: 'a' }); const b = rpc.call('status');
  assert.equal(requests.length, 2);
  child.stdout.write('not JSON\n');
  const reply = JSON.stringify({ id: requests[1].id, ok: true, result: 'second' }) + '\n';
  child.stdout.write(reply.slice(0, 12)); child.stdout.write(reply.slice(12));
  child.stdout.write(JSON.stringify({ id: requests[0].id, ok: true, result: 'first' }) + '\n');
  assert.equal((await a as any).result, 'first'); assert.equal((await b as any).result, 'second');
  rpc.close();
});

test('process exit rejects pending input without replaying it', async () => {
  const { child, requests, rpc } = fixture();
  const pending = rpc.call('perform', { action: 'left_click' });
  child.emit('exit', 1);
  await assert.rejects(pending, /exited/);
  assert.equal(requests.length, 1);
  rpc.close();
});

test('close rejects pending calls and closes native stdin for input cleanup', async () => {
  const { child, rpc } = fixture();
  const pending = rpc.call('perform'); rpc.close();
  await assert.rejects(pending, /closed/);
  assert.equal(child.stdin.writableEnded, true);
});
