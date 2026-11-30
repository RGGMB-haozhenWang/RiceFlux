import {copyFileSync, mkdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const base = import.meta.dirname;

// Keep the public entry independent from all data directories.
export function writeCore37Preview(outDir) {
  const destination = path.join(outDir, 'core37');
  mkdirSync(destination, {recursive: true});
  for (const name of ['style.css', 'health.css', 'model.mjs', 'health.mjs', 'selection.mjs', 'vcf-input.mjs',
    'intake.html', 'intake.mjs', 'INPUT_FORMAT.md', 'MATRIX_FORMAT.md', 'public-preview/index.html', 'public-preview/demo.mjs']) {
    copyFileSync(path.join(base, name), path.join(destination, path.basename(name)));
  }
  const examples = path.join(destination, 'examples');
  mkdirSync(examples, {recursive: true});
  for (const name of ['genotypes.vcf', 'genes.tsv', 'materials.tsv', 'annotation.gff3']) {
    copyFileSync(path.join(base, 'examples', name), path.join(examples, name));
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  writeCore37Preview(process.argv[2] || path.join(base, '..', 'docs'));
}
