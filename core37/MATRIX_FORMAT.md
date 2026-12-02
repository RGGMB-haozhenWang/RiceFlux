# 材料矩阵接口 v1

行键为 `(panel_id, accession_id)`。各面板独立，即便材料名相同也保留各自的编号及调用来源。列键使用核心标记 ID，顺序与区段和证据目录一致。

| 文件 | 字段或排列 |
|---|---|
| `index.json` | `schema` 为 1，`markerIds` 为有序列 ID，`panels` 每项为 `id, slug, name, samples`，另有 `blockSize, rules, version` |
| `<slug>/axis.json.gz` | `dictionary` 每项为 `[call_status, allele]`。 `materials` 每项为 `[accession_id, original_name, group, verified_name_zh, call_codes]`。 `call_codes` 逐列指向字典的零基下标 |
| 同轴的 `phenotypes` | 每项为 `[endpoint_id, trait, site, year, unit, source]` |
| `<slug>/r<N>.json.gz` | 每项为 `[accession_id, raw_component_calls, measured_values]`。原始组成对齐列序， `measured_values` 的每项是 `[phenotype_index, value]`。N 为零基材料位置除以 `blockSize` 的整数部分 |
| `provenance.json` | 记录冻结版、输入及输出 SHA256、材料数和分型记录数 |

表型按本源样本 ID 连接，保留地点、年份和测定口径。缺失不计作实测。数据集中不存在的字段保持未登记。方向规则带性状目标、原文来源和适用条件，用于按目标解释已识别等位。原始分型与文献方向可以分别导出核对。

## VCF 展示包完整性与版本

VCF 导入展示包由 `pack_vcf.mjs` 生成，与冻结的 Core 37 私有矩阵分开读取。浏览器 `intake.html?dataset=<目录名>` 经 `vcf-pack-reader.mjs` 先读取 `provenance.json`，校验 `catalog.json` 和 `index.json` 的 SHA-256、组装、基因列序、材料数、VCF 规则版本和完整分片清单，然后才建立展示。材料轴和明细分片按需读取并校验哈希；明细行 ID、长度和列宽须对应轴。失败请求不缓存，可重试；新文件/包开始读取时清除旧展示，异步旧请求不能覆盖新结果。

- `catalog.json` 和 `index.json` 保留 schema 1；VCF index 接受 `version=vcf-input-v1` 和 `vcf-input-v2`，仅有 `vcf` 面板及空方向规则，不把区域 ALT/REF 调用解释为有利方向。读取历史 v1 包时显示记录级跨度及混合 ALT 归属需重建核对的提示；新转换器产生 v2。
- 新 `provenance.json` 使用 schema 2。`outputs` 仍为落盘字节 SHA-256，gzip 文件绑定压缩字节；`decoded_outputs` 另外绑定解压后的 UTF-8 JSON 字节（未压缩文件两者相同）。`reference, samples, genes, mapped` 与目录/索引交叉核对。`catalog.warnings` 为可选字符串数组，保留转换器的边界提示并在导入状态中展示；缺省按无提示兼容。
- 旧 schema 1 provenance 支持不带 HTTP `Content-Encoding` 的普通静态托管，直接核验原 gzip 字节。若托管层透明解压，schema 2 用 `decoded_outputs` 校验；schema 1 即使附带 `decoded_outputs` 也不采信，明确失败并提示移除 `Content-Encoding` 或重建包，不绕过校验。
- SHA-256 需要浏览器安全上下文（HTTPS 或 localhost / 127.0.0.1）；普通 HTTP 非安全上下文明确提示，禁止静默关闭校验。传输和解压后的每个文件均限 24 MiB，输入 JSON、字典和轴仍需通过结构检查。

provenance 是当前加载固定的完整性锚点，可发现混版/损坏；其自身与内容同时被替换时不能提供来源认证。更新需整体重建并整体替换展示包，刷新重新加载 provenance 后才采用新代次。加载期间发生分片更新将校验失败，恢复对应文件后可重试；失败不改变已固定的索引与哈希。此边界不改变 `health.mjs` 的冻结 Core 37 私有矩阵接口。


### 打包发布与失败恢复

`pack_vcf.mjs` 对每个输出（包括 provenance）在写入前检查 JSON 解压字节及落盘字节均不超过 24 MiB；输入未超限不保证展开后的展示包文件未超限，超限需缩小基因、材料或记录范围后重建。

CLI 在目标同级创建独占 `<目标>.lock`（记录 `pid, created, output`）和随机 `<目标>.partial-*` 目录。全部文件成功写入后，再检查目标不存在并以同文件系统 rename 发布。已有目标无论为空目录、完整包或符号链接均拒绝覆盖。正常失败保留 partial 并在 stderr 报出路径，释放自身锁；随后可用相同目标名重试，旧 partial 不作为检查点、不自动删除。成功时只保留最终目录和既有失败证据。

进程崩溃/强制终止可能留下锁。遇到已有锁不会自动抢占：先读锁中的 PID、创建时间和目标，使用 `ps -p <pid> -o pid,lstart,command` 核对任务归属；须确认对应打包进程已退出且没有同目标活动任务，再移除**该目标的**残留锁并重新完整执行。保留 partial 作证据。若 PID 已被复用，不能仅凭 PID 存在判定任务仍运行或向它发信号；核对启动时间和命令。CLI 锁只协调使用此入口的发布者；输出路径不应同时由其他工具改写。Node 的跨平台 rename 没有 `RENAME_NOREPLACE`，外部非合作进程在最终检查与 rename 之间创建空目标目录的竞态未被此锁消除。
