import { execFileSync } from 'node:child_process';
import { mkdirSync, readdirSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

if (process.platform !== 'darwin') {
  console.log('Computer Use POC native helper is macOS-only.');
  process.exit(0);
}
const frontend = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const source = path.resolve(frontend, '../native/computer-use');
const output = path.join(frontend, 'native-dist');
mkdirSync(output, { recursive: true });
execFileSync('xcrun', ['swiftc', '-parse-as-library', '-swift-version', '5', '-O',
  '-target', `${process.arch === 'arm64' ? 'arm64' : 'x86_64'}-apple-macosx14.0`,
  ...readdirSync(source).filter(name => name.endsWith('.swift')).map(name => path.join(source, name)),
  '-o', path.join(output, 'clariti-computer-use')], { stdio: 'inherit' });
console.log('Built Clariti native computer-use helper.');
