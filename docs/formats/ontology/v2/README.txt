RiceFlux V2 本体证据

在原版工作台选择基因，再打开「数据查询 → V2 本体证据」。
网页、TSV 和 Python 查询使用同一 evidence_id。workbench_path 可从同站点打开对应的网页证据。
已发布的 ALK ID 继续使用，例如 RFV2:ALK:alk_three_site_1:gelatinization_temperature。

证据与覆盖
evidence.json / evidence.tsv 收录公开基因轴内具备明确等位定义和事件级来源的记录。
有原文效应记录时按定义、性状与来源对应；只有定义时保留有序位点、等位和来源。
覆盖表 coverage.tsv 和 coverage.json.gz 列出公开轴的全部基因及各自的资料类别。
available：已登记 V2 证据。
definition_missing：已有相关记录，缺可核对的事件或完整等位定义。
source_missing：已有定义，缺可归属同一事件的来源。
not_documented：本次发布的资料未登记可用的事件或功能记录。
覆盖缺口不生成 evidence_id。基因层功能和公开群体结果仍可在原入口查看。
definition_id 是记录引用的定义 ID。新目录的 definition_aliases 保留来源 ID，provenance 保留来源文件和哈希，非空 definition_iri_v1 指向已核对的 V1 定义。

查询（在 RiceFlux 仓库根目录）
python3 riceflux.py evidence --gene ALK
python3 riceflux.py evidence --evidence-id RFV2:ALK:alk_three_site_1:gelatinization_temperature
python3 riceflux.py evidence --gene ALK --format tsv
python3 riceflux.py evidence --gene LOC_Os01g01150 --format coverage-tsv

Python 服务提供 GET /api/ontology/evidence，传 gene 或 evidence_id，可选 format=tsv 或 format=coverage-tsv。
命中轴内缺口时，JSON 返回 coverage 及空 evidence。格式 tsv 下载证据行，coverage-tsv 下载覆盖状态。
同名基因有歧义时使用稳定基因 ID。GitHub Pages 可直接下载上述静态文件。

重建公开目录
python3 ontology_v2/build_catalog.py --public docs
python3 ontology_v2/build_catalog.py --public docs --check
