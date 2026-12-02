import {copyFileSync, lstatSync, mkdirSync, readdirSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const base = import.meta.dirname;
const componentFiles = [
  'style.css', 'health.css', 'model.mjs', 'health.mjs', 'selection.mjs', 'vcf-input.mjs',
  'vcf-pack-reader.mjs', 'intake.html', 'intake.mjs', 'INPUT_FORMAT.md', 'MATRIX_FORMAT.md',
  'public-preview/index.html', 'public-preview/demo.mjs',
];
const examples = ['genotypes.vcf', 'genes.tsv', 'materials.tsv', 'annotation.gff3'];
const publicFiles = componentFiles.map(source => [source, path.basename(source)])
  .concat(examples.map(name => ['examples/' + name, 'examples/' + name]));

export function writeCore37Preview(outDir) {
  const destination = path.join(outDir, 'core37');
  const allowed = new Set(publicFiles.map(([, name]) => name));
  // A reused directory must never carry unregistered files into a public preview.
  function inspect(relative) {
    const folder = path.join(destination, relative);
    const info = lstatSync(folder, {throwIfNoEntry: false});
    if (!info) return;
    if (!info.isDirectory()) throw Error('Expected a public component directory: ' + folder);
    for (const entry of readdirSync(folder, {withFileTypes: true})) {
      const name = relative + entry.name;
      if (name === 'examples' && entry.isDirectory()) inspect('examples/');
      else if (!entry.isFile() || !allowed.has(name)) throw Error('Unexpected public component entry: ' + name);
    }
  }
  inspect('');
  mkdirSync(path.join(destination, 'examples'), {recursive: true});
  for (const [source, name] of publicFiles) {
    copyFileSync(path.join(base, source), path.join(destination, name));
  }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  writeCore37Preview(process.argv[2] || path.join(base, '..', 'docs'));
}
