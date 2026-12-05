"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const state = { panels: [], selected: new Set(), gene: null };
  let searchRequest;
  let geneRequest;
  const labels = {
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
    byId("gene-section").hidden = false;
    byId("gene-title").textContent = gene.name || gene.id;
    byId("gene-identity").textContent = gene.id;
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
      byId("gene-title").textContent = data.gene.name || gene.id;
      byId("gene-identity").textContent = [data.gene.id, data.gene.rap].filter(Boolean).join(" · ");
      byId("report-link").href = `/api/report?gene=${encodeURIComponent(gene.id)}`;
      byId("report-link").hidden = false;
      const unmatched = [...data.sites, ...data.effects, ...data.coverage].filter((row) => !state.panels.some((p) => row.panel === p.id || row.panel === p.name)).length;
      status("gene-status", unmatched ? `${unmatched} 条记录的群体未登记，页面无法归组；完整报告仍保留服务返回的记录。` : `已读取 ${data.sites.length} 条位点记录与 ${data.effects.length} 条效应记录。`, unmatched > 0);
      renderComparison();
    } catch (error) {
      if (error.name !== "AbortError") status("gene-status", `证据读取失败。${error.message} 可点击该基因重试。`, true);
    } finally {
      if (geneRequest === controller) byId("comparison").setAttribute("aria-busy", "false");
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

  byId("search-form").addEventListener("submit", searchGenes);
  byId("retry-panels").addEventListener("click", loadPanels);
  loadPanels();
})();
