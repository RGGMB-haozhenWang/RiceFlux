"""Unit checks and real executable tests using synthetic rice-shaped inputs only."""
import argparse
import json
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

import bam_intake as bam


def args_for(**values):
    return argparse.Namespace(min_dp=5, max_dp=100, min_gq=20, min_qual=30, **values)


def record(position=10, ref='A', alt='G', gt='1/1', dp=20, gq=60, ad='0,20'):
    return bam.parse_record(f'chr1\t{position}\t.\t{ref}\t{alt}\t100\tPASS\t.\tGT:DP:GQ:AD\t{gt}:{dp}:{gq}:{ad}', args_for())


class UnitTests(unittest.TestCase):
    def test_reference_quality_and_missing(self):
        ref = bam.parse_record('chr1\t10\t.\tA\t.\t.\t.\t.\tGT:DP:AD:PL\t0/0:20:20:0,60,120', args_for())
        self.assertTrue(ref['qc']['pass'])
        self.assertEqual(ref['gq'], 60)
        self.assertEqual(ref['format']['GQ_source'], 'reference_PL_margin')
        self.assertFalse(record(gt='./.')['qc']['pass'])
        self.assertFalse(record(dp=3)['qc']['pass'])
        self.assertFalse(record(ad='19,1')['qc']['pass'])

    def test_multi_allelic_indices_preserved(self):
        value = record(alt='G,T', gt='2|2', ad='0,0,20')
        self.assertEqual(value['alt'], 'G,T')
        self.assertEqual(value['gt'], '2|2')
        self.assertEqual(value['alleles'], ['T', 'T'])
        self.assertTrue(value['qc']['pass'])

    def test_hap_states_and_phase(self):
        rows = [{'gene_id': 'g', 'haplotype': 'HapA', 'position': 10, 'ref': 'A', 'allele': 'G'},
                {'gene_id': 'g', 'haplotype': 'HapA', 'position': 20, 'ref': 'C', 'allele': 'T'}]
        matching = [record(), record(20, 'C', 'T')]
        self.assertEqual(bam.classify_haplotype(rows, matching)['status'], 'carrier')
        self.assertEqual(bam.classify_haplotype(rows, matching[:1])['status'], 'unknown')
        hetero = [record(gt='0/1', ad='10,10'), record(20, 'C', 'T', gt='0/1', ad='10,10')]
        self.assertEqual(bam.classify_haplotype(rows, hetero)['reason'], 'multi_locus_phase_unresolved')
        refs = [record(gt='0/0', ad='20,0'), record(20, 'C', 'T', gt='0/0', ad='20,0')]
        self.assertEqual(bam.classify_haplotype(rows, refs)['status'], 'reference')
        other = [record(alt='T'), record(20, 'C', 'T')]
        self.assertEqual(bam.classify_haplotype(rows, other)['status'], 'other')

    def test_strand_targets_gff_and_override(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            genes, gff, overrides = root/'genes.tsv', root/'genes.gff3', root/'intervals.tsv'
            genes.write_text('gene_id\tchrom\tstart_1based\tend_1based\tstrand\nplus\tchr1\t3000\t3100\t+\nminus\tchr1\t4000\t4100\t-\nresolved\t\t\t\t\n')
            gff.write_text('##gff-version 3\n##genome-build rice_test\nchr1\ttest\tgene\t6000\t6100\t.\t-\t.\tID=gene:resolved\n')
            loaded = bam.load_genes(genes, {'chr1': 10000}, 'rice_test', gff)
            self.assertEqual(loaded[0]['target']['start_1based'], 1000)
            self.assertEqual(loaded[1]['target']['end_1based'], 6100)
            self.assertEqual(loaded[2]['strand'], '-')
            overrides.write_text('gene_id\tchrom\tstart_1based\tend_1based\nplus\tchr1\t2990\t3200\n')
            self.assertEqual(bam.load_genes(genes, {'chr1': 10000}, 'rice_test', gff, overrides)[0]['target']['source'], 'explicit_override')
            gff.write_text(gff.read_text().replace('rice_test', 'wrong_assembly'))
            with self.assertRaisesRegex(ValueError, 'Assembly mismatch'):
                bam.load_genes(genes, {'chr1': 10000}, 'rice_test', gff)

    def test_definition_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'haps.json'
            genes = [{'gene_id': 'g', 'target': {'chrom': 'chr1', 'start_1based': 1, 'end_1based': 100}}]
            row = {'gene_id': 'g', 'haplotype': 'Hap1', 'assembly': 'test', 'chrom': 'chr1',
                   'position': 10, 'ref': 'A', 'allele': 'G', 'qualifier': 'association only'}
            path.write_text(json.dumps({'definitions': [row]}))
            self.assertEqual(bam.load_definitions(path, genes, 'test')[0]['qualifier'], 'association only')
            path.write_text(json.dumps([row, row]))
            with self.assertRaisesRegex(ValueError, 'Duplicate'):
                bam.load_definitions(path, genes, 'test')


@unittest.skipUnless(shutil.which('samtools') and shutil.which('bcftools'), 'samtools/bcftools not installed')
class ExecutableTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='riceflux_bam_test_')
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        rng = random.Random(42)
        self.sequence = ''.join(rng.choice('ACGT') for _ in range(800))
        self.ref = self.root/'reference.fa'
        self.ref.write_text('>chr1\n' + self.sequence + '\n')
        self.exec('samtools', 'faidx', str(self.ref))
        self.genes = self.root/'genes.tsv'
        self.genes.write_text('gene_id\tname\tassembly\tchrom\tstart_1based\tend_1based\tstrand\ng1\tSynthetic gene\trice_test\tchr1\t100\t550\t+\n')
        self.bam = self.root/'reads.bam'
        sam = self.root/'reads.sam'
        lines = ['@HD\tVN:1.6\tSO:coordinate', '@SQ\tSN:chr1\tLN:800\tAS:rice_test', '@RG\tID:rg1\tSM:synthetic']
        alt = next(base for base in 'ACGT' if base != self.sequence[149])
        self.alt = alt
        for i in range(24):
            sequence = self.sequence[99:249]
            sequence = sequence[:50] + alt + sequence[51:]
            lines.append(f'snp{i}\t0\tchr1\t100\t60\t150M\t*\t0\t0\t{sequence}\t' + 'I'*150 + '\tRG:Z:rg1')
        for i in range(24):
            # Two-base insertion after reference position 350; includes ample flanks.
            sequence = self.sequence[299:350] + 'TG' + self.sequence[350:449]
            lines.append(f'ins{i}\t0\tchr1\t300\t60\t51M2I99M\t*\t0\t0\t{sequence}\t' + 'I'*152 + '\tRG:Z:rg1')
        sam.write_text('\n'.join(lines) + '\n')
        self.exec('samtools', 'view', '-b', '-o', str(self.bam), str(sam))
        self.exec('samtools', 'index', str(self.bam))

    def exec(self, *command):
        result = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def arguments(self, *extra):
        parser = argparse.ArgumentParser()
        bam.add_arguments(parser)
        return parser.parse_args(['--bam', str(self.bam), '--reference', str(self.ref), '--assembly', 'rice_test',
                                  '--genes', str(self.genes), '--output', str(self.root/'calls.json'), *extra])

    def test_real_call_snp_indel_reference_and_unknown(self):
        definitions = self.root/'haps.tsv'
        definitions.write_text('gene_id\thaplotype\tassembly\tchrom\tposition\tref\tallele\ttrait\tfunction\tdirection\tqualifier\n' +
                              f'g1\tHapSNP\trice_test\tchr1\t150\t{self.sequence[149]}\t{self.alt}\tgrain\tsynthetic\tunknown\tunit test only\n' +
                              f'g1\tHapUncovered\trice_test\tchr1\t500\t{self.sequence[499]}\tA\t\t\t\t\n')
        self.assertEqual(bam.run(self.arguments('--haplotypes', str(definitions))), 0)
        package = json.loads((self.root/'calls.json').read_text())
        self.assertEqual(package['schema'], 'riceflux.target-calls.v1')
        self.assertEqual(package['sample_id'], 'synthetic')
        gene = package['genes'][0]
        snp = next(value for value in gene['variants'] if value['position'] == 150 and value['alt'] == self.alt)
        self.assertEqual(snp['gt'], '1/1')
        self.assertTrue(snp['qc']['pass'])
        self.assertTrue(any(any(len(allele) != len(value['ref']) for allele in value['alt'].split(',')) and value['qc']['pass'] for value in gene['variants']))
        self.assertGreater(gene['call_summary']['explicit_reference_positions'], 0)
        self.assertGreater(gene['call_summary']['unrepresented_positions'], 0)
        self.assertEqual(gene['haplotypes'][0]['status'], 'carrier')
        self.assertEqual(gene['haplotypes'][1]['status'], 'unknown')
        self.assertEqual(gene['haplotypes'][0]['definition'][0]['qualifier'], 'unit test only')

    def test_wrong_sample_assembly_and_ref_rejected_atomically(self):
        output = self.root/'calls.json'
        output.write_text('previous valid output')
        with self.assertRaisesRegex(ValueError, 'does not match'):
            bam.run(self.arguments('--sample-id', 'wrong'))
        self.assertEqual(output.read_text(), 'previous valid output')
        args = self.arguments()
        args.assembly = 'wrong'
        with self.assertRaisesRegex(ValueError, 'Assembly mismatch'):
            bam.run(args)
        definitions = self.root/'haps.json'
        definitions.write_text(json.dumps([{'gene_id': 'g1', 'haplotype': 'bad', 'assembly': 'rice_test',
                                           'chrom': 'chr1', 'position': 150, 'ref': self.alt, 'allele': self.sequence[149]}]))
        with self.assertRaisesRegex(ValueError, 'REF does not match'):
            bam.run(self.arguments('--haplotypes', str(definitions)))
        self.assertEqual(output.read_text(), 'previous valid output')

    def test_multisample_requires_name_and_selects_read_group(self):
        header = self.exec('samtools', 'view', '-H', str(self.bam))
        header = header.replace('@RG\tID:rg1\tSM:synthetic', '@RG\tID:rg1\tSM:synthetic\n@RG\tID:rg2\tSM:second')
        header_path = self.root/'header.sam'
        header_path.write_text(header)
        replaced = self.root/'multi.bam'
        with replaced.open('wb') as handle:
            subprocess.run(['samtools', 'reheader', str(header_path), str(self.bam)], stdout=handle, check=True)
        self.bam = replaced
        self.exec('samtools', 'index', str(self.bam))
        with self.assertRaisesRegex(ValueError, 'Explicit --sample-id'):
            bam.run(self.arguments())
        bam.run(self.arguments('--sample-id', 'synthetic'))
        self.assertEqual(json.loads((self.root/'calls.json').read_text())['sample_id'], 'synthetic')

    def test_reference_md5_claim_rejected(self):
        header = self.exec('samtools', 'view', '-H', str(self.bam))
        header = header.replace('LN:800', 'LN:800\tM5:' + '0'*32)
        header_path = self.root/'header.sam'
        header_path.write_text(header)
        replaced = self.root/'wrong_md5.bam'
        with replaced.open('wb') as handle:
            subprocess.run(['samtools', 'reheader', str(header_path), str(self.bam)], stdout=handle, check=True)
        self.bam = replaced
        self.exec('samtools', 'index', str(self.bam))
        with self.assertRaisesRegex(ValueError, 'sequence MD5 mismatch'):
            bam.run(self.arguments())

    def test_no_read_groups_requires_explicit_sample(self):
        header = self.exec('samtools', 'view', '-H', str(self.bam))
        header = '\n'.join(line for line in header.splitlines() if not line.startswith('@RG')) + '\n'
        header_path = self.root/'header.sam'
        header_path.write_text(header)
        replaced = self.root/'no_rg.bam'
        with replaced.open('wb') as handle:
            subprocess.run(['samtools', 'reheader', str(header_path), str(self.bam)], stdout=handle, check=True)
        self.bam = replaced
        self.exec('samtools', 'index', str(self.bam))
        with self.assertRaisesRegex(ValueError, 'Explicit --sample-id'):
            bam.run(self.arguments())
        bam.run(self.arguments('--sample-id', 'user_named'))
        package = json.loads((self.root/'calls.json').read_text())
        self.assertEqual(package['sample_id'], 'user_named')
        self.assertEqual(package['provenance']['sample_identity'], 'user_named_all_reads_without_RG')


if __name__ == '__main__':
    unittest.main()
