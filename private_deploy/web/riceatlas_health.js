// Public panel observations are read from the already released, content-addressed assets.
export const coreSetId = 'riceatlas-gs3';
const geneId = 'Os03g0407400';
const markerId = 'Chr03:16733441';
const phenotypeId = 'env_CR';
const assembly = 'IRGSP-1.0/MSU7';
const version = '2026-11-20.1';
const literatureURL = 'https://doi.org/10.1534/genetics.109.103002';
const panelURL = 'https://doi.org/10.1016/j.molp.2025.03.007';
const manifestPath = 'rice6044-v2/manifest.json';
const manifestHash = 'f1a6b5a50d1d163e5d91f95bfcd35fe13f0e983dccec7fddeeb3d814e6af4425';
const referenceHash = '0380df7aad2927314cff16928ca98f765eb2cb130bc2b81353869b36607bf3bf';

export const catalog = {
  core_sets: [{ id: coreSetId, name: 'RiceAtlas 公开参考 · GS3', genes: [{ gene_id: geneId, name: 'GS3' }] }],
  materials: ['D1', 'D106', 'D1209', 'S1080'].map(sample_id => ({ sample_id, core_set: coreSetId, name: sample_id })),
};
const requireValue = (condition, message) => { if (!condition) throw Error('RiceAtlas: ' + message); };
const missing = value => value === '' || value === '.' || value === 'NA';
const decoder = new TextDecoder('utf-8', { fatal: true });
const encoder = new TextEncoder();
const hashAvailable = () => Boolean(globalThis.crypto?.subtle);

async function checkHash(bytes, expected) {
  requireValue(/^[a-f0-9]{64}$/.test(expected), '无效 SHA-256');
  // Intranet HTTP lacks SubtleCrypto; report that limitation instead of claiming verification.
  if (!hashAvailable()) return 'unavailable_in_insecure_context';
  const digest = await globalThis.crypto.subtle.digest('SHA-256', bytes);
  const actual = [...new Uint8Array(digest)].map(n => n.toString(16).padStart(2, '0')).join('');
  requireValue(actual === expected, '来源哈希不匹配');
  return 'verified';
}
async function read(path, expectedHash, expectedBytes, records) {
  const url = new URL('./datasets/' + path, import.meta.url);
  const response = await fetch(url);
  requireValue(response.ok, '来源读取失败 (' + response.status + '): ' + path);
  let bytes = new Uint8Array(await response.arrayBuffer());
  if (bytes[0] === 31 && bytes[1] === 139) {
    requireValue(typeof DecompressionStream === 'function', '浏览器不支持 gzip 解压');
    bytes = new Uint8Array(await new Response(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer());
  }
  requireValue(bytes.length === expectedBytes, '来源长度不匹配: ' + path);
  const status = await checkHash(bytes, expectedHash);
  records.push({ path: './datasets/' + path, sha256: expectedHash, bytes: expectedBytes, sha256_status: status, hash_scope: 'decompressed_bytes' });
  return bytes;
}
function table(text, required, label) {
  requireValue(typeof text === 'string', '缺少输入表: ' + label);
  const lines = text.replace(/^\uFEFF/, '').replace(/\r\n?/g, '\n').split('\n');
  while (lines.at(-1) === '') lines.pop();
  const fields = (lines.shift() || '').split('\t');
  requireValue(fields.every(Boolean) && new Set(fields).size === fields.length && required.every(key => fields.includes(key)), label + ' 表头无效');
  const rows = lines.map((line, i) => {
    const values = line.split('\t');
    requireValue(values.length === fields.length, label + ' 列数不匹配: ' + (i + 2));
    return Object.fromEntries(fields.map((key, j) => [key, values[j]]));
  });
  return { fields, rows };
}
function unique(rows, key, label) {
  const values = rows.map(row => row[key]);
  requireValue(values.every(value => value && !missing(value)) && new Set(values).size === values.length, label + ' ID 缺失或重复');
}
function validRef(ref) {
  return ref && /^[a-f0-9]{64}$/.test(ref.sha256) && Number.isSafeInteger(ref.bytes) && ref.bytes >= 0;
}
const unpackCall = code => [code % 5, Math.floor(code / 5)].map(index => index === 4 ? null : index);
let loading;
async function load() {
  const records = [];
  const manifest = JSON.parse(decoder.decode(await read(manifestPath, manifestHash, 38471, records)));
  requireValue(manifest.schema === 'RiceFlux tables 1.0' && manifest.id === 'rice6044' && manifest.version === version && manifest.assembly === assembly && manifest.genotype_evidence === 'G_chip', '发布身份或参考组装不兼容');
  requireValue(manifest.packed?.schema === 'RiceFlux packed 1.0' && validRef(manifest.packed.axes) && Array.isArray(manifest.packed.blocks), '分片清单无效');
  const ref = manifest.packed.axes;
  const [texts, reference] = await Promise.all([
    read('blobs/' + ref.sha256 + '.gz', ref.sha256, ref.bytes, records).then(bytes => JSON.parse(decoder.decode(bytes))),
    read('reference.json.gz', referenceHash, 1838191, records).then(bytes => JSON.parse(decoder.decode(bytes))),
  ]);
  const tableHashes = [];
  for (const key of ['samples', 'variants', 'environments', 'phenotypes']) {
    requireValue(typeof texts[key] === 'string', '轴分片缺表: ' + key);
    tableHashes.push({ table: key, sha256: manifest.sha256?.[key], sha256_status: await checkHash(encoder.encode(texts[key]), manifest.sha256?.[key]) });
  }
  const samples = table(texts.samples, ['sample_id', 'name'], 'samples').rows;
  const variants = table(texts.variants, ['marker_id', 'gene_id', 'chr', 'position', 'ref', 'alt'], 'variants').rows;
  const environments = table(texts.environments, ['environment_id', 'trait_id', 'trait_name', 'unit', 'assay', 'site', 'year'], 'environments').rows;
  for (const [rows, key, label] of [[samples, 'sample_id', 'samples'], [variants, 'marker_id', 'variants'], [environments, 'environment_id', 'environments']]) {
    unique(rows, key, label);
    requireValue(rows.length === manifest.counts?.[label], label + ' 数量不匹配');
  }
  const sampleIndex = new Map(samples.map((sample, i) => [sample.sample_id, i]));
  const byMarker = new Map(variants.map(marker => [marker.marker_id, marker]));
  const marker = byMarker.get(markerId);
  requireValue(marker?.gene_id === geneId && marker.chr === 'Chr3' && marker.position === '16733441' && marker.ref === 'G' && marker.alt === 'T', 'GS3 位点身份不匹配');
  const genes = reference.genes?.filter(gene => gene.id === geneId);
  requireValue(genes?.length === 1, '参考基因 ID 无法唯一匹配');
  const gene = genes[0];
  requireValue(gene.name === 'GS3' && gene.assembly === 'IRGSP-1.0' && gene.chromosome === marker.chr && gene.strand === '-' && gene.gene_start <= Number(marker.position) && gene.gene_end >= Number(marker.position) && gene.variants?.some(v => v.id === markerId && v.ref === marker.ref && v.alt === marker.alt && v.pos === Number(marker.position)), '参考模型与 GS3 位点冲突');
  requireValue(gene.records?.some(row => row.components?.length === 1 && row.components[0].pos === Number(marker.position) && row.components[0].ref === marker.ref && row.components[0].state === marker.alt && row.sources?.includes(literatureURL)), 'GS3 功能事件定义不匹配');
  const seen = new Set();
  let targetBlock;
  for (const block of manifest.packed.blocks) {
    requireValue(validRef(block) && Array.isArray(block.markers) && block.markers.length > 0 && block.bytes === block.markers.length * samples.length, '分型分片维度不匹配');
    for (const id of block.markers) {
      requireValue(byMarker.has(id) && !seen.has(id), '未知或重复的分片位点');
      seen.add(id);
      if (id === markerId) targetBlock = block;
    }
  }
  requireValue(seen.size === variants.length && targetBlock, '分片位点覆盖不完整');
  const bytes = await read('blobs/' + targetBlock.sha256 + '.gz', targetBlock.sha256, targetBlock.bytes, records);
  for (const [i, id] of targetBlock.markers.entries()) {
    const m = byMarker.get(id), count = 1 + (missing(m.alt) ? 0 : m.alt.split(',').length);
    requireValue(count <= 4, '等位维度无效');
    const column = bytes.subarray(i * samples.length, (i + 1) * samples.length);
    requireValue(column.every(code => code < 25 && unpackCall(code).every(a => a === null || a < count)), '分型等位编码无效');
  }
  const columnStart = targetBlock.markers.indexOf(markerId) * samples.length;
  const column = bytes.subarray(columnStart, columnStart + samples.length);
  const phenotypes = table(texts.phenotypes, ['sample_id'], 'phenotypes');
  unique(phenotypes.rows, 'sample_id', 'phenotypes');
  requireValue(phenotypes.fields[0] === 'sample_id' && phenotypes.fields.length === environments.length + 1 && environments.every(env => phenotypes.fields.includes(env.environment_id)), '表型环境轴不匹配');
  const phenotypeIndex = new Map();
  for (const row of phenotypes.rows) {
    requireValue(sampleIndex.has(row.sample_id), '表型含未知样本');
    const values = {};
    for (const key of phenotypes.fields.slice(1)) {
      const value = row[key].trim();
      requireValue(missing(value) || /^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(value) && Number.isFinite(Number(value)), '表型值无效');
      values[key] = missing(value) ? null : Number(value);
    }
    phenotypeIndex.set(row.sample_id, values);
  }
  return { manifest, samples, sampleIndex, marker, gene, environments, phenotypeIndex, column, records, tableHashes };
}
function dataset() {
  if (!loading) loading = load().catch(error => { loading = undefined; throw error; });
  return loading;
}

export async function report(sampleId) {
  requireValue(typeof sampleId === 'string' && sampleId.length > 0 && sampleId.length <= 200 && !/[\x00-\x1f]/.test(sampleId), '样本 ID 无效');
  const data = await dataset();
  const ordinal = data.sampleIndex.get(sampleId);
  requireValue(ordinal !== undefined, '未找到完全匹配的公开样本 ID');
  const sample = data.samples[ordinal];
  const pair = unpackCall(data.column[ordinal]);
  const alleles = [data.marker.ref, data.marker.alt];
  const gt = pair.map(index => index === null ? '.' : index).join('/');
  const baseCall = pair.map(index => index === null ? '.' : alleles[index]).join('/');
  const status = pair.includes(null) ? 'unknown' : pair.includes(1) ? 'carrier' : 'reference';
  const phenotypes = data.environments.filter(env => env.environment_id === phenotypeId).map(env => ({
    ...env, value: data.phenotypeIndex.get(sampleId)?.[env.environment_id] ?? null,
  }));
  requireValue(phenotypes.length === 1 && phenotypes[0].trait_id === 'length' && phenotypes[0].unit === 'mm', '粒长验证端点不匹配');
  const evidence = [{
    type: 'literature_genotype', scope: 'functional_event_definition',
    finding: 'GS3 编码链 C165A 提前终止事件对应 MSU7 正链 G>T，原研究以互补实验验证粒长功能。',
    source: 'GS3 allelic variation study (2009); DOI 10.1534/genetics.109.103002', url: literatureURL,
  }];
  for (const phenotype of phenotypes.filter(row => row.value !== null)) evidence.push({
    type: 'phenotype', scope: 'raw_measured_target_phenotype',
    finding: `${sampleId} · ${phenotype.environment_id} · ${phenotype.trait_name} ${phenotype.value} ${phenotype.unit} · ${phenotype.site} ${phenotype.year}`,
    source: 'RiceAtlas 2025; rice6044 ' + version + '; exact sample_id join', url: panelURL,
  });
  return {
    schema: 'riceflux.target-calls.v1', kind: 'riceatlas_reference', core_set: coreSetId,
    sample_id: sampleId, name: sample.name, assembly,
    genes: [{
      gene_id: geneId, name: data.gene.name, chrom: data.marker.chr, strand: data.gene.strand,
      start_1based: data.gene.gene_start, end_1based: data.gene.gene_end,
      variants: [{ marker_id: markerId, position: Number(data.marker.position), ref: data.marker.ref, alt: data.marker.alt,
        gt, base_call: baseCall, dp: null, gq: null, genotype_evidence: data.manifest.genotype_evidence,
        observation: pair.includes(null) ? 'missing_or_partial' : status === 'reference' ? 'explicit_reference' : 'target_allele_observed' }],
      haplotypes: [{ haplotype: 'GS3 C165A', trait: '粒长', function: '编码链提前终止；文献粒长功能事件', direction: 'increase', status,
        scope: 'single_typed_event', phased: false }],
      phenotypes, evidence_items: evidence,
    }],
    provenance: {
      kind: 'riceatlas_reference', source_release: { id: data.manifest.id, version: data.manifest.version, source: data.manifest.source, assembly },
      genotype_evidence: data.manifest.genotype_evidence, join: 'exact sample_id; source sample-axis ordinal',
      assets: data.records.map(row => ({ ...row })), source_tables: data.tableHashes.map(row => ({ ...row })),
      hash_verification: hashAvailable() ? 'verified_sha256' : 'unavailable_in_insecure_context',
      hash_note: hashAvailable() ? 'SHA-256 verified against pinned release and decompressed-byte hashes.' : '当前 HTTP 环境没有 WebCrypto；已核对长度、轴、位点与等位编码，未执行 SHA-256。请用 HTTPS 或 localhost 完成哈希核验。',
      scope: 'Public RiceAtlas panel observation at one literature-defined GS3 event; not a private material call or a certification of individual function.',
      missing_policy: 'Missing or partial genotype remains unknown; absent phenotype remains null; no DP/GQ imputed.',
    },
  };
}
