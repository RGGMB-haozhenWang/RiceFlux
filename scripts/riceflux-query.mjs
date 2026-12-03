#!/usr/bin/env node
import {parseArgs} from 'node:util';
import {resolve} from 'node:path';
import {writeTSV} from '../src/explorer/formats.js';
import {alleleNames} from '../src/explorer/alleles.js';
import {msuSiteId} from '../src/explorer/msuIdentity.js';
import {
  defaultDatasets, openRegistry, readPlan, readReleaseTable, openPanel, listPanels, findGenes, resolveGene,
  geneIdentity, panelSamples, readGenes, literalCall, contrastMarkers, assignments, countsFor, groupAssignments,
  panelMetadata, endpointIdentity,
} from './panel-query-data.mjs';

const usage = `RiceFlux command-line query

  datasets                      List published datasets and local additions
  genes --gene QUERY             Find gene symbols, MSU IDs and RAP IDs
  sites --dataset ID --gene ID   List SNP/InDel calls and PAV assays
  phenotypes --dataset ID        List endpoints, or values with --sample ID
  haplotypes --dataset ID --contrast ID
                                 Count exact allele definitions, or type --sample ID
  effects --gene ID              Read verified environment and population effects
  compare --contrast ID          Compare observed support by dataset
  validate --bundle FILE         Validate a normalized RiceFlux table manifest
  analysis-input --dataset ID    Export genotype/phenotype pairs for the same analysis

  Shared options
  --dataset ID (repeat in compare)  --datasets-dir DIR  --release DIR
  --bundle FILE  --supplement FILE  --plan FILE
  --gene ID  --contrast ID  --sample ID  --group SOURCE_GROUP
  --trait ID  --format tsv|json  --limit N  --offset N

  --release can also be set by RICEFLUX_EVIDENCE_DIR.
  --bundle takes the output manifest of intake-vcf.mjs or an existing tables package.
  --supplement adds tables for the same ordered sample axis to one dataset.
  analysis-input accepts JSON. Raw pair vectors stay in the local process.
`;

const string = {type:'string'};
const args = {
  dataset:{...string, multiple:true}, 'datasets-dir':string, release:string, bundle:string, supplement:string,
  plan:string, gene:string, contrast:string, sample:string, group:string, trait:string, format:string,
  limit:string, offset:string, help:{type:'boolean', short:'h'},
};
const fields = {
  datasets:['dataset_id','name','version','assembly','genotype_evidence','samples','variants','endpoints',
    'supplement_variants','supplement_endpoints'],
  genes:['gene_id','gene_name','msu_id','rap_id','chromosome','start','end'],
  sites:['dataset_id','gene_id','msu_id','site_key','kind','marker_id','chrom','position','ref','alt',
    'genotype_evidence','source_id','source_record_id','reference_check','source_filter','roster','called_samples','missing_samples','allele_counts',
    'pav_group_counts','sample_id','call'],
  phenotypes:['dataset_id','trait_id','trait_name','environment_id','unit','assay','site','year','method_id','scale_id',
    'ontology_id','mapping_status','growth_stage','source_id','source_record_id','protocol_locator',
    'observed_samples','missing_samples','sample_id','source_group','value'],
  haplotypes:['dataset_id','contrast_id','gene_id','gene_name','doi','trait_id','goal','target_label',
    'target_definition','control_label','control_definition','basis','source_group','roster','target','control',
    'other_homozygous','heterozygous','missing','unresolved_definition','site_status','sample_id','assignment','alleles'],
  compare:['dataset_id','version','supplement_version','assembly','contrast_id','gene_id','gene_name','doi',
    'trait_id','goal','target_label','target_definition','control_label','control_definition','basis','roster',
    'target','control','other_homozygous','heterozygous','missing','unresolved_definition','site_status',
    'compatible_endpoints','effect_counts'],
};

function requireArg(o, arg) {
  if (!o[arg]) throw Error('Missing --' + arg);
  return o[arg];
}

const shown = (value, field, fallback) => {
  if (value === undefined) return fallback;
  if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value))) throw Error('Expected an integer in --' + field);
  return Number(value);
};

function render(rows, command, options) {
  const offset = shown(options.offset, 'offset', 0);
  const limit = shown(options.limit, 'limit', 40);
  const selected = rows.slice(offset, limit ? offset + limit : undefined);
  const format = options.format || 'tsv';
  if (format === 'json') {
    process.stdout.write(JSON.stringify({total:rows.length, offset, rows:selected}, null, 2) + '\n');
  } else if (format === 'tsv') {
    const columns = fields[command] || [...new Set(rows.flatMap(Object.keys))];
    if (columns.length) process.stdout.write(writeTSV(columns, selected.map(row => Object.fromEntries(
      Object.entries(row).map(([k,v]) => [k, v && typeof v === 'object' ? JSON.stringify(v) : v])
    ))));
  } else throw Error('Expected --format tsv or --format json');
}

function chooseRules(options, registry, plan) {
  const gene = options.gene && resolveGene(registry, options.gene);
  const selected = plan.comparisons.filter(rule =>
    (!gene || rule.gene_id === gene.id || rule.gene_id === gene.catalog?.msu || rule.gene_id === gene.catalog?.rap)
    && (!options.contrast || rule.id === options.contrast));
  if (options.contrast && !selected.length) throw Error('Unknown contrast: ' + options.contrast);
  return selected;
}

function evaluateRule(registry, panel, rule, samples) {
  const gene = resolveGene(registry, rule.gene_id);
  const links = contrastMarkers(panel, rule, gene);
  const calls = assignments(panel, links, samples);
  return {gene, links, calls};
}

function definitionId(rule, definition) {
  return definition.definition_id || 'rf:exact:' + [...definition.components].sort((a,b)=>a.pos-b.pos)
    .map(c=>msuSiteId(rule.chrom,c.pos,c.ref,'SNP')+'='+c.state).join('+');
}

const contrastIdentity = (panel, rule, gene) => ({
  dataset_id:panel.base.manifest.id, contrast_id:rule.id, gene_id:gene.id, gene_name:gene.name, doi:rule.doi,
  trait_id:rule.trait_id, goal:rule.goal, basis:rule.basis, target_label:rule.target.label,
  target_definition:definitionId(rule,rule.target), control_label:rule.control.label, control_definition:definitionId(rule,rule.control),
});
const componentIdentity = ({marker, ...component}) => ({...component,
  input_marker_id:marker?.variant.input_marker_id ?? null,
  genotype_evidence:marker?.bundle.manifest.genotype_evidence ?? null,
  source_id:marker?.variant.source_id || null, source_record_id:marker?.variant.source_record_id || null,
  reference_check:marker?.variant.reference_check || null,
});

function getEndpoints(panel, rule, plan) {
  return [...panel.environments.values()].filter(({environment}) => environment.trait_id === rule.trait_id
    && plan.units[rule.trait_id].includes(environment.unit));
}

function siteRows(panel, gene, samples, sampleId) {
  const dataset_id = panel.base.manifest.id;
  const variants = (panel.byGene.get(gene.id) || []).map(marker => {
    const v = marker.variant;
    const row = {dataset_id, gene_id:gene.id, msu_id:v.msu_id, site_key:v.msu_site_id, kind:v.markerType,
      marker_id:v.input_marker_id, chrom:v.chromosome, position:v.pos, ref:v.ref, alt:v.alt,
      genotype_evidence:marker.bundle.manifest.genotype_evidence, source_id:v.source_id, source_record_id:v.source_record_id,
      reference_check:v.reference_check,source_filter:v.source_filter,
      roster:samples.length};
    const allele_counts = Object.fromEntries(alleleNames(v).map(a=>[a,0]));
    let missing_samples = 0;
    for (const s of samples) {
      const pair = literalCall(marker, panel.positions.get(s.sample_id));
      if (pair.includes(null)) missing_samples++;
      for (const allele of pair) if (allele !== null) allele_counts[allele]++;
      if (sampleId) Object.assign(row, {sample_id:sampleId, call:pair.map(a=>a ?? '.').join('/')});
    }
    return {...row, missing_samples, called_samples:samples.length-missing_samples, allele_counts};
  });
  const pav = panel.parts.flatMap(bundle => bundle.pav.filter(p=>p.geneId===gene.id).map(row=>{
    const {id, event, source, states} = row;
    const info={dataset_id,gene_id:gene.id,msu_id:row.msu_id,site_key:event?.msu_site_id,kind:event?'fragment_PAV':'gene_PAV',
      marker_id:id,chrom:event?.chr,position:event?.position,ref:event?.ref,alt:event?.alt,
      source_id:source.id,source_record_id:row.sourceGene};
    if (!states) return {...info,pav_group_counts:row.groups,
      ...(sampleId && {sample_id:sampleId,call:'population_summary_only'})};
    const counts={present:0,absent:0,missing:0};
    for (const s of samples) {
      const state=states[panel.positions.get(s.sample_id)];
      const call=state==='1'?'present':state==='0'?'absent':'missing';
      counts[call]++;
      if (sampleId) Object.assign(info,{sample_id:sampleId,call});
    }
    return {...info,roster:samples.length,called_samples:samples.length-counts.missing,missing_samples:counts.missing,
      allele_counts:counts};
  }));
  return [...variants,...pav];
}

function phenotypeRows(panel, opt) {
  const samples = panelSamples(panel, opt);
  const endpoints = [...panel.environments.values()].filter(({environment}) =>
    !opt.trait || [environment.trait_id, environment.trait_name, environment.environment_id].includes(opt.trait));
  return endpoints.map(({environment, bundle}) => {
    const identifier = {...endpointIdentity(environment), dataset_id:panel.base.manifest.id};
    const valueOf = s => bundle.phenotypes.get(s.sample_id)?.[environment.environment_id] ?? null;
    if (opt.sample) return {...identifier, sample_id:opt.sample, source_group:samples[0].source_group, value:valueOf(samples[0])};
    const n = samples.reduce((count, s) => count + Number(valueOf(s) !== null), 0);
    return {...identifier, observed_samples:n, missing_samples:samples.length - n};
  });
}

async function contrastRows(panel, opt, registry, plan, rules, command, evidence) {
  const samples = panelSamples(panel, opt);
  await readGenes(panel, rules.map(rule=>resolveGene(registry, rule.gene_id).id));
  const comparisons = [];
  for (const rule of rules) {
    const {gene, links, calls} = evaluateRule(registry, panel, rule, samples);
    const context = contrastIdentity(panel, rule, gene);
    const site_status = links.map(componentIdentity);
    const groups = groupAssignments(calls);
    if (command === 'haplotypes') {
      if (opt.sample) {
        const {sample, assignment, alleles} = calls[0];
        comparisons.push({...context, site_status, source_group:sample.source_group, sample_id:sample.sample_id, assignment, alleles});
      } else for (const [source_group, members] of groups) {
        comparisons.push({...context, source_group, ...countsFor(members), site_status});
      }
      continue;
    }
    const endpoints = getEndpoints(panel, rule, plan);
    if (command === 'compare') {
      const effect_counts = {};
      for (const row of evidence) if (row.dataset_id === context.dataset_id && row.contrast_id === rule.id) {
        effect_counts[row.assessment] = (effect_counts[row.assessment] || 0) + 1;
      }
      comparisons.push({...panelMetadata(panel), ...context, ...countsFor(calls), site_status,
        compatible_endpoints:endpoints.map(({environment})=>endpointIdentity(environment)), effect_counts});
      continue;
    }
    const observation = (value, call) => value === undefined || value === null ? null : [call.sample.sample_id,value];
    const grouped = [...groups].map(([source_group, members]) => ({
      source_group, counts:countsFor(members),
      endpoints:endpoints.map(({environment,bundle}) => {
        const row = {...endpointIdentity(environment), all_observed:0, target_values:[], control_values:[]};
        for (const member of members) {
          const value = bundle.phenotypes.get(member.sample.sample_id)?.[environment.environment_id];
          const record = observation(value, member);
          if (record === null) continue;
          row.all_observed++;
          if (member.assignment === 'target') row.target_values.push(record);
          if (member.assignment === 'control') row.control_values.push(record);
        }
        return row;
      }),
    }));
    comparisons.push({...context, site_status, scopes:grouped});
  }
  return comparisons;
}

async function main() {
  const [command,...argv] = process.argv.slice(2);
  if (!command || ['help','--help','-h'].includes(command)) {
    process.stdout.write(usage);
    return;
  }
  const {values:opt} = parseArgs({args:argv, options:args, strict:true});
  if (opt.help) {process.stdout.write(usage);return;}
  const ids = opt.dataset || [];
  const release = opt.release || process.env.RICEFLUX_EVIDENCE_DIR;
  if (opt.bundle && (opt.supplement || (ids.length && command!=='compare'))) {
    throw Error('Use --bundle for a standalone input, or --dataset with an optional supplement');
  }
  if (opt.supplement && (release || ids.length !== 1 || command === 'compare')) {
    throw Error('--supplement requires one published dataset and no --release');
  }
  if (command !== 'compare' && ids.length > 1 && command !== 'effects') throw Error('Select one dataset');
  const registry = await openRegistry(resolve(opt['datasets-dir'] || defaultDatasets), release && resolve(release));
  if (command === 'datasets') return render(await listPanels(registry),command,opt);
  if (command === 'genes') return render(findGenes(registry,requireArg(opt,'gene')).map(geneIdentity),command,opt);
  if (command === 'effects') {
    if (!opt.gene && !opt.contrast) throw Error('Choose --gene or --contrast to query effect evidence');
    const rules = chooseRules(opt, registry, await readPlan(registry));
    const keys = new Set(rules.map(r=>r.id));
    const data = await readReleaseTable(registry,'tables/population_effects.txt',['dataset_id','contrast_id','assessment']);
    return render(data.filter(r=>keys.has(r.contrast_id) && (!ids.length || ids.includes(r.dataset_id))
      && (!opt.group || r.source_group===opt.group)),command,opt);
  }
  if (command === 'compare' || command === 'haplotypes' || command === 'analysis-input') {
    if (command !== 'analysis-input' && !opt.gene && !opt.contrast) throw Error('Choose --contrast or --gene');
    if (command === 'analysis-input' && (opt.group || opt.sample || (opt.format && opt.format!=='json'))) {
      throw Error('Use a complete cohort and JSON for analysis-input');
    }
    const plan = await readPlan(registry,opt.plan);
    const rules = chooseRules(opt,registry,plan);
    const evidence = command === 'compare' && release
      ? await readReleaseTable(registry,'tables/population_effects.txt',['dataset_id','contrast_id','assessment']) : [];
    const targets = command === 'compare'
      ? [...(ids.length ? ids : plan.panels), ...(opt.bundle ? [null] : [])]
      : [opt.bundle ? null : ids[0]];
    const result = [];
    const inputs = [];
    for (const id of [...new Set(targets)]) {
      const panel = await openPanel(registry, id, id === null ? opt.bundle : null,opt.supplement);
      if (inputs.some(x=>x.panel.dataset_id===panel.base.manifest.id)) throw Error('Dataset ID repeats in comparison');
      const publishedEvidence = id === null ? [] : evidence.filter(row=>!opt.group || row.source_group===opt.group);
      const rows = await contrastRows(panel,opt,registry,plan,rules,command,publishedEvidence);
      result.push(...rows);
      inputs.push({panel:panelMetadata(panel), contrasts:rows});
    }
    if (command === 'analysis-input') {
      process.stdout.write(JSON.stringify({schema:'RiceFlux panel analysis input 1.0', plan, datasets:inputs})+'\n');
      return;
    }
    return render(result,command,opt);
  }
  if (!['validate','sites','phenotypes'].includes(command)) throw Error('Unknown command: ' + command);
  if (command === 'validate') requireArg(opt,'bundle');
  const panel = await openPanel(registry,ids[0],opt.bundle,opt.supplement);
  if (command === 'validate') return render([{
    ...panelMetadata(panel), schema:panel.base.manifest.schema, status:'validated', samples:panel.samples.length,
    variants:panel.markers.size,endpoints:panel.environments.size,pav:panel.base.pav.length,
  }],command,opt);
  if (command === 'phenotypes') return render(phenotypeRows(panel,opt),command,opt);
  const gene = resolveGene(registry,requireArg(opt,'gene'));
  await readGenes(panel,[gene.id]);
  return render(siteRows(panel,gene,panelSamples(panel,opt),opt.sample),command,opt);
}

try {await main();}
catch (error) {console.error('RiceFlux: ' + error.message);process.exitCode=1;}
