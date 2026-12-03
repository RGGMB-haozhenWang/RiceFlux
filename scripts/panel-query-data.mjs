import {readFile, stat} from 'node:fs/promises';
import {basename, dirname, isAbsolute, join, relative, resolve} from 'node:path';
import {gunzipSync} from 'node:zlib';
import {alleleNames, packedCall} from '../src/explorer/alleles.js';
import {readPackage, readTable, datasetTableKeys} from '../src/explorer/datasets.js';
import {extendGeneCatalog, geneCatalogPath} from '../src/explorer/geneCatalog.js';
import {manifestFields, registeredManifestPath} from '../src/explorer/inputSchema.js';
import {msuGeneId, msuSiteId} from '../src/explorer/msuIdentity.js';
import {openPackedDataset, readPackedAxes} from '../src/explorer/packedDataset.js';
import {archiveEntry} from '../src/explorer/portableArchive.js';
import {sha256Text, sha256Data} from '../src/explorer/sha256.js';

export const defaultDatasets = resolve(import.meta.dirname, '../docs/datasets');
export const defaultPlan = resolve(import.meta.dirname, 'panel-evidence-plan.json');

const decode = bytes => (bytes[0] === 31 && bytes[1] === 139 ? gunzipSync(bytes) : Buffer.from(bytes)).toString('utf8');
const readText = async file => decode(await readFile(file));
const registryFields = ['id', 'name', 'version', 'manifest'];
const digestPattern = /^[a-f0-9]{64}$/;

async function checkedText(file, expected) {
  const bytes = await readFile(file);
  if (!digestPattern.test(expected || '') || await sha256Data(bytes) !== expected) {
    throw Error('Release artifact hash mismatch: ' + file);
  }
  return decode(bytes);
}

function resolveChild(root, name) {
  if (typeof name !== 'string' || !name || isAbsolute(name)) throw Error('Invalid package path: ' + name);
  const file = resolve(root, name);
  const rel = relative(root, file);
  if (!rel || rel.split(/[\\/]/)[0] === '..') throw Error('Package path is outside its root: ' + name);
  return file;
}

async function needsFile(file) {
  try { return (await stat(file)).isFile(); }
  catch (error) {
    if (error.code === 'ENOENT') return false;
    throw error;
  }
}

export async function openRegistry(root = defaultDatasets, release = null) {
  const index = readTable(await readText(join(root, 'index.tsv')), registryFields, 'dataset index').objects();
  const entries = new Map();
  for (const row of index) {
    if (entries.has(row.id) || !registeredManifestPath(row.manifest)) throw Error('Invalid dataset index entry: ' + row.id);
    entries.set(row.id, row);
  }
  let manifest;
  if (release) {
    manifest = JSON.parse(await readText(join(release, 'manifest.json')));
    if (manifest.schema !== 'RiceFlux panel evidence release 1.0' || manifest.status !== 'verified') {
      throw Error('Use a verified RiceFlux population evidence release');
    }
  }
  const referenceFile = join(root, 'reference.json.gz');
  const referenceText = manifest
    ? await checkedText(referenceFile, manifest.reference_sha256)
    : await readText(referenceFile);
  let reference = JSON.parse(referenceText);
  const catalogFile = join(root, geneCatalogPath);
  if (await needsFile(catalogFile)) {
    const catalog = JSON.parse(await readText(catalogFile));
    reference = await extendGeneCatalog(reference, catalog, await readText(resolveChild(dirname(catalogFile), catalog.file)));
  }
  const traitsFile = resolve(root, '../formats/traits.tsv');
  if (await needsFile(traitsFile)) reference.traitRegistry = readTable(await readText(traitsFile)).objects();
  return {root, entries, reference, release, manifest};
}

export async function readReleaseTable(registry, name, required = []) {
  if (!registry.release) throw Error('This command requires --release or RICEFLUX_EVIDENCE_DIR');
  const value = await checkedText(resolveChild(registry.release, name), registry.manifest.sha256[name]);
  return readTable(value, required, name).objects();
}

export async function readPlan(registry, custom) {
  if (custom && registry.release) throw Error('Select either --plan or --release for a set of definitions');
  const value = registry.release
    ? await checkedText(join(registry.release, 'plan.json'), registry.manifest.sha256['plan.json'])
    : await readText(custom || defaultPlan);
  const plan = JSON.parse(value);
  const ids = new Set();
  if (plan.schema !== 'RiceFlux panel evidence plan 1.0' || !Array.isArray(plan.comparisons)
    || !Number.isSafeInteger(plan.minimum_per_homozygous_group) || plan.minimum_per_homozygous_group < 2
    || !(plan.alpha > 0 && plan.alpha < 1) || !plan.units) throw Error('Invalid evidence plan');
  for (const rule of plan.comparisons) {
    const validTarget = value => value?.label && Array.isArray(value.components)
      && value.components.length > 0 && value.components.every(c =>
        Number.isSafeInteger(c.pos) && /^[ACGT]$/.test(c.ref) && /^[ACGT]$/.test(c.state));
    if (!rule.id || ids.has(rule.id) || !['higher', 'lower'].includes(rule.goal)
      || !rule.trait_id || !validTarget(rule.target) || !validTarget(rule.control)
      || !Array.isArray(plan.units[rule.trait_id]) || !/^10\.\d{4,9}\/\S+$/.test(rule.doi)) {
      throw Error('Invalid contrast definition: ' + rule.id);
    }
    ids.add(rule.id);
  }
  return plan;
}

async function baseManifest(registry, id) {
  const row = registry.entries.get(id);
  if (!row) throw Error('Unknown dataset: ' + id);
  const file = resolveChild(registry.root, row.manifest);
  const binding = registry.manifest?.datasets[id];
  const value = binding ? await checkedText(file, binding.base_manifest_sha256) : await readText(file);
  const manifest = manifestFields(JSON.parse(value));
  if (manifest.id !== row.id || manifest.version !== row.version) throw Error('Dataset index does not match manifest: ' + id);
  return {file, manifest, binding};
}

async function tablePackage(file, registry, hash = null) {
  const value = hash ? await checkedText(file, hash) : await readText(file);
  const document = JSON.parse(value);
  const manifest = manifestFields(document);
  if (datasetTableKeys(manifest).some(key => !digestPattern.test(manifest.sha256?.[key] || ''))) {
    throw Error('All input tables must have SHA-256 entries: ' + basename(file));
  }
  return readPackage(document, name => readText(resolveChild(dirname(file), name)), registry.reference);
}

async function packedPackage(file, manifest, registry) {
  const read = name => readFile(resolveChild(registry.root, name));
  let archive;
  const readSource = async key => {
    const original = resolveChild(dirname(file), manifest.files[key]);
    if (await needsFile(original)) return readText(original);
    archive ||= await read(manifest.packed.archive);
    return decode(await archiveEntry(archive, (manifest.packed.member_prefix || '') + manifest.files[key]));
  };
  const axes = await readPackedAxes(manifest, read);
  for (const [key, value] of Object.entries(axes)) {
    if (await sha256Text(value) !== manifest.sha256?.[key]) throw Error('Packed table hash mismatch: ' + key);
  }
  return openPackedDataset(manifest, read, readSource, registry.reference, undefined, Promise.resolve(axes));
}

function assemble(base, addon) {
  const samples = base.samples, positions = new Map(samples.map((s, i) => [s.sample_id, i]));
  const parts = [base];
  if (addon) {
    if (base.manifest.assembly !== addon.manifest.assembly
      || samples.length !== addon.samples.length
      || samples.some((s, i) => s.sample_id !== addon.samples[i].sample_id
        || s.source_group !== addon.samples[i].source_group
        || s.subspecies !== addon.samples[i].subspecies)) {
      throw Error('Supplement changes the population sample axis: ' + addon.manifest.id);
    }
    parts.push(addon);
  }
  const markers = new Map(), byGene = new Map(), environments = new Map();
  for (const bundle of parts) {
    for (const variant of bundle.variants) {
      if (markers.has(variant.msu_site_id)) throw Error('Supplement repeats a physical site: ' + variant.msu_site_id);
      const marker = {variant, bundle};
      markers.set(variant.msu_site_id, marker);
      if (!byGene.has(variant.gene)) byGene.set(variant.gene, []);
      byGene.get(variant.gene).push(marker);
    }
    for (const environment of bundle.environments) {
      if (environments.has(environment.environment_id)) throw Error('Supplement repeats an endpoint: ' + environment.environment_id);
      environments.set(environment.environment_id, {environment, bundle});
    }
  }
  return {base, addon, parts, samples, positions, markers, byGene, environments};
}

export async function openPanel(registry, id, bundlePath, supplementPath) {
  if (bundlePath) return assemble(await tablePackage(resolve(bundlePath), registry), null);
  const {file, manifest, binding} = await baseManifest(registry, id);
  const base = manifest.packed
    ? await packedPackage(file, manifest, registry)
    : await tablePackage(file, registry);
  const addonPath = binding?.supplement_manifest;
  const addon = supplementPath ? await tablePackage(resolve(supplementPath), registry) : addonPath
    ? await tablePackage(resolveChild(registry.release, addonPath), registry, registry.manifest.sha256[addonPath])
    : null;
  return assemble(base, addon);
}

export async function listPanels(registry) {
  return Promise.all([...registry.entries.keys()].map(async id => {
    const {manifest, binding} = await baseManifest(registry, id);
    return {dataset_id:id, name:manifest.name, version:manifest.version, assembly:manifest.assembly,
      genotype_evidence:manifest.genotype_evidence, samples:manifest.counts?.samples,
      variants:manifest.counts?.variants, endpoints:manifest.counts?.environments,
      supplement_variants:binding?.additions.variants ?? 0, supplement_endpoints:binding?.additions.environments ?? 0};
  }));
}

export function geneIdentity(gene) {
  return {gene_id:gene.id, gene_name:gene.name, msu_id:msuGeneId(gene), rap_id:gene.catalog?.rap || '',
    chromosome:gene.chromosome || '', start:gene.gene_start, end:gene.gene_end};
}

export function findGenes(registry, text) {
  const query = text.trim().toLowerCase();
  if (!query) throw Error('Enter a gene symbol, MSU ID, or RAP ID');
  const labels = g => [g.id, g.catalog?.msu, g.catalog?.rap, g.name, ...(g.catalog?.aliases || [])]
    .filter(Boolean).map(x => x.toLowerCase());
  const exact = registry.reference.genes.filter(g => labels(g).includes(query));
  return exact.length ? exact : registry.reference.genes.filter(g => labels(g).some(value => value.includes(query)));
}

export function resolveGene(registry, text) {
  const genes = findGenes(registry, text);
  if (genes.length !== 1) throw Error(genes.length
    ? 'Gene is ambiguous. Use a stable ID: ' + genes.slice(0, 12).map(g => g.id).join(', ')
    : 'Gene is absent from the RiceFlux identity catalog: ' + text);
  return genes[0];
}

export function panelSamples(panel, {sample, group}) {
  if (sample && !panel.positions.has(sample)) throw Error('Unknown sample in ' + panel.base.manifest.id + ': ' + sample);
  const samples = panel.samples.filter(s => (!sample || s.sample_id === sample)
    && (!group || (s.source_group || 'NA') === group));
  if (group && !samples.length) throw Error('No matching samples in source_group: ' + group);
  return samples;
}

export async function readGenes(panel, genes) {
  await Promise.all(panel.parts.map(bundle => bundle.loadGenes?.(genes)));
}

export function literalCall(marker, index) {
  const column = marker.bundle.columns.get(marker.variant.id);
  if (!column || index < 0 || index >= column.length) throw Error('Genotype column or sample index is unavailable');
  return packedCall(column[index]).map(n => n === null ? null : alleleNames(marker.variant)[n]);
}

export function contrastMarkers(panel, rule, gene) {
  const components = new Map();
  for (const [role, definition] of [['target', rule.target], ['control', rule.control]]) {
    for (const c of definition.components) {
      const id = msuSiteId(rule.chrom, c.pos, c.ref, 'SNP');
      if (!id) throw Error('Invalid MSU7 component for ' + rule.id);
      if (!components.has(id)) components.set(id, {site_key:id});
      const component = components.get(id);
      if (component[role] !== undefined) throw Error('Duplicate component in ' + definition.definition_id);
      component[role] = c.state;
    }
  }
  const links = [];
  for (const c of components.values()) {
    if (c.target === undefined || c.control === undefined) throw Error('Contrast definitions must share site sets: ' + rule.id);
    const found = panel.markers.get(c.site_key);
    const marker = found?.variant.gene === gene.id ? found : null;
    const alleles = marker ? alleleNames(marker.variant) : [];
    const status = !found ? 'site_absent' : !marker ? 'gene_identity_mismatch'
      : !alleles.includes(c.target) || !alleles.includes(c.control) ? 'required_allele_unrepresented'
      : !['G_chip','G_direct'].includes(marker.bundle.manifest.genotype_evidence) ? 'genotype_evidence_not_eligible' : 'matched';
    links.push({...c, marker, status, available_alleles:alleles});
  }
  if (links.every(c => c.target === c.control)) throw Error('Contrast has identical allele vectors: ' + rule.id);
  return links;
}

export function assignments(panel, links, samples) {
  const unresolved = links.some(c => c.status !== 'matched');
  return samples.map(s => {
    if (unresolved) return {sample:s, assignment:'unresolved_definition', alleles:[]};
    const alleles = links.map(link => literalCall(link.marker, panel.positions.get(s.sample_id)));
    let assignment;
    if (alleles.some(pair => pair.includes(null))) assignment = 'missing';
    else if (alleles.some(([a, b]) => a !== b)) assignment = 'heterozygous';
    else if (alleles.every(([a], i) => a === links[i].target)) assignment = 'target';
    else if (alleles.every(([a], i) => a === links[i].control)) assignment = 'control';
    else assignment = 'other_homozygous';
    return {sample:s, assignment, alleles};
  });
}

export function groupAssignments(calls) {
  const groups = new Map();
  for (const call of calls) {
    const group = call.sample.source_group || 'NA';
    if (!groups.has(group)) groups.set(group, []);
    groups.get(group).push(call);
  }
  return groups;
}

export function countsFor(calls) {
  const counts = {roster:calls.length, target:0, control:0, other_homozygous:0, heterozygous:0, missing:0, unresolved_definition:0};
  for (const call of calls) counts[call.assignment]++;
  return counts;
}

export function panelMetadata(panel) {
  return {dataset_id:panel.base.manifest.id, version:panel.base.manifest.version,
    supplement_version:panel.addon?.manifest.version ?? null, assembly:panel.base.manifest.assembly};
}

export function endpointIdentity(environment) {
  const {trait_id, trait_name, environment_id, assay, site, year, unit, method_id, scale_id,
    ontology_id, mapping_status, growth_stage, source_id, source_record_id, protocol_locator} = environment;
  return {trait_id, trait_name, environment_id, assay, site, year, unit, method_id, scale_id,
    ontology_id, mapping_status, growth_stage, source_id, source_record_id, protocol_locator};
}
