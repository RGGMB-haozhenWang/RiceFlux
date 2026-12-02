// One shared position can describe several markers without identifying any donor allele.
export const scanModes = new Set(['scan', 'scan_extended']);
export const populations = [
  ['identified_n', '已识别定义', 'defined'],
  ['partial_definition_n', '部分组成', 'partial'],
  ['supporting_only_n', '来源支持', 'support'],
  ['unphased_heterozygous_n', '未定相杂合', 'hetero'],
  ['other_observed_allele_n', '其他观测等位', 'other'],
  ['missing_or_uncovered_n', '缺失或未覆盖', 'missing'],
  ['unidentifiable_n', '目标不可判', 'unidentifiable'],
];

// Frozen summaries combined these states; only a per-call axis can split them.
export function populationEntries(row) {
  return populations.filter(([key]) => key !== 'unidentifiable_n' || row[key] !== undefined)
    .map(entry => entry[0] === 'missing_or_uncovered_n' && row.unidentifiable_n === undefined
      ? [entry[0], '缺失 / 未覆盖或目标不可判（旧版合并）', entry[2]] : entry);
}

export function summarizeAxis(axis, markerIds) {
  const counts = markerIds.map(() => Object.fromEntries(populations.map(([key]) => [key, 0])));
  for (const material of axis.materials) {
    if (material[4]?.length !== markerIds.length) throw Error('矩阵标记轴不完整。');
    material[4].forEach((code, i) => {
      const key = axis.dictionary[code]?.[0] + '_n';
      if (!(key in counts[i])) throw Error('未知矩阵调用状态。');
      counts[i][key]++;
    });
  }
  return new Map(markerIds.map((id, i) => [id, {roster_n: axis.materials.length, ...counts[i]}]));
}

export function reconcilePopulationRows(catalog, panelId, axis, markerIds) {
  const counts = summarizeAxis(axis, markerIds);
  const updates = catalog.map(marker => {
    const row = marker.calls.find(item => item.panel === panelId);
    const actual = counts.get(marker.marker_id);
    if (!row || !actual || Number(row.roster_n) !== actual.roster_n || populationEntries(row).some(([key]) =>
      Number(row[key]) !== (key === 'missing_or_uncovered_n' && row.unidentifiable_n === undefined
        ? actual[key] + actual.unidentifiable_n : actual[key]))) throw Error('矩阵与冻结群体汇总不一致。');
    return [row, actual];
  });
  for (const [row, actual] of updates) Object.assign(row, actual, {count_basis: 'matrix_axis'});
}

export const regionLabels = {
  gene_model: '基因体', reference_candidate: '参考锚点', mapped_interval: '定位区间',
  qtl_interval: 'QTL 区间', cluster_span: '基因簇', linked_event: '报道位点',
  upstream_2kb: '5′ 上游', downstream_2kb: '3′ 下游',
  upstream_2to5kb: '5′ 远端', downstream_2to5kb: '3′ 远端',
  donor_sequence: '供体序列', unlocated: '待定位',
};
export const roleLabels = {
  literature_component: '文献组成', prior_candidate: '先验候选', source_label_only: '来源标签',
  regional_candidate: '区段候选',
};
const importFields = [
  'marker_id', 'chrom', 'pos_1based', 'ref', 'alt', 'all_alts', 'alt_index',
  'variant_type', 'pav_candidate', 'filter', 'evidence_role', 'evidence_priority',
  'fav_gt', 'unfav_gt', 'fav_dp', 'unfav_dp', 'fav_gq', 'unfav_gq',
  'parent_contrast', 'allele_separates', 'record_key', 'confirmation_needed', 'region_ids',
];
const contrastKinds = new Set([
  'different_homozygotes', 'different_haploid', 'different_with_heterozygosity',
  'same_alleles', 'missing_or_partial', 'ploidy_mismatch',
]);

export function parseTsv(text, required = []) {
  const lines = text.replace(/^\uFEFF/, '').trimEnd().split(/\r?\n/);
  const fields = lines.shift().split('\t');
  if (new Set(fields).size !== fields.length || required.some(key => !fields.includes(key))) {
    throw Error('表头缺少必需列或包含重复字段。');
  }
  return lines.filter(Boolean).map((line, index) => {
    const values = line.split('\t');
    if (values.length > fields.length) throw Error('第 ' + (index + 2) + ' 行含额外字段。');
    return Object.fromEntries(fields.map((key, i) => [key, (values[i] ?? '').replace(/^"(.*)"$/, (_, cell) => cell.replaceAll('""', '"'))]));
  });
}

function byMarker(rows) {
  const map = new Map();
  for (const row of rows) {
    if (!map.has(row.marker_id)) map.set(row.marker_id, []);
    map.get(row.marker_id).push(row);
  }
  return map;
}

export function coordinate(row) {
  return /^\d+$/.test(row.start_1based) && /^\d+$/.test(row.end_1based) &&
    Number(row.start_1based) >= 1 && Number(row.end_1based) >= Number(row.start_1based);
}

export function makeCatalog(members, regions, events, panels, phenotypes, candidates, anchors) {
  const axes = [regions, events, panels, phenotypes, candidates, anchors].map(byMarker);
  const lociById = new Map(regions.map(row => [row.region_id, row]));
  const candidateKeys = new Set(candidates.map(row => row.marker_id + '/' + row.candidate_id));
  const ids = new Set(members.map(row => row.marker_id));
  if (members.length !== 37 || ids.size !== 37 || lociById.size !== regions.length ||
      new Set(events.map(row => row.event_id)).size !== events.length || candidateKeys.size !== candidates.length ||
      axes.some(map => [...map.keys()].some(id => !ids.has(id)))) {
    throw Error('核心库的标记、区段、群体或证据轴不完整。');
  }
  for (const row of [...candidates, ...anchors]) {
    if (row.query_mode === 'pending' && !row.core_region_id) continue;
    const region = lociById.get(row.core_region_id);
    if (!candidateKeys.has(row.marker_id + '/' + row.candidate_id) ||
        region?.marker_id !== row.marker_id || region.assembly !== (row.assembly || row.reference) ||
        region.chrom !== row.chrom || region.start_1based !== row.start_1based || region.end_1based !== row.end_1based ||
        (row.query_mode && region.query_mode !== row.query_mode)) {
      throw Error('独立候选或引物锚点与区段 ID 不一致。');
    }
  }
  return members.map(member => {
    const [loci, known, calls, observations, hypothesis, assays] = axes.map(map => map.get(member.marker_id) ?? []);
    if (!loci.some(row => row.query_mode === 'scan' && row.assembly === 'MSU7') || calls.length !== 3 || new Set(calls.map(row => row.panel)).size !== 3 ||
        calls.some(row => !['3K', '6044', 'RiceNavi'].includes(row.panel) || !/^[1-9]\d*$/.test(row.roster_n) ||
          populationEntries(row).some(([key]) => !/^\d+$/.test(row[key])) ||
          populationEntries(row).reduce((n, [key]) => n + Number(row[key]), 0) !== Number(row.roster_n))) {
      throw Error(member.marker + ' 的区段或群体汇总未通过校验。');
    }
    const identityPending = loci.some(row => row.query_mode === 'needs_marker_identity');
    const chroms = [...new Set(loci.filter(coordinate).map(row => row.chrom).filter(chrom => /^Chr\d+$/.test(chrom)))];
    const search = [member.marker, member.marker_id, member.trait, member.aliases,
      ...loci.map(row => row.anchor_or_boundary), ...known.map(row => row.component_ids),
      ...hypothesis.map(row => row.candidate_id), ...assays.map(row => row.assay_id)].join(' ').toLowerCase();
    return {...member, loci, known, calls, observations, hypothesis, assays, identityPending, chroms, search,
      name: member.marker === 'Pizt' ? 'Piz-t' : member.marker};
  });
}

export function filterCatalog(catalog, query, trait, chromosome) {
  const tokens = query.trim().toLowerCase().replaceAll('piz-t', 'pizt').split(/\s+/).filter(Boolean);
  return catalog.filter(marker => tokens.every(token => marker.search.includes(token)) &&
    (!trait || marker.trait === trait) && (!chromosome || marker.chroms.includes(chromosome) ||
      (chromosome === 'unlocated' && marker.identityPending)));
}

export function regionAxes(loci) {
  const groups = new Map();
  for (const row of loci.filter(coordinate)) {
    const key = row.assembly + ' · ' + row.chrom;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(row);
  }
  return [...groups].sort(([a], [b]) => Number(b.startsWith('MSU7')) - Number(a.startsWith('MSU7')));
}

export function sourceHref(value) {
  const source = value.trim();
  if (/^10\.\d{4,9}\/\S+$/.test(source)) return 'https://doi.org/' + source;
  try {
    const url = new URL(source);
    return url.protocol === 'https:' || url.protocol === 'http:' ? url.href : '';
  } catch {
    return '';
  }
}

export function parentRows(text, preflight, receipt, catalog, shortlistOnly) {
  const parents = preflight?.parents;
  const selectedTable = shortlistOnly ? 'marker_shortlist.txt' : 'variant_candidates.txt';
  if (receipt?.status !== 'complete' || receipt?.marker_rows !== 37 ||
      !receipt?.output_files?.includes(selectedTable) || !Array.isArray(parents) || parents.length !== 2 ||
      parents.some(id => typeof id !== 'string' || !id.trim()) || parents[0] === parents[1] ||
      !['header_declares_MSU7', 'user_confirmed_MSU7'].includes(preflight.assembly_basis)) {
    throw Error('结果目录缺少完整运行凭据、MSU7 核验信息或双亲编号。');
  }
  const rows = parseTsv(text, importFields);
  const loci = new Map(catalog.map(marker => [marker.marker_id, new Map(
    marker.loci.filter(row => scanModes.has(row.query_mode)).map(row => [row.region_id, row.chrom]))]));
  for (const row of rows) {
    const axis = loci.get(row.marker_id);
    const altIndex = Number(row.alt_index);
    const alleles = row.all_alts.split(',');
    if (!axis || !row.region_ids || row.region_ids.split('|').some(id => axis.get(id) !== row.chrom) ||
        !/^[1-9]\d*$/.test(row.pos_1based) || !Number.isInteger(altIndex) || alleles[altIndex - 1] !== row.alt ||
        !row.parent_contrast || !contrastKinds.has(row.parent_contrast) || !/^[a-f0-9]{64}$/.test(row.record_key)) {
      throw Error('候选表的标记、组装或 ALT 序号与本版核心库不符。');
    }
    if (shortlistOnly && !isShortlisted(row)) throw Error('初筛表包含未通过初筛的记录。');
  }
  return {parents, rows: byMarker(rows), shortlistOnly, count: rows.length};
}

export function isShortlisted(row) {
  return row.filter === 'PASS' && row.allele_separates === '1' &&
    ['different_homozygotes', 'different_haploid'].includes(row.parent_contrast);
}
