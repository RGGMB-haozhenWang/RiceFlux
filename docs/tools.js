"use strict";

(() => {
  const app = document.getElementById("root");
  const dialog = document.getElementById("riceflux-tool-dialog");
  const mount = document.getElementById("riceflux-tool-mount");
  const template = document.getElementById("riceflux-tool-template");
  const title = document.getElementById("riceflux-tool-title");
  const close = document.getElementById("riceflux-tool-close");
  if (!app || !dialog || !mount || !template || !title || !close) return;
  const toolNames = { data: "数据查询", material: "材料体检" };
  let controller;
  let opener;
  const deepLink = new URLSearchParams(location.search);
  let evidenceId = deepLink.get("evidence_id");

  function showTitle(kind) {
    title.textContent = toolNames[kind];
  }

  function showTool(kind, button, requestedEvidence) {
    const currentGene = app.querySelector(".reader-gene");
    const gene = currentGene && {
      name: currentGene.querySelector("span")?.textContent.trim() || "",
      id: currentGene.querySelector("small")?.textContent.trim() || "",
    };
    if (!controller) {
      const root = mount.attachShadow({ mode: "open" });
      const css = document.createElement("link");
      css.rel = "stylesheet";
      css.href = "./styles.css";
      root.append(css, template.content.cloneNode(true));
      controller = window.mountRiceFluxTools(root, { onViewChange: showTitle });
    }
    opener = button;
    showTitle(kind);
    dialog.showModal();
    controller.open(kind, gene || undefined, requestedEvidence);
  }

  function addTools() {
    const toolbar = app.querySelector(".app-modes");
    if (!toolbar) return;
    if (!toolbar.querySelector(".riceflux-native-tool")) {
      for (const [kind, label] of Object.entries(toolNames)) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "riceflux-native-tool";
        button.textContent = label;
        button.setAttribute("aria-haspopup", "dialog");
        button.setAttribute("aria-controls", dialog.id);
        button.addEventListener("click", () => showTool(kind, button));
        toolbar.append(button);
      }
    }
    if (evidenceId) {
      const currentGene = app.querySelector(".reader-gene");
      const requestedGene = deepLink.get("gene");
      const name = currentGene?.querySelector("span")?.textContent.trim();
      const identity = currentGene?.querySelector("small")?.textContent.trim();
      if (requestedGene && [name, ...(identity || "").split(/\s*[·|]\s*/)].includes(requestedGene)) {
        const requestedEvidence = evidenceId;
        evidenceId = null;
        showTool("data", toolbar.querySelector(".riceflux-native-tool"), requestedEvidence);
      }
    }
  }

  close.addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    if (opener?.isConnected) opener.focus();
  });
  // The released app mounts its toolbar asynchronously when the first cohort loads.
  new MutationObserver(addTools).observe(app, { childList: true, subtree: true });
  addTools();
})();
