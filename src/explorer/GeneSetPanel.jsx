import React,{useEffect,useState} from 'react';
import {useLocale} from './locale.jsx';
import {geneSetFiles,geneSetFolder,geneSetKey,loadGeneSet} from './geneSets.js';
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

export function GeneSetPanel({entry,selected,onSelect,onGene,catalog}){
  const {language}=useLocale(),zh=language==='zh',label=pair=>pair?.[zh?0:1];
  const [data,setData]=useState(null),[error,setError]=useState(''),[retry,setRetry]=useState(0);
  const [query,setQuery]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    setError('');
    loadGeneSet(import.meta.env.BASE_URL,entry,controller.signal).then(payload=>{
      if(!controller.signal.aborted)setData(payload);
    },problem=>{if(!controller.signal.aborted)setError(problem.message);});
    return()=>controller.abort();
  },[entry,retry]);
  if(error)return <main className="gene-set-panel"><p role="alert">{error}</p>
    <button type="button" onClick={()=>setRetry(n=>n+1)}>{zh?'重试':'Retry'}</button></main>;
  if(!data)return <main className="gene-set-panel"><p role="status">{zh?'正在载入基因集…':'Loading gene set…'}</p></main>;
  const {members,regionsByMarker,populationsByMarker,phenotypesByMarker}=data;
  const match=query.trim().normalize('NFKC').toLowerCase();
  const rows=members.filter(row=>[row.marker,row.trait,row.aliases,...regionsByMarker.get(row.marker_id).map(region=>region.model)]
    .join(' ').normalize('NFKC').toLowerCase().includes(match));
  const current=rows.find(row=>row.marker_id===selected)??rows[0];
  const regions=current?regionsByMarker.get(current.marker_id):[];
  const modelIds=new Set(regions.filter(r=>r.kind==='gene_model'||r.kind==='reference_candidate').map(r=>r.model.split(' / ')[0]));
  const linked=catalog.filter(g=>modelIds.has(g.catalog?.msu||g.id));
  const phenotype=current?(phenotypesByMarker.get(current.marker_id)??[]):[];
  const root=import.meta.env.BASE_URL+geneSetFolder(entry);
  return <main className="gene-set-panel">
    <header><h1>{entry.label}</h1>
      <div className="gene-set-downloads">{Object.keys(geneSetFiles).map(key=><a key={key} href={root+key+'.txt'} download>{label(fileLabels[key])}</a>)}</div>
    </header>
    <div className="gene-set-workbench">
      <aside aria-label={zh?'基因集成员':'Gene set members'}>
        <input type="search" value={query} onChange={e=>setQuery(e.target.value)}
          aria-label={zh?'搜索标记、别名或基因 ID':'Search markers, aliases or gene IDs'}
          placeholder={zh?'搜索标记、别名或基因 ID':'Search markers, aliases or gene IDs'}/>
        <span role="status">{rows.length} / {members.length}</span>
        <div className="gene-set-list">{rows.map(row=><button type="button" key={row.marker_id}
          aria-pressed={current?.marker_id===row.marker_id} onClick={()=>onSelect(row.marker_id)}>
          <strong>{row.marker}</strong><small>{label(reviewLabels[row.review_status])}</small>
        </button>)}</div>
      </aside>
      {current&&<article>
        <h2>{current.marker}</h2>
        <p className="gene-set-meta"><span lang="zh-CN">{current.trait}</span> · {current.input_type||'—'} · {label(reviewLabels[current.review_status])}</p>
        <h3>{zh?'定位区段':'Mapping intervals'}</h3>
        <TsvTable head={zh?['区段类型','组装','坐标（1 基、含端点）','模型或边界','定位依据']:
          ['Interval type','Assembly','Coordinates (1-based, inclusive)','Model or limits','Mapping evidence']}
          rows={regions.map(r=>[label(types[r.kind]),r.assembly||'—',r.start?r.chromosome+':'+r.start+'–'+r.end:r.chromosome||'—',
            r.model||'—',<><span lang="zh-CN">{r.basis}{r.note?' · '+r.note:''}</span>{r.source&&<> · <Source value={r.source}/></>}</>])}/>
        {linked.length>0&&<p className="gene-set-model-links">{zh?'打开参考模型':'Open reference model'} {linked.map(g=>
          <button type="button" key={g.id} onClick={()=>onGene(g)}>{g.catalog?.msu||g.id}</button>)}</p>}
        <h3>{zh?'文献效应与鉴别方式':'Publication evidence and typing'}</h3>
        {current.aliases&&<p lang="zh-CN">{current.aliases.split(';').map(entry=>entry.replace('|',' · ')).join(' / ')}</p>}
        <p lang="zh-CN">{current.effect} {current.method}。{current.gap}</p>
        <div className="gene-set-downloads">{current.references.split(';').filter(Boolean).map(ref=><Source key={ref} value={ref}/>)}</div>
        <h3>{zh?'群体观察':'Population observations'}</h3>
        <p className="gene-set-meta">{zh?'按证据卡绑定的群体版本汇总。切换分析数据集可独立查看其区域变异。':
          'Summary of the cohort versions bound to this release. Dataset selection independently controls regional variant analysis.'}</p>
        <TsvTable head={zh?['群体','材料','判定范围','已判','部分','代理','未定相','缺失','其他']:
          ['Panel','Roster','Evidence scope','Identified','Partial','Proxy','Unphased','Missing','Other']}
          rows={populationsByMarker.get(current.marker_id).map(p=>[p.panel,p.roster_n,label(statuses[p.status]),p.identified_n,p.partial_definition_n,
            p.supporting_only_n,p.unphased_heterozygous_n,p.missing_or_uncovered_n,p.other_observed_allele_n])}/>
        {phenotype.length>0&&<><h3>{zh?'同材料表型描述':'Matched-accession phenotype summary'}</h3>
          <TsvTable head={zh?['群体','测定','分型','实测 n','中位数','单位']:['Panel','Assay','Genotype','Measured n','Median','Unit']}
            rows={phenotype.filter(p=>p.group==='全部').map(p=>[p.panel,p.endpoint,p.genotype,p.measured_n,p.median,p.unit])}/></>}
      </article>}
    </div>
  </main>;
}
