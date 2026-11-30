import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {convertVcf} from './vcf-input.mjs';
import {filterMaterials} from './health.mjs';

const example = name => readFileSync(new URL('./examples/' + name, import.meta.url), 'utf8');
const sources = {vcf: example('genotypes.vcf'), genes: example('genes.tsv'),
  materials: example('materials.tsv'), annotation: example('annotation.gff3')};
const input = overrides => convertVcf({...sources, ...overrides});

test('combines GFF3 and explicit coordinates, retaining pending and uncovered genes', () => {
  const output = input();
  const {catalog, axis} = output;
  assert.deepEqual([output.assembly, output.mapped, output.candidateRecords, axis.materials.length],
    ['DEMO1', 5, 5, 6]);
  assert.equal(catalog[1].locus.basis, 'GFF3 gene 记录');
  assert.equal(catalog[1].variants[0].position, 190);
  assert.equal(catalog[1].variants[0].end, 247);
  assert.equal(catalog[4].locus, null);
  assert.deepEqual(axis.materials[0][4].map(code => axis.dictionary[code][0]),
    ['observed_ref', 'observed_ref', 'observed_ref', 'missing_or_uncovered', 'pending_coordinate', 'observed_ref']);
  assert.deepEqual(catalog[5].variants.map(record => record.id), ['demo_snp']);
});

test('keeps raw phased, multiallelic and incomplete or filtered GT', () => {
  const output = input();
  assert.match(output.raw[1][1][0], /A>G,T \[SNP\] GT=2\|2/);
  assert.match(output.raw[2][1][0], /GT=1\/2/);
  assert.match(output.raw[5][1][0], /FT=LowQual/);
  assert.match(output.raw[0][1][2], /FILTER=LowQual/);
  for (const sampleIndex of [3, 5]) {
    assert.equal(output.axis.dictionary[output.axis.materials[sampleIndex][4][0]][0], 'partial_calls');
  }
  assert.equal(output.axis.dictionary[output.axis.materials[1][4][0]][0], 'observed_alt');
  assert.equal(output.index.rules.length, 0);
});

test('accepts ID-only and VCF-only sample names, and refuses assembly or identifier mismatches', () => {
  const output = input({genes: 'gene_id\nNO_COORDS\n', materials: '', annotation: ''});
  assert.equal(output.mapped, 0);
  assert.equal(output.axis.materials[0][1], 'DEMO-S01');
  assert.throws(() => input({assembly: 'MSU7'}), /组装/);
  assert.throws(() => input({annotation: sources.annotation.replace('DEMO1', 'OTHER')}), /GFF3.*组装/);
  assert.throws(() => input({materials: 'sample_id\nOTHER\n'}), /sample_id/);
  assert.throws(() => input({vcf: sources.vcf.replace('2|2:PASS', '4|4:PASS')}), /ALT 清单/);
});

test('overlapping aliases are rejected instead of silently merging contigs', () => {
  const extra = '##contig=<ID=1,length=1000>\n';
  assert.throws(() => input({vcf: sources.vcf.replace('##contig=<ID=Chr1', extra + '##contig=<ID=Chr1')}), /多个 VCF 命名/);
  const output = input({genes: sources.genes.replaceAll('Chr1', 'chr01')});
  assert.equal(output.catalog[0].variants.length, 2);
});

test('material ID selection combines with group and text, and resets to all when cleared', () => {
  const {axis} = input();
  assert.deepEqual(filterMaterials(axis.materials, '示例', 'Group A', new Set(['DEMO-S02', 'DEMO-S05'])), [1]);
  assert.deepEqual(filterMaterials(axis.materials, '', 'Group B', new Set()), [3, 4, 5]);
});
