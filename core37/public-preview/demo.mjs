import {materialHealth} from './health.mjs';

// Synthetic rows enable a public preview without including the private marker roster.
const catalog = Array.from({length: 37}, (_, index) => {
  const number = String(index + 1).padStart(2, '0');
  return {marker_id: 'demo-' + number, name: 'M' + number, trait: ['抗性示例', '米质示例', '生育期示例'][index % 3]};
});
const dictionary = [['identified', 'A'], ['identified', 'B'], ['identified', 'C'],
  ['supporting_only', '模拟来源记录'], ['partial_definition', '模拟部分组成'],
  ['unphased_heterozygous', 'A/B'], ['other_observed_allele', 'D'], ['missing_or_uncovered', '']];
const markerIds = catalog.map(marker => marker.marker_id);
const rules = markerIds.slice(0, 15).flatMap((id, i) => ['A', 'B'].map((allele, j) => ({
  marker_id: id, allele, direction: j ? 'unfavourable' : 'favourable',
  goal_id: i % 3 === 1 ? 'demo-target' : '',
  goal_label: '示例·按米质目标', context: '演示用判定，值均为合成。',
  source: '模拟数据',
})));
const panel = {id: 'example', name: '示例群体', samples: 48};
const colors = [0, 0, 1, 2, 3, 3, 4, 5, 6, 7, 7, 7];
const materials = Array.from({length: panel.samples}, (_, i) => {
  const id = 'DEMO-' + String(i + 1).padStart(3, '0');
  const cells = markerIds.map((_, j) => colors[(i * 17 + j * 11 + Math.floor(i / 3) * (j + 1)) % colors.length]);
  return [id, '示例材料 ' + (i + 1), i < 24 ? '示例群体 A' : '示例群体 B', '', cells];
});
const phenotypes = [['example-height', '株高示例', '示例地点', '示例年份', 'cm', '模拟数据']];
const detail = materials.map((row, i) => [row[0],
  row[4].map(code => code < 3 ? '模拟 GT=' + ['0/0', '1/1', '2/2'][code] : ''),
  [[0, String(88 + (i % 11))]]]);
const source = {
  index: () => ({schema: 1, markerIds, rules, panels: [panel], blockSize: 48}),
  axis: async () => ({dictionary, materials, phenotypes}),
  detail: async () => detail,
};
materialHealth(document.getElementById('demo-workspace'), {catalog, source, demo: true, markerHref: id => '#' + id});

const modal = document.getElementById('demo-marker');
function showMarker() {
  const marker = catalog.find(item => '#' + item.marker_id === location.hash);
  if (!marker) return;
  document.getElementById('demo-marker-title').textContent = marker.name;
  document.getElementById('demo-marker-trait').textContent = marker.trait + ' · 示例列';
  if (!modal.open) modal.showModal();
}
document.getElementById('demo-close').onclick = () => modal.close();
modal.addEventListener('close', () => history.replaceState(null, '', location.pathname + location.search));
window.addEventListener('hashchange', showMarker);
showMarker();
