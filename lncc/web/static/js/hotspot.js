/* Hotspot page: AP lifecycle, credentials and QR code. */
(() => {
  "use strict";
  const L = window.LNCC;
  const { $, t, api, toast, escapeHtml, pill } = L;

  let status = {};
  let bootstrapped = false;

  const UNAVAILABLE_KEYS = {
    no_wireless_adapter: "hotspot_unavailable_no_wifi",
    cannot_verify_ap: "hotspot_unavailable_iw",
    ap_not_supported: "hotspot_unavailable_ap",
    invalid_interface: "hotspot_unavailable_ap",
  };

  function setEnabled(enabled) {
    const canControl = enabled;
    ["#hs-save-settings", "#hs-generate", "#hs-manual"].forEach((sel) => {
      const el = $(sel);
      if (el) el.disabled = !canControl;
    });
    const qr = $("#hs-qr");
    if (qr) qr.disabled = !canControl && !status.external;
    const toggle = $("#hotspot-toggle");
    if (toggle) {
      toggle.disabled = !canControl && !status.running;
      toggle.querySelector("span").textContent = status.running ? t("stop_hotspot") : t("start_hotspot");
      toggle.querySelector("use").setAttribute("href", status.running ? "#i-stop" : "#i-play");
      toggle.classList.toggle("danger", Boolean(status.running));
      toggle.classList.toggle("primary", !status.running);
    }
  }

  function render(data) {
    status = data || {};
    const pillEl = $("#hotspot-status-pill");
    if (status.unavailable) {
      pillEl.className = "pill neutral";
      pillEl.innerHTML = `<span class="dot"></span>${escapeHtml(t("unavailable"))}`;
      $("#hotspot-unavailable").classList.remove("hidden");
      $("#hotspot-unavailable-text").textContent = `${t("helper_offline")} ${t("helper_offline_hint")}`;
      setEnabled(false);
      return;
    }
    const available = Boolean(status.available) || Boolean(status.running);
    if (!available && !status.running) {
      pillEl.className = "pill neutral";
      pillEl.innerHTML = `<span class="dot"></span>${escapeHtml(t("unavailable"))}`;
      $("#hotspot-unavailable").classList.remove("hidden");
      const key = UNAVAILABLE_KEYS[status.availability_reason] || "hotspot_unavailable_ap";
      $("#hotspot-unavailable-text").textContent = t(key);
      setEnabled(false);
    } else {
      $("#hotspot-unavailable").classList.add("hidden");
      pillEl.className = `pill ${status.running ? "ok" : "neutral"}`;
      pillEl.innerHTML = `<span class="dot"></span>${escapeHtml(status.running ? t("running") : t("stopped"))}`;
      setEnabled(true);
    }

    const errorBox = $("#hotspot-error");
    if (status.last_error) {
      errorBox.classList.remove("hidden");
      $("#hotspot-error-text").textContent = status.last_error;
    } else {
      errorBox.classList.add("hidden");
    }

    const nmBanner = $("#hotspot-nm");
    const resume = $("#hs-resume-auto");
    if (resume) resume.classList.toggle("hidden", !status.manual_hold);
    if (status.external || status.nm_mode === "client") {
      nmBanner.classList.remove("hidden");
      const external = Boolean(status.external);
      $("#hotspot-nm-title").textContent = external
        ? t("hotspot_external_title") : t("hotspot_nm_client_title");
      $("#hotspot-nm-text").textContent = (external
        ? t("hotspot_external_note") : t("hotspot_nm_client_note"))
        .replace("{conn}", status.nm_connection || "Wi-Fi");
    } else {
      nmBanner.classList.add("hidden");
    }

    const config = status.config || {};
    $("#hs-ssid").textContent = status.ssid || config.ssid || "—";
    const securityLabel = { wpa2: t("wpa2"), wpa3: t("wpa3"), "wpa2-wpa3": t("wpa2wpa3") }[status.security] || (status.security || "—");
    $("#hs-security").textContent = `${securityLabel}${status.hidden ? ` · ${t("hidden")}` : ""}`;
    $("#hs-clients").textContent = status.running ? String(status.clients ?? 0) : "—";
    $("#hs-channel").textContent = status.channel ? `${status.channel}${status.frequency_mhz ? ` · ${status.frequency_mhz} MHz` : ""}` : "—";
    $("#hs-uptime").textContent = status.uptime_seconds != null ? L.formatDuration(status.uptime_seconds) : "—";
    $("#hs-interface").textContent = status.interface || "—";
    $("#hs-upstream").textContent = status.upstream_interface || "—";
    $("#hs-password-mask").textContent = status.password_set ? "•".repeat(Math.min(12, status.password_length || 8)) : "—";
    $("#hs-password-meta").textContent = status.password_set
      ? `${status.password_length} ${t('password_length').toLowerCase()}` : t("not_configured");

    if (!bootstrapped) {
      bootstrapped = true;
      if (config.ssid) $("#hs-ssid-input").value = config.ssid;
      if (config.security) $("#hs-security-input").value = config.security;
      if (config.channel != null) $("#hs-channel-input").value = config.channel;
      if (config.hidden != null) $("#hs-hidden-input").checked = config.hidden;
    }
  }

  async function load() {
    try {
      render(await api("/api/hotspot"));
    } catch (err) {
      if (err.status === 401) window.location.href = "/login";
      else toast(err.message, "bad");
    }
  }

  function showPasswordModal(password) {
    L.openModal({
      title: t("password"),
      body: `<div class="banner ok" style="margin-bottom:14px">${escapeHtml(t("change_credentials_warning"))}</div>
        <div class="field" style="margin-bottom:14px">
          <div class="field-label">${escapeHtml(t("password"))}</div>
          <div class="row" style="gap:8px">
            <code class="mono" style="font-size:14px;flex:1;padding:10px 12px;background:var(--bg-elevated);border:1px solid var(--border);border-radius:10px;overflow-wrap:anywhere" id="new-password-value">${escapeHtml(password)}</code>
            <button class="btn icon" id="copy-new-password" title="${escapeHtml(t("copy"))}">${L.icon("copy")}</button>
          </div>
        </div>
        <div class="qr-box"><img alt="QR" src="/api/hotspot/qr?ts=${Date.now()}"></div>`,
      actions: [{ label: t("close"), kind: "ghost", onClick: L.closeModal }],
      onOpen: (root) => {
        root.querySelector("#copy-new-password")?.addEventListener("click", () => L.copyText(password));
      },
    });
  }

  $("#hotspot-toggle")?.addEventListener("click", async () => {
    if (status.running && !(await L.confirm({ title: t("stop_hotspot"), message: t("confirm_stop_hotspot"), confirmLabel: t("stop"), danger: true }))) return;
    if (!status.running && status.nm_mode === "client"
      && !(await L.confirm({ title: t("start_hotspot"), message: t("switch_to_hotspot_confirm"), confirmLabel: t("start_hotspot") }))) return;
    const button = $("#hotspot-toggle");
    button.disabled = true;
    try {
      if (status.running) {
        await api("/api/hotspot/stop", { method: "POST" });
        toast(t("saved"), "ok");
      } else {
        const result = await api("/api/hotspot/start", { method: "POST" });
        toast(t("running"), "ok");
        if (result.generated_password) showPasswordModal(result.generated_password);
      }
      await load();
    } catch (err) {
      toast(err.message, "bad");
      await load();
    }
  });

  $("#hotspot-settings-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (status.running && !(await L.confirm({ title: t("confirm_change"), message: t("confirm_change_text"), confirmLabel: t("apply"), danger: true }))) return;
    const body = {
      ssid: $("#hs-ssid-input").value.trim(),
      security: $("#hs-security-input").value,
      channel: Number($("#hs-channel-input").value || 0),
      hidden: $("#hs-hidden-input").checked,
    };
    try {
      await api("/api/hotspot/configure", { method: "POST", body });
      toast(t("saved"), "ok");
      bootstrapped = false;
      await load();
    } catch (err) { toast(err.message, "bad"); }
  });

  $("#hs-generate")?.addEventListener("click", async () => {
    if (!(await L.confirm({ title: t("confirm_change"), message: t("confirm_change_text"), confirmLabel: t("generate_password"), danger: true }))) return;
    try {
      const result = await api("/api/hotspot/password", { method: "POST", body: { length: Number($("#hs-password-length").value) } });
      toast(t("saved"), "ok");
      showPasswordModal(result.password);
      await load();
    } catch (err) { toast(err.message, "bad"); }
  });

  $("#hs-manual")?.addEventListener("click", () => {
    L.openModal({
      title: t("change_password"),
      body: `<div class="banner warn" style="margin-bottom:14px">${escapeHtml(t("change_credentials_warning"))}</div>
        <div class="field">
          <label class="field-label" for="manual-password">${escapeHtml(t("password"))} (8–63)</label>
          <input class="input" id="manual-password" type="password" autocomplete="new-password" minlength="8" maxlength="63">
        </div>`,
      actions: [
        { label: t("cancel"), kind: "ghost", onClick: L.closeModal },
        { label: t("confirm"), kind: "primary", onClick: async () => {
          const value = document.querySelector("#manual-password")?.value || "";
          if (value.length < 8) { toast(t("error"), "bad"); return; }
          try {
            await api("/api/hotspot/password", { method: "POST", body: { password: value } });
            L.closeModal();
            toast(t("saved"), "ok");
            await load();
          } catch (err) { toast(err.message, "bad"); }
        }},
      ],
    });
  });

  $("#hs-qr")?.addEventListener("click", () => {
    L.openModal({
      title: t("qr_code"),
      body: `<div class="qr-box"><img alt="QR" src="/api/hotspot/qr?ts=${Date.now()}"></div>
             <div class="faint text-center" style="font-size:11.5px;margin-top:10px">${escapeHtml(t("ssid"))}: ${escapeHtml(status.ssid || "")}</div>`,
      actions: [{ label: t("close"), kind: "ghost", onClick: L.closeModal }],
    });
  });

  $("#hs-resume-auto")?.addEventListener("click", async () => {
    try {
      await api("/api/hotspot/resume-auto", { method: "POST" });
      toast(t("saved"), "ok");
      load();
    } catch (err) { toast(err.message, "bad"); }
  });

  async function loadClients() {
    try {
      const data = await api("/api/devices?state=online");
      const clients = (data.devices || []).filter((d) => d.connection_type === "wifi");
      const body = $("#hs-clients-body");
      if (!clients.length) {
        body.innerHTML = `<tr><td colspan="5" class="muted">${escapeHtml(t("no_clients"))}</td></tr>`;
        return;
      }
      body.innerHTML = clients.map((d) => `
        <tr>
          <td data-label="${escapeHtml(t("device"))}"><div class="cell-main">
            <span class="device-avatar online">${escapeHtml((d.hostname || d.mac).slice(0, 2))}</span>
            <div><div class="cell-title">${escapeHtml(d.label || d.hostname || d.mac)}</div>
            <div class="cell-sub">${escapeHtml(d.vendor || "")}</div></div>
          </div></td>
          <td data-label="IP" class="mono">${escapeHtml(d.ip || "—")}</td>
          <td data-label="MAC" class="mono">${escapeHtml(d.mac)}</td>
          <td data-label="${escapeHtml(t("signal"))}">${d.signal_dbm != null ? `${d.signal_dbm} dBm` : "—"}</td>
          <td data-label="${escapeHtml(t("traffic"))}" class="num">↓ ${escapeHtml(formatBytes(d.rx_bps, true))} · ↑ ${escapeHtml(formatBytes(d.tx_bps, true))}</td>
        </tr>`).join("");
    } catch (_) { /* keep previous list */ }
  }

  L.poll(async () => { await load(); await loadClients(); }, 8000);
})();
