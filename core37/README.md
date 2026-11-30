# RiceFlux Core 37

材料 × 标记工作台。首页用一张热图总览分型，点击列名查区段和文献，点击材料或格子查原始分型、表型和证据。可以分别多选材料与基因。

[公开演示](https://rggmb-haozhenwang.github.io/RiceFlux/core37/)使用合成材料及标记。私有部署目录使用同一套界面和数据接口。

## VCF 和基因 ID

[输入格式和虚拟数据](INPUT_FORMAT.md)提供浏览器导入和标准展示包两条路径。基因只有 ID 时可配套同组装 GFF3。

## 私有部署

将交付的私有站点目录复制到自己的受控静态服务器，使用目录中的 `index.html` 作为入口。`local-data/` 与入口文件同级。私有访问由托管服务器管理。仅供本机使用时，在站点目录运行：

> python3 -m http.server 8790 --bind 127.0.0.1

浏览器打开 [本机工作台](http://127.0.0.1:8790/)。可直接使用近期 Chrome、Edge 或 Safari。

## 重建数据

在仓库根目录运行下列命令。目录和值来自自己的数据包，准备脚本核对冻结收据及样本轴。先移存同名旧目录以保留版本。

> python3 core37/prepare_data.py --core-run "$CORE_REGION_RUN" --region-run "$VERIFIED_SEARCH_RUN"
>
> python3 core37/prepare_matrix.py --call-run "$PANEL_CALL_RUN" --pheno-3k "$PANEL_3K_PHENOTYPE_DIR" --rules "$DIRECTION_RULES_TXT"

方向文件为 UTF-8 制表符文本，列为 `goal_id goal_label marker_id allele direction source context`。空的 `goal_id` 作为有证据的默认方向。其他规则随育种目标启用，方向值为 `favourable` 或 `unfavourable`。规则只匹配同一标记的完整识别状态和精确等位。缺失、部分组成和代理调用保留其状态。

矩阵 `local-data/matrix/index.json` 记录面板、列顺序、方向规则与明细分块大小。各面板的 `axis.json.gz` 保存材料标识、群体、分型字典和观测字段。定位到材料后再读取对应的 `r<N>.json.gz`，展示原始分型与实测值。详见 [本体定义](CONTEXT.md) 和 [矩阵接口](MATRIX_FORMAT.md)。

## 公开组件

`node core37/build_public.mjs` 从公开文件白名单生成 `docs/core37/`。公开目录包含合成演示及相同的材料热图组件。使用 `node --test core37/model.test.mjs` 验证本体连接、分型规则和筛选行为。
