# RiceFlux

[公开工作台](https://rggmb-haozhenwang.github.io/RiceFlux/) · [服务器部署](private_deploy/DEPLOY.md) · [公开面板计算结果与来源](public_scan/20261205_5000/README.md) · [Core37 矩阵演示](https://rggmb-haozhenwang.github.io/RiceFlux/core37/)

原版工作台保留**基因分析、育种工作台和材料比较**。工具栏新增两个入口。

- **数据查询**随原版当前基因打开，查看文献方向和 RiceAtlas、RiceNavi、3K Rice Genomes 的预计算证据。在私域服务中，还可按数据集查询已注册的公开和私域原始分型及表型。
- **材料体检**按核心基因集查看 Hap 携带状态和分级证据，可展开 BAM 区段变异并导出报告。RiceAtlas 的 GS3 实测记录可用于核对分型和表型是否正确配对。

公开和私域从同一个原版首页进入。发布和服务使用 Python，新增工具使用浏览器原生 JavaScript。原版浏览器资产随仓库提供，部署无需 Node 或 npm。

~~~sh
python3 riceflux.py --help
python3 riceflux.py serve
python3 private_deploy/publish_pages.py --out-dir /path/to/new-public-site
~~~

[查询与数据格式](private_deploy/README.md) · [变更日志](CHANGELOG.md)

[V2 本体证据与查询](docs/formats/ontology/v2/README.txt) · [V1 复核](docs/formats/ontology/v1/README.txt)
