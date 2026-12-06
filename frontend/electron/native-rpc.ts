import { spawn, type ChildProcessWithoutNullStreams } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';

/** JSONL native transport. No Electron, model, session, or UI dependencies. */
export class NativeRPC {
  private child: ChildProcessWithoutNullStreams | null = null;
  private pending = new Map<string, { resolve: (value: unknown) => void; reject: (reason: Error) => void; timer: ReturnType<typeof setTimeout> }>();
  constructor(private binary: string, private hostPid: number, private spawnProcess: typeof spawn = spawn) {}

  private start() {
    if (this.child) return this.child;
    if (!existsSync(this.binary)) throw new Error('Native helper is missing. Run npm run build:native in frontend, then reopen Clariti.');
    const child = this.spawnProcess(this.binary, [], { env: { ...process.env, CLARITI_HOST_PID: String(this.hostPid) }, stdio: 'pipe' });
    this.child = child;
    let buffer = '';
    child.stdout.setEncoding('utf8');
    child.stdout.on('data', (chunk: string) => {
      buffer += chunk;
      if (buffer.length > 12 * 1024 * 1024) { this.close(); return; }
      let end: number;
      while ((end = buffer.indexOf('\n')) >= 0) {
        const line = buffer.slice(0, end); buffer = buffer.slice(end + 1);
        try {
          const response = JSON.parse(line);
          const pending = this.pending.get(response.id);
          if (pending) { clearTimeout(pending.timer); this.pending.delete(response.id); pending.resolve(response); }
        } catch { /* Non-protocol native output is never interpreted as a result. */ }
      }
    });
    child.stderr.on('data', (chunk: Buffer) => console.warn('[computer-use native]', chunk.toString().slice(0, 1000)));
    const failed = (error: Error) => {
      if (this.child !== child) return;
      this.child = null;
      for (const item of this.pending.values()) { clearTimeout(item.timer); item.reject(error); }
      this.pending.clear();
    };
    child.on('error', failed);
    child.stdin.on('error', failed);
    child.on('exit', () => failed(new Error('The native controller exited. Start a new session.')));
    return child;
  }

  call(method: string, params: Record<string, unknown> = {}): Promise<unknown> {
    const child = this.start(); const id = randomUUID();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.pending.delete(id); reject(new Error('Native command timed out. Stop the task before retrying.')); }, 25_000);
      this.pending.set(id, { resolve, reject, timer });
      child.stdin.write(JSON.stringify({ id, method, params }) + '\n', error => {
        if (error) { clearTimeout(timer); this.pending.delete(id); reject(error); }
      });
    });
  }

  close() {
    const child = this.child;
    child?.stdin.end(); // Native EOF handler releases any held input.
    setTimeout(() => child?.kill(), 1000).unref();
    for (const item of this.pending.values()) { clearTimeout(item.timer); item.reject(new Error('Native controller closed.')); }
    this.pending.clear(); this.child = null;
  }
}
