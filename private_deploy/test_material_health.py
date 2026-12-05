import json
from pathlib import Path
import tempfile
import unittest

from material_health import MaterialHealth, validate
from server import make_wsgi


class MaterialHealthTests(unittest.TestCase):
    def test_scoped_evidence_preserves_legacy_call_provenance(self):
        gene = {"gene_id": "G1", "variants": [], "haplotypes": [],
                "evidence": "BAM_sequence_call"}
        result = {"schema": "riceflux.target-calls.v1", "assembly": "IRGSP-1.0",
                  "core_set": "example", "sample_id": "example-1", "genes": [gene]}
        self.assertEqual(validate(result)["genes"][0]["evidence"], "BAM_sequence_call")
        gene["evidence_items"] = [
            {"type": "inference", "scope": "individual_panel_observation",
             "finding": "example inference", "source": "synthetic fixture"},
        ]
        self.assertIs(validate(result), result)
        gene["evidence_items"][0]["type"] = ["invalid"]
        with self.assertRaisesRegex(ValueError, "Invalid scoped material evidence"):
            validate(result)

    def test_versions_and_separate_core_sets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = MaterialHealth(root)
            report = root / "result.json"
            result = {"schema": "riceflux.target-calls.v1", "assembly": "IRGSP-1.0",
                      "core_set": "core37", "sample_id": "sample-1",
                      "genes": [{"gene_id": "G1", "variants": [], "haplotypes": []}]}
            for group in ("core37", "list240"):
                result["core_set"] = group
                report.write_text(json.dumps(result), encoding="utf-8")
                first = store.register(report)
                self.assertEqual(store.register(report), first)
            self.assertEqual(len(store.index()["materials"]), 2)
            self.assertEqual(len(store.index("sample", "core37")["materials"]), 1)
            self.assertEqual(store.index("%")["materials"], [])
            self.assertEqual(store.material("core37", "sample-1")["core_set"], "core37")
            self.assertEqual(store.material("list240", "sample-1")["core_set"], "list240")
            self.assertIsNone(store.material("unknown", "sample-1"))

    def test_production_app_keeps_request_contract(self):
        app = make_wsgi(None, None, None, MaterialHealth(None), {})

        def route(path, method="GET", query=""):
            record = {}
            def start(status, headers):
                record["status"], record["headers"] = status, dict(headers)
            data = b"".join(app({"PATH_INFO": path, "QUERY_STRING": query, "REQUEST_METHOD": method}, start))
            return record, data

        record, data = route("/healthz")
        self.assertEqual(record["status"], "200 OK")
        self.assertEqual(json.loads(data), {"status": "ok"})
        self.assertEqual(route("/healthz", method="HEAD")[1], b"")
        self.assertEqual(route("/healthz", method="POST")[0]["status"], "405 Method Not Allowed")
        self.assertEqual(route("/api/materials")[1], b'{"core_sets": [], "materials": [], "has_more": false}')
        self.assertEqual(route("/api/material", query="sample_id=unknown&core_set=core37")[0]["status"], "404 Not Found")
        self.assertEqual(route("/healthz", query="file=private")[0]["status"], "400 Bad Request")


if __name__ == "__main__":
    unittest.main()
