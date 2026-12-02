import {sourceHref} from './model.mjs';
import {selectItems} from './selection.mjs';

const codes = {
  favourable: ['有利', '+'], unfavourable: ['不利', '−'],
  identified: ['已识别等位 · 方向待定', '●'],
  supporting_only: ['来源或代理支持', '◇'],
  partial_definition: ['部分组成', '◐'],
  unphased_heterozygous: ['杂合或相位待核', '◒'],
  other_observed_allele: ['其他观测等位', '◈'],
  observed_alt: ['观察到 ALT', 'ALT'],
  observed_ref: ['已调用位点均为 REF', 'REF'],
  pending_coordinate: ['坐标待补', '?'],
  partial_calls: ['部分位点可用', '◐'],
  missing_or_uncovered: ['缺失或未覆盖', '·'],
  unidentifiable: ['目标不可判（定义或目标观测不足）', '?'],
};
const vcfTones = new Set(['observed_alt', 'observed_ref', 'pending_coordinate', 'partial_calls']);
const vcfLegend = ['observed_alt', 'observed_ref', 'partial_calls', 'missing_or_uncovered', 'pending_coordinate'];
const integer = new Intl.NumberFormat('zh-CN');
const format = count => integer.format(count);
const pageSize = 32;

function node(tag, attrs, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) element.setAttribute(key, value);
  element.append(...children.flat());
  return element;
}

function option(value, label) {
  return node('option', {value}, label);
}

function linkedSource(value, label) {
  const url = sourceHref(value);
  return url ? node('a', {href: url, target: '_blank', rel: 'noopener noreferrer'}, label || value) : value;
}

function summarize(material) {
  return material[3] || material[1] || material[0];
}

function shortAllele(allele) {
  const al = allele.match(/^ALK-([abc])$/);
  if (al) return al[1];
  const splice = allele.match(/^splice=([GT]{2})(?: \| wx23=0)?$/);
  if (splice) return splice[1];
  if (allele === 'xa5_Glu39') return 'E39';
  if (allele === 'reference_Val39') return 'V39';
  return allele.length <= 6 ? allele : '';
}

export function directions(rules, activeGoal) {
  const index = new Map();
  for (const rule of rules) {
    if ((rule.goal_id || '') !== (activeGoal || '')) continue;
    if (!['favourable', 'unfavourable'].includes(rule.direction)) continue;
    const key = rule.marker_id + '\0' + rule.allele;
    const previous = index.get(key);
    if (previous && JSON.stringify(previous) !== JSON.stringify(rule)) throw Error('方向规则冲突：' + rule.marker_id + ' / ' + rule.allele);
    index.set(key, rule);
  }
  return index;
}

export async function contentSha(value) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(JSON.stringify(value)));
  return [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function materialExport({index, axis, detailRow, panel, material, healthRows, goal = ''}) {
  const [rulesSha, indexSha, axisSha, detailSha] = await Promise.all(
    [index.rules, index, axis, detailRow].map(contentSha));
  const goalLabel = index.rules.find(rule => rule.goal_id === goal)?.goal_label ||
    (goal ? '未登记目标' : '文献各自条件（未选统一目标）');
  const rows = [['population', 'accession_id', 'marker_id', 'marker', 'call_status', 'allele',
    'selected_goal_id', 'selected_goal_label', 'rule_goal_id', 'rule_goal_label', 'direction',
    'comparator', 'context', 'source', 'data_version', 'index_content_sha256', 'axis_content_sha256',
    'detail_content_sha256', 'rules_content_sha256', 'rule_id', 'rule_version', 'raw_components']];
  for (const item of healthRows) {
    const rule = item.cell.rule;
    rows.push([panel.id, material[0], item.id, item.marker.name, item.cell.status, item.cell.allele,
      goal || 'none', goalLabel, rule ? rule.goal_id || 'literature_default' : 'not_applied',
      rule ? rule.goal_label || '文献各自条件' : 'not_applied', rule?.direction || 'undetermined',
      rule?.comparator || 'unknown_not_recorded', rule?.context || 'not_applied', rule?.source || 'not_applied',
      index.version || 'unknown_not_recorded', indexSha, axisSha, detailSha, rulesSha,
      rule ? rule.rule_id || await contentSha(rule) : 'not_applied',
      rule?.rule_version || rule?.version || (rule ? 'content_sha256:' + rulesSha : 'not_applied'), item.raw]);
  }
  const safe = value => String(value).replace(/[^\p{L}\p{N}._-]/gu, '_');
  return {filename: ['core37', panel.id, material[0], goal || 'literature-default',
    index.version || indexSha.slice(0, 12), rulesSha.slice(0, 12)].map(safe).join('-') + '.txt', rows};
}

export function cellState(call, markerId, ruleIndex) {
  const [status, allele] = call;
  if (status === 'identified') {
    const rule = ruleIndex.get(markerId + '\0' + allele);
    if (rule) return {status, allele, rule, tone: rule.direction};
  }
  return {status, allele, tone: codes[status] ? status : 'unidentifiable'};
}

export function displayCell(cell) {
  const symbol = codes[cell.tone][1];
  if (cell.status !== 'identified') return symbol;
  const label = shortAllele(cell.allele);
  if (!label) return symbol;
  return cell.rule ? symbol + label : label;
}

export function filterMaterials(materials, query, group, picked = new Set()) {
  const tokens = query.normalize('NFKC').trim().toLowerCase().split(/\s+/).filter(Boolean);
  return materials.flatMap((row, i) => {
    const name = row.slice(0, 4).join(' ').normalize('NFKC').toLowerCase();
    return (!picked.size || picked.has(row[0])) && (!group || group === row[2]) && tokens.every(token => name.includes(token)) ? [i] : [];
  });
}

async function getJson(base, filename, compressed = false) {
  const response = await fetch(new URL(filename, base));
  if (!response.ok) throw Error('无法载入 ' + filename + '（HTTP ' + response.status + '）。');
  if (!compressed) return response.json();
  const bytes = new Uint8Array(await response.arrayBuffer());
  if (bytes[0] !== 31 || bytes[1] !== 139) return JSON.parse(new TextDecoder().decode(bytes));
  const stream = new Blob([bytes]).stream().pipeThrough(new DecompressionStream('gzip'));
  return new Response(stream).json();
}

export function createMatrixSource(path, expectedMarkerIds) {
  const base = new URL(path, document.baseURI);
  return {
    async index() {
      const index = await getJson(base, 'index.json');
      if (index.schema !== 1 || JSON.stringify(index.markerIds) !== JSON.stringify(expectedMarkerIds) ||
          !index.panels.every(panel => /^[a-z0-9-]+$/.test(panel.slug))) throw Error('矩阵版本与标记目录不一致。');
      return index;
    },
    async axis(panel) {
      const axis = await getJson(base, panel.slug + '/axis.json.gz', true);
      if (axis.materials.length !== panel.samples || !axis.materials.every(row => row[4]?.length === expectedMarkerIds.length &&
          row[4].every(code => Number.isInteger(code) && !!axis.dictionary[code]))) {
        throw Error('表型群体和调用矩阵的样本或标记顺序不完整。');
      }
      return axis;
    },
    detail(panel, block) {
      return getJson(base, panel.slug + '/r' + block + '.json.gz', true);
    },
  };
}

function cardTable(labels, rows) {
  return node('div', {class: 'table-scroll'}, node('table', {},
    node('thead', {}, node('tr', {}, labels.map(label => node('th', {scope: 'col'}, label)))),
    node('tbody', {}, rows.map(row => node('tr', {}, row.map(cell => node('td', {}, cell)))))));
}

function downloadTsv(name, rows) {
  const text = rows.map(row => row.map(value => String(value ?? '').replace(/[\t\r\n]/g, ' ')).join('\t')).join('\n') + '\n';
  const url = URL.createObjectURL(new Blob(['\uFEFF', text], {type: 'text/plain;charset=utf-8'}));
  const link = node('a', {href: url, download: name});
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function materialHealth(root, {catalog, source, markerHref, demo = false, vcfInput = false}) {
  const state = {panel: null, page: 0, goal: '', axis: null, index: null, load: 0, detailLoad: 0};
  const catalogById = new Map(catalog.map(marker => [marker.marker_id, marker]));
  const axisCache = new Map();
  const pickedByPanel = new Map();
  let pickedMarkers = new Set();
  let currentDetail = null;
  const panelSelect = node('select', {'aria-label': '选择数据集'});
  const groupSelect = node('select', {'aria-label': '选择群体'}, option('', '全部群体'));
  const goalSelect = node('select', {'aria-label': '选择育种目标'}, option('', '文献各自条件（未选统一目标）'));
  const search = node('input', {type: 'search', placeholder: '搜索材料编号或名称', 'aria-label': '搜索材料'});
  const markerSearch = node('input', {type: 'search', placeholder: '搜索标记或性状', 'aria-label': '筛选标记'});
  const chooseMaterials = node('button', {type: 'button', class: 'filter-trigger', disabled: ''}, '多选材料');
  const chooseMarkers = node('button', {type: 'button', class: 'filter-trigger'}, '多选基因 / 标记');
  const grid = node('div', {class: 'heat-scroll', tabindex: 0, 'aria-label': '横向滚动查看所有标记'});
  const status = node('span', {class: 'note', role: 'status'});
  const count = node('span', {class: 'note'});
  const previous = node('button', {type: 'button'}, '上一页');
  const next = node('button', {type: 'button'}, '下一页');
  const dialog = node('dialog', {class: 'health-detail', 'aria-labelledby': 'material-title'});
  const detail = node('div');
  const close = node('button', {type: 'button', 'aria-label': '关闭材料详情'}, '×');
  close.onclick = () => dialog.close();
  dialog.addEventListener('close', () => ++state.detailLoad);
  dialog.append(detail);

  const top = node('div', {class: 'health-overview'},
    demo ? node('p', {class: 'demo-flag'}, '演示数据 · 仅用于体验交互') : '',
    node('h1', {}, vcfInput ? 'VCF 材料 × 基因' : '材料体检'),
    node('p', {class: 'note'}, vcfInput ? '点击基因查看区段和重叠位点，点击材料查看原始 GT。' : '点击材料查看分型与表型，点击列名查看标记证据。'));
  const controls = node('div', {class: 'heat-controls'},
    node('label', {}, '数据集', panelSelect), node('label', {}, '群体', groupSelect),
    node('label', {}, '育种目标', goalSelect), node('label', {}, '材料', search),
    node('label', {}, '基因 / 标记', markerSearch));
  const selectors = node('div', {class: 'heat-selectors'}, chooseMaterials, chooseMarkers);
  const legend = (vcfInput ? vcfLegend : Object.keys(codes).filter(key => !vcfTones.has(key)))
    .map(key => [key, codes[key]]);
  const legendNode = node('div', {class: 'heat-legend', 'aria-label': '热图图例'}, ...legend.map(([key, [label, mark]]) =>
    node('span', {}, node('b', {class: 'heat-' + key}, mark), label)));
  const layout = node('div', {class: 'health-page'}, top, controls, selectors,
    vcfInput ? '' : node('p', {class: 'note'}, '所选育种目标作为本次统一上下文；无对应规则的标记不判方向。未选统一目标时，各标记只按各自文献条件显示。'), legendNode,
    node('div', {class: 'heat-panel'}, node('div', {class: 'heat-panel-head'}, status,
      node('div', {class: 'heat-pager'}, previous, count, next)), grid), dialog);
  root.append(layout);

  function callAt(material, markerIndex) {
    return state.axis.dictionary[material[4][markerIndex]];
  }

  function draw() {
    if (!state.axis) return;
    const query = markerSearch.value.trim().toLowerCase();
    const cols = state.index.markerIds.flatMap((id, index) => {
      const marker = catalogById.get(id);
      const hay = marker.search || [marker.name, marker.trait, id].join(' ').toLowerCase();
      return (!pickedMarkers.size || pickedMarkers.has(id)) && hay.includes(query) ? [[index, marker]] : [];
    });
    const filtered = filterMaterials(state.axis.materials, search.value, groupSelect.value, pickedByPanel.get(state.panel.id));
    const pages = Math.max(1, Math.ceil(filtered.length / pageSize));
    state.page = Math.min(state.page, pages - 1);
    const start = state.page * pageSize;
    const windowRows = filtered.slice(start, start + pageSize);
    status.textContent = format(filtered.length) + ' 份材料 · ' + cols.length + ' 个标记';
    count.textContent = (state.page + 1) + ' / ' + pages;
    previous.disabled = !state.page;
    next.disabled = state.page + 1 >= pages;
    if (!windowRows.length || !cols.length) {
      grid.replaceChildren(node('p', {class: 'heat-empty'}, '没有符合筛选条件的材料或标记。'));
      return;
    }
    const rules = directions(state.index.rules, state.goal);
    const heads = cols.map(([, marker]) => node('th', {scope: 'col'},
      node('a', {href: markerHref(marker.marker_id), title: marker.trait}, marker.name)));
    const body = windowRows.map(rowIndex => {
      const material = state.axis.materials[rowIndex];
      const button = node('button', {type: 'button', class: 'health-material'}, node('strong', {}, summarize(material)),
        node('small', {}, material[0] + (material[2] ? ' · ' + material[2] : '')));
      button.onclick = () => openDetail(rowIndex);
      const cells = cols.map(([j, marker]) => {
        const cell = cellState(callAt(material, j), marker.marker_id, rules);
        const [label] = codes[cell.tone];
        const tooltip = marker.name + ' · ' + label + (cell.allele ? ' · ' + cell.allele : '');
        const text = displayCell(cell);
        const select = node('button', {type: 'button', 'aria-label': summarize(material) + ' · ' + tooltip, title: tooltip}, text);
        select.onclick = () => openDetail(rowIndex, marker.marker_id);
        return node('td', {class: 'heat-' + cell.tone}, select);
      });
      return node('tr', {}, node('th', {scope: 'row'}, button), cells);
    });
    grid.replaceChildren(node('table', {class: 'health-matrix'},
      node('thead', {}, node('tr', {}, node('th', {scope: 'col'}, '材料'), heads)),
      node('tbody', {}, body)));
  }

  async function loadPanel() {
    const token = ++state.load;
    state.panel = state.index.panels.find(item => item.id === panelSelect.value);
    const panel = state.panel;
    state.page = 0;
    state.axis = null;
    status.textContent = '载入 ' + panel.name + '…';
    groupSelect.disabled = chooseMaterials.disabled = true;
    chooseMaterials.textContent = '多选材料';
    previous.disabled = next.disabled = true;
    grid.replaceChildren();
    try {
      if (!axisCache.has(panel.id)) axisCache.set(panel.id, source.axis(panel));
      const axis = await axisCache.get(panel.id);
      if (token !== state.load) return;
      state.axis = axis;
      const groups = [...new Set(axis.materials.map(row => row[2]).filter(Boolean))].sort();
      groupSelect.replaceChildren(option('', '全部群体'), ...groups.map(group => option(group, group)));
      groupSelect.disabled = chooseMaterials.disabled = false;
      updatePickerLabels();
      grid.scrollTop = grid.scrollLeft = 0;
      draw();
    } catch (error) {
      axisCache.delete(panel.id);
      if (token === state.load) {
        const retry = node('button', {type: 'button'}, '重试当前面板');
        retry.onclick = loadPanel;
        status.replaceChildren(document.createTextNode(error.message + ' '), retry);
      }
    }
  }

  async function openDetail(rowIndex, focusId = '') {
    const token = ++state.detailLoad;
    const panel = state.panel;
    const axis = state.axis;
    const material = axis.materials[rowIndex];
    const heading = node('div', {class: 'dialog-header'}, node('h2', {id: 'material-title'}, summarize(material)), close);
    const body = node('div', {class: 'health-detail-body'}, node('p', {class: 'note'}, '载入材料分型…'));
    detail.replaceChildren(heading,
      node('p', {class: 'note'}, [panel.name, material[0], material[2], material[3] ? material[1] : ''].filter(Boolean).join(' · ')), body);
    if (!dialog.open) dialog.showModal();
    try {
      const block = Math.floor(rowIndex / state.index.blockSize);
      if (currentDetail?.key !== panel.id + ':' + block) {
        currentDetail = {key: panel.id + ':' + block, payload: source.detail(panel, block)};
      }
      const rows = await currentDetail.payload;
      if (token !== state.detailLoad) return;
      const row = rows[rowIndex % state.index.blockSize];
      if (row[0] !== material[0]) throw Error('材料详情与矩阵索引不一致。');
      const goal = state.goal;
      const rules = directions(state.index.rules, goal);
      const healthRows = state.index.markerIds.map((id, j) => {
        const marker = catalogById.get(id);
        const cell = cellState(callAt(material, j), id, rules);
        const label = codes[cell.tone][0];
        return {id, marker, cell, raw: row[1][j], label};
      });
      const focused = healthRows.find(item => item.id === focusId);
      const otherRows = healthRows.filter(item => item !== focused);
      const ordered = focused ? [focused, ...otherRows] : healthRows;
      const assay = cardTable(['标记', '判定与等位', '原始组成'], ordered.map(({marker, cell, raw, label}) => [
        node('a', {href: markerHref(marker.marker_id)}, marker.name),
        node('div', {}, node('strong', {}, label), node('small', {class: 'subline'}, cell.allele),
          cell.rule ? node('small', {class: 'subline'}, linkedSource(cell.rule.source || '', '方向证据'), ' · ', cell.rule.context || '适用条件未登记',
            ' · 对照：', cell.rule.comparator || '未登记（未知）') : ''),
        raw || '—',
      ]));
      assay.addEventListener('click', event => { if (event.target.closest('a[href^="#"]')) dialog.close(); });
      const phenotype = row[2].map(([i, value]) => {
        const [, trait, site, year, unit, citation] = axis.phenotypes[i];
        return [trait, [site, year].filter(Boolean).join(' · ') || '未登记',
          value + (unit ? ' ' + unit : ''), linkedSource(citation)];
      });
      const download = node('button', {type: 'button'}, '下载本材料分型 TXT');
      download.onclick = async () => {
        download.disabled = true;
        try {
          const result = await materialExport({index: state.index, axis, detailRow: row, panel, material, healthRows, goal});
          downloadTsv(result.filename, result.rows);
        } catch (error) {
          body.append(node('p', {role: 'alert'}, '导出失败：' + error.message));
        } finally { download.disabled = false; }
      };
      body.replaceChildren(node('div', {class: 'health-detail-actions'}, node('h3', {}, '逐标记分型'), download),
        assay, !vcfInput || phenotype.length ? node('h3', {}, '原始表型') : '',
        phenotype.length ? cardTable(['性状', '地点 / 年份', '观测', '来源'], phenotype)
          : vcfInput ? '' : node('p', {class: 'note'}, '此数据集中暂无该材料可关联的实测表型。'));
    } catch (error) {
      currentDetail = null;
      if (token === state.detailLoad) body.replaceChildren(node('p', {class: 'note', role: 'alert'}, error.message));
    }
  }

  function updatePickerLabels() {
    const materials = pickedByPanel.get(state.panel?.id)?.size || 0;
    chooseMaterials.textContent = materials ? '材料 · 已选 ' + materials : '多选材料';
    chooseMarkers.textContent = pickedMarkers.size ? '基因 / 标记 · 已选 ' + pickedMarkers.size : '多选基因 / 标记';
  }
  function redrawSelection() {
    updatePickerLabels();
    state.page = 0;
    grid.scrollTop = grid.scrollLeft = 0;
    draw();
  }
  chooseMaterials.onclick = () => {
    const panelId = state.panel.id;
    selectItems({
      title: '选择材料',
      items: state.axis.materials.map(row => ({id: row[0], label: summarize(row) + ' · ' + row[0], search: row.slice(0, 4).join(' ')})),
      selected: pickedByPanel.get(panelId) || [],
      apply: selected => { pickedByPanel.set(panelId, selected); redrawSelection(); },
    });
  };
  chooseMarkers.onclick = () => selectItems({
    title: '选择基因 / 标记',
    items: catalog.map(marker => ({id: marker.marker_id, label: marker.name + ' · ' + marker.trait,
      search: [marker.name, marker.marker_id, marker.trait, marker.search].join(' ')})),
    selected: pickedMarkers,
    apply: selected => { pickedMarkers = selected; redrawSelection(); },
  });
  panelSelect.onchange = loadPanel;
  groupSelect.onchange = goalSelect.onchange = search.oninput = markerSearch.oninput = () => {
    state.goal = goalSelect.value;
    state.page = 0;
    grid.scrollTop = grid.scrollLeft = 0;
    draw();
  };
  previous.onclick = () => { state.page--; grid.scrollTop = 0; draw(); };
  next.onclick = () => { state.page++; grid.scrollTop = 0; draw(); };
  Promise.resolve().then(() => source.index()).then(index => {
    for (const goal of new Set(['', ...index.rules.map(rule => rule.goal_id || '')])) directions(index.rules, goal);
    state.index = index;
    panelSelect.append(...index.panels.map(panel => option(panel.id, panel.name + ' · ' + format(panel.samples))));
    const goals = new Map(index.rules.filter(rule => rule.goal_id).map(rule => [rule.goal_id, rule.goal_label]));
    goalSelect.append(...[...goals].map(([goal, label]) => option(goal, label)));
    return loadPanel();
  }).catch(error => { status.textContent = error.message; });
  return layout;
}
