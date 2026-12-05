#!/usr/bin/env python3
"""Evaluate the exact genotype and phenotype pairs exported by riceflux-query.mjs."""
import argparse
import csv
import hashlib
import json
import math
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import scipy
from scipy.stats import t as student_t, ttest_ind

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "private_deploy"))
from welch import welch_interval


IDENTITY = ("dataset_id", "dataset_version", "contrast_id", "gene_id", "gene_name", "trait_id", "goal",
            "target_label", "target_definition", "control_label", "control_definition", "basis", "doi")
COUNTS = ("roster", "target", "control", "other_homozygous", "heterozygous", "missing", "unresolved_definition")
ENDPOINT = ("environment_id", "trait_name", "assay", "site", "year", "unit", "method_id", "scale_id",
            "source_id", "source_record_id", "protocol_locator")
EFFECT_COLS = (*IDENTITY, "source_group", *ENDPOINT, "phenotype_n_all", *COUNTS, "target_n", "control_n",
               "target_mean", "control_mean", "delta", "delta_pct_of_control", "ci95_lower", "ci95_upper",
               "p_welch", "p_holm", "test_family_size", "assessment", "control_assessment", "reason")
SUMMARY_COLS = (*IDENTITY, "genotype_evidence", "marker_status", "matched_sites", "required_sites",
                "missing_or_ineligible_sites", *COUNTS, "source_groups_with_both_haplotypes",
                "phenotype_endpoints", "tested_scopes", "favourable_scopes", "unfavourable_scopes",
                "uncertain_scopes", "not_estimable_scopes", "direction_summary", "evidence_level")
SITE_COLS = (*IDENTITY, "site_key", "target", "control", "status", "available_alleles", "input_marker_id",
             "genotype_evidence", "source_id", "source_record_id", "reference_check")


def hash_file(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def collect_values(pairs, ids):
    values = []
    for sample, measure in pairs:
        if not sample or sample in ids or isinstance(measure, bool) or not isinstance(measure, (int,float)) or not math.isfinite(measure):
            raise ValueError("Duplicate or invalid dataset/contrast/endpoint sample-value pair")
        ids.add(sample)
        values.append(measure)
    return np.asarray(values, dtype=float)


def welch(a, b):
    mean_a, mean_b = float(a.mean()), float(b.mean())
    delta = mean_a - mean_b
    va, vb = float(a.var(ddof=1))/len(a), float(b.var(ddof=1))/len(b)
    se2 = va + vb
    if not se2:
        return None
    df, radius = welch_interval(va, len(a), vb, len(b))
    p = float(2 * student_t.sf(abs(delta) / math.sqrt(se2), df))
    replay = float(ttest_ind(a, b, equal_var=False).pvalue)
    if not math.isclose(p, replay, rel_tol=1e-10, abs_tol=1e-300):
        raise ValueError(f"Calculation mismatch with SciPy Welch check: {p} / {replay}")
    return {"target_mean":mean_a, "control_mean":mean_b, "delta":delta,
            "delta_pct_of_control":100*delta/mean_b if mean_b else None,
            "ci95_lower":delta-radius, "ci95_upper":delta+radius, "p_welch":p}


def contrast_context(panel, contrast):
    identity = {k:contrast[k] for k in IDENTITY if k != "dataset_version"}
    if identity["dataset_id"] != panel["dataset_id"]:
        raise ValueError("Dataset ID differs between panel and contrast")
    identity["dataset_version"] = panel["supplement_version"] or panel["version"]
    return identity


def checked_counts(counts):
    if set(counts) != set(COUNTS) or any(not isinstance(v,int) or v<0 for v in counts.values()):
        raise ValueError("Incomplete genotype denominator")
    if sum(n for k,n in counts.items() if k!="roster") != counts["roster"]:
        raise ValueError("Assignment counts do not reconcile to roster")
    return counts


def scope_rows(identity, contrast, minimum):
    marker_ready = all(s["status"] == "matched" for s in contrast["site_status"])
    for scope in contrast["scopes"]:
        meta = {**identity, "source_group":scope["source_group"], **checked_counts(scope["counts"])}
        if not scope["endpoints"]:
            yield {**meta, "assessment":"not_estimable", "reason":
                   "compatible_phenotype_unavailable" if marker_ready else "definition_unresolved_and_phenotype_unavailable"}
            continue
        for e in scope["endpoints"]:
            entry = {**meta, **{f:e.get(f,"") for f in ENDPOINT}, "phenotype_n_all":e["all_observed"]}
            ids = set()
            a = collect_values(e["target_values"], ids)
            b = collect_values(e["control_values"], ids)
            if len(a)>meta["target"] or len(b)>meta["control"] or not len(ids)<=e["all_observed"]<=meta["roster"]:
                raise ValueError(f"Invalid paired or measured counts in {identity['contrast_id']}/{e['environment_id']}")
            entry.update(target_n=len(a), control_n=len(b), assessment="not_estimable")
            if not marker_ready:
                reason = "definition_unresolved"
            elif not e["all_observed"]:
                reason = "no_measurements_in_group"
            elif not len(a) or not len(b):
                reason = "one_or_both_haplotypes_unobserved"
            elif min(len(a),len(b)) < minimum:
                reason = "fewer_than_minimum_per_haplotype"
            else:
                stats = welch(a,b)
                if stats is not None:
                    yield {**entry, **stats, "assessment":"pending", "reason":""}
                    continue
                reason = "zero_sampling_variance"
            yield {**entry, "reason":reason}


def apply_holm(rows, alpha):
    by_panel = defaultdict(list)
    for row in rows:
        if row["assessment"] == "pending":
            by_panel[row["dataset_id"]].append(row)
    for family in by_panel.values():
        corrected = 0
        m = len(family)
        for i,row in enumerate(sorted(family,key=lambda r:r["p_welch"])):
            corrected = min(1, max(corrected, (m-i)*row["p_welch"]))
            row.update(p_holm=corrected, test_family_size=m)
            signed = row["delta"] if row["goal"]=="higher" else -row["delta"]
            if corrected > alpha:
                row.update(assessment="uncertain",control_assessment="uncertain",reason="holm_adjusted_p_above_alpha")
            elif signed>0:
                row.update(assessment="favourable",control_assessment="unfavourable",reason="supports_stated_goal")
            else:
                row.update(assessment="unfavourable",control_assessment="favourable",reason="opposes_stated_goal")
    return {key:len(value) for key,value in by_panel.items()}


def context_summary(panel, contrast, effects):
    matched = sum(site["status"]=="matched" for site in contrast["site_status"])
    sites = len(contrast["site_status"])
    scopes = contrast["scopes"]
    counts = Counter()
    for scope in scopes:
        counts.update(scope["counts"])
    status = Counter(e["assessment"] for e in effects)
    favourable, unfavourable, uncertain = (status[x] for x in ("favourable","unfavourable","uncertain"))
    tested = favourable + unfavourable + uncertain
    if favourable and unfavourable:
        direction = "context_dependent"
    elif favourable:
        direction = "favourable_in_supported_scopes"
    elif unfavourable:
        direction = "unfavourable_in_supported_scopes"
    elif tested:
        direction = "uncertain"
    else:
        direction = "not_estimable"
    genotype_class = sorted({s["genotype_evidence"] for s in contrast["site_status"] if s.get("genotype_evidence")})
    return {**contrast_context(panel,contrast), "genotype_evidence":",".join(genotype_class),
            "marker_status":"confirmed_axis" if matched==sites else "incomplete_axis",
            "matched_sites":matched,"required_sites":sites,**counts,
            "missing_or_ineligible_sites":",".join(s["site_key"] for s in contrast["site_status"] if s["status"]!="matched"),
            "source_groups_with_both_haplotypes":sum(min(s["counts"]["target"],s["counts"]["control"])>0 for s in scopes),
            "phenotype_endpoints":len({e["environment_id"] for s in scopes for e in s["endpoints"]}),
            "tested_scopes":tested,"favourable_scopes":favourable,"unfavourable_scopes":unfavourable,
            "uncertain_scopes":uncertain,"not_estimable_scopes":status["not_estimable"],"direction_summary":direction,
            "evidence_level":"contextual_phenotype_association" if tested else
            "observed_genotype_and_literature" if matched==sites else "literature_definition_only"}


def atomic_text(path, callback):
    temporary = path.with_suffix(path.suffix+".partial")
    with temporary.open("x",encoding="utf-8",newline="") as stream:
        callback(stream)
    os.replace(temporary,path)


def print_table(path, fields, rows):
    def write(stream):
        writer = csv.DictWriter(stream, fields, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    atomic_text(path,write)


def evaluate(inputs, output, frozen_plan=None):
    plan = None
    by_dataset = {}
    for path in inputs:
        document = json.loads(path.read_text())
        current = document["plan"]
        if document["schema"] != "RiceFlux panel analysis input 1.0" or (plan is not None and current!=plan):
            raise ValueError("Analysis inputs have incompatible plans")
        plan = current
        for dataset in document["datasets"]:
            panel, contrasts = dataset["panel"],dataset["contrasts"]
            did = panel["dataset_id"]
            keys = [c["contrast_id"] for c in contrasts]
            if did in by_dataset or len(set(keys))!=len(keys) or not keys:
                raise ValueError("Analysis input repeats a panel/contrast or is empty")
            by_dataset[did] = (panel, contrasts)
    if frozen_plan is not None:
        expected = {c["id"] for c in plan["comparisons"]}
        if (plan != json.loads(frozen_plan.read_text()) or set(by_dataset)!=set(plan["panels"]) or
            any({c["contrast_id"] for c in cs}!=expected for _,cs in by_dataset.values())):
            raise ValueError("Analysis inputs differ from frozen plan or omit declared comparisons")
    combined, markers = [], []
    for panel, contrasts in by_dataset.values():
        for c in contrasts:
            identity = contrast_context(panel,c)
            combined.extend(scope_rows(identity,c,plan["minimum_per_homozygous_group"]))
            markers.extend({**identity,**p,"available_alleles":",".join(p["available_alleles"])} for p in c["site_status"])
    scopes = {(r["dataset_id"],r["contrast_id"],r["source_group"],r.get("environment_id")) for r in combined}
    if len(scopes)!=len(combined):
        raise ValueError("Duplicate comparison by dataset, contrast, group and endpoint")
    families = apply_holm(combined,plan["alpha"])
    groups = defaultdict(list)
    for r in combined:
        groups[r["dataset_id"],r["contrast_id"]].append(r)
    summary = [context_summary(panel,c,groups[panel["dataset_id"],c["contrast_id"]])
               for panel,contrasts in by_dataset.values() for c in contrasts]
    output.mkdir(exist_ok=True)
    print_table(output/"population_effects.txt",EFFECT_COLS,combined)
    print_table(output/"contrast_coverage.txt",SUMMARY_COLS,summary)
    print_table(output/"definition_transfer.txt",SITE_COLS,markers)
    receipt = {
        "status":"PASS", "panels":[*by_dataset], "plan_id":plan["plan_id"],
        "plan_sha256":hash_file(frozen_plan) if frozen_plan else None,
        "analysis_input_sha256":{str(p):hash_file(p) for p in inputs},
        "contrast_scopes":len(combined), "contrast_panel_rows":len(summary), "definition_transfer_rows":len(markers),
        "families":families, "scipy_welch_independent_replay_n":sum(families.values()),
        "assessment_counts":dict(Counter(r["assessment"] for r in combined)),
        "assessment_by_panel":{k:dict(Counter(r["assessment"] for r in combined if r["dataset_id"]==k)) for k in by_dataset},
        "scipy_version":scipy.__version__,"numpy_version":np.__version__,
        "method":plan["estimator"],"classification_alpha":plan["alpha"],"multiple_testing":plan["test_family"],
    }
    atomic_text(output/"analysis_receipt.json",lambda stream:json.dump(receipt,stream,ensure_ascii=False,indent=2))
    print(json.dumps(receipt,ensure_ascii=False))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,action="append",required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--frozen-plan",type=Path)
    args = parser.parse_args()
    evaluate(args.input,args.output,args.frozen_plan)
