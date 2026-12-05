#!/usr/bin/env python3
"""Export the three approved public ALK literature effects through the V2 store.

Only the explicit public release and its verified V1 source bindings are read.
This imports literature prose, not RiceAtlas phenotype effects or evidence grades.
"""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sys
import tempfile
from urllib.parse import quote

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import evidence_ontology as v1
from riceflux_onto import RiceFluxOntologyStore

GENE_ID = "LOC_Os06g12450"
RAP_ID = "Os06g0229800"
TRAIT_ID = "gelatinization_temperature"
DEFINITION_IDS = tuple(f"rf:alk_three_site_{i}" for i in range(1, 4))
EFFECTS = "formats/haplotype-effects.tsv"


def build_public(public: Path) -> dict:
    """Verify public V1, join the exact ALK effects, and project a temporary store."""
    public = Path(public).resolve(strict=True)
    bundle = public / v1.REL
    _, nodes, _ = v1.load_bundle(public, bundle)
    sites, _, definition_iris = v1.alk_definitions(nodes)
    aliases = v1.table(v1.read(bundle / "legacy_ids.tsv.gz"),
                       ("source_file", "legacy_iri", "canonical_iri", "relation"), "legacy_ids")
    definition_map = {
        row["legacy_iri"]: row["canonical_iri"] for row in aliases
        if row["source_file"] == v1.SUPPLEMENT and row["relation"] == "record"
    }
    effects = v1.table(v1.read(public / EFFECTS),
                       ("gene_id", "definition_id", "label", "trait_id", "trait", "direction",
                        "effect", "context", "locator", "doi"), EFFECTS)
    effects = [row for row in effects if row["gene_id"] == RAP_ID]
    v1.need(len(effects) == 3 and {r["definition_id"] for r in effects} == set(DEFINITION_IDS)
            and all(r["trait_id"] == TRAIT_ID for r in effects), "ALK_EFFECT_ROWS")
    effects = v1.keyed(effects, "definition_id", EFFECTS)

    reference = v1.document(public, v1.REFERENCE)
    models = [gene for gene in reference["genes"] if gene["id"] == RAP_ID]
    v1.need(len(models) == 1 and not reference["meta"].get("synthetic", True), "ALK_REFERENCE")
    model = models[0]
    catalog = model["catalog"]
    v1.need(model["assembly"] == v1.ASSEMBLY and model["name"] == "ALK"
            and catalog["msu"] == GENE_ID and catalog["rap"] == RAP_ID
            and model["model"].rsplit(".", 1)[0] == GENE_ID, "ALK_REFERENCE_IDENTITY")
    for field in ("chromosome", "gene_start", "gene_end", "strand"):
        v1.need(model[field] == catalog["model"][field], "ALK_REFERENCE_MODEL", field)
    v1.need(all(site["chromosome"] == model["chromosome"]
                and model["gene_start"] <= site["position"] <= model["gene_end"]
                for site in sites), "ALK_REFERENCE_COORDINATES")

    source_sha256 = {
        name: v1.digest(v1.read(public / name)) for name in
        (EFFECTS, v1.REFERENCE, f"{v1.REL}/manifest.json", f"{v1.REL}/legacy_ids.tsv.gz")
    }
    with tempfile.TemporaryDirectory(prefix="riceflux-public-v2-") as tmp:
        store = RiceFluxOntologyStore(Path(tmp) / "ontology.sqlite")
        store.add_gene(GENE_ID, "ALK", "msu7_primary", model["chromosome"],
                       model["gene_start"], model["gene_end"], model["strand"], rap_id=RAP_ID)
        definitions = {}
        for definition_id, expected_iri in zip(DEFINITION_IDS, definition_iris):
            definition_iri = definition_map.get(v1.old_id(definition_id))
            v1.need(definition_iri == expected_iri, "ALK_LEGACY_MAPPING", definition_id)
            definition = nodes[definition_iri]
            row = effects[definition_id]
            v1.need(row["label"] == definition["label"] and row["doi"] == v1.ALK_DOI
                    and row["direction"] in {"increase", "decrease"}, "ALK_EFFECT_IDENTITY", definition_id)
            components = [nodes[ref["@id"]] for ref in definition["orderedComponents"]["@list"]]
            definitions[definition_id] = (definition_iri, definition, components)

        # All three sites have a non-reference allele in the approved definitions.
        # Populate those first so reference expectations can point to sites only.
        site_ids, variant_ids = {}, {}
        for _, _, components in definitions.values():
            for site, component in zip(sites, components):
                allele = component["reportedState"]
                if allele != site["reference"]:
                    site_id, variant_id = store.add_variant(
                        GENE_ID, "SNP", site["chromosome"], site["position"], site["reference"], allele)
                    site_ids[site["@id"]] = site_id
                    variant_ids[(site["@id"], allele)] = variant_id
        v1.need(len(site_ids) == 3 and len(variant_ids) == 3, "ALK_VARIATION_COVERAGE")

        for definition_id, (definition_iri, definition, components) in definitions.items():
            row = effects[definition_id]
            store.add_haplotype(
                definition_id, GENE_ID, definition["label"], "homozygous_only",
                [{"site_id": site_ids[site["@id"]],
                  "variant_id": variant_ids.get((site["@id"], component["reportedState"])),
                  "expected_allele": component["reportedState"]}
                 for site, component in zip(sites, components)],
                trait_id=TRAIT_ID, curated_direction=row["direction"],
                function_summary=row["effect"], source_doi=row["doi"])
            with closing(store._connect()) as con:
                phase = con.execute("SELECT phase_requirement FROM haplotype_definitions "
                                    "WHERE haplotype_id=?", (definition_id,)).fetchone()[0]
            evidence_id = f"RFV2:ALK:{definition_id.removeprefix('rf:')}:{TRAIT_ID}"
            payload = {
                "evidence_id": evidence_id, "gene_id": GENE_ID, "rap_id": RAP_ID,
                "gene_name": "ALK", "haplotype": definition["label"],
                "definition_id": definition_id, "definition_iri_v1": definition_iri,
                "trait_id": TRAIT_ID, "trait": row["trait"], "direction": row["direction"],
                "finding": row["effect"], "context": row["context"], "locator": row["locator"],
                "doi": row["doi"], "source_url": "https://doi.org/" + row["doi"],
                "components": [{"chrom": site["chromosome"], "position": site["position"],
                                "ref": site["reference"], "allele": component["reportedState"]}
                               for site, component in zip(sites, components)],
                "assertion_kind": "literature_prior", "scope": "literature_haplotype_effect",
                "evidence_grade": "ungraded", "visibility": "public_detail",
                "phase_requirement": phase,
                "workbench_path": "?gene=ALK&evidence_id=" + quote(evidence_id, safe=""),
            }
            store.add_assertion(
                evidence_id, payload["assertion_kind"], GENE_ID, payload["scope"], "ungraded", "G_none",
                "public_detail", row["effect"], row["doi"], haplotype_id=definition_id,
                source_url=payload["source_url"], provenance_sha256=source_sha256[EFFECTS], payload=payload)
        projection = store.project_for_audience("public")
        v1.need(projection["counts"]["assertions"] == 3 and not projection["panels"]
                and not projection["accessions"], "PUBLIC_ASSERTION_COVERAGE")
        evidence = [json.loads(row["payload_json"]) for row in projection["assertions"]]
    return {"schema": "riceflux.evidence.v2", "evidence": evidence, "source_sha256": source_sha256}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--public", required=True, type=Path, help="explicit approved public release root")
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--check", action="store_true", help="compare existing output without changing it")
    args = parser.parse_args(argv)
    content = v1.json_bytes(build_public(args.public))
    if args.check:
        v1.need(args.output.is_file() and v1.read(args.output) == content, "PUBLIC_V2_OUTPUT_MISMATCH")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        # Same-directory staging keeps the final replacement atomic.
        with tempfile.NamedTemporaryFile(dir=args.output.parent, suffix=".partial", delete=False) as stream:
            staged = Path(stream.name)
            stream.write(content)
        try:
            os.replace(staged, args.output)
        finally:
            staged.unlink(missing_ok=True)
    print(json.dumps({"output": str(args.output), "evidence": 3,
                      "sha256": v1.digest(content), "checked": args.check}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
