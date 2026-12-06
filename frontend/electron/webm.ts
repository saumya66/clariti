import fs from 'fs';
import { pipeline } from 'stream/promises';

function vint(data: Buffer, at: number, id = false): { size: number; value: number } {
  const first = data[at];
  if (!first) throw new Error('Invalid WebM header');
  let size = 1, mask = 0x80;
  while (!(first & mask)) { size++; mask >>= 1; }
  if (size > 8 || at + size > data.length) throw new Error('Truncated WebM header');
  let value = id ? first : first & (mask - 1);
  for (let i = 1; i < size; i++) value = value * 256 + data[at + i];
  return { size, value };
}

function element(data: Buffer, at: number) {
  const id = vint(data, at, true);
  const length = vint(data, at + id.size);
  const start = at + id.size + length.size;
  return { id: id.value, start, end: start + length.value,
    sizeAt: at + id.size, sizeWidth: length.size };
}

function sizeBytes(value: number, width: number): Buffer {
  if (value >= 2 ** (7 * width) - 1) throw new Error('WebM metadata is too large');
  const result = Buffer.alloc(width);
  let n = value;
  for (let i = width - 1; i >= 0; i--) { result[i] = n % 256; n = Math.floor(n / 256); }
  result[0] |= 1 << (8 - width);
  return result;
}

/** MediaRecorder writes streaming WebM without a duration. Add it by streaming
 * the file through a tiny updated header, keeping memory independent of size.
 * Chromium's streaming output has an unknown Segment length and no Cues/SeekHead.
 * Reject other layouts rather than corrupting their offsets. */
export async function finalizeWebm(file: string, durationMs: number): Promise<void> {
  const handle = fs.openSync(file, 'r');
  const header = Buffer.alloc(Math.min(65536, fs.fstatSync(handle).size));
  try { fs.readSync(handle, header, 0, header.length, 0); } finally { fs.closeSync(handle); }
  const ebml = element(header, 0);
  const segment = element(header, ebml.end);
  if (ebml.id !== 0x1a45dfa3 || segment.id !== 0x18538067) throw new Error('Invalid WebM');
  const unknownSize = header.subarray(segment.sizeAt, segment.start);
  if (unknownSize[0] !== (2 ** (9 - segment.sizeWidth) - 1) ||
      !unknownSize.subarray(1).every(byte => byte === 255)) throw new Error('Expected streaming WebM');
  let at = segment.start;
  while (at < header.length) {
    const info = element(header, at);
    if (info.id === 0x114d9b74) throw new Error('Indexed WebM cannot be patched');
    if (info.id === 0x1549a966) {
      if (info.end > header.length) throw new Error('WebM Info exceeds header');
      let scale = 1000000;
      for (let pos = info.start; pos < info.end;) {
        const child = element(header, pos);
        if (child.end > info.end) throw new Error('Invalid WebM Info');
        if (child.id === 0x4489) return; // Already finalized.
        if (child.id === 0x2ad7b1) scale = header.readUIntBE(child.start, child.end - child.start);
        pos = child.end;
      }
      const duration = Buffer.alloc(11);
      duration.set([0x44, 0x89, 0x88]);
      duration.writeDoubleBE(durationMs * 1000000 / scale, 3);
      const prefix = Buffer.concat([
        header.subarray(0, info.sizeAt),
        sizeBytes(info.end - info.start + duration.length, info.sizeWidth),
        header.subarray(info.start, info.end), duration,
      ]);
      const temporary = file + '.finalizing';
      try {
        fs.writeFileSync(temporary, prefix, { mode: 0o600 });
        await pipeline(fs.createReadStream(file, { start: info.end }),
          fs.createWriteStream(temporary, { flags: 'a' }));
        fs.renameSync(temporary, file);
      } finally {
        if (fs.existsSync(temporary)) fs.unlinkSync(temporary);
      }
      return;
    }
    if (info.id === 0x1f43b675) break;
    at = info.end;
  }
  throw new Error('WebM Info is missing');
}
