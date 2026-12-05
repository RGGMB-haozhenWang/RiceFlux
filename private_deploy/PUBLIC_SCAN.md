# RiceFlux 5,000 基因公开结果

公开目录提供一个 SQLite 文件、来源与使用条款、计算和发布清单。数据库保留 5,000 个基因的参考坐标，以及 RiceAtlas、RiceNavi、3K Rice Genomes 的逐基因覆盖与统计摘要。

## 查看结果

下载 `riceflux_public.sqlite`，在本目录使用 Python 标准库。

```sh
python3 scan_reader.py --scan /path/to/riceflux_public.sqlite overview
python3 scan_reader.py --scan /path/to/riceflux_public.sqlite gene --id Os03g0407400 --panel rice3k --mode locus_effects
python3 server.py --database /path/to/riceflux.sqlite serve --scan /path/to/riceflux_public.sqlite
```

最后一行把公开结果接到既有 RiceFlux 网页。框架和问题对应的计算结果在同一 GitHub 分支。上游来源及引用列在公开目录的 `sources.json`。

## 详情如何筛选

- 可展开的结果需要两种分型各至少 5 份配对样本，并达到原分析中的 BH 校正阈值 0.05。原模型使用每型至少 10 份的估计门槛。摘要保留可用位点、已检验结果、显著结果和精选记录的计数。
- 有公开来源记录的基因，每个面板、性状和分析从显著结果中保留一条代表记录。优先比较校正 P 值，再比较原始 P 值和较小分型组的样本数。
- 功能证据待补的基因保留坐标和摘要，每个面板最多列一条待核信号。来源记录的功能信息和面板关联各有独立证据来源。
- RiceNavi 当前面板保留分型覆盖，配对的实测表型端点数为 0。

全量输出保留在本机。全量分析按面板和试验分别估计来源组固定截距的常见型效应，并按面板、端点和分析层做 BH 校正。区域为 CDS、按转录方向定义的上游 2 kb 和联合定义。精简目录沿用全量检验的效应与校正 P 值，结果适用于探索性关联。
