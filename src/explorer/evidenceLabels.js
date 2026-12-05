// Display labels only; serialized evidence codes and validation remain unchanged.
export const evidenceNames={G_chip:'观测分型',G_projected:'投影或代理分型',G_direct:'目标位点直接检测',G_mixed:'混合来源',G_none:'仅表型'};

const sequenceReleases={
  rice6044:{versions:['2026-11-14.1','2026-11-20.1'],source:'https://pubmed.ncbi.nlm.nih.gov/40083159/'},
  ricenavi404:{versions:['2026-11-17.1'],source:'https://doi.org/10.1038/s41588-020-00769-9'},
};

export function evidenceLabel(value,dataset){
  const release=sequenceReleases[dataset?.id??dataset?.dataset_id];
  if(value==='G_chip'&&release?.versions?.includes(dataset?.version)&&release.source===dataset?.source)
    return '来源数据的测序分型';
  return Object.hasOwn(evidenceNames,value)?evidenceNames[value]:value;
}
