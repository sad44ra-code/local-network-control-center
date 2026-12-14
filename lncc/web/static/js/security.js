/* Security center: alerts, acknowledgement, thresholds and event timeline. */
(() => {
  "use strict";
  const L = window.LNCC;
  const { $, $$, t, api, toast, escapeHtml, badge, timeAgo, dateTime, formatBytes } = L;

  let filter = "all";
  let alerts = [];

  const SEVERITY = { critical: "bad", warning: "warn", info: "info" };
  const KIND_ICON = {
    new_device: "devices", blocked_attempt: "lock", config_change: "settings",
    internet_down: "globe", traffic_spike: "activity", device_quota: "download",
    upload_heavy: "upload", allowlist_block: "shield", upstream_changed: "link",
    hotspot_recovery_failed: "wifi",
  };

  function metricLine(a) {
    if (a.metric == null && a.value == null) return "";
    const parts = [];
    if (a.metric) parts.push(`${t("metric")}: ${a.metric}`);
    if (a.value != null) parts.push(`${t("value")}: ${a.metric && a.metric.includes("bytes") ? formatBytes(a.value) : Number(a.value).toLocaleString()}`);
    if (a.threshold != null) parts.push(`${t("threshold")}: ${a.metric && a.metric.includes("bytes") ? formatBytes(a.threshold) : Number(a.threshold).toLocaleString()}`);
    return parts.join(" · ");
  }

  function renderAlerts() {
    const root = $("#alerts-full");
    const list = filter === "open" ? alerts.filter((a) => !a.acknowledged) : alerts;
    $("#alerts-count-pill").innerHTML = `<span class="dot"></span>${escapeHtml(String(alerts.filter((a) => !a.acknowledged).length))} ${escapeHtml(t("alerts"))}`;
    if (!list.length) {
      root.innerHTML = L.emptyState(t("no_alerts"), "", "check");
      return;
    }
    root.innerHTML = list.map((a) => `
      <div class="list-item" style="align-items:flex-start">
        <span class="list-icon" style="${a.severity === "critical" ? "color:var(--danger);background:var(--danger-soft)" : a.severity === "warning" ? "color:var(--warning);background:var(--warning-soft)" : ""}">
          ${L.icon(KIND_ICON[a.kind] || "alert")}
        </span>
        <div class="list-body">
          <div class="row" style="gap:7px;margin-bottom:2px">
            <span class="list-title">${escapeHtml(a.title)}</span>
            ${badge(a.severity || "info", SEVERITY[a.severity] || "")}
            ${a.acknowledged ? badge(t("acknowledged"), "ok") : ""}
          </div>
          <div class="list-sub" style="margin-bottom:5px">${escapeHtml(a.detail)}</div>
          <div class="faint" style="font-size:11px">${escapeHtml([a.device_label || a.mac, metricLine(a)].filter(Boolean).join(" · "))}</div>
        </div>
        <div class="stack" style="gap:6px;align-items:flex-end">
          <span class="list-time" title="${escapeHtml(dateTime(a.ts))}">${escapeHtml(timeAgo(a.ts))}</span>
          ${!a.acknowledged ? `<button class="btn sm ghost" data-ack="${a.id}">${escapeHtml(t("acknowledge"))}</button>` : ""}
        </div>
      </div>`).join("");
  }

  async function loadAlerts() {
    try {
      const data = await api("/api/security/alerts?limit=100");
      alerts = data.alerts || [];
      renderAlerts();
    } catch (err) { if (err.status === 401) window.location.href = "/login"; }
  }

  async function loadThresholds() {
    try {
      const data = await api("/api/security/thresholds");
      $("#th-download").value = data.download_alert_mbps;
      $("#th-upload").value = data.upload_alert_mbps;
      $("#th-device").value = data.device_daily_limit_gb;
      $("#th-allowlist").checked = Boolean(data.allowlist_mode);
    } catch (err) { toast(err.message, "bad"); }
  }

  async function loadEvents() {
    try {
      const data = await api("/api/security/events?limit=60");
      const root = $("#network-events");
      const rows = [
        ...(data.network_events || []).map((e) => ({ ...e, group: "network" })),
        ...(data.events || []).map((e) => ({ ...e, group: "event" })),
      ].sort((a, b) => b.ts - a.ts).slice(0, 14);
      if (!rows.length) { root.innerHTML = L.emptyState(t("no_data"), "", "clock"); return; }
      root.innerHTML = rows.map((e) => `
        <div class="list-item">
          <span class="list-icon">${L.icon(e.group === "network" ? "link" : "clock")}</span>
          <div class="list-body">
            <div class="list-title">${escapeHtml(e.kind)}</div>
            <div class="list-sub">${escapeHtml(e.detail)}</div>
          </div>
          <span class="list-time">${escapeHtml(timeAgo(e.ts))}</span>
        </div>`).join("");
    } catch (err) { toast(err.message, "bad"); }
  }

  $("#alerts-full")?.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-ack]");
    if (!btn) return;
    try {
      await api(`/api/security/alerts/${btn.dataset.ack}/acknowledge`, { method: "POST" });
      toast(t("saved"), "ok");
      loadAlerts();
    } catch (err) { toast(err.message, "bad"); }
  });

  $("#alert-filters")?.addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    $$("#alert-filters .chip").forEach((c) => c.classList.toggle("active", c === chip));
    filter = chip.dataset.filter;
    renderAlerts();
  });

  $("#thresholds-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await api("/api/security/thresholds", { method: "POST", body: {
        download_alert_mbps: Number($("#th-download").value),
        upload_alert_mbps: Number($("#th-upload").value),
        device_daily_limit_gb: Number($("#th-device").value),
        allowlist_mode: $("#th-allowlist").checked,
      }});
      toast(t("saved"), "ok");
      loadThresholds();
    } catch (err) { toast(err.message, "bad"); }
  });

  async function loadUnknown() {
    try {
      const data = await api("/api/devices?flag=unknown&state=online");
      const list = data.devices || [];
      const root = $("#unknown-devices");
      if (!list.length) {
        root.innerHTML = L.emptyState(t("no_alerts"), "", "check");
        return;
      }
      root.innerHTML = list.map((d) => `
        <div class="list-item">
          <span class="device-avatar online">${escapeHtml((d.hostname || d.mac).slice(0, 2))}</span>
          <div class="list-body">
            <div class="list-title">${escapeHtml(d.label || d.hostname || d.mac)}</div>
            <div class="list-sub">${escapeHtml([d.ip, d.vendor].filter(Boolean).join(" · "))}</div>
          </div>
          <a class="btn sm" href="/devices">${escapeHtml(t("details"))}</a>
        </div>`).join("");
    } catch (_) { /* ignore */ }
  }

  loadThresholds();
  loadEvents();
  loadUnknown();
  L.poll(loadAlerts, 10000);
  L.poll(loadEvents, 30000);
  L.poll(loadUnknown, 20000);
})();
