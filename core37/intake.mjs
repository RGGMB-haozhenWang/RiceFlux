import {loadVcfPack} from './vcf-pack-reader.mjs';
import {convertVcf} from './vcf-input.mjs';
import {materialHealth} from './health.mjs';

const byId = id => document.getElementById(id);
const status = byId('vcf-status');
const result = byId('vcf-result');
const geneDialog = byId('vcf-gene');
const limit = 24 * 1024 * 1024;
let current;
let requestId = 0;
let packController;

function beginLoad(message) {
  ++requestId;
  packController?.abort();
  current = undefined;
  result.replaceChildren();
  if (geneDialog.open) geneDialog.close();
  status.textContent = message;
  return requestId;
}

function textNode(tag, text) {
  const item = document.createElement(tag);
  item.textContent = text;
  return item;
}

function bgzfSize(bytes, offset) {
  if (offset + 12 > bytes.length || bytes[offset] !== 31 || bytes[offset + 1] !== 139 ||
      bytes[offset + 2] !== 8 || !(bytes[offset + 3] & 4)) return 0;
  const u16 = i => bytes[i] | (bytes[i + 1] << 8);
  const last = offset + 12 + u16(offset + 10);
  if (last > bytes.length) return 0;
  for (let i = offset + 12; i + 4 <= last;) {
    const size = u16(i + 2);
    if (i + 4 + size > last) return 0;
    if (bytes[i] === 66 && bytes[i + 1] === 67 && size === 2) return u16(i + 4) + 1;
    i += 4 + size;
  }
  return 0;
}

function compressedStream(bytes) {
  const inflate = buffer => new Blob([buffer]).stream().pipeThrough(new DecompressionStream('gzip'));
  if (!bgzfSize(bytes, 0)) return inflate(bytes);
  // Browser gzip streams can reject concatenated members. BGZF records carry each member's byte length.
  let offset = 0;
  return new ReadableStream({
    async pull(controller) {
      if (offset === bytes.length) {
        controller.close();
        return;
      }
      const size = bgzfSize(bytes, offset);
      if (size < 26 || offset + size > bytes.length) throw Error('BGZF 分块长度无效。');
      const block = bytes.subarray(offset, offset + size);
      const end = block.length - 4;
      if (new DataView(block.buffer, block.byteOffset + end, 4).getUint32(0, true) > 65536) {
        throw Error('BGZF 分块的解压尺寸无效。');
      }
      offset += size;
      const expanded = new Uint8Array(await new Response(inflate(block)).arrayBuffer());
      if (expanded.length > 65536) throw Error('BGZF 解压分块超过 64 KiB。');
      controller.enqueue(expanded);
    },
  });
}

async function readFile(id) {
  const file = byId(id).files[0];
  if (!file) return '';
  if (file.size > limit) throw Error('浏览器导入单个文件上限为 24 MiB，请先裁剪数据。');
  const bytes = new Uint8Array(await file.slice(0, 2).arrayBuffer());
  let contents = file.stream();
  if (bytes[0] === 31 && bytes[1] === 139) contents = compressedStream(new Uint8Array(await file.arrayBuffer()));
  let size = 0;
  const bounded = contents.pipeThrough(new TransformStream({
    transform(chunk, controller) {
      size += chunk.length;
      if (size > limit) throw Error('解压内容超过 24 MiB，请先裁剪数据。');
      controller.enqueue(chunk);
    },
  }));
  return new Response(bounded).text();
}

async function load(demo) {
  const buttons = [byId('apply-vcf'), byId('example-vcf')];
  for (const button of buttons) button.disabled = true;
  const token = beginLoad('正在读取输入文件…');
  try {
    let inputs;
    if (demo) {
      inputs = await Promise.all(['genotypes.vcf', 'genes.tsv', 'materials.tsv', 'annotation.gff3'].map(async file => {
        const response = await fetch('./examples/' + file);
        if (!response.ok) throw Error('示例文件读取失败：' + file);
        return response.text();
      }));
    } else {
      inputs = await Promise.all(['vcf-file', 'genes-file', 'materials-file', 'gff-file'].map(readFile));
    }
    const [vcf, genes, materials, annotation] = inputs;
    if (!vcf || !genes) throw Error('请同时选择 VCF 与基因表。');
    const candidate = convertVcf({vcf, genes, materials, annotation, assembly: demo ? '' : byId('assembly').value,
      name: demo ? '虚拟 VCF' : '本地 VCF'});
    if (token === requestId) mountResult(candidate, demo, candidate.axis.materials.length);
  } catch (error) {
    if (token === requestId) status.textContent = error.message;
  } finally {
    for (const button of buttons) button.disabled = false;
  }
}


function mountResult(candidate, demo, count) {
  current = candidate;
  result.replaceChildren();
  materialHealth(result, {catalog: current.catalog, source: current.source,
    markerHref: id => '#gene=' + encodeURIComponent(id), demo, vcfInput: true});
  status.textContent = current.assembly + ' · ' + count + ' 份材料 · ' +
    current.mapped + '/' + current.catalog.length + ' 个基因已关联坐标 · ' + current.candidateRecords + ' 条重叠 VCF 记录' +
    (current.warnings?.length ? ' · 注意：' + current.warnings.join('；') : '');
  showGene();
}

async function loadPack(name) {
  const token = beginLoad('正在校验展示包目录与索引…');
  if (!/^[a-zA-Z0-9_-]+$/.test(name)) {
    status.textContent = '展示包名称只允许字母、数字、下划线或连字符。';
    return;
  }
  packController = new AbortController();
  try {
    const bundle = await loadVcfPack('./' + name + '/', {signal: packController.signal});
    const index = bundle.source.index();
    if (token === requestId) mountResult(bundle, false, index.panels[0].samples);
  } catch (error) {
    if (token !== requestId) return;
    status.textContent = error.message;
    const retry = textNode('button', '重试展示包');
    retry.onclick = () => loadPack(name);
    result.replaceChildren(retry);
  }
}

function showGene() {
  if (!current || !location.hash.startsWith('#gene=')) return;
  let id;
  try { id = decodeURIComponent(location.hash.slice(6)); } catch { return; }
  const gene = current.catalog.find(item => item.marker_id === id);
  if (!gene) return;
  byId('vcf-gene-title').textContent = gene.name;
  byId('gene-locus').textContent = [id, gene.assembly, gene.locus
    ? gene.locus.chrom + ':' + gene.locus.start + '–' + gene.locus.end + ' · ' + gene.locus.basis
    : '等待同组装坐标'].join(' · ');
  const container = byId('gene-variants');
  if (!gene.variants.length) {
    container.replaceChildren(textNode('p', gene.locus ? '区段内无重叠 VCF 记录。' : '可在基因表补坐标，或提供 GFF3。'));
  } else {
    const wrap = document.createElement('div');
    wrap.className = 'table-scroll';
    const table = document.createElement('table');
    table.createTHead().insertRow().append(...['坐标', 'REF', 'ALT', '类型', 'FILTER'].map(label => textNode('th', label)));
    const rows = table.createTBody();
    for (const variant of gene.variants) {
      rows.insertRow().append(...[variant.chrom + ':' + variant.position + '–' + variant.end,
        variant.ref, variant.alt, variant.type, variant.filter].map(label => textNode('td', label)));
    }
    wrap.append(table);
    container.replaceChildren(wrap);
  }
  if (!geneDialog.open) geneDialog.showModal();
}

byId('apply-vcf').onclick = () => load(false);
byId('example-vcf').onclick = () => load(true);
byId('close-gene').onclick = () => geneDialog.close();
geneDialog.addEventListener('close', () => history.replaceState(null, '', location.pathname + location.search));
window.addEventListener('hashchange', showGene);
const pack = new URLSearchParams(location.search).get('dataset');
if (pack) loadPack(pack);
else load(true);
