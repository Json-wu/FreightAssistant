(() => {
  const modal = document.getElementById("settingsModal");
  const settingsBtn = document.getElementById("settingsBtn");
  const closeBtn = document.getElementById("settingsCloseBtn");
  const statusEl = document.getElementById("settingsStatus");
  const metaInfoEl = document.getElementById("settingsMetaInfo");
  const tabButtons = document.querySelectorAll(".settings-tab");
  const panels = document.querySelectorAll(".settings-panel");
  const jsonEditor = document.getElementById("ratesJsonEditor");
  const importInput = document.getElementById("excelImportInput");

  let tablesData = { meta_rules: [], sea_rates: [], air_rates: [], delivery_rates: [] };

  function setStatus(text, ok = true) {
    statusEl.textContent = text;
    statusEl.style.color = ok ? "var(--success)" : "#ef4444";
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function switchTab(name) {
    tabButtons.forEach((btn) => btn.classList.toggle("active", btn.dataset.tab === name));
    panels.forEach((panel) => panel.classList.toggle("active", panel.dataset.panel === name));
  }

  function renderMetaRules(rows) {
    const tbody = document.querySelector("#metaRulesTable tbody");
    tbody.innerHTML = rows.map((row, idx) => `
      <tr data-idx="${idx}">
        <td><input value="${escapeHtml(row.rule_id)}" data-field="rule_id" /></td>
        <td><input value="${escapeHtml(row.description)}" data-field="description" /></td>
        <td><input value="${escapeHtml(row.applies_to)}" data-field="applies_to" /></td>
        <td><textarea rows="3" data-field="logic_json">${escapeHtml(row.logic_json)}</textarea></td>
      </tr>
    `).join("");
  }

  function renderSeaRates(rows) {
    const tbody = document.querySelector("#seaRatesTable tbody");
    tbody.innerHTML = rows.map((row, idx) => `
      <tr data-idx="${idx}">
        <td><input value="${escapeHtml(row.cargo_code)}" data-field="cargo_code" readonly /></td>
        <td><input value="${escapeHtml(row.description)}" data-field="description" /></td>
        <td><input type="number" step="0.01" value="${row.price ?? 0}" data-field="price" /></td>
        <td><input value="${escapeHtml(row.unit)}" data-field="unit" /></td>
        <td><input value="${escapeHtml(row.channel)}" data-field="channel" /></td>
        <td><input value="${escapeHtml(row.notes || "")}" data-field="notes" /></td>
      </tr>
    `).join("");
  }

  function renderAirRates(rows) {
    const tbody = document.querySelector("#airRatesTable tbody");
    tbody.innerHTML = rows.map((row, idx) => `
      <tr data-idx="${idx}">
        <td><input value="${escapeHtml(row.cargo_code)}" data-field="cargo_code" readonly /></td>
        <td><input value="${escapeHtml(row.tier)}" data-field="tier" readonly /></td>
        <td><input type="number" step="0.01" value="${row.price ?? ""}" data-field="price" /></td>
        <td><input value="${escapeHtml(row.unit)}" data-field="unit" /></td>
        <td><input value="${escapeHtml(row.description)}" data-field="description" /></td>
      </tr>
    `).join("");
  }

  function renderDeliveryRates(tableId, rows) {
    const tbody = document.querySelector(`#${tableId} tbody`);
    tbody.innerHTML = rows.map((row, idx) => `
      <tr data-idx="${idx}">
        <td><input value="${escapeHtml(row.zone)}" data-field="zone" /></td>
        <td><input value="${escapeHtml(row.postal_prefixes || "")}" data-field="postal_prefixes" /></td>
        <td><input type="number" step="0.01" value="${row.fee_per_kg ?? 0}" data-field="fee_per_kg" /></td>
        <td><input type="number" step="0.01" value="${row.min_fee ?? ""}" data-field="min_fee" /></td>
        <td><input value="${escapeHtml(row.rule_type || "standard")}" data-field="rule_type" /></td>
        <td><input type="number" step="0.01" value="${row.surcharge_per_kg ?? ""}" data-field="surcharge_per_kg" /></td>
        <td><input type="number" step="0.01" value="${row.min_surcharge ?? ""}" data-field="min_surcharge" /></td>
        <td><input value="${escapeHtml(row.notes || "")}" data-field="notes" /></td>
      </tr>
    `).join("");
  }

  function splitDeliveryRates(rows) {
    const sea = rows.filter((row) => row.transport === "sea" || row.transport === "海派");
    const air = rows.filter((row) => row.transport === "air" || row.transport === "空派");
    return { sea, air };
  }

  function collectTableRows(tableId, fields) {
    return Array.from(document.querySelectorAll(`#${tableId} tbody tr`)).map((tr) => {
      const row = {};
      fields.forEach((field) => {
        const el = tr.querySelector(`[data-field="${field}"]`);
        if (!el) return;
        if (field === "price" || field === "fee_per_kg") {
          const val = el.value.trim();
          row[field] = val === "" ? null : Number(val);
        } else if (field === "min_fee" || field === "min_fee_sea" || field === "min_fee_air" || field === "surcharge_per_kg" || field === "min_surcharge") {
          const val = el.value.trim();
          row[field] = val === "" ? null : Number(val);
        } else {
          row[field] = el.value.trim();
        }
      });
      return row;
    });
  }

  async function loadTables() {
    setStatus("加载中…");
    const res = await fetch("/api/v1/rates/tables");
    if (!res.ok) throw new Error("加载价目表失败");
    const data = await res.json();
    tablesData = data;
    metaInfoEl.textContent = `来源: ${data.meta?.source_file || "rates_config.json"} · 更新: ${data.meta?.updated_at || data.meta?.generated_at || "—"}`;
    renderMetaRules(data.meta_rules || []);
    renderSeaRates(data.sea_rates || []);
    renderAirRates(data.air_rates || []);
    const { sea, air } = splitDeliveryRates(data.delivery_rates || []);
    renderDeliveryRates("deliverySeaRatesTable", sea);
    renderDeliveryRates("deliveryAirRatesTable", air);
    setStatus("价目表已加载");
  }

  async function loadJson() {
    const res = await fetch("/api/v1/rates/config");
    if (!res.ok) throw new Error("加载 JSON 失败");
    const data = await res.json();
    jsonEditor.value = JSON.stringify(data, null, 2);
  }

  async function openSettings() {
    modal.classList.add("open");
    switchTab("rules");
    try {
      await Promise.all([loadTables(), loadJson()]);
    } catch (err) {
      setStatus(err.message || "加载失败", false);
    }
  }

  function closeSettings() {
    modal.classList.remove("open");
  }

  function collectDeliveryRates(transport) {
    const tableId = transport === "sea" ? "deliverySeaRatesTable" : "deliveryAirRatesTable";
    return collectTableRows(tableId, [
      "zone", "postal_prefixes", "fee_per_kg", "min_fee", "rule_type",
      "surcharge_per_kg", "min_surcharge", "notes",
    ]).map((row) => ({ ...row, transport }));
  }

  async function saveTables() {
    const payload = {
      meta_rules: collectTableRows("metaRulesTable", ["rule_id", "description", "applies_to", "logic_json"]),
      sea_rates: collectTableRows("seaRatesTable", ["cargo_code", "description", "price", "unit", "channel", "notes"]),
      air_rates: collectTableRows("airRatesTable", ["cargo_code", "tier", "price", "unit", "description"]),
      delivery_rates: [
        ...collectDeliveryRates("sea"),
        ...collectDeliveryRates("air"),
      ],
    };
    setStatus("保存中…");
    const res = await fetch("/api/v1/rates/tables", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "保存失败");
    await Promise.all([loadTables(), loadJson()]);
    setStatus(data.message || "保存成功");
  }

  async function saveJson() {
    let parsed;
    try {
      parsed = JSON.parse(jsonEditor.value);
    } catch {
      throw new Error("JSON 格式不正确");
    }
    setStatus("保存 JSON 中…");
    const res = await fetch("/api/v1/rates/config", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ config: parsed }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "保存失败");
    await Promise.all([loadTables(), loadJson()]);
    setStatus(data.message || "JSON 已保存");
  }

  async function handleImport(file) {
    if (!file) return;
    setStatus("导入并转换中…");
    const form = new FormData();
    form.append("file", file);
    const res = await fetch("/api/v1/rates/import/excel", { method: "POST", body: form });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "导入失败");
    await Promise.all([loadTables(), loadJson()]);
    setStatus(data.message || "导入成功");
  }

  settingsBtn?.addEventListener("click", openSettings);
  closeBtn?.addEventListener("click", closeSettings);
  modal?.addEventListener("click", (e) => { if (e.target === modal) closeSettings(); });

  tabButtons.forEach((btn) => btn.addEventListener("click", () => switchTab(btn.dataset.tab)));

  document.getElementById("saveTablesBtn")?.addEventListener("click", () => saveTables().catch((e) => setStatus(e.message, false)));
  document.getElementById("saveJsonBtn")?.addEventListener("click", () => saveJson().catch((e) => setStatus(e.message, false)));
  document.getElementById("exportExcelBtn")?.addEventListener("click", () => { window.location.href = "/api/v1/rates/export/excel"; });
  document.getElementById("importExcelBtn")?.addEventListener("click", () => importInput?.click());
  document.getElementById("convertExcelBtn")?.addEventListener("click", async () => {
    try {
      setStatus("正在从 Excel 重新转换…");
      const res = await fetch("/api/v1/rates/convert/excel", { method: "POST" });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "转换失败");
      await Promise.all([loadTables(), loadJson()]);
      setStatus(data.message || "转换完成");
    } catch (e) {
      setStatus(e.message, false);
    }
  });
  importInput?.addEventListener("change", (e) => handleImport(e.target.files?.[0]).catch((err) => setStatus(err.message, false)).finally(() => { e.target.value = ""; }));
})();
