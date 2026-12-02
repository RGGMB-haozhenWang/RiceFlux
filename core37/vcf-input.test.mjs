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


const synthetic = ({gt = '1/1', version = 3, alt = '<DEL>', info = 'SVLEN=-50', pos = 90, ref = 'A',
  genes = 'gene_id\tassembly\tchrom\tstart_1based\tend_1based\nG\tDEMO1\tChr1\t100\t110\n', annotation = ''} = {}) =>
  input({vcf: `##fileformat=VCFv4.${version}\n##reference=DEMO1\n##contig=<ID=Chr1,length=1000>\n#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tS1\nChr1\t${pos}\tv\t${ref}\t${alt}\t.\tPASS\t${info}\tGT\t${gt}\n`,
    genes, annotation, materials: ''});
const gffGene = (chrom = 'Chr1', start = 100, end = 110, strand = '+') =>
  `##gff-version 3\n##genome-build DEMO1\n${chrom}\t.\tgene\t${start}\t${end}\t.\t${strand}\t.\tID=G\n`;

test('rejects TSV/GFF3 conflicts and accepts equivalent contigs and unspecified strands', () => {
  const genes = 'gene_id\tassembly\tchrom\tstart_1based\tend_1based\tstrand\nG\tDEMO1\tChr1\t100\t110\t+\n';
  for (const annotation of [gffGene('Chr2'), gffGene('Chr1', 101), gffGene('Chr1', 100, 111), gffGene('Chr1', 100, 110, '-')]) {
    assert.throws(() => synthetic({genes, annotation}), /基因表与 GFF3.*冲突/);
  }
  for (const strand of ['+', '.', '?']) {
    const output = synthetic({genes, annotation: gffGene('chr01', 100, 110, strand)});
    assert.equal(output.mapped, 1);
  }
  assert.throws(() => synthetic({annotation: gffGene().replace('DEMO1', 'OTHER')}), /组装/);
  assert.throws(() => synthetic({annotation: gffGene() + '1\t.\tgene\t100\t110\t.\t.\t.\tID=G\n1\t.\tgene\t100\t110\t.\t-\t.\tID=G\n'}), /多个基因区段/);
});

test('tracks assembly declarations and warns about undeclared coordinate sources, keeping ID-only', () => {
  const output = synthetic({genes: 'gene_id\nG\n', annotation: gffGene().replace('##genome-build DEMO1\n', '')});
  assert.match(output.catalog[0].locus.basis, /未声明组装/);
  assert.deepEqual(output.catalog[0].assemblyEvidence, {vcf: ['DEMO1'], explicit: '', genes: null, gff3: []});
  const explicit = synthetic({genes: 'gene_id\tchrom\tstart_1based\tend_1based\nG\t1\t100\t110\n'});
  assert.match(explicit.catalog[0].locus.basis, /未声明组装/);
  const idOnly = synthetic({genes: 'gene_id\nG\n'});
  assert.equal(idOnly.catalog[0].locus, null);
  assert.equal(idOnly.axis.dictionary[idOnly.axis.materials[0][4][0]][0], 'pending_coordinate');
  assert.equal(synthetic({annotation: gffGene()}).catalog[0].locus.basis, '基因表区段');
});

test('derives legacy DEL span including anchor and both boundaries, using END for other legacy SVs', () => {
  for (const version of [0, 1, 2, 3]) {
    const output = synthetic({version});
    assert.equal(output.catalog[0].variants[0].end, 140);
    for (const [start, expected] of [[90, 1], [140, 1], [141, 0]]) {
      const genes = `gene_id\tchrom\tstart_1based\tend_1based\nG\t1\t${start}\t${start}\n`;
      assert.equal(synthetic({version, genes}).candidateRecords, expected);
    }
    assert.throws(() => synthetic({version, info: 'SVLEN=50'}), /DEL SVLEN/);
    for (const alt of ['<DUP>', '<INV>', '<CNV>']) {
      assert.throws(() => synthetic({version, alt, info: 'SVLEN=50'}), /跨度无法可靠解析/);
      assert.equal(synthetic({version, alt, info: 'END=140;SVLEN=50'}).catalog[0].variants[0].end, 140);
      assert.equal(synthetic({version, alt, info: 'END=140;SVLEN=0'}).catalog[0].variants[0].end, 140);
    }
  }
});

test('interprets modern SVLEN by type and original ALT index, with END conflict checks', () => {
  for (const version of [4, 5]) {
    for (const alt of ['<DEL>', '<DUP:TANDEM>', '<INV>', '<CNV>']) {
      for (const length of [-50, 50]) {
        assert.equal(synthetic({version, alt, info: 'SVLEN=' + length}).catalog[0].variants[0].end, 140);
      }
    }
    assert.equal(synthetic({version, alt: 'G,<DEL>', info: 'SVLEN=.,50'}).catalog[0].variants[0].end, 140);
    assert.equal(synthetic({version, alt: '<DEL>,<DUP>', info: 'SVLEN=10,50;END=140'}).catalog[0].variants[0].end, 140);
    assert.equal(synthetic({version, info: 'END=140'}).candidateRecords, 1);
    assert.throws(() => synthetic({version, alt: '<DEL>,<DUP>', info: 'END=140'}), /跨度无法可靠解析/);
    assert.throws(() => synthetic({version, info: 'SVLEN=50;END=139'}), /冲突/);
    assert.throws(() => synthetic({version, alt: '<DEL>,<DUP>', info: 'SVLEN=50'}), /原始 ALT/);
    assert.equal(synthetic({version, alt: '<INS>', info: 'SVLEN=500'}).candidateRecords, 0);
    assert.throws(() => synthetic({version, alt: '<INS>', info: 'SVLEN=500;END=590'}), /INS 的 END/);
  }
});

test('rejects unresolved SV spans explicitly, even outside the target interval', () => {
  for (const info of ['.', 'END=x', 'END=89', 'SVLEN=0', 'SVLEN=x', 'END=140;END=150',
    'SVLEN=-50;IMPRECISE', 'SVLEN=-50;CIPOS=-5,5', 'SVLEN=-50;CIEND=-5,5']) {
    assert.throws(() => synthetic({info}));
  }
  assert.throws(() => synthetic({alt: '<OTHER>', info: 'END=140'}), /不支持的符号/);

  assert.throws(() => synthetic({version: 3, alt: '<INS>', info: 'SVLEN=-50'}), /INS 应为正/);
});


test('retains BND local anchor observations with visible global and raw limitations', () => {
  for (const alt of ['A]Chr2:200]', '.A', '<BND>']) {
    const outside = synthetic({alt, info: 'END=500'});
    assert.equal(outside.candidateRecords, 0);
    assert.match(outside.catalog[0].locus.basis, /无重叠不代表无该事件/);
    assert.match(outside.warnings[0], /未解析远端/);
    const local = synthetic({alt, pos: 100, info: 'END=500'});
    assert.equal(local.catalog[0].variants[0].end, 100);
    assert.match(local.raw[0][1][0], /仅观察本端锚点/);
    assert.equal(local.axis.dictionary[local.axis.materials[0][4][0]][0], 'observed_alt');
  }
  assert.equal(synthetic({version: 5, alt: 'A]Chr2:200],<DEL>', info: 'SVLEN=.,50'}).catalog[0].variants[0].end, 140);
});

test('matches each called ALT to the target span while retaining complete original GTs', () => {
  for (const [gt, expected] of [['1/1','observed_alt'], ['1|2','observed_alt'], ['2/2','missing_or_uncovered'],
    ['0/2','missing_or_uncovered'], ['0/0','observed_ref'], ['./1','missing_or_uncovered']]) {
    const result = synthetic({alt: '<DEL>,G', info: 'SVLEN=-50,.', gt});
    assert.equal(result.axis.dictionary[result.axis.materials[0][4][0]][0], expected, gt);
    assert.ok(result.raw[0][1][0].includes('GT=' + gt));
    assert.match(result.raw[0][1][0], /重叠本区段的 ALT 序号 1/);
    assert.equal(result.candidateRecords, 1);
  }
});
