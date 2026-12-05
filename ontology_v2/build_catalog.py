#!/usr/bin/env python3
"""Build the public V2 catalogue from frozen definitions, never panel statistics.

Coverage status precedence: available; source_missing for a complete definition
without event DOI; definition_missing for a sourced gene without an admitted definition;
not_documented otherwise. Gene-only bibliography is not variant evidence.
"""
import argparse
from collections import Counter, defaultdict
import gzip
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import quote, unquote

import build_public as alk
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'private_deploy'))
from ontology_evidence import tsv

v1 = alk.v1
SOURCES = (
    'snapshot/index.json.gz', v1.REFERENCE, 'datasets/cloned_catalog/genes.tsv.gz',
    'prior/event_evidence.tsv', 'prior/v4_prior_events.tsv.gz', 'prior/evidence.json.gz',
    'formats/local-literature-definitions.json', alk.EFFECTS,
    f'{v1.REL}/manifest.json', f'{v1.REL}/graph.jsonld.gz', f'{v1.REL}/legacy_ids.tsv.gz',
)
HELD = re.compile(r'source coordinate held|assembly and strand not independently bound|reference.only|proxy', re.I)
DOI = re.compile(r'10\.\d{4,9}/[^\s;,|]+', re.I)


def dois(value):
    if not isinstance(value, str):
        value = ' '.join(x.get('@id', '') if isinstance(x, dict) else str(x) for x in value)
    return sorted({m.group().lower().rstrip('.') for m in DOI.finditer(value)})


def components(chrom, positions, references, states):
    """Reject the whole definition when any ordered component is unresolved."""
    axes = [str(x).split(',') for x in (positions, references, states)]
    v1.need(bool(axes[0]) and len({len(a) for a in axes}) == 1, 'DEFINITION_AXIS')
    result = []
    for pos, ref, state in zip(*axes):
        chrom, pos, ref = v1.coordinate(v1.ASSEMBLY, chrom, pos, ref)
        v1.need(re.fullmatch('[ACGT]+', state) is not None, 'DEFINITION_STATE')
        result.append({'chrom': chrom, 'position': pos, 'ref': ref, 'allele': state})
    v1.need(len({(c['chrom'], c['position']) for c in result}) == len(result), 'DEFINITION_DUPLICATE_SITE')
    return result


def event_key(gene, ordered):
    return [gene, [[c[k] for k in ('chrom', 'position', 'ref', 'allele')] for c in ordered]]


def stable_id(kind, value):
    return 'RFV2:' + kind + ':' + v1.digest(v1.json_bytes(value))[:24]


def build_catalog(public):
    public = Path(public).resolve(strict=True)
    base = alk.build_public(public)
    _, nodes, _ = v1.load_bundle(public, public / v1.REL)
    source_hashes = {name: v1.digest(v1.read(public / name)) for name in SOURCES}
    source_hashes.update(base['source_sha256'])
    snapshot = v1.document(public, 'snapshot/index.json.gz')['genes']
    v1.need(len(snapshot) == 5000 and len({g['id'] for g in snapshot}) == 5000, 'SNAPSHOT_5000_AXIS')
    cloned = v1.table(v1.read(public / 'datasets/cloned_catalog/genes.tsv.gz'),
                      ('gene_id', 'msu', 'rap', 'catalog_dois'), 'cloned catalog')
    cloned_by_id = v1.keyed(cloned, 'gene_id', 'cloned catalog')
    reference = v1.document(public, v1.REFERENCE)
    v1.need(not reference['meta'].get('synthetic', True), 'REFERENCE_SYNTHETIC')
    models, identity = {}, {}
    for g in reference['genes']:
        catalog = g['catalog']
        stable = [x for x in (g['id'], catalog.get('msu'), catalog.get('rap'))
                  if x and re.fullmatch(r'(?:LOC_Os\d{2}g\d+|Os\d{2}g\d+)', x)]
        if not stable:
            continue
        canonical = catalog.get('msu') or catalog.get('rap')
        if not canonical:
            continue
        v1.need(g['assembly'] in v1.ASSEMBLY_LABELS, 'REFERENCE_ASSEMBLY')
        if catalog.get('model'):
            for field in ('chromosome', 'gene_start', 'gene_end', 'strand'):
                v1.need(g[field] == catalog['model'][field], 'REFERENCE_MODEL', g['id'])
        models[canonical] = g
        for identifier in stable:
            v1.need(identifier not in identity or identity[identifier] == canonical, 'REFERENCE_ID_COLLISION', identifier)
            identity[identifier] = canonical
    snapshot_for = {}
    gene_info = {}
    for row in snapshot:
        c = cloned_by_id.get(row['id'])
        candidates = {identity[x] for x in (row['id'], row.get('rap')) if x in identity}
        v1.need(len(candidates) <= 1, 'SNAPSHOT_REFERENCE_IDENTITY', row['id'])
        if c:
            v1.need((bool(candidates) or row.get('rap', '') == c['rap']) and row['id'] in {c['gene_id'], c['msu'], c['rap']},
                    'SNAPSHOT_CLONED_IDENTITY', row['id'])
        canonical = next(iter(candidates), row['id'])
        if candidates:
            v1.need(row.get('rap', '') == (models[canonical]['catalog'].get('rap') or ''), 'SNAPSHOT_REFERENCE_RAP', row['id'])
        v1.need(canonical not in snapshot_for, 'SNAPSHOT_CANONICAL_COLLISION', canonical)
        snapshot_for[canonical] = row['id']
        g = models.get(canonical)
        catalog = g['catalog'] if g else {}
        gene_info[canonical] = {'gene_id': row['id'], 'msu_id': catalog.get('msu') or (c or {}).get('msu', ''),
                                'rap_id': (catalog.get('rap') or '') if g else row.get('rap', ''), 'gene_name': row['name']}

    candidates = {}
    rejected = []
    documented = defaultdict(set)
    complete_without_source = set()
    event_rows = v1.table(v1.read(public / 'prior/event_evidence.tsv'),
                          ('event_id', 'RAP', 'event_doi', 'completeness', 'mapping'), 'event evidence')
    event_by_id = v1.keyed(event_rows, 'event_id', 'event evidence')
    held_signatures = set()
    held_labels = set()
    for row in event_rows:
        gene = identity.get(row['RAP'])
        if gene and HELD.search(row['mapping']):
            held_labels.add((gene, row['source_label']))
            try:
                cs = components(row['chr'], row['pos_in_source_order'], row['reference'], row['reported_state'])
                held_signatures.add(v1.json_bytes(event_key(gene, cs)))
            except ValueError:
                pass

    def admit(identifier, gene, label, ordered, sources, path, mapping='', iri_v1=''):
        if gene not in snapshot_for:
            rejected.append({'source_file': path, 'definition_id': identifier, 'reason': 'outside_snapshot_or_unresolved_gene'})
            return
        ds = dois(sources)
        if ds:
            documented[gene].add('event_source')
        try:
            v1.need(not HELD.search(mapping), 'UNRESOLVED_OR_PROXY_AXIS')
            v1.need((gene, label) not in held_labels and v1.json_bytes(event_key(gene, ordered)) not in held_signatures,
                    'UNRESOLVED_OR_PROXY_AXIS')
            v1.need(bool(ordered), 'DEFINITION_EMPTY')
            model = models[gene]
            v1.need(all(c['chrom'] == model['chromosome'] for c in ordered), 'DEFINITION_GENE_CHROMOSOME')
            v1.need(bool(ds), 'SOURCE_MISSING')
        except (ValueError, KeyError) as error:
            if str(error) == 'SOURCE_MISSING':
                complete_without_source.add(gene)
            rejected.append({'source_file': path, 'definition_id': identifier, 'gene_id': snapshot_for[gene],
                             'reason': str(error)})
            return
        provenance = {'source_file': path, 'source_sha256': source_hashes.get(path, ''), 'definition_id': identifier}
        if iri_v1:
            provenance['definition_iri_v1'] = iri_v1
        if mapping:
            provenance['mapping'] = mapping
        key = v1.json_bytes(event_key(gene, ordered))
        item = candidates.setdefault(key, {'gene': gene, 'components': ordered, 'labels': set(), 'aliases': set(),
                                           'sources': defaultdict(list)})
        item['labels'].add(label)
        item['aliases'].add(identifier)
        for doi in ds:
            if provenance not in item['sources'][doi]:
                item['sources'][doi].append(provenance)

    def admit_table(row, path, v4=False):
        identifier = row['event'] if v4 else row['event_id']
        gene = identity.get(row['gene_id'] if v4 else row['RAP'])
        sources = row['event_doi']
        if gene and dois(sources):
            documented[gene].add('event_source')
        try:
            if not v4:
                v1.need(row['completeness'] in {'单个位点', '完整多位点型'}, 'DEFINITION_INCOMPLETE')
            cs = components(row['chr'], row['positions'] if v4 else row['pos_in_source_order'],
                            row['reference'], row['reported_state'])
        except ValueError as error:
            rejected.append({'source_file': path, 'definition_id': identifier,
                             'gene_id': snapshot_for.get(gene, ''), 'reason': str(error)})
            return
        admit(identifier, gene, row['label'] if v4 else row['source_label'], cs, sources, path,
              '' if v4 else row['mapping'])

    for row in event_rows:
        admit_table(row, 'prior/event_evidence.tsv')
    for row in v1.table(v1.read(public / 'prior/v4_prior_events.tsv.gz'),
                         ('gene_id', 'event', 'positions', 'reference', 'reported_state', 'event_doi'), 'V4 events'):
        admit_table(row, 'prior/v4_prior_events.tsv.gz', True)

    for node in nodes.values():
        if node.get('@type') not in {'LiteratureHaplotypeDefinition', 'ReportedAllele'}:
            continue
        gene_node = nodes[node['gene']['@id']]
        gene = identity.get(gene_node['locusIdentifier'])
        identifier = unquote(node['@id'].rsplit('/', 1)[-1])
        row = event_by_id.get(identifier)
        try:
            if row:
                v1.need(row['completeness'] in {'单个位点', '完整多位点型'}, 'DEFINITION_INCOMPLETE')
            cs = []
            for ref in node['orderedComponents']['@list']:
                comp = nodes[ref['@id']]
                site = nodes[comp['locatedAt']['@id']]
                cs.extend(components(site['chromosome'], site['position'], site['reference'], comp['reportedState']))
            admit(identifier, gene, node['label'], cs, node.get('supportedBy', []),
                  f'{v1.REL}/graph.jsonld.gz', row['mapping'] if row else '', node['@id'])
        except (ValueError, KeyError) as error:
            rejected.append({'source_file': f'{v1.REL}/graph.jsonld.gz', 'definition_id': identifier,
                             'gene_id': snapshot_for.get(gene, ''), 'reason': str(error)})

    for node in v1.document(public, 'formats/local-literature-definitions.json')['@graph']:
        gene = identity.get(node['gene'].removeprefix('rf:gene_'))
        model = models.get(gene)
        if not model:
            raise ValueError('LOCAL_DEFINITION_GENE')
        cs = [components(model['chromosome'], c['position'], c['reference'], c['reportedState'])[0]
              for c in node['orderedComponents']]
        registered = {(v['pos'], v['ref']) for v in model['variants']}
        v1.need(all((c['position'], c['ref']) in registered for c in cs), 'LOCAL_DEFINITION_REFERENCE')
        admit(node['@id'], gene, node['label'], cs, node['supportedBy'], 'formats/local-literature-definitions.json')

    effects = v1.table(v1.read(public / alk.EFFECTS), ('gene_id', 'definition_id', 'marker_state', 'doi', 'trait_id'), alk.EFFECTS)
    audit = v1.document(public, 'prior/evidence.json.gz')
    # The public site's existing reviewed marker-role rule binds these exact claims.
    for row in effects:
        if not row['marker_state']:
            continue
        gene = identity.get(row['gene_id'])
        model = models.get(gene)
        marker, state = row['marker_state'].split('=')
        proof = audit['sites'].get(marker, {})
        matching = [x for x in (model or {}).get('variants', []) if x['id'] == marker]
        if proof.get('level') != '原文功能位点' or row['doi'] not in proof.get('primary', []) or len(matching) != 1:
            rejected.append({'source_file': alk.EFFECTS, 'definition_id': row['definition_id'] or marker,
                             'gene_id': snapshot_for.get(gene, ''), 'reason': 'MARKER_ROLE_NOT_REVIEWED'})
            continue
        variant = matching[0]
        cs = components(model['chromosome'], variant['pos'], variant['ref'], state)
        admit(row['definition_id'] or row['marker_state'], gene, row['label'], cs, row['doi'],
              'prior/evidence.json.gz', proof.get('note', ''))

    evidence = list(base['evidence'])
    alk_keys = {v1.json_bytes(event_key(x['gene_id'], x['components'])) for x in evidence}
    for key, item in sorted(candidates.items()):
        gene = item['gene']
        info = gene_info[gene]
        if key in alk_keys:
            continue
        definition_id = stable_id('DEF', event_key(gene, item['components']))
        for doi, provenance in sorted(item['sources'].items()):
            claims = []
            for row in effects:
                if identity.get(row['gene_id']) != gene or row['doi'] != doi:
                    continue
                exact = row['definition_id'] and row['definition_id'] in item['aliases']
                marker = row['marker_state'] and len(item['components']) == 1 and row['marker_state'] == (
                    'Chr%02d:%d=%s' % (int(item['components'][0]['chrom'][3:]), item['components'][0]['position'], item['components'][0]['allele']))
                if exact or marker:
                    claims.append(row)
            assertion_rows = sorted(claims, key=lambda x: v1.json_bytes(x)) or [None]
            seen = {}
            for claim in assertion_rows:
                trait = claim['trait_id'] if claim else ''
                evidence_id = stable_id('E', [event_key(gene, item['components']), doi, trait])
                if evidence_id in seen:
                    v1.need({k: v for k, v in claim.items() if k != 'definition_id'} ==
                            {k: v for k, v in seen[evidence_id].items() if k != 'definition_id'},
                            'CONFLICTING_EFFECT_ASSERTION', evidence_id)
                    continue
                seen[evidence_id] = claim
                row = {'evidence_id': evidence_id, 'gene_id': gene, 'rap_id': info['rap_id'],
                       'snapshot_gene_id': info['gene_id'], 'gene_name': info['gene_name'],
                       'haplotype': claim['label'] if claim else sorted(item['labels'])[0],
                       'definition_id': definition_id, 'definition_aliases': sorted(item['aliases']),
                       'components': item['components'], 'doi': doi, 'source_url': 'https://doi.org/' + doi,
                       'assertion_kind': 'literature_prior', 'scope': 'literature_haplotype_effect' if claim else 'literature_allele_definition',
                       'evidence_grade': 'ungraded', 'visibility': 'public_detail', 'phase_requirement': 'homozygous_only',
                       'trait_id': trait, 'trait': claim['trait'] if claim else '',
                       'direction': claim['direction'] if claim else '', 'finding': claim['effect'] if claim else '',
                       'context': claim['context'] if claim else '', 'locator': claim['locator'] if claim else '',
                       'provenance': sorted(provenance, key=lambda x: v1.json_bytes(x)),
                       'workbench_path': '?gene=' + quote(info['gene_id'], safe='') + '&evidence_id=' + quote(evidence_id, safe='')}
                v1_iris = {p['definition_iri_v1'] for p in provenance if p.get('definition_iri_v1')}
                row['definition_iri_v1'] = next(iter(v1_iris)) if len(v1_iris) == 1 else ''
                if claim:
                    row['effect_provenance'] = {'source_file': alk.EFFECTS, 'source_sha256': source_hashes[alk.EFFECTS],
                                                'definition_id': claim['definition_id'], 'marker_state': claim['marker_state']}
                    row['basis'] = claim['basis']
                    row['judgment'] = claim['judgment']
                evidence.append(row)
    v1.need(len({e['evidence_id'] for e in evidence}) == len(evidence), 'EVIDENCE_ID_COLLISION')
    counts = Counter(identity.get(e['gene_id'], e['gene_id']) for e in evidence)
    for canonical, info in gene_info.items():
        c = cloned_by_id.get(info['gene_id'])
        g = models.get(canonical)
        if c and dois(c['catalog_dois']):
            documented[canonical].add('gene_bibliography')
        if g and (dois(g.get('sources', [])) or dois(g['catalog'].get('geneDOI', [])) or dois(g['catalog'].get('backgroundDOI', []))):
            documented[canonical].add('gene_bibliography')
    genes = []
    for canonical, info in gene_info.items():
        count = counts[canonical]
        status = 'available' if count else ('source_missing' if canonical in complete_without_source else
                                           'definition_missing' if documented[canonical] else 'not_documented')
        genes.append({**info, 'status': status, 'evidence_count': count,
                      'documentation': sorted(documented[canonical])})
    coverage = {'schema': 'riceflux.evidence.coverage.v2', 'genes': genes, 'counts': dict(sorted(Counter(g['status'] for g in genes).items())),
                'source_sha256': source_hashes,
                'status_policy': __doc__.split('\n\n')[1].strip(),
                'unresolved': sorted(rejected, key=lambda x: v1.json_bytes(x)),
                'unresolved_counts': dict(sorted(Counter(r['reason'] for r in rejected).items()))}
    return {'schema': 'riceflux.evidence.v2', 'evidence': evidence, 'source_sha256': source_hashes}, coverage


def write_or_check(path, content, check):
    if check:
        v1.need(path.is_file() and v1.read(path) == content, 'CATALOG_OUTPUT_MISMATCH', path)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.partial', delete=False) as stream:
        staged = Path(stream.name)
        stream.write(content)
    try:
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public', type=Path, required=True)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--coverage', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args(argv)
    output = args.output or args.public / 'formats/ontology/v2/evidence.json'
    coverage_path = args.coverage or args.public / 'formats/ontology/v2/coverage.json.gz'
    evidence, coverage = build_catalog(args.public)
    outputs = (
        (output, v1.json_bytes(evidence)),
        (output.with_suffix('.tsv'), tsv(evidence['evidence']).encode()),
        (coverage_path, gzip.compress(v1.json_bytes(coverage), mtime=0)),
        (coverage_path.with_suffix('').with_suffix('.tsv'), tsv(coverage['genes'], coverage=True).encode()),
    )
    v1.need(len({path.resolve() for path, _ in outputs}) == len(outputs), 'CATALOG_OUTPUT_COLLISION')
    for path, content in outputs:
        write_or_check(path, content, args.check)
    print(json.dumps({'evidence': len(evidence['evidence']), 'genes': len(coverage['genes']), 'coverage': coverage['counts'],
                      'scopes': dict(Counter(e['scope'] for e in evidence['evidence'])), 'checked': args.check}, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
