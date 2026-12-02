import {execFileSync} from 'node:child_process';
import fs from 'node:fs';
import {createHash} from 'node:crypto';
import {gunzipSync} from 'node:zlib';
import {readTable} from '../src/explorer/datasets.js';
import {manifestFields, registeredManifestPath} from '../src/explorer/inputSchema.js';
import {readPackedAxes, verifiedAsset} from '../src/explorer/packedDataset.js';
import path from 'node:path';
import {build} from 'vite';
import {geneCatalogPath} from '../src/explorer/geneCatalog.js';
import {coveragePath} from '../src/explorer/geneCoverage.js';
import {geneSetIndex,geneSetFiles,geneSetFolder,readGeneSet,readParentCalls,parentCallPath} from '../src/explorer/geneSets.js';

const pages = process.argv[2] === '--pages';
if (pages && process.argv.length !== 4) throw Error('Usage: npm run build:pages -- <new site dir>');
const [output,...args] = pages ? [process.argv[3], '--packed-datasets=docs/datasets'] : process.argv.slice(2);
const overlay=args.find(value=>value.startsWith('--datasets='));
const packed=args.find(value=>value.startsWith('--packed-datasets='));
const geneSets=args.find(value=>value.startsWith('--gene-sets='));
const audience=args.find(value=>/^--audience=(researcher|breeder)$/.test(value));
const flag=args.includes('--keep-source-tables')?'--keep-source-tables':null;
if(!output||overlay&&packed||packed&&flag||args.some(value=>![overlay,packed,geneSets,audience,flag].includes(value)))throw Error('Usage: npm run build:packed -- <new site dir> [--datasets=<raw directory> | --packed-datasets=<verified packed directory>] [--gene-sets=<private input directory>] [--audience=researcher|breeder] [--keep-source-tables]');
const root=path.resolve(import.meta.dirname,'..'),target=path.resolve(output),source=path.join(root,'public');
if(target.startsWith(source+path.sep))throw Error('Choose a site directory outside public/');
if(fs.existsSync(target))throw Error('Choose a new site directory: '+target);
// Publish the directory only after all copying and bundling completes. A failed stage remains inspectable.
const outDir=fs.mkdtempSync(target+'.partial-');
console.error('Build staging directory: '+outDir);
const datasetRoot=overlay?path.resolve(overlay.slice('--datasets='.length)):path.join(source,'datasets');
let receipt;
if(packed){
  const packedRoot=path.resolve(packed.slice('--packed-datasets='.length));
  const staged = path.join(outDir,'datasets');
  fs.cpSync(packedRoot,staged,{recursive:true});
  fs.statSync(path.join(staged,coveragePath));
  const read = name => fs.readFileSync(path.join(staged,name));
  const rows = readTable(read('index.tsv').toString('utf8'),['id','name','version','manifest'],'index').objects();
  if (!rows.length || new Set(rows.map(row=>row.id)).size !== rows.length) throw Error('Invalid packed dataset registry');
  const checked = new Set();
  for (const row of rows) {
    const releases = [[row.version,row.manifest]];
    if (row.previous_version && row.previous_version === row.version) throw Error('Duplicate dataset release for '+row.id);
    if (row.previous_version || row.previous_manifest) releases.push([row.previous_version,row.previous_manifest]);
    for (const [version,file] of releases) {
      if (!version || !registeredManifestPath(file || '')) throw Error('Invalid dataset release for '+row.id);
      const manifest = manifestFields(JSON.parse(read(file)));
      if (manifest.id !== row.id || manifest.version !== version) throw Error('Dataset release mismatch: '+file);
      await readPackedAxes(manifest,read);
      for (const ref of manifest.packed.blocks) {
        const key = ref.sha256+':'+ref.bytes;
        if (!checked.has(key)) {
          await verifiedAsset(ref,read);
          checked.add(key);
        }
      }
    }
  }
  receipt='Verified packed datasets: '+packedRoot+' ('+checked.size+' distinct genotype blocks)\n';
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
if (pages) {
  // Bind every static input, including downloads and paths, before Vite adds the public UI.
  const approved = JSON.parse(fs.readFileSync(path.join(root,'scripts/pages-data-release.json'),'utf8'));
  const files = [];
  function enumerate(dir) {
    for (const entry of fs.readdirSync(dir,{withFileTypes:true})) {
      const name = path.join(dir,entry.name);
      if (entry.isDirectory()) enumerate(name);
      else if (entry.isFile()) files.push(path.relative(outDir,name).split(path.sep).join('/'));
      else throw Error('Unexpected non-file in Pages release: '+name);
    }
  }
  enumerate(outDir);
  const inventory = createHash('sha256');
  for (const name of files.sort()) {
    const hash = createHash('sha256').update(fs.readFileSync(path.join(outDir,name))).digest('hex');
    inventory.update(hash+'  '+name+'\n');
  }
  if (files.length !== approved.files || inventory.digest('hex') !== approved.sha256)
    throw Error('Pages static data differ from the approved inventory; review the release before updating scripts/pages-data-release.json');
  receipt += 'Pages public input inventory verified: '+files.length+' files\n';
}
await build({root,mode:audience?.slice('--audience='.length)??'production',configLoader:'native',publicDir:false,build:{outDir,emptyOutDir:false},logLevel:'warn'});
fs.closeSync(fs.openSync(path.join(outDir,'.nojekyll'),'a'));
fs.renameSync(outDir,target);
process.stdout.write(receipt);
