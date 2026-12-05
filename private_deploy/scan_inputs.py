"""Read verified portable panel inputs without changing the frozen releases.

Matrices follow the sample roster and retained variant/environment table order.
``gt`` contains homozygous allele indices; missing is -1 and heterozygous is -2.
``validity`` distinguishes valid (0), missing (-1), and heterozygous (-2) calls.
"""

import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

import numpy as np

try:
    from .prepare_release import MISSING, PANEL_NAMES, checked, data_rows, gene_catalog
except ImportError:
    from prepare_release import MISSING, PANEL_NAMES, checked, data_rows, gene_catalog


def load_models(registry: Path, accepted_manifest: dict) -> tuple[dict, dict]:
    """Load located gene bodies/CDS; ``prior`` preserves the declared prior flag."""
    if accepted_manifest.get("status") != "verified":
        raise ValueError("Models require a verified source release")
    expected = accepted_manifest["reference_sha256"]
    genes, lookup = gene_catalog(registry, expected)
    reference = json.loads(gzip.decompress(checked(
        (registry / "reference.json.gz").read_bytes(), expected, "reference")))
    models = {}

    def add(key, name, rap, chrom, start, end, strand, cds, prior):
        if not start or not end or not chrom or strand not in {"+", "-"}:
            return
        start, end = int(start), int(end)
        cds = sorted((int(a), int(b)) for a, b in cds)
        if start < 1 or end < start or any(a < start or b > end or b < a for a, b in cds):
            raise ValueError(f"Invalid gene model coordinates: {key}")
        models[key] = dict(id=key, name=name, rap=rap, chr=chrom, start=start,
                           end=end, strand=strand, cds=cds, prior=prior)

    catalog = json.loads((registry / "cloned_catalog/manifest.json").read_text())
    if catalog.get("inputs", {}).get("reference_sha256") != expected:
        raise ValueError("Cloned catalog is not bound to the accepted reference")
    content = gzip.decompress((registry / "cloned_catalog/genes.tsv.gz").read_bytes())
    for row in data_rows(checked(content, catalog["sha256"], "cloned catalog")):
        cds = [part.split("-") for part in row["cds"].split(";") if part]
        add(row["gene_id"], row["name"], row["rap"], row["chr"], row["gene_start"],
            row["gene_end"], row["strand"], cds, False)
    for row in reference["genes"]:
        meta = row.get("catalog") or {}
        add(row["id"], row["name"], meta.get("rap", ""), row.get("chromosome"),
            row.get("gene_start"), row.get("gene_end"), row.get("strand"),
            [(f["start"], f["end"]) for f in row.get("features", []) if f["type"] == "CDS"], bool(row.get("prior")))
        if row["id"] in models:
            models[row["id"]]["prior"] = bool(row.get("prior"))
    if not set(models) <= genes.keys():
        raise ValueError("Model identities differ from the gene catalog")
    return models, {alias: gene for alias, gene in lookup.items() if gene in models}


def _table(archive, manifest, role):
    name = manifest["files"][role]
    content = archive.read(name)
    if name.endswith(".gz"):
        content = gzip.decompress(content)
    reader = csv.DictReader(io.StringIO(checked(
        content, manifest["sha256"][role], role).decode("utf-8-sig")), delimiter="\t")
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)):
        raise ValueError(f"Missing or duplicate columns: {role}")
    rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError(f"Ragged table: {role}")
    return reader.fieldnames, rows


def _call(call, alleles):
    if call in MISSING:
        return -1, -1
    # Separators must describe exactly one diploid call, including partial calls.
    pair = call.replace("|", "/").split("/")
    if len(pair) != 2:
        raise ValueError(f"Invalid diploid call: {call}")
    states = []
    for token in pair:
        if token in MISSING:
            states.append(-1)
        elif token.isascii() and token.isdecimal():
            state = int(token)
            if state >= len(alleles):
                raise ValueError(f"Undeclared allele: {call}")
            states.append(state)
        elif token in alleles:
            states.append(alleles.index(token))
        else:
            raise ValueError(f"Undeclared allele: {call}")
    if -1 in states:
        return -1, -1
    return (states[0], 0) if states[0] == states[1] else (-2, -2)


def _genotypes(archive, manifest, variants, retained, sample_ids):
    name = manifest["files"]["genotypes"]
    digest = hashlib.sha256()
    gt = np.full((len(sample_ids), len(retained)), -1, dtype=np.int8)
    validity = np.full_like(gt, -1)
    roster = {sample: i for i, sample in enumerate(sample_ids)}
    seen = set()
    with archive.open(name) as member:
        stream = gzip.GzipFile(fileobj=member) if name.endswith(".gz") else member
        raw = stream.readline()
        digest.update(raw)
        header = raw.rstrip(b"\r\n").decode("utf-8-sig").split("\t")
        markers = [row["marker_id"] for row in variants]
        if (header[0] != "sample_id" or len(header) != len(markers) + 1
                or len(set(header[1:])) != len(markers) or set(header[1:]) != set(markers)):
            raise ValueError("Genotype marker axis differs from declared variants")
        by_marker = {row["marker_id"]: row for row in variants}
        alleles = [[by_marker[m]["ref"], *by_marker[m]["alts"]] for m in header[1:]]
        indices = {marker: i for i, marker in enumerate(header[1:])}
        selected = np.array([indices[row["marker_id"]] for row in retained], dtype=np.intp)
        axis = np.arange(len(markers))
        # Each marker has its own index/literal membership map; unknown bytes stay invalid.
        literals = np.full((len(markers), 256), -3, dtype=np.int8)
        literals[:, ord(".")] = -1
        for column, states in enumerate(alleles):
            for index, allele in enumerate(states):
                literals[column, ord(str(index))] = index
                if len(allele) == 1 and ord(allele) < 128:
                    literals[column, ord(allele)] = index
        for raw in stream:
            digest.update(raw)
            sample_raw, separator, calls = raw.rstrip(b"\r\n").partition(b"\t")
            sample = sample_raw.decode("utf-8")
            if (sample not in roster or sample in seen
                    or (bool(markers) and not separator) or (not markers and separator)):
                raise ValueError("Genotype sample axis differs from declared roster")
            seen.add(sample)
            encoded = np.frombuffer(calls, dtype=np.uint8)
            fast = len(markers) > 0 and len(encoded) == 4 * len(markers) - 1
            if fast:
                fast = bool(np.all(encoded[3::4] == 9)
                            and np.all((encoded[1::4] == 47) | (encoded[1::4] == 124)))
            if fast:
                a, b = literals[axis, encoded[0::4]], literals[axis, encoded[2::4]]
                if np.any((a == -3) | (b == -3)):
                    raise ValueError(f"Undeclared allele: {sample}")
                a, b = a[selected], b[selected]
                missing = (a == -1) | (b == -1)
                heterozygous = (a != b) & ~missing
                gt[roster[sample]] = np.where(missing, -1, np.where(heterozygous, -2, a))
                validity[roster[sample]] = np.where(missing, -1, np.where(heterozygous, -2, 0))
            else:
                fields = calls.decode("utf-8").split("\t") if markers else []
                if len(fields) != len(markers):
                    raise ValueError("Genotype row width differs from marker axis")
                decoded = [_call(call, states) for call, states in zip(fields, alleles, strict=True)]
                for column, source in enumerate(selected):
                    gt[roster[sample], column], validity[roster[sample], column] = decoded[source]
    if digest.hexdigest() != manifest["sha256"]["genotypes"]:
        raise ValueError("Hash mismatch: genotypes")
    if seen != set(sample_ids):
        raise ValueError("Genotype sample coverage differs from declared roster")
    return gt, validity


def load_panel(archive: Path, lookup: dict, selected: set) -> dict:
    """Validate complete table axes/calls and retain variants of selected genes.

    Archive acceptance against the frozen release is the caller's responsibility;
    every consumed member is checked against its decoded-byte SHA256 here.
    """
    with ZipFile(archive) as bundle:
        if len(bundle.namelist()) != len(set(bundle.namelist())):
            raise ValueError("Duplicate archive members")
        manifest = json.loads(bundle.read("manifest.json"))
        if manifest["assembly"] != "IRGSP-1.0/MSU7" or manifest["id"] not in PANEL_NAMES:
            raise ValueError("Unsupported panel or reference")
        _, samples = _table(bundle, manifest, "samples")
        _, raw_variants = _table(bundle, manifest, "variants")
        _, endpoints = _table(bundle, manifest, "environments")
        phenotype_columns, phenotypes = _table(bundle, manifest, "phenotypes")
        sample_ids = [row["sample_id"] for row in samples]
        endpoint_ids = [row["environment_id"] for row in endpoints]
        expected = manifest["counts"]
        if (len(samples), len(raw_variants), len(endpoints)) != (
                expected["samples"], expected["variants"], expected["environments"]):
            raise ValueError("Panel table counts differ from manifest")
        if (len(set(sample_ids)) != len(sample_ids) or any(not s for s in sample_ids)
                or len(set(endpoint_ids)) != len(endpoint_ids) or any(not e for e in endpoint_ids)):
            raise ValueError("Duplicate or empty sample/environment identity")
        variants, markers = [], set()
        for row in raw_variants:
            marker = row["marker_id"]
            alts = [a for a in row["alt"].split(",") if a not in MISSING]
            states = [row["ref"], *alts]
            if (not marker or marker in markers or row["ref"] in MISSING
                    or len(states) != len(set(states)) or len(alts) > 3):
                raise ValueError("Duplicate marker or invalid allele definition")
            markers.add(marker)
            position = int(row["position"])
            if position < 1:
                raise ValueError("Invalid variant coordinate")
            variants.append({**row, "gene": lookup.get(row["gene_id"], row["gene_id"]),
                             "position": position, "alts": alts,
                             "kind": "SNP" if all(len(a) == 1 for a in states) else "InDel"})
        retained = [row for row in variants if row["gene"] in selected]
        gt, validity = _genotypes(bundle, manifest, variants, retained, sample_ids)
    if (not phenotype_columns or phenotype_columns[0] != "sample_id"
            or set(phenotype_columns[1:]) != set(endpoint_ids)):
        raise ValueError("Phenotype environment axis differs from declared environments")
    phenotype_ids = [row["sample_id"] for row in phenotypes]
    if len(set(phenotype_ids)) != len(phenotype_ids) or not set(phenotype_ids) <= set(sample_ids):
        raise ValueError("Phenotype sample axis differs from declared roster")
    y = np.full((len(samples), len(endpoints)), np.nan, dtype=np.float64)
    roster = {sample: i for i, sample in enumerate(sample_ids)}
    for row in phenotypes:
        for column, endpoint in enumerate(endpoint_ids):
            token = row[endpoint]
            if token not in MISSING:
                value = float(token)
                if not np.isfinite(value):
                    raise ValueError("Non-finite observed phenotype")
                y[roster[row["sample_id"]], column] = value
    return dict(manifest=manifest, variants=retained, samples=samples, sample_ids=sample_ids,
                groups=np.asarray([row["source_group"] or "NA" for row in samples], dtype=str),
                gt=gt, validity=validity, endpoints=endpoints, y=y)
