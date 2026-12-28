// Used by analyze.test.mjs: tries to read a file outside the parser package.
import { readFileSync } from 'node:fs';
import os from 'node:os';
import path from 'node:path';

try {
  readFileSync(path.join(os.homedir(), '.gitconfig'));
  console.log('allowed');
} catch (err) {
  console.log(err && err.code === 'ERR_ACCESS_DENIED' ? 'denied' : `other:${err && err.code}`);
}
