#!/usr/bin/env python3
"""Extract an additive RiceFlux supplement from audited rice panel inputs."""
import argparse
import csv
import gzip
import hashlib
import io
import json
import math
import os
from collections import Counter, defaultdict
from pathlib import Path
import re

BASES = set("ACGT")
MISSING = {"", ".", "NA", "N/A", "NaN", "-", "--"}
TRAITS = {
    "Heading date (days)": ("heading", "抽穗期", "天", "生育期"),
    "Plant height (cm)": ("plant_height", "株高", "cm", "株型"),
    "Panicle length (cm)": ("panicle_length", "穗长", "cm", "穗部"),
    "Tiller number": ("tiller_number", "分蘖数", "个", "产量构成"),
    "Grain per panicle": ("grains_per_panicle", "每穗粒数", "粒/穗", "产量构成"),
    "Seed set rate (%)": ("seed_setting_rate", "结实率", "%", "产量构成"),
    "1000-grain weight (g)": ("thousand_grain_weight", "千粒重", "g", "产量构成"),
    "Grain length (mm)": ("length", "粒长", "mm", "粒形"),
    "Grain width (mm)": ("width", "粒宽", "mm", "粒形"),
    "Grain length to width ratio": ("grain_ratio", "粒长宽比", "ratio", "粒形"),
    "Yield per plant (g)": ("yield_per_plant", "单株产量", "g", "产量"),
}
ENV_FIELDS = ("environment_id", "trait_id", "trait_name", "unit", "category", "family",
              "assay", "site", "year", "source_id", "source_record_id", "protocol_locator", "source_doi",
              "method_description", "replicate_policy")
VARIANT_FIELDS = ("marker_id", "gene_id", "chr", "position", "ref", "alt", "source_id",
                  "source_record_id", "source_filter", "reference_check", "scope")
SANYA_DOI = "10.1186/s12864-021-07901-x"
SANYA_HASH = "c3fc565f74c4724ca2228a2b50e919e46cc9f6f1fe648a1143348792628441db"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def write_bytes(path, content):
    temporary = path.with_suffix(path.suffix + ".partial")
    with temporary.open("xb") as file:
        file.write(content)
    os.replace(temporary, path)


def rows(text):
    return list(csv.DictReader(io.StringIO(text), delimiter="\t"))


def table(fields, data):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter="\t", lineterminator="\n")
    writer.writerow(fields)
    writer.writerows(data)
    return stream.getvalue()


def chromosome(value):
    char = str(value).lower().removeprefix("chr")
    if not char.isdigit() or not 1 <= int(char) <= 12:
        raise ValueError(f"Unknown rice chromosome {value}")
    return int(char)


def panel_axes(base, path):
    file = base / path
    manifest = json.loads(file.read_text())
    packed = manifest["packed"]
    axes = {}
    for block in [packed["axes"], packed.get("phenotype_axes")]:
        if not block:
            continue
        payload = gzip.decompress((base / "blobs" / (block["sha256"] + ".gz")).read_bytes())
        if len(payload) != block["bytes"] or hashlib.sha256(payload).hexdigest() != block["sha256"]:
            raise ValueError(f"Axis content hash failure: {file}")
        axes.update(json.loads(payload))
    for key in ("samples", "variants", "environments", "phenotypes"):
        if hashlib.sha256(axes[key].encode()).hexdigest() != manifest["sha256"][key]:
            raise ValueError(f"Axis source hash failure: {file}/{key}")
    return dict(manifest=manifest, path=file, axes=axes, samples=rows(axes["samples"]), variants=rows(axes["variants"]))


def simple_sites(panel, gene_alias):
    sites = {}
    for row in panel["variants"]:
        ref = row["ref"]
        if ref not in BASES or not set(row["alt"].split(",")).issubset(BASES):
            continue
        gene = gene_alias.get(row["gene_id"], row["gene_id"])
        key = chromosome(row["chr"]), int(row["position"]), ref
        if key in sites:
            raise ValueError(f"Duplicate SNP coordinate and reference {key}")
        sites[key] = gene
    return sites


def input_verification(receipt, paths, extra=()):
    approved = {Path(row["path"]).resolve(): row for row in receipt["inputs"]}
    approved.update({Path(p).resolve(): row for p, row in extra})
    hashes = {}
    for path in paths:
        path = path.resolve(strict=True)
        status = path.stat()
        if getattr(status, "st_flags", 0) & 0x40000000:
            raise ValueError(f"Input is not resident: {path}")
        row = approved[path]
        if status.st_size != row["bytes"] or digest(path) != row["sha256"]:
            raise ValueError(f"Verified source has changed: {path}")
        hashes[str(path)] = row["sha256"]
    return hashes


def reference_bases(fasta, sites):
    index = {}
    for line in Path(str(fasta) + ".fai").read_text().splitlines():
        contig, n, offset, bases, stride = line.split()[:5]
        if re.fullmatch(r"Chr[0-9]+", contig):
            index[chromosome(contig)] = tuple(map(int, (n, offset, bases, stride)))
    result = {}
    with fasta.open("rb") as stream:
        for chrom, pos, ref in sorted(sites):
            n, offset, bases, stride = index[chrom]
            if pos > n or pos < 1:
                raise ValueError(f"Coordinate outside reference: {chrom}:{pos}")
            block, remainder = divmod(pos - 1, bases)
            stream.seek(offset + block * stride + remainder)
            result[chrom, pos, ref] = stream.read(1).decode().upper() == ref
    return result


def plink_calls(bed, bim, fam, sample_ids, targets, registered):
    with gzip.open(fam, "rt") as stream:
        roster = [line.split()[1] for line in stream]
    if len(roster) != len(set(roster)) or set(roster) != set(sample_ids):
        raise ValueError("3K FAM and release sample IDs differ")
    positions = {(ch, p): r for ch, p, r in targets}
    if len(positions) != len(targets):
        raise ValueError("3K targets conflict at the same position")
    order = {sid: i for i, sid in enumerate(roster)}
    permutation = [order[sid] for sid in sample_ids]
    stride = (len(roster) + 3) // 4
    found = {}
    ambiguous, reference_unavailable = set(), set()
    with gzip.open(bim, "rt") as markers, bed.open("rb") as data:
        if data.read(3) != b"\x6c\x1b\x01":
            raise ValueError("PLINK SNP-major BED is required")
        for i, line in enumerate(markers):
            c, marker, _, p, a1, a2 = line.split()
            if not c.isdigit() or c == "0":
                continue
            key = (int(c), int(p))
            ref = positions.get(key)
            if ref is None or not {a1, a2}.issubset(BASES) or a1 == a2:
                continue
            identity = (*key, ref)
            required = registered.get(identity, set()) - {ref}
            if ref not in {a1, a2} or (required and not required <= {a1, a2}):
                reference_unavailable.add(identity)
                continue
            if identity in found:
                ambiguous.add(identity)
                continue
            data.seek(3 + i * stride)
            arr = data.read(stride)
            if len(arr) != stride:
                raise ValueError(f"Truncated BED record {marker}")
            cadd = (a1 + "/" + a1, "./.", a1 + "/" + a2, a2 + "/" + a2)
            found[identity] = (marker, [cadd[(arr[j // 4] >> (2 * (j % 4))) & 3] for j in permutation])
    if bed.stat().st_size != 3 + (i + 1) * stride:
        raise ValueError("3K BIM index does not match BED length")
    for identity in ambiguous:
        found.pop(identity, None)
    return found, ambiguous, reference_unavailable


def atlas_calls(ped, map_file, index_file, roster, targets, old_alk):
    index = json.loads(index_file.read_text())
    status = ped.stat()
    if (status.st_size, status.st_mtime_ns) != (index["source_stat"]["bytes"], index["source_stat"]["mtime_ns"]):
        raise ValueError("RiceAtlas PED no longer matches the frozen byte index")
    offsets = {item["id"]: item for item in index["rows"]}
    bridge = {row["accession_id"]: row for row in old_alk}
    if set(bridge) != {row["sample_id"] for row in roster}:
        raise ValueError("RiceAtlas anchor record axes do not match")
    ped_ids = [bridge[row["sample_id"]]["ped_id"] for row in roster]
    if len(ped_ids) != len(set(ped_ids)) or set(ped_ids) - offsets.keys():
        raise ValueError("RiceAtlas sample identity mapping is not unique")
    check_positions = {(6, 6752756): "A", (6, 6752887): "G", (6, 6752888): "C"}
    requested = {(ch, pos): ref for ch, pos, ref in targets} | check_positions
    indexed = defaultdict(list)
    with map_file.open() as stream:
        for i, line in enumerate(stream):
            chrom, marker, _, pos = line.split()
            key = (int(chrom), int(pos))
            if key in requested:
                indexed[key].append((i, marker))
    if i + 1 != index["markers"]:
        raise ValueError("RiceAtlas MAP count differs from frozen PED index")
    if not all(len(indexed[key]) == 1 for key in check_positions):
        raise ValueError("RiceAtlas ALK sentinel loci cannot be verified")
    found = {(*key, requested[key]): (value[0][1], []) for key, value in indexed.items() if len(value) == 1}
    with ped.open("rb", buffering=0) as data:
        fd = data.fileno()
        for sample, pid in zip(roster, ped_ids):
            state = offsets[pid]
            start, prefix = state["offset"], state["prefix_bytes"]
            if os.pread(fd, prefix, start).split()[1].decode() != pid:
                raise ValueError(f"RiceAtlas PED row identity conflict: {pid}")
            for key, info in found.items():
                marker_index = indexed[key[:2]][0][0]
                raw = os.pread(fd, 3, start + prefix + 4 * marker_index)
                if len(raw) != 3 or raw[1] != 32 or any(base not in b"ACGTN0" for base in raw[::2]):
                    raise ValueError(f"RiceAtlas PED candidate token invalid: {pid}/{key}")
                called = [chr(x) if x in b"ACGT" else "." for x in raw[::2]]
                if key[:2] in check_positions:
                    old = bridge[sample["sample_id"]][f"Chr06:{key[1]}"]
                    if len(old) == 2 and set(old) <= BASES and sorted(called) != sorted(old):
                        raise ValueError(f"RiceAtlas ALK source replay differs: {pid}/{key}")
                info[1].append("/".join(called))
    return {k: v for k, v in found.items() if k in targets}, {(*k, requested[k]) for k,v in indexed.items() if len(v)>1}


def atlas_phenotypes(path, panel):
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    wb = load_workbook(path, read_only=True, data_only=True)
    worksheet = wb.active
    all_rows = worksheet.iter_rows(values_only=True)
    header, sites, years = [next(all_rows) for _ in range(3)]
    if header[0] != "ID":
        raise ValueError("RiceAtlas workbook no longer has the expected sample header")
    present = {r["environment_id"] for r in rows(panel["axes"]["environments"])}
    columns, env = [], []
    plant_site = ""
    trait = ""
    for i, label in enumerate(header[1:], start=1):
        if label is not None:
            trait = " ".join(str(label).split())
        if sites[i]:
            plant_site = " ".join(str(sites[i]).split())
        if trait not in TRAITS:
            continue
        col = get_column_letter(i + 1)
        env_id = "env_" + col
        if env_id in present:
            continue
        key, name, unit, category = TRAITS[trait]
        if not plant_site or years[i] not in (2022, 2023):
            raise ValueError(f"RiceAtlas agronomic site or season unavailable: {col}")
        columns.append(i)
        env.append((env_id,key,name,unit,category,key,name,plant_site,years[i],"atlas_phenotype_workbook",
                    f"{worksheet.title}:{col}", "Ma et al. 2025 Phenotyping · Han et al. 2006", "10.1016/j.molp.2025.03.007",
                    "Published field trial and post-harvest measurement; source sheet value", "One source row per accession"))
    ids = {row["sample_id"] for row in panel["samples"]}
    result = {}
    missing, rejected = Counter(), Counter()
    original_rows, deduplicated = {}, []
    for sheet_row, row in enumerate(all_rows, 4):
        sid = str(row[0] or "").strip()
        if not sid:
            if any(value is not None for value in row[1:]):
                raise ValueError(f"RiceAtlas has measurements without an ID on row {sheet_row}")
            continue
        if sid not in ids:
            raise ValueError(f"RiceAtlas workbook sample is unmatched: {sid}")
        if sid in original_rows:
            previous_number, previous_row = original_rows[sid]
            if previous_row != row:
                raise ValueError(f"RiceAtlas workbook has conflicting repeat rows: {sid}")
            deduplicated.append({"sample_id":sid,"retained_row":previous_number,"repeat_row":sheet_row})
            continue
        original_rows[sid] = sheet_row, row
        values = []
        for j, col in enumerate(columns):
            raw = row[col]
            if raw is None or str(raw).strip() in MISSING:
                values.append("NA")
                missing[env[j][0]] += 1
                continue
            try:
                value = float(raw)
            except (ValueError, TypeError):
                value = float("nan")
            if not math.isfinite(value) or value < 0 or (env[j][3] == "%" and value > 100):
                rejected[env[j][0]] += 1
                values.append("NA")
                continue
            values.append(format(value, ".15g"))
        result[sid] = values
    wb.close()
    skip = {i for i in range(len(env)) if all(v[i]=="NA" for v in result.values())}
    return [r for i,r in enumerate(env) if i not in skip], {
        sid: [v for i,v in enumerate(vals) if i not in skip] for sid,vals in result.items()
    }, {"missing_cells":dict(missing),"invalid_cells":dict(rejected),"exact_duplicate_rows":deduplicated,
        "empty_columns":[env[i][0] for i in sorted(skip)]}


def sanya_phenotypes(path, panel):
    from decimal import Decimal
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter

    codes = {"TGW":"1000-grain weight (g)","GL":"Grain length (mm)","GW":"Grain width (mm)",
             "RLW":"Grain length to width ratio"}
    ids = {r["sample_id"] for r in panel["samples"]}
    workbook = load_workbook(path, read_only=True, data_only=True)
    sheet = workbook["Table S7"]
    original_rows = sheet.iter_rows(values_only=True)
    title, header = next(original_rows), next(original_rows)
    if not str(title[0]).startswith("Table S7 Raw phenotyping data of 2453 accessions") or header[0]!="3K DNA unique ID":
        raise ValueError("Unexpected 3K Sanya workbook header")
    columns = {name:i for i,name in enumerate(header)}
    expected = {f"{year % 100}{code}_rep{j}" for year in (2015,2016,2017) for code in codes for j in (1,2)}
    if len(header) != len(set(header)) or set(columns)-{header[0]} != expected:
        raise ValueError("3K Sanya raw replicate axis is incomplete")
    endpoints, source_map = [], []
    # Keep 2016 outside the additive axes because the RFGB release already contains a potentially overlapping assay.
    for year in (2015,2017):
        for code, trait in codes.items():
            trait_id,name,unit,category = TRAITS[trait]
            indices = [columns[f"{year % 100}{code}_rep{j}"] for j in (1,2)]
            letters = "+".join(get_column_letter(i+1) for i in indices)
            env_id = f"env_3k_sanya_{year}_{code.lower()}"
            endpoints.append((env_id,trait_id,name,unit,category,trait_id,f"Sanya Table S7 {code}","Sanya, Hainan",year,
                              "sanya_2021_table_s7",f"Table S7:{letters}","Field trials and trait measurements / Table S7",
                              SANYA_DOI,"Scanner grain analysis and seed weight; site-year accession summary",
                              "Mean of available raw plot replicates; one value per accession"))
            source_map.append((env_id,indices))
    samples, lineage, qc = {}, [], Counter()
    for sheet_row, row in enumerate(original_rows,3):
        sid = str(row[0]).strip()
        if sid not in ids or sid in samples:
            raise ValueError(f"3K Sanya accession did not join uniquely: {sid}")
        summary = []
        for env_id, indices in source_map:
            raw = [row[i] for i in indices]
            vals = [Decimal(str(v)) for v in raw if v is not None and str(v).strip() not in MISSING]
            if any(not v.is_finite() or v<=0 for v in vals):
                raise ValueError(f"Invalid 3K Sanya measurement: {sid}/{env_id}")
            qc[env_id, len(vals)] += 1
            avg = format(sum(vals)/len(vals),"f") if vals else "NA"
            summary.append(avg)
            lineage.append((sid,env_id,sheet_row,*(v if v is not None else "NA" for v in raw),len(vals),avg))
        samples[sid] = summary
    workbook.close()
    if len(samples) != 2453:
        raise ValueError("3K Sanya public sample count differs from the article")
    return endpoints, samples, lineage, {env_id:{str(n):qc[env_id,n] for n in (0,1,2)} for env_id,_ in source_map}


def supplement(out, dataset, panel, target, base, known, calls, failed, unavailable, env, phenotype, source_id, registered_ids):
    chosen, genotype_columns, coverage = [], [], []
    ids = [r["sample_id"] for r in panel["samples"]]
    for key, gene in sorted(target.items()):
        chrom,pos,ref = key
        marker = f"MSU7:Chr{chrom:02d}:{pos}:{ref}:SNP"
        status = "registered_in_base" if key in base else "absent_source_axis"
        source_marker, data = calls.get(key, ("", []))
        if key not in base and data:
            alt = sorted({base for token in data for base in token.split("/") if base in BASES and base != ref})
            if not alt:
                status = "no_alternate_registered"
            elif all(gt=="./." for gt in data):
                status = "no_explicit_calls"
            else:
                status = "added"
                chosen.append((registered_ids.get(key,marker),gene,f"Chr{chrom}",pos,ref,",".join(alt),source_id,source_marker,".",
                               "MSU7_reference_match","definition_component" if key in known else "panel_region_marker"))
                genotype_columns.append(data)
        elif key not in base and key in failed:
            status = "ambiguous_source_position"
        elif key not in base and key in unavailable:
            status = "source_alleles_do_not_match_definition"
        coverage.append((dataset,gene,marker,"definition_component" if key in known else "panel_region_marker",
                         status,source_marker,sum(x!="./." for x in data) if data else ""))
    directory = out / dataset
    directory.mkdir()
    keys = [r[0] for r in chosen]
    assets = {
        "samples":panel["axes"]["samples"],"variants":table(VARIANT_FIELDS,chosen),
        "genotypes":table(("sample_id",*keys),((sid,*(col[i] for col in genotype_columns)) for i,sid in enumerate(ids))),
        "environments":table(ENV_FIELDS,env),
        "phenotypes":table(("sample_id",*(r[0] for r in env)),((s,*phenotype[s]) for s in ids if s in phenotype)),
    }
    files, checksums = {}, {}
    for key,value in assets.items():
        name = key + ".tsv" + (".gz" if key in {"genotypes","phenotypes"} else "")
        raw = value.encode()
        write_bytes(directory/name,gzip.compress(raw,mtime=0) if name.endswith(".gz") else raw)
        files[key] = name
        checksums[key] = hashlib.sha256(raw).hexdigest()
    manifest = {
        "schema":"RiceFlux tables 1.2","id":dataset+"-panel-addon","name":panel["manifest"]["name"]+" supplement",
        "version":"2026-12-03.1","assembly":panel["manifest"]["assembly"],
        "source":panel["manifest"]["source"],"genotype_evidence":"G_chip",
        "files":files,"sha256":checksums,"counts":{"samples":len(ids),"variants":len(chosen),"environments":len(env)},
        "provenance":{"schema":"RiceFlux provenance 1.0","sources":[
            {"id":source_id,"role":"genotype","release":"verified local source snapshot","citation":panel["manifest"]["source"],
             "method":"exact MSU7 REF and candidate coordinates; observed " +
                      ("PLINK BED" if dataset=="rice3k" else "RiceAtlas PED") + " calls; unphased"},
            *([{"id":"atlas_phenotype_workbook","role":"phenotype","release":"6044_pheno.xlsx",
                "citation":"10.1016/j.molp.2025.03.007","method":"exact accession, original workbook column and original site/year"}] if dataset=="rice6044" else []),
            *([{"id":"sanya_2021_table_s7","role":"phenotype","release":"Table S7, 2015 and 2017", "citation":SANYA_DOI,
                "doi":SANYA_DOI,"method":"Exact 3K DNA ID; one arithmetic mean per site-year accession from available raw plot replicates.",
                "files":[{"name":"12864_2021_7901_MOESM1_ESM.xlsx","sha256":SANYA_HASH}]}] if dataset=="rice3k" and env else [])
        ]},
    }
    write_bytes(directory/"manifest.json",(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode())
    return coverage, {"samples":len(ids),"added_variants":len(chosen),"added_endpoints":len(env),
                     "added_observations":sum(x!="NA" for r in phenotype.values() for x in r),
                     "coverage":dict(Counter(r[4] for r in coverage))}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,required=True)
    parser.add_argument("--run",type=Path,required=True)
    parser.add_argument("--marker-run",type=Path,required=True)
    parser.add_argument("--card-run",type=Path,required=True)
    parser.add_argument("--sanya-xlsx",type=Path)
    args=parser.parse_args()
    run=args.run.resolve()
    plan=json.loads((run/"plan.json").read_text())
    ds=(args.repo/"docs/datasets").resolve()
    registered={r["id"]:r for r in rows((ds/"index.tsv").read_text())}
    panels={name:panel_axes(ds,registered[name]["manifest"]) for name in plan["panels"]}
    ref_file=ds/"reference.json.gz"
    reference=json.loads(gzip.decompress(ref_file.read_bytes()))
    registered_ids = {(chromosome(g["chromosome"]),v["pos"],v["ref"]):v["id"]
                      for g in reference["genes"] for v in g["variants"]
                      if v["ref"] in BASES and set(str(v.get("alt") or "").split(",")) <= BASES}
    # Reuse existing marker IDs across panels even when they were registered after the reference catalog.
    for panel in panels.values():
        for v in panel["variants"]:
            if v["ref"] not in BASES or not set(v["alt"].split(",")) <= BASES:
                continue
            key = chromosome(v["chr"]), int(v["position"]), v["ref"]
            previous = registered_ids.setdefault(key,v["marker_id"])
            if previous!=v["marker_id"]:
                raise ValueError(f"Base panels use different source marker IDs at {key}")
    aliases=defaultdict(set)
    for g in reference["genes"]:
        for key in [g["id"],g.get("catalog",{}).get("msu"),g.get("catalog",{}).get("rap")]:
            if key:
                aliases[key].add(g["id"])
    mapper={key: next(iter(value)) for key,value in aliases.items() if len(value)==1}
    sites={name:simple_sites(p,mapper) for name,p in panels.items()}
    strict, known = {}, defaultdict(set)
    for rule in plan["comparisons"]:
        ch=chromosome(rule["chrom"])
        gene=mapper.get(rule["gene_id"],rule["gene_id"])
        for kind in ("target","control"):
            for item in rule[kind]["components"]:
                key=ch,item["pos"],item["ref"]
                if key in strict and strict[key]!=gene:
                    raise ValueError(f"Definition component has conflicting genes: {key}")
                strict[key]=gene
                known[key].add(item["state"])
    selected=set(strict.values())
    target={
        "rice3k": {**sites["rice6044"],**strict},
        "rice6044": {**{k:v for k,v in sites["rice3k"].items() if v in selected},**strict},
    }
    source=json.loads((args.marker_run/"manifest.json").read_text())
    binding={Path(r["path"]).name:Path(r["path"]) for r in source["inputs"]}
    bed,bim,fam,fasta,ped,map_file,index,alk = (binding[n] for n in (
        "base_filtered_v0.7.bed","base_filtered_v0.7.bim.gz","base_filtered_v0.7.fam.gz","MSU7_Nipponbare.chr1_12.fa",
        "rename6048.ped","rename6048.map","ped_index.json","alk_three_sites_6044.tsv.gz"))
    cards=json.loads((args.card_run/"manifest.json").read_text())
    xlsx=next(Path(p) for p in cards["inputs"] if Path(p).name=="6044_pheno.xlsx")
    # Every large resident matrix keeps its original scientific source identity.
    hashes=input_verification(source,[bed,bim,fam,fasta,Path(str(fasta)+".fai"),map_file,index,alk],
                             [(str(xlsx),cards["inputs"][str(xlsx)])])
    print("Frozen sources, hashes and two packed axes verified",flush=True)
    verified=reference_bases(fasta,set(target["rice3k"])|set(target["rice6044"]))
    if not all(verified[k] for k in strict):
        raise ValueError("A frozen functional component does not match the MSU7 FASTA")
    ref_fails=[]
    for name, wanted in target.items():
        for key in list(wanted):
            if not verified[key]:
                ref_fails.append((name,wanted.pop(key),f"MSU7:Chr{key[0]:02d}:{key[1]}:{key[2]}:SNP",
                                  "panel_region_marker","reference_mismatch","",""))
    need3={k:v for k,v in target["rice3k"].items() if k not in sites["rice3k"]}
    need6={k:v for k,v in target["rice6044"].items() if k not in sites["rice6044"]}
    call3, amb3, incompatible3=plink_calls(bed,bim,fam,[r["sample_id"] for r in panels["rice3k"]["samples"]],need3,known)
    print("3K requested / source typed",len(need3),len(call3),flush=True)
    with gzip.open(alk,"rt") as f:
        old_alk=rows(f.read())
    call6,amb6=atlas_calls(ped,map_file,index,panels["rice6044"]["samples"],need6,old_alk)
    print("RiceAtlas requested / source mapped",len(need6),len(call6),flush=True)
    env6, pheno6, qc=atlas_phenotypes(xlsx,panels["rice6044"])
    env3, pheno3, lineage, qc3 = [], {}, [], {}
    if args.sanya_xlsx:
        path = args.sanya_xlsx.resolve(strict=True)
        if digest(path) != SANYA_HASH:
            raise ValueError("3K Sanya workbook differs from the frozen public source")
        hashes[str(path)] = SANYA_HASH
        env3, pheno3, lineage, qc3 = sanya_phenotypes(path,panels["rice3k"])
        raw = table(("sample_id","environment_id","source_row","replicate_1","replicate_2","n_replicates","mean"),lineage)
        write_bytes(run/"tables"/"rice3k_sanya_phenotype_lineage.txt.gz",gzip.compress(raw.encode(),mtime=0))
    source_ids={"rice3k":"3k_base_filtered_v0_7","rice6044":"riceatlas_ped_index"}
    data={"rice3k":(call3,amb3,incompatible3,env3,pheno3),"rice6044":(call6,amb6,set(),env6,pheno6)}
    coverage, statistics = ref_fails, {}
    for name in plan["panels"]:
        result, numbers=supplement(run/"tables",name,panels[name],target[name],sites[name],known,*data[name],source_ids[name],registered_ids)
        coverage.extend(result)
        statistics[name]=numbers
    write_bytes(run/"tables"/"marker_admission.txt",table(("dataset_id","gene_id","site_key","scope","status",
                                                          "source_record_id","nonempty_sample_calls"),coverage).encode())
    receipt={
        "schema":"RiceFlux population evidence 1.0","plan_sha256":digest(run/"plan.json"),
        "assembly":"IRGSP-1.0/MSU7",
        "base_datasets":{name:{"version":x["manifest"]["version"],"sha256":digest(x["path"]),
                                "path":str(x["path"]),"source":x["manifest"]["source"]} for name,x in panels.items()},
        "reference_sha256":digest(ref_file),
        "source_sha256":hashes,
        "riceatlas_ped":{"path":str(ped),"verified_by":"frozen byte index, size and mtime, each sampled row identity and independent ALK replay",
                         "bytes":ped.stat().st_size,"mtime_ns":ped.stat().st_mtime_ns},
        "supplement":statistics,"riceatlas_phenotype_qc":qc,"rice3k_sanya_replicates_by_endpoint":qc3,
    }
    write_bytes(run/"inputs"/"preparation_receipt.json",(json.dumps(receipt,ensure_ascii=False,indent=2)+"\n").encode())
    print(json.dumps(statistics,ensure_ascii=False),flush=True)


if __name__ == "__main__":
    main()
