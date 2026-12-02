import test from 'node:test';
import assert from 'node:assert/strict';
import {makeCatalog, parentRows, regionAxes, filterCatalog, parseTsv, sourceHref, populationEntries, summarizeAxis, reconcilePopulationRows} from './model.mjs';
import {cellState, directions, filterMaterials, displayCell, materialExport} from './health.mjs';

const members = Array.from({length: 37}, (_, i) => ({
  marker_id: 'marker-' + i, marker: 'Example ' + i, trait: '示例', aliases: 'Alias-' + i,
}));
const regions = members.map((marker, i) => ({
  marker_id: marker.marker_id, region_id: 'R' + i, query_mode: 'scan',
  assembly: 'MSU7', chrom: 'Chr1', start_1based: '100', end_1based: '200', anchor_or_boundary: 'Locus-' + i,
}));
const populations = members.flatMap(marker => ['3K', '6044', 'RiceNavi'].map(panel => ({
  marker_id: marker.marker_id, panel, roster_n: '8',
  identified_n: '1', partial_definition_n: '1', supporting_only_n: '1', unphased_heterozygous_n: '1',
  other_observed_allele_n: '1', missing_or_uncovered_n: '3',
})));
const site = {
  ...regions[1], region_id: 'R100', query_mode: 'needs_marker_identity', assembly: '', chrom: '',
  start_1based: '', end_1based: '',
};
const donor = {...regions[1], region_id: 'R101', query_mode: 'donor_axis', assembly: 'D1.1', chrom: 'D1.1'};
const allRegions = [...regions, site, donor];
const catalog = makeCatalog(members, allRegions, [], populations, [], [], []);

test('location of a candidate preserves the original identity status and independent axes', () => {
  const match = filterCatalog(catalog, 'Alias-1', '', 'unlocated');
  assert.equal(match.length, 1);
  assert.equal(match[0].marker_id, 'marker-1');
  assert.deepEqual(regionAxes(match[0].loci).map(([id]) => id), ['MSU7 · Chr1', 'D1.1 · D1.1']);
});

test('panel counts must use the frozen roster denominator', () => {
  const altered = [{...populations[0], roster_n: '9'}, ...populations.slice(1)];
  assert.throws(() => makeCatalog(members, allRegions, [], altered, [], [], []));
  const split = populations.map(row => ({...row, missing_or_uncovered_n: '2', unidentifiable_n: '1'}));
  assert.equal(makeCatalog(members, allRegions, [], split, [], [], []).length, 37);
  assert.throws(() => makeCatalog(members, allRegions, [], [{...split[0], unidentifiable_n: '2'}, ...split.slice(1)], [], [], []));
});

test('candidate anchors join by marker, assembly and exact region', () => {
  const candidate = {...regions[0], candidate_id: 'C1', core_region_id: 'R0', reference: 'MSU7'};
  const anchor = {...regions[0], candidate_id: 'C1', core_region_id: 'R0', assay_id: 'Example1'};
  assert.equal(makeCatalog(members, allRegions, [], populations, [], [candidate], [anchor])[0].assays.length, 1);
  assert.throws(() => makeCatalog(members, allRegions, [], populations, [], [candidate], [{...anchor, start_1based: '101'}]));
});

test('external sources accept DOI or web URL and reject scripts', () => {
  assert.equal(sourceHref('10.0000/example'), 'https://doi.org/10.0000/example');
  assert.equal(sourceHref('javascript:alert(1)'), '');
  assert.deepEqual(parseTsv('\uFEFFa\tb\r\nX\tY\r\n'), [{a: 'X', b: 'Y'}]);
});

test('parent import preserves unphased multiallelic GT and rejects invalid ALT and incomplete output', () => {
  const input = {
    marker_id: 'marker-0', chrom: 'Chr1', pos_1based: '123', ref: 'A', alt: 'G', all_alts: 'T,G',
    alt_index: '2', variant_type: 'SNP', pav_candidate: '0', filter: 'PASS',
    evidence_role: 'literature_component', evidence_priority: '1',
    fav_gt: '2/2', unfav_gt: '1/1', fav_dp: '16', unfav_dp: '19', fav_gq: '95', unfav_gq: '99',
    parent_contrast: 'different_homozygotes', allele_separates: '1', record_key: 'a'.repeat(64),
    confirmation_needed: 'marker_validation', region_ids: 'R0',
  };
  const tsv = row => Object.keys(row).join('\t') + '\n' + Object.values(row).join('\t') + '\n';
  const preflight = {parents: ['P0101', 'P0002'], assembly_basis: 'header_declares_MSU7'};
  const receipt = {status: 'complete', marker_rows: 37, output_files: ['variant_candidates.txt']};
  const result = parentRows(tsv(input), preflight, receipt, catalog, false);
  assert.deepEqual(result.parents, ['P0101', 'P0002']);
  assert.equal(result.rows.get('marker-0')[0].fav_gt, '2/2');
  assert.throws(() => parentRows(tsv({...input, alt_index: '1'}), preflight, receipt, catalog, false));
  assert.throws(() => parentRows(tsv(input), preflight, {...receipt, status: 'failed'}, catalog, false));
});

test('only exact identified allele has direction and subjective evidence requires a selected target', () => {
  const rules = [
    {marker_id: 'marker-0', allele: 'A', goal_id: '', direction: 'favourable'},
    {marker_id: 'marker-1', allele: 'B', goal_id: 'high', direction: 'unfavourable'},
  ];
  assert.equal(cellState(['identified', 'A'], 'marker-0', directions(rules, '')).tone, 'favourable');
  assert.equal(cellState(['supporting_only', 'A'], 'marker-0', directions(rules, '')).tone, 'supporting_only');
  assert.equal(cellState(['missing_or_uncovered', 'A'], 'marker-0', directions(rules, '')).tone, 'missing_or_uncovered');
  assert.equal(cellState(['identified', 'B'], 'marker-1', directions(rules, '')).tone, 'identified');
  const state = cellState(['identified', 'B'], 'marker-1', directions(rules, 'high'));
  assert.equal(state.tone, 'unfavourable');
  assert.equal(displayCell(state), '−B');
});

test('material query is dataset-local and can combine ID/name with group filters', () => {
  const materials = [['S010', 'Name', 'G1', '示例'], ['S011', 'Other', 'G2', '样本']];
  assert.deepEqual(filterMaterials(materials, 'Ｓ０１０ 示例', 'G1'), [0]);
  assert.deepEqual(filterMaterials(materials, 'Name', 'G2'), []);
});


test('directions do not leak defaults into another goal and conflicting rules fail', () => {
  const base = {marker_id: 'm', allele: 'A', direction: 'favourable', source: 's'};
  assert.equal(directions([base], 'high').size, 0);
  assert.equal(directions([{...base, goal_id: 'low'}], '').size, 0);
  assert.throws(() => directions([base, {...base, direction: 'unfavourable'}], ''), /规则冲突/);
  assert.throws(() => directions([base, {...base, context: 'another comparison'}], ''), /规则冲突/);
  assert.equal(directions([base, base], '').size, 1);
});

test('unknown target and missing calls remain distinct without colour', () => {
  const unknown = cellState(['unidentifiable', ''], 'm', new Map());
  const missing = cellState(['missing_or_uncovered', ''], 'm', new Map());
  assert.notEqual(unknown.tone, missing.tone);
  assert.notEqual(displayCell(unknown), displayCell(missing));
});

test('old combined summaries split only after reconciliation with actual calls', () => {
  const axis = {dictionary: [['unidentifiable', ''], ['missing_or_uncovered', '']],
    materials: [['S1', '', '', '', [0]], ['S2', '', '', '', [1]]]};
  const row = {panel: 'p', roster_n: '2', identified_n: '0', partial_definition_n: '0', supporting_only_n: '0',
    unphased_heterozygous_n: '0', other_observed_allele_n: '0', missing_or_uncovered_n: '2'};
  assert.match(populationEntries(row).at(-1)[1], /旧版合并/);
  assert.equal(summarizeAxis(axis, ['m']).get('m').unidentifiable_n, 1);
  const markers = [{marker_id: 'm', calls: [row]}];
  reconcilePopulationRows(markers, 'p', axis, ['m']);
  assert.equal(row.missing_or_uncovered_n, 1);
  assert.equal(row.unidentifiable_n, 1);
  assert.equal(populationEntries(row).length, 7);
  const invalid = {...row, missing_or_uncovered_n: 0};
  assert.throws(() => reconcilePopulationRows([{marker_id: 'm', calls: [invalid]}], 'p', axis, ['m']));
  assert.throws(() => summarizeAxis({...axis, dictionary: [['unexpected']]}, ['m']));
});

test('material export binds selected goal, rule conditions and content identities', async () => {
  const rules = ['low', 'high'].map((goal, i) => ({marker_id: 'm', allele: 'A', goal_id: goal,
    goal_label: goal, direction: i ? 'favourable' : 'unfavourable', source: '10.0000/example', context: 'specific background'}));
  const index = {rules, version: 'frozen-v1'};
  const args = {index, axis: {dictionary: [['identified', 'A']]}, detailRow: ['S1', ['GT=0/0']],
    panel: {id: 'p'}, material: ['S1']};
  const exported = [];
  for (const goal of ['low', 'high', '']) {
    const cell = cellState(['identified', 'A'], 'm', directions(rules, goal));
    exported.push(await materialExport({...args, goal, healthRows: [{id: 'm', marker: {name: 'M'}, cell, raw: 'GT=0/0'}]}));
  }
  assert.equal(new Set(exported.map(row => row.filename)).size, 3);
  const records = exported.map(result => Object.fromEntries(result.rows[0].map((key, i) => [key, result.rows[1][i]])));
  assert.equal(records[0].selected_goal_id, 'low');
  assert.equal(records[1].rule_goal_id, 'high');
  assert.equal(records[0].comparator, 'unknown_not_recorded');
  assert.equal(records[0].context, 'specific background');
  assert.equal(records[0].direction, 'unfavourable');
  assert.equal(records[1].direction, 'favourable');
  assert.equal(records[2].direction, 'undetermined');
  assert.equal(records[2].rule_goal_id, 'not_applied');
  assert.equal(records[0].data_version, 'frozen-v1');
  for (const key of ['index_content_sha256', 'axis_content_sha256', 'detail_content_sha256', 'rules_content_sha256', 'rule_id'])
    assert.match(records[0][key], /^[a-f0-9]{64}$/);
});
