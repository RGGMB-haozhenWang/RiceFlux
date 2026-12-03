import assert from 'node:assert/strict';
import {execFileSync, spawnSync} from 'node:child_process';
import {createHash} from 'node:crypto';
import {mkdtempSync, writeFileSync, rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {test} from 'node:test';

const cli = join(import.meta.dirname,'riceflux-query.mjs');
const env = {...process.env};
delete env.RICEFLUX_EVIDENCE_DIR;
const run = (...args) => JSON.parse(execFileSync(process.execPath,[cli,...args,'--format','json'],{env,encoding:'utf8'}));
const sha = value => createHash('sha256').update(value).digest('hex');

function input(t, genotypeEvidence='G_chip') {
  const root = mkdtempSync(join(tmpdir(),'riceflux-query-'));
  t.after(()=>rmSync(root,{recursive:true}));
  const tables = {
    samples:'sample_id\tname\tmaterial_type\tsource_group\tsubspecies\tregion\nT\tLong\tcultivar\tXI\tindica\tNA\nG\tShort\tcultivar\tXI\tindica\tNA\nH\tHet\tcultivar\tXI\tindica\tNA\nM\tPartial\tcultivar\tXI\tindica\tNA\n',
    variants:'marker_id\tgene_id\tchr\tposition\tref\talt\nChr03:16733441\tOs03g0407400\tChr3\t16733441\tG\tT,A\n',
    genotypes:'sample_id\tChr03:16733441\nG\t0/0\nM\t1/.\nT\t1/1\nH\t1/2\n',
    environments:'environment_id\ttrait_id\ttrait_name\tunit\tcategory\tfamily\tassay\tsite\tyear\ne1\tlength\t粒长\tmm\t粒形\tlength\tTest study\tSite A\t2025\n',
    phenotypes:'sample_id\te1\nT\t8.1\nG\t7.3\nH\t8.0\nM\tNA\n',
  };
  const files = Object.fromEntries(Object.keys(tables).map(key=>[key,key+'.tsv']));
  for (const [key,value] of Object.entries(tables)) writeFileSync(join(root,files[key]),value);
  const manifest=join(root,'manifest.json');
  writeFileSync(manifest,JSON.stringify({
    schema:'RiceFlux tables 1.2',id:'test_cultivars',name:'Fixture only',version:'1',
    assembly:'IRGSP-1.0/MSU7',source:'Synthetic regression test',genotype_evidence:genotypeEvidence,
    files,sha256:Object.fromEntries(Object.entries(tables).map(([key,value])=>[key,sha(value)])),
    counts:{samples:4,variants:1,environments:1},
  }));
  return {root,manifest};
}

test('standalone data compares the actual alleles even with a multiallelic GT and unordered material rows',t=>{
  const {manifest} = input(t);
  const validated = run('validate','--bundle',manifest).rows[0];
  assert.equal(validated.status,'validated');
  assert.equal(validated.samples,4);
  const counts=run('haplotypes','--bundle',manifest,'--contrast','gs3_t_vs_g').rows[0];
  assert.deepEqual([counts.target,counts.control,counts.heterozygous,counts.missing],[1,1,1,1]);
  const site=run('sites','--bundle',manifest,'--gene','Os03g0407400','--sample','H').rows[0];
  assert.equal(site.call,'T/A');
  assert.equal(site.site_key,'MSU7:Chr03:16733441:G:SNP');
  const data=run('analysis-input','--bundle',manifest,'--contrast','gs3_t_vs_g');
  const measured=data.datasets[0].contrasts[0].scopes[0].endpoints[0];
  assert.deepEqual(measured.target_values,[['T',8.1]]);
  assert.deepEqual(measured.control_values,[['G',7.3]]);
});

test('projected data can be queried but does not qualify as directly observed haplotype evidence',t=>{
  const {manifest}=input(t,'G_projected');
  const counts=run('haplotypes','--bundle',manifest,'--contrast','gs3_t_vs_g').rows[0];
  assert.equal(counts.unresolved_definition,4);
  assert.equal(counts.site_status[0].status,'genotype_evidence_not_eligible');
  assert.equal(run('sites','--bundle',manifest,'--gene','GS3').rows[0].genotype_evidence,'G_projected');
});

test('a source table hash mismatch fails before exposing parsed data',t=>{
  const {root,manifest}=input(t);
  writeFileSync(join(root,'phenotypes.tsv'),'sample_id\te1\nT\t123\n');
  const result=spawnSync(process.execPath,[cli,'validate','--bundle',manifest],{env,encoding:'utf8'});
  assert.equal(result.status,1);
  assert.match(result.stderr,/哈希不匹配/);
  assert.equal(result.stdout,'');
});

test('a SNP-only regional VCF imports into canonical tables and feeds the same CLI',t=>{
  const {manifest,root}=input(t);
  const spec={schema:'RiceFlux tables 1.3',id:'vcf_trial',name:'VCF fixture',version:'1',
    assembly:'IRGSP-1.0/MSU7',source:'Synthetic VCF',genotype_evidence:'G_chip'};
  writeFileSync(manifest,JSON.stringify(spec));
  const vcf=join(root,'wx.vcf');
  writeFileSync(vcf,[
    '##fileformat=VCFv4.2',
    '##reference=IRGSP-1.0',
    '#CHROM\tPOS\tID\tREF\tALT\tQUAL\tFILTER\tINFO\tFORMAT\tT\tG\tH\tM',
    'Chr6\t1765761\twx-fixture\tT\tG\t.\tPASS\t.\tGT\t0/0\t1/1\t0/1\t./.',
    '',
  ].join('\n'));
  const output=join(root,'normalized');
  execFileSync(process.execPath,[join(import.meta.dirname,'intake-vcf.mjs'),vcf,root,manifest,output],{env});
  const path=join(output,'manifest.json');
  const row=run('validate','--bundle',path).rows[0];
  assert.equal(row.schema,'RiceFlux tables 1.3');
  assert.equal(row.variants,1);
  const calls=run('haplotypes','--bundle',path,'--contrast','wx_t_vs_g').rows[0];
  assert.equal(calls.target,1);
  assert.equal(calls.control,1);
  assert.equal(calls.site_status[0].site_key,'MSU7:Chr06:1765761:T:SNP');
  assert.match(calls.site_status[0].source_id,/^input_vcf_/);
});
