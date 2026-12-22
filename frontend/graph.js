"use strict";

(() => {
  const $ = (id) => document.getElementById(id);

  const NODE_COLORS = {
    user: "#60a5fa", group: "#a78bfa", computer: "#34d399",
    domain: "#f59e0b", ou: "#f472b6", gpo: "#fb923c",
  };
  const DEFAULT_COLOR = "#94a3b8";
  const EDGE_PREFIX = "edge::"; // keeps edge element ids from colliding with node ids
  const LARGE_GRAPH = 1500;
  const HUGE_GRAPH = 5000;
  const MAX_DATALIST = 5000;

  const STYLE = [
    { selector: "node", style: {
      "label": "data(label)", "background-color": "data(color)", "color": "#e7edf7",
      "font-size": 10, "text-wrap": "wrap", "text-max-width": 100, "text-valign": "bottom",
      "text-margin-y": 7, "width": 34, "height": 34, "border-width": 1, "border-color": "#dbeafe",
    } },
    { selector: "edge", style: {
      "width": 1.5, "line-color": "#64748b", "target-arrow-color": "#64748b",
      "target-arrow-shape": "triangle", "curve-style": "bezier", "arrow-scale": 0.8, "opacity": 0.7,
    } },
    { selector: ".dim", style: { "opacity": 0.12 } },
    { selector: ".faded", style: { "opacity": 0.12 } },
    { selector: ".hidden", style: { "display": "none" } },
    { selector: "node.highlight", style: { "border-width": 3, "border-color": "#fbbf24", "opacity": 1 } },
    { selector: "edge.highlight", style: {
      "line-color": "#fbbf24", "target-arrow-color": "#fbbf24", "width": 3, "opacity": 1,
      "label": "data(label)", "font-size": 9, "color": "#fde68a", "text-rotation": "autorotate",
      "text-background-color": "#0b1120", "text-background-opacity": 0.85, "text-background-padding": 2,
    } },
    { selector: "node:selected", style: { "border-width": 4, "border-color": "#fbbf24" } },
    { selector: "edge:selected", style: { "line-color": "#fbbf24", "target-arrow-color": "#fbbf24", "width": 3, "opacity": 1 } },
  ];

  let cy = null;
  let nodeById = new Map();
  let selectedNodeId = null;
  let lastPaths = [];

  const typeColor = (t) => NODE_COLORS[String(t || "").toLowerCase()] || DEFAULT_COLOR;

  function esc(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) => (
      { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]
    ));
  }

  function errorMessage(detail, fallback) {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) return detail.map((d) => d.msg || String(d)).join("; ");
    return fallback;
  }

  function showWarnings(list) {
    $("warnings").innerHTML = list.map((w) => `<div>⚠ ${esc(w)}</div>`).join("");
  }

  function nodeLabel(id) {
    const n = nodeById.get(id);
    return n ? n.name : id;
  }

  function layoutOptions(name) {
    switch (name) {
      case "breadthfirst":
        return { name, directed: true, padding: 35, spacingFactor: 1.1, animate: false };
      case "concentric":
        return {
          name, padding: 35, minNodeSpacing: 30, animate: false,
          concentric: (n) => n.degree(), levelWidth: () => 2,
        };
      case "circle":
      case "grid":
        return { name, padding: 35, animate: false };
      default:
        return { name: "cose", animate: false, fit: true, padding: 35 };
    }
  }

  // ---- details panel -------------------------------------------------------
  function showNodeDetails(n) {
    selectedNodeId = n.id;
    $("details").className = "details";
    $("details").innerHTML =
      `<div class="name">${esc(n.name)}</div>` +
      `<div>Type: ${esc(n.type)}</div><div>ID: ${esc(n.id)}</div>` +
      `<div class="node-actions">` +
      `<button type="button" class="secondary" data-set="source">Set as source</button>` +
      `<button type="button" class="secondary" data-set="target">Set as target</button></div>` +
      `<pre>${esc(JSON.stringify(n.properties || {}, null, 2))}</pre>`;
  }

  function showEdgeDetails(edge) {
    selectedNodeId = null;
    $("details").className = "details";
    $("details").innerHTML =
      `<div class="name">${esc(edge.data("label"))}</div>` +
      `<div>From: ${esc(nodeLabel(edge.data("source")))}</div>` +
      `<div>To: ${esc(nodeLabel(edge.data("target")))}</div>` +
      `<pre>${esc(JSON.stringify(edge.data("properties") || {}, null, 2))}</pre>`;
  }

  $("details").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-set]");
    if (btn && selectedNodeId) $(btn.dataset.set).value = selectedNodeId;
  });

  // ---- rendering ------------------------------------------------------------
  function render(data) {
    nodeById = new Map(data.nodes.map((n) => [n.id, n]));
    selectedNodeId = null;
    lastPaths = [];

    $("nodeCount").textContent = data.nodes.length;
    $("edgeCount").textContent = data.edges.length;
    $("fileCount").textContent = (data.source_files || []).length;
    $("status").textContent = "Imported";
    $("empty").style.display = data.nodes.length ? "none" : "flex";
    $("details").className = "details muted";
    $("details").textContent = "Nothing selected.";
    $("search").value = "";
    $("pathResult").textContent = "Choose source and target nodes.";

    const types = [...new Set(data.nodes.map((n) => n.type || "Unknown"))].sort();
    $("typeFilter").innerHTML =
      '<option value="">All node types</option>' +
      types.map((t) => `<option value="${esc(t)}">${esc(t)}</option>`).join("");

    $("nodeNames").innerHTML = data.nodes
      .slice(0, MAX_DATALIST)
      .map((n) => `<option value="${esc(n.name)}"></option>`)
      .join("");

    const warnings = [...(data.warnings || [])];
    if (data.nodes.length > HUGE_GRAPH) {
      warnings.push(`Large graph (${data.nodes.length} nodes): rendering and layout may be slow. Consider importing a subset.`);
    }
    showWarnings(warnings);

    const elements = [
      ...data.nodes.map((n) => ({
        data: { id: n.id, label: n.name, type: n.type || "Unknown", color: typeColor(n.type) },
      })),
      ...data.edges
        .filter((e) => nodeById.has(e.source) && nodeById.has(e.target))
        .map((e) => ({
          data: {
            id: EDGE_PREFIX + e.id, rid: e.id, source: e.source, target: e.target,
            label: e.type || "Related", properties: e.properties || {},
          },
        })),
    ];

    const layoutName = data.nodes.length <= 800 ? "cose" : "concentric";
    $("layout").value = layoutName;

    if (cy) cy.destroy();
    const big = data.nodes.length > LARGE_GRAPH;
    cy = cytoscape({
      container: $("cy"),
      elements,
      style: STYLE,
      layout: layoutOptions(layoutName),
      minZoom: 0.05,
      maxZoom: 4,
      hideEdgesOnViewport: big,
      textureOnViewport: big,
    });

    cy.on("tap", "node", (evt) => showNodeDetails(nodeById.get(evt.target.id())));
    cy.on("tap", "edge", (evt) => showEdgeDetails(evt.target));
  }

  async function loadGraph() {
    const r = await fetch("/api/graph", { cache: "no-store" });
    if (!r.ok) throw new Error("Could not load graph");
    render(await r.json());
  }

  // ---- import ---------------------------------------------------------------
  $("file").addEventListener("change", async (e) => {
    const input = e.target;
    const f = input.files[0];
    if (!f) return;
    $("status").textContent = "Importing...";
    const fd = new FormData();
    fd.append("file", f);
    try {
      const r = await fetch("/api/import", { method: "POST", body: fd });
      const result = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(errorMessage(result.detail, `Import failed (${r.status})`));
      await loadGraph();
      $("pathResult").textContent =
        `Imported ${result.node_count} nodes and ${result.edge_count} relationships.`;
    } catch (err) {
      $("status").textContent = "Import failed";
      showWarnings([err.message]);
    } finally {
      input.value = ""; // allow re-importing the same file
    }
  });

  // ---- toolbar --------------------------------------------------------------
  $("fit").addEventListener("click", () => cy && cy.fit(undefined, 35));

  $("layout").addEventListener("change", (e) => {
    if (cy) cy.layout(layoutOptions(e.target.value)).run();
  });

  let searchTimer = null;
  $("search").addEventListener("input", (e) => {
    if (!cy) return;
    const q = e.target.value.trim().toLowerCase();
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      cy.batch(() => {
        cy.nodes().forEach((n) => {
          const hit = !q || n.data("label").toLowerCase().includes(q) || n.id().toLowerCase().includes(q);
          n.toggleClass("dim", !hit);
        });
      });
    }, 150);
  });

  $("typeFilter").addEventListener("change", (e) => {
    if (!cy) return;
    const t = e.target.value;
    cy.batch(() => {
      cy.nodes().forEach((n) => n.toggleClass("hidden", Boolean(t) && n.data("type") !== t));
      cy.edges().forEach((ed) =>
        ed.toggleClass("hidden", ed.source().hasClass("hidden") || ed.target().hasClass("hidden")));
    });
  });

  // ---- path search ----------------------------------------------------------
  function clearHighlight() {
    if (cy) cy.elements().removeClass("faded highlight");
  }

  function highlightPaths(paths) {
    const eles = [];
    paths.forEach((p) => {
      p.nodes.forEach((id) => eles.push(cy.getElementById(id)[0]));
      p.hops.forEach((hop) => hop.forEach((e) => eles.push(cy.getElementById(EDGE_PREFIX + e.id)[0])));
    });
    cy.batch(() => {
      clearHighlight();
      cy.elements().addClass("faded");
      cy.collection(eles.filter(Boolean)).removeClass("faded").addClass("highlight");
    });
  }

  function describePath(p) {
    return p.nodes.map((id, i) => {
      const hop = p.hops[i] ? ` —[${p.hops[i].map((e) => e.type).join("/")}]→ ` : "";
      return nodeLabel(id) + hop;
    }).join("");
  }

  $("clearPath").addEventListener("click", () => {
    clearHighlight();
    $("pathResult").textContent = "Highlight cleared.";
  });

  $("pathResult").addEventListener("click", (e) => {
    const btn = e.target.closest("button[data-path]");
    if (btn && cy) highlightPaths([lastPaths[Number(btn.dataset.path)]]);
  });

  $("findPath").addEventListener("click", async () => {
    if (!cy) return;
    const source = $("source").value.trim();
    const target = $("target").value.trim();
    if (!source || !target) {
      $("pathResult").textContent = "Enter both source and target.";
      return;
    }
    try {
      const url = `/api/paths?source=${encodeURIComponent(source)}&target=${encodeURIComponent(target)}`;
      const r = await fetch(url, { cache: "no-store" });
      const d = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(errorMessage(d.detail, `Request failed (${r.status})`));

      lastPaths = d.paths;
      clearHighlight();
      if (!d.count) {
        $("pathResult").textContent = "No directed path found in imported relationships (within the hop limit).";
        return;
      }
      highlightPaths(lastPaths);
      const items = lastPaths
        .map((p, i) => `<li><button type="button" class="linklike" data-path="${i}">${esc(describePath(p))}</button></li>`)
        .join("");
      $("pathResult").innerHTML =
        `Found ${d.count} path(s), shortest first${d.timed_out ? " (search timed out, list may be incomplete)" : ""}. ` +
        `Click a path to isolate it. These are graph relationships, not proof of exploitability.` +
        `<ol class="path-list">${items}</ol>`;
    } catch (err) {
      $("pathResult").textContent = err.message;
    }
  });
})();
