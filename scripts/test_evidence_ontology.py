"""Regression tests for V1 releases and literature traceability."""
import csv
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest

import evidence_ontology as ontology


ROOT = Path(__file__).resolve().parents[1]


class EvidenceOntologyTests(unittest.TestCase):
    def test_released_and_source_trees_validate(self):
        for folder in ("docs", "public"):
            with self.subTest(folder=folder):
                root = ROOT / folder
                packages, nodes, count = ontology.load_bundle(root, root / ontology.REL)
                self.assertEqual(count, 5298)
                self.assertEqual(len(nodes), 6665)
                self.assertEqual(set(packages), {"rice6044", "ricenavi404"})

    def test_invalid_archive_cannot_fall_back(self):
        root = ROOT / "docs"
        with TemporaryDirectory() as temporary:
            bundle = Path(temporary) / "v1"
            shutil.copytree(root / ontology.REL, bundle)
            archived = bundle / "sources" / ontology.EXCHANGE
            archived.write_text("{}", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "SOURCE_HASH formats/exchange.json"):
                ontology.load_bundle(root, bundle)

    def test_legacy_bundle_can_use_original_source_paths(self):
        published = ROOT / "docs"
        original_bundle = published / ontology.REL
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            for name in ("datasets", "prior"):
                (root / name).symlink_to(published / name, target_is_directory=True)
            formats = root / "formats"
            formats.mkdir()
            for path in (published / "formats").iterdir():
                target = original_bundle / "sources/formats" / path.name
                (formats / path.name).symlink_to(target if target.is_file() else path)
            bundle = root / "legacy"
            shutil.copytree(original_bundle, bundle, ignore=shutil.ignore_patterns("sources"))
            _, nodes, _ = ontology.load_bundle(root, bundle)
            self.assertEqual(len(nodes), 6665)

    def test_alk_tsv_row_resolves_to_query_definition(self):
        root = ROOT / "docs"
        bundle = root / ontology.REL
        packages, nodes, _ = ontology.load_bundle(root, bundle)
        result = ontology.query_alk(packages, nodes, "rice6044", "2026-11-20.1", "all")
        legacy = "rf:alk_three_site_1"
        with (root / "formats/haplotype-effects.tsv").open(encoding="utf-8", newline="") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        claim, = [row for row in rows if row["definition_id"] == legacy]
        aliases = ontology.table(ontology.read(bundle / "legacy_ids.tsv.gz"),
                                 ("source_file", "legacy_iri", "canonical_iri", "relation"),
                                 "legacy IDs")
        link, = [row for row in aliases if row["source_file"] == ontology.SUPPLEMENT
                 and row["legacy_iri"] == ontology.old_id(legacy)]
        node = nodes[link["canonical_iri"]]
        self.assertIn(node["@id"], result["definition_iris"])
        self.assertEqual(claim["gene_id"], "Os06g0229800")
        gene = nodes[node["gene"]["@id"]]
        self.assertEqual(gene["locusIdentifier"], "LOC_Os06g12450")
        self.assertEqual(claim["label"], node["label"])
        self.assertEqual(claim["doi"], result["doi"])
        self.assertEqual(node["supportedBy"], [{"@id": "https://doi.org/" + claim["doi"]}])
        components = [nodes[ref["@id"]] for ref in node["orderedComponents"]["@list"]]
        self.assertEqual("".join(part["reportedState"] for part in components), "AGC")
        self.assertEqual(tuple((part["chr"], part["position"], part["ref"]) for part in result["components"]),
                         ontology.ALK_SITES)


if __name__ == "__main__":
    unittest.main()
