// VCF display packs have their own integrity boundary; frozen Core 37 matrices use health.mjs.
const limit = 24 * 1024 * 1024;
const fail = message => { throw Error(message); };
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const hashPattern = /^[a-f0-9]{64}$/;

async function bounded(stream) {
  if (!stream) fail('展示包响应为空。');
  const reader = stream.getReader();
  const chunks = [];
  let size = 0;
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) break;
      size += value.length;
      if (size > limit) fail('展示包文件或解压内容超过 24 MiB。');
      chunks.push(value);
    }
  } catch (error) {
    await reader.cancel().catch(() => {});
    throw error;
  } finally { reader.releaseLock(); }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.length; }
  return bytes;
}

export async function loadVcfPack(path, {fetcher = globalThis.fetch, signal, crypto = globalThis.crypto} = {}) {
  if (!crypto?.subtle) fail('展示包 SHA-256 校验需要 HTTPS 或 localhost / 127.0.0.1 安全上下文。');
  const base = new URL(path, globalThis.document?.baseURI || 'http://localhost/');
  const digest = async bytes => [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
    .map(value => value.toString(16).padStart(2, '0')).join('');
  async function bytesFor(name) {
    signal?.throwIfAborted();
    const response = await fetcher(new URL(name, base), {signal, cache: 'no-store'});
    if (!response.ok) fail('无法载入 ' + name + '（HTTP ' + response.status + '）。');
    return bounded(response.body);
  }
  const parse = (bytes, name) => {
    try { return JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(bytes)); }
    catch { fail('展示包 JSON 无效：' + name); }
  };
  const provenance = parse(await bytesFor('provenance.json'), 'provenance.json');
  if (!provenance || ![1, 2].includes(provenance.schema) || !provenance.outputs ||
      !Number.isSafeInteger(provenance.samples) || provenance.samples < 1 ||
      !Number.isSafeInteger(provenance.genes) || provenance.genes < 1 || provenance.genes > 250 ||
      provenance.samples * provenance.genes > 120000 ||
      typeof provenance.reference !== 'string') fail('展示包 provenance 版本或元数据无效。');
  async function json(name) {
    if (!hashPattern.test(provenance.outputs[name] || '')) fail('展示包缺少文件哈希：' + name);
    const bytes = await bytesFor(name);
    const gzip = name.endsWith('.gz');
    const compressed = gzip && bytes[0] === 31 && bytes[1] === 139;
    // Fetch can transparently decode Content-Encoding. v1 binds only on-disk gzip bytes.
    const expected = gzip && !compressed
      ? (provenance.schema === 2 ? provenance.decoded_outputs?.[name] : undefined) : provenance.outputs[name];
    if (!hashPattern.test(expected || '')) {
      fail('无法核验传输已解压的 v1 文件：' + name + '；请静态服务移除 Content-Encoding，或用新版 pack_vcf 重建包。');
    }
    if (await digest(bytes) !== expected) fail('展示包 SHA-256 不一致：' + name + '；请刷新或重新生成完整展示包。');
    const decoded = compressed ? await bounded(new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'))) : bytes;
    if (provenance.schema === 2 && (!hashPattern.test(provenance.decoded_outputs?.[name] || '') ||
        await digest(decoded) !== provenance.decoded_outputs[name])) fail('展示包解压内容 SHA-256 不一致：' + name);
    signal?.throwIfAborted();
    return parse(decoded, name);
  }
  const [bundle, index] = await Promise.all([json('catalog.json'), json('index.json')]);
  if (!bundle || !index || !Array.isArray(bundle.catalog) || bundle.catalog.some(gene => !gene || typeof gene !== 'object')) {
    fail('展示包目录或索引结构无效。');
  }
  const ids = bundle.catalog.map(gene => gene.marker_id);
  if (bundle.schema !== 1 || !Array.isArray(ids) || ids.length !== provenance.genes ||
      ids.some(id => typeof id !== 'string' || !id) || new Set(ids).size !== ids.length ||
      bundle.assembly !== provenance.reference || bundle.mapped !== provenance.mapped ||
      !Number.isSafeInteger(bundle.mapped) || bundle.mapped !== bundle.catalog.filter(gene => gene.locus).length ||
      !Number.isSafeInteger(bundle.candidateRecords) || bundle.candidateRecords < 0 ||
      (bundle.warnings !== undefined && (!Array.isArray(bundle.warnings) || bundle.warnings.some(x => typeof x !== 'string'))) ||
      bundle.catalog.some(gene => gene.assembly !== bundle.assembly || !Array.isArray(gene.variants)) ||
      index.schema !== 1 || !['vcf-input-v1', 'vcf-input-v2'].includes(index.version) || !same(index.markerIds, ids) ||
      !Array.isArray(index.rules) || index.rules.length || !Array.isArray(index.panels) || index.panels.length !== 1 ||
      index.panels[0].id !== 'vcf' || index.panels[0].slug !== 'vcf' || index.panels[0].samples !== provenance.samples ||
      !Number.isSafeInteger(index.blockSize) || index.blockSize < 1) fail('展示包目录、索引、版本、方向规则或材料数不一致。');
  const panel = index.panels[0];
  const expectedFiles = ['catalog.json', 'index.json', 'vcf/axis.json.gz',
    ...Array.from({length: Math.ceil(panel.samples / index.blockSize)}, (_, i) => 'vcf/r' + i + '.json.gz')];
  if (!same(Object.keys(provenance.outputs).sort(), expectedFiles.sort())) fail('展示包文件清单与索引不一致。');
  let axisPromise;
  function checkedPanel(value) {
    if (!value || value.id !== panel.id || value.slug !== panel.slug || value.samples !== panel.samples) fail('展示包群体与索引不一致。');
  }
  function axis(value) {
    checkedPanel(value);
    if (!axisPromise) axisPromise = json('vcf/axis.json.gz').then(data => {
      const statuses = new Set(['observed_alt', 'observed_ref', 'partial_calls', 'missing_or_uncovered', 'pending_coordinate']);
      if (!Array.isArray(data.dictionary) || data.dictionary.some(row => !Array.isArray(row) || row.length !== 2 ||
          !statuses.has(row[0]) || typeof row[1] !== 'string') || !Array.isArray(data.phenotypes) || data.phenotypes.length ||
          !Array.isArray(data.materials) || data.materials.length !== panel.samples ||
          data.materials.some(row => !Array.isArray(row) || row.length !== 5 || row.slice(0, 4).some(x => typeof x !== 'string') ||
            !row[0] || !Array.isArray(row[4]) || row[4].length !== ids.length ||
            row[4].some(code => !Number.isInteger(code) || code < 0 || !data.dictionary[code])) ||
          new Set(data.materials.map(row => row[0])).size !== panel.samples) fail('展示包材料轴、调用字典或列序无效。');
      return data;
    }).catch(error => { axisPromise = undefined; throw error; });
    return axisPromise;
  }
  const details = new Map();
  const source = {
    index: () => index, axis,
    async detail(value, block) {
      checkedPanel(value);
      if (!Number.isInteger(block) || block < 0 || block >= Math.ceil(panel.samples / index.blockSize)) fail('展示包分片编号无效。');
      if (!details.has(block)) details.set(block, Promise.all([axis(value), json('vcf/r' + block + '.json.gz')]).then(([data, rows]) => {
        const materials = data.materials.slice(block * index.blockSize, (block + 1) * index.blockSize);
        if (!Array.isArray(rows) || rows.length !== materials.length || rows.some((row, i) =>
          !Array.isArray(row) || row.length !== 3 || row[0] !== materials[i][0] ||
          !Array.isArray(row[1]) || row[1].length !== ids.length || row[1].some(x => typeof x !== 'string') ||
          !Array.isArray(row[2]) || row[2].length)) fail('展示包分片与材料轴或标记列不一致。');
        return rows;
      }).catch(error => { details.delete(block); throw error; }));
      return details.get(block);
    },
  };
  const warnings = [...(bundle.warnings || [])];
  if (index.version === 'vcf-input-v1') warnings.push('历史 vcf-input-v1 展示包按记录级跨度解释；混合 ALT 的跨度和基因归属应使用当前转换器重建核对。');
  return {...bundle, warnings, source};
}
