# RiceFlux 历史数据工具

当前站点使用 Python 的查询、报告和部署入口。 [RiceFlux 部署与查询](private_deploy/README.md)

使用 Node.js 22 或 24，在 RiceFlux 仓库根目录运行。默认查询仓库内登记的数据。指定 `--release` 或设置 `RICEFLUX_EVIDENCE_DIR` 后，命令行读取经过校验的本地增量和证据表。

```sh
node scripts/riceflux-query.mjs datasets
node scripts/riceflux-query.mjs genes --gene GS3
node scripts/riceflux-query.mjs sites --dataset rice3k --gene GS3 --sample B001
node scripts/riceflux-query.mjs phenotypes --dataset rice3k --trait length
node scripts/riceflux-query.mjs haplotypes --dataset rice6044 --contrast gnp2_hap1_vs_hap4
node scripts/riceflux-query.mjs compare --contrast gs3_t_vs_g --release /path/to/evidence
node scripts/riceflux-query.mjs effects --gene GNP2 --dataset rice6044 --release /path/to/evidence --limit 0 > gnp2_effects.txt
```

默认输出 UTF-8 制表符文本，单元格里的结构化值使用紧凑 JSON。可用 `--format json` 获得完整对象，使用 `--limit 0` 输出全部匹配记录。材料查询使用原数据集 `sample_id`，可按 `--group` 指定原始 `source_group`。位点显示 MSU7 正链位点标识、实际 REF/ALT、来源及分型缺失情况。基因用已登记 MSU、RAP 或名称查询，遇到重名时使用稳定基因 ID。已发群体中只有汇总的 PAV 保留原分母和群体范围。

## 接入外部数据集

以标准的五表和 manifest 为接口。每一个输入表都在 manifest 登记解压后文本的 SHA-256。性状用规范 `trait_id`，单位、测定指标、地点和年份随试验记录。材料的精确 ID 和亚群字段应与区域 VCF 一致。[标准表说明](public/datasets/README.txt)

区域 VCF 配套目录包含 `samples.tsv`、`environments.tsv` 和 `phenotypes.tsv`。纯分型包可将后两张表写成仅表头。新分型包使用 Tables 1.3 和已核对的 MSU7 基因及位点 ID。历史包已登记的 RAP 基因身份由相应版本解析。

```sh
node scripts/intake-vcf.mjs region.vcf.gz observations input-manifest.json normalized
node scripts/riceflux-query.mjs validate --bundle normalized/manifest.json
node scripts/riceflux-query.mjs sites --bundle normalized/manifest.json --gene LOC_Os06g04200
node scripts/riceflux-query.mjs compare --contrast gs3_t_vs_g --bundle normalized/manifest.json
```

跨数据集匹配使用同一组装、正链坐标、REF 和字面等位序列。多 ALT 的编号按各自表解码。统计以各数据集的原始来源组为单位，试验定义随结果保留。群体来源组之间是否可比需要依据各自的群体定义和试验记录判断。分型缺测、未收录位点和在该试验无表型分别保留。效应分析使用定义完整的纯合观测分型或目标位点直接检测结果。

## 复算与本机网页

`analysis-input` 输出经过表校验、按单倍型与试验匹配的材料编号和表型值。执行时使用 SciPy 和 NumPy。多文件复算要求输入采用同一套对照定义。每个数据集单独做 Holm 校正。Welch 双侧 95% 区间用 Welch–Satterthwaite 自由度和 Student t 的 0.975 分位数。

```sh
node scripts/riceflux-query.mjs analysis-input --bundle normalized/manifest.json --format json > new-panel.json
python scripts/evaluate-panel-evidence.py --input new-panel.json --output new-results
```

本轮本地网页数据放在证据发布目录 `local_site/`，可用本机 HTTP 启动。底层同一批数据也可用 `--datasets-dir /path/to/evidence/local_registry` 查询。若要读取发布的效应表，对仓库默认数据目录使用 `--release`。

```sh
python3 -m http.server 4173 --bind 127.0.0.1 --directory /path/to/evidence/local_site
```

`scripts/stage-panel-datasets.py` 将已经验收的增量生成本地分片仓库，旧版保留在版本选择器。使用 `npm run build:packed` 的 `--packed-datasets` 参数构建本机网页。
