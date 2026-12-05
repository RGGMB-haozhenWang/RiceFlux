#!/usr/bin/env python3
"""Focused admission, identity, coverage and deterministic export regressions."""
from collections import Counter
import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import build_catalog as builder

ROOT = Path(__file__).resolve().parents[1]
PUBLIC = ROOT / 'docs'


class CatalogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.evidence, cls.coverage = builder.build_catalog(PUBLIC)
        cls.rows = cls.evidence['evidence']

    def test_alk_rows_unchanged_and_catalogue_complete(self):
        alk = builder.alk.build_public(PUBLIC)['evidence']
        self.assertEqual([r for r in self.rows if r['gene_id'] == builder.alk.GENE_ID], alk)
        self.assertEqual(len(self.rows), 197)
        self.assertEqual(Counter(r['scope'] for r in self.rows),
                         {'literature_haplotype_effect': 25, 'literature_allele_definition': 172})
        self.assertEqual(len({r['evidence_id'] for r in self.rows}), len(self.rows))

    def test_every_snapshot_gene_and_only_stable_id_crosswalk(self):
        snapshot = builder.v1.document(PUBLIC, 'snapshot/index.json.gz')['genes']
        rows = self.coverage['genes']
        self.assertEqual([r['gene_id'] for r in rows], [r['id'] for r in snapshot])
        self.assertEqual(len(rows), 5000)
        self.assertEqual(sum(r['evidence_count'] for r in rows), len(self.rows))
        self.assertEqual(self.coverage['counts'], {'available': 28, 'definition_missing': 4855, 'not_documented': 117})
        available = {r['gene_name']: r for r in rows if r['status'] == 'available'}
        self.assertEqual(available['ALK']['gene_id'], 'Os06g0229800')
        self.assertEqual(available['ALK']['msu_id'], 'LOC_Os06g12450')
        # GS3 has no verified MSU7 gene model; do not invent an MSU crosswalk.
        self.assertEqual(available['GS3']['msu_id'], '')
        self.assertEqual(available['GS3']['rap_id'], 'Os03g0407400')
        self.assertTrue(any(r['documentation'] == ['gene_bibliography'] and r['status'] == 'definition_missing' for r in rows))

    def test_definition_only_has_no_invented_effect_or_grade(self):
        for row in self.rows:
            self.assertEqual(row['evidence_grade'], 'ungraded')
            self.assertEqual(row['assertion_kind'], 'literature_prior')
            self.assertEqual(row['source_url'], 'https://doi.org/' + row['doi'])
            if row['scope'] == 'literature_allele_definition':
                for field in ('trait_id', 'trait', 'direction', 'finding'):
                    self.assertEqual(row[field], '')
            if row['gene_id'] != builder.alk.GENE_ID:
                query = parse_qs(row['workbench_path'][1:])
                self.assertEqual(query['gene'], [row['snapshot_gene_id']])
                self.assertEqual(query['evidence_id'], [row['evidence_id']])
                self.assertTrue(all(p['source_sha256'] in self.evidence['source_sha256'].values() for p in row['provenance']))

    def test_effects_bind_exact_definition_or_audited_marker_not_generic_notes(self):
        source = builder.v1.table(builder.v1.read(PUBLIC / builder.alk.EFFECTS), ('definition_id', 'marker_state'), builder.alk.EFFECTS)
        for row in self.rows:
            if row['scope'] != 'literature_haplotype_effect' or row['gene_id'] == builder.alk.GENE_ID:
                continue
            provenance = row['effect_provenance']
            matches = [s for s in source if s['definition_id'] == provenance['definition_id']
                       and s['marker_state'] == provenance['marker_state'] and s['doi'] == row['doi']
                       and s['trait_id'] == row['trait_id']]
            self.assertEqual(len(matches), 1)
            self.assertEqual(matches[0]['effect'], row['finding'])
            self.assertTrue(matches[0]['definition_id'] or matches[0]['marker_state'])
        gnp = [r for r in self.rows if r['gene_id'] == 'LOC_Os03g49640']
        self.assertEqual({r['components'][0]['allele'] for r in gnp}, {'G', 'T'})
        self.assertEqual(sum(bool(r['finding']) for r in gnp), 1)

    def test_unresolved_axes_and_partial_states_are_not_silently_published(self):
        unresolved = self.coverage['unresolved']
        self.assertGreater(self.coverage['unresolved_counts']['UNRESOLVED_OR_PROXY_AXIS'], 0)
        self.assertGreater(self.coverage['unresolved_counts']['DEFINITION_INCOMPLETE'], 0)
        held = {r['definition_id'] for r in unresolved if r['reason'] == 'UNRESOLVED_OR_PROXY_AXIS'}
        for row in self.rows:
            self.assertFalse(held.intersection(row.get('definition_aliases', [])))
            for component in row['components']:
                self.assertRegex(component['ref'], '^[ACGT]+$')
                self.assertRegex(component['allele'], '^[ACGT]+$')
                self.assertGreater(component['position'], 0)
        for args in [('Chr1', '1,2', 'A', 'T,G'), ('Chr1', '1,NA', 'A,G', 'T,C'),
                     ('Chr1', '1,2', 'A,G', 'T,NA'), ('Chr1', '1,1', 'A,A', 'T,G')]:
            with self.assertRaises(ValueError):
                builder.components(*args)
        self.assertNotEqual(builder.stable_id('DEF', builder.event_key('g', builder.components('Chr1', '1,2', 'A,G', 'T,C'))),
                            builder.stable_id('DEF', builder.event_key('g', builder.components('Chr1', '2,1', 'G,A', 'C,T'))))

    def test_record_order_does_not_change_ids_or_bytes(self):
        original = builder.v1.table
        def reversed_rows(raw, fields, label):
            rows = original(raw, fields, label)
            return list(reversed(rows)) if label in {'event evidence', 'V4 events', builder.alk.EFFECTS} else rows
        with patch.object(builder.v1, 'table', reversed_rows):
            evidence, coverage = builder.build_catalog(PUBLIC)
        self.assertEqual(evidence, self.evidence)
        self.assertEqual(coverage, self.coverage)

    def test_conflicting_effects_and_changed_frozen_sources_fail_closed(self):
        original_table = builder.v1.table
        def conflict(raw, fields, label):
            rows = original_table(raw, fields, label)
            if label == builder.alk.EFFECTS:
                altered = dict(next(r for r in rows if r['definition_id'] == 'ea3657836f30abf9c'))
                altered['effect'] = 'Conflicting phenotype statement'
                rows.append(altered)
            return rows
        with patch.object(builder.v1, 'table', conflict):
            with self.assertRaisesRegex(ValueError, 'CONFLICTING_EFFECT_ASSERTION'):
                builder.build_catalog(PUBLIC)
        original_read = builder.v1.read
        def changed_source(path):
            raw = original_read(path)
            return raw + b' ' if path == PUBLIC / 'formats/literature.json' else raw
        with patch.object(builder.v1, 'read', changed_source):
            with self.assertRaisesRegex(ValueError, 'SOURCE_HASH'):
                builder.build_catalog(PUBLIC)

    def test_snapshot_axis_rejected_and_outputs_deterministic(self):
        original = builder.v1.document
        def wrong_axis(root, path):
            result = original(root, path)
            if path == 'snapshot/index.json.gz':
                result['genes'].pop()
            return result
        with patch.object(builder.v1, 'document', wrong_axis):
            with self.assertRaisesRegex(ValueError, 'SNAPSHOT_5000_AXIS'):
                builder.build_catalog(PUBLIC)
        expected = builder.v1.json_bytes(self.coverage)
        compressed = gzip.compress(expected, mtime=0)
        self.assertEqual(compressed, gzip.compress(expected, mtime=0))
        self.assertEqual(builder.v1.read(PUBLIC / 'formats/ontology/v2/evidence.json'), builder.v1.json_bytes(self.evidence))
        self.assertEqual(builder.v1.read(PUBLIC / 'formats/ontology/v2/coverage.json.gz'), compressed)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'test.json'
            builder.write_or_check(output, b'correct', False)
            builder.write_or_check(output, b'correct', True)
            with self.assertRaisesRegex(ValueError, 'CATALOG_OUTPUT_MISMATCH'):
                builder.write_or_check(output, b'changed', True)
            self.assertEqual(output.read_bytes(), b'correct')


if __name__ == '__main__':
    unittest.main()
