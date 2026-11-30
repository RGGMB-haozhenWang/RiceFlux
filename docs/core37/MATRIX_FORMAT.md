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
