RiceFlux V2 本体证据

从原版工作台搜索 ALK，再打开「数据查询 → V2 本体证据」。
网页、TSV 和 Python 查询共用 evidence_id。TSV 和 JSON 的 workbench_path 可从同一站点打开对应的证据。
例如 RFV2:ALK:alk_three_site_1:gelatinization_temperature 对应 ALKᵃ 的原文糊化峰温证据。

查询（在 RiceFlux 仓库根目录）
python3 riceflux.py evidence --gene ALK
python3 riceflux.py evidence --evidence-id RFV2:ALK:alk_three_site_1:gelatinization_temperature
python3 riceflux.py evidence --gene ALK --format tsv

Python 服务提供 GET /api/ontology/evidence，传 gene 或 evidence_id，可选 format=tsv。
GitHub Pages 提供 evidence.json 和 evidence.tsv 静态下载。
definition_id 和 definition_iri_v1 可追溯到 V1 的文献型定义。components 按文献顺序保留坐标和等位。
首批包含 ALKᵃ、ALKᵇ、ALKᶜ 三条公开文献证据。本文献记录不代表当前群体中的表型效应或材料实测。
