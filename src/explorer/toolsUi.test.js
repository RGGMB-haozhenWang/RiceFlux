import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import vm from 'node:vm';

// Model observed child-list writes, including assigning unchanged textContent.
function loadTools(source,{missingTitle=false}={}){
  const jobs=[],observers=[];
  let mutationPending=false;
  function mutate(){
    if(mutationPending)return;
    mutationPending=true;
    jobs.push(()=>{
      mutationPending=false;
      for(const observer of observers)if(observer.target===app)observer.callback();
    });
  }
  function element(){
    let text='';
    const attributes=new Map();
    return {dataset:{},connected:false,
      get textContent(){return text;},
      set textContent(value){text=value;if(this.connected)mutate();},
      setAttribute(name,value){attributes.set(name,value);},
      getAttribute(name){return attributes.get(name)??null;},
      addEventListener(){},
    };
  }
  const buttons=[];
  const toolbar={querySelector:()=>buttons[0]??null,append(button){buttons.push(button);button.connected=true;mutate();}};
  const app={querySelector:selector=>selector==='.app-modes'?toolbar:null,querySelectorAll:()=>buttons};
  const title=element(),close=element(),html={lang:'zh-CN'};
  const tabs=['data','material'].map(kind=>Object.assign(element(),{dataset:{tool:kind}}));
  const nodes={root:app,'riceflux-tool-dialog':element(),'riceflux-tool-mount':element(),
    'riceflux-tool-template':element(),'riceflux-tool-title':missingTitle?null:title,'riceflux-tool-close':close};
  vm.runInNewContext(source,{
    document:{getElementById:id=>nodes[id]??null,querySelectorAll:()=>tabs,documentElement:html,createElement:element},
    MutationObserver:class{constructor(callback){this.callback=callback;}observe(target){this.target=target;observers.push(this);}},
    queueMicrotask:callback=>jobs.push(callback),
  });
  function settle(){
    let count=0;
    while(jobs.length&&count++<20)jobs.shift()();
    assert.equal(jobs.length,0,'toolbar observer must settle instead of scheduling itself forever');
  }
  return {buttons,tabs,title,close,settle,
    rerender(){for(const button of buttons)button.connected=false;buttons.length=0;mutate();},
    language(lang){html.lang=lang;for(const observer of observers)if(observer.target===html)observer.callback();},
  };
}

for(const path of ['../../private_deploy/web/tools.js','../../docs/tools.js']){
  const source=readFileSync(new URL(path,import.meta.url),'utf8');
  test(`${path}: incomplete tool markup is ignored`,()=>{
    const fixture=loadTools(source,{missingTitle:true});
    fixture.settle();
    assert.equal(fixture.buttons.length,0);
  });
  test(`${path}: mounting and React toolbar replacement settle with exactly two buttons`,()=>{
    const fixture=loadTools(source);
    fixture.settle();
    assert.equal(fixture.buttons.length,2);
    fixture.rerender();
    fixture.settle();
    assert.equal(fixture.buttons.length,2);
  });
  test(`${path}: localized labels settle after a language change`,{skip:!source.includes('function updateLabels()')},()=>{
    const fixture=loadTools(source);
    fixture.settle();
    fixture.language('en');
    fixture.settle();
    assert.deepEqual(fixture.buttons.map(button=>button.textContent),['Data Query','Material Health']);
    assert.deepEqual(fixture.tabs.map(tab=>tab.textContent),['Data Query','Material Health']);
    assert.equal(fixture.title.textContent,'Data Query');
    assert.equal(fixture.close.getAttribute('aria-label'),'Close');
    fixture.language('zh-CN');
    fixture.settle();
    assert.deepEqual(fixture.buttons.map(button=>button.textContent),['数据查询','材料体检']);
  });
}
