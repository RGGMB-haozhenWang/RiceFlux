# RiceFlux 私域查询

公共面板的 [5,000 基因结果和查询说明](PUBLIC_SCAN.md) 可独立下载和使用。

网页使用原生 HTML、CSS 与 JavaScript。查询服务和 CLI 使用 Python 3 标准库。服务器需要此目录与一份验收后的 `riceflux.sqlite`。

从本说明所在目录运行。

```sh
python3 server.py --database /path/to/riceflux.sqlite serve
```

浏览器打开 `http://127.0.0.1:8644/`。多人使用时可由私域现有的 HTTPS 与认证代理转发到回环服务。每次更新将数据库放在新的版本目录，通过版本路径启动服务。网页和 TSV 共用该数据库。

要同时显示已下载的 5,000 基因公开结果，可在 `serve` 后加 `--scan /path/to/riceflux_public.sqlite`。选择基因后按需载入公开面板的摘要和代表信号。

```sh
python3 server.py --database /path/to/riceflux.sqlite panels
python3 server.py --database /path/to/riceflux.sqlite genes --query GS3
python3 server.py --database /path/to/riceflux.sqlite gene Os03g0407400
python3 server.py --database /path/to/riceflux.sqlite report Os03g0407400
```

数据库登记 RiceAtlas、RiceNavi 与 3K Rice Genomes 的实际版本。效应表保留目标型、对照型、原始来源组、试验、配对人数、原单位效应、区间和校正 P 值。未覆盖、无可配对表型及不可估计的对照可从页面及报告追溯。

## 本地生成结果

计算在本地使用 Python 3.11 及以上版本、NumPy 和 SciPy，并复用仓库原有的 Welch、置信区间和 Holm 计算。生成结果时使用已验收的面板包和当前公开证据目录。以下命令在 GitHub 分支的仓库根目录运行。

```sh
python3 private_deploy/freeze_plan.py --public public --baseline scripts/panel-evidence-plan.json --output /path/to/plan.json
python3 private_deploy/prepare_release.py --source /path/to/verified_panel_release \
  --plan /path/to/plan.json --evaluator scripts/evaluate-panel-evidence.py --out /path/to/new_run
```

本地运行目录保存样本级配对、计算表、哈希和验收回执。供服务器使用的文件是 `publication/riceflux.sqlite`，GitHub 分支用于同步框架代码。将数据库置于静态页面目录之外，用 `--database` 指向它。
