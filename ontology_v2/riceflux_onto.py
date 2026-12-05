#!/usr/bin/env python3
"""RiceFlux Ontology v2 runtime store, SSSOM validator, visibility projector, and CLI.

Implements the locked RiceFlux v2 ontology design:
- Single reference genome: IRGSP-1.0 / MSU7
- Canonical gene primary key: MSU7 LOC_OsXXgXXXXX, with explicit governed RAP-DB
  fallback (msu_model_status='absent_in_msu7') for MSU7-unannotated genes like GS3
- Three-tier variation/haplotype model: ReferenceSite -> VariantAllele -> HaplotypeDefinition
- SSSOM mapping governance: unmapped | candidate | curated_exact | curated_broad | curated_related
- Strict dataset-scoped Accession identity + audited AccessionEquivalence bridge
- Unified EvidenceAssertion (literature_prior | panel_statistical | material_call) with
  visibility ('public_summary' | 'public_detail' | 'private_only') projection
"""

import argparse
from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

MSU_RE = re.compile(r"^LOC_Os(0[1-9]|1[0-2])g\d{5}$")
RAP_RE = re.compile(r"^Os(0[1-9]|1[0-2])g\d{7}$")
CHR_RE = re.compile(r"^Chr([1-9]|1[0-2])$")
ALLELE_RE = re.compile(r"^[ACGT]+$")
CURIE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*:[A-Za-z0-9_.:-]+$")

VARIANT_KINDS = frozenset({"SNP", "InDel", "fragment_PAV", "gene_PAV"})
PHASE_REQS = frozenset({"single_locus", "homozygous_only", "phased_required"})
GENOTYPE_EVIDENCE = frozenset({"G_direct", "G_chip", "G_projected", "G_mixed", "G_none"})
EVIDENCE_GRADES = frozenset({"high", "medium", "low", "ungraded"})
VISIBILITIES = frozenset({"public_summary", "public_detail", "private_only"})
ASSERTION_KINDS = frozenset({"literature_prior", "panel_statistical", "material_call"})
MAPPING_STATUSES = frozenset({"unmapped", "candidate", "curated_exact", "curated_broad", "curated_related"})
ALLOWED_EXTERNAL_PREFIXES = frozenset({"CO_320", "TO", "SO", "ECO"})

PUBLIC_VISIBILITIES = frozenset({"public_summary", "public_detail"})


def validate_gene_identity(gene_id: str, msu_model_status: str, msu_id: str = "", rap_id: str = "") -> str:
    if msu_model_status == "msu7_primary":
        if not MSU_RE.fullmatch(gene_id):
            raise ValueError(f"msu7_primary gene must use LOC_OsXXgXXXXX ID: {gene_id!r}")
        if msu_id and msu_id != gene_id:
            raise ValueError(f"msu_id disagrees with primary gene_id: {msu_id!r} != {gene_id!r}")
        if rap_id and not RAP_RE.fullmatch(rap_id):
            raise ValueError(f"Invalid RAP-DB ID: {rap_id!r}")
        return "MSU7"
    if msu_model_status == "absent_in_msu7":
        if not RAP_RE.fullmatch(gene_id):
            raise ValueError(f"absent_in_msu7 gene must fall back to verified RAP-DB ID: {gene_id!r}")
        if msu_id:
            raise ValueError(f"absent_in_msu7 gene cannot declare an MSU7 ID: {msu_id!r}")
        return "RAP-DB"
    raise ValueError(f"Invalid msu_model_status: {msu_model_status!r}")


def parse_sssom_tsv(path: Path) -> list[dict]:
    """Parse and validate a governed SSSOM 1.0 TSV mapping file."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    data_lines = [line for line in lines if line.strip() and not line.lstrip().startswith("#")]
    if not data_lines:
        raise ValueError(f"Empty SSSOM file: {path}")
    reader = csv.DictReader(data_lines, delimiter="\t")
    required = {
        "subject_id", "subject_label", "predicate_id", "object_id", "object_label",
        "mapping_status", "mapping_justification", "confidence", "reviewer", "mapping_date",
    }
    if not reader.fieldnames or not required <= set(reader.fieldnames):
        raise ValueError(f"SSSOM missing required columns: {sorted(required - set(reader.fieldnames or []))}")
    records = []
    seen = set()
    for idx, row in enumerate(reader, 2):
        status = row["mapping_status"].strip()
        if status not in MAPPING_STATUSES:
            raise ValueError(f"Invalid SSSOM mapping_status at row {idx}: {status!r}")
        subject_id = row["subject_id"].strip()
        object_id = row["object_id"].strip()
        predicate_id = row["predicate_id"].strip()
        justification = row["mapping_justification"].strip()
        reviewer = row["reviewer"].strip()
        conf_str = row["confidence"].strip()
        try:
            confidence = float(conf_str) if conf_str else 0.0
        except ValueError as err:
            raise ValueError(f"Invalid confidence at row {idx}: {conf_str!r}") from err
        if not 0.0 <= confidence <= 1.0:
            raise ValueError(f"Confidence out of [0,1] at row {idx}: {confidence}")
        if not CURIE_RE.fullmatch(subject_id):
            raise ValueError(f"Invalid subject_id CURIE at row {idx}: {subject_id!r}")
        if status == "unmapped":
            if object_id or predicate_id:
                raise ValueError(f"unmapped row {idx} must leave object_id and predicate_id blank")
        else:
            if not CURIE_RE.fullmatch(object_id):
                raise ValueError(f"Mapped row {idx} requires valid object_id CURIE: {object_id!r}")
            prefix = object_id.split(":", 1)[0]
            if prefix not in ALLOWED_EXTERNAL_PREFIXES:
                raise ValueError(f"Disallowed external ontology prefix at row {idx}: {prefix!r}")
            if not predicate_id.startswith("skos:"):
                raise ValueError(f"Mapped row {idx} requires skos:* predicate_id: {predicate_id!r}")
            if not justification.startswith("semapv:"):
                raise ValueError(f"Mapped row {idx} requires semapv:* mapping_justification: {justification!r}")
            if status.startswith("curated_") and (not reviewer or reviewer == "pending_curator"):
                raise ValueError(f"Curated row {idx} requires an explicit reviewer sign-off")
        key = (subject_id, object_id, status)
        if key in seen:
            raise ValueError(f"Duplicate SSSOM mapping key at row {idx}: {key}")
        seen.add(key)
        mapping_id = hashlib.sha256(f"{subject_id}|{object_id}|{status}".encode()).hexdigest()[:16]
        records.append({
            "mapping_id": f"map:{mapping_id}",
            "subject_id": subject_id,
            "subject_label": row["subject_label"].strip(),
            "predicate_id": predicate_id,
            "object_id": object_id,
            "object_label": row["object_label"].strip(),
            "mapping_status": status,
            "mapping_justification": justification,
            "confidence": confidence,
            "reviewer": reviewer,
            "mapping_date": row["mapping_date"].strip(),
        })
    return records


class RiceFluxOntologyStore:
    """SQLite semantic metadata, variation graph, evidence assertions, and visibility projection."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self):
        con = sqlite3.connect(self.db_path)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        return con

    def _init_schema(self):
        with closing(self._connect()) as con, con:
            con.executescript("""
                CREATE TABLE IF NOT EXISTS genes (
                    gene_id TEXT PRIMARY KEY,
                    id_namespace TEXT NOT NULL,
                    msu_model_status TEXT NOT NULL CHECK (msu_model_status IN ('msu7_primary', 'absent_in_msu7')),
                    primary_name TEXT NOT NULL,
                    msu_id TEXT NOT NULL DEFAULT '',
                    rap_id TEXT NOT NULL DEFAULT '',
                    chrom TEXT NOT NULL,
                    start_1based INTEGER NOT NULL CHECK (start_1based >= 1),
                    end_1based INTEGER NOT NULL CHECK (end_1based >= start_1based),
                    strand TEXT NOT NULL CHECK (strand IN ('+', '-')),
                    assembly TEXT NOT NULL DEFAULT 'IRGSP-1.0/MSU7' CHECK (assembly = 'IRGSP-1.0/MSU7')
                );
                CREATE TABLE IF NOT EXISTS gene_xrefs (
                    gene_id TEXT NOT NULL REFERENCES genes(gene_id),
                    xref_value TEXT NOT NULL,
                    xref_namespace TEXT NOT NULL,
                    is_ambiguous INTEGER NOT NULL DEFAULT 0,
                    source_ref TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (gene_id, xref_value, xref_namespace)
                );
                CREATE INDEX IF NOT EXISTS idx_gene_xref_lookup ON gene_xrefs(xref_value COLLATE NOCASE);

                CREATE TABLE IF NOT EXISTS reference_sites (
                    site_id TEXT PRIMARY KEY,
                    assembly TEXT NOT NULL DEFAULT 'IRGSP-1.0/MSU7' CHECK (assembly = 'IRGSP-1.0/MSU7'),
                    chrom TEXT NOT NULL,
                    position_1based INTEGER NOT NULL CHECK (position_1based >= 1),
                    ref_allele TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS variant_alleles (
                    variant_id TEXT PRIMARY KEY,
                    site_id TEXT REFERENCES reference_sites(site_id),
                    gene_id TEXT NOT NULL REFERENCES genes(gene_id),
                    kind TEXT NOT NULL CHECK (kind IN ('SNP', 'InDel', 'fragment_PAV', 'gene_PAV')),
                    ref_allele TEXT NOT NULL DEFAULT '',
                    alt_allele TEXT NOT NULL DEFAULT '',
                    length_delta_bp INTEGER NOT NULL DEFAULT 0,
                    so_term TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS haplotype_definitions (
                    haplotype_id TEXT PRIMARY KEY,
                    gene_id TEXT NOT NULL REFERENCES genes(gene_id),
                    label TEXT NOT NULL,
                    phase_requirement TEXT NOT NULL CHECK (phase_requirement IN ('single_locus', 'homozygous_only', 'phased_required')),
                    completeness TEXT NOT NULL DEFAULT 'complete',
                    trait_id TEXT NOT NULL DEFAULT '',
                    curated_direction TEXT NOT NULL DEFAULT '',
                    function_summary TEXT NOT NULL DEFAULT '',
                    control_haplotype_id TEXT NOT NULL DEFAULT '',
                    source_doi TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS haplotype_components (
                    haplotype_id TEXT NOT NULL REFERENCES haplotype_definitions(haplotype_id),
                    ordinal INTEGER NOT NULL CHECK (ordinal >= 1),
                    variant_id TEXT REFERENCES variant_alleles(variant_id),
                    site_id TEXT REFERENCES reference_sites(site_id),
                    expected_allele TEXT NOT NULL,
                    coordinate_status TEXT NOT NULL DEFAULT 'mapped',
                    PRIMARY KEY (haplotype_id, ordinal)
                );
                CREATE TABLE IF NOT EXISTS panels (
                    panel_id TEXT PRIMARY KEY,
                    version TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    assembly TEXT NOT NULL DEFAULT 'IRGSP-1.0/MSU7' CHECK (assembly = 'IRGSP-1.0/MSU7'),
                    genotype_evidence TEXT NOT NULL,
                    visibility TEXT NOT NULL CHECK (visibility IN ('public_summary', 'public_detail', 'private_only')),
                    source_url TEXT NOT NULL DEFAULT '',
                    matrix_uri TEXT NOT NULL DEFAULT '',
                    manifest_sha256 TEXT NOT NULL DEFAULT ''
                );
                CREATE TABLE IF NOT EXISTS accessions (
                    accession_key TEXT PRIMARY KEY,
                    panel_id TEXT NOT NULL REFERENCES panels(panel_id),
                    sample_id TEXT NOT NULL,
                    display_name TEXT NOT NULL DEFAULT '',
                    source_group TEXT NOT NULL DEFAULT '',
                    subspecies TEXT NOT NULL DEFAULT '',
                    origin_region TEXT NOT NULL DEFAULT '',
                    material_type TEXT NOT NULL DEFAULT '',
                    visibility TEXT NOT NULL CHECK (visibility IN ('public_summary', 'public_detail', 'private_only')),
                    UNIQUE (panel_id, sample_id)
                );
                CREATE TABLE IF NOT EXISTS accession_equivalences (
                    left_accession_key TEXT NOT NULL REFERENCES accessions(accession_key),
                    right_accession_key TEXT NOT NULL REFERENCES accessions(accession_key),
                    equivalence_basis TEXT NOT NULL,
                    verification_status TEXT NOT NULL CHECK (verification_status IN ('verified', 'candidate', 'rejected')),
                    reviewer TEXT NOT NULL,
                    evidence_ref TEXT NOT NULL,
                    PRIMARY KEY (left_accession_key, right_accession_key),
                    CHECK (left_accession_key != right_accession_key)
                );
                CREATE TABLE IF NOT EXISTS assayed_markers (
                    panel_id TEXT NOT NULL REFERENCES panels(panel_id),
                    marker_id TEXT NOT NULL,
                    variant_id TEXT NOT NULL REFERENCES variant_alleles(variant_id),
                    gene_id TEXT NOT NULL REFERENCES genes(gene_id),
                    alt_index INTEGER NOT NULL DEFAULT 1,
                    source_filter TEXT NOT NULL DEFAULT 'PASS',
                    PRIMARY KEY (panel_id, marker_id, alt_index)
                );
                CREATE TABLE IF NOT EXISTS sssom_mappings (
                    mapping_id TEXT PRIMARY KEY,
                    subject_id TEXT NOT NULL,
                    subject_label TEXT NOT NULL,
                    predicate_id TEXT NOT NULL,
                    object_id TEXT NOT NULL,
                    object_label TEXT NOT NULL,
                    mapping_status TEXT NOT NULL,
                    mapping_justification TEXT NOT NULL,
                    confidence REAL NOT NULL,
                    reviewer TEXT NOT NULL,
                    mapping_date TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS observation_variables (
                    variable_id TEXT PRIMARY KEY,
                    trait_id TEXT NOT NULL,
                    trait_name TEXT NOT NULL,
                    method_id TEXT NOT NULL,
                    assay_label TEXT NOT NULL DEFAULT '',
                    scale_id TEXT NOT NULL,
                    unit TEXT NOT NULL DEFAULT '',
                    sssom_mapping_id TEXT REFERENCES sssom_mappings(mapping_id)
                );
                CREATE TABLE IF NOT EXISTS trial_environments (
                    environment_key TEXT PRIMARY KEY,
                    panel_id TEXT NOT NULL REFERENCES panels(panel_id),
                    environment_id TEXT NOT NULL,
                    variable_id TEXT NOT NULL REFERENCES observation_variables(variable_id),
                    site TEXT NOT NULL DEFAULT '',
                    year TEXT NOT NULL DEFAULT '',
                    growth_stage TEXT NOT NULL DEFAULT 'not_recorded',
                    UNIQUE (panel_id, environment_id)
                );
                CREATE TABLE IF NOT EXISTS evidence_assertions (
                    assertion_id TEXT PRIMARY KEY,
                    assertion_kind TEXT NOT NULL CHECK (assertion_kind IN ('literature_prior', 'panel_statistical', 'material_call')),
                    gene_id TEXT NOT NULL REFERENCES genes(gene_id),
                    haplotype_id TEXT REFERENCES haplotype_definitions(haplotype_id),
                    variant_id TEXT REFERENCES variant_alleles(variant_id),
                    panel_id TEXT REFERENCES panels(panel_id),
                    accession_key TEXT REFERENCES accessions(accession_key),
                    scope TEXT NOT NULL,
                    evidence_grade TEXT NOT NULL CHECK (evidence_grade IN ('high', 'medium', 'low', 'ungraded')),
                    genotype_evidence TEXT NOT NULL,
                    visibility TEXT NOT NULL CHECK (visibility IN ('public_summary', 'public_detail', 'private_only')),
                    finding TEXT NOT NULL,
                    source_citation TEXT NOT NULL,
                    source_url TEXT NOT NULL DEFAULT '',
                    provenance_sha256 TEXT NOT NULL DEFAULT '',
                    payload_json TEXT NOT NULL DEFAULT '{}'
                );
            """)

    def add_gene(self, gene_id: str, primary_name: str, msu_model_status: str,
                 chrom: str, start_1based: int, end_1based: int, strand: str,
                 msu_id: str = "", rap_id: str = "", xrefs: list[tuple[str, str]] | None = None):
        ns = validate_gene_identity(gene_id, msu_model_status, msu_id, rap_id)
        if not CHR_RE.fullmatch(chrom) or start_1based < 1 or end_1based < start_1based or strand not in ("+", "-"):
            raise ValueError(f"Invalid MSU7 coordinates for {gene_id}")
        resolved_msu = gene_id if msu_model_status == "msu7_primary" else ""
        resolved_rap = rap_id or (gene_id if msu_model_status == "absent_in_msu7" else "")
        with closing(self._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO genes(gene_id, id_namespace, msu_model_status, primary_name, msu_id, rap_id, "
                "chrom, start_1based, end_1based, strand, assembly) VALUES(?,?,?,?,?,?,?,?,?,?,'IRGSP-1.0/MSU7')",
                (gene_id, ns, msu_model_status, primary_name, resolved_msu, resolved_rap, chrom, start_1based, end_1based, strand),
            )
            default_xrefs = [(primary_name, "SYMBOL"), (gene_id, ns)]
            if resolved_rap and resolved_rap != gene_id:
                default_xrefs.append((resolved_rap, "RAP-DB"))
            for val, xns in default_xrefs + list(xrefs or []):
                if val:
                    con.execute(
                        "INSERT OR IGNORE INTO gene_xrefs(gene_id, xref_value, xref_namespace) VALUES(?,?,?)",
                        (gene_id, val, xns),
                    )

    def resolve_gene(self, query: str) -> list[dict]:
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT DISTINCT g.* FROM genes g LEFT JOIN gene_xrefs x ON g.gene_id = x.gene_id "
                "WHERE g.gene_id = ? OR g.msu_id = ? OR g.rap_id = ? OR LOWER(g.primary_name) = LOWER(?) "
                "OR LOWER(x.xref_value) = LOWER(?) ORDER BY g.gene_id",
                (query, query, query, query, query),
            ).fetchall()
        return [dict(r) for r in rows]

    def add_variant(self, gene_id: str, kind: str, chrom: str = "", position_1based: int | None = None,
                    ref_allele: str = "", alt_allele: str = "") -> tuple[str | None, str]:
        if kind not in VARIANT_KINDS:
            raise ValueError(f"Invalid variant kind: {kind!r}")
        site_id = None
        delta = 0
        so_map = {"SNP": "SO:0001483", "InDel": "SO:1000032", "fragment_PAV": "SO:0001537", "gene_PAV": "SO:0001537"}
        if kind != "gene_PAV":
            if not CHR_RE.fullmatch(chrom) or not position_1based or position_1based < 1:
                raise ValueError("Sequence variant requires valid MSU7 chrom and 1-based position")
            if not ALLELE_RE.fullmatch(ref_allele) or not ALLELE_RE.fullmatch(alt_allele) or ref_allele == alt_allele:
                raise ValueError("Sequence variant requires distinct ACGT ref and alt alleles")
            delta = len(alt_allele) - len(ref_allele)
            if kind == "SNP" and (len(ref_allele) != 1 or len(alt_allele) != 1):
                raise ValueError("SNP requires 1-bp ref and alt")
            if kind == "InDel" and not (1 <= abs(delta) <= 49):
                raise ValueError("InDel requires 1-49 bp absolute length delta")
            if kind == "fragment_PAV" and abs(delta) < 50:
                raise ValueError("fragment_PAV requires >=50 bp absolute length delta")
            chr_num = f"Chr{int(chrom[3:]):02d}"
            site_id = f"MSU7:{chr_num}:{position_1based}:{ref_allele}"
            alt_tag = alt_allele if len(alt_allele) <= 16 else hashlib.sha256(alt_allele.encode()).hexdigest()[:12]
            variant_id = f"{site_id}:{alt_tag}:{kind}"
        else:
            variant_id = f"MSU7:{gene_id}:gene_PAV"
        with closing(self._connect()) as con, con:
            if site_id is not None:
                con.execute(
                    "INSERT OR IGNORE INTO reference_sites(site_id, assembly, chrom, position_1based, ref_allele) "
                    "VALUES(?,'IRGSP-1.0/MSU7',?,?,?)",
                    (site_id, chrom, position_1based, ref_allele),
                )
            con.execute(
                "INSERT OR REPLACE INTO variant_alleles(variant_id, site_id, gene_id, kind, ref_allele, alt_allele, "
                "length_delta_bp, so_term) VALUES(?,?,?,?,?,?,?,?)",
                (variant_id, site_id, gene_id, kind, ref_allele, alt_allele, delta, so_map[kind]),
            )
        return site_id, variant_id

    def add_haplotype(self, haplotype_id: str, gene_id: str, label: str, phase_requirement: str,
                      components: list[dict], trait_id: str = "", curated_direction: str = "",
                      function_summary: str = "", source_doi: str = ""):
        if phase_requirement not in PHASE_REQS or not components:
            raise ValueError("Invalid haplotype phase_requirement or empty components")
        with closing(self._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO haplotype_definitions(haplotype_id, gene_id, label, phase_requirement, "
                "trait_id, curated_direction, function_summary, source_doi) VALUES(?,?,?,?,?,?,?,?)",
                (haplotype_id, gene_id, label, phase_requirement, trait_id, curated_direction, function_summary, source_doi),
            )
            con.execute("DELETE FROM haplotype_components WHERE haplotype_id=?", (haplotype_id,))
            for ordinal, comp in enumerate(components, 1):
                con.execute(
                    "INSERT INTO haplotype_components(haplotype_id, ordinal, variant_id, site_id, expected_allele, coordinate_status) "
                    "VALUES(?,?,?,?,?,?)",
                    (haplotype_id, ordinal, comp.get("variant_id"), comp.get("site_id"),
                     comp["expected_allele"], comp.get("coordinate_status", "mapped")),
                )

    def register_panel(self, panel_id: str, version: str, display_name: str, genotype_evidence: str,
                       visibility: str, source_url: str = "", matrix_uri: str = "", manifest_sha256: str = ""):
        if genotype_evidence not in GENOTYPE_EVIDENCE or visibility not in VISIBILITIES:
            raise ValueError("Invalid panel genotype_evidence or visibility")
        with closing(self._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO panels(panel_id, version, display_name, assembly, genotype_evidence, "
                "visibility, source_url, matrix_uri, manifest_sha256) VALUES(?,?,?,'IRGSP-1.0/MSU7',?,?,?,?,?)",
                (panel_id, version, display_name, genotype_evidence, visibility, source_url, matrix_uri, manifest_sha256),
            )

    def register_accession(self, panel_id: str, sample_id: str, display_name: str = "", source_group: str = "",
                           subspecies: str = "", origin_region: str = "", material_type: str = "",
                           visibility: str = "public_detail") -> str:
        if visibility not in VISIBILITIES:
            raise ValueError("Invalid accession visibility")
        key = f"{panel_id}::{sample_id}"
        with closing(self._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO accessions(accession_key, panel_id, sample_id, display_name, source_group, "
                "subspecies, origin_region, material_type, visibility) VALUES(?,?,?,?,?,?,?,?,?)",
                (key, panel_id, sample_id, display_name or sample_id, source_group, subspecies, origin_region, material_type, visibility),
            )
        return key

    def link_accession_equivalence(self, left_key: str, right_key: str, basis: str,
                                   reviewer: str, evidence_ref: str, status: str = "verified"):
        if not reviewer.strip() or not evidence_ref.strip():
            raise ValueError("AccessionEquivalence requires explicit reviewer and evidence_ref")
        with closing(self._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO accession_equivalences(left_accession_key, right_accession_key, "
                "equivalence_basis, verification_status, reviewer, evidence_ref) VALUES(?,?,?,?,?,?)",
                (left_key, right_key, basis, status, reviewer, evidence_ref),
            )

    def load_sssom(self, path: Path) -> int:
        records = parse_sssom_tsv(path)
        with closing(self._connect()) as con, con:
            for rec in records:
                con.execute(
                    "INSERT OR REPLACE INTO sssom_mappings(mapping_id, subject_id, subject_label, predicate_id, "
                    "object_id, object_label, mapping_status, mapping_justification, confidence, reviewer, mapping_date) "
                    "VALUES(:mapping_id,:subject_id,:subject_label,:predicate_id,:object_id,:object_label,"
                    ":mapping_status,:mapping_justification,:confidence,:reviewer,:mapping_date)",
                    rec,
                )
        return len(records)

    def add_assertion(self, assertion_id: str, assertion_kind: str, gene_id: str, scope: str,
                      evidence_grade: str, genotype_evidence: str, visibility: str,
                      finding: str, source_citation: str, haplotype_id: str | None = None,
                      variant_id: str | None = None, panel_id: str | None = None,
                      accession_key: str | None = None, source_url: str = "",
                      provenance_sha256: str = "", payload: dict | None = None):
        if assertion_kind not in ASSERTION_KINDS or evidence_grade not in EVIDENCE_GRADES:
            raise ValueError("Invalid assertion_kind or evidence_grade")
        if genotype_evidence not in GENOTYPE_EVIDENCE or visibility not in VISIBILITIES:
            raise ValueError("Invalid genotype_evidence or visibility")
        if assertion_kind == "literature_prior" and evidence_grade == "high" and scope != "functional_event_definition":
            raise ValueError("High-grade literature_prior requires scope='functional_event_definition'")
        with closing(self._connect()) as con, con:
            con.execute(
                "INSERT OR REPLACE INTO evidence_assertions(assertion_id, assertion_kind, gene_id, haplotype_id, "
                "variant_id, panel_id, accession_key, scope, evidence_grade, genotype_evidence, visibility, finding, "
                "source_citation, source_url, provenance_sha256, payload_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (assertion_id, assertion_kind, gene_id, haplotype_id, variant_id, panel_id, accession_key,
                 scope, evidence_grade, genotype_evidence, visibility, finding, source_citation, source_url,
                 provenance_sha256, json.dumps(payload or {}, ensure_ascii=False, allow_nan=False)),
            )

    def project_for_audience(self, audience: str) -> dict:
        """Project ontology store into either 'public' (GitHub Pages) or 'private' (full) view."""
        if audience not in ("public", "private"):
            raise ValueError("Audience must be 'public' or 'private'")
        vis_clause = "WHERE visibility IN ('public_summary', 'public_detail')" if audience == "public" else ""
        with closing(self._connect()) as con:
            genes = [dict(r) for r in con.execute("SELECT * FROM genes ORDER BY gene_id")]
            panels = [dict(r) for r in con.execute(f"SELECT * FROM panels {vis_clause} ORDER BY panel_id")]
            accessions = [dict(r) for r in con.execute(f"SELECT * FROM accessions {vis_clause} ORDER BY accession_key")]
            assertions = [dict(r) for r in con.execute(f"SELECT * FROM evidence_assertions {vis_clause} ORDER BY assertion_id")]
            mappings = [dict(r) for r in con.execute("SELECT * FROM sssom_mappings ORDER BY subject_id")]
        return {
            "schema": "riceflux.ontology.v2",
            "audience": audience,
            "assembly": "IRGSP-1.0/MSU7",
            "counts": {
                "genes": len(genes),
                "panels": len(panels),
                "accessions": len(accessions),
                "assertions": len(assertions),
                "sssom_mappings": len(mappings),
            },
            "genes": genes,
            "panels": panels,
            "accessions": accessions,
            "assertions": assertions,
            "sssom_mappings": mappings,
        }


def main(argv=None):
    parser = argparse.ArgumentParser(description="RiceFlux Ontology v2 CLI")
    sub = parser.add_subparsers(dest="cmd", required=True)
    val = sub.add_parser("validate-sssom", help="Validate one or more SSSOM mapping TSV files")
    val.add_argument("files", nargs="+", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "validate-sssom":
        summary = {}
        for path in args.files:
            records = parse_sssom_tsv(path)
            summary[str(path)] = {"records": len(records), "statuses": sorted({r["mapping_status"] for r in records})}
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
