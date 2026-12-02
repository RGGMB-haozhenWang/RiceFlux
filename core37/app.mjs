import {
  makeCatalog, parseTsv, filterCatalog, regionAxes, regionLabels, roleLabels, sourceHref,
  parentRows, isShortlisted, scanModes, populationEntries, reconcilePopulationRows,
} from './model.mjs';
import {createMatrixSource, materialHealth} from './health.mjs';

const byId = id => document.getElementById(id);
const number = new Intl.NumberFormat('zh-CN');
const n = value => number.format(Number(value));
const files = [
  ['core_app_marker_notes.txt', ['marker_id', 'marker', 'trait', 'references']],
  ['core_app_vcf_regions.txt', ['region_id', 'marker_id', 'query_mode', 'assembly', 'chrom', 'start_1based', 'end_1based']],
  ['core_app_known_events.txt', ['event_id', 'marker_id', 'evidence_role']],
  ['population_status.txt', ['marker_id', 'panel', 'roster_n', 'status']],
  ['phenotype_stats.txt', ['marker_id', 'panel', 'endpoint', 'genotype', 'measured_n', 'median']],
  ['core_app_disease_candidates.txt', ['marker_id', 'candidate_id', 'evidence_class', 'query_mode', 'core_region_id']],
  ['core_app_disease_marker_anchors.txt', ['marker_id', 'candidate_id', 'assay_id', 'assembly', 'core_region_id']],
];
const typeLabel = {
  reference: '参考模型', cluster: '基因簇', conflict: '身份待核对', donor: '供体等位',
  label: '来源标签', mapped_candidate: '区间候选', mapping: '定位线索',
};
const palette = {
  gene_model: 'model', reference_candidate: 'anchor', mapped_interval: 'interval', qtl_interval: 'interval',
  cluster_span: 'interval', linked_event: 'site', upstream_2kb: 'upstream', downstream_2kb: 'downstream',
  upstream_2to5kb: 'extended', downstream_2to5kb: 'extended',
};
const statuses = {
  scan: '默认检索', scan_extended: '扩展检索', donor_axis: '供体坐标',
  needs_coordinate_verification: '坐标待核对', needs_marker_identity: '标记待定位',
};
const contrastLabels = {
  different_homozygotes: '纯合差异', different_haploid: '单倍体编码差异',
  different_with_heterozygosity: '含杂合', same_alleles: '等位相同',
  missing_or_partial: '缺失或部分缺失', ploidy_mismatch: '倍性不同',
};

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) if (value !== undefined) node.setAttribute(key, value);
  node.append(...children.flat());
  return node;
}
function badge(text, style = '') {
  return el('span', {class: 'badge ' + style}, text);
}
function section(id, title, ...content) {
  return el('section', {class: 'panel', id}, el('h2', {}, title), content);
}
function message(text) {
  return el('p', {class: 'note'}, text);
}
function table(labels, rows) {
  return el('div', {class: 'table-scroll'},
    el('table', {}, el('thead', {}, el('tr', {}, labels.map(label => el('th', {scope: 'col'}, label)))),
      el('tbody', {}, rows.map(row => el('tr', {}, row.map(cell => el('td', {}, cell ?? '')))))));
}
function detailLine(label, text) {
  return el('div', {class: 'fact'}, el('dt', {}, label), el('dd', {}, text || '待补充'));
}
function sourceLink(value) {
  const href = sourceHref(value);
  return href ? el('a', {href, target: '_blank', rel: 'noopener noreferrer'}, value) : el('span', {}, value);
}
function appendOptions(id, values) {
  byId(id).append(...values.map(([value, label]) => el('option', {value}, label)));
}

let catalog = [];
let activeId = '';
let pair = null;
const selectId = () => decodeURIComponent(location.hash.slice(1));
const onScene = ['region', 'population', 'evidence', 'parents'];

function visibleMarkers() {
  return filterCatalog(catalog, byId('search').value, byId('trait').value, byId('location').value);
}
function renderSidebar() {
  const visible = visibleMarkers();
  byId('catalog-count').textContent = visible.length + ' / ' + catalog.length;
  byId('markers').replaceChildren(...visible.map(marker => {
    const selected = marker.marker_id === activeId;
    const locus = marker.chroms.join(' / ');
    const anchor = el('a', {
      class: 'marker-row' + (selected ? ' selected' : ''), href: '#' + marker.marker_id,
      'aria-current': selected ? 'page' : undefined,
    }, el('span', {}, el('strong', {}, marker.name), el('small', {}, marker.trait)),
    el('span', {class: 'marker-location'}, locus,
      marker.identityPending ? el('small', {class: 'identity-flag'}, '原标记待核对') : ''));
    return anchor;
  }));
  if (!visible.length) byId('markers').append(message('没有匹配的标记。'));
}

function renderMarker(marker) {
  const location = marker.identityPending ? badge('候选区可检索', 'review') : badge('可检索', 'ready');
  const tabs = el('nav', {class: 'jump-nav', 'aria-label': '跳转到工作区段落'});
  const importLabel = pair ? '双亲分型 · 已导入' : '双亲分型';
  const labels = ['区段与位点', '群体与表型', '文献证据', importLabel];
  for (const [i, id] of onScene.entries()) {
    const button = el('button', {type: 'button'}, labels[i]);
    button.onclick = () => byId(id).scrollIntoView({block: 'start', behavior: 'smooth'});
    tabs.append(button);
  }
  const overview = el('div', {class: 'overview'},
    el('div', {class: 'marker-meta'}, el('span', {class: 'eyebrow'}, marker.marker_id.toUpperCase()), location),
    el('h2', {class: 'marker-title'}, marker.name),
    el('p', {class: 'trait-title'}, marker.trait),
    el('div', {class: 'meta-tags'}, badge(marker.input_type || '标记类型待确认'), badge(typeLabel[marker.review_status] ?? marker.review_status),
      marker.chroms.length ? badge(marker.chroms.join(' / ')) : ''),
    el('p', {class: 'effect'}, marker.effect || marker.gap || '文献功能待核对。'));
  const region = regionPanel(marker);
  const evidence = evidencePanel(marker);
  const population = populationPanel(marker);
  const parents = parentPanel(marker);
  byId('workspace').replaceChildren(overview, tabs, el('div', {class: 'content-grid'},
    el('div', {class: 'primary-column'}, region, parents),
    el('div', {class: 'secondary-column'}, marker.identityPending ? [evidence, population] : [population, evidence])));
}

function regionPanel(marker) {
  const axes = regionAxes(marker.loci);
  const slot = el('div');
  const assayRegions = new Set(marker.assays.map(row => row.core_region_id));
  const select = el('select', {'aria-label': '选择参考坐标轴'});
  axes.forEach(([axis], i) => select.append(el('option', {value: i}, axis)));
  const localSeq = marker.loci.filter(row => !scanModes.has(row.query_mode)).length;
  const all = el('details', {}, el('summary', {}, '全部区段 · ' + marker.loci.length),
    table(['区段类别', '参考组装 / 位置', '依据'],
      marker.loci.map(row => [
        el('div', {}, badge(assayRegions.has(row.region_id) ? '引物锚点' : (regionLabels[row.region_kind] ?? row.region_kind)), el('small', {class: 'subline'}, statuses[row.query_mode] ?? row.query_mode)),
        el('div', {}, [row.assembly, row.chrom].filter(Boolean).join(' · ') || '待确认',
          el('small', {class: 'subline mono'}, row.start_1based ? n(row.start_1based) + ' – ' + n(row.end_1based) : row.anchor_or_boundary)),
        el('div', {}, row.anchor_or_boundary ? el('strong', {}, row.anchor_or_boundary + ' ') : '',
          el('span', {}, row.basis), el('small', {class: 'subline'}, row.note)),
      ])));
  if (axes.length) {
    const draw = () => slot.replaceChildren(locusTrack(axes[select.value || 0][1], assayRegions));
    select.onchange = draw;
    draw();
  } else {
    slot.append(message('现有证据未提供可绘制的物理坐标。'));
  }
  const axisLabel = axes.length > 1 ? select : axes.length ? badge(axes[0][0]) : '';
  return section('region', '区段与位点',
    marker.identityPending ? message('坐标来自同一性状的独立候选。原条目的标记身份待核对。') : '',
    el('div', {class: 'panel-meta'}, axisLabel, localSeq ? el('span', {class: 'note'}, localSeq + ' 条区段记录需单独核查') : ''),
    slot, all,
    el('a', {class: 'download-link', href: './local-data/core_app_known_events.txt', download: ''}, '下载已报道事件 TXT'));
}

function locusTrack(rows, assayRegions) {
  const tone = row => assayRegions.has(row.region_id) ? 'assay' : palette[row.region_kind];
  const first = Math.min(...rows.map(row => Number(row.start_1based)));
  const last = Math.max(...rows.map(row => Number(row.end_1based)));
  const width = Math.max(1, last - first + 1);
  const legend = [
    ['interval', '定位区间 / 基因簇'], ['model', '基因体'], ['anchor', '参考锚点'],
    ['upstream', '5′ 上游'], ['downstream', '3′ 下游'], ['extended', '两侧远端'], ['site', '报道位点'], ['assay', '引物锚点'],
  ].filter(([type]) => rows.some(row => tone(row) === type));
  const picked = el('div', {class: 'locus-picked', 'aria-live': 'polite'});
  const dots = new Map();
  function focusRow(row, btn) {
    for (const item of dots.values()) item.setAttribute('aria-pressed', item === btn ? 'true' : 'false');
    picked.replaceChildren(el('div', {class: 'picked-title'},
      badge(tone(row) === 'assay' ? '引物锚点' : regionLabels[row.region_kind]), el('span', {class: 'mono'}, row.chrom + ':' + n(row.start_1based) + '–' + n(row.end_1based))),
      el('div', {}, row.anchor_or_boundary || row.basis), row.note ? message(row.note) : '',
      ...row.source.split(';').filter(Boolean).map(value => el('span', {class: 'locus-source'}, sourceLink(value))));
  }
  const lanes = legend.map(([type, label]) => {
    const buttons = rows.filter(row => tone(row) === type).map(row => {
      const left = (Number(row.start_1based) - first) * 100 / width;
      const size = (Number(row.end_1based) - Number(row.start_1based) + 1) * 100 / width;
      const btn = el('button', {
        type: 'button', class: 'locus-mark ' + type,
        style: '--left:' + left + '%;--size:' + size + '%',
        'aria-label': label + ' ' + row.chrom + ':' + row.start_1based + '–' + row.end_1based,
        title: row.anchor_or_boundary || row.basis, 'aria-pressed': 'false',
      });
      btn.onclick = () => focusRow(row, btn);
      dots.set(row, btn);
      return btn;
    });
    return el('div', {class: 'lane'}, el('span', {class: 'lane-label'}, label), el('div', {class: 'lane-track'}, buttons));
  });
  const initial = rows.find(row => row.region_kind === 'gene_model') ??
    rows.find(row => row.region_kind === 'qtl_interval') ?? rows[0];
  focusRow(initial, dots.get(initial));
  const chromLength = Number(rows[0].chrom_length);
  const overview = chromLength ? el('div', {class: 'chromosome-overview'},
    el('span', {class: 'note'}, rows[0].chrom),
    el('span', {class: 'chromosome-strip', role: 'img', 'aria-label': '区段在整条染色体中的位置'},
      el('span', {style: '--first:' + (first - 1) / chromLength * 100 + '%;--width:' + width / chromLength * 100 + '%'})),
    el('span', {class: 'note mono'}, (chromLength / 1e6).toFixed(1) + ' Mb')) : '';
  return el('div', {class: 'track'}, overview, el('div', {class: 'track-axis'},
    el('span', {class: 'note'}, '参考坐标'), el('span', {class: 'axis-values mono'},
      el('span', {}, n(first)), width > 1 ? el('span', {}, n(last)) : '')), lanes, picked);
}

function evidencePanel(marker) {
  const references = [...new Set(marker.references.split(';').filter(Boolean))];
  const facts = el('dl', {class: 'facts'},
    detailLine('鉴别方式', marker.method), detailLine('待核对', marker.gap),
    detailLine('已登记别名', marker.aliases.split(';').map(alias => alias.split('|')[0]).filter(Boolean).join('、')));
  const events = marker.known.length ? el('details', {}, el('summary', {}, '事件组成和标签 · ' + marker.known.length),
    marker.known.map(event => el('article', {class: 'event'},
      el('div', {class: 'event-meta'}, badge(roleLabels[event.evidence_role], event.evidence_role), el('span', {class: 'mono'}, event.event_id)),
      event.ref ? el('code', {class: 'wrap'}, [event.chrom + ':' + event.pos_1based, event.ref + ' → ' + event.alt].join('  '))
        : message(event.evidence_card_note || '来源只有标签。'),
      event.component_ids ? el('small', {class: 'subline'}, event.component_ids) : '')))
    : message('尚无可展示的事件组成记录。');
  return section('evidence', '文献证据', facts, candidateEvidence(marker), events,
    references.length ? el('ul', {class: 'references'}, references.map(ref => el('li', {}, sourceLink(ref))))
      : message('文献来源待补充。'));
}

function candidateEvidence(marker) {
  if (!marker.hypothesis.length) return '';
  const candidates = marker.hypothesis.map(row => el('article', {class: 'event'},
    el('div', {class: 'event-meta'}, el('strong', {}, row.candidate_id),
      badge(statuses[row.query_mode] ?? '边界待核对', scanModes.has(row.query_mode) ? 'ready' : 'review')),
    el('p', {class: 'note'}, row.evidence_class + ' · ' + row.marker_type),
    row.start_1based ? el('p', {class: 'mono note'}, row.chrom + ':' + n(row.start_1based) + '–' + n(row.end_1based)) : '',
    row.assay_or_model ? el('p', {class: 'note'}, row.assay_or_model) : '',
    el('p', {class: 'note'}, row.note), el('small', {class: 'subline'}, sourceLink(row.source))));
  const anchors = el('details', {}, el('summary', {}, '引物锚点 · ' + marker.assays.length),
    table(['引物标记 · 参考位置', '参考扩增', '供体条带'],
      marker.assays.map(row => [el('div', {}, el('strong', {}, row.assay_id + ' · ' + row.marker_type),
        el('small', {class: 'subline mono'}, row.chrom + ':' + row.start_1based + '–' + row.end_1based)),
        row.reference_amplicon_bp + ' bp',
        el('div', {}, row.donor_band_bp ? row.donor_band_bp + ' bp' : '未登记',
          el('small', {class: 'subline'}, row.donor))])),
    el('a', {class: 'download-link', href: './local-data/core_app_disease_marker_anchors.txt', download: ''}, '下载引物锚点 TXT'));
  return el('div', {class: 'candidate-evidence'}, el('h3', {}, '独立候选证据'),
    candidates, anchors,
    el('a', {class: 'download-link', href: './local-data/core_app_disease_candidates.txt', download: ''}, '下载独立候选 TXT'));
}

function populationPanel(marker) {
  const detail = el('div', {class: 'population-detail', 'aria-live': 'polite'});
  function breakdown(row) {
    detail.replaceChildren(el('strong', {}, row.panel + ' · ' + n(row.roster_n) + ' 份名录'),
      el('p', {class: 'note'}, row.count_basis === 'matrix_axis'
        ? '按逐材料矩阵计数；目标不可判表示定义或目标观测证据不足，缺失 / 未覆盖表示调用不足。分母为完整材料名录。'
        : row.unidentifiable_n !== undefined
          ? '来源汇总已分别登记目标不可判与缺失 / 未覆盖；尚未使用逐材料矩阵复核。分母为完整材料名录。'
          : '旧版汇总将目标不可判并入缺失 / 未覆盖；矩阵未载入时不能拆分。分母为完整材料名录。'),
      el('dl', {class: 'population-counts'}, populationEntries(row).flatMap(([key, text, tone]) => [
        el('dt', {}, el('i', {class: tone}), text),
        el('dd', {}, n(row[key]) + ' · ' + (Number(row[key]) * 100 / Number(row.roster_n)).toFixed(1) + '%'),
      ])));
  }
  const rows = marker.calls.map(row => {
    const entries = populationEntries(row).filter(([key]) => Number(row[key]) > 0);
    const segments = entries.map(([key, label, tone]) => el('span', {class: tone,
      style: 'flex:' + row[key], title: label + ' ' + n(row[key])}));
    const bar = el('button', {type: 'button', class: 'population-row', 'aria-label': row.panel + ' 群体组成'},
      el('span', {class: 'population-heading'}, el('strong', {}, row.panel), el('small', {}, n(row.roster_n) + ' 份')),
      el('span', {class: 'population-bar'}, segments));
    bar.onpointerenter = bar.onfocus = bar.onclick = () => breakdown(row);
    return bar;
  });
  breakdown(marker.calls[1]);
  return section('population', '群体与表型', el('div', {class: 'population-list'}, rows), detail, phenotypes(marker));
}

function phenotypes(marker) {
  const wrap = el('div', {class: 'phenotypes'}, el('h3', {}, '已复核表型'));
  if (!marker.observations.length) {
    wrap.append(message('当前标记未收录分组表型。'));
    return wrap;
  }
  const endpoints = [...new Set(marker.observations.map(row => row.panel + ' · ' + row.endpoint))];
  const chooser = el('select', {'aria-label': '选择表型'});
  chooser.append(...endpoints.map(key => el('option', {value: key}, key)));
  const slot = el('div');
  function render() {
    const rows = marker.observations.filter(row => row.panel + ' · ' + row.endpoint === chooser.value);
    slot.replaceChildren(table(['群组', '分型', '样本数', '中位数'],
      rows.map(row => [row.group, row.genotype, n(row.measured_n), row.median + (row.unit ? ' ' + row.unit : '')])));
  }
  chooser.onchange = render;
  render();
  wrap.append(chooser, slot);
  return wrap;
}

function parentPanel(marker) {
  if (!pair) {
    const open = el('button', {type: 'button', class: 'secondary'}, '选择双亲结果目录');
    open.onclick = openImport;
    return section('parents', '双亲分型', message('读取本地 VCF 筛选结果，按此标记比较两个亲本的 GT。'), open);
  }
  const rows = pair.rows.get(marker.marker_id) ?? [];
  const eligible = rows.filter(isShortlisted).length;
  const filters = el('select', {'aria-label': '筛选双亲分型'},
    el('option', {value: 'all'}, '全部导入记录'),
    el('option', {value: 'shortlist'}, '通过初筛'),
    el('option', {value: 'structure'}, '结构变异待复核'));
  const list = el('div');
  const controls = el('div', {class: 'pair-tools'});
  const total = el('span', {class: 'note', role: 'status'});
  const more = el('button', {type: 'button'}, '显示更多');
  let shown = 24;
  const ordered = [...rows].sort((a, b) => Number(isShortlisted(b)) - Number(isShortlisted(a)) ||
    Number(a.evidence_priority) - Number(b.evidence_priority) || Number(a.pos_1based) - Number(b.pos_1based));
  function render() {
    const view = ordered.filter(row => filters.value === 'all' ||
      (filters.value === 'shortlist' ? isShortlisted(row) : row.confirmation_needed === 'structure'));
    list.replaceChildren(view.length ? table(['位点 · 等位', pair.parents[0], pair.parents[1], '证据 · 判定'],
      view.slice(0, shown).map(row => [
        el('div', {}, el('strong', {class: 'mono'}, row.chrom + ':' + row.pos_1based),
          el('code', {class: 'subline wrap'}, row.ref + ' → ' + row.alt),
          el('small', {class: 'subline'}, 'ALT ' + row.alt_index + ' · ' + row.variant_type + ' · ' + row.filter)),
        parentCell(row.fav_gt, row.fav_dp, row.fav_gq), parentCell(row.unfav_gt, row.unfav_dp, row.unfav_gq),
        el('div', {}, badge(roleLabels[row.evidence_role] ?? row.evidence_role, row.evidence_role),
          el('small', {class: 'subline'}, contrastLabels[row.parent_contrast]),
          row.pav_candidate === '1' ? el('small', {class: 'subline'}, 'PAV 候选') : ''),
      ])) : message('已导入的结果中无该筛选条件下的记录。'));
    total.textContent = '显示 ' + n(Math.min(shown, view.length)) + ' / ' + n(view.length);
    more.hidden = view.length <= shown;
  }
  filters.onchange = () => { shown = 24; render(); };
  more.onclick = () => { shown += 24; render(); };
  controls.append(filters, total);
  render();
  return section('parents', '双亲分型',
    marker.identityPending ? message('这里的 GT 来自候选检索窗。原始标记的等位及功能仍需独立核对。') : '',
    el('p', {class: 'note'}, '指定优势亲本 ' + pair.parents[0] + ' · 指定对照亲本 ' + pair.parents[1]),
    el('p', {class: 'note'}, n(eligible) + ' 条等位记录通过初筛' + (pair.shortlistOnly ? ' · 已选择仅导入初筛表' : '')),
    controls, list, more);
}

function parentCell(gt, dp, gq) {
  return el('div', {}, el('strong', {class: 'mono'}, gt || '—'),
    el('small', {class: 'subline'}, 'DP ' + (dp || '—') + ' / GQ ' + (gq || '—')));
}

function refresh(scroll = false) {
  const marker = catalog.find(row => row.marker_id === activeId);
  renderSidebar();
  if (marker) renderMarker(marker);
  if (scroll) {
    window.scrollTo(0, 0);
    const list = byId('markers');
    const selected = list.querySelector('[aria-current]');
    if (selected) {
      const listBox = list.getBoundingClientRect();
      const rowBox = selected.getBoundingClientRect();
      if (rowBox.top < listBox.top || rowBox.bottom > listBox.bottom) {
        list.scrollTop += rowBox.top - listBox.top - list.clientHeight / 3;
      }
    }
  }
}
function hashUpdate() {
  let requested;
  try { requested = selectId(); } catch { requested = ''; }
  const health = !requested || requested === 'health';
  byId('health-workspace').hidden = !health;
  byId('marker-workspace').hidden = health;
  byId('health-link').setAttribute('aria-current', health ? 'page' : 'false');
  byId('marker-link').setAttribute('aria-current', health ? 'false' : 'page');
  if (catalog.some(row => row.marker_id === requested)) activeId = requested;
  else if (!activeId) activeId = catalog.find(row => row.name === 'Wx')?.marker_id || catalog[0].marker_id;
  if (health) window.scrollTo(0, 0);
  else refresh(true);
}
function openImport() {
  byId('clear-pair').hidden = !pair;
  byId('import-status').textContent = pair ? '当前已导入 ' + n(pair.count) + ' 条等位记录。' : '';
  byId('pair-dialog').showModal();
}
async function importFolder() {
  const status = byId('import-status');
  const button = byId('apply-import');
  button.disabled = true;
  status.textContent = '正在核验本地结果…';
  try {
    const picked = [...byId('pair-folder').files];
    const shortlist = byId('prefer-shortlist').checked;
    const tableName = shortlist ? 'marker_shortlist.txt' : 'variant_candidates.txt';
    const names = [tableName, 'preflight.json', 'receipt.json'];
    const direct = names.map(name => picked.find(file => file.webkitRelativePath.split('/').length === 2 && file.name === name));
    if (direct.some(file => !file)) throw Error('请选择包含 ' + names.join('、') + ' 的结果目录。');
    if (direct[0].size > 40 * 1024 * 1024) throw Error('候选表超过 40 MiB。请勾选“仅导入通过初筛的候选表”。');
    const [data, preflight, receipt] = await Promise.all(direct.map(file => file.text()));
    pair = parentRows(data, JSON.parse(preflight), JSON.parse(receipt), catalog, shortlist);
    byId('pair-folder').value = '';
    byId('pair-dialog').close();
    if (!byId('health-workspace').hidden) {
      location.hash = activeId;
      hashUpdate();
    }
    refresh();
    byId('parents').scrollIntoView({block: 'start'});
  } catch (error) {
    status.textContent = error.message;
  } finally {
    button.disabled = false;
  }
}

async function init() {
  try {
    const axes = await Promise.all(files.map(async ([name, fields]) => {
      const response = await fetch('./local-data/' + name);
      if (!response.ok) throw Error('缺少 ' + name + '。请按 README 准备本地数据目录。');
      return parseTsv(await response.text(), fields);
    }));
    catalog = makeCatalog(...axes);
    appendOptions('trait', [...new Set(catalog.map(marker => marker.trait))].map(trait => [trait, trait]));
    appendOptions('location', [...Array.from({length: 12}, (_, i) => ['Chr' + (i + 1), 'Chr' + (i + 1)]),
      ['unlocated', '原标记待核对']]);
    byId('search').oninput = renderSidebar;
    byId('trait').onchange = byId('location').onchange = renderSidebar;
    byId('open-import').onclick = openImport;
    byId('close-import').onclick = () => byId('pair-dialog').close();
    byId('apply-import').onclick = importFolder;
    byId('clear-pair').onclick = () => {
      pair = null;
      byId('pair-folder').value = '';
      byId('pair-dialog').close();
      refresh();
    };
    byId('health-loading').remove();
    const markerIds = catalog.map(row => row.marker_id);
    const matrix = createMatrixSource('./local-data/matrix/', markerIds);
    const axisCache = new Map();
    const source = {...matrix, axis(panel) {
      if (!axisCache.has(panel.id)) axisCache.set(panel.id, matrix.axis(panel).catch(error => { axisCache.delete(panel.id); throw error; }));
      return axisCache.get(panel.id);
    }};
    materialHealth(byId('health-workspace'), {
      catalog, source,
      markerHref: id => '#' + id,
    });
    window.addEventListener('hashchange', hashUpdate);
    hashUpdate();
    source.index().then(index => Promise.allSettled(index.panels.map(async panel => {
      const axis = await source.axis(panel);
      reconcilePopulationRows(catalog, panel.id, axis, markerIds);
    }))).then(results => {
      const failures = results.filter(result => result.status === 'rejected');
      if (failures.length) byId('health-workspace').prepend(message('群体状态拆分未全部通过核验：' + failures.map(result => result.reason.message).join('；')));
      refresh();
    }).catch(error => {
      byId('health-workspace').prepend(message('群体状态拆分未通过核验：' + error.message));
    });
  } catch (error) {
    byId('health-workspace').replaceChildren(section('load-error', '核心库载入失败', message(error.message)));
  }
}
init();
