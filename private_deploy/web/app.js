"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const state = { panels: [], selected: new Set(), gene: null, scan: null, rawPanels: null };
  let searchRequest;
  let geneRequest;
  let scanRequest;
  let rawRequest;
  let rawPanelsLoading = false;
  const labels = {
    documented_prior: "已整理功能文献先验（不等于面板中已验证）",
    function_pending: "功能证据待整理",
    has_association_results: "已计算表型关联",
    not_estimable: "不可估计",
    site_unavailable: "未接入位点",
    no_compatible_phenotypes: "缺少可配对表型",
    no_frozen_contrast: "未登记明确对照",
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
    return labels[value] || display(value);
  }

  function status(id, message, error = false) {
    const element = byId(id);
    element.textContent = message;
    element.classList.toggle("error", error);
  }

  async function request(path, signal) {
    const response = await fetch(path, { signal, credentials: "same-origin", headers: { Accept: "application/json" } });
    if (!response.ok) throw new Error(`接口返回 HTTP ${response.status}，请检查本机服务和数据包。`);
    return response.json();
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
        title.append(input, node("span", panel.name));
        label.append(title, node("p", `版本 ${display(panel.version)}`, "panel-version"));
        const metrics = node("dl", undefined, "panel-metrics");
        [["样本", panel.samples], ["位点", panel.variants], ["端点", panel.endpoints]].forEach(([name, value]) => {
          const group = node("div");
          group.append(node("dt", name), node("dd", value));
          metrics.append(group);
        });
        label.append(metrics);
        controls.append(label);
      });
      status("panel-status", panels.length ? "群体卡片为发布包整体范围；下方证据按所选基因展示。" : "发布包没有登记群体。请检查本机数据配置。");
      byId("search-button").disabled = panels.length === 0;
      status("search-status", panels.length ? "输入关键词并查询，再选择一个基因查看证据。" : "暂无可查询的群体。");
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
      genes.forEach((gene) => {
        const item = node("li");
        const button = node("button");
        button.type = "button";
        button.dataset.geneId = gene.id;
        button.setAttribute("aria-pressed", String(state.gene?.gene.id === gene.id));
        button.append(node("span", gene.name || gene.id), node("small", [gene.id, gene.rap].filter(Boolean).join(" · ")));
        button.addEventListener("click", () => loadGene(gene));
        item.append(button);
        byId("gene-results").append(item);
      });
      status("search-status", genes.length ? `找到 ${genes.length} 个匹配基因，请选择。` : `没有找到“${query}”。请尝试完整基因名或稳定 ID。`);
    } catch (error) {
      if (error.name !== "AbortError") status("search-status", `查询失败。${error.message}`, true);
    } finally {
      if (searchRequest === controller) byId("gene-results").setAttribute("aria-busy", "false");
    }
  }

  async function loadGene(gene) {
    if (geneRequest) geneRequest.abort();
    const controller = new AbortController();
    geneRequest = controller;
    state.gene = null;
    resetScan();
    resetOriginalData(true);
    byId("gene-section").hidden = false;
    byId("gene-title").textContent = gene.name || gene.id;
    byId("gene-identity").textContent = gene.id;
    byId("gene-function").hidden = true;
    byId("report-link").hidden = true;
    byId("report-link").removeAttribute("href");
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
      byId("report-link").href = `/api/report?gene=${encodeURIComponent(gene.id)}`;
      byId("report-link").hidden = false;
      const unmatched = [...data.sites, ...data.effects, ...data.coverage].filter((row) => !state.panels.some((p) => row.panel === p.id || row.panel === p.name)).length;
      if (data.release_kind === "shortlist") {
        byId("report-link").hidden = true;
        status("gene-status", "已读取精简发布基因档案。下方按群体读取总检验计数和已筛选的代表信号；未保留完整效应表。");
      } else status("gene-status", unmatched ? `${unmatched} 条记录的群体未登记，页面无法归组；完整报告仍保留服务返回的记录。` : `已读取 ${data.sites.length} 条位点记录与 ${data.effects.length} 条效应记录。`, unmatched > 0);
      renderComparison();
      if (data.release_kind === "shortlist" && state.scan) loadPublicScan();
    } catch (error) {
      if (error.name !== "AbortError") status("gene-status", `证据读取失败。${error.message} 可点击该基因重试。`, true);
    } finally {
      if (geneRequest === controller) byId("comparison").setAttribute("aria-busy", "false");
    }
  }

  function rawPanelLabel(panel) {
    const scope = panel.scope === "public" ? "公开来源" : panel.scope === "private" ? "私有来源" : display(panel.scope);
    return `${panel.name} · ${scope}`;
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
    byId("original-data-info").textContent = panel ? `${rawPanelLabel(panel)} · 版本 ${display(panel.version)} · ${display(panel.samples)} 个样本 · ${display(panel.variants)} 个位点 · ${display(panel.endpoints)} 个端点（群体整体范围）` : "";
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
      comparison.append(node("p", "尚未选择群体。勾选上方任一群体即可查看；完整基因报告始终包含全部群体。", "empty empty-wide"));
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
      heading.append(node("h3", panel.name));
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
      else card.append(table(`${panel.name} 位点记录`, ["标记 ID", "染色体 / 位置", "REF → ALT", "kind 原值"], sites.map((row) => [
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
      byId("public-scan-info").textContent = `${config.release_kind === "shortlist" ? "精简 SQLite · 筛选代表信号" : "完整扫描目录"} · ${config.status === "pilot" ? "试运行 pilot" : display(config.status)} · ${display(config.gene_count)} 个基因 · 每表最多 ${display(config.row_limit)} 条。`;
      if (config.release_kind === "shortlist") byId("public-scan-policy").textContent = "总检验数和显著数来自完整扫描；精简包仅保留按发布规则筛选的代表信号，不包含全部显著、非显著或不可估计记录。未展示不等于无效应。功能文献先验与面板关联分别解释。";
      const names = { rice6044: "RiceAtlas", ricenavi404: "RiceNavi", rice3k: "3K Rice Genomes" };
      panels.forEach((panel) => {
        const option = node("option", `${names[panel.id] || panel.id} · ${display(panel.version)}`);
        option.value = panel.id;
        byId("public-scan-panel").append(option);
      });
      resetScan();
    } catch (error) {
      // The original evidence workspace remains usable when the optional scan is unavailable.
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
      output.append(node("p", `覆盖：${display(data.coverage.status)} · 登记位点 ${display(data.coverage.registered_sites)} · 端点 ${display(data.coverage.endpoints)}`));
      const compact = data.release_kind === "shortlist";
      if (compact) {
        output.append(node("p", `两类比较合计：总检验 ${display(data.summary.tested)} · BH 显著 ${display(data.summary.significant)} · 保留代表信号 ${display(data.summary.featured)} · 本类型本页展示 ${rows.length}。完整结果及完整单倍型定义未收录于精简包。`));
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
      const truncated = data.results.has_more || data.locus_reference.has_more || data.haplotype_definitions?.has_more;
      status("public-scan-status", `${compact ? "已读取精简筛选发布" : "已核对所读文件"} · 扫描状态 ${display(data.scan_status)} · 展示 ${rows.length} 条效应记录。${truncated ? "本次返回达到 100 条上限，请使用只读查询工具提高读取上限。" : compact ? "已返回本类型全部保留信号；完整扫描未收录。" : "本次查询未截断。"}`);
    } catch (error) {
      if (error.name !== "AbortError") status("public-scan-status", `公开扫描读取失败；该基因可能不在扫描轴内，或数据暂不可用。${error.message}`, true);
    } finally {
      if (scanRequest === controller) {
        byId("public-scan-results").setAttribute("aria-busy", "false");
        byId("public-scan-load").disabled = false;
      }
    }
  }

  byId("search-form").addEventListener("submit", searchGenes);
  byId("retry-panels").addEventListener("click", loadPanels);
  byId("public-scan-load").addEventListener("click", loadPublicScan);
  byId("public-scan-panel").addEventListener("change", resetScan);
  byId("public-scan-mode").addEventListener("change", resetScan);
  byId("original-data").addEventListener("toggle", () => {
    if (byId("original-data").open) loadOriginalPanels();
  });
  byId("original-data-form").addEventListener("submit", loadOriginalData);
  byId("original-data-panel").addEventListener("change", () => resetOriginalData(true));
  byId("original-data-sample").addEventListener("input", () => resetOriginalData());
  byId("original-data-endpoint").addEventListener("change", () => resetOriginalData());
  loadScanStatus();
  loadPanels();
})();
