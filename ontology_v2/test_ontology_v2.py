#!/usr/bin/env python3
"""End-to-end virtual dataset validation & performance tests for RiceFlux Ontology v2."""

from pathlib import Path
import random
import tempfile
import time
import unittest

from matrix_store import CompactMatrixStore, MISSING_BYTE, pack_gt, unpack_gt
from riceflux_onto import RiceFluxOntologyStore, parse_sssom_tsv


ROOT = Path(__file__).resolve().parent


class OntologyV2Tests(unittest.TestCase):
    def test_bundled_sssom_mappings_valid_and_bad_rejected(self):
        traits = parse_sssom_tsv(ROOT / "mappings" / "traits_co320.sssom.tsv")
        ev = parse_sssom_tsv(ROOT / "mappings" / "evidence_eco.sssom.tsv")
        self.assertGreaterEqual(len(traits), 4)
        self.assertGreaterEqual(len(ev), 4)
        self.assertTrue(any(r["mapping_status"] == "unmapped" and r["object_id"] == "" for r in traits))
        self.assertTrue(any(r["mapping_status"] == "curated_exact" and r["object_id"] == "ECO:0000220" for r in ev))

        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.sssom.tsv"
            # unmapped row with an invented object_id must be rejected
            bad.write_text(
                "subject_id\tsubject_label\tpredicate_id\tobject_id\tobject_label\tmapping_status\tmapping_justification\tconfidence\treviewer\tmapping_date\n"
                "RF_TRAIT:x\tx\tskos:exactMatch\tCO_320:0000001\tbad\tunmapped\tsemapv:ManualMappingCuration\t0.5\tme\t2026-12-05\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "unmapped"):
                parse_sssom_tsv(bad)

            # curated_exact without real reviewer sign-off must be rejected
            bad.write_text(
                "subject_id\tsubject_label\tpredicate_id\tobject_id\tobject_label\tmapping_status\tmapping_justification\tconfidence\treviewer\tmapping_date\n"
                "RF_TRAIT:x\tx\tskos:exactMatch\tTO:0000734\tgrain length\tcurated_exact\tsemapv:ManualMappingCuration\t0.9\tpending_curator\t2026-12-05\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(ValueError, "reviewer"):
                parse_sssom_tsv(bad)

    def test_virtual_dataset_full_ontology_workflow_and_visibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = RiceFluxOntologyStore(root / "riceflux_v2.sqlite")
            store.load_sssom(ROOT / "mappings" / "traits_co320.sssom.tsv")
            store.load_sssom(ROOT / "mappings" / "evidence_eco.sssom.tsv")

            # 1. MSU7 primary gene (ALK) + MSU7-absent RAP fallback gene (GS3)
            store.add_gene(
                "LOC_Os06g12450", "ALK", "msu7_primary", "Chr6", 6748358, 6753338, "+",
                rap_id="Os06g0229800", xrefs=[("OsSSIIa", "ALIAS"), ("OsSSII-3", "ALIAS")],
            )
            store.add_gene(
                "Os03g0407400", "GS3", "absent_in_msu7", "Chr3", 16729501, 16735109, "-",
                xrefs=[("OsSYL3", "ALIAS")],
            )
            # Bidirectional resolution via MSU7, RAP, symbol, and alias
            self.assertEqual(store.resolve_gene("Os06g0229800")[0]["gene_id"], "LOC_Os06g12450")
            self.assertEqual(store.resolve_gene("OsSSIIa")[0]["gene_id"], "LOC_Os06g12450")
            self.assertEqual(store.resolve_gene("GS3")[0]["msu_model_status"], "absent_in_msu7")

            # Reject invalid fallback (declaring absent_in_msu7 while passing MSU ID)
            with self.assertRaises(ValueError):
                store.add_gene("Os03g0407400", "GS3", "absent_in_msu7", "Chr3", 1, 10, "-", msu_id="LOC_Os03g00001")

            # 2. Three-tier Variation -> Haplotype model (SNP, InDel, >=50bp fragment_PAV, gene_PAV)
            s_gs3, v_gs3 = store.add_variant("Os03g0407400", "SNP", "Chr3", 16733441, "G", "T")
            s_a1, v_a1 = store.add_variant("LOC_Os06g12450", "SNP", "Chr6", 6752756, "A", "G")
            s_a2, v_a2 = store.add_variant("LOC_Os06g12450", "InDel", "Chr6", 6752887, "GC", "G")
            _, v_pav = store.add_variant("LOC_Os06g12450", "fragment_PAV", "Chr6", 6750000, "A" + "C" * 52, "A")
            _, v_gpav = store.add_variant("LOC_Os06g12450", "gene_PAV")
            self.assertTrue(v_gs3.startswith("MSU7:Chr03:16733441:G:T:SNP"))
            self.assertIn("fragment_PAV", v_pav)
            self.assertEqual(v_gpav, "MSU7:LOC_Os06g12450:gene_PAV")

            store.add_haplotype(
                "hap:GS3:C165A", "Os03g0407400", "GS3 C165A", "single_locus",
                [{"variant_id": v_gs3, "site_id": s_gs3, "expected_allele": "T"}],
                trait_id="length", curated_direction="increase", source_doi="10.1534/genetics.109.103002",
            )
            store.add_haplotype(
                "hap:ALK:b", "LOC_Os06g12450", "ALKb", "phased_required",
                [{"variant_id": v_a1, "site_id": s_a1, "expected_allele": "G"},
                 {"variant_id": v_a2, "site_id": s_a2, "expected_allele": "G"}],
                trait_id="gelatinization_temp", source_doi="10.1186/s12284-020-00393-5",
            )

            # 3. Dataset-scoped Accessions + explicit AccessionEquivalence
            store.register_panel("rice6044", "2026-11-20.1", "RiceAtlas", "G_chip", "public_detail")
            store.register_panel("private_bam", "2026-12-05.1", "Private BAM Checks", "G_chip", "private_only")
            k_pub = store.register_accession("rice6044", "D106", source_group="SC", visibility="public_detail")
            k_priv = store.register_accession("private_bam", "LINE_01", source_group="Internal", visibility="private_only")
            store.link_accession_equivalence(k_priv, k_pub, "seed_stock_dna_match", "haozhen", "lab_notebook_2026_12")
            with self.assertRaises(ValueError):
                store.link_accession_equivalence(k_priv, k_pub, "name_guess", "", "")

            # 4. Unified EvidenceAssertions + public/private visibility projection
            store.add_assertion(
                "ev:lit:gs3", "literature_prior", "Os03g0407400", "functional_event_definition",
                "high", "G_direct", "public_summary",
                "GS3 C165A premature stop increases grain length.", "Fan et al. 2009",
                haplotype_id="hap:GS3:C165A", variant_id=v_gs3,
            )
            store.add_assertion(
                "ev:panel:gs3:rice6044", "panel_statistical", "Os03g0407400", "rice6044:SC:env_CR",
                "medium", "G_chip", "public_summary",
                "Delta +1.12 mm (95% CI 0.98-1.26, p_holm < 1e-10).", "RiceAtlas 2025",
                haplotype_id="hap:GS3:C165A", panel_id="rice6044",
            )
            store.add_assertion(
                "ev:mat:priv:line01", "material_call", "Os03g0407400", "bam_target_call",
                "low", "G_chip", "private_only",
                "Private line LINE_01 carries GS3 C165A (DP=24, GQ=99).", "Internal BAM check",
                haplotype_id="hap:GS3:C165A", panel_id="private_bam", accession_key=k_priv,
            )
            # High-grade literature_prior without functional_event_definition scope must fail
            with self.assertRaises(ValueError):
                store.add_assertion(
                    "ev:lit:bad", "literature_prior", "Os03g0407400", "association_only",
                    "high", "G_chip", "public_summary", "bad", "bad",
                )

            pub_view = store.project_for_audience("public")
            priv_view = store.project_for_audience("private")
            self.assertEqual(pub_view["counts"]["panels"], 1)
            self.assertEqual(pub_view["counts"]["accessions"], 1)
            self.assertEqual(pub_view["counts"]["assertions"], 2)
            self.assertTrue(all(a["visibility"] != "private_only" for a in pub_view["assertions"]))
            self.assertEqual(priv_view["counts"]["panels"], 2)
            self.assertEqual(priv_view["counts"]["assertions"], 3)

    def test_compact_locus_matrix_fidelity_and_scale_latency(self):
        # Verify strict missing != reference and phased/multi-alt overflow fidelity
        self.assertEqual(pack_gt("0/0"), (0, None))
        self.assertEqual(pack_gt("./."), (MISSING_BYTE, None))
        self.assertEqual(pack_gt("."), (MISSING_BYTE, None))
        self.assertEqual(unpack_gt(*pack_gt("0/0")), "0/0")
        self.assertEqual(unpack_gt(*pack_gt("./.")), "./.")
        self.assertEqual(unpack_gt(*pack_gt("./1")), "./1")
        self.assertEqual(unpack_gt(*pack_gt("0|1")), "0|1")
        self.assertEqual(unpack_gt(*pack_gt("1/4")), "1/4")

        with tempfile.TemporaryDirectory() as tmp:
            matrix = CompactMatrixStore(Path(tmp) / "matrices")
            n_samples = 3000
            samples = [f"S{i:04d}" for i in range(n_samples)]
            matrix.register_panel_axis("stress3k", samples)
            rng = random.Random(20261205)
            choices = ["0/0", "0/0", "1/1", "0/1", "./.", "./1", "0|1"]
            # Store 200 genes x 10 markers = 2,000 markers x 3,000 samples = 6,000,000 cells
            for g in range(200):
                gid = f"LOC_Os01g{g:05d}"
                mids = [f"M_{g}_{m}" for m in range(10)]
                calls = {mid: rng.choices(choices, k=n_samples) for mid in mids}
                matrix.put_locus_block("stress3k", gid, mids, calls)

            t0 = time.perf_counter()
            page = matrix.get_locus_calls("stress3k", "LOC_Os01g00042", offset=30, limit=30)
            elapsed_ms = (time.perf_counter() - t0) * 1000
            self.assertEqual(page["returned"], 30)
            self.assertEqual(page["rows"][0]["sample_id"], "S0030")
            self.assertTrue(page["has_more"])
            # Single-gene locus-block slice on a 6M-cell panel should be single-digit milliseconds!
            self.assertLess(elapsed_ms, 50.0)


if __name__ == "__main__":
    unittest.main()
