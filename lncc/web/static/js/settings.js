/* Settings page: real configuration summary. */
(() => {
  "use strict";
  const L = window.LNCC;
  const { $, t, api, toast, escapeHtml } = L;

  function text(id, value) {
    const el = $(id);
    if (el) el.textContent = value ?? "—";
  }

  async function load() {
    try {
      const data = await api("/api/settings");
      const cfg = data.config || {};
      const hotspot = cfg.hotspot || {};
      text("#set-version", data.version);
      text("#set-bind", `${data.bind.address}:${data.bind.port}`);
      text("#set-db", data.paths.db);
      text("#set-socket", data.paths.helper_socket);
      const ifaces = await api("/api/interfaces").catch(() => null);
      const upstream = ifaces && ifaces.upstream ? ifaces.upstream.name : null;
      text("#set-upstream", upstream || t("unavailable"));
      text("#set-hotspot-iface", hotspot.interface === "auto" ? t("auto") : hotspot.interface);
      text("#set-subnet", `${hotspot.subnet} · ${hotspot.gateway}`);
      text("#set-dhcp", `${hotspot.dhcp_start} – ${hotspot.dhcp_end} · ${hotspot.lease_time}`);
      text("#set-retention", `${data.retention.raw_days} ${t("days")} / ${data.retention.daily_days} ${t("days")}`);
      text("#set-retention-2", `${data.retention.raw_days} ${t("days")} / ${data.retention.daily_days} ${t("days")}`);
      text("#set-admin-password", data.admin_password_configured ? t("configured") : t("not_configured"));

      const helper = data.helper || {};
      const system = helper.system;
      if (!helper.available || !system) {
        text("#set-tools", t("helper_offline"));
      } else {
        text("#set-tools", Object.entries(system.tools || {}).map(([k, v]) => `${k}: ${v ? "✓" : "✗"}`).join(" · "));
      }
    } catch (err) {
      if (err.status === 401) window.location.href = "/login";
      else toast(err.message, "bad");
    }
  }

  load();
})();
