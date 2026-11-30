# VCF 输入到材料体检

使用 [VCF 导入](./intake.html) 查看完整虚拟示例。材料为行，基因为列。示例包括 6 份材料、6 个基因、5 条 VCF 记录，有一个基因通过 GFF3 补齐坐标，一个只有 ID。可以分别下载并重新导入文件验证同一结果。

## 输入文件

| 文件 | 必需列或字段 | 规则 |
|---|---|---|
| [genotypes.vcf](./examples/genotypes.vcf) | VCF 4.x 的 CHROM、POS、REF、ALT、FILTER、FORMAT 和样本列 | 样本编号唯一。GT 的 REF 索引为 0，ALT 索引按原表从 1 开始。保留原始 GT、ALT 顺序、相位分隔符和过滤状态 |
| [genes.tsv](./examples/genes.tsv) | gene_id | 可选 name、trait、assembly。可在 chrom、start_1based、end_1based 提供同组装的 1-based 闭区间，这三个字段须填齐。仅有 ID 时，先匹配注释，未定位者保留占位列 |
| [materials.tsv](./examples/materials.tsv) | sample_id | 可选 name、name_zh、group。编号严格对应 VCF 样本列。没有材料表时直接使用 VCF 样本编号 |
| [annotation.gff3](./examples/annotation.gff3) | gene 记录，属性含 ID 或 gene_id | 仅用与 gene_id 精确对应的同组装记录，GFF3 的 gene:ID 形式支持按 ID 匹配。相同 ID 的冲突坐标需修正 |

TSV 使用 UTF-8 和 Tab 列分隔。VCF 的参考组装从 ##reference 读取。缺少声明时填写已确认的组装，基因表和 GFF3 坐标须属于该组装。区间按记录跨度重叠，保留重叠基因的多重归属。常见 Chr1、chr01、1 只在 VCF 命名无歧义时对应同一染色体。

热图显示观察到 ALT、已调用位点均为 REF、部分位点可用、缺失或未覆盖及坐标待补。VCF 的空缺位点没有可用分型。位点 FILTER=PASS 或 . 时可进入观察统计，. 的原始状态保留。过滤失败和不完整 GT 可在明细核查。区段观测用于查看候选位点。功能等位、单倍型和优势方向需要另附独立定义与证据。

## 导出为标准展示包

在仓库根目录运行。目标是新目录，输入使用与浏览器相同的规则和限额。

    node core37/pack_vcf.mjs --vcf core37/examples/genotypes.vcf --genes core37/examples/genes.tsv --materials core37/examples/materials.tsv --gff core37/examples/annotation.gff3 --out-dir core37/my-matrix

生成目录包含 catalog.json、index.json、分块的压缩分型与明细、provenance.json 校验记录。将 my-matrix 放到私有站点的 intake.html 同级目录后，用 intake.html?dataset=my-matrix 打开。详见 [材料矩阵接口](./MATRIX_FORMAT.md)。

浏览器和打包脚本接受普通 VCF、gzip 及 bcftools 生成的 BGZF VCF，适用于候选区段输入。单文件解压后最多 24 MiB，最多 250 个基因，最多 12 万个样本 × 基因单元格。全基因组 VCF 可先用 bcftools 提取目标区段，并按需选样本。区间文件为 tab 分隔的 CHROM、START、END 三列，1-based 闭区间，并沿用 VCF 中实际列出的染色体名。

    bcftools view -R regions.tsv --regions-overlap record -Oz -o targets.vcf.gz cohort.vcf.gz

- [VCF 原始规范](https://samtools.github.io/hts-specs/VCFv4.3.pdf)
- [bcftools 手册](https://samtools.github.io/bcftools/bcftools.html)
- [BGZF 原始格式规范](https://samtools.github.io/hts-specs/SAMv1.pdf)
