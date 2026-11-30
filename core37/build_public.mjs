import {copyFileSync, mkdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const base = import.meta.dirname;

// Keep the public entry independent from all data directories.
export function writeCore37Preview(outDir) {
  const destination = path.join(outDir, 'core37');
  mkdirSync(destination, {recursive: true});
  for (const name of ['style.css', 'health.css', 'model.mjs', 'health.mjs', 'public-preview/index.html', 'public-preview/demo.mjs']) {
    copyFileSync(path.join(base, name), path.join(destination, path.basename(name)));
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  writeCore37Preview(process.argv[2] || path.join(base, '..', 'docs'));
}
