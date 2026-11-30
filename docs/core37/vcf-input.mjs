import {parseTsv} from './model.mjs';

const fixed = ['#CHROM', 'POS', 'ID', 'REF', 'ALT', 'QUAL', 'FILTER', 'INFO', 'FORMAT'];
const placeholder = new Set(['.', '*', '<NON_REF>', '<*>']);
const positive = value => /^[1-9]\d*$/.test(value ?? '') && Number.isSafeInteger(Number(value));
const chromKey = name => /^(?:chr)?0*([1-9]|1[0-2])$/i.test(name) ? String(Number(name.replace(/^chr/i, ''))) : name;
const referenceKey = value => {
  const name = value.trim().split(/[\/\\]/).at(-1);
  if (/(?:^|[_.-])(?:msu[-_.]?7|osa1[-_.]?r7)(?:[_.-]|$)/i.test(name)) return 'msu7';
  if (/(?:^|[_.-])irgsp[-_.]?1[_.]0(?:[_.-]|$)/i.test(name)) return 'irgsp1.0';
  return name.replace(/\.(?:fasta|fa|fna)(?:\.gz)?$/i, '').toLowerCase();
};

function uniqueRows(text, key) {
  const rows = parseTsv(text, [key]);
  const result = new Map();
  for (const row of rows) {
    const id = row[key];
    if (!id || id === '.' || id !== id.trim() || result.has(id)) throw Error('重复或无效的 ' + key + '：' + id);
    result.set(id, row);
  }
  return result;
}

function readAnnotation(text, assembly, requested) {
  const found = new Map();
  for (const line of text.split(/\r?\n/)) {
    const build = line.match(/^##genome-build\s+.*?(\S+)\s*$/)?.[1];
    if (build && referenceKey(build) !== referenceKey(assembly)) throw Error('GFF3 参考组装与 VCF 不一致。');
    if (!line || line.startsWith('#')) continue;
    const [chrom, , feature, start, end, , strand, , attributes] = line.split('\t');
    if (feature !== 'gene') continue;
    const ids = new Set((attributes || '').split(';').flatMap(item => {
      const found = item.match(/^(?:ID|gene_id)=(.+)$/)?.[1];
      if (!found) return [];
      const id = decodeURIComponent(found);
      return [id, id.replace(/^gene:/, '')];
    }));
    for (const id of ids) {
      if (!requested.has(id)) continue;
      const previous = found.get(id);
      const key = [chrom, start, end, strand].join('\t');
      if (previous && previous.key !== key) throw Error('GFF3 存在多个基因区段：' + id);
      found.set(id, {chrom, start_1based: start, end_1based: end, strand, key});
    }
  }
  return found;
}

function variantType(ref, alt) {
  if (/[\[\]]|^\.|\.$/.test(alt)) return 'BND';
  if (alt.startsWith('<')) return alt.slice(1, -1);
  if (ref.length !== alt.length) return Math.abs(ref.length - alt.length) >= 50 ? 'PAV 候选' : 'InDel';
  return ref.length === 1 ? 'SNP' : 'MNP';
}

function observedCall(field, gtIndex, ftIndex, alt) {
  const tokens = field.split(':');
  const gt = tokens[gtIndex] ?? '.';
  const ft = tokens[ftIndex] ?? '.';
  if (!/^[\/|]?(?:\d+|\.)(?:[/|](?:\d+|\.))*$/.test(gt)) throw Error('VCF 中存在无法解析的 GT：' + gt);
  const alleles = gt.replace(/^[\/|]/, '').split(/[/|]/);
  if (alleles.some(a => a !== '.' && (!Number.isSafeInteger(Number(a)) || Number(a) > alt.length))) {
    throw Error('VCF 的 GT 等位索引超出 ALT 清单：' + gt);
  }
  const complete = ['PASS', '.'].includes(ft) && alleles.every(a => a !== '.' && (Number(a) === 0 || !placeholder.has(alt[Number(a) - 1])));
  return {gt, ft, complete, alternative: complete && alleles.some(a => Number(a) > 0)};
}

export function convertVcf({vcf, genes, materials = '', annotation = '', assembly: explicit = '', name = '导入 VCF'}) {
  const geneRows = uniqueRows(genes, 'gene_id');
  if (!geneRows.size || geneRows.size > 250) throw Error('请提供 1–250 个唯一 gene_id。');
  const lines = vcf.replace(/^\uFEFF/, '').split(/\r?\n/);
  if (!/^##fileformat=VCFv4\.[0-5]$/.test(lines[0])) throw Error('需要 VCF 4.x 文本。');
  const head = lines.findIndex(line => line.startsWith('#CHROM\t'));
  if (head < 0) throw Error('VCF 缺少 #CHROM 表头。');
  const header = lines[head].split('\t');
  const samples = header.slice(9);
  if (fixed.some((value, i) => header[i] !== value) || !samples.length ||
      samples.some(id => !id || id === '.' || id !== id.trim()) || new Set(samples).size !== samples.length) throw Error('VCF 需要 FORMAT 和唯一的样本编号。');
  if (samples.length * geneRows.size > 120_000) throw Error('样本 × 基因超过 120,000 个单元格，请先缩小输入。');
  const references = lines.slice(1, head).filter(line => line.startsWith('##reference=')).map(line => line.slice(12).trim()).filter(Boolean);
  const assembly = explicit.trim() || references[0];
  if (!assembly) throw Error('请填写已确认的参考组装。');
  if (references.some(reference => referenceKey(reference) !== referenceKey(assembly))) throw Error('VCF 参考组装与所填组装不一致。');
  const attributes = materials ? uniqueRows(materials, 'sample_id') : new Map();
  const knownSamples = new Set(samples);
  if ([...attributes.keys()].some(id => !knownSamples.has(id))) throw Error('材料表包含 VCF 中不存在的 sample_id。请核对编号。');
  const contigs = new Map();
  const contigLengths = new Map();
  function register(chrom) {
    const key = chromKey(chrom);
    if (contigs.has(key) && contigs.get(key) !== chrom) throw Error('同一染色体有多个 VCF 命名：' + contigs.get(key) + ' / ' + chrom);
    contigs.set(key, chrom);
  }
  for (const line of lines.slice(1, head)) {
    const chrom = line.match(/^##contig=<ID=([^,>]+)/)?.[1];
    if (!chrom) continue;
    register(chrom);
    const length = line.match(/,length=(\d+)(?:,|>)/i)?.[1];
    if (length) contigLengths.set(chromKey(chrom), Number(length));
  }
  const gff = annotation ? readAnnotation(annotation, assembly, geneRows) : new Map();
  const byChrom = new Map();
  const catalog = [...geneRows].map(([id, row]) => {
    if (row.assembly && referenceKey(row.assembly) !== referenceKey(assembly)) throw Error(id + ' 的参考组装与 VCF 不一致。');
    const explicit = [row.chrom, row.start_1based, row.end_1based].some(Boolean);
    const locus = explicit ? row : gff.get(id);
    if (locus && (!locus.chrom || !positive(locus.start_1based) || !positive(locus.end_1based) ||
        Number(locus.end_1based) < Number(locus.start_1based))) throw Error(id + ' 需要完整且有效的 1-based 闭区间。');
    const item = {
      marker_id: id, name: row.name || id, trait: row.trait || '未登记性状', assembly,
      locus: locus ? {chrom: locus.chrom, start: Number(locus.start_1based), end: Number(locus.end_1based),
        basis: explicit ? '基因表区段' : 'GFF3 gene 记录', strand: locus.strand || ''} : null,
      variants: [], search: [id, row.name, row.trait, locus?.chrom].filter(Boolean).join(' ').toLowerCase(),
    };
    if (item.locus) {
      const key = chromKey(locus.chrom);
      if (contigLengths.has(key) && item.locus.end > contigLengths.get(key)) throw Error(id + ' 的区段超过 VCF 声明的染色体长度。');
      if (!byChrom.has(key)) byChrom.set(key, []);
      byChrom.get(key).push(item);
    }
    return item;
  });

  let candidateRecords = 0;
  let callBudget = 0;
  for (const [i, line] of lines.slice(head + 1).entries()) {
    if (!line) continue;
    const row = line.split('\t');
    const [chrom, pos, id, ref, altText, , filter, info, format] = row;
    if (row.length !== header.length || !chrom || !positive(pos) || !/^[ACGTN]+$/i.test(ref)) {
      throw Error('VCF 第 ' + (head + i + 2) + ' 行列数、参考碱基或坐标有误。');
    }
    register(chrom);
    const key = chromKey(chrom);
    const alt = altText.split(',');
    if (alt.every(value => placeholder.has(value))) continue;
    const alternates = alt.filter(value => !placeholder.has(value));
    if (alternates.some(value => !value)) throw Error('VCF ALT 含空等位。');
    const symbols = alternates.map(value => variantType(ref, value));
    const position = Number(pos);
    const end = symbols.includes('BND') ? position : Math.max(position + ref.length - 1,
      Number(info.match(/(?:^|;)END=(\d+)(?:;|$)/)?.[1] || 0));
    if (!Number.isSafeInteger(end) || end > (contigLengths.get(key) ?? Infinity)) throw Error('VCF 记录跨度超出参考染色体：' + chrom + ':' + pos);
    const targets = (byChrom.get(key) || []).filter(gene => gene.locus.start <= end && gene.locus.end >= position);
    if (!targets.length) continue;
    callBudget += targets.length * samples.length;
    if (callBudget > 200_000) throw Error('关联的基因 × 位点 × 样本记录过多。请先做区域或样本子集。');
    candidateRecords++;
    const fields = format.split(':');
    const gtIndex = fields.indexOf('GT'), ftIndex = fields.indexOf('FT');
    const calls = row.slice(9).map(field => observedCall(field, gtIndex, ftIndex, alt));
    const variant = {chrom, position, end, id, ref, alt: altText, filter, type: [...new Set(symbols)].join(' / '),
      passes: gtIndex >= 0 && ['PASS', '.'].includes(filter), calls};
    for (const gene of targets) gene.variants.push(variant);
  }

  const dictionary = [], indices = new Map();
  const raw = [];
  const matrix = samples.map((sample, i) => {
    const all = [];
    const row = catalog.map(gene => {
      const passing = gene.variants.filter(variant => variant.passes);
      const observed = passing.filter(variant => variant.calls[i].complete);
      const alternate = observed.filter(variant => variant.calls[i].alternative);
      const status = !gene.locus ? 'pending_coordinate' : !observed.length ? 'missing_or_uncovered'
        : observed.length < passing.length ? 'partial_calls' : alternate.length ? 'observed_alt' : 'observed_ref';
      const summary = !gene.locus ? '等待同组装坐标' : !gene.variants.length ? '无重叠变异记录'
        : '可用 ' + observed.length + '/' + passing.length + ' · ALT ' + alternate.length + ' · 排除 ' + (gene.variants.length - passing.length);
      const key = JSON.stringify([status, summary]);
      if (!indices.has(key)) {
        indices.set(key, dictionary.length);
        dictionary.push([status, summary]);
      }
      all.push(gene.variants.map(variant => {
        const call = variant.calls[i];
        return variant.chrom + ':' + variant.position + ' ' + variant.ref + '>' + variant.alt +
          ' [' + variant.type + '] GT=' + call.gt + ' FILTER=' + variant.filter + ' FT=' + call.ft;
      }).join(' | '));
      return indices.get(key);
    });
    raw.push([sample, all, []]);
    const metadata = attributes.get(sample);
    return [sample, metadata?.name || sample, metadata?.group || '', metadata?.name_zh || '', row];
  });
  const panel = {id: 'vcf', slug: 'vcf', name, samples: samples.length};
  const index = {schema: 1, markerIds: catalog.map(gene => gene.marker_id), panels: [panel], rules: [], blockSize: 96, version: 'vcf-input-v1'};
  const axis = {dictionary, materials: matrix, phenotypes: []};
  const mapped = catalog.filter(gene => gene.locus).length;
  return {
    assembly, catalog, index, axis, raw, candidateRecords, mapped,
    source: {index: () => index, axis: () => axis, detail: (_, block) => raw.slice(block * index.blockSize, (block + 1) * index.blockSize)},
  };
}
