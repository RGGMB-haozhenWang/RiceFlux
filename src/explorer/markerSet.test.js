import assert from 'node:assert/strict';
import test from 'node:test';
import {markerModels,markerSelections} from './markerSet.js';

const gene={id:'Os06g0133000',assembly:'IRGSP-1.0',chromosome:'Chr6',gene_start:1765622,gene_end:1770656,
  model:'LOC_Os06g04200.1',catalog:{msu:'LOC_Os06g04200'}};
const row={kind:'gene_model',assembly:'MSU7',chromosome:'Chr6',start:'1765622',end:'1770656',model:'LOC_Os06g04200 / Os06g0133000'};

test('only a unique verified reference model opens automatically',()=>{
  assert.equal(markerModels({review_status:'reference'},[row],[gene]).selected.gene,gene);
  assert.equal(markerModels({review_status:'reference'},[row],[gene],'evidence').selected,null);
  assert.equal(markerModels({review_status:'reference'},[{...row,end:'1770657'}],[gene]).choices.length,0);
  const conflict=markerModels({review_status:'conflict'},[row],[gene]);
  assert.equal(conflict.selected,null);
  assert.equal(conflict.choices[0].candidate,true);
  assert.equal(markerModels({review_status:'conflict'},[row],[gene],gene.id).selected.gene,gene);
});

test('marker calls preserve cohort, dataset identity and unresolved states',()=>{
  const sample=(dataset,id)=>({dataset_id:dataset,source_sample_id:id});
  const calls=new Map([
    ['["rice6044","D18"]',{identification_status:'identified',classification:'TT'}],
    ['["rice6044","X1"]',{identification_status:'supporting_only',classification:'ignored'}],
    ['["rice6044","X2"]',{identification_status:'unidentifiable',classification:'ignored'}],
  ]);
  const [a,b]=markerSelections([sample('rice6044','D18'),sample('rice6044','X1'),sample('rice6044','X2'),sample('rice3k','D18')],calls);
  assert.deepEqual([...a.groups],[['TT',1]]);
  assert.equal(a.states.supporting_only,1);
  assert.equal(a.states.unidentifiable,1);
  assert.equal(b.states.outside_roster,1);
  assert.equal(b.groups.size,0);
});
