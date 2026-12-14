/* Common frontend utilities: API, i18n, formatting, charts, modals, polling. */
(() => {
  "use strict";
  const LNCC = (window.LNCC = window.LNCC || {});
  const i18n = LNCC.i18n || {};

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

  function t(key, fallback) {
    return i18n[key] || fallback || key;
  }

  function escapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
    }[ch]));
  }

  async function api(path, options = {}) {
    const opts = { credentials: "same-origin", ...options };
    const method = (opts.method || "GET").toUpperCase();
    opts.headers = { Accept: "application/json", ...(opts.headers || {}) };
    if (opts.body && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      if (typeof opts.body !== "string") opts.body = JSON.stringify(opts.body);
    }
    if (method !== "GET" && method !== "HEAD") {
      opts.headers["X-CSRF-Token"] = LNCC.csrf || "";
    }
    const res = await fetch(path, opts);
    let data = null;
    const text = await res.text();
    try { data = text ? JSON.parse(text) : null; } catch (_) { data = { detail: text }; }
    if (!res.ok) {
      const detail = data && data.detail;
      let message;
      if (detail && typeof detail === "object") message = detail.message || detail.code;
      else if (typeof detail === "string") message = detail;
      else message = `HTTP ${res.status}`;
      const err = new Error(message);
      err.status = res.status;
      err.code = detail && typeof detail === "object" ? detail.code : undefined;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function toast(message, kind = "") {
    const root = $("#toast-root");
    if (!root) return;
    const node = document.createElement("div");
    node.className = `toast ${kind}`;
    node.innerHTML = `<span class="toast-icon">${icon(kind === "bad" ? "warning" : kind === "ok" ? "check" : "info")}</span><span>${escapeHtml(message)}</span>`;
    root.appendChild(node);
    setTimeout(() => {
      node.style.opacity = "0";
      node.style.transform = "translateY(6px)";
      node.style.transition = "all 200ms ease";
      setTimeout(() => node.remove(), 220);
    }, kind === "bad" ? 6000 : 3200);
  }

  function icon(name, cls = "") {
    return `<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"></use></svg>`;
  }

  /* ------------------------------------------------------------- formatting */
  function formatBytes(value, perSecond = false) {
    if (value === null || value === undefined || Number.isNaN(Number(value))) return "—";
    let v = Number(value);
    const units = ["B", "KB", "MB", "GB", "TB", "PB"];
    let i = 0;
    while (v >= 1000 && i < units.length - 1) { v /= 1000; i += 1; }
    const digits = v >= 100 ? 0 : v >= 10 ? 1 : 2;
    return `${v.toFixed(digits)} ${units[i]}${perSecond ? "/s" : ""}`;
  }

  function formatDuration(seconds) {
    if (seconds === null || seconds === undefined) return "—";
    let s = Math.max(0, Math.round(Number(seconds)));
    const d = Math.floor(s / 86400); s -= d * 86400;
    const h = Math.floor(s / 3600); s -= h * 3600;
    const m = Math.floor(s / 60); s -= m * 60;
    if (d) return `${d}d ${h}h`;
    if (h) return `${h}h ${m}m`;
    if (m) return `${m}m ${s}s`;
    return `${s}s`;
  }

  function timeAgo(ts) {
    if (!ts) return "—";
    const seconds = Math.max(0, Math.floor(Date.now() / 1000 - Number(ts)));
    if (seconds < 60) return t("just_now", "just now");
    if (seconds < 3600) return `${Math.floor(seconds / 60)} ${t("minutes", "min")}`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)} ${t("hours", "h")}`;
    return `${Math.floor(seconds / 86400)} ${t("days", "d")}`;
  }

  function dateTime(ts) {
    if (!ts) return "—";
    const d = new Date(Number(ts) * 1000);
    return d.toLocaleString(LNCC.lang === "fa" ? "fa-IR" : undefined, {
      dateStyle: "medium", timeStyle: "short",
    });
  }

  function dash(value) {
    if (value === null || value === undefined || value === "") return "—";
    return value;
  }

  function badge(text, kind = "") {
    return `<span class="badge ${kind}">${escapeHtml(text)}</span>`;
  }

  function pill(text, kind = "", dot = true) {
    return `<span class="pill ${kind}">${dot ? '<span class="dot"></span>' : ""}${escapeHtml(text)}</span>`;
  }

  /* ----------------------------------------------------------------- charts */
  function setupCanvas(canvas) {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const rect = canvas.getBoundingClientRect();
    const w = Math.max(10, rect.width), h = Math.max(10, rect.height);
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
    }
    const ctx = canvas.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return { ctx, w, h };
  }

  function drawLineChart(canvas, series, options = {}) {
    if (!canvas) return;
    const { ctx, w, h } = setupCanvas(canvas);
    ctx.clearRect(0, 0, w, h);
    const pad = { top: 8, right: 6, bottom: 4, left: 6 };
    const innerW = w - pad.left - pad.right;
    const innerH = h - pad.top - pad.bottom;
    const all = series.flatMap((s) => s.values.filter((v) => Number.isFinite(v)));
    const max = Math.max(options.minMax || 1, ...all);
    const len = Math.max(1, ...series.map((s) => s.values.length));
    ctx.strokeStyle = "rgba(255,255,255,0.045)";
    ctx.lineWidth = 1;
    for (let i = 0; i <= 3; i += 1) {
      const y = pad.top + (innerH * i) / 3;
      ctx.beginPath(); ctx.moveTo(pad.left, y); ctx.lineTo(w - pad.right, y); ctx.stroke();
    }
    series.forEach((s) => {
      const values = s.values;
      if (values.length < 2) return;
      const step = innerW / Math.max(1, len - 1);
      const start = innerW - step * (values.length - 1);
      const points = values.map((v, i) => [
        pad.left + start + i * step,
        pad.top + innerH - (Math.max(0, v) / max) * innerH,
      ]);
      const grad = ctx.createLinearGradient(0, pad.top, 0, h);
      grad.addColorStop(0, s.fill || "rgba(25,195,125,0.16)");
      grad.addColorStop(1, "rgba(25,195,125,0)");
      ctx.beginPath();
      points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.lineTo(points[points.length - 1][0], pad.top + innerH);
      ctx.lineTo(points[0][0], pad.top + innerH);
      ctx.closePath();
      ctx.fillStyle = grad; ctx.fill();
      ctx.beginPath();
      points.forEach(([x, y], i) => (i ? ctx.lineTo(x, y) : ctx.moveTo(x, y)));
      ctx.strokeStyle = s.color || "#19c37d";
      ctx.lineWidth = 1.6; ctx.lineJoin = "round"; ctx.lineCap = "round";
      ctx.stroke();
    });
  }

  function sparkline(canvas, values, color = "#19c37d") {
    drawLineChart(canvas, [{ values, color, fill: "rgba(25,195,125,0.14)" }]);
  }

  /* ------------------------------------------------------------------ modal */
  function closeModal() {
    const root = $("#modal-root");
    if (root) root.innerHTML = "";
  }

  function openModal({ title, body, actions = [], wide = false, onOpen }) {
    const root = $("#modal-root");
    if (!root) return;
    const actionHtml = actions.map((a, i) =>
      `<button class="btn ${a.kind || ""}" data-modal-action="${i}" ${a.disabled ? "disabled" : ""}>${escapeHtml(a.label)}</button>`
    ).join("");
    root.innerHTML = `
      <div class="modal-backdrop" data-modal-backdrop>
        <div class="modal ${wide ? "wide" : ""}" role="dialog" aria-modal="true" aria-label="${escapeHtml(title || "")}">
          <div class="modal-head">
            <h2>${escapeHtml(title || "")}</h2>
            <button class="btn icon ghost" data-modal-close aria-label="${escapeHtml(t("close"))}">${icon("x")}</button>
          </div>
          <div class="modal-body">${body || ""}</div>
          ${actionHtml ? `<div class="modal-actions">${actionHtml}</div>` : ""}
        </div>
      </div>`;
    const backdrop = $("[data-modal-backdrop]", root);
    backdrop.addEventListener("click", (e) => { if (e.target === backdrop) closeModal(); });
    $$("[data-modal-close]", root).forEach((b) => b.addEventListener("click", closeModal));
    actions.forEach((a, i) => {
      const btn = $(`[data-modal-action="${i}"]`, root);
      if (btn) btn.addEventListener("click", () => { (a.onClick || closeModal)(); });
    });
    document.addEventListener("keydown", function esc(e) {
      if (e.key === "Escape") { closeModal(); document.removeEventListener("keydown", esc); }
    });
    if (onOpen) onOpen(root);
  }

  function confirmDialog({ title, message, confirmLabel, danger = false }) {
    return new Promise((resolve) => {
      openModal({
        title,
        body: `<p style="margin:0">${escapeHtml(message)}</p>`,
        actions: [
          { label: t("cancel"), kind: "ghost", onClick: () => { closeModal(); resolve(false); } },
          { label: confirmLabel || t("confirm"), kind: danger ? "danger" : "primary",
            onClick: () => { closeModal(); resolve(true); } },
        ],
      });
    });
  }

  /* ------------------------------------------------------------------ polling */
  function poll(fn, intervalMs) {
    let stopped = false;
    let timer = null;
    async function run() {
      if (stopped) return;
      if (!document.hidden) {
        try { await fn(); } catch (err) { console.warn(err); }
      }
      if (!stopped) timer = setTimeout(run, intervalMs);
    }
    run();
    return () => { stopped = true; if (timer) clearTimeout(timer); };
  }

  async function copyText(text) {
    try {
      await navigator.clipboard.writeText(text);
      toast(t("copied"), "ok");
    } catch (_) {
      toast(t("copy") + ": " + text);
    }
  }

  function skeleton(lines = 3) {
    return `<div class="stack" style="gap:8px">${Array.from({ length: lines }, () =>
      `<div class="skeleton" style="height:12px;width:${60 + Math.random() * 35}%"></div>`).join("")}</div>`;
  }

  function emptyState(title, text, iconName = "info") {
    return `<div class="empty-state">${icon(iconName)}
      <div class="empty-title">${escapeHtml(title)}</div>
      ${text ? `<div class="empty-text">${escapeHtml(text)}</div>` : ""}
    </div>`;
  }

  /* ----------------------------------------------------------------- menu */
  document.addEventListener("DOMContentLoaded", () => {
    const btn = $("#menu-btn");
    const sidebar = $("#sidebar");
    if (btn && sidebar) {
      btn.addEventListener("click", () => {
        const open = sidebar.classList.toggle("open");
        btn.setAttribute("aria-expanded", String(open));
      });
      document.addEventListener("click", (e) => {
        if (!sidebar.contains(e.target) && !btn.contains(e.target)) {
          sidebar.classList.remove("open");
          btn.setAttribute("aria-expanded", "false");
        }
      });
    }
  });

  LNCC.$ = $; LNCC.$$ = $$; LNCC.t = t; LNCC.api = api; LNCC.toast = toast;
  LNCC.icon = icon; LNCC.escapeHtml = escapeHtml; LNCC.formatBytes = formatBytes;
  LNCC.formatDuration = formatDuration; LNCC.timeAgo = timeAgo; LNCC.dateTime = dateTime;
  LNCC.dash = dash; LNCC.badge = badge; LNCC.pill = pill; LNCC.drawLineChart = drawLineChart;
  LNCC.sparkline = sparkline; LNCC.openModal = openModal; LNCC.closeModal = closeModal;
  LNCC.confirm = confirmDialog; LNCC.poll = poll; LNCC.copyText = copyText;
  LNCC.skeleton = skeleton; LNCC.emptyState = emptyState;
})();
