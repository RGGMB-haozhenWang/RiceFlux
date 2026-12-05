#!/usr/bin/env python3
"""Freeze explicit public molecular contrasts; never read measured panel outcomes."""
import argparse
import ast
import collections
import copy
import csv
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import unicodedata

SCHEMA = 'RiceFlux panel evidence plan 1.0'
STABLE_GENE = re.compile(r'(?:Os\d{2}g\d{7}|LOC_Os\d{2}g\d{5})\Z')
DNA = re.compile(r'[ACGT]+\Z')
DOI = re.compile(r'10\.\d{4,9}/[^\s|]+', re.I)
DIRECTIONS = {'increase': 'higher', 'promoting': 'higher', 'larger': 'higher',
              'delaying': 'higher', 'decrease': 'lower', 'reduce': 'lower', 'shorter': 'lower'}
# Equivalent labels only; no numeric unit conversion or assay-scale substitution.
UNIT_EQUIVALENTS = [('天', 'days', 'day', 'd'), ('°C', '℃'), ('粒/穗', '粒')]
AUDIT_FIELDS = ['source', 'row', 'claim_id', 'gene_id', 'trait_id', 'target', 'control',
                'status', 'reason', 'comparison_id', 'evidence_class', 'doi']


def normalized_label(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value or '')).replace('‑', '-').casefold()


def chromosome(value):
    match = re.fullmatch(r'(?:Chr|chr)?0*(\d{1,2})', str(value))
    if not match or not 1 <= int(match[1]) <= 12:
        raise ValueError('invalid_chromosome')
    return 'Chr' + str(int(match[1]))


def validate_pair(target, control):
    """Normalize shared padding, retaining literal nonempty VCF-style alleles."""
    sides = []
    for side in (target, control):
        components = sorted(copy.deepcopy(side['components']), key=lambda c: int(c['pos']))
        if not components:
            raise ValueError('missing_components')
        for c in components:
            c['pos'] = int(c['pos'])
            if c['pos'] < 1 or not DNA.fullmatch(c['ref']) or not DNA.fullmatch(c['state']):
                raise ValueError('nonliteral_or_invalid_component')
        if len({c['pos'] for c in components}) != len(components):
            raise ValueError('duplicate_position')
        sides.append(components)
    if [(c['pos'], c['ref']) for c in sides[0]] != [(c['pos'], c['ref']) for c in sides[1]]:
        raise ValueError('different_component_axes')
    for a, b in zip(*sides):
        pos = a['pos']
        alleles = [a['ref'], a['state'], b['state']]
        if len({len(s) for s in alleles}) > 1 and len({s[0] for s in alleles}) != 1:
            raise ValueError('unanchored_indel')
        while all(len(s) > 1 for s in alleles) and len({s[-1] for s in alleles}) == 1:
            alleles = [s[:-1] for s in alleles]
        while all(len(s) > 1 for s in alleles) and len({s[0] for s in alleles}) == 1:
            alleles = [s[1:] for s in alleles]
            pos += 1
        a.update(pos=pos, ref=alleles[0], state=alleles[1])
        b.update(pos=pos, ref=alleles[0], state=alleles[2])
    for side in sides:
        for a, b in zip(side, side[1:]):
            if a['pos'] + len(a['ref']) > b['pos']:
                raise ValueError('overlapping_components')
    if sides[0] == sides[1]:
        raise ValueError('identical_states')
    return ({**target, 'components': sides[0]}, {**control, 'components': sides[1]})


def state_key(side):
    return tuple((c['pos'], c['ref'], c['state']) for c in side['components'])


def pair_key(rule):
    return (rule['gene_id'], rule['chrom'], rule['trait_id'],
            tuple(sorted((state_key(rule['target']), state_key(rule['control'])))))


def opposite(goal):
    return {'higher': 'lower', 'lower': 'higher', 'unspecified': 'unspecified'}[goal]


class PublicSources:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.hashes = {}

    def read(self, relative):
        path = self.root / relative
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or getattr(info, 'st_flags', 0) & getattr(stat, 'SF_DATALESS', 0x40000000):
            raise ValueError(f'nonresident_or_nonregular_source: {relative}')
        content = path.read_bytes()
        self.hashes[relative] = hashlib.sha256(content).hexdigest()
        return (gzip.decompress(content) if str(path).endswith('.gz') else content).decode('utf-8-sig')

    def rows(self, relative):
        return list(csv.DictReader(io.StringIO(self.read(relative)), delimiter='\t'))

    def json(self, relative):
        return json.loads(self.read(relative))


def freeze(public, baseline_path):
    sources = PublicSources(public)
    baseline_stat = Path(baseline_path).stat()
    if getattr(baseline_stat, 'st_flags', 0) & getattr(stat, 'SF_DATALESS', 0x40000000):
        raise ValueError('nonresident_baseline')
    baseline_bytes = Path(baseline_path).read_bytes()
    baseline = json.loads(baseline_bytes)
    if baseline.get('schema') != SCHEMA or not baseline.get('comparisons'):
        raise ValueError('invalid_baseline_plan')
    events = sources.rows('prior/prior_events.tsv')
    broad = sources.rows('prior/broad_qtn_sites.tsv')
    haplotypes = sources.rows('formats/haplotype-effects.tsv')
    directions = sources.rows('formats/function-review/effect_direction.txt')
    quantities = sources.rows('formats/literature-effect-sizes.tsv')
    primary = sources.rows('prior/primary_contrasts.tsv')
    vocabulary = sources.json('formats/trait-vocabulary.v1.json')
    definitions = sources.json('formats/literature.json').get('@graph', [])
    for relative in ['formats/local-literature-definitions.json']:
        if (sources.root / relative).exists():
            definitions += sources.json(relative).get('@graph', [])
    gene_index = sources.rows('formats/gene_index.tsv')
    raw_priors = {'formats/prior.tsv': sources.rows('formats/prior.tsv')}
    for relative in ('formats/prior_477.tsv', 'formats/prior_expanded.tsv.gz'):
        if (sources.root / relative).is_file():
            raw_priors[relative] = sources.rows(relative)
    aliases = collections.defaultdict(set)
    names = {}
    for row in gene_index:
        gene = row['riceflux_gene_id']
        if STABLE_GENE.fullmatch(gene):
            names[gene] = row['QTG']
            for value in [row['source_gene_id'], row['MSU_ID'], gene] + row['QTG'].split('/'):
                aliases[normalized_label(value)].add(gene)
    for row in events:
        if STABLE_GENE.fullmatch(row['RAP']):
            names.setdefault(row['RAP'], row['gene'])
            aliases[normalized_label(row['gene'])].add(row['RAP'])
            aliases[normalized_label(row['RAP'])].add(row['RAP'])
    for row in broad:
        if STABLE_GENE.fullmatch(row['RAP']):
            aliases[normalized_label(row['基因'])].add(row['RAP'])
            names.setdefault(row['RAP'], row['基因'])
    for rule in baseline['comparisons']:
        gene = rule['gene_id']
        names.setdefault(gene, rule['gene_name'])
        aliases[normalized_label(gene)].add(gene)
        for name in rule['gene_name'].split('/'):
            aliases[normalized_label(name)].add(gene)

    def gene_id(value):
        # An already stable public ID is retained, never remapped by a gene symbol.
        if STABLE_GENE.fullmatch(value or ''):
            return value
        matches = aliases.get(normalized_label(value), set())
        if len(matches) != 1:
            raise ValueError('ambiguous_or_missing_gene_identity')
        return next(iter(matches))

    trait_aliases = collections.defaultdict(set)
    for trait in vocabulary['traits']:
        for label in [trait['id'], trait.get('en', ''), trait.get('zh', '')] + trait.get('aliases', []):
            trait_aliases[normalized_label(label)].add(trait['id'])

    def trait_id(value):
        value = re.sub(r'\s*\([^)]*\)\s*$', '', value)
        # Historical endpoint labels are explicit assay names, not broader gene functions.
        exact = {'Scale of leaf blast resistance': 'leaf_blast',
                 'Lesion length of rice bacterial blight_C5': 'blight'}
        if value in exact:
            return exact[value]
        matches = trait_aliases.get(normalized_label(value), set())
        if len(matches) != 1:
            raise ValueError('ambiguous_or_missing_trait')
        return next(iter(matches))

    definition_map = {}
    all_definitions = []
    label_map = collections.defaultdict(list)
    references = collections.defaultdict(set)

    def register(identity, gene, chrom, label, components, dois=()):
        item = {'gene_id': gene, 'chrom': chromosome(chrom), 'label': label,
                'definition_id': identity, 'components': components, 'dois': set(dois)}
        if identity:
            if identity in definition_map and (definition_map[identity]['gene_id'] != gene or
                    definition_map[identity]['components'] != components):
                raise ValueError('conflicting_definition_id: ' + identity)
            definition_map[identity] = item
        all_definitions.append(item)
        label_map[(gene, normalized_label(label))].append(item)
        for c in components:
            references[(gene, item['chrom'], int(c['pos']))].add(c['ref'])
        return item

    for row in events:
        try:
            positions = [int(x) for x in row['pos_in_source_order'].split(',')]
            refs, states = row['reference'].split(','), row['reported_state'].split(',')
            if len(positions) != len(refs) or len(refs) != len(states):
                continue
            if any(not DNA.fullmatch(s) for s in refs + states):
                continue
            register(row['event_id'], gene_id(row['RAP']), row['chr'], row['source_label'],
                     [dict(pos=p, ref=r, state=s) for p, r, s in zip(positions, refs, states)],
                     DOI.findall(row['sources']))
        except ValueError:
            continue
    for definition in definitions:
        if definition.get('@type') != 'HaplotypeDefinition':
            continue
        gene = gene_id(definition['gene'].removeprefix('rf:gene_'))
        chrom = re.search(r'(?:LOC_)?Os(\d{2})g', gene)[1]
        register(definition['@id'], gene, chrom, definition['label'],
                 [dict(pos=int(c['position']), ref=c['reference'], state=c['reportedState'])
                  for c in definition['orderedComponents']],
                 DOI.findall(' '.join(definition.get('supportedBy', []))))
    for rule in baseline['comparisons']:
        for side in ('target', 'control'):
            d = rule[side]
            register(d.get('definition_id', ''), rule['gene_id'], rule['chrom'],
                     rule['gene_name'].split('/')[0] + ' ' + d['label'], d['components'], [rule['doi']])
    for row in haplotypes:
        if row['definition_id'] in definition_map:
            d = definition_map[row['definition_id']]
            label_map[(d['gene_id'], normalized_label(row['label']))].append(d)
    for row in broad:
        match = re.fullmatch(r'(Chr\d+):(\d+)', row['正链坐标'])
        if match:
            references[(row['RAP'], chromosome(match[1]), int(match[2]))].add(row['REF'])

    def resolve(gene, text, definition_id='', context=None):
        if definition_id:
            if definition_id not in definition_map:
                raise ValueError('missing_definition')
            d = definition_map[definition_id]
            if d['gene_id'] != gene:
                raise ValueError('definition_gene_identity_mismatch')
            return copy.deepcopy(d)
        candidates = label_map.get((gene, normalized_label(text)), [])
        unique = {(d['chrom'], state_key(d)): d for d in candidates}
        if len(unique) == 1:
            return copy.deepcopy(next(iter(unique.values())))
        if len(unique) > 1:
            raise ValueError('ambiguous_label_definition')
        if text in definition_map:
            return resolve(gene, '', text)
        # An event string must specify every literal state; no Hap-name decoding.
        match = re.search(r'Chr0*(\d+):(\d+)(?::|\s+)([ACGT]+)>([ACGT]+)((?:,\d+:[ACGT]+>[ACGT]+)*)', text)
        if match:
            chrom = chromosome(match[1])
            parts = [(match[2], match[3], match[4])] + re.findall(r',(\d+):([ACGT]+)>([ACGT]+)', match[5])
            components = [dict(pos=int(p), ref=r, state=s) for p, r, s in parts]
        else:
            match = re.search(r'Chr0*(\d+):(\d+)\s*(?:=|：|:|\s)\s*([ACGT]+)(?![A-Za-z])', text)
            if match:
                chrom, pos, allele = chromosome(match[1]), int(match[2]), match[3]
                refs = references.get((gene, chrom, pos), set())
                if len(refs) != 1:
                    raise ValueError('missing_or_conflicting_reference')
                components = [dict(pos=pos, ref=next(iter(refs)), state=allele)]
            elif context and len(context['components']) == 1:
                match = re.search(r'(?:同位点|该位点)\s*([ACGT]+)(?![A-Za-z])', text)
                if not match:
                    raise ValueError('comparator_molecular_state_not_explicit')
                chrom = context['chrom']
                components = [{**context['components'][0], 'state': match[1]}]
            else:
                raise ValueError('molecular_state_not_explicit')
        return dict(gene_id=gene, chrom=chrom, label=text, definition_id='', components=components, dois=set())

    comparisons, audit, by_pair = [], [], {}

    def record(source, rownum, claim, gene='', trait='', target='', control='', status='excluded',
               reason='', comparison_id='', evidence_class='', doi=''):
        audit.append(dict(zip(AUDIT_FIELDS, [source, rownum, claim, gene, trait, target, control,
                     status, reason, comparison_id, evidence_class, doi])))

    def admit(rule, source, rownum, claim, evidence_class, reason='explicit_both_states'):
        if not STABLE_GENE.fullmatch(rule['gene_id']):
            raise ValueError('invalid_stable_gene')
        if not rule['trait_id']:
            raise ValueError('missing_trait')
        rule['chrom'] = chromosome(rule['chrom'])
        rule['target'], rule['control'] = validate_pair(rule['target'], rule['control'])
        if rule['goal'] not in ('higher', 'lower', 'unspecified'):
            raise ValueError('invalid_goal')
        key = pair_key(rule)
        provenance = {'source': source, 'row': rownum, 'claim_id': claim,
                      'doi': rule['doi'], 'evidence_class': evidence_class}
        if key in by_pair:
            old = by_pair[key]
            same_orientation = state_key(rule['target']) == state_key(old['target'])
            goal = rule['goal'] if same_orientation else opposite(rule['goal'])
            if old['goal'] == 'unspecified' and goal != 'unspecified' and not old.get('direction_conflict'):
                old['goal'], old['direction_rationale'] = goal, 'explicit same molecular pair and trait in public source'
            elif goal != 'unspecified' and old['goal'] != goal:
                old['goal'] = 'unspecified'
                old['direction_conflict'] = True
                old['direction_rationale'] = 'conflicting signed directions for the same molecular pair; no panel-derived resolution'
            old['source_claims'].append(provenance)
            old['aliases'].append({'claim_id': claim, 'target': rule['target']['label'],
                                   'control': rule['control']['label'], 'reversed': not same_orientation})
            record(source, rownum, claim, rule['gene_id'], rule['trait_id'], rule['target']['label'],
                   rule['control']['label'], 'alias', reason, old['id'], evidence_class, rule['doi'])
            return old
        rule['source_claims'], rule['aliases'] = [provenance], []
        rule.setdefault('direction_rationale', 'explicit same-pair public direction' if rule['goal'] != 'unspecified'
                        else 'signed direction absent for this exact molecular pair and trait; no panel-derived direction')
        rule['effectiveness_status'] = 'public_prior_claim_not_independently_verified_in_target_panel'
        comparisons.append(rule)
        by_pair[key] = rule
        record(source, rownum, claim, rule['gene_id'], rule['trait_id'], rule['target']['label'],
               rule['control']['label'], 'admitted', reason, rule['id'], evidence_class, rule['doi'])
        return rule

    def make_rule(gene, trait, target, control, direction, doi, basis, claim):
        if target['chrom'] != control['chrom']:
            raise ValueError('different_chromosomes')
        if not DOI.fullmatch(doi or ''):
            raise ValueError('missing_claim_doi')
        return dict(id='public_' + hashlib.sha256(claim.encode()).hexdigest()[:16],
                    gene_id=gene, gene_name=names.get(gene, gene), chrom=target['chrom'], trait_id=trait,
                    goal=DIRECTIONS.get(direction, 'unspecified'),
                    target={k: target[k] for k in ('label', 'definition_id', 'components')},
                    control={k: control[k] for k in ('label', 'definition_id', 'components')}, doi=doi, basis=basis)

    for i, rule in enumerate(baseline['comparisons'], 1):
        admit(copy.deepcopy(rule), 'baseline', i, rule['id'], 'previously_frozen_public_pair')

    for i, row in enumerate(haplotypes, 2):
        source = 'formats/haplotype-effects.tsv'
        claim = row['definition_id'] or row['label']
        try:
            gene = gene_id(row['gene_id'])
            if not row['control_definition_id'] and not row['control_label']:
                raise ValueError('comparator_not_explicit')
            target = resolve(gene, row['marker_state'] or row['label'], row['definition_id'])
            control = resolve(gene, row['control_label'], row['control_definition_id'], target)
            admit(make_rule(gene, row['trait_id'], target, control, row['direction'], row['doi'],
                            row['basis'], source + ':' + str(i)), source, i, claim, 'public_literature_pair')
        except ValueError as error:
            record(source, i, claim, row['gene_id'], row['trait_id'], row['label'], row['control_label'], reason=str(error), doi=row['doi'])

    for i, row in enumerate(directions, 2):
        source = 'formats/function-review/effect_direction.txt'
        try:
            gene = gene_id(row['rap_id'] or row['msu_id'])
            if row['comparison_status'] != 'comparator_stated' or not row['control_allele']:
                raise ValueError('comparator_not_explicit')
            bridge = row['effect_id'] in ('REVIEW:20', 'REVIEW:21', 'REVIEW:22')
            if bridge:
                # Reviewed source bridge supplied by Root: Figure 2 explicitly identifies intact FAZ1.
                if gene != 'Os02g0244100' or row['doi'] != '10.1038/ng2014' or 'Chr2:8117283 CA>C' not in row['effect_allele'] or row['control_allele'] != 'FAZ1 参考型':
                    raise ValueError('reviewed_source_bridge_input_changed')
                target = resolve(gene, 'Chr2:8117283:CA>C')
                control = resolve(gene, 'Chr2:8117283:CA>CA')
            else:
                target = resolve(gene, row['event_definition'] or row['effect_allele'])
                control = resolve(gene, row['control_allele'], context=target)
            admit(make_rule(gene, row['trait_id'], target, control, row['direction'], row['doi'],
                            row['design'], source + ':' + row['effect_id']), source, i, row['effect_id'], 'public_primary_source_review',
                  'source_bridge_https://doi.org/10.1038/ng2014_Figure_2_intact_FAZ1_CA_vs_WY3_C' if bridge else 'explicit_both_states')
        except ValueError as error:
            record(source, i, row['effect_id'], row['rap_id'], row['trait_id'], row['effect_allele'],
                   row['control_allele'], reason=str(error), doi=row['doi'])

    # Exact explicit state strings join source definitions; suffix numbering never chooses a site.
    primary_seen = set()
    for i, row in enumerate(primary, 2):
        source = 'prior/primary_contrasts.tsv'
        claim_key = tuple(row[k] for k in ('gene', 'effect_state', 'control_state', 'trait'))
        claim = ':'.join(claim_key)
        if claim_key in primary_seen:
            record(source, i, claim, status='alias', reason='same_public_pair_repeated_across_endpoints')
            continue
        primary_seen.add(claim_key)
        gene = ''
        try:
            symbol = re.sub(r'_(?:marker|partial|site\d+)$', '', row['gene'])
            gene = gene_id(symbol)
            trait = trait_id(row['trait'])
            options = []
            candidates = [d for d in all_definitions if d['gene_id'] == gene]
            for t in candidates:
                if ''.join(c['state'] for c in t['components']) != row['effect_state']:
                    continue
                for c in candidates:
                    if (t['chrom'] == c['chrom'] and ''.join(x['state'] for x in c['components']) == row['control_state']
                            and [(x['pos'], x['ref']) for x in t['components']] == [(x['pos'], x['ref']) for x in c['components']]):
                        options.append((t, c))
            for d in candidates:
                if len(d['components']) == 1 and len(row['effect_state']) == 1 and len(row['control_state']) == 1:
                    component = d['components'][0]
                    if {row['effect_state'], row['control_state']} <= {component['ref'], component['state']}:
                        t = {**d, 'label': row['effect_state'], 'components': [{**component, 'state': row['effect_state']}]}
                        c = {**d, 'label': row['control_state'], 'components': [{**component, 'state': row['control_state']}]}
                        options.append((t, c))
            for site in broad:
                if site['RAP'] != gene or len(row['effect_state']) != 1 or len(row['control_state']) != 1:
                    continue
                # Both explicit states must be admitted by this source site; REF alone does not pick a site.
                alleles = site['全群体观察碱基'].split(',')
                if not {row['effect_state'], row['control_state']} <= set(alleles):
                    continue
                chrom, pos = site['正链坐标'].split(':')
                t = dict(gene_id=gene, chrom=chromosome(chrom), label=row['effect_state'], definition_id='',
                         components=[dict(pos=int(pos), ref=site['REF'], state=row['effect_state'])], dois=set())
                c = {**t, 'label': row['control_state'], 'components': [dict(pos=int(pos), ref=site['REF'], state=row['control_state'])]}
                options.append((t, c))
            unique = {(t['chrom'], state_key(t), state_key(c)): (t, c) for t, c in options}
            if len(unique) != 1:
                raise ValueError('missing_or_ambiguous_primary_ordered_site_definition')
            target, control = next(iter(unique.values()))
            # Historical primary contrast has no literature DOI of its own. Keep source classes apart.
            rule = dict(id='primary_' + hashlib.sha256(claim.encode()).hexdigest()[:16], gene_id=gene,
                        gene_name=names.get(gene, symbol), chrom=target['chrom'], trait_id=trait, goal='unspecified',
                        target={k: target[k] for k in ('label', 'definition_id', 'components')},
                        control={k: control[k] for k in ('label', 'definition_id', 'components')},
                        doi='', basis='historically_exposed_public_primary_pair',
                        source_doi_status='no_same_pair_primary_source_doi_asserted')
            admit(rule, source, i, claim, 'public_historical_primary_pair')
        except ValueError as error:
            record(source, i, claim, gene, row['trait'], row['effect_state'], row['control_state'], reason=str(error))

    # Quantification rows only annotate already admitted claims; a named material is not a genotype.
    for i, row in enumerate(quantities, 2):
        matching = [r for r in comparisons if r['gene_id'] == row['gene_id'] and r['trait_id'] == row['trait_id']
                    and any(p['doi'] == row['doi'] for p in r['source_claims'])
                    and (r['target'].get('definition_id') == row['claim_key'] or
                         normalized_label(r['target']['label']) == normalized_label(row['label']))]
        record('formats/literature-effect-sizes.tsv', i, row['claim_key'], row['gene_id'], row['trait_id'], row['label'], row['comparison'],
               'catalogued', 'quantification_annotation_only' if matching else 'no_explicit_genotyped_pair_in_quantification',
               '|'.join(r['id'] for r in matching), 'literature_quantification', row['doi'])
    for i, row in enumerate(events, 2):
        record('prior/prior_events.tsv', i, row['event_id'], row['RAP'], target=row['source_label'], status='catalogued',
               reason='event_definition_only_no_independent_pair_or_trait', evidence_class=row['evidence'], doi=row['sources'])
    for i, row in enumerate(broad, 2):
        record('prior/broad_qtn_sites.tsv', i, row['事件ID'], row['RAP'], target=row['正链坐标'], status='catalogued',
               reason='site_catalogue_not_an_independent_pair_claim', evidence_class=row['已发布分类'],
               doi='functional=' + row['功能原文及定位DOI'] + ';event=' + row['事件来源DOI'] + ';gene=' + row['基因文献DOI'])
    for source, raw_prior in raw_priors.items():
        for i, row in enumerate(raw_prior, 2):
            record(source, i, row.get('QTG', '') + ':' + str(i), row['MSU_ID'], row['Trait'],
                   row['Hap'] + ' | Function=' + row.get('Function', ''), '', 'catalogued',
                   'raw_alt_function_label_not_independent_functional_validation_or_explicit_comparator',
                   evidence_class='upstream_raw_prior_function_label', doi=row.get('Source_DOI', ''))

    units = copy.deepcopy(baseline['units'])
    unit_sources = []
    # Parse a literal public catalogue table without importing the preparation program.
    catalogue_path = '../scripts/prepare-panel-evidence.py'
    if (sources.root / catalogue_path).is_file():
        tree = ast.parse(sources.read(catalogue_path))
        for node in tree.body:
            if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == 'TRAITS' for t in node.targets):
                for entry in ast.literal_eval(node.value).values():
                    trait, unit = entry[0], entry[2]
                    units.setdefault(trait, [])
                    if not units[trait] or unit in units[trait] or any(unit in group and any(u in group for u in units[trait]) for group in UNIT_EQUIVALENTS):
                        if unit not in units[trait]:
                            units[trait].append(unit)
                        unit_sources.append({'source': catalogue_path + ':TRAITS', 'trait_id': trait, 'unit': unit})
    for path in sorted((sources.root / 'datasets').glob('*/environments.tsv')):
        relative = str(path.relative_to(sources.root))
        for row in sources.rows(relative):
            trait, unit = row.get('trait_id'), row.get('unit', '')
            if not trait or not unit or unit in ('原表单位未注明', 'NA', 'unknown'):
                continue
            units.setdefault(trait, [])
            if not units[trait] or unit in units[trait] or any(unit in group and any(u in group for u in units[trait]) for group in UNIT_EQUIVALENTS):
                if unit not in units[trait]:
                    units[trait].append(unit)
                unit_sources.append({'source': relative, 'trait_id': trait, 'unit': unit})
    for rule in comparisons:
        units.setdefault(rule['trait_id'], [])
    plan = {k: copy.deepcopy(v) for k, v in baseline.items() if k != 'comparisons'}
    fingerprint = hashlib.sha256(json.dumps({'public': sources.hashes, 'baseline': hashlib.sha256(baseline_bytes).hexdigest()}, sort_keys=True).encode()).hexdigest()
    plan.update(plan_id='public_explicit_pairs_' + fingerprint[:16], panels=['rice3k', 'rice6044', 'ricenavi404'],
                units={k: sorted(v) for k, v in sorted(units.items())}, comparisons=comparisons,
                source_sha256=dict(sorted(sources.hashes.items())), baseline_sha256=hashlib.sha256(baseline_bytes).hexdigest(),
                raw_prior_lineage=[{'source': source, 'rows': len(rows),
                    'role': 'public mirrored raw prior table; Source_DOI is attribution, not independently verified effectiveness',
                    'relationship': 'overlapping representations of the public upstream catalogue; never additional independent claims',
                    'admission': 'REF supplies coordinate reference only; no comparator synthesized from it'}
                    for source, rows in raw_priors.items()],
                admission_policy={'both_states': 'literal sequence states on identical reference coordinate axes; no reference imputation or Hap-name decoding',
                                  'direction': 'same-pair public signed evidence only; absent or conflicting direction is unspecified',
                                  'deduplication': 'one gene, trait and unordered molecular pair; retain source claims and orientation aliases',
                                  'indels': 'literal anchored alleles; common padding minimized jointly; no upstream FASTA left-alignment revalidation',
                                  'public_exposure': 'all priors and baseline are historically exposed; no independent confirmatory claim',
                                  'units': 'exact endpoint units and baseline approved equivalents only; empty list preserves unavailable mapping'},
                endpoint_unit_sources=sorted({json.dumps(x, sort_keys=True) for x in unit_sources}),
                admission_summary={'comparisons': len(comparisons), 'unspecified_direction': sum(r['goal'] == 'unspecified' for r in comparisons),
                                   'status_counts': dict(sorted(collections.Counter(r['status'] for r in audit).items())),
                                   'excluded_reasons': dict(sorted(collections.Counter(r['reason'] for r in audit if r['status'] == 'excluded').items()))})
    plan['endpoint_unit_sources'] = [json.loads(x) for x in plan['endpoint_unit_sources']]
    return plan, audit


def write_new(path, content):
    """Publish a complete file exclusively; an existing frozen output is never replaced."""
    path = Path(path)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='') as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.link(temporary, path)
    finally:
        os.unlink(temporary)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--public', required=True, type=Path)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    audit_path = args.output.with_name(args.output.stem + '_admission.tsv')
    if args.output.exists() or audit_path.exists():
        parser.error('output or sibling admission audit already exists; choose a new path')
    plan, audit = freeze(args.public, args.baseline)
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=AUDIT_FIELDS, delimiter='\t', lineterminator='\n')
    writer.writeheader()
    writer.writerows(audit)
    write_new(audit_path, buffer.getvalue())
    write_new(args.output, json.dumps(plan, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(plan['admission_summary'], ensure_ascii=False, sort_keys=True))


if __name__ == '__main__':
    main()
