RiceFlux 数据接口 / Load data · Tables 1.2

Tables 1.3 · MSU7 输入
  gene_id 为 LOC_OsNNgNNNNN。SNP、短 InDel 的 marker_id 为 MSU7:ChrNN:位置:REF:SNP 或 MSU7:ChrNN:位置:REF:InDel。REF、ALT 使用 IRGSP-1.0 正链；ALT 保持原始顺序。
  片段 PAV 以 MSU7:ChrNN:位置:REF:PAV:ALT 标识具体等位。基因级 PAV 同时保留试验编号与 MSU gene_id，群体汇总无逐材料状态。
  历史版本保留原始表与标识。D2/D3 的 MSU7 对照 TXT 可在数据集预览中下载。
  六列模式读取 observations.txt，表头为 编号、性状、基因、染色体、基因型、表型（制表符）。基因名或 RAP 仅在可唯一对应 MSU 且模型、染色体一致时接入。
  可加「位点」「试验编号」。多个符合的位点或试验必须显式指定。提供表型时同时选择 environments.txt，填写方法、单位、地点和年份。新位点附标准 variants.txt，样本注释可附 samples.txt。缺失用 NA。
  下载的 TXT 保留编号为文本。多位点单倍型及片段 PAV 使用标准数据包中的组分或逐材料调用表。

入口 / Entry
数据接口 → 导入基因型 / 表型。解压 examples/riceflux_import_examples.zip 可获得完整合成样例。规范表格为 UTF-8 TSV、制表符分隔 TXT 或相同内容的 gzip 文件。保留 ID 的大小写及前导零。表头只写一行，单元格内无 TAB 或换行。值缺失时填 NA，分型还可写 . 或 ./.。

四种导入方式 / Import modes
1. 完整数据包。选择 manifest.json 和其中声明的基础表及可选表。兼容 RiceFlux tables 1.0 和 1.1。
2. 新建本地数据集。填写名称与来源。SNP、短 InDel 和 ≥50 bp 片段 PAV 使用同一份 VCF，可同时提交材料表与表型表。已整理的 TXT 两表也可直接导入。
3. 追加表型。先预览目标数据集，再选 environments.tsv、phenotypes.tsv。按该数据集的 sample_id 连接。环境 ID 与试验键须新增，既有分型、表型值和底表版本均保留。
4. 追加基因型。先预览仅表型的数据集，再选 VCF 或两张基因型表。已有分型的数据集可将另一批基因型作为独立版本导入。
本地数据在浏览器中处理。点击“应用数据集”生效。我的工作区可保存；基于内置数据集追加时仅保存新增表和底表版本。
New local datasets may have both measurements and calls, or just one kind. Append traits by exact sample_id to a selected dataset. Append genotypes to phenotype-only datasets. Saving the workspace retains local input.

manifest.json（完整包）
schema: RiceFlux tables 1.2（兼容 1.0 和 1.1）
id: 唯一，由字母、数字、下划线、连字符组成。
name, version, source: 人可读名称、版本、来源说明或链接。
assembly: IRGSP-1.0/MSU7。
genotype_evidence: 填写下方的兼容编码。页面以可读名称显示分型来源，平台以数据集的测定说明为准。
files: samples, variants, genotypes, environments, phenotypes 五个键，值为本目录相应 .tsv/.txt 或 .gz 文件名。
可选 counts，记录 samples、variants、environments 行数。可选 sha256，按解压后 UTF-8 文本计算各输入哈希。更改内容后须更新哈希。

文件兼容编码 / File compatibility values
G_chip = 观测分型
G_projected = 投影或代理分型
G_direct = 目标位点直接检测（来源声明）
G_mixed = 混合来源
G_none = 仅表型（无位点）

五表 / Input tables
samples.tsv
  sample_id name source_group subspecies region material_type [ped_id legacy]
  一份材料一行。以 (dataset_id, sample_id) 区分材料。region 为来源地，试验地登记到 environments。
  中间材料可用 breeding line。杂交组合用 hybrid cross，并可为母本和父本各登记一对 ID。可选列为 female_dataset_id、female_sample_id、male_dataset_id、male_sample_id。同数据集的亲本也写数据集 ID。缺一方的身份时整对字段留空。
variants.tsv
  marker_id gene_id chr position ref alt
  每个染色体、坐标、REF 和变异类型组合一行。gene_id 是唯一的 MSU/RAP ID。正链，1-based。坐标须落入模型允许区间。
  SNP 的 ref 为 A/C/G/T。alt 可有一个或多个正链替代碱基，如 G,C。保留表中的 ALT 顺序，无已登记 ALT 可填 NA。不同数据集的相同位点使用同 marker_id、基因、染色体、坐标和 REF，ALT 集合可不同。
  1.2 可导入已按参考基因组核验和规范化的简单锚定短 InDel。使用正链全序列，例如 A→AT 或 CT→C。长度变化 1–49 bp 记为短 InDel。每条 ALT 分别用 abs(len(ALT) - len(REF)) 计算变化。单数据集和合并后均最多四种等位，包括 REF。变化 ≥50 bp 的锚定 InDel 在导入时归入片段 PAV。符号 ALT、复杂事件和未定长变异需要另行整理。
genotypes.tsv
  sample_id <marker_id...>
  位点列与 variants 相符。samples 的每个编号有一行。分型为未分相二倍体，如 A/G、G/C、A/.、./.；也接受等位编号 0/0、1/2、2/.。0 指 REF，1/2/3 按本表 ALT 顺序。跨数据集合并时以实际碱基重编码。两个 ALT 的杂合状态保留。
  示例 REF=A、ALT=G,C 时，1/2 表示 G/C。短 InDel 的分型可写 A/AT 或 0/1。长等位的组合按位点保留分隔符。
environments.tsv
  environment_id trait_id trait_name unit category family assay site year
  可选 ontology_id、mapping_status、method_id、scale_id、growth_stage、method_description、source_note。相同试验键指 trait_id × assay × site × year，须唯一；相同 trait_id 和 assay 需使用兼容单位与方法。
phenotypes.tsv
  sample_id <environment_id...>
  一份材料最多一行，数值或 NA。缺行表示无记录。分型无表型时，环境与表型表可仅含表头。表型无分型时，位点表仅含表头，分型表仅有 sample_id 列。

VCF / SNP, short InDel and fragment PAV
  接收区域 .vcf、.vcf.gz 和 .vcf.bgz。浏览器上限 32 MiB 解压后字节。使用 VCF 4.x、IRGSP-1.0/MSU7 正链与规范化等位序列。
  一份文件包含唯一的材料编号和 FORMAT/GT。提交材料表时，其 ID 集合须与 VCF 完全一致。分析按等位序列读未分相二倍体；材料体检保留原 GT 字符。
  PASS 与未执行 FILTER 的 . 接入。失败的 FILTER 与不支持的位点用于导入审计。样本 FT 过滤、./. 和部分缺测保留。只有显式 GT 0/0 记为纯合 REF。
  REF 由数据生产端对照 FASTA。浏览器核对已登记 REF，未知位点依赖导入者提供的组装和 REF。只能唯一定位到参考基因的记录进入位点表。

PAV 与分类表型 / Optional data
  pav.tsv: pav_id gene_id source_gene_id source_id states
  每行一个 PAV 对象。states 与 samples.tsv 顺序一一对应：1 存在、0 缺失、. 未判定、- 未覆盖。gene_id 可留空，保留原始 pan gene ID。追加或重排样本时须一起更新 states。
  片段 PAV 可追加 event_type, length_change_bp, chr, position, ref, alt, source_record_id。INS 的纯合 ALT 表示片段存在，DEL 的纯合 ALT 表示片段缺失；纯合 REF 含义相反。杂合、部分缺失、过滤和其他 ALT 为未判定；缺少 VCF 记录无法判断。片段记录与基因 PAV 的对象各自独立。
  pav_summary.tsv: pav_id gene_id source_gene_id source_id population present denominator
  原出版物的群体汇总有自己的固定分母，界面按来源显示。汇总表无法反推逐材料调用。
  descriptors.tsv: sample_id descriptor_id descriptor value_code value_label site crop_year dictionary_id source_id source_record_id
  保存分类表型的原始代码及定义。已有字典或季节字段按原表保留。定量分析读取 environments 和 phenotypes。
  体检 PAV TXT: sample_id gene_id source_gene_id status method source。status 使用 present、absent 或 unknown。三种输入使用同一材料 ID。

溯源档案 / Provenance
  manifest.provenance 的 schema 为 RiceFlux provenance 1.0。附加可选表时，source_id 对应 sources 中的唯一 id。
  每条来源记录 role、release、citation 和 method。可附 DOI、HTTPS URL、assembly、license 及 files[].name / sha256。
  variants 可通过 source_id、source_record_id 追查原位点，environments 可通过 source_id 溯源试验和指标。
  接口可同次导入 provenance.json。档案的 coverage、transformation 和 gaps 记录适用范围、转换与待核项。

样本名单 / Sample selection
在侧栏“导入样本名单”粘贴或选 TXT/TSV。可一行一个原编号，或带 sample_id（也接受导出的 source_sample_id）和可选 dataset_id 两列。重复合并。同号跨数据集时指定 dataset_id。预览匹配状态，再应用匹配材料。Excel 导入编号时设单元格为文本。

统计与输出 / Statistics and export
AF 按有效等位计数，ALT 分频逐一报告。Missing = 缺失等位数 / 预期等位数。MAF = 第二常见等位频率。部分缺失中的有效等位进入 AF，组合只纳入所选位点均完整的材料。未分相调用保留基因型组合。ALT 剂量 LD 以所选的单个 ALT 为准。
组间表型检验按数据集、指标、地点和年份分别计算。至少两个组各有 5 份有效值才估计。提供 Welch ANOVA、Kruskal–Wallis、样本数、P 值及视图内 Holm 值。等级指标使用秩检验。下载用 tests.txt 和 groups.txt 保存组别定义、分母、比较族、结果及状态。结果用于探索性比较。
下载结果为 UTF-8 制表符分隔 TXT。解压分析 ZIP 后可直接打开 TXT，在 Excel 导入时将编号指定为文本。源数据 ZIP 使用其原清单声明的文件名。

静态发布 / Static deployment
纯静态 HTTP。将包放进 datasets/，在 index.tsv 登记 id、name、version、manifest。打开页面时读取首个内置数据集，其余按选择加载。
