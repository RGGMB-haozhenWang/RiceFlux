import {readFileSync, mkdirSync, writeFileSync, mkdtempSync, lstatSync, renameSync, unlinkSync} from 'node:fs';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {parseArgs} from 'node:util';
import {gzipSync, gunzipSync} from 'node:zlib';
import {convertVcf} from './vcf-input.mjs';

const limit = 24 * 1024 * 1024;
export function encodePackFile(name, data, gzip = false) {
  const json = Buffer.from(JSON.stringify(data) + '\n');
  if (json.length > limit) throw Error(name + ' decoded output exceeds 24 MiB; reduce the targeted inputs');
  const bytes = gzip ? gzipSync(json) : json;
  if (bytes.length > limit) throw Error(name + ' stored output exceeds 24 MiB; reduce the targeted inputs');
  return {json, bytes};
}

function main() {
  const {values} = parseArgs({options: Object.fromEntries(
    ['vcf', 'genes', 'materials', 'gff', 'assembly', 'out-dir'].map(key => [key, {type: 'string'}]))});
  if (!values.vcf || !values.genes || !values['out-dir']) {
    process.exitCode = 2;
    console.error('Usage: node pack_vcf.mjs --vcf <file> --genes <TSV> --out-dir <new dir> [--materials <TSV>] [--gff <GFF3>] [--assembly <id>]');
    return;
  }
  const out = path.resolve(values['out-dir']);
  const assertNewOutput = () => {
    try { lstatSync(out); } catch (error) { if (error.code === 'ENOENT') return; throw error; }
    throw Error('Output already exists; choose a new directory: ' + out);
  };
  assertNewOutput();
  const lock = out + '.lock';
  writeFileSync(lock, JSON.stringify({pid: process.pid, created: new Date().toISOString(), output: out}) + '\n', {flag: 'wx'});
  let partial;
  try {
    assertNewOutput();
    partial = mkdtempSync(out + '.partial-');
    const inputHashes = {};
    function read(key) {
      if (!values[key]) return '';
      const bytes = readFileSync(values[key]);
      if (bytes.length > limit) throw Error(key + ' exceeds the targeted-input size limit');
      inputHashes[key] = createHash('sha256').update(bytes).digest('hex');
      return (bytes[0] === 31 && bytes[1] === 139 ? gunzipSync(bytes, {maxOutputLength: limit}) : bytes).toString('utf8');
    }
    const result = convertVcf({vcf: read('vcf'), genes: read('genes'), materials: read('materials'),
      annotation: read('gff'), assembly: values.assembly});
    mkdirSync(path.join(partial, 'vcf'));
    const outputHashes = {};
    const decodedHashes = {};
    function write(name, data, gzip = false) {
      const {json, bytes} = encodePackFile(name, data, gzip);
      writeFileSync(path.join(partial, name), bytes, {flag: 'wx'});
      outputHashes[name] = createHash('sha256').update(bytes).digest('hex');
      decodedHashes[name] = createHash('sha256').update(json).digest('hex');
    }
    const catalog = result.catalog.map(gene => ({...gene,
      variants: gene.variants.map(({calls, ...variant}) => variant)}));
    write('catalog.json', {schema: 1, catalog, assembly: result.assembly, mapped: result.mapped, candidateRecords: result.candidateRecords,
      ...(result.warnings?.length ? {warnings: result.warnings} : {})});
    write('index.json', result.index);
    write('vcf/axis.json.gz', result.axis, true);
    for (let i = 0; i < result.raw.length; i += result.index.blockSize) {
      write('vcf/r' + i / result.index.blockSize + '.json.gz', result.raw.slice(i, i + result.index.blockSize), true);
    }
    write('provenance.json', {schema: 2, reference: result.assembly, inputs: inputHashes, outputs: {...outputHashes}, decoded_outputs: {...decodedHashes},
      samples: result.raw.length, genes: catalog.length, mapped: result.mapped});
    assertNewOutput();
    renameSync(partial, out);
    partial = undefined;
    console.log(out);
  } catch (error) {
    if (partial) error.message += '\nPartial retained for inspection: ' + partial;
    throw error;
  } finally { unlinkSync(lock); }
}

if (process.argv[1] && path.resolve(process.argv[1]) === fileURLToPath(import.meta.url)) {
  try { main(); } catch (error) { console.error(error.message); process.exitCode = 1; }
}
