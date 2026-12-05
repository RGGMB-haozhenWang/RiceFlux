"use strict";

window.mountRiceFluxTools = (root, { onViewChange = () => {} } = {}) => {
  const byId = (id) => root.getElementById(id);
  const staticMode = document.querySelector('meta[name="riceflux-mode"]')?.content === "static";
  const state = { panels: [], selected: new Set(), gene: null, scan: null, rawPanels: null, materials: null, material: null, scans: {} };
  const panelNames = { rice6044: "RiceAtlas", ricenavi404: "RiceNavi", rice3k: "3K Rice Genomes" };
  let snapshotIndex;
  let materialRequest;
  let materialIndexRequest;
  let materialFilterTimer;
  const geneSnapshots = new Map();
  const reportURLs = new Map();
  let searchRequest;
  let geneRequest;
  let ontologyRequest;
  let ontologyRecords;
  let ontologyCoverage;
  let ontologyCoverageMessage = "";
  let ontologyCoverageError = false;
  let scanRequest;
  let rawRequest;
  let rawPanelsLoading = false;
  let dataReady;
  let materialsReady;
  let openSequence = 0;
  const labels = {
    documented_prior: "有功能文献",
    function_pending: "功能证据待整理",
    has_association_results: "已计算表型关联",
    not_estimable: "不可估计",
    site_unavailable: "未接入位点",
    no_compatible_phenotypes: "缺少可配对表型",
    no_frozen_contrast: "未登记明确对照",
    no_sites_in_panel: "群体未收录位点",
    no_paired_phenotype_endpoints: "缺少可配对表型",
    site_and_endpoint_inventory: "已有位点及表型端点",
    favourable: "支持目标方向",
    unfavourable: "效应方向相反",
    uncertain: "未达校正阈值",
    association: "显著关联（未预设方向）",
    definition_unresolved: "面板分型未覆盖完整定义",
    definition_unresolved_and_phenotype_unavailable: "分型定义未覆盖，且缺少可配对表型",
    compatible_phenotype_unavailable: "缺少可配对表型",
    no_measurements_in_group: "组内没有实测",
    one_or_both_haplotypes_unobserved: "一组或两组未观察到",
    fewer_than_minimum_per_haplotype: "配对样本数低于门槛",
    zero_sampling_variance: "两组采样方差均为零"
  };

  function node(tag, text, className) {
    const element = document.createElement(tag);
    if (text !== undefined) element.textContent = display(text);
    if (className) element.className = className;
    return element;
  }

  function display(value) {
    return value === null || value === undefined || value === "" ? "未提供" : String(value);
  }

  function statusLabel(value) {
    return Object.hasOwn(labels, value) ? labels[value] : display(value);
  }

  const callSources = {
    G_chip: "观测分型",
    G_projected: "投影或代理分型",
    G_direct: "目标位点直接检测（来源声明）",
    G_mixed: "混合来源",
    G_none: "仅表型",
    "BAM_sequence_call; not a target-event laboratory validation": "BAM 测序分型",
  };

  function reportField(key, value) {
    return ["genotype_evidence", "evidence"].includes(key) && typeof value === "string" && Object.hasOwn(callSources, value)
      ? callSources[value] : value;
  }

  function status(id, message, error = false) {
    const element = byId(id);
    element.textContent = message;
    element.classList.toggle("error", error);
  }

  async function jsonFile(path, signal) {
    const response = await fetch(path, { signal, credentials: "same-origin", headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`数据返回 HTTP ${response.status}，请检查服务或发布快照。`);
    return response.json();
  }

  async function gzipJSON(path) {
    const response = await fetch(path, { credentials: "same-origin" });
    if (!response.ok) throw Object.assign(new Error("无法读取公开数据分片。"), { status: response.status });
    return new Response(response.body.pipeThrough(new DecompressionStream("gzip"))).json();
  }

  function indexSnapshot() {
    if (!snapshotIndex) snapshotIndex = gzipJSON("./snapshot/index.json.gz").catch((error) => { snapshotIndex = null; throw error; });
    return snapshotIndex;
  }

  async function geneSnapshot(id) {
    const index = await indexSnapshot();
    const gene = index.genes.find((entry) => entry.id === id);
    if (!gene) throw new Error("公开快照中没有该基因。");
    if (!Number.isInteger(gene.shard) || gene.shard < 0) throw new Error("公开快照缺少基因分片。");
    const shard = gene.shard;
    if (!geneSnapshots.has(shard)) {
      if (geneSnapshots.size >= 8) geneSnapshots.delete(geneSnapshots.keys().next().value);
      geneSnapshots.set(shard, gzipJSON("./snapshot/genes/" + shard + ".json.gz").catch((error) => {
        geneSnapshots.delete(shard);
        throw error;
      }));
    }
    const entry = (await geneSnapshots.get(shard))[id];
    if (!entry) throw new Error("基因分片与索引不匹配。");
    return entry;
  }

  async function request(path, signal) {
    const route = new URL(path, location.href);
    if (route.pathname === "/api/materials" || route.pathname === "/api/material") {
      const atlas = await import("./riceatlas_health.js");
      const core = route.searchParams.get("core_set");
      if (route.pathname === "/api/material") {
        if (core === atlas.coreSetId) {
          const result = await atlas.report(route.searchParams.get("sample_id"));
          if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
          return result;
        }
        if (staticMode) throw new Error("公开发布未收录此材料。");
        return jsonFile(`.${path}`, signal);
      }
      if (staticMode || core === atlas.coreSetId) return atlas.catalog;
      const registered = await jsonFile(`.${path}`, signal);
      if (core) return registered;
      const coreSets = requireArray(registered, "core_sets");
      if (coreSets.some((item) => item.id === atlas.coreSetId)) throw new Error("私域清单与 RiceAtlas 参照 ID 重复。");
      return {
        core_sets: [...atlas.catalog.core_sets, ...coreSets],
        materials: [...atlas.catalog.materials, ...requireArray(registered, "materials")],
      };
    }
    if (!staticMode) return jsonFile(`.${path}`, signal);
    const index = await indexSnapshot();
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    if (route.pathname === "/api/panels") return { panels: index.panels };
    if (route.pathname === "/api/scan") return index.scan || { enabled: false };
    if (route.pathname === "/api/genes") {
      const query = route.searchParams.get("q").toLowerCase();
      return { genes: requireArray(index, "genes").filter((gene) => [gene.id, gene.name, gene.rap, ...(Array.isArray(gene.aliases) ? gene.aliases : [gene.aliases])].some((value) => value && String(value).toLowerCase().includes(query))) };
    }
    if (route.pathname === "/api/gene") return (await geneSnapshot(route.searchParams.get("gene"))).gene;
    if (route.pathname === "/api/scan/gene") {
      const data = await geneSnapshot(route.searchParams.get("gene"));
      const scan = data.scans?.[route.searchParams.get("panel")]?.[route.searchParams.get("mode")];
      if (!scan) throw new Error("发布快照没有保留此群体 / 比较类型。");
      return scan;
    }
    throw new Error("静态发布未提供此项数据。");
  }

  function downloadTSV(id, filename, records) {
    const columns = [...new Set(records.flatMap((row) => Object.keys(row)))];
    const escape = (key, value) => {
      value = reportField(key, value);
      let text = value === null || value === undefined ? "" : typeof value === "object" ? JSON.stringify(value, reportField) : String(value);
      if (/^[=+@-]/.test(text) && typeof value !== "number") text = "'" + text;
      return text.replace(/[\t\r\n]+/g, " ");
    };
    const text = [columns.join("\t"), ...records.map((row) => columns.map((key) => escape(key, row[key])).join("\t"))].join("\n");
    if (reportURLs.has(id)) URL.revokeObjectURL(reportURLs.get(id));
    const url = URL.createObjectURL(new Blob(["\uFEFF", text], { type: "text/tab-separated-values;charset=utf-8" }));
    reportURLs.set(id, url);
    byId(id).href = url;
    byId(id).download = filename.replace(/[^a-zA-Z0-9_.-]/g, "_");
  }

  function updateGeneReport() {
    if (!staticMode || !state.gene) return;
    const data = state.gene;
    const records = [{ record_type: "gene", ...data.gene, release_kind: data.release_kind, report_scope: "published_snapshot_and_loaded_scans" }];
    ["sites", "effects", "coverage"].forEach((key) => data[key].forEach((row) => records.push({ record_type: key, ...row })));
    Object.values(state.scans).forEach((scan) => {
      records.push({ record_type: "scan_metadata", panel: scan.panel, mode: scan.mode, coverage: scan.coverage, summary: scan.summary, results_has_more: scan.results.has_more });
      scan.results.rows.forEach((row) => records.push({ record_type: "scan_effect", panel: scan.panel, mode: scan.mode, ...row }));
      (scan.endpoints || []).forEach((row) => records.push({ record_type: "scan_endpoint", panel: scan.panel, ...row }));
      (scan.regions || []).forEach((row) => records.push({ record_type: "scan_region", panel: scan.panel, ...row }));
      scan.locus_reference.rows.forEach((row) => records.push({ record_type: "scan_locus", panel: scan.panel, ...row }));
      (scan.haplotype_definitions?.rows || []).forEach((row) => records.push({ record_type: "scan_haplotype", panel: scan.panel, ...row }));
    });
    downloadTSV("report-link", `${data.gene.id}_published_report.tsv`, records);
    byId("report-link").hidden = false;
    byId("report-link").textContent = "下载快照与已读取扫描 · TSV";
  }

  function requireArray(data, key) {
    if (!data || !Array.isArray(data[key])) throw new Error(`接口缺少 ${key} 列表，请核对发布包与服务版本。`);
    return data[key];
  }

  async function loadPanels() {
    byId("retry-panels").hidden = true;
    byId("panel-controls").setAttribute("aria-busy", "true");
    status("panel-status", "正在读取群体版本…");
    try {
      const panels = requireArray(await request("/api/panels"), "panels");
      if (panels.some((p) => !p || typeof p.id !== "string" || !p.id || typeof p.name !== "string") || new Set(panels.map((p) => p.id)).size !== panels.length) {
        throw new Error("群体 ID 或名称无效，请核对发布包。");
      }
      state.panels = panels;
      state.selected = new Set(panels.map((p) => p.id));
      const controls = byId("panel-controls");
      controls.replaceChildren();
      panels.forEach((panel) => {
        const label = node("label", undefined, "panel-option");
        const title = node("span", undefined, "panel-label");
        const input = node("input");
        input.type = "checkbox";
        input.checked = true;
        input.addEventListener("change", () => {
          if (input.checked) state.selected.add(panel.id);
          else state.selected.delete(panel.id);
          renderComparison();
        });
        title.append(input, node("span", panelNames[panel.id] || panel.name));
        label.append(title, node("p", `版本 ${display(panel.version)}`, "panel-version"));
        const metrics = node("dl", undefined, "panel-metrics");
        [["样本", panel.samples], ["位点", panel.variants], ["端点", panel.endpoints]].forEach(([name, value]) => {
          if (value === null || value === undefined) return;
          const group = node("div");
          group.append(node("dt", name), node("dd", value));
          metrics.append(group);
        });
        if (metrics.childElementCount) label.append(metrics);
        controls.append(label);
      });
      status("panel-status", panels.length ? "" : "发布包没有登记群体。请检查本机数据配置。");
      byId("search-button").disabled = panels.length === 0;
      if (!panels.length) status("search-status", "暂无可查询的群体。");
      renderComparison();
    } catch (error) {
      status("panel-status", `无法读取群体。${error.message}`, true);
      byId("retry-panels").hidden = false;
    } finally {
      byId("panel-controls").setAttribute("aria-busy", "false");
    }
  }

  async function searchGenes(event) {
    event.preventDefault();
    ++openSequence;
    const query = byId("gene-query").value.trim();
    if (!query) return;
    if (searchRequest) searchRequest.abort();
    const controller = new AbortController();
    searchRequest = controller;
    byId("gene-results").replaceChildren();
    byId("gene-results").setAttribute("aria-busy", "true");
    status("search-status", "正在检索基因…");
    try {
      const genes = requireArray(await request(`/api/genes?q=${encodeURIComponent(query)}`, controller.signal), "genes");
      if (genes.some((gene) => !gene || typeof gene.id !== "string" || !gene.id)) throw new Error("基因列表缺少稳定 ID。");
      if (controller.signal.aborted) return;
      renderGeneMatches(genes);
      status("search-status", genes.length ? `找到 ${genes.length} 个匹配基因，请选择。` : `没有找到“${query}”。请尝试完整基因名或稳定 ID。`);
    } catch (error) {
      if (error.name !== "AbortError") status("search-status", `查询失败。${error.message}`, true);
    } finally {
      if (searchRequest === controller) byId("gene-results").setAttribute("aria-busy", "false");
    }
  }

  function renderGeneMatches(genes) {
    byId("gene-results").replaceChildren();
    genes.forEach((gene) => {
      const item = node("li");
      const button = node("button");
      button.type = "button";
      button.dataset.geneId = gene.id;
      button.setAttribute("aria-pressed", String(state.gene?.gene.id === gene.id));
      button.append(node("span", gene.name || gene.id), node("small", [gene.id, gene.rap].filter(Boolean).join(" · ")));
      button.addEventListener("click", () => { ++openSequence; loadGene(gene); });
      item.append(button);
      byId("gene-results").append(item);
    });
  }

  async function loadGene(gene) {
    if (geneRequest) geneRequest.abort();
    const controller = new AbortController();
    geneRequest = controller;
    state.gene = null;
    state.scans = {};
    resetOntology();
    byId("gene-prior").replaceChildren();
    resetScan();
    resetOriginalData(true);
    byId("gene-section").hidden = false;
    byId("gene-title").textContent = gene.name || gene.id;
    byId("gene-identity").textContent = gene.id;
    byId("gene-function").hidden = true;
    byId("report-link").hidden = true;
    byId("report-link").removeAttribute("href");
    byId("report-link").removeAttribute("download");
    byId("comparison").replaceChildren();
    byId("comparison").setAttribute("aria-busy", "true");
    byId("gene-results").querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(button.dataset.geneId === gene.id)));
    status("gene-status", "正在读取基因证据…");
    try {
      const data = await request(`/api/gene?gene=${encodeURIComponent(gene.id)}`, controller.signal);
      ["sites", "effects", "coverage"].forEach((key) => requireArray(data, key));
      if (!data.gene || data.gene.id !== gene.id) throw new Error("返回的基因 ID 与查询不一致。");
      if ([...data.sites, ...data.effects, ...data.coverage].some((row) => !row || typeof row.panel !== "string")) throw new Error("证据记录缺少群体标识。");
      if (controller.signal.aborted) return;
      state.gene = data;
      resetScan();
      resetOriginalData(true);
      byId("gene-title").textContent = data.gene.name || gene.id;
      byId("gene-identity").textContent = [data.gene.id, data.gene.rap].filter(Boolean).join(" · ");
      if (data.gene.function_status) {
        byId("gene-function").textContent = `功能证据：${statusLabel(data.gene.function_status)}${data.gene.function_source ? ` · 来源 DOI：${data.gene.function_source}` : " · 暂无已整理来源"}`;
        byId("gene-function").hidden = false;
      }
      renderGenePrior(data.gene);
      if (byId("ontology-v2").open) loadOntology();
      byId("report-link").href = `./api/report?gene=${encodeURIComponent(gene.id)}`;
      byId("report-link").hidden = false;
      const unmatched = [...data.sites, ...data.effects, ...data.coverage].filter((row) => !state.panels.some((p) => row.panel === p.id || row.panel === p.name)).length;
      if (data.release_kind === "shortlist") {
        byId("report-link").hidden = true;
        status("gene-status", "");
      } else status("gene-status", unmatched ? `${unmatched} 条记录的群体未登记，页面无法归组；完整报告仍保留服务返回的记录。` : `已读取 ${data.sites.length} 条位点记录与 ${data.effects.length} 条效应记录。`, unmatched > 0);
      updateGeneReport();
      renderComparison();
      if (data.release_kind === "shortlist" && state.scan) loadPublicScan();
    } catch (error) {
      if (error.name !== "AbortError") status("gene-status", `证据读取失败。${error.message} 可点击该基因重试。`, true);
    } finally {
      if (geneRequest === controller) byId("comparison").setAttribute("aria-busy", "false");
    }
  }

  function resetOntology() {
    if (ontologyRequest) ontologyRequest.abort();
    ontologyRequest = null;
    ontologyRecords = null;
    ontologyCoverageMessage = "";
    ontologyCoverageError = false;
    byId("ontology-v2-results").replaceChildren();
    byId("ontology-v2-results").setAttribute("aria-busy", "false");
    byId("ontology-v2-download").hidden = true;
    byId("ontology-v2-coverage-download").hidden = true;
    byId("ontology-v2-retry").hidden = true;
    status("ontology-v2-status", "展开后读取当前基因的公开证据。");
  }

  function ontologyIds(gene) {
    return [gene.id, gene.gene_id, gene.rap, gene.rap_id, gene.msu, gene.msu_id]
      .filter((value) => typeof value === "string" && value).map((value) => value.toLowerCase());
  }

  function coverageSnapshot() {
    if (!ontologyCoverage) ontologyCoverage = gzipJSON("./formats/ontology/v2/coverage.json.gz").then((data) => {
      const rows = requireArray(data, "genes");
      const statuses = ["available", "definition_missing", "source_missing", "not_documented"];
      if (data.schema !== "riceflux.evidence.coverage.v2" || rows.some((row) => !row
        || !["gene_id", "msu_id", "rap_id", "gene_name"].every((key) => typeof row[key] === "string")
        || !row.gene_id || !statuses.includes(row.status) || !Number.isInteger(row.evidence_count)
        || row.evidence_count < 0 || (row.evidence_count > 0) !== (row.status === "available"))
        || new Set(rows.map((row) => row.gene_id)).size !== rows.length) throw new Error("V2 覆盖清单格式无效。");
      return rows;
    }).catch((error) => {
      ontologyCoverage = null;
      if (error.status === 404) return null;
      throw error;
    });
    return ontologyCoverage;
  }

  async function loadOntology(evidenceId) {
    if (!state.gene) return;
    const gene = state.gene.gene;
    if (!ontologyRecords) {
      if (ontologyRequest) ontologyRequest.abort();
      const controller = new AbortController();
      ontologyRequest = controller;
      byId("ontology-v2-results").setAttribute("aria-busy", "true");
      byId("ontology-v2-retry").hidden = true;
      status("ontology-v2-status", "正在读取 V2 本体证据…");
      try {
        const [data, coverage] = await Promise.all([
          jsonFile("./formats/ontology/v2/evidence.json", controller.signal),
          coverageSnapshot().then((rows) => ({ rows }), (error) => ({ error })),
        ]);
        const records = requireArray(data, "evidence");
        if (data.schema !== "riceflux.evidence.v2" || records.some((row) => !row || typeof row.evidence_id !== "string" || !row.evidence_id || typeof row.gene_id !== "string" || !Array.isArray(row.components) || row.components.some((part) => !part || !Number.isInteger(part.position) || part.position < 1 || ![part.chrom, part.ref, part.allele].every((value) => typeof value === "string" && value))) || new Set(records.map((row) => row.evidence_id)).size !== records.length) throw new Error("V2 证据格式或唯一 ID 无效。");
        if (controller.signal.aborted || state.gene?.gene.id !== gene.id) return;
        const ids = new Set(ontologyIds(gene));
        const exact = coverage.rows?.filter((row) => row.gene_id.toLowerCase() === gene.id?.toLowerCase()) || [];
        const matches = exact.length ? exact : coverage.rows?.filter((row) => ontologyIds(row).some((id) => ids.has(id))) || [];
        if (matches.length === 1) ontologyIds(matches[0]).forEach((id) => ids.add(id));
        ontologyRecords = records.filter((row) => ["public_detail", "public_summary"].includes(row.visibility)
          && (matches.length === 1 && row.snapshot_gene_id ? row.snapshot_gene_id === matches[0].gene_id
            : ontologyIds(row).some((id) => ids.has(id))));
        const gaps = {
          definition_missing: "尚缺可用的等位或单倍型定义。",
          source_missing: "已有定义线索，尚缺可追溯的文献来源。",
          not_documented: "尚未整理该基因的 V2 文献证据。",
        };
        ontologyCoverageError = Boolean(coverage.error) || matches.length > 1
          || (matches.length === 1 && matches[0].evidence_count !== ontologyRecords.length);
        ontologyCoverageMessage = coverage.error ? "覆盖清单读取失败，当前缺口状态未核实。"
          : matches.length > 1 || (matches.length === 1 && matches[0].evidence_count !== ontologyRecords.length)
            ? "覆盖清单与公开证据不一致，当前缺口状态未核实。"
            : !coverage.rows ? "此发布包未提供逐基因覆盖清单，当前缺口状态未核实。"
              : !matches.length ? "覆盖清单未收录当前稳定 ID，缺口状态未核实。"
                : gaps[matches[0].status] || "";
        byId("ontology-v2-coverage-download").hidden = !coverage.rows;
        byId("ontology-v2-retry").hidden = !ontologyCoverageError;
        const output = byId("ontology-v2-results");
        output.replaceChildren();
        ontologyRecords.forEach((row) => {
          const card = node("article", undefined, "ontology-v2-record");
          card.dataset.evidenceId = row.evidence_id;
          card.tabIndex = -1;
          card.append(node("h4", row.haplotype || "文献等位定义"), node("code", row.evidence_id, "ontology-v2-id"));
          const finding = [row.trait, row.direction && direction(row.direction), row.finding].filter(Boolean).join(" · ");
          if (finding) card.append(node("p", finding));
          if (row.context) card.append(node("p", `适用条件：${row.context}`, "muted"));
          const grade = { high: "高", medium: "中", low: "低" }[row.evidence_grade];
          const scope = { literature_haplotype_effect: "原文单倍型效应", literature_allele_definition: "文献等位定义", functional_event_definition: "功能变异定义" }[row.scope] || display(row.scope);
          card.append(node("p", `${scope} · ${grade ? "证据等级 " + grade : "未分级"}`, "muted"));
          card.append(node("p", `定义：${display(row.definition_id)}`, "muted"));
          if (row.components.length) card.append(node("p", row.components.map((part) => `${part.chrom}:${part.position} ${part.ref} → ${part.allele}`).join("；"), "ontology-v2-components"));
          const source = node("p");
          source.append(node("span", `DOI：${display(row.doi)} `));
          if (row.source_url && URL.canParse(row.source_url)) {
            const url = new URL(row.source_url);
            if (["https:", "http:"].includes(url.protocol)) {
              const link = node("a", "原文");
              link.href = url.href;
              link.target = "_blank";
              link.rel = "noopener noreferrer";
              source.append(link);
            }
          }
          card.append(source, node("p", `原文定位：${display(row.locator)}`, "muted"));
          output.append(card);
        });
        if (ontologyRecords.length) {
          downloadTSV("ontology-v2-download", `${gene.id}_ontology_v2_evidence.tsv`, ontologyRecords.map((row) => ({ evidence_id: row.evidence_id, ...row })));
          byId("ontology-v2-download").hidden = false;
        }
      } catch (error) {
        if (error.name !== "AbortError") {
          status("ontology-v2-status", `V2 证据暂不可用。${error.message}`, true);
          byId("ontology-v2-retry").hidden = false;
        }
        return;
      } finally {
        if (ontologyRequest === controller) {
          ontologyRequest = null;
          byId("ontology-v2-results").setAttribute("aria-busy", "false");
        }
      }
    }
    status("ontology-v2-status", (ontologyRecords.length ? `已读取 ${ontologyRecords.length} 条公开证据。ID 与 DOI 可直接选中复制。` : "当前基因未登记公开 V2 证据。") + ontologyCoverageMessage, ontologyCoverageError);
    if (evidenceId) {
      const card = [...byId("ontology-v2-results").children].find((item) => item.dataset.evidenceId === evidenceId);
      if (card) {
        card.focus();
        card.scrollIntoView({ block: "nearest" });
      } else status("ontology-v2-status", `未找到当前基因的证据 ID：${evidenceId}。请核对版本或 ID。`, true);
    }
  }

  function rawPanelLabel(panel) {
    const scope = panel.scope === "public" ? "公开来源" : panel.scope === "private" ? "私有来源" : display(panel.scope);
    return `${panelNames[panel.id] || panel.name} · ${scope}`;
  }

  function resetOriginalData(clearEndpoints = false) {
    if (rawRequest) rawRequest.abort();
    rawRequest = null;
    byId("original-data-results").replaceChildren();
    byId("original-data-results").setAttribute("aria-busy", "false");
    byId("original-data-load").disabled = !state.gene || rawPanelsLoading || state.rawPanels?.length === 0;
    if (clearEndpoints) {
      const option = node("option", "全部端点 · 读取后可筛选");
      option.value = "";
      byId("original-data-endpoint").replaceChildren(option);
      byId("original-data-sample").value = "";
    }
    const panel = state.rawPanels?.find((item) => item.id === byId("original-data-panel").value);
    const metrics = panel ? [["个样本", panel.samples], ["个位点", panel.variants], ["个端点", panel.endpoints]]
      .filter(([, value]) => value !== null && value !== undefined)
      .map(([label, value]) => `${value} ${label}`) : [];
    byId("original-data-info").textContent = panel ? [rawPanelLabel(panel), panel.version && `版本 ${panel.version}`, ...metrics].filter(Boolean).join(" · ") : "";
    status("original-data-status", "点击读取所选基因的原始记录；切换群体、样本或表型后请重新读取。");
  }

  async function loadOriginalPanels() {
    if (state.rawPanels || rawPanelsLoading) return;
    rawPanelsLoading = true;
    byId("original-data-load").disabled = true;
    status("original-data-status", "正在读取原始数据群体目录…");
    try {
      const panels = requireArray(await request("/api/data/panels"), "panels");
      if (panels.some((panel) => !panel || typeof panel.id !== "string" || !panel.id || typeof panel.name !== "string") || new Set(panels.map((panel) => panel.id)).size !== panels.length) throw new Error("原始数据群体 ID 或名称无效。");
      state.rawPanels = panels;
      byId("original-data-panel").replaceChildren();
      panels.forEach((panel) => {
        const option = node("option", rawPanelLabel(panel));
        option.value = panel.id;
        byId("original-data-panel").append(option);
      });
      byId("original-data-panel").disabled = !panels.length;
      rawPanelsLoading = false;
      byId("original-data-load").textContent = "读取原始数据";
      resetOriginalData(true);
      if (!panels.length) status("original-data-status", "当前数据包未提供原始数据群体；现有证据与扫描仍可查看。");
    } catch (error) {
      byId("original-data-load").textContent = "重新读取群体目录";
      status("original-data-status", `原始数据目录读取失败。${error.message}`, true);
    } finally {
      rawPanelsLoading = false;
      byId("original-data-load").disabled = !state.gene || state.rawPanels?.length === 0;
    }
  }

  async function loadOriginalData(event) {
    event.preventDefault();
    if (!state.gene) return;
    if (!state.rawPanels) return loadOriginalPanels();
    const geneId = state.gene.gene.id;
    const panelId = byId("original-data-panel").value;
    if (!panelId) return;
    const sampleId = byId("original-data-sample").value.trim();
    const endpointId = byId("original-data-endpoint").value;
    resetOriginalData();
    const controller = new AbortController();
    rawRequest = controller;
    byId("original-data-load").disabled = true;
    byId("original-data-results").setAttribute("aria-busy", "true");
    status("original-data-status", "正在读取所选基因的原始调用与实测表型…");
    const params = new URLSearchParams({ gene: geneId, panel: panelId, limit: "30" });
    if (sampleId) params.set("sample_id", sampleId);
    if (endpointId) params.set("endpoint_id", endpointId);
    try {
      const data = await request(`/api/data/gene?${params}`, controller.signal);
      if (controller.signal.aborted) return;
      const markers = requireArray(data, "markers");
      const endpoints = requireArray(data, "endpoints");
      const rows = requireArray(data, "rows");
      if (data.gene_id !== geneId || data.panel?.id !== panelId) throw new Error("原始记录与当前基因或群体不一致。");
      if (markers.some((item) => !item || typeof item.marker_id !== "string") || endpoints.some((item) => !item || typeof item.environment_id !== "string") || rows.some((row) => !row || typeof row.sample_id !== "string" || !row.calls || !row.measurements)) throw new Error("原始记录缺少位点、端点或样本字段。");
      if (!endpointId) {
        const all = node("option", "全部端点");
        all.value = "";
        byId("original-data-endpoint").replaceChildren(all);
        endpoints.forEach((endpoint) => {
          const option = node("option", `${display(endpoint.trait_name)} · ${endpoint.environment_id} · ${display(endpoint.site)} / ${display(endpoint.year)} · ${display(endpoint.unit)}`);
          option.value = endpoint.environment_id;
          byId("original-data-endpoint").append(option);
        });
      }
      const output = byId("original-data-results");
      if (markers.length) {
        output.append(table("原始位点与等位基因", ["标记 ID", "染色体 / 位置", "REF（原值）", "ALT（原值）"], markers.map((marker) => [marker.marker_id, `${display(marker.chr)} : ${display(marker.position)}`, marker.ref, marker.alt]), "raw-data-table"));
        if (rows.length) output.append(table("样本原始分型调用", ["样本 ID", "来源组", ...markers.map((marker) => marker.marker_id)], rows.map((row) => [row.sample_id, row.source_group, ...markers.map((marker) => Object.hasOwn(row.calls, marker.marker_id) ? row.calls[marker.marker_id] : null)]), "raw-data-table"));
      } else output.append(node("p", "该群体没有返回此基因的位点；缺少记录不代表参考型。", "empty"));
      if (endpoints.length) {
        output.append(table("实测表型端点定义", ["端点 ID", "性状", "单位", "地点 / 年份", "测定方法"], endpoints.map((endpoint) => [endpoint.environment_id, endpoint.trait_name, endpoint.unit, `${display(endpoint.site)} / ${display(endpoint.year)}`, endpoint.assay]), "raw-data-table"));
        if (rows.length) output.append(table("样本实测表型", ["样本 ID", "来源组", ...endpoints.map((endpoint) => `${display(endpoint.trait_name)} · ${endpoint.environment_id}（${display(endpoint.unit)}）`)], rows.map((row) => [row.sample_id, row.source_group, ...endpoints.map((endpoint) => Object.hasOwn(row.measurements, endpoint.environment_id) ? row.measurements[endpoint.environment_id] : null)]), "raw-data-table"));
        if (rows.length && !rows.some((row) => endpoints.some((endpoint) => row.measurements[endpoint.environment_id] !== null && row.measurements[endpoint.environment_id] !== undefined && row.measurements[endpoint.environment_id] !== ""))) output.append(node("p", "本次返回的样本没有这些端点的实测值；缺失值不转为零。", "empty"));
      } else output.append(node("p", "没有返回可展示的表型端点；不据此判断性状不存在或没有效应。", "empty"));
      if (!rows.length) output.append(node("p", sampleId ? "没有精确匹配此样本 ID 的记录，请核对拼写及群体。" : "当前筛选没有返回样本记录。", "empty"));
      const excerpt = data.matched_samples > rows.length;
      status("original-data-status", `已读取 ${rows.length} 个样本 · 筛选匹配 ${display(data.matched_samples)} / 群体总计 ${display(data.total_samples)}。${excerpt ? "当前为最多 30 个样本的摘录，尚有样本未展示；输入精确样本 ID 可定向查看。" : "本次筛选样本已全部返回。"}`);
    } catch (error) {
      if (error.name !== "AbortError") status("original-data-status", `原始数据读取失败。${error.message}`, true);
    } finally {
      if (rawRequest === controller) {
        byId("original-data-results").setAttribute("aria-busy", "false");
        byId("original-data-load").disabled = false;
      }
    }
  }

  function table(title, headers, rows, className) {
    const wrapper = node("div", undefined, "table-scroll");
    wrapper.tabIndex = 0;
    wrapper.setAttribute("role", "region");
    wrapper.setAttribute("aria-label", `${title}，可横向滚动`);
    const element = node("table", undefined, className);
    element.append(node("caption", title));
    const head = node("thead");
    const heading = node("tr");
    headers.forEach((label) => {
      const cell = node("th", label);
      cell.scope = "col";
      heading.append(cell);
    });
    head.append(heading);
    const body = node("tbody");
    rows.forEach((cells) => {
      const row = node("tr");
      cells.forEach((content) => {
        const cell = node("td");
        if (content instanceof HTMLElement) cell.append(content);
        else cell.textContent = display(content);
        row.append(cell);
      });
      body.append(row);
    });
    element.append(head, body);
    wrapper.append(element);
    return wrapper;
  }

  function cell(main, details = []) {
    const element = node("div", main);
    details.forEach((text) => element.append(node("span", text, "detail")));
    return element;
  }

  function renderComparison() {
    const comparison = byId("comparison");
    comparison.replaceChildren();
    if (!state.gene) return;
    const panels = state.panels.filter((panel) => state.selected.has(panel.id));
    comparison.style.setProperty("--panel-count", panels.length || 1);
    if (!panels.length) {
      comparison.append(node("p", "尚未选择群体。勾选上方任一群体即可查看；下载报告保留当前已载入的记录。", "empty empty-wide"));
      return;
    }
    panels.forEach((panel) => {
      const inPanel = (row) => row.panel === panel.id || row.panel === panel.name;
      const effects = state.gene.effects.filter(inPanel);
      const sites = state.gene.sites.filter(inPanel);
      const coverage = state.gene.coverage.filter(inPanel);
      if (state.gene.release_kind === "shortlist" && !effects.length && !sites.length) return;
      const card = node("article", undefined, "evidence-card");
      const heading = node("div", undefined, "evidence-heading");
      heading.append(node("h3", panelNames[panel.id] || panel.name));
      const info = node("div", undefined, "coverage");
      if (!coverage.length) info.append(node("p", "覆盖状态未提供；不能据此判断该基因存在或缺失。"));
      coverage.forEach((row) => {
        info.append(node("span", statusLabel(row.status), "badge"));
        if (row.reason && row.reason !== row.status) info.append(node("p", statusLabel(row.reason)));
      });
      heading.append(info);
      card.append(heading);
      const effectTitle = node("h4", "表型端点与效应", "card-section-title");
      effectTitle.append(node("span", `${effects.length} 条`));
      card.append(effectTitle);
      if (!effects.length) card.append(node("p", "没有返回效应记录。请结合覆盖原因核对，不能解释为效应等于零或无性状代价。", "empty"));
      else card.append(table(`${panel.name} 表型端点与效应`, ["性状 / 环境", "对比 / 样本数", "Δ / 95% CI", "Holm 校正 P", "评估 / 原因"], effects.map((row) => [
        cell(row.trait_name, [`来源组：${display(row.source_group)}`, `地点：${display(row.site)} · 年份：${display(row.year)}`, `单位：${display(row.unit)}`, ...(row.assay ? [row.assay] : [])]),
        cell(row.target_label && row.control_label ? `${row.target_label} / ${row.control_label}` : row.contrast_id,
          [`目标组 n = ${display(row.target_n)}`, `对照组 n = ${display(row.control_n)}`, ...(row.target_label && row.control_label ? [row.contrast_id] : [])]),
        cell(row.delta, [`95% CI：${display(row.ci95_lower)} ～ ${display(row.ci95_upper)}`]),
        row.p_holm,
        cell(statusLabel(row.assessment), [statusLabel(row.reason)])
      ]), "effects-table"));
      const siteTitle = node("h4", "位点记录", "card-section-title");
      siteTitle.append(node("span", `${sites.length} 条`));
      card.append(siteTitle);
      if (!sites.length) card.append(node("p", "没有返回位点记录；不视作参考型，也不据此排除该基因。", "empty"));
      else card.append(table(`${panel.name} 位点记录`, ["标记 ID", "染色体 / 位置", "REF → ALT", "位点类型"], sites.map((row) => [
        row.marker_id,
        `${display(row.chr)} : ${display(row.position)}`,
        `${display(row.ref)} → ${display(row.alt)}`,
        row.kind
      ]), "sites-table"));
      comparison.append(card);
    });
  }


  function resetScan() {
    if (scanRequest) scanRequest.abort();
    scanRequest = null;
    byId("public-scan-load").disabled = !state.gene || !state.scan;
    byId("public-scan-results").replaceChildren();
    byId("public-scan-results").setAttribute("aria-busy", "false");
    status("public-scan-status", "按需读取所选基因。首次核对文件可能需要数秒；切换群体或类型后请重新读取。");
  }

  async function loadScanStatus() {
    try {
      const config = await request("/api/scan");
      if (!config.enabled) return;
      const panels = requireArray(config, "panels");
      state.scan = config;
      byId("public-scan-section").hidden = false;
      const stage = config.status === "pilot" ? "试运行 · " : "";
      byId("public-scan-info").textContent = `${stage}${display(config.gene_count)} 个基因 · 每表最多 ${display(config.row_limit)} 条`;
      if (config.release_kind === "shortlist") byId("public-scan-policy").textContent = "页面显示代表信号。总检验数和 BH 显著数来自全量扫描。";
      const names = { rice6044: "RiceAtlas", ricenavi404: "RiceNavi", rice3k: "3K Rice Genomes" };
      panels.forEach((panel) => {
        const option = node("option", `${names[panel.id] || panel.id} · ${display(panel.version)}`);
        option.value = panel.id;
        byId("public-scan-panel").append(option);
      });
      resetScan();
      if (state.gene?.release_kind === "shortlist") loadPublicScan();
    } catch (error) {
      byId("public-scan-section").hidden = false;
      status("public-scan-status", `扫描目录暂不可用。${error.message}`, true);
    }
  }

  async function loadPublicScan() {
    if (!state.gene || !state.scan) return;
    resetScan();
    const geneId = state.gene.gene.id;
    const panel = byId("public-scan-panel").value;
    const mode = byId("public-scan-mode").value;
    const controller = new AbortController();
    scanRequest = controller;
    byId("public-scan-load").disabled = true;
    byId("public-scan-results").setAttribute("aria-busy", "true");
    status("public-scan-status", "正在核对并读取公开扫描文件…");
    try {
      const data = await request(`/api/scan/gene?gene=${encodeURIComponent(geneId)}&panel=${encodeURIComponent(panel)}&mode=${encodeURIComponent(mode)}`, controller.signal);
      if (controller.signal.aborted) return;
      if (data.gene_id !== geneId || data.panel !== panel || data.mode !== mode || !data.coverage || !data.results) throw new Error("扫描记录与当前查询不一致。");
      const rows = requireArray(data.results, "rows");
      const endpoints = requireArray(data, "endpoints");
      const regions = requireArray(data, "regions");
      const output = byId("public-scan-results");
      output.append(node("p", `覆盖：${statusLabel(data.coverage.status)} · 登记位点 ${display(data.coverage.registered_sites)} · 端点 ${display(data.coverage.endpoints)}`));
      const compact = data.release_kind === "shortlist";
      if (compact) {
        output.append(node("p", `两类合计 · 总检验 ${display(data.summary.tested)} · BH 显著 ${display(data.summary.significant)} · 保留代表信号 ${display(data.summary.featured)}`));
        output.append(node("p", `功能证据：${statusLabel(data.reference.function_status)} · 来源 DOI：${display(data.reference.function_source)}`));
      }
      if (regions.length) output.append(table("区域覆盖", ["区域", "位点", "完整纯合样本", "观察类型", "参考型 n", "状态", "同定义计算区域"], regions.map((row) => [
        row.region, row.sites, row.complete_homozygous_n, row.observed_types, row.reference_n, row.status, row.computed_region || "—"
      ])));
      if (rows.length) output.append(table("公开扫描效应", ["比较对象", "性状 / 环境", "目标 / 对照 n", "效应 / 95% CI", "BH 校正 P", "状态"], rows.map((row) => {
        const endpoint = endpoints.find((item) => item.environment_id === row.environment_id);
        return [
          mode === "locus_effects" ? cell(row.marker_id, compact ? [`坐标 ${display(row.chr)} : ${display(row.position)}`, `${display(row.ref)} → ${display(row.alt)} · ${display(row.region)}`] : [`ALT ${display(row.alt_index)}`]) : `${display(row.region)} · 类型 ${display(row.target_type)}`,
          cell(endpoint?.trait_name || row.environment_id, [row.environment_id, `地点 ${display(endpoint?.site)} · 年份 ${display(endpoint?.year)} · 单位 ${display(endpoint?.unit)}`]),
          `${display(row.target_n)} / ${display(row.control_n)}`,
          cell(row.effect, [`95% CI：${display(row.ci_lower)} ～ ${display(row.ci_upper)}`]),
          row.p_bh, compact ? "经筛选的代表关联" : row.status
        ];
      })));
      else output.append(node("p", compact ? "精简包未保留该类型的代表信号；请结合总检验数和显著数判断，不等于无效应。" : "没有该类型的效应行。请结合覆盖状态判断；空结果不解释为无效应。", "empty"));
      const loci = requireArray(data.locus_reference, "rows");
      if (loci.length) output.append(table("扫描位点参考", ["标记", "染色体 : 位置", "REF → ALT", "区域代码"], loci.map((row) => [
        row.marker_id, `${display(row.chr)} : ${display(row.position)}`, `${display(row.ref)} → ${display(row.alt)}`, row.region_code
      ])));
      if (data.haplotype_definitions) {
        const types = requireArray(data.haplotype_definitions, "rows");
        if (types.length) output.append(table("单倍型定义", ["区域 / 类型", "有序标记", "有序等位编码", "样本 n", "状态"], types.map((row) => [
          `${display(row.region)} / ${display(row.type)}`, row.ordered_markers, row.ordered_allele_indices, row.n, row.status
        ])));
      }
      state.scans[`${panel}:${mode}`] = data;
      updateGeneReport();
      const truncated = data.results.has_more || data.locus_reference.has_more || data.haplotype_definitions?.has_more;
      status("public-scan-status", `本次展示 ${rows.length} 条。${truncated ? "更多记录可通过查询 CLI 读取。" : ""}`);
    } catch (error) {
      if (error.name !== "AbortError") status("public-scan-status", `公开扫描读取失败；该基因可能不在扫描轴内，或数据暂不可用。${error.message}`, true);
    } finally {
      if (scanRequest === controller) {
        byId("public-scan-results").setAttribute("aria-busy", "false");
        byId("public-scan-load").disabled = false;
      }
    }
  }

  function direction(value) {
    const translated = { increase: "增加", decrease: "降低", favourable: "优势", unfavourable: "劣势", favorable: "优势", unfavorable: "劣势" };
    return value === null || value === undefined || value === "" ? "未登记方向" : (translated[value] || String(value));
  }

  function hapLabel(hap, text) {
    if (!text) return null;
    const index = Array.from(String(hap || "")).reduce((sum, char) => sum + char.codePointAt(0), 0) % 4;
    return node("span", text, "hap-label hap-label-" + index);
  }

  function renderGenePrior(gene) {
    const output = byId("gene-prior");
    output.replaceChildren(node("h3", "整理的功能与目标方向 · 文献 / 预定义"));
    const haps = Array.isArray(gene.curated_haplotypes) ? gene.curated_haplotypes : [];
    if (haps.length) output.append(table("整理的单倍型与方向", ["预定义 Hap", "性状", "功能", "整理方向", "对照", "适用条件及来源"], haps.map((hap) => [
      hapLabel(hap.haplotype, hap.haplotype), hap.trait, hapLabel(hap.haplotype, hap.function),
      [direction(hap.direction), hap.judgment && direction(hap.judgment)].filter(Boolean).join(" · "),
      hap.control, [hap.context, hap.doi].filter(Boolean).join(" · "),
    ])));
    else output.append(node("p", `整理方向：${direction(gene.curated_direction ?? gene.direction)}${gene.function ? ` · 功能：${gene.function}` : ""}`));
    output.append(node("p", "此处为整理先验。群体实测效应、95% CI、样本数与校正显著性见下方，各自保留对照和环境。", "muted"));
  }

  function showWorkspace(kind) {
    byId("material-workspace").hidden = kind !== "material";
    byId("gene-workspace").hidden = kind !== "data";
  }

  async function open(kind, gene, evidenceId) {
    const sequence = ++openSequence;
    showWorkspace(kind);
    if (kind === "material") {
      if (!materialsReady) materialsReady = loadMaterials();
      byId("material-filter").focus();
      return materialsReady;
    }
    if (!dataReady) dataReady = Promise.all([loadScanStatus(), loadPanels()]);
    byId("gene-query").focus();
    await dataReady;
    if (sequence !== openSequence || !gene || (!gene.id && !gene.name)) return;
    byId("gene-query").value = gene.name || gene.id;
    if (searchRequest) searchRequest.abort();
    const controller = new AbortController();
    searchRequest = controller;
    status("search-status", "正在匹配当前基因…");
    try {
      let matches = [];
      for (const query of [...new Set([gene.id, gene.name].filter(Boolean))]) {
        matches = requireArray(await request(`/api/genes?q=${encodeURIComponent(query)}`, controller.signal), "genes");
        if (controller.signal.aborted || sequence !== openSequence) return;
        const exact = matches.filter((item) => [item.id, item.rap, item.name].some((value) => value && String(value).toLowerCase() === query.toLowerCase()));
        if (exact.length === 1 || (!gene.exact && matches.length === 1)) {
          const selected = exact[0] || matches[0];
          renderGeneMatches([selected]);
          status("search-status", "已匹配当前基因；可继续查询其他基因。");
          if (state.gene?.gene.id !== selected.id) await loadGene(selected);
          if (sequence === openSequence) {
            byId("gene-title").focus();
            if (evidenceId) {
              byId("ontology-v2").open = true;
              await loadOntology(evidenceId);
            }
          }
          return;
        }
        if (matches.length) break;
      }
      renderGeneMatches(matches);
      status("search-status", matches.length ? (gene.exact ? "未找到当前 ID 的唯一精确匹配，请核对 ID 或选择候选基因。" : "当前基因有多个匹配，请选择稳定 ID。") : "当前基因未收录在此发布包中，请尝试基因名或 RAP ID。");
    } catch (error) {
      if (error.name !== "AbortError") status("search-status", `当前基因匹配失败。${error.message} 可在此重新查询。`, true);
    }
  }

  function clearMaterial() {
    if (materialRequest) materialRequest.abort();
    materialRequest = null;
    state.material = null;
    byId("material-results").replaceChildren();
    byId("material-summary").replaceChildren();
    byId("material-heading").hidden = true;
    byId("material-provenance").hidden = true;
    byId("material-results").setAttribute("aria-busy", "false");
  }

  async function materialOptions() {
    clearTimeout(materialFilterTimer);
    if (materialIndexRequest) materialIndexRequest.abort();
    const controller = new AbortController();
    materialIndexRequest = controller;
    const selected = byId("material-select").value;
    const query = byId("material-filter").value.trim();
    const coreId = byId("material-core").value;
    clearMaterial();
    byId("material-select").disabled = true;
    byId("material-load").disabled = true;
    if (!coreId) {
      byId("material-select").replaceChildren();
      return;
    }
    status("material-status", "正在筛选材料目录…");
    try {
      let listing = state.materials?.materials || [];
      if (!staticMode) {
        const data = await request(`/api/materials?${new URLSearchParams({ q: query, core_set: coreId })}`, controller.signal);
        if (controller.signal.aborted) return;
        listing = requireArray(data, "materials");
        if (listing.some((row) => !row || typeof row.sample_id !== "string" || !row.sample_id || row.core_set !== coreId)) throw new Error("筛选后的材料目录格式无效。");
        state.materials.materials = listing;
      }
      const matching = listing.filter((row) => row.core_set === coreId && (!query || `${row.sample_id} ${row.name || ""}`.toLowerCase().includes(query.toLowerCase())));
      const materials = matching.slice(0, 100);
      byId("material-select").replaceChildren();
      materials.forEach((row) => {
        const option = node("option", row.name && row.name !== row.sample_id ? `${row.name} · ${row.sample_id}` : row.sample_id);
        option.value = row.sample_id;
        byId("material-select").append(option);
      });
      if (materials.some((row) => row.sample_id === selected)) byId("material-select").value = selected;
      byId("material-select").disabled = !materials.length;
      byId("material-load").disabled = !materials.length;
      status("material-status", materials.length ? `当前展示 ${materials.length} 个材料，选择后查看。${matching.length > 100 || !staticMode ? "目录每次最多显示 100 项；输入材料名或完整样本 ID 可定向检索。" : ""}` : "当前基因集没有匹配材料；基因清单仍可浏览。");
    } catch (error) {
      if (error.name !== "AbortError") { byId("material-select").replaceChildren(); status("material-status", `材料筛选失败。${error.message}`, true); }
    }
  }

  function filterMaterials() {
    clearTimeout(materialFilterTimer);
    if (materialIndexRequest) materialIndexRequest.abort();
    clearMaterial();
    byId("material-select").disabled = true;
    byId("material-load").disabled = true;
    status("material-status", "正在筛选材料目录…");
    materialFilterTimer = setTimeout(materialOptions, 250);
  }

  function renderCoreGenes() {
    const core = state.materials?.core_sets.find((item) => item.id === byId("material-core").value);
    const genes = core?.genes || [];
    byId("core-summary").textContent = `${core?.name || "核心基因"} · ${genes.length} 个基因 · 展示与跳转`;
    byId("core-genes").replaceChildren();
    genes.forEach((gene) => {
      const button = node("button", gene.name ? `${gene.name} · ${gene.gene_id}` : gene.gene_id, "secondary");
      button.type = "button";
      button.addEventListener("click", () => openMaterialGene(gene));
      byId("core-genes").append(button);
    });
    materialOptions();
  }

  function openMaterialGene(gene) {
    onViewChange("data");
    open("data", { id: gene.gene_id, name: gene.name });
  }

  async function loadMaterials() {
    byId("material-retry").hidden = true;
    byId("material-core").disabled = true;
    byId("material-select").disabled = true;
    byId("material-load").disabled = true;
    clearMaterial();
    try {
      const data = await request("/api/materials");
      const cores = requireArray(data, "core_sets");
      const materials = requireArray(data, "materials");
      if (cores.some((core) => !core || typeof core.id !== "string" || !core.id || !Array.isArray(core.genes) || core.genes.some((gene) => !gene || typeof gene.gene_id !== "string")) || new Set(cores.map((core) => core.id)).size !== cores.length) throw new Error("核心基因目录格式无效。");
      if (materials.some((row) => !row || typeof row.sample_id !== "string" || !row.sample_id || !cores.some((core) => core.id === row.core_set)) || new Set(materials.map((row) => JSON.stringify([row.core_set, row.sample_id]))).size !== materials.length) throw new Error("材料目录格式无效。");
      state.materials = data;
      byId("material-core").replaceChildren();
      cores.forEach((core) => {
        const option = node("option", core.name || core.id);
        option.value = core.id;
        byId("material-core").append(option);
      });
      byId("material-core").disabled = !cores.length;
      renderCoreGenes();
      if (!cores.length) status("material-status", "当前发布包尚未登记材料或核心基因集。");
    } catch (error) {
      status("material-status", `材料目录读取失败。${error.message}`, true);
      byId("material-retry").hidden = false;
    }
  }

  const materialEvidenceTypes = {
    literature_genotype: { level: "high", label: "高 · 文献分型（功能事件定义）" },
    phenotype: { level: "medium", label: "中 · 表型证据" },
    inference: { level: "low", label: "低 · 推断" }
  };
  const materialEvidenceScopes = {
    functional_event_definition: "文献所核对的功能等位定义",
    raw_measured_target_phenotype: "当前材料在指定环境的实测性状",
    individual_panel_observation: "群体中个体观测"
  };

  function validMaterialEvidence(evidence) {
    return evidence === undefined || (Array.isArray(evidence) && evidence.every((item) => item && Object.hasOwn(materialEvidenceTypes, item.type)
      && ["scope", "finding", "source"].every((key) => typeof item[key] === "string" && item[key].trim())
      && (item.url === undefined || typeof item.url === "string")));
  }

  function materialEvidence(gene, records) {
    const section = node("section", undefined, "material-evidence");
    section.append(node("h4", "证据分级"));
    if (!gene.evidence_items?.length) {
      section.append(node("p", "未提供证据条目 · 不评级", "muted"));
      return section;
    }
    const list = node("ul");
    gene.evidence_items.forEach((item) => {
      const grade = item.type === "literature_genotype" && item.scope !== "functional_event_definition"
        ? { level: "ungraded", label: "文献分型 · 未分级" } : materialEvidenceTypes[item.type];
      const entry = node("li");
      entry.append(node("span", grade.label, `evidence-grade evidence-${grade.level}`), node("p", item.finding), node("p", `适用范围：${materialEvidenceScopes[item.scope] || item.scope}`, "muted"));
      const source = node("p", `来源：${item.source}`, "muted");
      if (item.url) {
        try {
          const url = new URL(item.url);
          if (["https:", "http:"].includes(url.protocol)) {
            const link = node("a", "查看来源");
            link.href = url.href;
            link.target = "_blank";
            link.rel = "noopener noreferrer";
            source.append(document.createTextNode(" · "), link);
          }
        } catch (_) { /* Preserve the source text when no valid web URL is supplied. */ }
      }
      entry.append(source);
      list.append(entry);
      records.push({ record_type: "evidence", gene_id: gene.gene_id, evidence_type: item.type, level: grade.level, scope: item.scope, finding: item.finding, source: item.source, url: item.url });
    });
    section.append(list);
    return section;
  }

  const hapStatuses = { carrier: "carrier · 携带预定义 Hap", reference: "reference · 参考状态", unknown: "unknown · 未知 / 未完整调用", other: "other · 其他状态" };

  async function loadMaterial(event) {
    event.preventDefault();
    const sample = byId("material-select").value;
    const core = byId("material-core").value;
    if (!sample || !core) return;
    clearMaterial();
    const controller = new AbortController();
    materialRequest = controller;
    byId("material-load").disabled = true;
    byId("material-results").setAttribute("aria-busy", "true");
    status("material-status", "正在读取材料的预定义 Hap 与位点调用…");
    try {
      const data = await request(`/api/material?${new URLSearchParams({ sample_id: sample, core_set: core })}`, controller.signal);
      if (controller.signal.aborted) return;
      if (data.schema !== "riceflux.target-calls.v1" || data.sample_id !== sample || data.core_set !== core) throw new Error("材料报告身份或版本与查询不一致。");
      const genes = requireArray(data, "genes");
      if (genes.some((gene) => !gene || typeof gene.gene_id !== "string" || !Array.isArray(gene.variants) || !Array.isArray(gene.haplotypes) || gene.haplotypes.some((hap) => !hap || !Object.hasOwn(hapStatuses, hap.status)))) throw new Error("材料基因或 Hap 状态格式无效。");
      if (genes.some((gene) => !validMaterialEvidence(gene.evidence_items))) throw new Error("材料证据类型、适用范围或来源无效。");
      state.material = data;
      const material = state.materials.materials.find((row) => row.sample_id === sample && row.core_set === core);
      const referenceRecord = data.kind === "riceatlas_reference" || material?.kind === "riceatlas_reference";
      byId("material-heading").hidden = false;
      byId("material-name").textContent = data.name || material?.name || sample;
      byId("material-identity").textContent = `${sample} · ${referenceRecord ? "RiceAtlas " + display(data.provenance?.source_release?.version) + " · 个体调用质控待核 · " : "基因集 " + core + " · "}${display(data.assembly)}`;
      const counts = { carrier: 0, reference: 0, unknown: 0, other: 0 };
      const records = [{ record_type: "material", schema: data.schema, assembly: data.assembly, core_set: core, sample_id: sample, kind: data.kind || material?.kind, genotype_qc: referenceRecord ? "source_record_not_functional_event_qc_certified" : undefined, provenance: data.provenance }];
      genes.forEach((gene) => {
        const card = node("article", undefined, "material-card");
        const heading = node("div", undefined, "material-gene-heading");
        const button = node("button", gene.name ? `${gene.name} · ${gene.gene_id}` : gene.gene_id, "gene-link");
        button.type = "button";
        button.addEventListener("click", () => openMaterialGene(gene));
        heading.append(button, node("span", `${display(gene.chrom)} : ${display(gene.start_1based)}–${display(gene.end_1based)} · 链 ${display(gene.strand)}`, "muted"));
        card.append(heading);
        if (gene.haplotypes.length) {
          const rows = gene.haplotypes.map((hap) => {
            counts[hap.status]++;
            records.push({ record_type: "predefined_haplotype", gene_id: gene.gene_id, ...hap });
            const badge = node("span", hapStatuses[hap.status], `hap-status hap-${hap.status}`);
            return [hapLabel(hap.haplotype, hap.haplotype), hap.trait, hapLabel(hap.haplotype, hap.function), direction(hap.direction), badge];
          });
          card.append(table("预定义单倍型状态", ["预定义 Hap", "目标性状", "整理功能", "整理方向（先验）", "材料状态"], rows));
        } else card.append(node("p", "此基因尚未登记预定义 Hap；已发现位点见下方。", "empty"));
        const details = node("details", undefined, "variant-details");
        details.append(node("summary", `已发现位点与原始调用 · ${gene.variants.length} 条`));
        details.append(node("p", "GT、DP、GQ 按来源原值展示；未提供保留未知。位点调用不自动构成完整功能等位基因验证。", "muted"));
        if (typeof gene.evidence === "string" && gene.evidence) details.append(node("p", `分型来源：${reportField("evidence", gene.evidence)}`, "muted"));
        if (gene.variants.length) details.append(table("材料位点调用", ["位置（1-based）", "REF", "ALT", "GT", "DP", "GQ"], gene.variants.map((variant) => {
          records.push({ record_type: "variant_call", gene_id: gene.gene_id, chrom: gene.chrom, ...variant });
          return [variant.position, variant.ref, variant.alt, variant.gt, variant.dp, variant.gq];
        })));
        else details.append(node("p", "没有返回位点调用；不解释为全部参考型。", "empty"));
        records.push({ record_type: "gene_scope", gene_id: gene.gene_id, name: gene.name, chrom: gene.chrom, start_1based: gene.start_1based, end_1based: gene.end_1based, strand: gene.strand, evidence: gene.evidence, predefined_haplotypes: gene.haplotypes.length, discovered_variants: gene.variants.length });
        card.append(materialEvidence(gene, records), details);
        byId("material-results").append(card);
      });
      Object.entries(counts).forEach(([key, count]) => byId("material-summary").append(node("span", `${hapStatuses[key]} · ${count}`, `hap-status hap-${key}`)));
      byId("material-summary").append(node("p", "计数单位为已登记的 Hap 定义；同一基因可有多项定义。", "muted"));
      if (!genes.length) byId("material-results").append(node("p", "材料报告没有返回基因记录；核心基因清单仅作浏览，不补造分型状态。", "empty"));
      byId("material-provenance").hidden = false;
      byId("material-provenance").querySelector("pre").textContent = JSON.stringify(data.provenance || {}, reportField, 2);
      downloadTSV("material-report", `${sample}_${core}_material_report.tsv`, records);
      status("material-status", `已读取 ${genes.length} 个基因。证据等级、适用范围与材料 Hap 状态分列；群体统计效应请点击基因核对。`);
    } catch (error) {
      if (error.name !== "AbortError") status("material-status", `材料读取失败。${error.message}`, true);
    } finally {
      if (materialRequest === controller) {
        byId("material-load").disabled = false;
        byId("material-results").setAttribute("aria-busy", "false");
      }
    }
  }

  byId("workspace-mode").textContent = staticMode ? "公开数据" : "本机服务";
  if (staticMode) byId("original-data").hidden = true;
  showWorkspace("data");
  byId("material-form").addEventListener("submit", loadMaterial);
  byId("material-core").addEventListener("change", renderCoreGenes);
  byId("material-filter").addEventListener("input", filterMaterials);
  byId("material-select").addEventListener("change", () => { clearMaterial(); status("material-status", "选择已改变，点击查看材料读取报告。"); });
  byId("material-retry").addEventListener("click", loadMaterials);
  byId("search-form").addEventListener("submit", searchGenes);
  byId("retry-panels").addEventListener("click", loadPanels);
  byId("public-scan-load").addEventListener("click", loadPublicScan);
  byId("public-scan-panel").addEventListener("change", resetScan);
  byId("public-scan-mode").addEventListener("change", resetScan);
  byId("ontology-v2").addEventListener("toggle", () => {
    if (byId("ontology-v2").open && !ontologyRequest) loadOntology();
  });
  byId("ontology-v2-retry").addEventListener("click", () => { ontologyCoverage = null; resetOntology(); loadOntology(); });
  byId("original-data").addEventListener("toggle", () => {
    if (byId("original-data").open) loadOriginalPanels();
  });
  byId("original-data-form").addEventListener("submit", loadOriginalData);
  byId("original-data-panel").addEventListener("change", () => resetOriginalData(true));
  byId("original-data-sample").addEventListener("input", () => resetOriginalData());
  byId("original-data-endpoint").addEventListener("change", () => resetOriginalData());
  return { open };
};
