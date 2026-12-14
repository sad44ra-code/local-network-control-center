/* Dashboard page */
(() => {
  "use strict";
  const L = window.LNCC;
  const { $, t, api, toast, formatBytes, formatDuration, timeAgo, escapeHtml, pill, badge } = L;

  let lastHistory = [];
  let lastRates = {};

  function setPill(el, text, kind = "", dot = true) {
    if (!el) return;
    el.className = `pill ${kind}`;
    el.innerHTML = `${dot ? '<span class="dot"></span>' : ""}${escapeHtml(text)}`;
  }

  function kindBadge(kind) {
    const map = { wifi: ["Wi-Fi", "info"], ethernet: ["Ethernet", "ok"], vpn: ["VPN", "warn"],
      bridge: ["Bridge", ""], loopback: ["Loopback", ""], virtual: ["Virtual", ""] };
    const [label, cls] = map[kind] || [kind || "unknown", ""];
    return badge(label, cls);
  }

  function renderInterfaces(interfaces) {
    const body = $("#iface-table-body");
    if (!body) return;
    if (!interfaces.length) {
      body.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(t("no_data"))}</td></tr>`;
      return;
    }
    body.innerHTML = interfaces.map((i) => `
      <tr>
        <td data-label="${escapeHtml(t("interface"))}">
          <div class="cell-main">
            <span class="device-avatar ${i.is_default ? "online" : ""}">${escapeHtml((i.name || "?").slice(0, 3))}</span>
            <div>
              <div class="cell-title">${escapeHtml(i.name)}</div>
              <div class="cell-sub">${kindBadge(i.kind)}</div>
            </div>
          </div>
        </td>
        <td data-label="${escapeHtml(t("address"))}" class="mono">${escapeHtml((i.addresses || []).join(", ") || "—")}</td>
        <td data-label="${escapeHtml(t("state"))}">${pill(i.operstate || "unknown", i.operstate === "UP" ? "ok" : i.operstate === "DOWN" ? "neutral" : "warn")}</td>
        <td data-label="${escapeHtml(t("link_speed"))}" class="num">${i.speed_mbps ? `${i.speed_mbps} Mbps` : "—"}</td>
      </tr>`).join("");
  }

  function renderAlerts(alerts) {
    const list = $("#alerts-list");
    if (!list) return;
    if (!alerts.length) {
      list.innerHTML = L.emptyState(t("no_alerts"), "", "check");
      return;
    }
    const iconFor = (kind) => (kind === "blocked_attempt" ? "lock" : kind === "config_change" ? "settings" : kind === "internet_down" ? "globe" : "alert");
    list.innerHTML = alerts.map((a) => `
      <div class="list-item">
        <span class="list-icon" style="${a.severity === "critical" ? "color:var(--danger);background:var(--danger-soft)" : a.severity === "warning" ? "color:var(--warning);background:var(--warning-soft)" : ""}">
          <svg><use href="#i-${iconFor(a.kind)}"></use></svg>
        </span>
        <div class="list-body">
          <div class="list-title">${escapeHtml(a.title)}</div>
          <div class="list-sub">${escapeHtml(a.detail)}</div>
        </div>
        <span class="list-time">${escapeHtml(timeAgo(a.ts))}</span>
      </div>`).join("");
  }

  function drawChart() {
    const canvas = $("#speed-chart");
    if (!canvas || !lastHistory.length) return;
    const points = lastHistory.slice(-60);
    L.drawLineChart(canvas, [
      { values: points.map((p) => p.rx_bps), color: "#19c37d", fill: "rgba(25,195,125,0.16)" },
      { values: points.map((p) => p.tx_bps), color: "#6fa8ff", fill: "rgba(111,168,255,0.10)" },
    ]);
  }

  async function load() {
    let data;
    try {
      data = await api("/api/dashboard");
    } catch (err) {
      if (err.status === 401) window.location.href = "/login";
      $("#helper-banner")?.classList.remove("hidden");
      return;
    }
    const net = data.network || {};
    const upstream = net.upstream || {};
    const rates = data.rates || {};
    const rate = rates[upstream.name] || { rx_bps: 0, tx_bps: 0 };
    lastRates = rates;

    setPill($("#net-status-pill"), net.internet_ok ? t("internet_up") : t("internet_down"),
      net.internet_ok ? "ok" : "bad");
    setPill($("#internet-pill"), net.internet_ok ? t("online") : t("offline"),
      net.internet_ok ? "ok" : "bad");

    $("#upstream-name").textContent = upstream.name || "—";
    const kind = upstream.kind ? t(upstream.kind === "wifi" ? "wifi" : upstream.kind === "vpn" ? "vpn" : "ethernet") : "";
    const gw = upstream.gateway ? ` · ${t("gateway")} ${upstream.gateway}` : "";
    const addr = (upstream.addresses || [])[0] || "";
    $("#upstream-meta").textContent = [kind, addr, gw].filter(Boolean).join(" · ") || "—";
    if (upstream.ssid) $("#upstream-meta").textContent += ` · ${upstream.ssid}`;
    $("#latency-value").textContent = net.latency_ms != null ? `${net.latency_ms} ms` : "—";
    $("#net-uptime").textContent = formatDuration(net.uptime_seconds);
    $("#system-uptime").textContent = formatDuration(net.system_uptime_seconds);

    $("#speed-down").textContent = formatBytes(rate.rx_bps, true);
    $("#speed-up").textContent = formatBytes(rate.tx_bps, true);

    const devices = data.devices || {};
    $("#devices-count").textContent = String(devices.online ?? "—");
    $("#devices-sub").innerHTML = `${escapeHtml(String(devices.total ?? "—"))} ${escapeHtml(t("device_count"))} · ${escapeHtml(String(devices.trusted ?? 0))} ${escapeHtml(t("trusted"))}`;

    const totals = data.totals || {};
    $("#today-down").textContent = formatBytes((totals.today || {}).rx_bytes);
    $("#today-up").textContent = formatBytes((totals.today || {}).tx_bytes);
    $("#boot-down").textContent = formatBytes(totals.rx_bytes);
    $("#boot-up").textContent = formatBytes(totals.tx_bytes);

    const hs = data.hotspot || {};
    if (hs.unavailable) {
      setPill($("#hotspot-pill"), t("unavailable"), "neutral");
      $("#hotspot-meta").textContent = t("helper_offline");
      $("#hotspot-clients").textContent = "—";
    } else if (!hs.available && !hs.running) {
      setPill($("#hotspot-pill"), t("unavailable"), "neutral");
      $("#hotspot-meta").textContent = hs.availability_reason === "no_wireless_adapter"
        ? t("hotspot_unavailable_no_wifi") : (hs.availability_detail || t("unavailable"));
      $("#hotspot-clients").textContent = "—";
    } else {
      setPill($("#hotspot-pill"), hs.running ? t("running") : t("stopped"), hs.running ? "ok" : "neutral");
      $("#hotspot-meta").textContent = [hs.ssid, hs.security?.toUpperCase(), hs.channel ? `${t("channel")} ${hs.channel}` : ""].filter(Boolean).join(" · ");
      $("#hotspot-clients").textContent = String(hs.clients ?? 0);
    }

    const by = data.bypass || {};
    if (by.unavailable) {
      setPill($("#bypass-pill"), t("unavailable"), "neutral");
      $("#bypass-meta").textContent = t("helper_offline");
      $("#bypass-latency").textContent = "—";
    } else if (by.connected) {
      setPill($("#bypass-pill"), `${t("bypass_name")} · ${t("connected")}`, "ok");
      $("#bypass-meta").textContent = by.selected_config || t("not_configured");
      $("#bypass-latency").textContent = by.latency_ms != null ? `${by.latency_ms} ms` : "—";
    } else {
      setPill($("#bypass-pill"), by.port_conflict ? t("port_conflict_title") : t("not_connected"),
        by.port_conflict ? "warn" : "neutral");
      $("#bypass-meta").textContent = by.selected_config || t("bypass_inactive_note");
      $("#bypass-latency").textContent = "—";
    }

    renderInterfaces(data.interfaces || []);
    renderAlerts(data.alerts || []);

    lastHistory = data.speed_history || [];
    drawChart();

    $("#helper-banner").classList.toggle("hidden", Boolean(data.helper_available));
    $("#updated-at").textContent = new Date().toLocaleTimeString(
      window.LNCC.lang === "fa" ? "fa-IR" : undefined, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  }

  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { drawChart(); drawUsage(); }, 150);
  });

  /* ------------------------------------------------------------ usage history */
  let usagePeriod = "day";
  let usageSeries = [];

  function drawUsage() {
    const canvas = $("#usage-chart");
    if (!canvas || !usageSeries.length) return;
    L.drawLineChart(canvas, [
      { values: usageSeries.map((p) => p.rx_bytes), color: "#19c37d", fill: "rgba(25,195,125,0.15)" },
      { values: usageSeries.map((p) => p.tx_bytes), color: "#6fa8ff", fill: "rgba(111,168,255,0.10)" },
    ]);
  }

  async function loadUsage() {
    const buckets = { day: 3600, week: 21600, month: 86400 };
    const days = { day: 1, week: 7, month: 30 };
    try {
      const [usage, top] = await Promise.all([
        api(`/api/usage?period=${usagePeriod}&scope=iface&bucket=${buckets[usagePeriod]}`),
        api(`/api/top-consumers?days=${days[usagePeriod]}`),
      ]);
      usageSeries = usage.series || [];
      $("#usage-down").textContent = formatBytes((usage.totals || {}).rx_bytes);
      $("#usage-up").textContent = formatBytes((usage.totals || {}).tx_bytes);
      drawUsage();
      const list = $("#top-consumers");
      const consumers = top.consumers || [];
      list.innerHTML = consumers.length ? consumers.map((row) => `
        <div class="list-item" style="padding:8px 2px">
          <span class="device-avatar">${escapeHtml((row.label || row.mac).slice(0, 2))}</span>
          <div class="list-body">
            <div class="list-title">${escapeHtml(row.label || row.mac)}</div>
            <div class="list-sub">${escapeHtml(row.vendor || row.mac)}</div>
          </div>
          <span class="num muted" style="font-size:12px">${escapeHtml(formatBytes(row.total))}</span>
        </div>`).join("") : L.emptyState(t("no_data"), "", "activity");
    } catch (_) { /* helper/db hiccup: keep the previous chart */ }
  }

  $("#usage-periods")?.addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    L.$$("#usage-periods .chip").forEach((c) => c.classList.toggle("active", c === chip));
    usagePeriod = chip.dataset.period;
    loadUsage();
  });
  loadUsage();
  setInterval(loadUsage, 60000);

  L.poll(load, 5000);
})();
