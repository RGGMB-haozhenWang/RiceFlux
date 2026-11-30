import {readFileSync, mkdirSync, writeFileSync} from 'node:fs';
import path from 'node:path';
import {createHash} from 'node:crypto';
import {parseArgs} from 'node:util';
import {gzipSync, gunzipSync} from 'node:zlib';
import {convertVcf} from './vcf-input.mjs';

const {values} = parseArgs({options: Object.fromEntries(
  ['vcf', 'genes', 'materials', 'gff', 'assembly', 'out-dir'].map(key => [key, {type: 'string'}]))});
if (!values.vcf || !values.genes || !values['out-dir']) {
  process.exitCode = 2;
  console.error('Usage: node pack_vcf.mjs --vcf <file> --genes <TSV> --out-dir <new dir> [--materials <TSV>] [--gff <GFF3>] [--assembly <id>]');
} else {
  const inputHashes = {};
  const limit = 24 * 1024 * 1024;
  function read(key) {
    if (!values[key]) return '';
    const bytes = readFileSync(values[key]);
    if (bytes.length > limit) throw Error(key + ' exceeds the targeted-input size limit');
    inputHashes[key] = createHash('sha256').update(bytes).digest('hex');
    return (bytes[0] === 31 && bytes[1] === 139 ? gunzipSync(bytes, {maxOutputLength: limit}) : bytes).toString('utf8');
  }
  const result = convertVcf({vcf: read('vcf'), genes: read('genes'), materials: read('materials'),
    annotation: read('gff'), assembly: values.assembly});
  const out = path.resolve(values['out-dir']);
  mkdirSync(out);
  mkdirSync(path.join(out, 'vcf'));
  const outputHashes = {};
  function write(name, data, gzip = false) {
    const json = Buffer.from(JSON.stringify(data) + '\n');
    const bytes = gzip ? gzipSync(json) : json;
    writeFileSync(path.join(out, name), bytes, {flag: 'wx'});
    outputHashes[name] = createHash('sha256').update(bytes).digest('hex');
  }
  const catalog = result.catalog.map(gene => ({...gene,
    variants: gene.variants.map(({calls, ...variant}) => variant)}));
  write('catalog.json', {schema: 1, catalog, assembly: result.assembly, mapped: result.mapped, candidateRecords: result.candidateRecords});
  write('index.json', result.index);
  write('vcf/axis.json.gz', result.axis, true);
  for (let i = 0; i < result.raw.length; i += result.index.blockSize) {
    write('vcf/r' + i / result.index.blockSize + '.json.gz', result.raw.slice(i, i + result.index.blockSize), true);
  }
  write('provenance.json', {schema: 1, reference: result.assembly, inputs: inputHashes, outputs: {...outputHashes},
    samples: result.raw.length, genes: catalog.length, mapped: result.mapped});
  console.log(out);
}
