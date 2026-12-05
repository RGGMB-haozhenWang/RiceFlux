# RiceFlux

[公开工作台](https://rggmb-haozhenwang.github.io/RiceFlux/) · [服务器部署](private_deploy/DEPLOY.md) · [公开面板计算结果与来源](public_scan/20261205_5000/README.md) · [Core37 矩阵演示](https://rggmb-haozhenwang.github.io/RiceFlux/core37/)

- **基因查询**按基因名、MSU 或 RAP ID 查看功能、已整理的 Hap 方向和公开群体效应。RiceAtlas、RiceNavi、3K Rice Genomes 各自保留分型覆盖、样本量和显著性。
- **材料体检**按核心基因集查看指定材料携带的 Hap、参考状态和无法判定项。点开可核对 BAM 目标区段的 SNP/InDel，并下载材料报告。

公开演示和私域部署共用 HTML、CSS 和原生 JavaScript。Python 提供服务、查询 CLI 和 BAM 体检入口。私域服务同时加载公开数据和本地私域数据。

~~~sh
python3 riceflux.py --help
python3 riceflux.py serve
python3 private_deploy/publish_pages.py --out-dir /path/to/new-public-site
~~~

[查询与数据格式](private_deploy/README.md) · [变更日志](CHANGELOG.md)
