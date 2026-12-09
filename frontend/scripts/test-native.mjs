import { execFileSync } from 'node:child_process';
import { mkdtempSync, rmSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

if (process.platform !== 'darwin') {
  console.log('Native capture tests require macOS.');
  process.exit(0);
}
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const directory = mkdtempSync(path.join(os.tmpdir(), 'clariti-native-tests-'));
const binary = path.join(directory, 'capture-tests');
try {
  execFileSync('xcrun', ['swiftc', '-parse-as-library', '-swift-version', '5',
    '-target', `${process.arch === 'arm64' ? 'arm64' : 'x86_64'}-apple-macosx14.0`,
    ...['native/computer-use/Support.swift', 'native/computer-use/WindowCapture.swift',
      'native/tests/CaptureGeometryTests.swift'].map(file => path.join(root, file)),
    '-o', binary], { stdio: 'inherit' });
  execFileSync(binary, { stdio: 'inherit' });
} finally {
  rmSync(directory, { recursive: true, force: true });
}
