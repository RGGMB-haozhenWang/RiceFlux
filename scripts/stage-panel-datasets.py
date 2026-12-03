#!/usr/bin/env python3
"""Build a local RiceFlux packed registry with additive genotype and endpoint tables."""
import argparse
from collections import defaultdict
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def table(text):
    header, *lines = text.splitlines()
    fields = header.split("\t")
    rows = [line.split("\t") for line in lines if line]
    if len(fields) != len(set(fields)) or any(len(row)!=len(fields) for row in rows):
        raise ValueError("Table has an invalid column axis")
    return fields, rows


def tsv(fields, rows):
    return "\n".join("\t".join(row) for row in (fields, *rows)) + "\n"


def stack(first, second):
    left, old = table(first)
    right, additional = table(second)
    if {row[0] for row in old} & {row[0] for row in additional}:
        raise ValueError("Additive table repeats a key")
    labels = [*left, *(key for key in right if key not in left)]
    rows = []
    for schema, items in ((left, old), (right, additional)):
        for item in items:
            data = dict(zip(schema,item))
            rows.append([data.get(label,"") for label in labels])
    return tsv(labels,rows)


def append_observations(first, second, sample_ids):
    left, old = table(first)
    right, additional = table(second)
    old_by_id = {r[0]:r[1:] for r in old}
    new_by_id = {r[0]:r[1:] for r in additional}
    if (left[0]!="sample_id" or right[0]!="sample_id" or set(left[1:])&set(right[1:]) or
            len(old_by_id)!=len(old) or len(new_by_id)!=len(additional) or
            (old_by_id.keys()|new_by_id.keys())-set(sample_ids)):
        raise ValueError("Phenotype extension has duplicate endpoints or sample identities")
    return tsv([*left,*right[1:]],[
        [sid,*old_by_id.get(sid,["NA"]*(len(left)-1)),*new_by_id.get(sid,["NA"]*(len(right)-1))]
        for sid in sample_ids if sid in old_by_id or sid in new_by_id])


def get_blob(root, reference):
    raw = gzip.decompress((root/"blobs"/(reference["sha256"]+".gz")).read_bytes())
    if len(raw)!=reference["bytes"] or sha(raw)!=reference["sha256"]:
        raise ValueError("Invalid base packed asset")
    return raw


def put_blob(root, raw):
    digest = sha(raw)
    path = root/"blobs"/(digest+".gz")
    if not path.exists():
        path.write_bytes(gzip.compress(raw,mtime=0))
    return {"sha256":digest,"bytes":len(raw)}


def read_axes(root, manifest):
    packed = manifest["packed"]
    texts = json.loads(get_blob(root,packed["axes"]))
    if packed.get("phenotype_axes"):
        texts.update(json.loads(get_blob(root,packed["phenotype_axes"])))
    if set(texts)!=set(manifest["sha256"])-{"genotypes"} or any(
        sha(v.encode())!=manifest["sha256"][k] for k,v in texts.items()
    ):
        raise ValueError("Base axis source hashes differ")
    return texts


def addon_tables(folder, expected_id):
    manifest = json.loads((folder/"manifest.json").read_text())
    if manifest["id"]!=expected_id+"-panel-addon" or manifest["schema"]!="RiceFlux tables 1.2":
        raise ValueError("Unexpected supplement manifest")
    result = {}
    for key, name in manifest["files"].items():
        if Path(name).name!=name:
            raise ValueError("Invalid supplement path")
        raw = (folder/name).read_bytes()
        raw = gzip.decompress(raw) if name.endswith(".gz") else raw
        if sha(raw)!=manifest["sha256"][key]:
            raise ValueError(f"Invalid supplement table SHA-256: {name}")
        result[key] = raw.decode()
    return result, manifest


def write_genotypes(source, manifest, addon, new_markers, old_markers, sample_ids, out):
    add_fields, new_rows = table(addon)
    suffixes = {r[0]: "\t".join(r[1:]).encode() for r in new_rows}
    if add_fields[0]!="sample_id" or add_fields[1:]!=new_markers or set(suffixes)!=set(sample_ids) or len(suffixes)!=len(new_rows):
        raise ValueError("Supplement genotype rows do not match its variant and sample axes")
    packed = manifest["packed"]
    name = packed["member_prefix"] + manifest["files"]["genotypes"]
    original, combined = hashlib.sha256(), hashlib.sha256()
    with ZipFile(source/packed["archive"]) as archive, archive.open(name) as entry:
        with gzip.GzipFile(fileobj=entry) as raw, out.open("wb") as compressed:
            with gzip.GzipFile(fileobj=compressed,filename="",mode="wb",mtime=0,compresslevel=4) as result:
                header = raw.readline()
                original.update(header)
                old_axis = header.decode().rstrip("\r\n").split("\t")
                if old_axis[0]!="sample_id" or old_axis[1:]!=old_markers:
                    raise ValueError("Base genotype marker order differs")
                new_axis = header.rstrip(b"\r\n") + b"\t" + "\t".join(new_markers).encode() + b"\n"
                result.write(new_axis)
                combined.update(new_axis)
                seen = set()
                for row in raw:
                    original.update(row)
                    content = row.rstrip(b"\r\n")
                    sid = content.partition(b"\t")[0].decode()
                    if sid in seen or sid not in suffixes or content.count(b"\t")!=len(old_markers):
                        raise ValueError("Base genotype row axis differs")
                    seen.add(sid)
                    merged = content + b"\t"+suffixes[sid]+b"\n"
                    result.write(merged)
                    combined.update(merged)
    if original.hexdigest()!=manifest["sha256"]["genotypes"] or seen!=set(sample_ids):
        raise ValueError("Base genotype hash or sample coverage failed")
    return combined.hexdigest()


def add_blocks(root, genotype_text, variant_text, ids):
    fields,data = table(genotype_text)
    variants, variant_rows = table(variant_text)
    markers = {row["marker_id"]: row for row in (dict(zip(variants,r)) for r in variant_rows)}
    rows = {row[0]:row[1:] for row in data}
    by_gene = defaultdict(list)
    for i, marker_id in enumerate(fields[1:]):
        marker = markers[marker_id]
        by_gene[marker["gene_id"]].append((i,marker))
    output = []
    for sites in by_gene.values():
        for start in range(0,len(sites),32):
            group = sites[start:start+32]
            block = bytearray()
            for i, marker in group:
                alleles = {v:j for j,v in enumerate([marker["ref"],*marker["alt"].split(",")])}
                alleles["."] = 4
                for sid in ids:
                    first,second = rows[sid][i].split("/")
                    block.append(alleles[first]+5*alleles[second])
            output.append({**put_blob(root,block),"markers":[marker["marker_id"] for _,marker in group]})
    return output


def stage_entry(source, staged, row, release, preparation):
    mid = row["id"]
    file = source/row["manifest"]
    raw = file.read_bytes()
    addon, supplement = addon_tables(release/"tables"/mid,mid)
    manifest = json.loads(raw)
    if (sha(raw)!=preparation["base_datasets"][mid]["sha256"] or
            manifest["assembly"]!=supplement["assembly"] or manifest["genotype_evidence"]!=supplement["genotype_evidence"]):
        raise ValueError("Base and supplement sources cannot share a dataset version")
    axes = read_axes(source,manifest)
    if axes["samples"]!=addon["samples"]:
        raise ValueError("Base and supplement sample tables differ")
    ids = [r[0] for r in table(axes["samples"])[1]]
    old_markers = [r[0] for r in table(axes["variants"])[1]]
    new_markers = [r[0] for r in table(addon["variants"])[1]]
    merged = {**axes, "variants":stack(axes["variants"],addon["variants"]),
              "environments":stack(axes["environments"],addon["environments"]),
              "phenotypes":append_observations(axes["phenotypes"],addon["phenotypes"],ids)}
    stem = mid+"-panel-"+supplement["version"].replace(".","-")
    packed = manifest["packed"]
    compiled = {**manifest,"version":supplement["version"]}
    compiled["files"] = {**manifest["files"],"variants":"variants.tsv.gz","genotypes":"genotypes.tsv.gz","phenotypes":"phenotypes.tsv.gz"}
    compiled["counts"] = {**manifest["counts"],"variants":len(old_markers)+len(new_markers),
                          "environments":len(table(merged["environments"])[1])}
    compiled["sha256"] = {key:sha(text.encode()) for key,text in merged.items()}
    compiled["provenance"] = {**manifest.get("provenance",{}),"schema":"RiceFlux provenance 1.0",
                              "sources":[*manifest.get("provenance",{}).get("sources",[]),*supplement["provenance"]["sources"]]}
    compiled["supplements"] = [*manifest.get("supplements",[]),
        {"kind":"phenotypes","version":supplement["version"],"source":"RiceFlux panel-evidence release"}]
    out = staged/(stem+".zip")
    with tempfile.TemporaryDirectory(dir=release/"checks", prefix="portable-") as tmp:
        merged_gt = Path(tmp)/"genotypes.tsv.gz"
        compiled["sha256"]["genotypes"] = write_genotypes(source,manifest,addon["genotypes"],new_markers,old_markers,ids,merged_gt)
        portable = {k:v for k,v in compiled.items() if k!="packed"}
        with ZipFile(out,"x",compression=ZIP_DEFLATED,compresslevel=5) as archive:
            archive.writestr("manifest.json",json.dumps(portable,ensure_ascii=False,indent=2)+"\n")
            archive.write(merged_gt,compiled["files"]["genotypes"])
            for key,text in merged.items():
                name = compiled["files"][key]
                raw = text.encode()
                archive.writestr(name,gzip.compress(raw,mtime=0) if name.endswith(".gz") else raw)
    tables = {k:v for k,v in merged.items() if k not in ("environments","phenotypes")}
    phenotypes = {k:merged[k] for k in ("environments","phenotypes")}
    def packed_axes(data):
        return put_blob(staged,json.dumps(data,ensure_ascii=False,separators=(",",":")).encode())
    compiled["packed"] = {"schema":packed["schema"],"axes":packed_axes(tables),"phenotype_axes":packed_axes(phenotypes),
        "blocks":[*packed["blocks"],*add_blocks(staged,addon["genotypes"],addon["variants"],ids)],
        "archive":out.name,"member_prefix":""}
    (staged/stem).mkdir()
    (staged/stem/"manifest.json").write_text(json.dumps(compiled,ensure_ascii=False,indent=2)+"\n")
    return {**row,"previous_version":row["version"],"previous_manifest":row["manifest"],
            "version":compiled["version"],"manifest":stem+"/manifest.json"}


def stage(src, release, target):
    if target.exists() or target.with_suffix(".partial").exists():
        raise FileExistsError(target)
    if target.is_relative_to(src):
        raise ValueError("Place the local registry outside its source")
    preparation = json.loads((release/"inputs"/"preparation_receipt.json").read_text())
    if sha((src/"reference.json.gz").read_bytes())!=preparation["reference_sha256"]:
        raise ValueError("Base reference outside the preparation receipt")
    scratch = target.with_suffix(".partial")
    shutil.copytree(src,scratch)
    fields, rows = table((src/"index.tsv").read_text())
    registry = [dict(zip(fields,r)) for r in rows]
    updated = [stage_entry(src,scratch,row,release,preparation) if row["id"] in preparation["base_datasets"] else row for row in registry]
    (scratch/"index.tsv").write_text(tsv(fields,[[row[k] for k in fields] for row in updated]))
    os.replace(scratch,target)
    print(json.dumps({"registry":str(target),"versions":{row["id"]:row["version"] for row in updated}},ensure_ascii=False))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--release",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    a = parser.parse_args()
    stage(a.source.resolve(),a.release.resolve(),a.output.resolve())
