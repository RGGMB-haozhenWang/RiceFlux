import {execFileSync} from 'node:child_process';
import fs from 'node:fs';
import {gunzipSync} from 'node:zlib';
import path from 'node:path';
import {build} from 'vite';
import {geneCatalogPath} from '../src/explorer/geneCatalog.js';
import {coveragePath} from '../src/explorer/geneCoverage.js';
import {geneSetIndex,geneSetFiles,geneSetFolder,readGeneSet,readParentCalls,parentCallPath} from '../src/explorer/geneSets.js';

const [output,...args]=process.argv.slice(2);
const overlay=args.find(value=>value.startsWith('--datasets='));
const packed=args.find(value=>value.startsWith('--packed-datasets='));
const geneSets=args.find(value=>value.startsWith('--gene-sets='));
const audience=args.find(value=>/^--audience=(researcher|breeder)$/.test(value));
const flag=args.includes('--keep-source-tables')?'--keep-source-tables':null;
if(!output||overlay&&packed||packed&&flag||args.some(value=>![overlay,packed,geneSets,audience,flag].includes(value)))throw Error('Usage: npm run build:packed -- <new site dir> [--datasets=<raw directory> | --packed-datasets=<verified packed directory>] [--gene-sets=<private input directory>] [--audience=researcher|breeder] [--keep-source-tables]');
const root=path.resolve(import.meta.dirname,'..'),outDir=path.resolve(output),source=path.join(root,'public');
if(outDir.startsWith(source+path.sep))throw Error('Choose a site directory outside public/');
fs.mkdirSync(outDir);
const datasetRoot=overlay?path.resolve(overlay.slice('--datasets='.length)):path.join(source,'datasets');
let receipt;
if(packed){
  const packedRoot=path.resolve(packed.slice('--packed-datasets='.length));
  fs.statSync(path.join(packedRoot,'index.tsv'));
  fs.statSync(path.join(packedRoot,coveragePath));
  fs.cpSync(packedRoot,path.join(outDir,'datasets'),{recursive:true});
  receipt='Reused packed datasets: '+packedRoot+'\n';
}else receipt=execFileSync(process.execPath,[path.join(import.meta.dirname,'pack-datasets.mjs'),datasetRoot,path.join(outDir,'datasets'),...(flag?[flag]:[])],{encoding:'utf8'});
for(const entry of fs.readdirSync(source)){
  if(entry!=='datasets'&&entry!=='gene_sets'&&entry!=='.DS_Store')fs.cpSync(path.join(source,entry),path.join(outDir,entry),{recursive:true});
}
const deploymentFile=path.join(outDir,'formats/deployment.json');
const deployment=JSON.parse(fs.readFileSync(deploymentFile,'utf8'));
if(fs.existsSync(path.join(outDir,'datasets',geneCatalogPath)))deployment.gene_catalog=geneCatalogPath;
else delete deployment.gene_catalog;
deployment.catalog_coverage=coveragePath;
delete deployment.gene_sets;
if(geneSets){
  const geneSetRoot=path.resolve(geneSets.slice('--gene-sets='.length));
  deployment.gene_sets=geneSetIndex(JSON.parse(fs.readFileSync(path.join(geneSetRoot,'index.json'),'utf8')));
  for(const entry of deployment.gene_sets){
    const relative=geneSetFolder(entry);
    const texts=Object.fromEntries(Object.keys(geneSetFiles).map(key=>
      [key,fs.readFileSync(path.join(geneSetRoot,relative,key+'.txt'),'utf8')]));
    const collection=readGeneSet(entry,texts);
    const dest=path.join(outDir,relative);
    fs.mkdirSync(dest,{recursive:true});
    for(const [key,value] of Object.entries(texts))fs.writeFileSync(path.join(dest,key+'.txt'),value,{flag:'wx'});
    if(entry.parent_calls){
      fs.mkdirSync(path.join(dest,'parent_calls'));
      for(const member of collection.members){
        const shard=parentCallPath(member.marker_id);
        const bytes=fs.readFileSync(path.join(geneSetRoot,relative,shard));
        readParentCalls(gunzipSync(bytes).toString('utf8'));
        fs.writeFileSync(path.join(dest,shard),bytes,{flag:'wx'});
      }
    }
  }
}
fs.writeFileSync(deploymentFile,JSON.stringify(deployment,null,2)+'\n');
await build({root,mode:audience?.slice('--audience='.length)??'production',configLoader:'native',publicDir:false,build:{outDir,emptyOutDir:false},logLevel:'warn'});
fs.closeSync(fs.openSync(path.join(outDir,'.nojekyll'),'a'));
process.stdout.write(receipt);
