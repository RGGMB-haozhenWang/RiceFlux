import test from 'node:test';
import assert from 'node:assert/strict';
import english from './english.json' with {type:'json'};
import {evidenceLabel,evidenceNames} from './evidenceLabels.js';

test('evidence labels explain all legacy codes without inferring a platform',()=>{
  assert.equal(evidenceLabel('G_chip'),'观测分型');
  assert.equal(evidenceLabel('G_direct'),'目标位点直接检测');
  assert.equal(evidenceLabel('G_projected'),'投影或代理分型');
  assert.equal(evidenceLabel('G_mixed'),'混合来源');
  assert.equal(evidenceLabel('G_none'),'仅表型');
  assert.equal(evidenceLabel('source note'),'source note');
  assert.equal(evidenceLabel('constructor'),'constructor');
  assert.equal(evidenceLabel('G_chip',{id:'constructor'}),'观测分型');
  assert.equal(evidenceLabel(null),null);
  for(const label of Object.values(evidenceNames)){
    assert.ok(english[label]);
    assert.doesNotMatch(label+' '+english[label],/G_(?:chip|direct|projected|mixed|none)|芯片|array/i);
  }
});

test('sequence labels require an identified source release, not a legacy code or name',()=>{
  const atlas={id:'rice6044',version:'2026-11-20.1',source:'https://pubmed.ncbi.nlm.nih.gov/40083159/'};
  const navi={dataset_id:'ricenavi404',version:'2026-11-17.1',source:'https://doi.org/10.1038/s41588-020-00769-9'};
  for(const release of [atlas,navi]){
    assert.equal(evidenceLabel('G_chip',release),'来源数据的测序分型');
    assert.equal(evidenceLabel('G_projected',release),'投影或代理分型');
    assert.equal(evidenceLabel('G_chip',{...release,source:'User input'}),'观测分型');
    assert.equal(evidenceLabel('G_chip',{...release,version:'local-update'}),'观测分型');
  }
  assert.equal(evidenceLabel('G_chip',{name:'RiceAtlas 6044'}),'观测分型');
  assert.ok(english['来源数据的测序分型']);
});
