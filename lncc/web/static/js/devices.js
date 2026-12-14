/* Devices page: inventory, tagging, blocking, details drawer. */
(() => {
  "use strict";
  const L = window.LNCC;
  const { $, $$, t, api, toast, formatBytes, timeAgo, dateTime, escapeHtml, badge, pill } = L;

  const state = { q: "", filter: "all", devices: [], counts: {} };

  function connLabel(type) {
    return ({ wifi: t("wifi"), ethernet: t("ethernet"), vpn: t("vpn"), lease: "DHCP" })[type] || type || "—";
  }

  function deviceTitle(d) {
    return d.label || d.hostname || d.mac;
  }

  function tags(d) {
    const out = [];
    if (d.blocked) out.push(badge(t("blocked"), "bad"));
    if (d.allowed) out.push(badge(t("allowed"), "info"));
    if (d.trusted) out.push(badge(t("trusted"), "ok"));
    else out.push(badge(t("unknown_tag"), ""));
    return out.join(" ");
  }

  function render() {
    const body = $("#devices-body");
    const empty = $("#devices-empty");
    const list = state.devices;
    $("#devices-count-pill").innerHTML = `<span class="dot"></span>${escapeHtml(String(state.counts.online ?? 0))} ${escapeHtml(t("online"))} · ${escapeHtml(String(state.counts.total ?? 0))} ${escapeHtml(t("device_count"))}`;
    if (!list.length) {
      body.innerHTML = "";
      empty.classList.remove("hidden");
      empty.innerHTML = L.emptyState(t("no_devices"), "", "devices");
      return;
    }
    empty.classList.add("hidden");
    body.innerHTML = list.map((d) => `
      <tr>
        <td data-label="${escapeHtml(t("device"))}">
          <div class="cell-main">
            <span class="device-avatar ${d.online ? "online" : ""}">${escapeHtml((d.hostname || d.mac).slice(0, 2))}</span>
            <div style="min-width:0">
              <div class="cell-title">${escapeHtml(deviceTitle(d))}</div>
              <div class="cell-sub">${escapeHtml(d.vendor || t("unknown"))}</div>
            </div>
          </div>
        </td>
        <td data-label="${escapeHtml(t("ip_address"))}" class="mono">${escapeHtml(d.ip || "—")}</td>
        <td data-label="${escapeHtml(t("mac_address"))}" class="mono">${escapeHtml(d.mac)}</td>
        <td data-label="${escapeHtml(t("connection"))}">${escapeHtml(connLabel(d.connection_type))}</td>
        <td data-label="${escapeHtml(t("traffic"))}" class="num">
          <span style="color:var(--accent)">↓ ${escapeHtml(formatBytes(d.rx_bps, true))}</span><br>
          <span style="color:var(--info)">↑ ${escapeHtml(formatBytes(d.tx_bps, true))}</span>
          ${(d.rx_bytes != null || d.tx_bytes != null) ? `<div class="cell-sub">${escapeHtml(formatBytes(d.rx_bytes))} / ${escapeHtml(formatBytes(d.tx_bytes))}</div>` : ""}
        </td>
        <td data-label="${escapeHtml(t("state"))}">
          ${pill(d.online ? t("online") : t("offline"), d.online ? "ok" : "neutral")}
          <div class="tag-row" style="margin-top:5px">${tags(d)}</div>
        </td>
        <td data-label="${escapeHtml(t("actions"))}" class="cell-actions">
          <div class="row" style="justify-content:flex-end;gap:5px">
            <button class="btn icon sm" data-action="details" data-mac="${escapeHtml(d.mac)}" title="${escapeHtml(t("details"))}">${L.icon("eye")}</button>
            <button class="btn icon sm ${d.blocked ? "danger" : ""}" data-action="block" data-mac="${escapeHtml(d.mac)}" title="${escapeHtml(d.blocked ? t("unblock") : t("block"))}">${L.icon(d.blocked ? "check" : "lock")}</button>
            <button class="btn icon sm" data-action="trust" data-mac="${escapeHtml(d.mac)}" title="${escapeHtml(t("trust"))}">${L.icon("shield")}</button>
          </div>
        </td>
      </tr>`).join("");
  }

  async function load() {
    try {
      const params = new URLSearchParams();
      if (state.q) params.set("q", state.q);
      if (state.filter === "online") params.set("state", "online");
      if (["blocked", "trusted", "unknown"].includes(state.filter)) params.set("flag", state.filter);
      const data = await api(`/api/devices?${params.toString()}`);
      state.devices = data.devices;
      state.counts = data.counts;
      render();
    } catch (err) {
      if (err.status === 401) window.location.href = "/login";
      toast(err.message, "bad");
    }
  }

  async function toggleBlock(mac) {
    const device = state.devices.find((d) => d.mac === mac);
    if (!device) return;
    const next = !device.blocked;
    if (next) {
      const ok = await L.confirm({
        title: t("confirm_block"), message: t("confirm_block_text"),
        confirmLabel: t("block"), danger: true,
      });
      if (!ok) return;
    }
    try {
      await api(`/api/devices/${encodeURIComponent(mac)}`, { method: "PATCH", body: { blocked: next } });
      toast(t("saved"), "ok");
      load();
    } catch (err) { toast(err.message, "bad"); }
  }

  async function toggleTrust(mac) {
    const device = state.devices.find((d) => d.mac === mac);
    if (!device) return;
    try {
      await api(`/api/devices/${encodeURIComponent(mac)}`, { method: "PATCH", body: { trusted: !device.trusted } });
      toast(t("saved"), "ok");
      load();
    } catch (err) { toast(err.message, "bad"); }
  }

  async function openDetails(mac) {
    let detail;
    try {
      detail = await api(`/api/devices/${encodeURIComponent(mac)}`);
    } catch (err) { toast(err.message, "bad"); return; }
    const d = detail.device || {};
    const usage = detail.usage_today || {};
    const events = detail.events || [];
    const body = `
      <div class="row" style="margin-bottom:14px">
        <span class="device-avatar ${d.online ? "online" : ""}" style="width:38px;height:38px">${escapeHtml((d.hostname || d.mac).slice(0, 2))}</span>
        <div>
          <div style="font-weight:600">${escapeHtml(deviceTitle(d))}</div>
          <div class="tag-row" style="margin-top:3px">${tags(d)}</div>
        </div>
      </div>
      <dl class="kv">
        <dt>${escapeHtml(t("ip_address"))}</dt><dd class="mono">${escapeHtml(d.ip || "—")}</dd>
        <dt>${escapeHtml(t("mac_address"))}</dt><dd class="mono">${escapeHtml(d.mac)}</dd>
        <dt>${escapeHtml(t("vendor"))}</dt><dd>${escapeHtml(d.vendor || t("unknown"))}</dd>
        <dt>${escapeHtml(t("connection"))}</dt><dd>${escapeHtml(connLabel(d.connection_type))}${d.iface ? ` (${escapeHtml(d.iface)})` : ""}</dd>
        <dt>${escapeHtml(t("neighbor_state"))}</dt><dd>${escapeHtml(d.neighbor_state || "—")}</dd>
        <dt>${escapeHtml(t("signal"))}</dt><dd>${d.signal_dbm != null ? `${d.signal_dbm} dBm` : "—"}</dd>
        <dt>${escapeHtml(t("link_speed"))}</dt><dd>${escapeHtml(d.link_speed || "—")}</dd>
        <dt>${escapeHtml(t("connected_for"))}</dt><dd>${d.connected_seconds != null ? escapeHtml(L.formatDuration(d.connected_seconds)) : "—"}</dd>
        <dt>${escapeHtml(t("first_seen"))}</dt><dd>${escapeHtml(dateTime(d.first_seen))}</dd>
        <dt>${escapeHtml(t("last_seen"))}</dt><dd>${escapeHtml(timeAgo(d.last_seen))}</dd>
        <dt>${escapeHtml(t("session_traffic"))}</dt><dd>↓ ${escapeHtml(formatBytes(usage.rx_bytes))} · ↑ ${escapeHtml(formatBytes(usage.tx_bytes))}</dd>
        <dt>${escapeHtml(t("blocked_attempts"))}</dt><dd>${escapeHtml(String(d.blocked_attempts ?? 0))}</dd>
      </dl>
      <div class="divider"></div>
      <div class="form-grid">
        <div class="field">
          <label class="field-label" for="dev-label">${escapeHtml(t("label"))}</label>
          <input class="input" id="dev-label" value="${escapeHtml(d.label || "")}" maxlength="64">
        </div>
        <div class="field">
          <label class="field-label" for="dev-notes">${escapeHtml(t("notes"))}</label>
          <input class="input" id="dev-notes" value="${escapeHtml(d.notes || "")}" maxlength="1000">
        </div>
      </div>
      <div class="divider"></div>
      <div class="row-between">
        <div class="row">
          <button class="btn sm" data-detail-action="trust">${L.icon("shield")} ${escapeHtml(d.trusted ? t("mark_unknown") : t("mark_trusted"))}</button>
          <button class="btn sm" data-detail-action="allow">${L.icon("check")} ${escapeHtml(d.allowed ? t("remove_from_allowlist") : t("add_to_allowlist"))}</button>
          <button class="btn sm ${d.blocked ? "" : "danger"}" data-detail-action="block">${L.icon("lock")} ${escapeHtml(d.blocked ? t("unblock") : t("block"))}</button>
        </div>
        <button class="btn sm primary" data-detail-action="save">${escapeHtml(t("save_changes"))}</button>
      </div>
      <div class="divider"></div>
      <h3 style="margin-bottom:10px">${escapeHtml(t("history"))}</h3>
      <div class="chart-box" style="height:110px"><canvas id="device-history-chart"></canvas></div>
      <div class="list" style="margin-top:8px">
        ${events.length ? events.slice(0, 8).map((e) => `
          <div class="list-item">
            <span class="list-icon">${L.icon(e.kind === "device_online" ? "wifi" : "clock")}</span>
            <div class="list-body"><div class="list-title">${escapeHtml(e.kind)}</div><div class="list-sub">${escapeHtml(e.detail)}</div></div>
            <span class="list-time">${escapeHtml(timeAgo(e.ts))}</span>
          </div>`).join("") : `<div class="muted" style="font-size:12px">${escapeHtml(t("no_data"))}</div>`}
      </div>`;

    L.openModal({
      title: t("device_details"), body, wide: true,
      actions: [{ label: t("close"), kind: "ghost", onClick: L.closeModal }],
      onOpen: async (root) => {
        const history = await api(`/api/devices/${encodeURIComponent(mac)}/history?hours=24&bucket=300`).catch(() => ({ series: [] }));
        const canvas = root.querySelector("#device-history-chart");
        if (canvas && history.series.length) {
          L.drawLineChart(canvas, [
            { values: history.series.map((p) => p.rx_bytes), color: "#19c37d", fill: "rgba(25,195,125,0.15)" },
            { values: history.series.map((p) => p.tx_bytes), color: "#6fa8ff", fill: "rgba(111,168,255,0.10)" },
          ]);
        }
        root.addEventListener("click", async (e) => {
          const btn = e.target.closest("[data-detail-action]");
          if (!btn) return;
          const action = btn.dataset.detailAction;
          try {
            if (action === "save") {
              await api(`/api/devices/${encodeURIComponent(mac)}`, { method: "PATCH", body: {
                label: root.querySelector("#dev-label").value,
                notes: root.querySelector("#dev-notes").value,
              }});
            } else if (action === "trust") {
              await api(`/api/devices/${encodeURIComponent(mac)}`, { method: "PATCH", body: { trusted: !d.trusted } });
            } else if (action === "allow") {
              await api(`/api/devices/${encodeURIComponent(mac)}`, { method: "PATCH", body: { allowed: !d.allowed } });
            } else if (action === "block") {
              if (!d.blocked && !(await L.confirm({ title: t("confirm_block"), message: t("confirm_block_text"), confirmLabel: t("block"), danger: true }))) return;
              await api(`/api/devices/${encodeURIComponent(mac)}`, { method: "PATCH", body: { blocked: !d.blocked } });
            }
            toast(t("saved"), "ok");
            L.closeModal();
            load();
          } catch (err) { toast(err.message, "bad"); }
        });
      },
    });
  }

  // events
  $("#devices-body")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-action]");
    if (!btn) return;
    const mac = btn.dataset.mac;
    if (btn.dataset.action === "block") toggleBlock(mac);
    else if (btn.dataset.action === "trust") toggleTrust(mac);
    else if (btn.dataset.action === "details") openDetails(mac);
  });
  let searchTimer;
  $("#device-search")?.addEventListener("input", (e) => {
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => { state.q = e.target.value; load(); }, 250);
  });
  $("#device-filters")?.addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    $$("#device-filters .chip").forEach((c) => c.classList.toggle("active", c === chip));
    state.filter = chip.dataset.filter;
    load();
  });

  L.poll(load, 8000);
})();
