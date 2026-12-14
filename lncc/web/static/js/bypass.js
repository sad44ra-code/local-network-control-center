/* Filtering Bypass Mode page (Hiddify). */
(() => {
  "use strict";
  const L = window.LNCC;
  const { $, t, api, toast, escapeHtml, pill, badge } = L;

  let status = {};
  let routeMode = {};

  async function loadRouteMode() {
    try {
      routeMode = await api("/api/hotspot/route-mode");
      renderRouteMode();
    } catch (_) { /* ignore */ }
  }

  function renderRouteMode() {
    const pillEl = $("#route-mode-pill");
    if (!pillEl) return;
    const direct = routeMode.mode === "direct";
    pillEl.className = `pill ${direct ? "warn" : "ok"}`;
    pillEl.innerHTML = `<span class="dot"></span>${escapeHtml(direct ? t("route_direct") : t("route_via_vpn"))}`;
    const path = routeMode.vpn_path === "hiddify_desktop" ? t("vpn_path_hiddify")
      : routeMode.vpn_path === "none" ? t("vpn_path_none") : (routeMode.vpn_path || "—");
    const watchdog = routeMode.auto_fallback ? ` · ${t("auto_fallback_active")}`
      : routeMode.vpn_healthy === false ? ` · ${t("vpn_unhealthy")}` : "";
    $("#route-mode-text").textContent = `${direct ? t("route_direct_active") : t("route_vpn_active")} · ${path}${watchdog}`;
    ["#route-mode-vpn", "#route-mode-direct"].forEach((sel) => { const b = $(sel); if (b) b.disabled = false; });
    $("#route-mode-vpn")?.classList.toggle("primary", !direct);
    $("#route-mode-direct")?.classList.toggle("primary", direct);
  }

  async function setRouteMode(mode) {
    try {
      routeMode = await api("/api/hotspot/route-mode", { method: "POST", body: { mode } });
      toast(t("saved"), "ok");
      renderRouteMode();
    } catch (err) { toast(err.message, "bad"); }
  }

  function warning(kind, title, text) {
    return `<div class="banner ${kind}">
      <svg><use href="#i-${kind === "ok" ? "check" : kind === "bad" ? "warning" : "info"}"></use></svg>
      <div>${title ? `<div class="banner-title">${escapeHtml(title)}</div>` : ""}<div>${escapeHtml(text)}</div></div>
    </div>`;
  }

  function render(data) {
    status = data || {};
    const connected = Boolean(status.connected);
    const running = Boolean(status.running);
    const desktop = Boolean(status.desktop_tunnel_active);
    const effective = status.effective_mode || (running ? "lncc" : desktop ? "desktop_external" : "none");
    const pillEl = $("#bypass-status-pill");
    const activeVpn = effective !== "none";
    pillEl.className = `pill ${activeVpn ? "ok" : "neutral"}`;
    pillEl.innerHTML = `<span class="dot"></span>${escapeHtml(activeVpn ? t("connected") : t("not_connected"))}`;

    const toggle = $("#bypass-toggle");
    toggle.disabled = false;
    const stopMode = activeVpn;
    toggle.querySelector("span").textContent = stopMode ? t("stop_bypass") : t("start_bypass");
    toggle.querySelector("use").setAttribute("href", stopMode ? "#i-stop" : "#i-play");
    toggle.classList.toggle("danger", stopMode);
    toggle.classList.toggle("primary", !stopMode);
    $("#bypass-refresh").disabled = !status.installed;

    $("#bypass-state").textContent = effective === "lncc" ? t("connected")
      : effective === "desktop_external" ? t("vpn_desktop_active")
      : t("not_connected");
    $("#bypass-state-sub").textContent = status.unavailable ? t("helper_offline")
      : effective === "lncc" ? (status.selected_config || "")
      : effective === "desktop_external" ? t("vpn_desktop_external_note")
      : t("bypass_inactive_note");
    $("#bypass-config").textContent = effective === "desktop_external"
      ? t("external_tunnel") : (status.selected_config || "—");
    $("#bypass-latency").textContent = status.latency_ms != null ? `${status.latency_ms} ms` : "—";
    $("#bypass-uptime").textContent = status.uptime_seconds != null ? L.formatDuration(status.uptime_seconds) : "—";

    const note = $("#bypass-note");
    note.className = `banner ${activeVpn ? "ok" : "info"}`;
    note.innerHTML = `<svg><use href="#i-info"></use></svg><div>${escapeHtml(
      effective === "desktop_external" ? t("vpn_desktop_note")
        : activeVpn ? t("bypass_active_note") : t("bypass_inactive_note"))}</div>`;

    $("#env-cli").textContent = status.cli_path || t("not_configured");
    $("#env-hotspot").innerHTML = status.hotspot_running
      ? pill(t("running"), "ok")
      : pill(status.hotspot_available ? t("stopped") : t("unavailable"), "neutral");
    $("#env-app").textContent = status.desktop_app_running
      ? `${t("running")} (${(status.desktop_processes || []).join(", ")})`
      : t("not_connected");
    $("#env-subscription").textContent = status.subscription_configured || status.config_path_configured
      ? t("configured") : t("not_configured");
    $("#env-ports").textContent = status.port_conflict
      ? `${(status.conflict_ports || []).join(", ")} (${t("port_conflict_title")})`
      : `${status.mixed_port_free ? "✓" : "✗"} ${status.mixed_port ?? "—"} · ${status.web_port_free ? "✓" : "✗"} ${status.web_port ?? "—"}`;

    const warnings = [];
    if (status.unavailable) warnings.push(warning("bad", t("helper_offline"), t("helper_offline_hint")));
    if (desktop && !running) {
      warnings.push(warning("info", t("vpn_via_desktop_title"), t("vpn_via_desktop_note")));
    } else if (status.port_conflict && status.desktop_app_running) {
      warnings.push(warning("warn", t("hiddify_desktop_title"), t("hiddify_desktop_note")));
    }
    if (!status.installed && !desktop && !status.unavailable)
      warnings.push(warning("warn", t("cli_missing_title"), t("cli_missing_text")));
    if (!status.subscription_configured && !status.config_path_configured && !status.unavailable)
      warnings.push(warning("info", null, t("subscription_missing")));
    if (!status.hotspot_running && status.hotspot_available === false)
      warnings.push(warning("warn", t("hotspot"), t("hotspot_required")));
    if (status.last_error && !desktop) warnings.push(warning("bad", t("last_error"), status.last_error));
    $("#bypass-warnings").innerHTML = warnings.join("");

    const body = $("#bypass-tested-body");
    const tested = status.tested || [];
    if (!tested.length) {
      body.innerHTML = `<tr><td colspan="4" class="muted">${escapeHtml(t("no_configs"))}</td></tr>`;
    } else {
      body.innerHTML = tested.map((row, index) => `
        <tr>
          <td data-label="${escapeHtml(t("config_name"))}"><div class="cell-main"><span class="device-avatar">${index + 1}</span><span class="cell-title">${escapeHtml(row.name || "—")}</span></div></td>
          <td data-label="${escapeHtml(t("latency"))}" class="num">${row.latency_ms != null ? `${escapeHtml(String(row.latency_ms))} ms` : "—"}</td>
          <td data-label="${escapeHtml(t("result"))}">${row.ok ? badge(t("working"), "ok") : badge(t("failed"), "bad")}</td>
          <td data-label="${escapeHtml(t("details"))}" class="muted">${escapeHtml(row.error || "—")}</td>
        </tr>`).join("");
    }
  }

  async function load() {
    try {
      render(await api("/api/bypass"));
    } catch (err) {
      if (err.status === 401) window.location.href = "/login";
      else toast(err.message, "bad");
    }
  }

  $("#bypass-toggle")?.addEventListener("click", async () => {    if (status.running) {
      if (!(await L.confirm({ title: t("stop_bypass"), message: t("confirm_stop_bypass"), confirmLabel: t("stop"), danger: true }))) return;
    }
    const button = $("#bypass-toggle");
    button.disabled = true;
    try {
      if (status.running) {
        await api("/api/bypass/stop", { method: "POST" });
        toast(t("saved"), "ok");
      } else {
        await api("/api/bypass/start", { method: "POST", body: { refresh: false } });
        toast(t("connected"), "ok");
      }
    } catch (err) {
      toast(err.message, "bad");
    }
    await load();
  });

  $("#bypass-refresh")?.addEventListener("click", async () => {
    if (!(await L.confirm({
      title: t("update_subscription"),
      message: t("refresh_confirm_text"),
      confirmLabel: t("refresh"),
    }))) return;
    const button = $("#bypass-refresh");
    button.disabled = true;
    toast(t("loading"));
    try {
      const result = await api("/api/bypass/refresh", { method: "POST" });
      toast(`${t("selected_config")}: ${result.selected} (${result.latency_ms} ms)`, "ok");
    } catch (err) {
      toast(err.message, "bad");
    }
    await load();
  });

  $("#route-mode-vpn")?.addEventListener("click", () => setRouteMode("vpn"));
  $("#route-mode-direct")?.addEventListener("click", () => setRouteMode("direct"));

  loadRouteMode();
  L.poll(load, 15000);
})();
