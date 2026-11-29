import {readText} from './assets.js';
import {readTable} from './datasets.js';

export const geneSetKey=entry=>entry.id+'@'+entry.version;
export const geneSetFiles={
  members:['marker_id','marker','trait','input_type','review_status','aliases','method','effect','gap','references'],
  regions:['marker_id','kind','assembly','chromosome','start','end','model','basis','note','source'],
  population_status:['marker_id','panel','roster_n','status','identified_n','partial_definition_n','supporting_only_n','unphased_heterozygous_n','missing_or_uncovered_n','other_observed_allele_n'],
  phenotype_stats:['marker_id','panel','endpoint','unit','group','genotype','measured_n','median'],
};

const safeId=/^[a-z][a-z0-9_-]*$/;
const safeVersion=/^[0-9][0-9a-z.-]*$/;
export const regionKinds=['gene_model','reference_candidate','cluster_span','mapped_interval','qtl_interval','donor_sequence','linked_event','unlocated'];

export function geneSetIndex(entries=[]){
  if(!Array.isArray(entries)||entries.some(e=>!e||typeof e.id!=='string'||!safeId.test(e.id)||typeof e.version!=='string'||!safeVersion.test(e.version)||
    (e.parent_calls!==undefined&&typeof e.parent_calls!=='boolean')||
    typeof e.label!=='string'||!e.label.trim()||!Number.isSafeInteger(e.count)||e.count<1)||
    new Set(entries.map(geneSetKey)).size!==entries.length)throw Error('基因集版本索引无效');
  return entries;
}

export function readGeneSet(entry,texts){
  const tables=Object.fromEntries(Object.entries(geneSetFiles).map(([key,fields])=>
    [key,readTable(texts[key],fields,key).objects()]));
  const {members,regions,population_status,phenotype_stats}=tables;
  const ids=new Set(members.map(row=>row.marker_id));
  if(ids.size!==entry.count||members.length!==entry.count||
    members.some(row=>!safeId.test(row.marker_id)||!row.marker))throw Error('基因集成员编号或计数无效');
  const rowsByMarker=rows=>Map.groupBy(rows,row=>row.marker_id);
  const regionsByMarker=rowsByMarker(regions),populationsByMarker=rowsByMarker(population_status);
  if([regions,population_status,phenotype_stats].some(rows=>rows.some(row=>!ids.has(row.marker_id)))||
    regionsByMarker.size!==ids.size||populationsByMarker.size!==ids.size)throw Error('基因集外键或覆盖无效');
  for(const row of regions){
    const hasBounds=Boolean(row.start||row.end);
    if(!regionKinds.includes(row.kind)||hasBounds&&(!row.assembly||!row.chromosome||
      !/^\d+$/.test(row.start)||!/^\d+$/.test(row.end)||Number(row.start)<1||Number(row.end)<Number(row.start))||
      hasBounds&&row.kind==='unlocated')throw Error('基因集区段无效：'+row.marker_id);
  }
  const callColumns=geneSetFiles.population_status.slice(4);
  for(const calls of populationsByMarker.values()){
    if(new Set(calls.map(row=>row.panel)).size!==calls.length||calls.some(row=>
      ['roster_n',...callColumns].some(key=>!/^\d+$/.test(row[key]))||
      callColumns.reduce((n,key)=>n+Number(row[key]),0)!==Number(row.roster_n)))throw Error('基因集群体计数不一致');
  }
  return {members,regionsByMarker,populationsByMarker,phenotypesByMarker:rowsByMarker(phenotype_stats)};
}

export const geneSetFolder=entry=>'gene_sets/'+entry.id+'/'+entry.version+'/';

export async function loadGeneSet(base,entry,signal){
  const root=base+geneSetFolder(entry);
  const texts=await Promise.all(Object.keys(geneSetFiles).map(async key=>
    [key,await readText(root+key+'.txt',signal)]));
  return readGeneSet(entry,Object.fromEntries(texts));
}

// The public core set is already present in the released reference annotation.
export const publicCoreSet={id:'core50',label:'Core 50',label_zh:'公开核心 50',version:'4.0'};
export const publicCoreGenes=data=>data.genes.filter(g=>g.catalog?.core&&!g.catalog?.historical);
export const parentCallFields=['dataset_id','sample_id','identification_status','classification','raw_component_calls'];
export const parentCallPath=id=>{
  if(typeof id!=='string'||!safeId.test(id))throw Error('标记编号无效');
  return 'parent_calls/'+id+'.txt.gz';
};
const parentStatuses=new Set(['identified','partial_definition','supporting_only','unphased_heterozygous',
  'missing_or_uncovered','unidentifiable','other_observed_allele']);

export function readParentCalls(text){
  const calls=new Map();
  for(const row of readTable(text,parentCallFields,'parent calls').objects()){
    const key=JSON.stringify([row.dataset_id,row.sample_id]);
    if(!row.dataset_id||!row.sample_id||!parentStatuses.has(row.identification_status)||calls.has(key))throw Error('逐材料标记调用无效');
    calls.set(key,row);
  }
  return calls;
}

export async function loadParentCalls(base,entry,id,signal){
  return readParentCalls(await readText(base+geneSetFolder(entry)+parentCallPath(id),signal));
}
