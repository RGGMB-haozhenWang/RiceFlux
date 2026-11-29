import React,{useEffect,useMemo,useState} from 'react';
import {useLocale} from './locale.jsx';
import {AccessionPicker} from './BreederTasks.jsx';
import {GeneSetSelect} from './GeneSetPanel.jsx';
import {geneSetKey,loadGeneSet,loadParentCalls,publicCoreGenes,publicCoreSet} from './geneSets.js';
import {geneSchemes,statusText,typeMaterial} from './jointHaplotypes.js';
import {isAssayed} from './catalog.js';
import {materialKey} from './breeder.js';
import {downloadTable} from './formats.js';
import {useGeneCalls} from './useGeneCalls.js';

const sourceLabels={
  identified:['已按定义判型','Identified by definition'],
  partial_definition:['仅部分组成位点','Partial components'],
  supporting_only:['来源代理或候选','Source proxy or candidate'],
  unphased_heterozygous:['未定相杂合','Unphased heterozygote'],
  other_observed_allele:['其他已观察等位','Other observed allele'],
  missing_or_uncovered:['缺失或未覆盖','Missing or uncovered'],
  unidentifiable:['定义或调用不足','Insufficient definition or calls'],
  roster_missing:['未纳入该标记分型名录','Outside this marker’s call roster'],
};
const observedLabels={
  called:['有分型','Called'],
  missing:['分型缺失','Missing calls'],
  heterozygous:['含杂合位点','Contains heterozygous sites'],
  both:['缺失且含杂合','Missing and heterozygous'],
  unmatched:['纯合型未匹配定义','Homozygous profile outside definitions'],
  ambiguous:['匹配多个型名','Multiple labels match'],
  uncovered:['定义位点未覆盖','Definition sites uncovered'],
  no_sites:['无分型位点','No typing sites'],
};

export function publicParentScheme(data,gene,parents){
  const variants=gene.variants.filter(site=>parents.some(parent=>isAssayed(parent,site)));
  const schemes=geneSchemes({...gene,variants},data.evidence);
  return schemes.find(s=>s.ready&&s.kind==='literature'&&parents.every(p=>s.markers.every(m=>isAssayed(p,m))))??
    schemes.find(s=>s.id==='observed');
}

export function CoreParents({data,candidates,initialParents,settings,onChange}){
  const {language,t}=useLocale(),zh=language==='zh',text=(zhText,enText)=>zh?zhText:enText;
  const versions=data.geneSets??[];
  const entry=versions.find(item=>geneSetKey(item)===settings.geneSet);
  const setKey=geneSetKey(entry??publicCoreSet);
  const [query,setQuery]=useState(''),[loaded,setLoaded]=useState(null),[attempt,retry]=useState(0);
  const [loadedCalls,setLoadedCalls]=useState(null);
  const [showRaw,setShowRaw]=useState(false);
  const chosenKeys=settings.parentKeys??initialParents.map(materialKey);
  const byParent=useMemo(()=>new Map(candidates.map(p=>[materialKey(p),p])),[candidates]);
  const parents=chosenKeys.map(key=>byParent.get(key)).filter(Boolean);
  const selectedIds=settings.genesBySet?.[setKey]??[];
  const matchesLoading=loaded?.entry===entry;
  const markerData=matchesLoading?loaded?.data:null;
  const error=matchesLoading?loaded?.error:null;
  useEffect(()=>{
    if(!entry)return;
    const controller=new AbortController();
    loadGeneSet(import.meta.env.BASE_URL,entry,controller.signal).then(data=>{
      if(!controller.signal.aborted)setLoaded({entry,data});
    },problem=>{if(!controller.signal.aborted)setLoaded({entry,error:problem.message});});
    return()=>controller.abort();
  },[entry,attempt]);
  const publicGenes=useMemo(()=>publicCoreGenes(data),[data]);
  const members=entry?markerData?.members??[]:publicGenes.map(g=>({marker_id:g.id,marker:g.name,
    aliases:[g.catalog.msu,g.catalog.rap,...(g.catalog.aliases??[])].filter(Boolean).join(' ')}));
  const memberIds=new Set(members.map(row=>row.marker_id));
  const picked=selectedIds.filter(id=>memberIds.has(id));
  const pickedKey=JSON.stringify(picked);
  const hasParents=parents.length>0;
  const publicCalls=useGeneCalls(data,entry?[]:picked,!entry&&hasParents&&picked.length>0);
  useEffect(()=>{
    if(!entry?.parent_calls||!hasParents||!picked.length)return;
    const controller=new AbortController();
    Promise.all(picked.map(async id=>[id,await loadParentCalls(import.meta.env.BASE_URL,entry,id,controller.signal)]))
      .then(rows=>{
        if(!controller.signal.aborted)setLoadedCalls({entry,key:pickedKey,values:new Map(rows)});
      },problem=>{
        if(!controller.signal.aborted)setLoadedCalls({entry,key:pickedKey,error:problem.message});
      });
    return()=>controller.abort();
  },[entry,hasParents,pickedKey,attempt]);
  const relevantCalls=loadedCalls&&loadedCalls.entry===entry&&loadedCalls.key===pickedKey?loadedCalls:null;
  const busy=hasParents&&picked.length>0&&(entry?entry.parent_calls&&!relevantCalls:!publicCalls.ready);
  const callError=entry?relevantCalls?.error:publicCalls.error;
  const memberById=new Map(members.map(row=>[row.marker_id,row]));
  const genesById=new Map(publicGenes.map(g=>[g.id,g]));
  const versionById=new Map(data.meta.datasets.map(d=>[d.id,d.version]));
  const rows=hasParents&&!busy&&!callError?picked.map(id=>{
    const member=memberById.get(id);
    const scheme=entry?null:publicParentScheme(data,genesById.get(id),parents);
    const mode=entry?(entry.parent_calls?'frozen_marker':'definition_only'):scheme.kind;
    const calls=parents.map(parent=>{
      if(entry){
        const row=relevantCalls?.values?.get(id)?.get(materialKey(parent));
        const status=row?.identification_status??(entry.parent_calls?'roster_missing':'unidentifiable');
        const raw=row?.raw_component_calls??'';
        return {status,genotype:status==='identified'?row.classification:'',raw,
          basis:status==='roster_missing'?'':mode};
      }
      const call=typeMaterial(parent,scheme);
      return {status:call.status,genotype:call.label,raw:call.bases,basis:parent.genotype_evidence};
    });
    return {member,mode,calls};
  }):[];
  const search=query.trim().normalize('NFKC').toLowerCase();
  const matches=members.filter(row=>[row.marker,row.aliases,
    ...(markerData?.regionsByMarker.get(row.marker_id)??[]).map(r=>r.model)].join(' ').normalize('NFKC').toLowerCase().includes(search));
  function toggleGene(id){
    const ids=picked.includes(id)?picked.filter(value=>value!==id):[...picked,id];
    onChange({genesBySet:{...settings.genesBySet,[setKey]:ids}});
  }
  function exportRows(){
    const values=rows.flatMap(row=>parents.map((p,index)=>({
      dataset_id:p.dataset_id,dataset_version:versionById.get(p.dataset_id),sample_id:p.source_sample_id??p.id,
      sample_name:p.name,gene_set:setKey,marker_id:row.member.marker_id,marker:row.member.marker,typing_definition:row.mode,
      ...row.calls[index],
    })));
    downloadTable({filename:'riceflux_core_parents.txt',columns:Object.keys(values[0])},values);
  }
  const modeLabel=mode=>({
    literature:text('文献位点组合','Literature marker profile'),observed:text('观测标记型','Observed marker profile'),
    frozen_marker:text('已核对标记记录','Reviewed marker record'),definition_only:text('仅定义','Definition only'),
  })[mode];
  const sourceLabel=status=>{
    const pairs=entry?sourceLabels:observedLabels;
    return pairs[status]?.[zh?0:1]??statusText[status]??status;
  };
  return <section className="breeder-card core-parents" aria-label={text('亲本核心基因','Core genes in parents')}>
    <h2>{text('亲本核心基因','Core genes in parents')}</h2>
    <div className="core-parents-controls">
      <GeneSetSelect includeAll={false} entries={[publicCoreSet,...versions]} selection={setKey}
        onChange={geneSet=>{onChange({geneSet});setQuery('');}}/>
      <label>{text('亲本数据集','Parent dataset')}
        <select value={settings.dataset??''} onChange={event=>onChange({dataset:event.target.value})}>
          <option value="">{text('当前已加载数据集','All loaded datasets')}</option>
          {data.meta.datasets.map(d=><option key={d.id} value={d.id}>{d.name} · {d.version}</option>)}
        </select>
      </label>
    </div>
    <AccessionPicker label={text('添加亲本','Add parent')}
      searchLabel={text('搜索亲本','Search parents')} samples={candidates.filter(p=>
        (!settings.dataset||p.dataset_id===settings.dataset)&&!chosenKeys.includes(materialKey(p)))} selected={null}
      onPick={parent=>onChange({parentKeys:[...chosenKeys,materialKey(parent)]})}/>
    {parents.length>0&&<div className="core-parent-chips">
      {parents.map(p=><button type="button" className="review-link" key={materialKey(p)}
        aria-label={text('移除亲本','Remove parent')+' '+(p.source_sample_id??p.id)}
        onClick={()=>onChange({parentKeys:chosenKeys.filter(key=>key!==materialKey(p))})}>
        {p.name||p.source_sample_id} · {p.source_sample_id??p.id} ×
      </button>)}
    </div>}
    <fieldset className="core-parent-genes">
      <legend>{text('选择要展示的基因或标记','Select genes or markers to display')}</legend>
      <input type="search" value={query} onChange={e=>setQuery(e.target.value)}
        aria-label={text('搜索核心基因','Search core genes')} placeholder={text('基因名、别名或 ID','Gene, alias or ID')}/>
      <div className="core-gene-options">{matches.map(row=><label key={row.marker_id}>
        <input type="checkbox" checked={picked.includes(row.marker_id)} onChange={()=>toggleGene(row.marker_id)}/>
        {row.marker}
      </label>)}</div>
      {members.length>0&&matches.length===0&&<p role="status">{text('没有匹配的基因或标记。','No matching genes or markers.')}</p>}
    </fieldset>
    {error&&<p role="alert">{error} <button type="button" className="review-link" onClick={()=>{setLoaded(null);retry(n=>n+1);}}>{text('重试','Retry')}</button></p>}
    {entry&&!matchesLoading&&<p role="status">{text('正在载入基因集…','Loading gene set…')}</p>}
    {!hasParents&&<p className="breeder-note">{text('添加一份或多份亲本以查看分型。','Add one or more parents to view genotypes.')}</p>}
    {hasParents&&members.length>0&&!picked.length&&<p className="breeder-note">{text('请选择要展示的核心基因。','Choose core genes to display.')}</p>}
    {busy&&<p role="status">{text('正在载入所选亲本分型…','Loading selected parent calls…')}</p>}
    {callError&&<p role="alert">{callError} <button type="button" className="review-link" onClick={()=>{
      if(entry){setLoadedCalls(null);retry(n=>n+1);}else publicCalls.retry();
    }}>{text('重试','Retry')}</button></p>}
    {rows.length>0&&<>
      {entry&&<p className="breeder-note">{text('调用来自基因集绑定的名录。代理调用和缺失状态按来源显示。',
        'Calls use the roster bound to the gene set. Proxy and missing states retain their source status.')}</p>}
      <div className="matrix-scroll"><table className="individual-table core-parent-matrix">
        <thead><tr><th scope="col">{text('基因或标记','Gene or marker')}</th>
          {parents.map(p=><th scope="col" key={materialKey(p)}>{p.name||p.source_sample_id}
            <small>{p.source_sample_id??p.id} · {p.dataset_name??p.dataset_id}</small></th>)}
        </tr></thead>
        <tbody>{rows.map(row=><tr key={row.member.marker_id}>
          <th scope="row">{row.member.marker}<small>{modeLabel(row.mode)}</small></th>
          {row.calls.map((call,i)=><td key={materialKey(parents[i])}>
            <strong>{t(call.genotype)||sourceLabel(call.status)}</strong>
            {call.genotype&&<small>{sourceLabel(call.status)}</small>}
            {showRaw&&call.raw&&<small className="core-parent-raw">{call.raw}</small>}
          </td>)}
        </tr>)}</tbody>
      </table></div>
      <div className="review-footer"><label><input type="checkbox" checked={showRaw} onChange={e=>setShowRaw(e.target.checked)}/>{text('显示组成位点调用','Show component calls')}</label>
        <button className="review-link" type="button" onClick={exportRows}>{text('下载亲本分型 TXT','Download parent calls TXT')}</button></div>
    </>}
  </section>;
}
