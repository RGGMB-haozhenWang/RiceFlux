export const panelDataset={'3K':'rice3k','6044':'rice6044',RiceNavi:'ricenavi404'};
export const markerCallStates=['identified','partial_definition','supporting_only','unphased_heterozygous',
  'missing_or_uncovered','other_observed_allele','unidentifiable','outside_roster'];

const referenceRows=rows=>rows.filter(r=>['gene_model','reference_candidate'].includes(r.kind)&&r.assembly==='MSU7'&&r.start);
const labelIds=row=>row.model.split(' / ');

export function markerSearchGenes(collection){
  if(!collection)return [];
  return collection.members.map(marker=>{
    const regions=collection.regionsByMarker.get(marker.marker_id);
    const ids=[...new Set(referenceRows(regions).flatMap(labelIds))];
    const aliases=marker.aliases.split(';').map(value=>value.split('|')[0]).filter(Boolean);
    return {id:marker.marker_id,name:marker.marker,marker,catalog:{
      sourceId:marker.marker_id,msu:ids.find(id=>id.startsWith('LOC_')),
      rap:ids.find(id=>/^Os\d/.test(id)),aliases:[...aliases,...ids,...regions.map(row=>row.model).filter(Boolean),marker.trait],
    }};
  });
}

export function markerModels(marker,regions,genes,requested=''){
  if(!marker)return {choices:[],selected:null};
  const choices=new Map();
  for(const region of referenceRows(regions)){
    const [msu,...rap]=labelIds(region);
    const matches=genes.filter(g=>g.model&&['MSU7','IRGSP-1.0'].includes(g.assembly)&&
      (g.catalog?.msu===msu||g.id===msu||rap.includes(g.id)||rap.includes(g.catalog?.rap))&&
      g.chromosome===region.chromosome&&g.gene_start===Number(region.start)&&g.gene_end===Number(region.end));
    if(matches.length===1)choices.set(matches[0].id,{gene:matches[0],msu,candidate:region.kind!=='gene_model'||marker.review_status!=='reference'});
    else for(const gene of matches)choices.set(gene.id,{gene,msu,candidate:true});
  }
  const models=[...choices.values()];
  return {choices:models,selected:requested==='evidence'?null:
    (choices.get(requested)??(models.length===1&&!models[0].candidate?models[0]:null))};
}

export function markerSelections(cohort,calls){
  const rows=new Map();
  for(const sample of cohort){
    const dataset=sample.dataset_id;
    let row=rows.get(dataset);
    if(!row){
      row={dataset,name:sample.dataset_name??dataset,count:0,states:Object.fromEntries(markerCallStates.map(key=>[key,0])),
        groups:new Map()};
      rows.set(dataset,row);
    }
    const call=calls.get(JSON.stringify([dataset,sample.source_sample_id??sample.id]));
    row.count++;
    row.states[call?.identification_status??'outside_roster']++;
    if(call?.identification_status==='identified'){
      row.groups.set(call.classification,(row.groups.get(call.classification)??0)+1);
    }
  }
  return [...rows.values()];
}
