# VCF 输入到材料体检

使用 [VCF 导入](./intake.html) 查看完整虚拟示例。材料为行，基因为列。示例包括 6 份材料、6 个基因、5 条 VCF 记录，有一个基因通过 GFF3 补齐坐标，一个只有 ID。可以分别下载并重新导入文件验证同一结果。

## 输入文件

| 文件 | 必需列或字段 | 规则 |
|---|---|---|
| [genotypes.vcf](./examples/genotypes.vcf) | VCF 4.x 的 CHROM、POS、REF、ALT、FILTER、FORMAT 和样本列 | 样本编号唯一。GT 的 REF 索引为 0，ALT 索引按原表从 1 开始。保留原始 GT、ALT 顺序、相位分隔符和过滤状态 |
| [genes.tsv](./examples/genes.tsv) | gene_id | 可选 name、trait、assembly。可在 chrom、start_1based、end_1based 提供同组装的 1-based 闭区间，这三个字段须填齐。仅有 ID 时，先匹配注释，未定位者保留占位列 |
| [materials.tsv](./examples/materials.tsv) | sample_id | 可选 name、name_zh、group。编号严格对应 VCF 样本列。没有材料表时直接使用 VCF 样本编号 |
| [annotation.gff3](./examples/annotation.gff3) | gene 记录，属性含 ID 或 gene_id | 仅用与 gene_id 精确对应的同组装记录，GFF3 的 gene:ID 形式支持按 ID 匹配。同一 ID 在 TSV/GFF3 或 GFF3 内的冲突坐标会拒绝；只有双方链方向均为 +/− 时才比较链方向 |

TSV 使用 UTF-8 和 Tab 列分隔。VCF 的参考组装从 ##reference 读取。缺少声明时填写已确认的组装，基因表和 GFF3 坐标须属于该组装。TSV 与 GFF3 同时提供同 ID 坐标时，必须匹配 contig（允许无歧义别名）、起止坐标及双方已知的链方向，不能静默优先采用 TSV。catalog 的 assemblyEvidence 记录 VCF reference、用户填写组装、TSV assembly 与 GFF3 genome-build 声明；坐标来源缺少自身组装声明时，详情显示人工确认提醒。这些声明是来源记录，不是独立的组装同一性验证。ID-only 且未定位的列保持“等待同组装坐标”。区间按记录跨度重叠，保留重叠基因的多重归属。常见 Chr1、chr01、1 只在 VCF 命名无歧义时对应同一染色体。

热图显示观察到 ALT、已调用位点均为 REF、部分位点可用、缺失或未覆盖及坐标待补。VCF 的空缺位点没有可用分型。位点 FILTER=PASS 或 . 时可进入观察统计，. 的原始状态保留。过滤失败和不完整 GT 可在明细核查。区段观测用于查看候选位点。功能等位、单倍型和优势方向需要另附独立定义与证据。

## SV 跨度及支持边界

所有重叠都是候选记录重叠，包含 POS 锚点，不等于功能事件或等位判定。字面 REF/ALT 以 REF 长度定义参考跨度，并兼容有效 END；END 必须是整数且不早于 REF 末端。符号 SV 保留原 ALT 顺序及 GT 索引，SVLEN 若提供则须逐 ALT 对齐，缺失用点号。

| 类型/版本 | 导入规则 |
|---|---|
| VCF 4.0–4.3 DEL | SVLEN 表示 ALT−REF 长度差，须为负；末端为 POS + abs(SVLEN)。缺长度时可用单 ALT 的 END |
| VCF 4.0–4.3 DUP/INV/CNV | 旧 SVLEN 的长度差不足以可靠定义参考跨度，要求单 ALT 的 END；INV 等的合法零长度差可保留，但不用于推算 |
| VCF 4.4/4.5 DEL/DUP/INV/CNV 及其子类型 | 以逐 ALT 的 abs(SVLEN) 表示事件参考长度，末端为 POS + 长度；兼容旧负值。缺长度时仅单 ALT 可回退 END。END 与推算所得最长末端冲突即拒绝 |
| INS | 参考跨度为 POS 至 POS + REF.length − 1，不能按插入碱基数扩展。旧版负 SVLEN 和与参考跨度冲突的单 ALT END 会拒绝 |
| BND/单断端 | 只观察本端 REF 锚点，不使用 END 扩展至远端；不解析伙伴、方向、MATEID 或完整事件。导入摘要、基因详情与原始记录保留局限提醒，包括本端无重叠的查询；无重叠不代表无该事件 |
| 不精确/未知表达 | 符号 SV 带 IMPRECISE、CIPOS、CIEND 或 CILEN，未知符号类型、长度缺失而无法回退、逐等位数不匹配及坐标冲突均明确拒绝，需先核对边界 |

混合 ALT 先按最长末端选出候选记录，再逐基因核对样本 GT 中的原始 ALT 序号及其参考跨度。仅携带区段外 ALT 的样本保留原始 GT，计入不可用调用。完整 0/0 仅表示该候选记录的参考状态。跨度不同的记录在明细列出命中的 ALT 序号。旧版 vcf-input-v1 展示包保留当时的记录级结果。此入口不进行结构事件等价化或多记录单倍型拼接。版本处理依据官方 [VCF 4.3 §3](https://samtools.github.io/hts-specs/VCFv4.3.pdf)、[VCF 4.4 §3](https://samtools.github.io/hts-specs/VCFv4.4.pdf) 和 [VCF 4.5 §3](https://samtools.github.io/hts-specs/VCFv4.5.pdf)：4.4 起 SVLEN 重定义为类型相应的事件长度；POS 是符号事件前的锚点，插入长度不占据相应数量的参考碱基。

## 导出为标准展示包

在仓库根目录运行。目标是新目录，输入使用与浏览器相同的规则和限额。

    node core37/pack_vcf.mjs --vcf core37/examples/genotypes.vcf --genes core37/examples/genes.tsv --materials core37/examples/materials.tsv --gff core37/examples/annotation.gff3 --out-dir core37/my-matrix

生成目录包含 catalog.json、index.json、分块的压缩分型与明细、provenance.json 校验记录。将 my-matrix 放到私有站点的 intake.html 同级目录后，用 intake.html?dataset=my-matrix 打开。详见 [材料矩阵接口](./MATRIX_FORMAT.md)。

浏览器和打包脚本接受普通 VCF、gzip 及 bcftools 生成的 BGZF VCF，适用于候选区段输入。单文件解压后最多 24 MiB，最多 250 个基因，最多 12 万个样本 × 基因单元格。全基因组 VCF 可先用 bcftools 提取目标区段，并按需选样本。区间文件为 tab 分隔的 CHROM、START、END 三列，1-based 闭区间，并沿用 VCF 中实际列出的染色体名。

    bcftools view -R regions.tsv --regions-overlap record -Oz -o targets.vcf.gz cohort.vcf.gz

- [VCF 原始规范](https://samtools.github.io/hts-specs/VCFv4.3.pdf)
- [bcftools 手册](https://samtools.github.io/bcftools/bcftools.html)
- [BGZF 原始格式规范](https://samtools.github.io/hts-specs/SAMv1.pdf)
