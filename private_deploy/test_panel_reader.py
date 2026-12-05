"""Synthetic portable archives exercise raw-call fidelity and trust boundaries."""
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

try:
    from .panel_reader import PanelReader, REGISTRY_SCHEMA
except ImportError:
    from panel_reader import PanelReader, REGISTRY_SCHEMA


def make_panel(root, panel_id="rice3k", scope="public", schema="RiceFlux tables 1.2", bad_role=None):
    root.mkdir(parents=True, exist_ok=True)
    (root / "panels").mkdir(exist_ok=True)
    tables = {
        "samples": "sample_id\tsource_group\ns1\tgroup A\ns2\tgroup B\ns3\tgroup A\n",
        "variants": "marker_id\tgene_id\tchr\tposition\tref\talt\nm1\tLOC_G1\tChr1\t12\tA\tT\nm2\tLOC_G2\tChr2\t99\tC\tG\n",
        "environments": "environment_id\ttrait_name\tunit\tsite\tyear\tassay\ne1\tYield\tkg\tfield\t2020\tweigh\ne2\tHeading\tdays\tfield\t2020\tscore\n",
        "genotypes": "sample_id\tm2\tm1\ns1\t0/0\t./.\ns2\t1|0\tA/T\ns3\t.\t0/0\n",
        "phenotypes": "sample_id\te2\te1\ns1\t>105\t0\ns2\tNA\t2.5\n",
    }
    manifest = dict(schema=schema, id=panel_id, version="synthetic", assembly="IRGSP-1.0/MSU7",
                    files={r: r + ".tsv.gz" for r in tables},
                    sha256={r: hashlib.sha256(t.encode()).hexdigest() for r, t in tables.items()},
                    counts=dict(samples=3, variants=2, environments=2))
    if bad_role:
        manifest["sha256"][bad_role] = "0" * 64
    path = root / "panels" / (panel_id + ".zip")
    with ZipFile(path, "w") as bundle:
        bundle.writestr("manifest.json", json.dumps(manifest))
        for role, table in tables.items():
            bundle.writestr(manifest["files"][role], gzip.compress(table.encode()))
    entry = dict(id=panel_id, file="panels/" + path.name, sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                 scope=scope, display_name="3K Rice Genomes" if scope == "public" else "Private panel")
    (root / "panels.json").write_text(json.dumps(dict(schema=REGISTRY_SCHEMA, panels=[entry])))
    return entry


class PanelReaderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def test_raw_calls_missing_and_measurement_fidelity(self):
        make_panel(self.root)
        reader = PanelReader(self.root)
        self.assertEqual(reader.panels()[0]["variants"], 2)
        self.assertEqual(reader.gene_ids(), ["LOC_G1", "LOC_G2"])
        result = reader.gene("rice3k", "LOC_G1", limit=3)
        self.assertEqual(result["returned"], 3)
        self.assertEqual(result["matched_samples"], 3)
        self.assertEqual(result["rows"][0]["calls"], {"m1": "./."})
        self.assertEqual(result["rows"][1]["calls"], {"m1": "A/T"})
        self.assertEqual(result["rows"][2]["calls"], {"m1": "0/0"})
        self.assertEqual(result["rows"][0]["measurements"], {"e1": 0.0, "e2": ">105"})
        self.assertIsNone(result["rows"][1]["measurements"]["e2"])
        self.assertEqual(result["rows"][2]["measurements"], {"e1": None, "e2": None})
        self.assertEqual(result["markers"][0]["position"], 12)

    def test_exact_marker_alias_and_filters(self):
        make_panel(self.root)
        reader = PanelReader(self.root)
        result = reader.gene("rice3k", "catalog_alias", marker_ids=["m2", "absent"], sample_id="s2", endpoint_id="e1")
        self.assertEqual(result["rows"][0]["calls"], {"m2": "1|0"})
        self.assertEqual(result["rows"][0]["measurements"], {"e1": 2.5})
        self.assertEqual(result["matched_samples"], 1)
        self.assertEqual(result["unavailable_marker_ids"], ["absent"])
        self.assertEqual(len(result["endpoints"]), 1)
        self.assertEqual(reader.gene("rice3k", "LOC_G1", marker_ids=[])["markers"], [])

    def test_absent_gene_and_optional_private_registry(self):
        self.assertEqual(PanelReader(self.root).panels(), [])
        make_panel(self.root)
        make_panel(self.root / "private", "private1", "private", "RiceFlux tables 1.3")
        reader = PanelReader(self.root)
        self.assertEqual(len(reader.panels()), 2)
        self.assertEqual(reader.gene_ids(scope="private"), ["LOC_G1", "LOC_G2"])
        missing = reader.gene("rice3k", "absent")
        self.assertEqual(missing["status"], "no_registered_sites")
        self.assertEqual(missing["markers"], [])
        self.assertEqual(missing["rows"], [])
        self.assertEqual(missing["total_samples"], 3)

    def test_bad_request_rejected(self):
        make_panel(self.root)
        reader = PanelReader(self.root)
        for kwargs in ({"limit": 201}, {"limit": True}, {"sample_id": "absent"},
                       {"endpoint_id": "absent"}, {"marker_ids": "m1"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                reader.gene("rice3k", "LOC_G1", **kwargs)
        with self.assertRaises(ValueError):
            reader.gene("../panels/arbitrary.zip", "LOC_G1")

    def test_checksums_schema_and_duplicates(self):
        for role in ("samples", "genotypes", "phenotypes"):
            with self.subTest(role=role):
                make_panel(self.root, bad_role=role)
                with self.assertRaisesRegex(ValueError, "checksum"):
                    reader = PanelReader(self.root)
                    reader.gene("rice3k", "LOC_G1")
        make_panel(self.root, schema="RiceFlux tables 2.0")
        with self.assertRaisesRegex(ValueError, "schema"):
            PanelReader(self.root)
        entry = make_panel(self.root)
        (self.root / "panels.json").write_text(json.dumps(dict(schema=REGISTRY_SCHEMA, panels=[entry, entry])))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            PanelReader(self.root)
        entry["sha256"] = "0" * 64
        (self.root / "panels.json").write_text(json.dumps(dict(schema=REGISTRY_SCHEMA, panels=[entry])))
        with self.assertRaisesRegex(ValueError, "checksum"):
            PanelReader(self.root)

    def test_paths_symlinks_and_changed_archive_rejected(self):
        entry = make_panel(self.root)
        config = self.root / "panels.json"
        for filename in ("../escape.zip", "/tmp/escape.zip", "panels/../escape.zip", "panels\\escape.zip"):
            entry["file"] = filename
            config.write_text(json.dumps(dict(schema=REGISTRY_SCHEMA, panels=[entry])))
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                PanelReader(self.root)
        entry = make_panel(self.root)
        reader = PanelReader(self.root)
        path = self.root / entry["file"]
        path.write_bytes(path.read_bytes() + b"changed")
        with self.assertRaisesRegex(ValueError, "changed"):
            reader.gene("rice3k", "LOC_G1")
        make_panel(self.root)
        target = self.root / "actual.zip"
        path.rename(target)
        path.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "symlink"):
            PanelReader(self.root)

    def test_decoded_size_and_time_budgets(self):
        make_panel(self.root)
        reader = PanelReader(self.root)
        with patch(PanelReader.__module__ + ".MAX_MATRIX", 5), self.assertRaisesRegex(ValueError, "size budget"):
            reader.gene("rice3k", "LOC_G1")
        with patch(PanelReader.__module__ + ".QUERY_SECONDS", -1), self.assertRaisesRegex(ValueError, "time budget"):
            reader.gene("rice3k", "LOC_G1")


if __name__ == "__main__":
    unittest.main()
