# RiceFlux 部署与查询

公开面板与私域面板使用同一套网页、查询服务和 CLI。网页使用原生 HTML、CSS 和 JavaScript，本机预览用 Python 3 标准库。长期部署和 BAM 体检见 [服务器部署](DEPLOY.md)。

从同时具备公开 `docs/` 资源和部署 `data/` 的仓库根目录运行。

```sh
python3 riceflux.py serve
```

浏览器打开 `http://127.0.0.1:8644/`。部署包的 `data/` 包含 RiceAtlas、RiceNavi、3K Rice Genomes 的版本化原始输入表、已核对的文献对照、[5,000 基因精简结果](PUBLIC_SCAN.md)和来源清单。查询基因后可展开原始分型与实测表型。服务只按需读取选定面板，支持按确切材料编号和试验端点筛选。多人使用时由私域现有的 HTTPS 与认证代理转发到回环服务。

`data/private/panels.json` 可在同一入口登记另外的私域面板。也可用 `python3 riceflux.py --private-data /path/to/private serve`。私域目录采用 `RiceFlux deployment panels 1.0` 清单，面板项登记 `id`、目录内相对 `file`、文件 `sha256`、`scope: private` 和 `display_name`。源包使用 Tables 1.0–1.3 的五表 ZIP，面板 ID 在同一部署中须唯一。材料编号按面板来源精确匹配。

```sh
python3 riceflux.py panels
python3 riceflux.py genes --query GS3
python3 riceflux.py panel-data --panel rice3k --gene Os03g0407400 --limit 10
python3 riceflux.py report Os03g0407400
```

部署数据可通过 `--data-dir` 指向单独位置。历史命令 `python3 private_deploy/server.py --database /path/to/riceflux.sqlite serve` 仍可直接读取原证据 SQLite。补齐原表及扫描库时，可在该命令上同时给出 `--data-dir`，或使用统一入口。

## 本地生成结果

计算在本地使用 Python 3.11 及以上版本、NumPy 和 SciPy，并复用仓库原有的 Welch、置信区间和 Holm 计算。生成结果时使用已验收的面板包和当前公开证据目录。以下命令在 GitHub 分支的仓库根目录运行。

```sh
python3 private_deploy/freeze_plan.py --public public --baseline scripts/panel-evidence-plan.json --output /path/to/plan.json
python3 private_deploy/prepare_release.py --source /path/to/verified_panel_release \
  --plan /path/to/plan.json --evaluator scripts/evaluate-panel-evidence.py --out /path/to/new_run
```

本地运行目录保存样本级配对、计算表、哈希和验收回执。部署包把已验收的 `publication/riceflux.sqlite`、精简结果库和三套面板数据放在同一 `data/` 目录。GitHub 同步框架、公开来源和聚合结果，完整的部署数据随本机包提供。
