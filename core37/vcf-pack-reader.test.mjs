import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtempSync, readFileSync, rmSync, writeFileSync, readdirSync, existsSync, mkdirSync} from 'node:fs';
import {tmpdir} from 'node:os';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {execFileSync, spawnSync} from 'node:child_process';
import {createHash, webcrypto} from 'node:crypto';
import {gunzipSync, gzipSync} from 'node:zlib';
import {loadVcfPack} from './vcf-pack-reader.mjs';
import {encodePackFile} from './pack_vcf.mjs';

const root = path.dirname(fileURLToPath(import.meta.url));
const temp = mkdtempSync(path.join(tmpdir(), 'riceflux-pack-'));
let originals;
try {
  const out = path.join(temp, 'matrix');
  execFileSync(process.execPath, [path.join(root, 'pack_vcf.mjs'), '--vcf', path.join(root, 'examples/genotypes.vcf'),
    '--genes', path.join(root, 'examples/genes.tsv'), '--materials', path.join(root, 'examples/materials.tsv'),
    '--gff', path.join(root, 'examples/annotation.gff3'), '--out-dir', out]);
  const provenance = JSON.parse(readFileSync(path.join(out, 'provenance.json')));
  originals = Object.fromEntries(['provenance.json', ...Object.keys(provenance.outputs)].map(name => [name, readFileSync(path.join(out, name))]));
} finally { rmSync(temp, {recursive: true, force: true}); }
const sha = bytes => createHash('sha256').update(bytes).digest('hex');
function fixture({legacy = false, decoded = false} = {}) {
  const files = {...originals};
  const manifest = JSON.parse(files['provenance.json']);
  if (legacy) { manifest.schema = 1; delete manifest.decoded_outputs; }
  function saveManifest() { files['provenance.json'] = Buffer.from(JSON.stringify(manifest)); }
  saveManifest();
  function update(name, value) {
    const bytes = Buffer.from(JSON.stringify(value));
    files[name] = name.endsWith('.gz') ? gzipSync(bytes) : bytes;
    manifest.outputs[name] = sha(files[name]);
    if (manifest.decoded_outputs) manifest.decoded_outputs[name] = sha(bytes);
    saveManifest();
  }
  let calls = [];
  const fetcher = async (url, options) => {
    options.signal?.throwIfAborted();
    const name = url.pathname.replace('/matrix/', '');
    calls.push(name);
    const bytes = files[name];
    return bytes ? new Response(decoded && name.endsWith('.gz') ? gunzipSync(bytes) : bytes) : new Response('', {status: 404});
  };
  return {files, manifest, update, calls, fetcher, load: options => loadVcfPack('http://localhost/matrix/', {fetcher, crypto: webcrypto, ...options})};
}

test('new CLI pack validates catalog/index at startup and axis/details on demand', async () => {
  const f = fixture();
  const pack = await f.load();
  assert.deepEqual(f.calls.sort(), ['provenance.json', 'catalog.json', 'index.json'].sort());
  const panel = pack.source.index().panels[0];
  const axis = await pack.source.axis(panel);
  const rows = await pack.source.detail(panel, 0);
  assert.equal(axis.materials.length, 6);
  assert.equal(rows.length, 6);
  assert.deepEqual(rows.map(row => row[0]), axis.materials.map(row => row[0]));
});

test('v1 compressed-byte SHA remains compatible with normal static hosting', async () => {
  const f = fixture({legacy: true});
  const pack = await f.load();
  assert.equal((await pack.source.axis(pack.source.index().panels[0])).materials.length, 6);
});

test('HTTP transparent gzip decoding validates v2 but gives actionable v1 diagnostic', async () => {
  for (const legacy of [false, true]) {
    const pack = await fixture({legacy, decoded: true}).load();
    const axis = pack.source.axis(pack.source.index().panels[0]);
    if (legacy) await assert.rejects(axis, /Content-Encoding/);
    else assert.equal((await axis).materials.length, 6);
  }
});

test('HTTP non-secure context fails clearly before fetching', async () => {
  const f = fixture();
  await assert.rejects(f.load({crypto: {}}), /HTTPS.*127\.0\.0\.1/);
  assert.equal(f.calls.length, 0);
});

test('catalog and detail content mismatches fail their SHA checks', async () => {
  const f = fixture();
  f.files['catalog.json'] = Buffer.from('{}');
  await assert.rejects(f.load(), /SHA-256.*catalog/);
  const g = fixture();
  const pack = await g.load();
  g.files['vcf/r0.json.gz'] = gzipSync('[]');
  await assert.rejects(pack.source.detail(pack.source.index().panels[0], 0), /SHA-256.*r0/);
});

test('catalog/index version, marker order, rules and panel metadata are checked', async () => {
  for (const change of [index => { index.version = 'future'; }, index => index.markerIds.reverse(),
    index => { index.rules = [{direction: 'favourable'}]; }, index => { index.panels[0].samples++; }]) {
    const f = fixture();
    const index = JSON.parse(f.files['index.json']);
    change(index);
    f.update('index.json', index);
    await assert.rejects(f.load(), /不一致/);
  }
});

test('axis rejects duplicate materials and dictionary code errors even with valid hashes', async () => {
  for (const change of [axis => { axis.materials[1][0] = axis.materials[0][0]; },
    axis => { axis.materials[0][4][0] = -1; }]) {
    const f = fixture();
    const axis = JSON.parse(gunzipSync(f.files['vcf/axis.json.gz']));
    change(axis);
    f.update('vcf/axis.json.gz', axis);
    const pack = await f.load();
    await assert.rejects(pack.source.axis(pack.source.index().panels[0]), /材料轴/);
  }
});

test('detail binds row IDs and column counts to axis and supports retry after failure', async () => {
  const f = fixture();
  const good = JSON.parse(gunzipSync(f.files['vcf/r0.json.gz']));
  const rows = structuredClone(good);
  rows.reverse();
  f.update('vcf/r0.json.gz', rows);
  const pack = await f.load();
  const panel = pack.source.index().panels[0];
  await assert.rejects(pack.source.detail(panel, 0), /材料轴或标记列/);
  // The pinned manifest prevents substituting a different generation during retry.
  f.files['vcf/r0.json.gz'] = gzipSync(JSON.stringify(rows));
  await assert.rejects(pack.source.detail(panel, 1), /分片编号/);
  const g = fixture();
  const next = await g.load();
  const original = g.files['vcf/r0.json.gz'];
  delete g.files['vcf/r0.json.gz'];
  await assert.rejects(next.source.detail(next.source.index().panels[0], 0), /HTTP 404/);
  g.files['vcf/r0.json.gz'] = original;
  assert.equal((await next.source.detail(next.source.index().panels[0], 0)).length, 6);
});

test('aborted loads do not return a new source', async () => {
  const f = fixture();
  const controller = new AbortController();
  controller.abort();
  await assert.rejects(f.load({signal: controller.signal}), {name: 'AbortError'});
  assert.equal(f.calls.length, 0);
});

test('axis retry rereads a temporarily unavailable file and column-width mismatch fails', async () => {
  const f = fixture();
  const pack = await f.load();
  const panel = pack.source.index().panels[0];
  const bytes = f.files['vcf/axis.json.gz'];
  delete f.files['vcf/axis.json.gz'];
  await assert.rejects(pack.source.axis(panel), /HTTP 404/);
  f.files['vcf/axis.json.gz'] = bytes;
  assert.equal((await pack.source.axis(panel)).materials.length, 6);
  const g = fixture();
  const rows = JSON.parse(gunzipSync(g.files['vcf/r0.json.gz']));
  rows[0][1].pop();
  g.update('vcf/r0.json.gz', rows);
  const next = await g.load();
  await assert.rejects(next.source.detail(next.source.index().panels[0], 0), /材料轴或标记列/);
});

test('catalog warning strings survive checked pack loading, absent warnings remain compatible', async () => {
  const f = fixture();
  const catalog = JSON.parse(f.files['catalog.json']);
  catalog.warnings = ['BND 仅保留本地锚点'];
  f.update('catalog.json', catalog);
  assert.deepEqual((await f.load()).warnings, catalog.warnings);
  assert.deepEqual((await fixture({legacy: true}).load()).warnings, []);
});

test('only schema2 permits decoded_outputs for transparently decoded gzip', async () => {
  const f = fixture({decoded: true});
  f.manifest.schema = 1;
  f.files['provenance.json'] = Buffer.from(JSON.stringify(f.manifest));
  const pack = await f.load();
  await assert.rejects(pack.source.axis(pack.source.index().panels[0]), /Content-Encoding/);
});

test('v1 index remains readable with an explicit record-span limitation warning', async () => {
  const f = fixture();
  const index = JSON.parse(f.files['index.json']);
  index.version = 'vcf-input-v1';
  f.update('index.json', index);
  const pack = await f.load();
  assert.match(pack.warnings.join('；'), /历史 vcf-input-v1.*记录级跨度/);
  assert.equal((await pack.source.axis(pack.source.index().panels[0])).materials.length, 6);
});

test('every output encoder, including provenance, enforces the same 24 MiB decoded budget', () => {
  const limit = 24 * 1024 * 1024;
  assert.equal(encodePackFile('catalog.json', 'a'.repeat(limit - 3)).bytes.length, limit);
  for (const [name, compressed] of [['catalog.json', false], ['vcf/r0.json.gz', true], ['provenance.json', false]]) {
    assert.throws(() => encodePackFile(name, 'a'.repeat(limit - 2), compressed), /decoded output exceeds 24 MiB/);
  }
});

test('CLI retains oversized-output partial, releases lock, retries atomically and never replaces existing output', () => {
  const dir = mkdtempSync(path.join(tmpdir(), 'riceflux-pack-publish-'));
  try {
    const out = path.join(dir, 'matrix');
    const vcf = path.join(dir, 'large.vcf');
    const genes = path.join(dir, 'genes.tsv');
    const example = readFileSync(path.join(root, 'examples/genotypes.vcf'), 'utf8');
    const header = example.slice(0, example.indexOf('\nChr1'));
    writeFileSync(vcf, header + '\nChr1\t105\tlarge_insertion\tA\t' + 'G'.repeat(5 * 1024 * 1024) +
      '\t90\tPASS\t.\tGT\t0/0\t1/1\t0/0\t0/1\t./.\t0/0\n');
    writeFileSync(genes, 'gene_id\tassembly\tchrom\tstart_1based\tend_1based\ng\tDEMO1\tChr1\t100\t110\n');
    const invoke = input => spawnSync(process.execPath, [path.join(root, 'pack_vcf.mjs'), '--vcf', input,
      '--genes', genes, '--out-dir', out], {encoding: 'utf8'});
    const failed = invoke(vcf);
    assert.equal(failed.status, 1);
    assert.match(failed.stderr, /r0.json.gz decoded output exceeds 24 MiB/);
    assert.match(failed.stderr, /Partial retained/);
    assert.equal(existsSync(out), false);
    assert.equal(existsSync(out + '.lock'), false);
    const partials = readdirSync(dir).filter(name => name.startsWith('matrix.partial-'));
    assert.equal(partials.length, 1);
    assert.equal(existsSync(path.join(dir, partials[0], 'catalog.json')), true);
    assert.equal(existsSync(path.join(dir, partials[0], 'vcf/r0.json.gz')), false);
    const success = invoke(path.join(root, 'examples/genotypes.vcf'));
    assert.equal(success.status, 0, success.stderr);
    assert.equal(existsSync(path.join(out, 'provenance.json')), true);
    assert.deepEqual(readdirSync(dir).filter(name => name.startsWith('matrix.partial-')), partials);
    const before = readFileSync(path.join(out, 'provenance.json'));
    assert.equal(invoke(vcf).status, 1);
    assert.deepEqual(readFileSync(path.join(out, 'provenance.json')), before);
    rmSync(out, {recursive: true});
    mkdirSync(out);
    assert.equal(invoke(path.join(root, 'examples/genotypes.vcf')).status, 1);
    assert.deepEqual(readdirSync(out), []);
  } finally { rmSync(dir, {recursive: true, force: true}); }
});
