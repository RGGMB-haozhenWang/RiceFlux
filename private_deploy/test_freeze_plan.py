import copy
import csv
import json
from pathlib import Path
import tempfile
import unittest

from freeze_plan import freeze, pair_key, validate_pair, write_new


def side(state, ref='G', pos=123):
    return {'label': state, 'definition_id': '', 'components': [{'pos': pos, 'ref': ref, 'state': state}]}


def rule():
    return dict(id='existing', gene_id='Os01g0100100', gene_name='TEST', chrom='Chr1',
                trait_id='length', goal='higher', target=side('T'), control=side('G'),
                doi='10.1234/test', basis='test')


class PairTests(unittest.TestCase):
    def test_literal_multibase_and_anchored_indel(self):
        a, b = validate_pair(side('C', 'CA'), side('CA', 'CA'))
        self.assertEqual(a['components'], [{'pos': 123, 'ref': 'CA', 'state': 'C'}])
        self.assertEqual(b['components'][0]['state'], 'CA')
        a, b = validate_pair(side('AT', 'AC'), side('AC', 'AC'))
        self.assertEqual(a['components'][0], {'pos': 124, 'ref': 'C', 'state': 'T'})

    def test_missing_symbolic_and_different_axes_rejected(self):
        for a, b in [(side('N'), side('G')), (side('<DEL>'), side('G')),
                     (side('T'), side('G', pos=124)), (side('T', 'CA'), side('CA', 'CA'))]:
            with self.subTest(a=a), self.assertRaises(ValueError):
                validate_pair(a, b)

    def test_orientation_deduplication(self):
        a = rule()
        b = copy.deepcopy(a)
        b['target'], b['control'] = b['control'], b['target']
        self.assertEqual(pair_key(a), pair_key(b))
        b['trait_id'] = 'heading'
        self.assertNotEqual(pair_key(a), pair_key(b))

    def test_exclusive_atomic_output(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'plan.json'
            write_new(path, 'complete')
            with self.assertRaises(FileExistsError):
                write_new(path, 'replacement')
            self.assertEqual(path.read_text(), 'complete')
            self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ['plan.json'])


class FreezeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.public = self.root / 'public'
        self.public.mkdir()
        self.baseline = self.root / 'baseline.json'
        self.baseline.write_text(json.dumps({'schema': 'RiceFlux panel evidence plan 1.0',
            'plan_id': 'baseline', 'panels': ['rice3k'], 'minimum_per_homozygous_group': 10,
            'alpha': .05, 'units': {'length': ['mm']}, 'comparisons': [rule()]}))
        self.table('prior/prior_events.tsv', ['gene', 'RAP', 'event_id', 'source_label', 'chr',
            'pos_in_source_order', 'reference', 'reported_state', 'sources', 'evidence'], [])
        self.table('prior/broad_qtn_sites.tsv', ['基因', 'RAP', '正链坐标', 'REF', '全群体观察碱基',
            '事件ID', '已发布分类', '功能原文及定位DOI', '事件来源DOI', '基因文献DOI'], [])
        self.table('formats/haplotype-effects.tsv', ['gene_id', 'definition_id', 'label', 'trait_id',
            'marker_state', 'direction', 'doi', 'control_definition_id', 'control_label', 'basis'], [])
        self.table('formats/function-review/effect_direction.txt', ['effect_id', 'rap_id', 'msu_id',
            'comparison_status', 'control_allele', 'event_definition', 'effect_allele', 'trait_id',
            'direction', 'doi', 'design'], [])
        self.table('formats/literature-effect-sizes.tsv', ['gene_id', 'trait_id', 'doi', 'claim_key', 'label', 'comparison'], [])
        self.table('prior/primary_contrasts.tsv', ['gene', 'effect_state', 'control_state', 'trait', 'beta'], [])
        self.table('formats/gene_index.tsv', ['riceflux_gene_id', 'QTG', 'source_gene_id', 'MSU_ID'], [])
        self.table('formats/prior.tsv', ['MSU_ID', 'Trait', 'Hap'], [])
        self.json('formats/literature.json', {'@graph': []})
        self.json('formats/trait-vocabulary.v1.json', {'traits': [
            {'id': 'length', 'en': 'grain length', 'zh': '粒长', 'aliases': []},
            {'id': 'heading', 'en': 'heading date', 'zh': '抽穗期', 'aliases': []}]})

    def table(self, name, fields, rows):
        path = self.public / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('w') as handle:
            writer = csv.DictWriter(handle, fieldnames=fields, delimiter='\t')
            writer.writeheader()
            writer.writerows(rows)

    def json(self, name, value):
        path = self.public / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value))

    def test_deterministic_and_missing_unit_stays_empty(self):
        self.table('prior/primary_contrasts.tsv', ['gene', 'effect_state', 'control_state', 'trait'],
                   [dict(gene='TEST', effect_state='T', control_state='G', trait='Heading date (days)')])
        a, audit = freeze(self.public, self.baseline)
        b, _ = freeze(self.public, self.baseline)
        self.assertEqual(a, b)
        self.assertEqual(len(a['comparisons']), 2)
        self.assertEqual(a['comparisons'][1]['goal'], 'unspecified')
        self.assertEqual(a['units']['heading'], [])
        self.assertEqual(a['panels'], ['rice3k', 'rice6044', 'ricenavi404'])
        self.assertEqual(len({pair_key(r) for r in a['comparisons']}), 2)

    def test_missing_comparator_never_becomes_reference(self):
        self.table('formats/haplotype-effects.tsv', ['gene_id', 'definition_id', 'label', 'trait_id',
            'marker_state', 'direction', 'doi', 'control_definition_id', 'control_label', 'basis'],
            [dict(gene_id='Os01g0100100', definition_id='', label='Hap9', trait_id='length',
                  marker_state='Chr1:123=T', direction='increase', doi='10.1234/test',
                  control_definition_id='', control_label='', basis='association')])
        plan, audit = freeze(self.public, self.baseline)
        self.assertEqual(len(plan['comparisons']), 1)
        self.assertTrue(any(r['reason'] == 'comparator_not_explicit' for r in audit))

    def test_panel_beta_does_not_set_goal_or_change_plan(self):
        fields = ['gene', 'effect_state', 'control_state', 'trait', 'beta']
        row = dict(gene='TEST', effect_state='T', control_state='G', trait='Heading date (days)', beta='99')
        self.table('prior/primary_contrasts.tsv', fields, [row])
        first, _ = freeze(self.public, self.baseline)
        row['beta'] = '-99'
        self.table('prior/primary_contrasts.tsv', fields, [row])
        second, _ = freeze(self.public, self.baseline)
        self.assertEqual(first['comparisons'], second['comparisons'])
        self.assertEqual(first['comparisons'][1]['goal'], 'unspecified')
        self.assertNotEqual(first['source_sha256'], second['source_sha256'])

    def test_reversed_same_pair_is_alias(self):
        self.table('prior/primary_contrasts.tsv', ['gene', 'effect_state', 'control_state', 'trait'],
                   [dict(gene='TEST', effect_state='G', control_state='T', trait='Grain length (mm)')])
        plan, audit = freeze(self.public, self.baseline)
        self.assertEqual(len(plan['comparisons']), 1)
        self.assertTrue(plan['comparisons'][0]['aliases'][0]['reversed'])
        self.assertEqual(plan['comparisons'][0]['goal'], 'higher')


if __name__ == '__main__':
    unittest.main()
