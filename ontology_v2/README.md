# RiceFlux Ontology v2 (Prototype)

Standalone declarative ontology & storage prototype for **RiceFlux**, anchored to **IRGSP-1.0 / MSU7** as the sole reference genome.

## Architecture Summary

- **Single Source of Truth**: `schema/riceflux_v2.yaml` (LinkML 1.7 YAML). Designed to drive JSON Schema, Pydantic v2, TypeScript types, SQLite/DuckDB DDL, and JSON-LD/OWL exports in CI.
- **MSU7-Canonical Gene Identity**: Primary key prefers `LOC_OsXXgXXXXX`; loci without an official MSU7 RGAP gene model (e.g., `GS3 = Os03g0407400`) explicitly fall back to verified RAP-DB IDs with `msu_model_status = absent_in_msu7` while preserving MSU7 coordinates and `gene_xrefs` alias lookup.
- **3-Tier Variation & Haplotype Model**: `ReferenceSite (MSU7+chr+pos+ref)` → `VariantAllele (SNP | InDel | fragment_PAV | gene_PAV)` → `HaplotypeDefinition (ordered components + phase requirement)`.
- **SSSOM Mapping Governance**: `mappings/*.sssom.tsv` enforces explicit `unmapped | candidate | curated_exact | curated_broad | curated_related` rules with reviewer and `SEMAPV` justification.
- **Metadata / Matrix Split**:
  - `riceflux_onto.py`: SQLite semantic metadata, FTS5 alias search, unified `EvidenceAssertion` (literature prior / panel statistical / material call), `AccessionEquivalence`, and `visibility` (`public_summary | public_detail | private_only`) projection for GitHub Pages vs private deployment.
  - `matrix_store.py`: Locus-partitioned compact genotype/phenotype blocks preserving explicit `0/0` vs missing/partial distinction (`a + 5*b` byte packing + raw GT overflow). Uses **Parquet + DuckDB** when `pyarrow`/`duckdb` are installed, with a drop-in stdlib SQLite/gzip block backend for zero-dependency deployments.

## Run Verification

```sh
python3 ontology_v2/test_ontology_v2.py -v
```
