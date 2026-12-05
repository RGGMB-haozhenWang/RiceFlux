# 长期部署 RiceFlux

生产查询进程用 Waitress 运行。BAM 计算由独立的 Python CLI 提交，网页读取登记结果。

## 数据目录

- 代码及仓库自带的公开 docs/ 资源放入同一个版本目录。示例中的 /opt/riceflux/current 指向当前版本。
- /srv/riceflux/public 放部署包的公开数据，包含 panels.json、panels/、riceflux.sqlite 和 riceflux_public.sqlite。三套公开面板共用一个查询入口。
- /srv/riceflux/private 放本地面板、core_sets.json 及 material_health.sqlite。服务进程读取数据，导入账号有私域目录写权限。
- 对外静态页面和私域服务器共用原版界面和工具入口。公开快照来自仓库的精简 SQLite 和 Hap 方向表；私域服务从本机登记的数据读取明细。

## Linux 服务

~~~sh
python3 -m venv /opt/riceflux/venv
/opt/riceflux/venv/bin/python -m pip install waitress==3.0.2
~~~

将 [systemd 服务](deploy/riceflux.service) 的路径和账号与主机配置对齐，安装后启用。服务绑定 127.0.0.1:8644，经现有 HTTPS 和认证代理转发。应用访问日志省略材料查询字符串。

~~~sh
sudo systemctl enable --now riceflux.service
curl --fail http://127.0.0.1:8644/healthz
sudo journalctl -u riceflux.service
~~~

升级前可在备用本机端口核对新版本的面板、基因报告和材料查询。切换 current 后重启服务。回退时将 current 指回上一个代码版本。材料结果保存在独立 SQLite 中，同一材料和基因集可保留多个计算批次。备份用 SQLite 在线备份，或在停止导入后复制数据库。

## 材料体检

需要坐标排序的 BAM 及索引、同一参考的 FASTA 及 FAI、samtools 和 bcftools。基因表支持 gene_id、chrom、start_1based、end_1based、strand；只有 ID 时可加传同一组装的 GFF3。默认调用基因体和沿链方向的上游 2 kb，--intervals 可逐基因替换该区间。

~~~sh
python3 riceflux.py --private-data /srv/riceflux/private bam-check \
  --bam sample.bam --reference rice.fa --assembly IRGSP-1.0 \
  --genes core37.tsv --core-set core37 --haplotypes haplotypes.tsv \
  --output sample.report.json --register
~~~

已完成的报告也可用 material-import 登记。参考状态要求明确且通过质控的 0/0 调用。BAM 目标区段记录和区域 VCF 对每个字面 ALT 采用相同边界，1–49 bp 的锚定长度变化登记为短 InDel，≥50 bp 的锚定变化单列为片段 PAV。报告保留原始 ALT 编号，只有通过调用质控的明确纯合 REF 或该事件纯合 ALT 可判定片段状态。BAM 结果只覆盖命中的目标区段及可观测的字面事件。多个杂合位点缺少可判定相位时，相关 Hap 保留为未知。

Hap 规范表每个定义位点一行，使用 gene_id、haplotype、assembly、chrom、position、ref、allele。可附 trait、function、direction、source、citation。私域工作表按其实际 Hap 定义整理后导入。深度、GQ 和 QUAL 参数可通过 CLI 调整，并写入报告溯源。

### RiceAtlas 参照和证据等级

在材料体检中选择 RiceAtlas 的 GS3 参照。页面按材料编号读取已经发布的 2026-11-20.1 版分型和表型，用于核对参考型、纯合携带、杂合携带和缺测的显示。每份材料保留来源调用和试验端点。逐样本独立检测与质量认证仍以相应实验或测序质控记录为准。

材料报告的每个基因可登记 `evidence_items`。每项包含 `type`、`scope`、`finding`、`source`，可附 `url`。界面与 TSV 分级显示以下证据。

- 高 · `literature_genotype`，限于 `functional_event_definition`，表示已有文献验证并完成身份核对的功能等位定义。
- 中 · `phenotype`，表示有记录的表型证据，保留材料、性状与环境等适用范围。
- 低 · `inference`，表示代理或模型推断，保留推断方法和适用范围。

等级属于各条证据。材料的携带状态和调用质量另列。缺测保留为未知，缺少证据等级时显示未分级。

页面和报告使用易读的分型来源名称。已发布的数据包及机器接口继续接受既有来源编码。分型平台以数据集的测定说明为准。

core_sets.json 可单独登记私域核心基因清单。同一站点可以加载 Core37 和其他私域基因集。240 基因清单可以先登记，无需事先提交材料体检报告。

~~~json
{
  "schema": "riceflux.core-sets.v1",
  "core_sets": [
    {
      "id": "core37",
      "name": "Core37",
      "genes": [{"gene_id": "GENE_ID", "name": "基因名"}]
    }
  ]
}
~~~
