# RiceFlux

[统一部署和 Python 查询](private_deploy/README.md) · [公开面板结果与来源](public_scan/README.md)

仓库根目录的 `riceflux.py` 读取同目录 `data/`，用于本机或私域部署。部署数据包预装三套公开面板，可追加私域面板。

[Core 37 材料体检演示](https://rggmb-haozhenwang.github.io/RiceFlux/core37/) · [组件和私有部署](core37/README.md)

[基因分析](https://rggmb-haozhenwang.github.io/RiceFlux/) · [育种工作台](https://rggmb-haozhenwang.github.io/RiceFlux/?view=breeder) · [变更日志](CHANGELOG.md)

RiceFlux 用水稻先验、分型、试验表型和文献证据比较基因与材料。

- 基因分析可按名称、MSU 或 RAP 查询，选择位点、数据集和试验，比较表型与群体频率。
- 育种工作台可选择多份材料，按染色体查找基因，核对材料携带的文献优势型及对应证据。
- D1 为 RiceAtlas 6044，D2 为 RiceNavi 404，D3 为 3K Rice Genomes。数据版本和溯源可从页面的数据接口查看。

[性状方向表](docs/formats/function-review/effect_direction.txt) · [RiceNavi ALT 核对](docs/formats/function-review/ricenavi_alt_audit.txt) · [先验核对索引](docs/formats/function-review/prior_function_index.txt) · [基因方向覆盖](docs/formats/function-review/gene_direction_coverage.txt) · [复杂先验](docs/formats/function-review/complex_priors.txt)

## 输入

使用 UTF-8 制表符 TXT 或 TSV。新版分型包使用 `RiceFlux tables 1.3`，以 MSU7 基因 ID 和 IRGSP-1.0 正链位点为主键。RAP、基因名和原始检测编号保留在对照表等来源字段。六列观测表可导入「编号、性状、基因、染色体、基因型、表型」，多位点或多试验时补充位点或试验编号。 [输入说明](public/datasets/README.txt) · [本体契约](public/formats/dataset-intake.json)

用 `npm run query -- --help` 查询数据集、位点、表型和单倍型证据。命令行可校验新数据集的标准输入包，也可读取通过 `--release` 指定的本地证据版本。[命令行使用说明](docs-query.md)

## 开发与发布

```sh
npm ci
npm test
npm run build:packed -- /path/to/new-site --datasets=/path/to/staged/datasets
python3 -m http.server 4173 --bind 127.0.0.1 --directory /path/to/new-site
```

当前三个公开面板可用 `npm run build:pages -- /path/to/new-site` 重建。该命令在同卷临时目录完成后生成指定的新目录。开发预览 `npm run build` 写入 `dist/`。发布前核对数据索引、公开组件白名单、README 下载和变更日志。 [技术说明](docs-reference.md)

## 数据下载

[扩展先验 TSV.gz](docs/formats/prior_expanded.tsv.gz) · [克隆基因注释 TSV.gz](docs/datasets/cloned_catalog/genes.tsv.gz)
