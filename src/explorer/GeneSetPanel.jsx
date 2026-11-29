import React,{useEffect,useState} from 'react';
import {useLocale} from './locale.jsx';
import {geneSetFiles,geneSetFolder,geneSetKey,loadGeneSet,loadParentCalls} from './geneSets.js';
import {markerCallStates,markerSelections} from './markerSet.js';
import './geneSet.css';

const types={
  gene_model:['参考基因模型','Reference gene model'],
  reference_candidate:['参考候选','Reference candidate'],
  cluster_span:['参考成员跨度','Reference member span'],
  mapped_interval:['侧翼标记定位区段','Flanking-marker interval'],
  qtl_interval:['原文 QTL 支持区段','Published QTL support interval'],
  donor_sequence:['供体序列或模型','Donor sequence or model'],
  linked_event:['已核 REF 的位点','Site with reference allele checked'],
  unlocated:['缺目标区段','Target interval unresolved'],
};
const statuses={
  identified:['已有定义的分子调用','Defined molecular calls'],
  partial_definition:['部分组成位点','Partial definition'],
  source_support_only:['来源代理或候选','Source proxy or candidate'],
  unresolved:['定义或调用缺失','Definition or calls unavailable'],
};
const fileLabels={
  members:['标记与文献证据','Markers and publications'],
  regions:['区段及坐标依据','Intervals and provenance'],
  population_status:['群体调用','Population calls'],
  phenotype_stats:['分组表型','Phenotype summaries'],
};
const reviewLabels={
  reference:['单参考锚点','Single reference anchor'],
  cluster:['同簇或多成员','Cluster or multiple members'],
  conflict:['参考身份有冲突','Conflicting reference identities'],
  mapped_candidate:['文献区段及参考候选','Mapped interval and reference candidate'],
  mapping:['定位区段，缺唯一模型','Mapped interval without a unique model'],
  donor:['供体或非共线区段','Donor or non-collinear interval'],
  label:['目标区段待定','Target interval unresolved'],
};

export function GeneSetSelect({entries,selection,onChange,includeAll=true}){
  const {language}=useLocale(),zh=language==='zh';
  return <label className="gene-set-choice">
    <span>{zh?'基因集版本':'Gene set version'}</span>
    <select value={selection} onChange={e=>onChange(e.target.value)}>
      {includeAll&&<option value="">{zh?'全部基因':'All genes'}</option>}
      {entries.map(e=><option key={geneSetKey(e)} value={geneSetKey(e)}>{(zh?e.label_zh:e.label)??e.label} · {e.version}</option>)}
    </select>
  </label>;
}

function Source({value}){
  if(value.startsWith('https://'))return <a href={value} target="_blank" rel="noreferrer">{value}</a>;
  if(/^10\.\d+\//.test(value))return <a href={'https://doi.org/'+encodeURI(value)} target="_blank" rel="noreferrer">{value}</a>;
  return value;
}

function TsvTable({head,rows}){
  return <div className="gene-set-scroll"><table><thead><tr>{head.map(label=><th key={label} scope="col">{label}</th>)}</tr></thead>
    <tbody>{rows.map((row,i)=><tr key={i}>{row.map((value,j)=><td key={j}>{value}</td>)}</tr>)}</tbody></table></div>;
}


export function useGeneSet(entry){
  const [result,setResult]=useState(null),[attempt,setAttempt]=useState(0);
  useEffect(()=>{
    if(!entry)return;
    const controller=new AbortController();
    loadGeneSet(import.meta.env.BASE_URL,entry,controller.signal).then(payload=>{
      if(!controller.signal.aborted)setResult({entry,attempt,payload});
    },problem=>{
      if(!controller.signal.aborted)setResult({entry,attempt,error:problem.message});
    });
    return()=>controller.abort();
  },[entry,attempt]);
  const current=result?.entry===entry&&result?.attempt===attempt?result:null;
  return {payload:current?.payload,error:current?.error,retry:()=>setAttempt(n=>n+1)};
}

export function MarkerScope({marker,model}){
  const {language}=useLocale(),zh=language==='zh';
  const identity=reviewLabels[marker.review_status]?.[zh?0:1];
  return <span className="marker-scope">{identity}{model&&' · '+(zh?'参考模型':'Reference model')+' '+model.msu}</span>;
}

export function MarkerRegions({regions,models,model,requested,onModel}){
  const {language}=useLocale(),zh=language==='zh',label=pair=>pair?.[zh?0:1];
  return <div className="marker-section">
    <h3>{zh?'定位区段':'Mapping intervals'}</h3>
    <TsvTable head={zh?['区段类型','组装','坐标（1 基、含端点）','模型或边界','定位依据']:
      ['Interval type','Assembly','Coordinates (1-based, inclusive)','Model or limits','Mapping evidence']}
      rows={regions.map(r=>[label(types[r.kind]),r.assembly||'—',r.start?r.chromosome+':'+r.start+'–'+r.end:r.chromosome||'—',
        r.model||'—',<><span lang="zh-CN">{r.basis}{r.note?' · '+r.note:''}</span>{r.source&&<> · <Source value={r.source}/></>}</>])}/>
    {models.length>0&&<label className="marker-model-choice">
      {zh?'区域分析参考模型':'Reference model for regional analysis'}
      <select value={model?.gene.id??(requested==='evidence'?'evidence':'')} onChange={event=>onModel(event.target.value)}>
        <option value="" disabled>{zh?'选择已列参考模型':'Select a reference model'}</option>
        <option value="evidence">{zh?'仅查看标记证据':'Marker evidence only'}</option>
        {models.map(m=><option key={m.gene.id} value={m.gene.id}>{m.gene.name} · {m.msu}{m.candidate?(zh?' · 候选对应':' · candidate link'):''}</option>)}
      </select>
    </label>}
  </div>;
}

const callStateLabels={
  identified:['已判','Identified'],partial_definition:['部分','Partial'],supporting_only:['代理','Proxy'],
  unphased_heterozygous:['未定相','Unphased'],missing_or_uncovered:['缺失','Missing'],
  other_observed_allele:['其他等位','Other alleles'],unidentifiable:['定义或调用不足','Insufficient definition or calls'],
  outside_roster:['不在名录','Outside roster'],
};

export function MarkerCalls({entry,marker,cohort,panels}){
  const {language}=useLocale(),zh=language==='zh',label=pair=>pair?.[zh?0:1];
  const [result,setResult]=useState(null),[attempt,setAttempt]=useState(0);
  const id=marker.marker_id;
  useEffect(()=>{
    if(!entry.parent_calls)return;
    const controller=new AbortController();
    loadParentCalls(import.meta.env.BASE_URL,entry,id,controller.signal).then(calls=>{
      if(!controller.signal.aborted)setResult({entry,id,attempt,calls});
    },problem=>{
      if(!controller.signal.aborted)setResult({entry,id,attempt,error:problem.message});
    });
    return()=>controller.abort();
  },[entry,id,attempt]);
  const current=result?.entry===entry&&result?.id===id&&result?.attempt===attempt?result:null;
  const selected=current?.calls?markerSelections(cohort,current.calls):[];
  const typed=selected.flatMap(row=>[...row.groups].map(([state,count])=>[row.name,state,count]));
  return <div className="marker-section">
    {entry.parent_calls&&!current&&<p role="status">{zh?'正在读取标记分型…':'Loading marker calls…'}</p>}
    {current?.error&&<p role="alert">{current.error} <button type="button" onClick={()=>setAttempt(n=>n+1)}>{zh?'重试':'Retry'}</button></p>}
    {current?.calls&&(selected.length?<TsvTable head={[zh?'当前数据集':'Selected dataset',zh?'材料':'Accessions',
      ...markerCallStates.map(state=>label(callStateLabels[state]))]}
      rows={selected.map(row=>[row.name,row.count,...markerCallStates.map(state=>row.states[state])])}/>:<p>{zh?'当前筛选无材料。':'No accessions match the current filters.'}</p>)}
    {typed.length>0&&<details><summary>{zh?'查看已判型组合':'Identified genotypes'}</summary>
      <TsvTable head={zh?['数据集','分型','材料数']:['Dataset','Genotype','Accessions']} rows={typed}/></details>}
    <details open={!entry.parent_calls||undefined}><summary>{zh?'冻结名录对照':'Frozen roster comparison'}</summary>
      <p className="footnote">{zh?'名录对照保留原证据版本。上表只统计当前选择的材料，按数据集与原始材料编号对接。':
        'Roster values retain the source evidence version. Selected data are joined by dataset and accession ID.'}</p>
      <TsvTable head={zh?['群体','材料','判定范围','已判','部分','代理','未定相','缺失或未定型','其他']:
        ['Panel','Roster','Evidence scope','Identified','Partial','Proxy','Unphased','Missing or unresolved','Other']}
        rows={panels.map(p=>[p.panel,p.roster_n,label(statuses[p.status]),p.identified_n,p.partial_definition_n,
          p.supporting_only_n,p.unphased_heterozygous_n,p.missing_or_uncovered_n,p.other_observed_allele_n])}/>
    </details>
  </div>;
}

export function MarkerPhenotypes({rows}){
  const {language}=useLocale(),zh=language==='zh';
  if(!rows.length)return <p>{zh?'当前标记暂无按材料连接的分型组表型。':'No matched phenotype summary for this marker.'}</p>;
  return <div className="marker-section"><TsvTable head={zh?['群体','测定','分型','实测 n','中位数','单位']:
    ['Panel','Assay','Genotype','Measured n','Median','Unit']}
    rows={rows.filter(p=>p.group==='全部').map(p=>[p.panel,p.endpoint,p.genotype,p.measured_n,p.median,p.unit])}/>
    <p className="footnote">{zh?'证据版本内的描述统计。':'Descriptive summaries for the evidence release.'}</p></div>;
}

export function MarkerEvidence({marker,entry}){
  return <div className="marker-section">
    {marker.aliases&&<p lang="zh-CN">{marker.aliases.split(';').map(item=>item.replace('|',' · ')).join(' / ')}</p>}
    <p lang="zh-CN">{marker.effect} {marker.method}。{marker.gap}</p>
    <div className="gene-set-downloads">{marker.references.split(';').filter(Boolean).map(ref=><Source key={ref} value={ref}/>)}</div>
    <MarkerDownloads entry={entry}/>
  </div>;
}

export function MarkerDownloads({entry}){
  const {language}=useLocale();
  const root=import.meta.env.BASE_URL+geneSetFolder(entry);
  return <div className="gene-set-downloads">{Object.keys(geneSetFiles).map(key=>
    <a key={key} href={root+key+'.txt'} download>{fileLabels[key][language==='zh'?0:1]}</a>)}</div>;
}
