#!/usr/bin/env python3
"""Call rice gene targets with samtools/bcftools; never infer REF from absence.

Genes TSV follows Core37: gene_id, name, trait, assembly, chrom,
start_1based, end_1based, strand. Missing coordinates/strand may be resolved
from exact GFF3 gene IDs (a leading 'gene:' is supported). Coordinates are
1-based closed. --intervals TSV has gene_id, chrom, start_1based, end_1based;
it REPLACES that gene's default body + strand-oriented upstream 2 kb target.

Optional --haplotypes TSV has one row per defining locus, with columns
gene_id, haplotype, assembly, chrom, position, ref, allele, trait, function,
direction. JSON accepts a list of these rows, or {"definitions": [rows]}.
Each row describes a normalized forward-reference allele at an exact locus;
rows sharing (gene_id, haplotype) form a conjunction. Optional evidence,
source, citation and qualifier columns are preserved. No implicit Hap labels,
functional effects, ancestry, or favorable-allele relationships are invented.
Multi-locus heterozygous matches need phase evidence and remain unknown here.
"""

import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import unquote

from variant_events import classify_allele


def add_arguments(parser):
    parser.add_argument('--bam', required=True, help='Coordinate-sorted indexed rice BAM')
    parser.add_argument('--reference', required=True, help='Same-assembly FASTA with existing .fai')
    parser.add_argument('--assembly', required=True, help='Confirmed rice assembly identifier')
    parser.add_argument('--genes', required=True, help='Core37 gene TSV with strand')
    parser.add_argument('--gff', help='Same-assembly GFF3 for exact gene ID resolution')
    parser.add_argument('--intervals', help='Per-gene replacement target interval TSV')
    parser.add_argument('--haplotypes', help='Normalized Hap definition TSV or JSON')
    parser.add_argument('--sample-id', help='BAM SM name; required if ambiguous or no RG')
    parser.add_argument('--core-set', default='custom', help='Core gene set name')
    parser.add_argument('--output', required=True, help='Destination target-calls JSON')
    parser.add_argument('--samtools', default='samtools')
    parser.add_argument('--bcftools', default='bcftools')
    parser.add_argument('--min-dp', type=int, default=5)
    parser.add_argument('--max-dp', type=int, default=100)
    parser.add_argument('--min-gq', type=float, default=20)
    parser.add_argument('--min-qual', type=float, default=30)
    parser.add_argument('--timeout', type=int, default=3600, help='Seconds per executable stage')


def checked(command, timeout=3600):
    result = subprocess.run(command, text=True, capture_output=True, timeout=timeout)
    if result.returncode:
        raise ValueError(f'{Path(command[0]).name} failed: {result.stderr.strip()[-3000:]}')
    return result.stdout


def tsv(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle, delimiter='\t')
        if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
            raise ValueError(f'Invalid/duplicate TSV headers: {path}')
        rows = []
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f'Malformed TSV row in {path}')
            rows.append({key: value.strip() for key, value in row.items()})
        return rows


def assembly_claim(value, assembly, source):
    if value and value != assembly:
        raise ValueError(f'Assembly mismatch in {source}: {value!r} != {assembly!r}')


def interval(row, lengths):
    chrom = row.get('chrom', '')
    try:
        start, end = int(row['start_1based']), int(row['end_1based'])
    except (ValueError, KeyError):
        raise ValueError('Coordinates require integer start_1based/end_1based') from None
    if chrom not in lengths or not 1 <= start <= end <= lengths[chrom]:
        raise ValueError(f'Invalid/exact-contig-mismatched interval: {chrom}:{start}-{end}')
    return chrom, start, end


def load_genes(path, lengths, assembly, gff=None, overrides=None):
    annotations = {}
    if gff:
        with Path(gff).open(encoding='utf-8') as handle:
            for line in handle:
                if line.startswith('##FASTA'):
                    break
                if line.startswith('##genome-build '):
                    assembly_claim(line.strip().split()[-1], assembly, 'GFF3 genome-build')
                if line.startswith('#') or not line.strip():
                    continue
                fields = line.rstrip('\n').split('\t')
                if len(fields) != 9:
                    raise ValueError('Malformed GFF3 record')
                if fields[2] != 'gene':
                    continue
                attrs = dict(item.split('=', 1) for item in fields[8].split(';') if '=' in item)
                ids = {unquote(attrs[key]).removeprefix('gene:') for key in ('ID', 'gene_id') if key in attrs}
                annotation = {'chrom': fields[0], 'start_1based': fields[3],
                              'end_1based': fields[4], 'strand': fields[6]}
                for gene_id in ids:
                    if gene_id in annotations and annotations[gene_id] != annotation:
                        raise ValueError(f'Conflicting GFF3 coordinates for {gene_id}')
                    annotations[gene_id] = annotation
    genes = []
    seen = set()
    for row in tsv(path):
        gene_id = row.get('gene_id', '')
        if not gene_id or gene_id in seen:
            raise ValueError(f'Missing/duplicate gene_id: {gene_id!r}')
        seen.add(gene_id)
        assembly_claim(row.get('assembly'), assembly, f'gene {gene_id}')
        annotation = annotations.get(gene_id.removeprefix('gene:'))
        has_coords = [bool(row.get(key)) for key in ('chrom', 'start_1based', 'end_1based')]
        if any(has_coords) and not all(has_coords):
            raise ValueError(f'Partial gene coordinates for {gene_id}')
        if annotation and all(has_coords):
            if interval(annotation, lengths) != interval(row, lengths):
                raise ValueError(f'TSV/GFF3 coordinate conflict for {gene_id}')
            if row.get('strand') in ('+', '-') and annotation['strand'] in ('+', '-') and row['strand'] != annotation['strand']:
                raise ValueError(f'TSV/GFF3 strand conflict for {gene_id}')
        resolved = {**(annotation or {}), **{key: value for key, value in row.items() if value}}
        chrom, start, end = interval(resolved, lengths)
        strand = resolved.get('strand')
        if strand not in ('+', '-'):
            raise ValueError(f'Explicit + or - strand required for {gene_id}')
        genes.append({'gene_id': gene_id, 'name': row.get('name') or gene_id,
                      'trait': row.get('trait', ''), 'chrom': chrom,
                      'start_1based': start, 'end_1based': end, 'strand': strand,
                      'target': {'chrom': chrom, 'start_1based': max(1, start - 2000) if strand == '+' else start,
                                 'end_1based': end if strand == '+' else min(lengths[chrom], end + 2000),
                                 'source': 'gene_body_and_upstream_2kb'}})
    if not genes:
        raise ValueError('Gene table is empty')
    if overrides:
        by_id = {gene['gene_id']: gene for gene in genes}
        seen = set()
        for row in tsv(overrides):
            gene_id = row.get('gene_id')
            if gene_id not in by_id or gene_id in seen:
                raise ValueError(f'Unknown/duplicate override gene_id: {gene_id}')
            seen.add(gene_id)
            assembly_claim(row.get('assembly'), assembly, 'interval override')
            chrom, start, end = interval(row, lengths)
            if chrom != by_id[gene_id]['chrom']:
                raise ValueError(f'Override changes gene contig: {gene_id}')
            by_id[gene_id]['target'] = {'chrom': chrom, 'start_1based': start,
                                       'end_1based': end, 'source': 'explicit_override'}
    return genes


def load_definitions(path, genes, assembly):
    if not path:
        return []
    if Path(path).suffix.lower() == '.json':
        content = json.loads(Path(path).read_text(encoding='utf-8'))
        rows = content.get('definitions') if isinstance(content, dict) else content
    else:
        rows = tsv(path)
    if not isinstance(rows, list):
        raise ValueError('Hap JSON must be a list or {"definitions": [rows]}')
    by_id = {gene['gene_id']: gene for gene in genes}
    seen = set()
    metadata = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Each Hap definition must be an object')
        required = ('gene_id', 'haplotype', 'assembly', 'chrom', 'position', 'ref', 'allele')
        if any(not str(row.get(key, '')) for key in required):
            raise ValueError(f'Hap definition requires {required}')
        assembly_claim(row['assembly'], assembly, 'Hap definition')
        gene = by_id.get(row['gene_id'])
        if not gene:
            raise ValueError(f'Unknown Hap gene: {row["gene_id"]}')
        row['position'] = int(row['position'])
        row['ref'], row['allele'] = row['ref'].upper(), row['allele'].upper()
        if any(not re.fullmatch('[ACGT]+', row[key]) for key in ('ref', 'allele')):
            raise ValueError('Hap REF/allele must be explicit forward-reference ACGT sequences')
        if row['ref'] != row['allele'] and classify_allele(row['ref'], row['allele']) not in ('SNP', 'InDel'):
            raise ValueError('Hap definition requires a literal SNP/short InDel (1-49 bp anchored delta)')
        target = gene['target']
        if row['chrom'] != target['chrom'] or not target['start_1based'] <= row['position'] <= row['position'] + len(row['ref']) - 1 <= target['end_1based']:
            raise ValueError('Hap locus lies outside its gene target')
        key = row['gene_id'], row['haplotype'], row['chrom'], row['position']
        if key in seen:
            raise ValueError('Duplicate/conflicting locus within a Hap definition')
        seen.add(key)
        group = row['gene_id'], row['haplotype']
        labels = tuple(row.get(key, '') for key in ('trait', 'function', 'direction'))
        if group in metadata and metadata[group] != labels:
            raise ValueError('Conflicting trait/function/direction within a Hap definition')
        metadata[group] = labels
    return rows


def parse_record(line, args):
    """Keep original ALT indices and separate literal PAV QC from short-Hap scope.

    PAV state is fragment present=1/absent=0, unknown='.'; only a passing
    homozygous REF or the event's original ALT index can resolve that state.
    """
    fields = line.rstrip().split('\t')
    if len(fields) != 10:
        raise ValueError('Caller output must contain exactly one selected sample')
    chrom, pos, _, ref, alt, qual, source_filter = fields[:7]
    fmt = dict(zip(fields[8].split(':'), fields[9].split(':')))
    def number(value):
        return None if value in (None, '.', '') else float(value)
    gt, dp, gq = fmt.get('GT', '.'), number(fmt.get('DP')), number(fmt.get('GQ'))
    alleles = [ref] + ([] if alt == '.' else alt.split(','))
    indices = re.split('[/|]', gt)
    valid_alts = len(set(alleles)) == len(alleles)
    events = []
    if valid_alts:
        for index, alternate in enumerate(alleles[1:], 1):
            kind = classify_allele(ref, alternate)
            if kind:
                events.append({'alt_index': index, 'alt': alternate, 'variant_type': kind,
                               'length_change': len(alternate) - len(ref)})
    reasons = []
    called = len(indices) == 2 and all(value.isdigit() and int(value) < len(alleles) for value in indices)
    if not called:
        reasons.append('missing_or_non_diploid_gt')
    genotype_indices = [int(value) for value in indices] if called else None
    selected = [alleles[index] for index in genotype_indices] if called else []
    if not valid_alts or any(index and classify_allele(ref, alleles[index]) is None for index in (genotype_indices or [])):
        reasons.append('unsupported_allele')
    if any(not re.fullmatch('[ACGT]+', value) for value in [ref] + selected):
        reasons.append('unresolved_allele')
    if dp is None or not args.min_dp <= dp <= args.max_dp:
        reasons.append('depth')
    ref_call = called and set(indices) == {'0'}
    if gq is None and ref_call:
        pls = fmt.get('PL', '').split(',')
        if len(pls) >= 2 and all(value.isdigit() for value in pls):
            gq = min(int(value) for value in pls[1:]) - int(pls[0])
            fmt['GQ_source'] = 'reference_PL_margin'
    if gq is None or gq < args.min_gq:
        reasons.append('genotype_quality')
    if source_filter not in ('.', 'PASS'):
        reasons.append('source_filter')
    if called and not ref_call and (number(qual) is None or float(qual) < args.min_qual):
        reasons.append('variant_quality')
    ad = fmt.get('AD', '').split(',')
    if called and len(ad) >= len(alleles) and all(value.isdigit() for value in ad) and sum(map(int, ad)):
        total = sum(map(int, ad))
        unique = set(map(int, indices))
        if len(unique) == 1:
            if int(ad[int(indices[0])]) / total < .8:
                reasons.append('allele_balance')
        elif any(not .2 <= int(ad[value]) / total <= .8 for value in unique):
            reasons.append('allele_balance')
    else:
        reasons.append('missing_or_invalid_ad')
    for event in events:
        if event['variant_type'] == 'PAV':
            insertion = event['length_change'] > 0
            state = '.'
            if not reasons and genotype_indices[0] == genotype_indices[1] and genotype_indices[0] in (0, event['alt_index']):
                alternate = genotype_indices[0] == event['alt_index']
                state = '1' if (alternate if insertion else not alternate) else '0'
            event.update(kind='INS' if insertion else 'DEL', state=state,
                         qc={'pass': not reasons, 'reasons': list(reasons)},
                         evidence='BAM_literal_alignment_candidate; not target-event laboratory validation')
    if any(classify_allele(ref, allele) == 'PAV' for allele in selected if allele != ref):
        reasons.append('outside_short_variant_scope')
    return {'chrom': chrom, 'position': int(pos), 'ref': ref, 'alt': alt,
            'gt': gt, 'dp': int(dp) if dp is not None else None, 'gq': gq,
            'qual': number(qual), 'filter': source_filter, 'format': fmt,
            'qc': {'pass': not reasons, 'reasons': reasons},
            'alleles': selected, 'genotype_indices': genotype_indices,
            'allele_events': events, 'is_reference': ref_call}


def classify_haplotype(definition, records):
    observations = []
    for row in definition:
        position = row['position']
        candidates = [record for record in records if record['position'] == position]
        # A deletion spanning this locus prevents using its apparent SNP REF call.
        overlapping = [record for record in records if record['position'] < position < record['position'] + len(record['ref']) and not record['is_reference']]
        exact = [record for record in candidates if record['ref'] == row['ref']]
        record = exact[0] if len(exact) == 1 else None
        if not record or overlapping or not record['qc']['pass']:
            observations.append({'position': position, 'status': 'unknown'})
            continue
        alleles = record['alleles']
        if row['allele'] in alleles:
            status = 'match'
        elif all(allele == row['ref'] for allele in alleles):
            status = 'reference'
        else:
            status = 'other'
        observations.append({'position': position, 'status': status, 'gt': record['gt'],
                             'alleles': alleles, 'heterozygous': len(set(alleles)) > 1})
    statuses = [value['status'] for value in observations]
    if 'unknown' in statuses:
        status, reason = 'unknown', 'missing_or_failed_qc_locus'
    elif all(value == 'match' for value in statuses):
        heterozygotes = sum(value.get('heterozygous', False) for value in observations)
        status = 'unknown' if heterozygotes > 1 else 'carrier'
        reason = 'multi_locus_phase_unresolved' if heterozygotes > 1 else 'all_defining_alleles_observed'
    elif all(all(allele == row['ref'] for allele in value.get('alleles', [])) for row, value in zip(definition, observations)):
        status, reason = 'reference', 'explicit_reference_at_all_defining_loci'
    else:
        status, reason = 'other', 'observed_genotype_does_not_match_definition'
    first = definition[0]
    return {'haplotype': first['haplotype'], 'trait': first.get('trait', ''),
            'function': first.get('function', ''), 'direction': first.get('direction', ''),
            'status': status, 'reason': reason, 'loci': observations,
            'definition': definition}


def summarize_gene(gene, records, definitions):
    target = gene['target']
    records = [record for record in records if record['chrom'] == target['chrom'] and
               record['position'] <= target['end_1based'] and
               record['position'] + len(record['ref']) - 1 >= target['start_1based']]
    in_target = lambda record: target['start_1based'] <= record['position'] <= target['end_1based']
    passing = {record['position'] for record in records if in_target(record) and record['qc']['pass']}
    represented = {record['position'] for record in records if in_target(record)}
    deletions = [(record['position'] + 1, record['position'] + len(record['ref']) - 1)
                 for record in records if not record['is_reference'] and len(record['ref']) > 1]
    reference = sorted({record['position'] for record in records if in_target(record) and record['qc']['pass'] and record['is_reference'] and len(record['ref']) == 1
                        and not any(start <= record['position'] <= end for start, end in deletions)})
    blocks = []
    for pos in reference:
        if blocks and blocks[-1]['end_1based'] == pos - 1:
            blocks[-1]['end_1based'] = pos
        else:
            blocks.append({'start_1based': pos, 'end_1based': pos, 'gt': '0/0'})
    groups = {}
    for row in definitions:
        if row['gene_id'] == gene['gene_id']:
            groups.setdefault(row['haplotype'], []).append(row)
    size = target['end_1based'] - target['start_1based'] + 1
    return {**gene, 'variants': [record for record in records if any(re.fullmatch('[ACGT]+', allele) for allele in record['alt'].split(','))],
            'haplotypes': [classify_haplotype(rows, records) for rows in groups.values()],
            'reference_blocks': blocks,
            'call_summary': {'target_bases': size, 'represented_positions': len(represented),
                             'qc_pass_positions': len(passing), 'explicit_reference_positions': len(reference),
                             'unrepresented_positions': size - len(represented),
                             'failed_qc_positions': len(represented - passing)},
            'haplotype_definition_status': 'provided' if groups else 'undefined',
            'evidence': 'BAM_sequence_call; not a target-event laboratory validation'}


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for chunk in iter(lambda: handle.read(8 * 1024 * 1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def run(args):
    """Write a validated target-calls package atomically; raise ValueError on bad input."""
    if not args.assembly.strip() or not args.core_set.strip():
        raise ValueError('Assembly/core-set names must be nonempty')
    if not 1 <= args.min_dp <= args.max_dp or any(not math.isfinite(value) or value < 0 for value in (args.min_gq, args.min_qual)) or args.timeout < 1:
        raise ValueError('Invalid QC threshold or timeout')
    for key in ('samtools', 'bcftools'):
        value = shutil.which(getattr(args, key))
        if not value:
            raise ValueError(f'Executable not found: {getattr(args, key)}')
        setattr(args, key, value)
    paths = {key: Path(getattr(args, key)).expanduser().resolve() for key in
             ('bam', 'reference', 'genes', 'gff', 'intervals', 'haplotypes') if getattr(args, key, None)}
    output = Path(args.output).expanduser().resolve()
    if output in paths.values():
        raise ValueError('Output must differ from all inputs')
    for path in paths.values():
        if not path.is_file():
            raise ValueError(f'Missing input: {path}')
        if getattr(path.stat(), 'st_flags', 0) & 0x40000000:
            raise ValueError(f'Cloud placeholder is not a resident input: {path}')
    input_stats = {path: (path.stat().st_dev, path.stat().st_ino, path.stat().st_size, path.stat().st_mtime_ns) for path in paths.values()}
    fai = Path(str(paths['reference']) + '.fai')
    if not fai.is_file():
        raise ValueError('Reference requires an existing .fai index; run samtools faidx first')
    lengths = {}
    for line in fai.read_text().splitlines():
        values = line.split('\t')
        if len(values) < 5 or values[0] in lengths or int(values[1]) < 1:
            raise ValueError('Invalid FASTA index')
        lengths[values[0]] = int(values[1])
    bam = paths['bam']
    indexes = [path for path in (Path(str(bam) + '.bai'), bam.with_suffix('.bai'), Path(str(bam) + '.csi')) if path.is_file()]
    if not indexes:
        raise ValueError('BAM requires an existing BAI/CSI index')
    if output in {fai, *indexes}:
        raise ValueError('Output must differ from all input indexes')
    checked([args.samtools, 'quickcheck', '-v', str(bam)], args.timeout)
    header = checked([args.samtools, 'view', '-H', str(bam)], args.timeout)
    entries = {}
    for line in header.splitlines():
        fields = line.split('\t')
        entries.setdefault(fields[0], []).append(dict(value.split(':', 1) for value in fields[1:] if ':' in value))
    if not entries.get('@HD') or entries['@HD'][0].get('SO') != 'coordinate':
        raise ValueError('BAM must declare coordinate sort order')
    sq = entries.get('@SQ', [])
    if not sq or len({row.get('SN') for row in sq}) != len(sq):
        raise ValueError('Missing/duplicate BAM sequence dictionary')
    for row in sq:
        if row.get('SN') not in lengths or int(row.get('LN', 0)) != lengths[row['SN']]:
            raise ValueError(f'BAM/FASTA exact contig or length mismatch: {row.get("SN")}')
        assembly_claim(row.get('AS'), args.assembly, 'BAM @SQ AS')
    md5_checked = False
    if any(row.get('M5') for row in sq):
        reference_dict = checked([args.samtools, 'dict', str(paths['reference'])], args.timeout)
        reference_md5 = {}
        for line in reference_dict.splitlines():
            if line.startswith('@SQ\t'):
                fields = dict(value.split(':', 1) for value in line.split('\t')[1:] if ':' in value)
                reference_md5[fields['SN']] = fields['M5']
        for row in sq:
            if row.get('M5') and row['M5'].lower() != reference_md5.get(row['SN'], '').lower():
                raise ValueError(f'BAM/FASTA sequence MD5 mismatch: {row["SN"]}')
        md5_checked = True
    rgs = entries.get('@RG', [])
    if any(not row.get('SM') for row in rgs):
        raise ValueError('Every BAM read group must declare SM')
    samples = sorted({row['SM'] for row in rgs})
    if not args.sample_id:
        if len(samples) != 1:
            raise ValueError('Explicit --sample-id required for ambiguous or absent BAM sample identity')
        args.sample_id = samples[0]
    if samples and args.sample_id not in samples:
        raise ValueError('--sample-id does not match a BAM SM name')
    genes = load_genes(paths['genes'], lengths, args.assembly, paths.get('gff'), paths.get('intervals'))
    bam_contigs = {row['SN'] for row in sq}
    if any(gene['chrom'] not in bam_contigs for gene in genes):
        raise ValueError('A target contig is absent from BAM sequence dictionary')
    definitions = load_definitions(paths.get('haplotypes'), genes, args.assembly)
    commands = []
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='riceflux_bam_') as temporary:
        temp = Path(temporary)
        bed = temp / 'targets.bed'
        ranges = sorted({(gene['target']['chrom'], gene['target']['start_1based'] - 1, gene['target']['end_1based']) for gene in genes})
        merged = []
        for chrom, start, end in ranges:
            if merged and merged[-1][0] == chrom and start <= merged[-1][2]:
                merged[-1] = (chrom, merged[-1][1], max(end, merged[-1][2]))
            else:
                merged.append((chrom, start, end))
        bed.write_text(''.join(f'{chrom}\t{start}\t{end}\n' for chrom, start, end in merged))
        for row in definitions:
            region = f'{row["chrom"]}:{row["position"]}-{row["position"] + len(row["ref"]) - 1}'
            sequence = ''.join(checked([args.samtools, 'faidx', str(paths['reference']), region], args.timeout).splitlines()[1:]).upper()
            if sequence != row['ref']:
                raise ValueError(f'Hap definition REF does not match FASTA at {region}')
        pileup, raw, normalized = temp / 'pileup.bcf', temp / 'raw.bcf', temp / 'normalized.vcf'
        commands.append([args.bcftools, 'mpileup', '--seed', '260929', '-f', str(paths['reference']),
                         '-R', str(bed), '-q', '20', '-Q', '20', '-d', '1000',
                         '-a', 'FORMAT/DP,FORMAT/AD', '-Ob', '-o', str(pileup)] +
                        (['-s', args.sample_id] if samples else ['--ignore-RG']) + [str(bam)])
        commands.append([args.bcftools, 'call', '-m', '-A', '-*', '--ploidy', '2', '-a', 'FORMAT/GQ', '-Ob', '-o', str(raw), str(pileup)])
        commands.append([args.bcftools, 'norm', '-f', str(paths['reference']), '-c', 'e', '-Ov', '-o', str(normalized), str(raw)])
        for command in commands:
            checked(command, args.timeout)
        records = []
        selected_sample = None
        with normalized.open() as handle:
            for line in handle:
                if line.startswith('#CHROM\t'):
                    columns = line.rstrip().split('\t')
                    if len(columns) != 10 or (samples and columns[9] != args.sample_id):
                        raise ValueError('Caller selected sample does not match requested BAM SM identity')
                    selected_sample = columns[9]
                elif not line.startswith('#'):
                    records.append(parse_record(line, args))
        if selected_sample is None:
            raise ValueError('Caller produced no valid sample header')
        result = {'schema': 'riceflux.target-calls.v1', 'species': 'Oryza sativa',
                  'assembly': args.assembly, 'core_set': args.core_set, 'sample_id': args.sample_id,
                  'genes': [summarize_gene(gene, records, definitions) for gene in genes],
                  'provenance': {'inputs': {key: {'path': str(path), 'sha256': sha256(path)} for key, path in paths.items()},
                                 'reference_index_sha256': sha256(fai), 'bam_header_sha256': hashlib.sha256(header.encode()).hexdigest(),
                                 'bam_indexes': [{'path': str(path), 'sha256': sha256(path)} for path in indexes],
                                 'tools': {key: checked([getattr(args, key), '--version'], args.timeout).splitlines()[0] for key in ('samtools', 'bcftools')},
                                 'commands': commands, 'sample_identity': 'BAM_SM' if samples else 'user_named_all_reads_without_RG',
                                 'bam_reference_md5_checked': md5_checked,
                                 'species_evidence': 'rice-only workflow; user-supplied rice reference, species not independently authenticated',
                                 'assembly_evidence': 'user_confirmed_identifier; exact contig names and lengths checked; not independent assembly identity verification',
                                 'qc_thresholds': {key: getattr(args, key) for key in ('min_dp', 'max_dp', 'min_gq', 'min_qual')},
                                 'limitations': ['SNP and anchored 1-49 bp InDel calls support short-Hap inference; literal >=50 bp events are fragment PAV candidates only',
                                                 'BAM caller uses candidate short-read literal alignments; no genomewide SV detection or PAV inference from uncovered positions',
                                                 'No multi-locus phase inference; multiple heterozygous defining loci remain unknown',
                                                 'Uncovered positions are unknown; explicit passing 0/0 is required for reference',
                                                 'Functional/trait labels are supplied definitions, not confirmed effects in this material']}}
        for path, before in input_stats.items():
            stat = path.stat()
            if before != (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns):
                raise ValueError(f'Input changed during intake: {path}')
    descriptor, temporary_output = tempfile.mkstemp(prefix='.' + output.name + '.', suffix='.tmp', dir=output.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as handle:
            json.dump(result, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_output, output)
    finally:
        if os.path.exists(temporary_output):
            os.unlink(temporary_output)
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    add_arguments(parser)
    try:
        sys.exit(run(parser.parse_args()))
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        parser.exit(2, f'bam intake: {error}\n')
