const state = {
  mode: "craft",
  data: null,
  mineralLocations: { materials: {}, metadata: null },
  records: [],
  filtered: [],
  selectedId: null,
  category: "all",
  componentType: "none",
  size: "all",
  grade: "all",
  componentClass: "none",
  manufacturer: "all",
  material: "all",
  missionType: "all",
  query: "",
  source: "all",
  favoritesOnly: false,
  favorites: new Set(),
  qualityValues: {},
  qualityConfirmed: {},
  sort: "relevance",
  visibleResults: 0,
  missions: new Map(),
  rewardPools: new Map(),
  craftPlan: [],
  planSaved: true,
};

const DATA_VERSION = "__BUILD_DATA_VERSION__";
const SEARCH_INPUT_DELAY_MS = 120;
const RESULT_BATCH_SIZE = 140;
const SOURCE_TASK_PREVIEW_LIMIT = 12;
const SOURCE_TASK_MIN_HIDDEN = 4;
const FAVORITES_STORAGE_KEY = "gvy-lantu-favorite-blueprints-v1";
const PLAN_STORAGE_KEY = "gvy-lantu-craft-plan-v1";
const FILTER_KEYS = ["category", "componentType", "size", "grade", "componentClass", "material", "missionType", "manufacturer", "source"];
const SOURCE_LABELS = {
  mission: "任务奖励", default: "默认解锁", limited: "限时蓝图",
  unavailable: "无法获取", unknown: "暂无途径",
};
const GRADED_COMPONENT_TYPES = new Set(["cooler", "powerplant", "shield", "quantumdrive", "radar"]);
let searchInputTimer = 0;
let mineralOpener = null;
let mineralPreviousOverflow = "";
let mineralSignal = null;
let mineralSignalCloseTimer = 0;
let mineralSignalPositionFrame = 0;
let mineralSignalDismissedButton = null;
let mineralPointerType = "mouse";

const els = {
  dataStatus: document.querySelector("#dataStatus"),
  versionBadge: document.querySelector("#versionBadge"),
  dataUpdatedBadge: document.querySelector("#dataUpdatedBadge"),
  searchForm: document.querySelector("#searchForm"),
  searchInput: document.querySelector("#searchInput"),
  clearSearch: document.querySelector("#clearSearch"),
  filterCount: document.querySelector("#filterCount"),
  summaryLabel: document.querySelector("#summaryLabel"),
  favoritesToggle: document.querySelector("#favoritesToggle"),
  favoritesCount: document.querySelector("#favoritesCount"),
  modalResultCount: document.querySelector("#modalResultCount"),
  filterTitle: document.querySelector("#filterTitle"),
  filterResultLabel: document.querySelector("#filterResultLabel"),
  categoryFilterLabel: document.querySelector("#categoryFilterLabel"),
  materialFilterLabel: document.querySelector("#materialFilterLabel"),
  missionTypeGroup: document.querySelector('[data-filter-group="mission-type"]'),
  modeTabs: [...document.querySelectorAll("[data-mode]")],
  categoryFilters: document.querySelector("#categoryFilters"),
  componentTypeFilters: document.querySelector("#componentTypeFilters"),
  sizeFilters: document.querySelector("#sizeFilters"),
  gradeFilters: document.querySelector("#gradeFilters"),
  componentClassFilters: document.querySelector("#componentClassFilters"),
  manufacturerFilters: document.querySelector("#manufacturerFilters"),
  materialFilters: document.querySelector("#materialFilters"),
  missionTypeFilters: document.querySelector("#missionTypeFilters"),
  sourceFilters: document.querySelector("#sourceFilters"),
  sourceToggle: document.querySelector("#sourceToggle"),
  sourceSort: document.querySelector("#sourceSort"),
  resultMetaLabel: document.querySelector("#resultMetaLabel"),
  resetFilters: document.querySelector("#resetFilters"),
  resultTitle: document.querySelector("#resultTitle"),
  resultList: document.querySelector("#resultList"),
  detailPanel: document.querySelector("#detailPanel"),
};

const pendingWrites = new Map();
let favoritesSaved = true;

function readStoredList(key) {
  const list = JSON.parse(window.localStorage.getItem(key) ?? "[]");
  if (!Array.isArray(list)) throw new Error("Invalid local list");
  if (key === FAVORITES_STORAGE_KEY) return new Set(list.filter(id => typeof id === "string"));
  return validPlan(list);
}

function refreshStoredView(key) {
  if (key === FAVORITES_STORAGE_KEY) {
    applyFilters();
    return;
  }
  updatePlanCount();
  const dialog = document.querySelector(".planner-dialog[open]");
  if (!dialog) return;
  const draft = dialog.querySelector("[data-plan-quantity]:focus");
  const body = dialog.querySelector(".mission-dialog-body");
  const note = body.querySelector(".plan-toolbar .detail-note");
  if (!state.planSaved) {
    note.textContent = "浏览器存储不可用，仅本次会话保留";
    return;
  }
  if (draft) {
    if (dialog.dataset.syncPending) return;
    dialog.dataset.syncPending = "true";
    note.textContent = "其他页面已修改清单，完成输入后同步";
    draft.addEventListener("blur", () => {
      delete dialog.dataset.syncPending;
      setTimeout(() => {
        if (dialog.open) refreshStoredView(key);
      }, 0);
    }, {once: true});
    return;
  }
  const fallback = !body.querySelector("[data-plan-copy-fallback]").hidden;
  body.innerHTML = renderPlanBody();
  if (fallback) {
    const field = body.querySelector("[data-plan-copy-fallback]");
    field.hidden = false;
    field.querySelector("textarea").value = craftPlanText();
  }
}

function syncStorage(key) {
  if (pendingWrites.has(key)) return;
  try {
    if (key === FAVORITES_STORAGE_KEY && favoritesSaved) state.favorites = readStoredList(key);
    else if (key === PLAN_STORAGE_KEY && state.planSaved) state.craftPlan = readStoredList(key);
    else return;
  } catch {
    if (key === FAVORITES_STORAGE_KEY) favoritesSaved = false;
    else state.planSaved = false;
  }
  refreshStoredView(key);
}

// Mutate the visible list synchronously for clipboard activation. Replay only
// this operation against the latest list under a same-origin lock.
function persistChange(key, change) {
  const favorite = key === FAVORITES_STORAGE_KEY;
  const field = favorite ? "favorites" : "craftPlan";
  if (!(favorite ? favoritesSaved : state.planSaved)) return;
  const serialize = value => JSON.stringify(favorite ? [...value].sort() : value);
  const ticket = {};
  pendingWrites.set(key, ticket);
  const finish = (value) => {
    if (pendingWrites.get(key) !== ticket) return;
    pendingWrites.delete(key);
    if (serialize(state[field]) === serialize(value)) return;
    state[field] = value;
    refreshStoredView(key);
  };
  const failed = () => {
    pendingWrites.delete(key);
    if (favorite) favoritesSaved = false;
    else state.planSaved = false;
    refreshStoredView(key);
  };
  const write = () => {
    if (!(favorite ? favoritesSaved : state.planSaved)) return;
    let latest;
    try {
      latest = readStoredList(key);
      change(latest);
      window.localStorage.setItem(key, serialize(latest));
    } catch {
      failed();
      return;
    }
    finish(latest);
  };
  if (navigator.locks?.request) navigator.locks.request(key, write).catch(failed);
  else write();
}

function isFavorite(record) {
  return state.favorites.has(record.id);
}

function updateFavoriteControl() {
  const count = state.favorites.size;
  els.favoritesCount.textContent = formatNumber(count) + (favoritesSaved ? "" : " · 未保存");
  els.favoritesToggle.classList.toggle("active", state.favoritesOnly);
  els.favoritesToggle.setAttribute("aria-pressed", String(state.favoritesOnly));
  els.favoritesToggle.title = state.favoritesOnly ? "显示全部蓝图" : "仅显示我的蓝图";
}

function toggleFavorite(recordId) {
  const remove = state.favorites.has(recordId);
  const change = favorites => remove ? favorites.delete(recordId) : favorites.add(recordId);
  change(state.favorites);
  persistChange(FAVORITES_STORAGE_KEY, change);
  updateFavoriteControl();
  applyFilters();
}

function setSlotQuality(record, slotIndex, value) {
  const slot = getFirstTier(record).slots?.[slotIndex];
  if (!canAdjustQuality(record, slot)) return;
  const quality = Math.round(Math.max(qualitySlotMinimum(slot), Math.min(1000, Number.isFinite(value) ? value : qualitySlotBaseline(slot))));
  state.qualityValues[qualitySlotKey(record, slotIndex)] = quality;
  state.qualityConfirmed[qualitySlotKey(record, slotIndex)] = true;
  const container = [...els.detailPanel.querySelectorAll("[data-quality-slot]")].find(el => el.dataset.qualitySlot === qualitySlotKey(record, slotIndex));
  if (!container) return;
  container.querySelectorAll("[data-quality-input], [data-quality-number]").forEach(input => { input.value = quality; });
  container.querySelector(".quality-number").dataset.confirmed = "true";
  container.querySelector(".quality-number").style.setProperty("--quality-digits", String(quality).length);
  container.querySelector("[data-quality-number]").placeholder = quality;
  const existing = container.querySelector(".quality-modifier-list");
  if (existing) existing.outerHTML = renderQualityModifiers(slot, quality);
  const summary = els.detailPanel.querySelector("[data-quality-summary-content]");
  if (summary) summary.outerHTML = renderQualitySummaryContent(record);
  fitQualitySummary();
}

function validPlan(value) {
  if (!Array.isArray(value)) return [];
  const seen = new Set();
  return value.filter(row => {
    if (!row || typeof row.recordId !== "string" || !row.recordId || row.recordId.length > 200 || seen.has(row.recordId)
      || !Number.isInteger(row.quantity) || row.quantity < 1 || row.quantity > 9999) return false;
    seen.add(row.recordId);
    return true;
  }).slice(0, 100).map(row => ({recordId: row.recordId, quantity: row.quantity,
    choices: row.choices && typeof row.choices === "object" && !Array.isArray(row.choices) ? row.choices : {}}));
}

function savePlan(change) {
  change(state.craftPlan);
  persistChange(PLAN_STORAGE_KEY, change);
  updatePlanCount();
}

function updatePlanCount() {
  const badge = document.querySelector("#planCount");
  if (badge) badge.textContent = formatNumber(state.craftPlan.reduce((sum, row) => sum + row.quantity, 0));
}

function planTotals(plan, records) {
  const materials = new Map();
  let seconds = 0;
  const warnings = [];
  for (const row of validPlan(plan)) {
    const record = records.find(item => item.id === row.recordId);
    if (!record) { warnings.push(`当前版本未收录：${row.recordId}`); continue; }
    if (record.recipeIssue) warnings.push(`${recordName(record)}：配方数据异常，材料合计仅供参考`);
    const tier = getFirstTier(record);
    const time = tier.craftTimeSeconds;
    if (typeof time === "number" && Number.isFinite(time) && time >= 0) seconds += time * row.quantity;
    else warnings.push(`${recordName(record)}：制作耗时未提供`);
    for (const [index, slot] of (tier.slots || []).entries()) {
      const choice = row.choices[index] ?? 0;
      const option = Number.isInteger(choice) ? slot.options?.[choice] : null;
      if (!option || typeof option.quantity !== "number" || !Number.isFinite(option.quantity) || option.quantity < 0) {
        warnings.push(`${recordName(record)}：${preferZh(slot.nameZh, slot.name)}配方选项待确认`);
        continue;
      }
      const key = JSON.stringify([option.kind, option.name, option.minQuality || 0]);
      if (!materials.has(key)) materials.set(key, {...option, quantity: 0});
      materials.get(key).quantity += option.quantity * row.quantity;
    }
  }
  return {materials: [...materials.values()], seconds, warnings};
}

function planMaterialQuantity(value) {
  return new Intl.NumberFormat("zh-CN", {maximumFractionDigits: 6}).format(Number(value.toFixed(6)));
}

function craftPlanText() {
  const plan = validPlan(state.craftPlan);
  const totals = planTotals(plan, state.records);
  const lines = ["制作清单", ...plan.map(row => {
    const record = state.records.find(item => item.id === row.recordId);
    return `${record ? recordName(record) : `当前版本未收录：${row.recordId}`} ×${row.quantity}`;
  }), "", "材料合计"];
  for (const item of totals.materials) {
    const quality = typeof item.minQuality === "number" ? `至少 ${formatNumber(item.minQuality)}` : "品质未注明";
    lines.push(`${materialName(item)}：${planMaterialQuantity(item.quantity)} ${item.kind === "resource" ? "SCU" : "件"} · ${quality}`);
  }
  lines.push("", `计划制作 ${formatNumber(plan.reduce((sum, row) => sum + row.quantity, 0))} 件`,
    `清单总耗时 ${formatTime(totals.seconds)}`, "材料与耗时按全部物品及数量合计；耗时为依次制作估算，不含排队。");
  if (totals.warnings.length) lines.push("", ...totals.warnings);
  lines.push("", state.data.version, formatDataUpdatedAt(state.data.dataUpdatedAt).replace(/^更新/, "数据更新"));
  return lines.join("\n");
}

async function copyCraftPlan(dialog, button) {
  const text = craftPlanText();
  try {
    await navigator.clipboard.writeText(text);
    if (button.isConnected) {
      button.querySelector(".action-tooltip").textContent = "已复制清单";
      dialog.querySelector("[data-copy-status]").textContent = "制作清单已复制";
    }
  } catch {
    if (!dialog.isConnected || !dialog.open || !button.isConnected) return;
    const fallback = dialog.querySelector("[data-plan-copy-fallback]");
    fallback.hidden = false;
    const field = fallback.querySelector("textarea");
    field.value = text;
    field.focus();
    field.select();
  }
}

function openUtilityDialog(title, content, opener, className = "") {
  if (document.querySelector("dialog[open]")) return null;
  const previousOverflow = document.body.style.overflow;
  document.body.insertAdjacentHTML("beforeend", `<dialog class="mission-dialog utility-dialog ${className}" aria-labelledby="utilityDialogTitle">
    <header class="mission-dialog-head"><h2 id="utilityDialogTitle" tabindex="-1" autofocus>${escapeHtml(title)}</h2><button type="button" class="mission-close" data-close-utility aria-label="关闭${escapeHtml(title)}">×</button></header>
    <div class="mission-dialog-body">${content}</div>
    <footer class="mission-dialog-footer"><span>${escapeHtml(formatDataUpdatedAt(state.data.dataUpdatedAt).replace(/^更新/, "数据更新"))}</span><span>制作：Ayuan</span></footer></dialog>`);
  const dialog = document.querySelector(".utility-dialog");
  document.body.style.overflow = "hidden";
  dialog.addEventListener("close", () => { dialog.remove(); document.body.style.overflow = previousOverflow; if (opener?.isConnected) opener.focus({preventScroll: true}); }, {once: true});
  dialog.addEventListener("click", event => {
    const rect = dialog.getBoundingClientRect();
    if (event.target.closest("[data-close-utility]") || (event.target === dialog && (event.clientX < rect.left || event.clientX > rect.right || event.clientY < rect.top || event.clientY > rect.bottom))) dialog.close();
  });
  dialog.showModal();
  return dialog;
}

function renderPlanBody() {
  const totals = planTotals(state.craftPlan, state.records);
  const count = validPlan(state.craftPlan).reduce((sum, row) => sum + row.quantity, 0);
  return `<div class="plan-warnings">${totals.warnings.map(warning => `<p class="plan-warning">${escapeHtml(warning)}</p>`).join("")}</div>
    <div class="plan-list">${state.craftPlan.map(row => {
      const record = state.records.find(item => item.id === row.recordId);
      const tier = record ? getFirstTier(record) : null;
      const specification = record ? recordCompactSpecification(record) : "";
      return `<div class="plan-row" data-plan-row="${escapeHtml(row.recordId)}"><strong>${escapeHtml(record ? recordName(record) : `当前版本未收录：${row.recordId}`)}${specification ? `<small class="plan-item-meta">（${escapeHtml(specification)}）</small>` : ""}</strong>
        <div class="plan-controls"><div class="plan-unit-time"><span>单件耗时</span><span>${escapeHtml(formatTime(tier?.craftTimeSeconds))}</span></div>
        <div class="plan-quantity"><span>数量</span><div class="plan-stepper" role="group" aria-label="${escapeHtml(record ? recordName(record) : row.recordId)}制作数量调整">
          <button type="button" data-plan-step="-1" aria-label="减少${escapeHtml(record ? recordName(record) : row.recordId)}数量" title="减少一件" ${row.quantity <= 1 ? "disabled" : ""}>−</button>
          <input type="number" inputmode="numeric" min="1" max="9999" step="1" value="${row.quantity}" data-plan-quantity aria-label="${escapeHtml(record ? recordName(record) : row.recordId)}制作数量" />
          <button type="button" data-plan-step="1" aria-label="增加${escapeHtml(record ? recordName(record) : row.recordId)}数量" title="增加一件" ${row.quantity >= 9999 ? "disabled" : ""}>+</button>
        </div></div></div>
        <button type="button" class="plan-remove" data-remove-plan aria-label="移除${escapeHtml(record ? recordName(record) : row.recordId)}" title="移出清单">×</button>
        ${tier ? tier.slots.map((slot, index) => slot.options.length > 1 ? `<label class="plan-choice">${escapeHtml(preferZh(slot.nameZh, slot.name))}<select data-plan-choice="${index}" aria-label="${escapeHtml(preferZh(slot.nameZh, slot.name))}材料选项">${slot.options.map((option, i) => `<option value="${i}" ${i === (row.choices[index] ?? 0) ? "selected" : ""}>${escapeHtml(materialName(option))}</option>`).join("")}</select></label>` : "").join("") : ""}</div>`;
    }).join("") || '<p class="mission-empty">清单为空</p>'}</div>
    <section class="detail-section plan-material-section"><h3>材料合计</h3><p class="plan-explanation">材料与耗时均按清单内全部物品及数量合计；耗时按依次制作估算，不含排队。</p>${totals.materials.length ? `<table class="plan-material-table" aria-label="制作清单材料合计"><colgroup><col class="plan-material-name" /><col class="plan-material-quality" /><col class="plan-material-quantity" /></colgroup>
      <thead><tr><th scope="col">材料</th><th scope="col">品质要求</th><th scope="col">所需总量</th></tr></thead>
      <tbody>${totals.materials.map(item => `<tr><th scope="row">${escapeHtml(materialName(item))}</th><td>${typeof item.minQuality === "number" ? `至少 <strong class="plan-quality-value">${formatNumber(item.minQuality)}</strong>` : "未注明"}</td><td><strong class="plan-amount-value">${planMaterialQuantity(item.quantity)}</strong> <span>${item.kind === "resource" ? "SCU" : "件"}</span></td></tr>`).join("")}</tbody></table>` : '<p class="mission-empty">暂无材料</p>'}</section>
    <div class="plan-summary"><div><span>计划制作</span><strong>${formatNumber(count)} <small>件</small></strong></div><div><span>清单总耗时</span><strong>${escapeHtml(formatTime(totals.seconds))}</strong></div></div>
    <div class="plan-toolbar"><span class="detail-note">${state.planSaved ? "本机已保存" : "浏览器存储不可用，仅本次会话保留"}</span><div class="plan-toolbar-actions"><button type="button" class="icon-button" data-copy-plan aria-label="复制制作清单" ${!state.craftPlan.length ? "disabled" : ""}><span class="action-icon icon-copy" aria-hidden="true"></span><span class="action-tooltip" role="tooltip">复制清单</span></button><button type="button" class="favorite-detail-button" data-clear-plan ${!state.craftPlan.length ? "disabled" : ""}>清空清单</button></div></div>
    <span class="copy-status" data-copy-status role="status"></span>
    <div class="copy-fallback" data-plan-copy-fallback hidden><label>未能自动复制，可选择以下清单文本<textarea class="share-link-input" readonly aria-label="制作清单文本" rows="6"></textarea></label></div>`;
}

function openCraftPlan(opener) {
  const dialog = openUtilityDialog("制作清单", renderPlanBody(), opener, "planner-dialog");
  if (!dialog) return;
  const update = (preserveRows = false) => {
    if (!preserveRows) { dialog.querySelector(".mission-dialog-body").innerHTML = renderPlanBody(); return; }
    // Keep editable controls mounted so blur, clicks and keyboard focus survive recalculation.
    const next = document.createElement("template");
    next.innerHTML = renderPlanBody();
    for (const selector of [".plan-summary", ".plan-warnings", ".plan-material-section", ".plan-toolbar .detail-note"]) {
      dialog.querySelector(selector).replaceWith(next.content.querySelector(selector));
    }
    for (const element of dialog.querySelectorAll("[data-plan-row]")) {
      const row = state.craftPlan.find(item => item.recordId === element.dataset.planRow);
      if (!row) continue;
      element.querySelector("[data-plan-quantity]").value = row.quantity;
      element.querySelector('[data-plan-step="-1"]').disabled = row.quantity <= 1;
      element.querySelector('[data-plan-step="1"]').disabled = row.quantity >= 9999;
    }
    dialog.querySelector("[data-copy-plan] .action-tooltip").textContent = "复制清单";
    dialog.querySelector("[data-copy-status]").textContent = "";
    const fallback = dialog.querySelector("[data-plan-copy-fallback]");
    if (!fallback.hidden) fallback.querySelector("textarea").value = craftPlanText();
  };
  const commitRow = target => {
    const row = state.craftPlan.find(item => item.recordId === target.closest("[data-plan-row]")?.dataset.planRow);
    if (!row) return;
    const choice = target.dataset.planChoice;
    const value = Number(target.value);
    if (choice === undefined && !target.matches("[data-plan-quantity]")) return;
    if (Number.isFinite(value) && target.value.trim() && (choice !== undefined || value !== row.quantity)) {
      savePlan(plan => {
        const current = plan.find(item => item.recordId === row.recordId);
        if (!current) return;
        if (choice !== undefined) current.choices[choice] = value;
        else current.quantity = Math.min(9999, Math.max(1, Math.round(value)));
      });
    }
    update(true);
  };
  dialog.addEventListener("change", event => commitRow(event.target));
  dialog.addEventListener("pointerdown", event => {
    // Commit the quantity after activation, so blur cannot move the copy target mid-tap.
    if (event.target.closest("[data-copy-plan]")) event.preventDefault();
  });
  dialog.addEventListener("click", event => {
    const copy = event.target.closest("[data-copy-plan]");
    if (copy) {
      const draft = dialog.querySelector("[data-plan-quantity]:focus");
      if (draft) commitRow(draft);
      copy.focus({preventScroll: true});
      copyCraftPlan(dialog, copy);
      return;
    }
    const step = event.target.closest("[data-plan-step]");
    if (step) {
      const element = step.closest("[data-plan-row]");
      const row = state.craftPlan.find(item => item.recordId === element.dataset.planRow);
      if (!row) return;
      const delta = Number(step.dataset.planStep);
      savePlan(plan => {
        const current = plan.find(item => item.recordId === row.recordId);
        if (current) current.quantity = Math.min(9999, Math.max(1, current.quantity + delta));
      });
      update(true);
      if (step.disabled) element.querySelector("[data-plan-quantity]").focus({preventScroll: true});
    } else if (event.target.closest("[data-remove-plan]")) {
      const id = event.target.closest("[data-plan-row]").dataset.planRow;
      savePlan(plan => {
        const index = plan.findIndex(row => row.recordId === id);
        if (index >= 0) plan.splice(index, 1);
      });
      update();
    } else if (event.target.closest("[data-clear-plan]")) {
      if (window.confirm("清空当前制作清单？")) { savePlan(plan => plan.splice(0)); update(); }
    }
  });
}

function addToPlan(recordId, opener) {
  savePlan(plan => {
    const existing = plan.find(row => row.recordId === recordId);
    if (existing) existing.quantity = Math.min(9999, existing.quantity + 1);
    else if (plan.length < 100) plan.push({recordId, quantity: 1, choices: {}});
  });
  openCraftPlan(opener);
}

function blueprintShareUrl(id, mode = state.mode) {
  return shareUrl({blueprint: id, mode: mode === "dismantle" ? mode : "craft"});
}

function shareUrl(fields) {
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = new URLSearchParams(fields).toString();
  return url.href;
}

async function shareBlueprint(id, opener) {
  const link = blueprintShareUrl(id);
  try {
    await navigator.clipboard.writeText(link);
    if (opener?.isConnected) { opener.textContent = "已复制"; opener.setAttribute("aria-label", "蓝图链接已复制"); }
  } catch {
    const dialog = openUtilityDialog("蓝图链接", `<label class="share-link-label">${escapeHtml(recordName(state.records.find(r => r.id === id)))}<input class="share-link-input" value="${escapeHtml(link)}" readonly aria-label="蓝图链接" /></label>`, opener);
    dialog?.querySelector("input")?.select();
  }
}

function restoreSharedBlueprint() {
  const params = new URLSearchParams(window.location.hash.slice(1));
  const id = params.get("blueprint");
  if (!id) return;
  const record = state.records.find(item => item.id === id);
  if (!record) {
    openUtilityDialog("蓝图未收录", '<p class="mission-empty">该链接对应的蓝图在当前版本中未收录。</p>');
    return;
  }
  state.query = ""; els.searchInput.value = ""; state.favoritesOnly = false;
  setMode(params.get("mode") === "dismantle" && hasDismantleOutputs(record) ? "dismantle" : "craft");
  resetFilters(); updateFavoriteControl(); selectRecord(id);
}

function filterShareUrl(filters = state) {
  const mode = filters.mode === "dismantle" ? "dismantle" : "craft";
  const records = mode === "dismantle" ? state.records.filter(hasDismantleOutputs) : state.records;
  const selection = normalizeFilterSelection({...filters, mode, favoritesOnly: false}, records);
  const params = new URLSearchParams({view: "filters", v: "1", mode});
  const query = selection.query.trim();
  if (query.length > 1000) throw new Error("搜索词过长，无法生成筛选链接。");
  if (query) params.set("q", query);
  for (const key of FILTER_KEYS) if (!["all", "none"].includes(selection[key])) params.set(key, selection[key]);
  if (selection.source === "mission") params.set("source", "1");
  if (["name", "sources"].includes(selection.sort)) params.set("sort", selection.sort);
  if (state.data.version) params.set("live", state.data.version);
  if (params.toString().length > 12000) throw new Error("筛选链接过长，无法生成分享链接。");
  const url = new URL(window.location.href);
  url.search = "";
  url.hash = params.toString();
  return url.href;
}

function parseSharedFilters(params) {
  const keys = ["view", "v", "mode", "q", "sort", "live", ...FILTER_KEYS];
  if (params.toString().length > 12000 || params.get("view") !== "filters" || params.get("v") !== "1"
    || !["craft", "dismantle"].includes(params.get("mode"))
    || keys.some(key => params.getAll(key).length > 1)
    || keys.some(key => (params.get(key) || "").length > (key === "q" ? 1000 : 300))
    || (params.has("source") && !["0", "1", ...Object.keys(SOURCE_LABELS)].includes(params.get("source")))
    || (params.has("sort") && !["relevance", "name", "sources"].includes(params.get("sort")))) {
    return {error: "筛选链接格式无效或版本不支持，未应用该链接。"};
  }
  const selection = {mode: params.get("mode"), query: (params.get("q") || "").trim(),
    sort: params.get("sort") || "relevance", favoritesOnly: false};
  for (const key of FILTER_KEYS) selection[key] = params.get(key) || (key === "componentType" || key === "componentClass" ? "none" : "all");
  if (selection.source === "1") selection.source = "mission";
  if (selection.source === "0") selection.source = "all";
  const records = selection.mode === "dismantle" ? state.records.filter(hasDismantleOutputs) : state.records;
  const normalized = normalizeFilterSelection(selection, records);
  const adjusted = FILTER_KEYS.some(key => params.has(key) && selection[key] !== normalized[key]);
  const changedVersion = params.has("live") && params.get("live") !== state.data.version;
  return {selection: normalized, adjusted, changedVersion};
}

async function shareFilters(button) {
  let link;
  try { link = filterShareUrl(); }
  catch (error) { openUtilityDialog("无法分享筛选", `<p class="mission-empty">${escapeHtml(error.message)}</p>`, button); return; }
  try {
    await navigator.clipboard.writeText(link);
    if (button.isConnected) {
      button.querySelector(".action-tooltip").textContent = "筛选链接已复制（不含收藏）";
      document.querySelector("#filterShareStatus").textContent = "筛选链接已复制，不包含收藏或制作清单";
    }
  } catch {
    if (!button.isConnected) return;
    const dialog = openUtilityDialog("筛选链接", `<label class="share-link-label">当前公开筛选（不含收藏和制作清单）<input class="share-link-input" value="${escapeHtml(link)}" readonly aria-label="筛选链接" /></label>`, button);
    dialog?.querySelector("input")?.select();
  }
}

function restoreSharedLocation() {
  const params = new URLSearchParams(window.location.hash.slice(1));
  // dialog.close() queues its close event. Finish cleanup before changing routes.
  const dialog = document.querySelector("dialog.mission-dialog");
  if (dialog) {
    if (dialog.dataset.rerouting) return;
    dialog.dataset.rerouting = "true";
    dialog.addEventListener("close", restoreSharedLocation, {once: true});
    if (dialog.open) dialog.close();
    return;
  }
  if (params.has("mission")) {
    closeMineralInfo(false);
    closeDropdowns();
    const id = params.get("mission");
    if ([...params].length !== 1 || !state.missions.has(id) || !state.data.missionRewards?.missions?.[id]) {
      openUtilityDialog("任务未收录", '<p class="mission-empty">任务链接无效，或当前版本已不再收录这项任务。</p>');
      return;
    }
    openMissionInfo(id);
    return;
  }
  if (params.get("view") !== "filters") { restoreSharedBlueprint(); return; }
  const result = parseSharedFilters(params);
  if (result.error) { openUtilityDialog("筛选链接未应用", `<p class="mission-empty">${escapeHtml(result.error)}</p>`); return; }
  window.clearTimeout(searchInputTimer);
  closeMineralInfo(false);
  closeDropdowns();
  Object.assign(state, result.selection, {selectedId: null});
  els.searchInput.value = state.query;
  updateModeUI();
  document.querySelectorAll(".sort").forEach(button => {
    button.classList.toggle("active", button.dataset.sort === state.sort);
    button.setAttribute("aria-pressed", String(button.dataset.sort === state.sort));
  });
  applyFilters();
  const notes = [result.changedVersion ? "数据版本已变化，筛选结果以当前版本为准。" : "",
    result.adjusted ? "链接中的部分筛选已不可用，已按当前数据调整。" : ""].filter(Boolean);
  if (notes.length) openUtilityDialog("筛选已恢复", `<p class="mission-empty">${escapeHtml(notes.join(" "))}</p>`);
}

function formatDataUpdatedAt(value) {
  if (!value) return "更新时间暂无";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "更新时间暂无";
  const formatted = new Intl.DateTimeFormat("zh-CN", {
    timeZone: "Asia/Shanghai",
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  })
    .format(date)
    .replace(/\//g, "/");
  return `更新 ${formatted}`;
}

const categoryOrder = [
  ["all", "全部"],
  ["ship_component", "舰船组件"],
  ["ship_weapon", "舰船武器"],
  ["personal_weapon", "单兵武器"],
  ["weapon_attachment", "武器配件"],
  ["armor", "护甲装备"],
  ["tool_module", "工具模块"],
  ["other", "其他"],
];

const gradeOrder = [
  ["all", "全部"],
  ["1", "A 级"],
  ["2", "B 级"],
  ["3", "C 级"],
  ["4", "D 级"],
];

const componentClassOrder = [
  ["all", "全部"],
  ["Military", "军用"],
  ["Civilian", "民用"],
  ["Stealth", "隐形"],
  ["Competition", "竞赛"],
  ["Industrial", "工业"],
];

const componentTypeOrder = [
  ["all", "全部"],
  ["cooler", "冷却器"],
  ["powerplant", "电源"],
  ["shield", "护盾"],
  ["quantumdrive", "量子驱动"],
  ["radar", "雷达"],
  ["mininglaser", "采矿激光"],
  ["tractorbeam", "牵引光束"],
  ["refuelling", "加油模块"],
  ["salvage", "打捞模块"],
];

const flowcldMaterialOrder = [
  "Agricium",
  "Beradom",
  "Beryl",
  "Bexalite",
  "Borase",
  "Copper",
  "Corundum",
  "Dolivine",
  "Feynmaline",
  "Glacosite",
  "Gold",
  "Hephaestanite",
  "Iron",
  "Laranite",
  "Lindinium",
  "Ouratite",
  "Pressurized Ice",
  "Quartz",
  "Riccite",
  "Sadaryx",
  "Savrilium",
  "Silicon",
  "Stileron",
  "Taranite",
  "Tin",
  "Titanium",
  "Torite",
  "Tungsten",
];

const flowcldMaterialLabels = {
  Agricium: "艾瑞格金属",
  Aluminum: "铝",
  Aphorite: "紫钠水晶",
  Aslarite: "阿斯莱晶体",
  Beradom: "冰蓝珀",
  Beryl: "绿柱石",
  Bexalite: "贝沙电气石",
  Borase: "波射矿石",
  Carinite: "肯瑞特矿石",
  Copper: "铜",
  Corundum: "刚玉",
  Dolivine: "暗橄榄石",
  Feynmaline: "费恩麻林",
  Glacosite: "格拉科石",
  Gold: "金",
  Hadanite: "哈丹水晶",
  Hephaestanite: "火神石",
  Iron: "铁",
  Janalite: "加纳石",
  Laranite: "砬兰石",
  Lindinium: "林登金",
  Ouratite: "欧特拉烃",
  "Pressurized Ice": "压缩冰",
  Quartz: "石英",
  Quantainium: "量子矿",
  Quantanium: "量子矿",
  Riccite: "愈金",
  Sadaryx: "萨达瑞晶",
  "Saldynium (Ore)": "烁迪银",
  "Saldynium Ore": "烁迪银",
  Saldynium: "烁迪银",
  Savrilium: "萨维里金属",
  Silicon: "硅",
  Stileron: "稀钛铁",
  Taranite: "塔兰导电石",
  Tin: "锡",
  Titanium: "钛",
  Torite: "托瑞特金属",
  Tungsten: "钨",
};

const missionTypeOrder = [
  ["all", "全部"],
  ["Mercenary", "雇佣兵"],
  ["Ship Mining", "舰船采矿"],
  ["Hauling - Interstellar", "星际货运"],
  ["Hauling - Stellar", "星际货运"],
  ["Refueling", "加油"],
  ["Hand Mining", "手持采矿"],
  ["Priority", "优先任务"],
  ["Battaglia", "巴塔利亚任务"],
  ["Wikelo - Other Items", "维科洛物品兑换"],
  ["Wikelo - Vehicles", "维科洛载具兑换"],
  ["Hauling", "货运"],
  ["Delivery", "快递"],
  ["Courier", "快递"],
  ["Salvage", "打捞"],
  ["Bounty Hunter", "赏金猎人"],
  ["Investigation", "调查"],
  ["Collection", "采集"],
  ["Other", "其他"],
];

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function formatNumber(value) {
  if (value === null || value === undefined || value === "") return "未知";
  return new Intl.NumberFormat("zh-CN").format(value);
}

function formatChance(value) {
  if (value === null || value === undefined || value === "") return "";
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  if (number <= 1) return `${Math.round(number * 100)}%`;
  return `${number}%`;
}

function formatTime(seconds) {
  if (seconds == null || typeof seconds !== "number" || !Number.isFinite(seconds) || seconds < 0) return "未知";
  if (seconds < 60) return `${seconds} 秒`;
  const minutes = Math.floor(seconds / 60);
  const remain = seconds % 60;
  return remain ? `${minutes} 分 ${remain} 秒` : `${minutes} 分钟`;
}

function preferZh(value, fallback = "") {
  const text = String(value ?? "").trim();
  return text || fallback;
}

function compactSizeTokens(value) {
  return String(value ?? "")
    .replace(/[（(]\s*S0*(\d+)\s*尺寸\s*[）)]/gi, "(S$1)")
    .replace(/\bS0+(\d+)\s*尺寸\b/gi, "S$1")
    .replace(/\bS0+(\d+)\b/g, "S$1");
}

function normalizeSearchText(value) {
  return compactSizeTokens(value)
    .toLowerCase()
    .replace(/[()（）"'“”‘’/\\.,;:·，。；：、\-\s_]+/g, "");
}

function getFirstTier(record) {
  return record.tiers?.[0] || { slots: [], craftTimeSeconds: null };
}

function getAllMaterials(record) {
  return getFirstTier(record).slots.flatMap((slot, slotIndex) =>
    slot.options.map((option, optionIndex) => ({
      ...option,
      optionIndex,
      slot: slot.name,
      slotZh: slot.nameZh,
      slotIndex,
      slotData: slot,
    })),
  );
}

function getDismantleOutputs(record) {
  return record.dismantle?.outputs || [];
}

function hasDismantleOutputs(record) {
  return getDismantleOutputs(record).length > 0;
}

function recordName(record) {
  return compactSizeTokens(preferZh(record.zh?.name, record.name));
}

function recordManufacturer(record) {
  return preferZh(record.zh?.manufacturer, record.manufacturer);
}

function recordType(record) {
  if (record.category.id === "ship_weapon") return recordWeaponType(record);
  return preferZh(record.zh?.type, record.type);
}

function recordSubtype(record) {
  return preferZh(record.zh?.subtype, record.subtype);
}

function recordGear(record) {
  const mapped = { fpsgear: "单兵装备", vehiclegear: "载具装备", missionitems: "任务物品" };
  return mapped[record.gear] || preferZh(record.zh?.gear, record.gear);
}

function statZh(record, key) {
  return preferZh(record.stats?.zh?.[key], record.stats?.[key]);
}

function gradeLabel(value) {
  return { 1: "A 级", 2: "B 级", 3: "C 级", 4: "D 级" }[value] || "未知";
}

function sizeLabel(value) {
  if (value === null || value === undefined || value === "") return "未知尺寸";
  return `S${value}`;
}

function materialZhName(item) {
  return item.nameZh || flowcldMaterialLabels[item.name] || item.name;
}

function materialDisplayLabel(name, zh) {
  const english = String(name ?? "").trim();
  const chinese = String(zh ?? "").trim();
  if (english && chinese && english !== chinese) return `${chinese} (${english})`;
  return chinese || english || "未知材料";
}

function materialName(item) {
  return materialDisplayLabel(item.name, materialZhName(item));
}

function materialKind(item) {
  const mapped = { resource: "资源", item: "物品", material: "材料" };
  return mapped[item.kind] || preferZh(item.kindZh, item.kind);
}

function materialSlot(item) {
  const label = item.slot === "<= PLACEHOLDER =>" ? "材料槽位未命名" : preferZh(item.slotZh, item.slot);
  const count = item.slotData?.options?.length;
  return count > 1 ? label + " · " + count + " 选 1" : label;
}

function modifierName(modifier) {
  return preferZh(modifier.propertyNameZh, modifier.propertyName);
}

function qualitySlotKey(record, slotIndex) {
  return `${record.id}:${slotIndex}`;
}

function qualitySlotMinimum(slot) {
  return Math.max(0, ...(slot?.options || []).map((option) => Number(option.minQuality) || 0));
}

function qualitySlotBaseline(slot) {
  return Math.max(qualitySlotMinimum(slot), 500);
}

function qualitySlotValue(record, slot, slotIndex) {
  const key = qualitySlotKey(record, slotIndex);
  const minimum = qualitySlotMinimum(slot);
  const stored = Number(state.qualityValues[key]);
  if (Number.isFinite(stored)) return Math.max(minimum, Math.min(1000, stored));
  return qualitySlotBaseline(slot);
}

function modifierFactor(modifier, quality) {
  const start = Number(modifier.startQuality) || 0;
  const end = Number(modifier.endQuality) || 1000;
  const startValue = Number(modifier.modifierAtStart) || 0;
  const endValue = Number(modifier.modifierAtEnd) || 0;
  if (end <= start) return endValue;
  const progress = Math.max(0, Math.min(1, (quality - start) / (end - start)));
  return startValue + (endValue - startValue) * progress;
}

function suspectModifier(modifier) {
  // Full-range mitigation multipliers should not fall severalfold as quality rises.
  return modifier.propertyKey === "armor_damagemitigation" && !modifier.additive
    && modifier.startQuality === 0 && modifier.endQuality === 1000
    && modifier.modifierAtEnd > 0 && modifier.modifierAtStart > Math.max(1, 2 * modifier.modifierAtEnd);
}

function canAdjustQuality(record, slot) {
  return !record.recipeIssue && slot?.modifiers?.some(modifier => !suspectModifier(modifier));
}

function recipeWarning(record) {
  if (record.recipeIssue) return "配方数据异常，材料仅供参考，已暂停品质模拟。";
  if (getFirstTier(record).slots?.some(slot => slot.modifiers?.some(suspectModifier))) {
    return "伤害减免系数异常，已暂停该项模拟。";
  }
  return "";
}

function modifierGroups(slot) {
  const groups = new Map();
  (slot?.modifiers || []).forEach((modifier) => {
    if (suspectModifier(modifier)) return;
    const propertyKey = modifier.propertyKey || modifier.propertyName;
    if (!propertyKey) return;
    const key = `${propertyKey}:${modifier.additive ? "add" : "multiply"}`;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(modifier);
  });
  return [...groups.values()];
}

function modifierGroupValue(modifiers, quality) {
  const segments = [...modifiers].sort((a, b) => (Number(a.startQuality) || 0) - (Number(b.startQuality) || 0));
  if (!segments.length) return 0;
  const exact = segments.find((segment) => quality >= Number(segment.startQuality) && quality <= Number(segment.endQuality));
  if (exact) return modifierFactor(exact, quality);
  if (quality < Number(segments[0].startQuality)) return modifierFactor(segments[0], quality);
  return modifierFactor(segments[segments.length - 1], quality);
}

function renderQualityModifiers(slot, quality) {
  const groups = modifierGroups(slot);
  if (!groups.length) return "";
  return `
    <div class="quality-modifier-list">
      ${groups
        .map((group) => {
          const modifier = group[0];
          const value = modifierGroupValue(group, quality);
          const valueLabel = modifier.additive ? `修正 ${value > 0 ? "+" : ""}${formatNumber(value)}` : `系数 ${value.toFixed(3).replace(/0+$/, "").replace(/\.$/, "")}×`;
          return `<span><strong>${escapeHtml(modifierName(modifier))}</strong><small>${escapeHtml(valueLabel)}</small></span>`;
        })
        .join("")}
    </div>
  `;
}

function renderMaterialQuality(record, slot, slotIndex) {
  if (!canAdjustQuality(record, slot)) return "";
  const quality = qualitySlotValue(record, slot, slotIndex);
  const minimum = qualitySlotMinimum(slot);
  const confirmed = state.qualityConfirmed[qualitySlotKey(record, slotIndex)] === true;
  return `
    <div class="material-quality" data-quality-slot="${escapeHtml(qualitySlotKey(record, slotIndex))}">
      <div class="material-quality-control">
        <input type="range" min="${minimum}" max="1000" step="1" value="${quality}" data-quality-input data-record-id="${escapeHtml(record.id)}" data-slot-index="${slotIndex}" aria-label="${escapeHtml(preferZh(slot.nameZh, slot.name))}品质" />
        <div class="quality-number" data-confirmed="${confirmed}" style="--quality-digits: ${String(quality).length}"><span>品质</span><input type="number" inputmode="numeric" min="${minimum}" max="1000" step="1" value="${confirmed ? quality : ""}" placeholder="${quality}" data-quality-number data-record-id="${escapeHtml(record.id)}" data-slot-index="${slotIndex}" aria-label="${escapeHtml(preferZh(slot.nameZh, slot.name))}品质数值" aria-describedby="qualityHint-${escapeHtml(qualitySlotKey(record, slotIndex))}" /><span class="quality-input-hint" id="qualityHint-${escapeHtml(qualitySlotKey(record, slotIndex))}" role="tooltip">点击输入品质 · ${minimum}–1000</span></div>
      </div>
      ${renderQualityModifiers(slot, quality)}
    </div>
  `;
}

function aggregateQualityEffects(record) {
  const effects = new Map();
  if (record.recipeIssue) return effects;
  getFirstTier(record).slots.forEach((slot, slotIndex) => {
    const quality = qualitySlotValue(record, slot, slotIndex);
    const baseline = qualitySlotBaseline(slot);
    modifierGroups(slot).forEach((group) => {
      const modifier = group[0];
      const propertyKey = modifier.propertyKey || modifier.propertyName;
      if (!propertyKey) return;
      if (!effects.has(propertyKey)) {
        effects.set(propertyKey, {
          propertyKey,
          label: modifierName(modifier),
          currentMultiplier: 1,
          baselineMultiplier: 1,
          currentAdditive: 0,
          baselineAdditive: 0,
          hasMultiplier: false,
          hasAdditive: false,
        });
      }
      const effect = effects.get(propertyKey);
      const currentValue = modifierGroupValue(group, quality);
      const baselineValue = modifierGroupValue(group, baseline);
      if (modifier.additive) {
        effect.currentAdditive += currentValue;
        effect.baselineAdditive += baselineValue;
        effect.hasAdditive = true;
      } else {
        effect.currentMultiplier *= currentValue;
        effect.baselineMultiplier *= baselineValue;
        effect.hasMultiplier = true;
      }
    });
  });

  effects.forEach((effect) => {
    effect.ratio = effect.baselineMultiplier === 0 ? 1 : effect.currentMultiplier / effect.baselineMultiplier;
    effect.additiveDelta = effect.currentAdditive - effect.baselineAdditive;
  });
  return effects;
}

function formatQualityValue(value, digits = 2, unit = "") {
  const maximumFractionDigits = Math.max(0, Number(digits) || 0);
  const text = new Intl.NumberFormat("zh-CN", {
    maximumFractionDigits,
    minimumFractionDigits: 0,
  }).format(value);
  return `${text}${unit ? ` ${unit}` : ""}`;
}

function renderCompactableQualityValue(value, digits, unit) {
  const full = formatQualityValue(value, digits, unit);
  if (!Number.isFinite(value) || Math.abs(value) < 10000) return escapeHtml(full);
  const number = new Intl.NumberFormat("zh-CN", { maximumFractionDigits: 0 }).format(value / 10000);
  const short = `${number}万${unit || ""}`;
  return `<abbr class="compact-number" title="${escapeHtml(full)}" data-full="${escapeHtml(full)}" data-short="${escapeHtml(short)}">${escapeHtml(full)}</abbr>`;
}

function fitQualitySummary() {
  const summary = els.detailPanel.querySelector("[data-quality-summary-content]");
  if (!summary || summary.closest(".recipe-preview:not([open])")) return;
  summary.querySelectorAll(".quality-result-item").forEach(card => {
    const numbers = [...card.querySelectorAll(".compact-number")];
    if (!numbers.length) return;
    const probe = card.cloneNode(true);
    probe.classList.remove("compact-values");
    probe.setAttribute("aria-hidden", "true");
    probe.style.removeProperty("min-height");
    Object.assign(probe.style, { position: "absolute", visibility: "hidden", pointerEvents: "none", left: "0", top: "0", width: `${card.getBoundingClientRect().width}px`, height: "auto" });
    probe.querySelectorAll(".compact-number").forEach(number => { number.textContent = number.dataset.full; });
    summary.append(probe);
    const fullHeight = probe.getBoundingClientRect().height;
    // Fit the label and values together, not just the numeric group alone.
    probe.style.flexWrap = "nowrap";
    probe.querySelector(".quality-result-values").style.flexWrap = "nowrap";
    const singleLineHeight = probe.getBoundingClientRect().height;
    const compact = fullHeight > singleLineHeight + 0.5;
    probe.remove();
    numbers.forEach(number => { number.textContent = compact ? number.dataset.short : number.dataset.full; });
    card.classList.toggle("compact-values", compact);
  });
}

function signedQualityChange(value, suffix = "%") {
  const rounded = Math.abs(value) < 0.005 ? 0 : value;
  return `${rounded > 0 ? "+" : ""}${rounded.toFixed(2).replace(/\.00$/, "")}${suffix}`;
}

function qualityMetricValue(metric, effects) {
  let value = Number(metric.value);
  (metric.properties || []).forEach((propertyKey) => {
    const effect = effects.get(propertyKey);
    if (!effect) return;
    if (effect.hasMultiplier) value *= effect.ratio;
    if (effect.hasAdditive) value += effect.additiveDelta;
  });
  return value;
}

function renderQualitySummaryContent(record, effects = aggregateQualityEffects(record)) {
  const metrics = (record.qualityStats || []).filter(metric =>
    (metric.properties || []).every(key => effects.has(key)));
  const coveredProperties = new Set(metrics.flatMap((metric) => metric.properties || []));
  const metricCards = metrics.map((metric) => {
    const baseValue = Number(metric.value);
    const finalValue = qualityMetricValue(metric, effects);
    const percent = baseValue === 0 ? 0 : ((finalValue - baseValue) / Math.abs(baseValue)) * 100;
    const changed = Math.abs(finalValue - baseValue) > 0.0005;
    return `
      <div class="quality-result-item${changed ? " changed" : ""}">
        <strong>${escapeHtml(metric.label)}</strong>
        <span class="quality-result-values">
          <small>${renderCompactableQualityValue(baseValue, metric.digits, metric.unit)}</small>
          <i aria-hidden="true">→</i>
          <b>${renderCompactableQualityValue(finalValue, metric.digits, metric.unit)}</b>
          <em>${escapeHtml(changed ? signedQualityChange(percent) : "无变化")}</em>
        </span>
      </div>
    `;
  });
  const relativeCards = [...effects.values()]
    .filter((effect) => !coveredProperties.has(effect.propertyKey))
    .map((effect) => {
      const change = effect.hasMultiplier ? (effect.ratio - 1) * 100 : effect.additiveDelta;
      const changed = Math.abs(change) > 0.005;
      const start = effect.hasMultiplier ? "100%" : "0";
      const end = effect.hasMultiplier ? `${(effect.ratio * 100).toFixed(2).replace(/\.00$/, "")}%` : signedQualityChange(effect.additiveDelta, "");
      return `
        <div class="quality-result-item relative${changed ? " changed" : ""}">
          <strong>${escapeHtml(effect.label)}</strong>
          <span class="quality-result-values">
            <small>${start}</small>
            <i aria-hidden="true">→</i>
            <b>${escapeHtml(end)}</b>
            <em>${escapeHtml(changed ? signedQualityChange(change, effect.hasMultiplier ? "%" : "") : "无变化")}</em>
          </span>
        </div>
      `;
    });

  return `<div class="quality-result-grid" data-quality-summary-content>${[...metricCards, ...relativeCards].join("")}</div>`;
}

function renderQualitySummary(record) {
  const effects = aggregateQualityEffects(record);
  if (!effects.size) return "";
  return `
    <section class="detail-section quality-result-section" data-quality-summary>
      <div class="quality-result-heading">
        <h3>成品品质效果</h3>
        <span>Q500 标准</span>
      </div>
      ${renderQualitySummaryContent(record, effects)}
    </section>
  `;
}

function renderBaseStats(record) {
  const metrics = record.baseStats || [];
  if (!metrics.length) return "";
  return `<details class="detail-section base-stats">
    <summary>基础属性 <small>Q500 基准</small></summary>
    <div class="spec-grid">${metrics.map((metric) => `<div class="spec-item"><strong>${escapeHtml(metric.label)}</strong><span>${escapeHtml(formatQualityValue(metric.value, metric.digits, metric.unit))}</span></div>`).join("")}</div>
    ${(record.baseStatNotes || []).map((note) => `<p class="detail-note">${escapeHtml(note)}</p>`).join("")}
  </details>`;
}

function renderDismantle(record, standalone = false) {
  const dismantle = record.dismantle || {};
  const outputs = dismantle.outputs || [];
  if (!outputs.length) return "";
  return `
    <section class="detail-section dismantle-section">
      <h3>${standalone ? "拆解所得" : "拆解回收"}</h3>
      <p class="detail-note">${getFirstTier(record).slots.some(slot => slot.options.length > 1) ? "仅列出确定可回收的材料，不计入多选槽位。" : "按当前 LIVE 拆解规则计算，显示可回收的资源与物品；实际结果以游戏版本为准。"}</p>
      <div class="dismantle-summary">
        <span>效率 ${Math.round((Number(dismantle.efficiency) || 0) * 100)}%</span>
        <span>耗时 ${formatTime(dismantle.timeSeconds)}</span>
      </div>
      <div class="dismantle-output-list">
        ${outputs
          .map((output) => {
            const amount = output.kind === "resource"
              ? `${formatNumber(output.quantity)} SCU`
              : `x${formatNumber(output.quantity)}`;
            return `<div><strong>${escapeHtml(materialDisplayLabel(output.name, output.nameZh))}</strong><span>${escapeHtml(materialKind(output))} · 回收 ${escapeHtml(amount)}</span></div>`;
          })
          .join("")}
      </div>
    </section>
  `;
}

const mineralLocationGroups = [
  ["starSystems", "星系"],
  ["planets", "行星"],
  ["moons", "卫星"],
  ["lagrangePoints", "拉格朗日点"],
  ["pointsOfInterest", "兴趣点"],
];

function mineralLocationInfo(name) {
  return state.mineralLocations?.materials?.[name] || null;
}

function mineralLocationLabel(location) {
  const zh = location.zh || location.en || "未知";
  const en = location.en || location.zh || "Unknown";
  return zh === en ? zh : `${zh} (${en})`;
}

function mineralLocationSubline(location) {
  const parts = [];
  if (location.systemEn) parts.push(mineralLocationLabel({en: location.systemEn, zh: location.systemZh}));
  if (location.parentEn && location.parentEn !== location.en && location.parentEn !== location.systemEn) {
    parts.push(mineralLocationLabel({en: location.parentEn, zh: location.parentZh}));
  }
  return parts.join(" › ");
}

function mineralLocationEntries(info) {
  return mineralLocationGroups.filter(([key]) => key !== "starSystems")
    .flatMap(([key, label]) => (info?.locations?.[key] || []).map(location => ({location, label})))
    .map((entry, index) => ({...entry, index}));
}

function mineralSystems(info) {
  const systems = new Map((info?.locations?.starSystems || []).map(system => [system.en, system]));
  for (const {location} of mineralLocationEntries(info)) {
    const key = location.systemEn || "unknown";
    if (!systems.has(key)) systems.set(key, {en: key, zh: location.systemZh || (key === "unknown" ? "星系未注明" : key)});
  }
  return [...systems.values()];
}

function renderMineralSystems(info) {
  const systems = mineralSystems(info);
  if (!systems.length) return "";
  if (systems.length === 1) return `<p class="mineral-system-label">${escapeHtml(systems[0].en === "unknown" ? systems[0].zh : mineralLocationLabel(systems[0]))}</p>`;
  return `<div class="mineral-system-filter" role="group" aria-label="分布星系" style="--system-count:${systems.length + 1}">
    <button type="button" data-mineral-system="all" aria-pressed="true">全部</button>
    ${systems.map(system => `<button type="button" data-mineral-system="${escapeHtml(system.en)}" aria-pressed="false" title="${escapeHtml(mineralLocationLabel(system))}">${escapeHtml(system.zh || system.en)}</button>`).join("")}
  </div>`;
}

function mineralLocationSignals(location, name) {
  const signals = location.signals || (location.signal?.values?.length ? [location.signal] : []);
  return [...new Map(signals.map(signal => [JSON.stringify([signal.mode, signal.base, signal.primaryMaterial, signal.clusterCounts, signal.values]), signal])).values()]
    .sort((left, right) => Number(right.primaryMaterial === name && !right.shared) - Number(left.primaryMaterial === name && !left.shared));
}

function renderLocationSignals(location, name, index) {
  const signals = mineralLocationSignals(location, name);
  if (!signals.length) return {button: "", panel: ""};
  const id = `mineralSignal-${index}`;
  const material = mineralLocationInfo(name)?.nameZh || name;
  const multipleModes = new Set(signals.map(signal => signal.mode)).size > 1;
  const button = `<button type="button" class="mineral-signal-badge" data-signal-trigger aria-expanded="false" aria-pressed="false" aria-controls="${id}" aria-haspopup="dialog" aria-label="查看${escapeHtml(location.zh || location.en)}信号" title="点击固定信号">信号</button>`;
  const entries = signals.map(signal => {
    const paired = !signal.shared && signal.clusterKnown && signal.clusterCounts?.length === signal.values.length;
    const mode = {ship: "舰采", roc: "ROC", fps: "手采"}[signal.mode] || "";
    const primary = signal.primaryMaterialZh || signal.primaryMaterial;
    const relation = signal.shared ? "扫描信号" : primary
      ? `${primary}为主矿${signal.primaryMaterial !== name ? `，伴生${material}` : ""}` : "信号参考";
    const values = signal.values.map((value, i) => {
      const label = signal.shared ? "单矿" : paired ? `${signal.clusterCounts[i]} 块` : "单矿参考";
      return `<span aria-label="${escapeHtml(label)}：${escapeHtml(formatNumber(value))}"><b>${escapeHtml(formatNumber(value))}</b></span>`;
    }).join("");
    return `<div class="mineral-signal-entry"><strong>${escapeHtml(multipleModes && mode ? `${mode} · ${relation}` : relation)}</strong>
      <div class="mineral-signal-values">${values}</div></div>`;
  }).join("");
  const panel = `<template id="${id}-content"><header class="mineral-signal-head"><div><strong id="${id}-title">${escapeHtml(mineralLocationLabel(location))}</strong><small>${escapeHtml(mineralLocationSubline(location))}</small></div><button type="button" data-close-signal aria-label="关闭信号">×</button></header>
    <div class="mineral-signal-content" tabindex="0" role="region" aria-label="矿体信号">${entries}
      <p class="mineral-signal-note">${signals.some(signal => !signal.shared) ? "混合矿体使用主矿信号，不代表只含该材料。" : ""}${signals.some(signal => signal.shared) ? "多种矿物信号相同，按单矿计。" : ""}</p>
    </div>
  </template>`;
  return {button, panel};
}

function closeLocationSignals(restoreFocus = false) {
  clearTimeout(mineralSignalCloseTimer);
  if (mineralSignalPositionFrame) window.cancelAnimationFrame(mineralSignalPositionFrame);
  mineralSignalPositionFrame = 0;
  if (!mineralSignal) return;
  const {button, panel} = mineralSignal;
  mineralSignalDismissedButton = button.matches(":hover") ? button : null;
  mineralSignal = null;
  button.setAttribute("aria-expanded", "false");
  button.setAttribute("aria-pressed", "false");
  button.title = "点击固定信号";
  panel.remove();
  if (restoreFocus && button.isConnected) button.focus({preventScroll: true});
}

function mineralSignalBounds(anchor, size, bounds, triggers = []) {
  // Keep both columns' visible signal-button lanes clear, not only the active button.
  const leftEdge = triggers.reduce((edge, rect) => rect.right <= anchor.left ? Math.max(edge, rect.right + 8) : edge, bounds.left);
  const rightEdge = triggers.reduce((edge, rect) => rect.left >= anchor.right ? Math.min(edge, rect.left - 8) : edge, bounds.right);
  const leftSpace = Math.max(0, anchor.left - leftEdge - 8);
  const rightSpace = Math.max(0, rightEdge - anchor.right - 8);
  const toLeft = size.width <= leftSpace || (size.width > rightSpace && leftSpace >= rightSpace);
  const width = Math.min(size.width, toLeft ? leftSpace : rightSpace);
  const top = Math.max(bounds.top, Math.min(anchor.top, bounds.bottom - size.height));
  return {left: toLeft ? anchor.left - width - 8 : anchor.right + 8, top,
    ...(width < size.width ? {maxWidth: width} : {})};
}

function showLocationSignals(button, mode = "hover") {
  if (mode === "hover" && (mineralSignal?.pinned || mineralSignalDismissedButton === button)) return;
  clearTimeout(mineralSignalCloseTimer);
  const overlay = button.closest(".mineral-overlay");
  const id = button.getAttribute("aria-controls");
  const template = overlay?.querySelector(`#${id}-content`);
  if (!template) return;
  if (mineralSignal?.button !== button) {
    closeLocationSignals();
    overlay.insertAdjacentHTML("beforeend", `<section class="mineral-signal-popover" id="${id}" role="dialog" aria-labelledby="${id}-title">${template.innerHTML}</section>`);
    mineralSignal = {button, panel: overlay.querySelector(".mineral-signal-popover")};
  }
  mineralSignalDismissedButton = null;
  mineralSignal.mode = mode;
  mineralSignal.pinned = mode !== "hover";
  button.setAttribute("aria-expanded", "true");
  button.setAttribute("aria-pressed", String(mineralSignal.pinned));
  button.title = mineralSignal.pinned ? "再次点击关闭信号" : "点击固定信号";
  positionLocationSignals();
}

function positionLocationSignals() {
  if (!mineralSignal) return;
  const {button, panel} = mineralSignal;
  const overlay = button.closest(".mineral-overlay");
  if (!button.isConnected || !button.getClientRects().length || !overlay) { closeLocationSignals(); return; }
  const card = overlay.querySelector(".mineral-card").getBoundingClientRect();
  const body = overlay.querySelector(".mineral-card-body").getBoundingClientRect();
  const footer = overlay.querySelector(".mineral-source").getBoundingClientRect();
  const anchor = button.getBoundingClientRect();
  if (anchor.bottom <= Math.max(0, card.top, body.top) || anchor.top >= Math.min(window.innerHeight, card.bottom, body.bottom)
    || anchor.right <= Math.max(0, card.left) || anchor.left >= Math.min(window.innerWidth, card.right)) {
    closeLocationSignals();
    return;
  }
  const bounds = {left: Math.max(8, card.left + 8), right: Math.min(window.innerWidth - 8, card.right - 8),
    top: Math.max(8, card.top + 8, body.top), bottom: Math.min(window.innerHeight - 8, card.bottom - 8, footer.top - 4)};
  // Short dialogs still need room for a readable, scrollable signal layer.
  if (bounds.bottom - bounds.top < 180) {
    bounds.top = Math.max(8, card.top + 8);
    bounds.bottom = Math.min(window.innerHeight - 8, card.bottom - 8);
  }
  panel.style.width = "max-content";
  panel.style.maxWidth = `${Math.min(360, bounds.right - bounds.left)}px`;
  panel.style.maxHeight = `${Math.min(400, bounds.bottom - bounds.top)}px`;
  const triggers = [...overlay.querySelectorAll("[data-signal-trigger]")]
    .map(trigger => trigger.getBoundingClientRect())
    .filter(rect => rect.width && rect.bottom > Math.max(body.top, bounds.top) && rect.top < Math.min(body.bottom, bounds.bottom));
  let position = mineralSignalBounds(anchor, panel.getBoundingClientRect(), bounds, triggers);
  if (position.maxWidth !== undefined) {
    panel.style.maxWidth = `${position.maxWidth}px`;
    position = mineralSignalBounds(anchor, panel.getBoundingClientRect(), bounds, triggers);
  }
  panel.style.left = `${position.left}px`;
  panel.style.top = `${position.top}px`;
}

function updateLocationSignalPosition() {
  if (!mineralSignal) return;
  if (!mineralSignal.pinned) { closeLocationSignals(); return; }
  if (mineralSignalPositionFrame) return;
  // Scroll and resize can arrive together; measure the final anchor once per frame.
  mineralSignalPositionFrame = window.requestAnimationFrame(() => {
    mineralSignalPositionFrame = 0;
    positionLocationSignals();
  });
}

function mineralSignalContains(target) {
  return !!target && !!mineralSignal && (mineralSignal.button.contains(target) || mineralSignal.panel.contains(target));
}

function deferCloseLocationSignals(target) {
  if (!mineralSignal || mineralSignal.mode !== "hover" || mineralSignalContains(target)) return;
  clearTimeout(mineralSignalCloseTimer);
  mineralSignalCloseTimer = setTimeout(() => closeLocationSignals(), 140);
}

function renderMineralLocationGroups(info, name, system = "all") {
  if (!info?.hasReliableLocations) {
    return `
      <div class="mineral-empty">
        <strong>暂无可靠产出区域</strong>
        <span>暂无地点数据</span>
      </div>
    `;
  }

  const entries = mineralLocationEntries(info).filter(({location}) => system === "all" || (location.systemEn || "unknown") === system);
  if (!entries.length) return '<div class="mineral-empty"><strong>仅提供星系范围</strong><span>暂无更细的产出区域</span></div>';
  const areas = entries.filter(({location}) => location.precision !== "template");
  const templates = entries.filter(({location}) => location.precision === "template");
  const renderEntries = rows => `<div class="mineral-location-list">${rows.map(({location, label, index}) => {
    const subline = mineralLocationSubline(location);
    const signals = renderLocationSignals(location, name, index);
    const type = {planet: "行星", moon: "卫星", belt: "矿带", cave: "洞穴", cluster: "小行星群", event: "活动区域", lagrange: "拉格朗日区域"}[location.locationType] || label;
    const modes = (location.modes || []).map(mode => ({ship: "舰采", roc: "ROC", fps: "手采"}[mode] || mode));
    return `<div class="mineral-location-item" data-mineral-location="${escapeHtml(location.id || location.en)}" data-location-system="${escapeHtml(location.systemEn || "unknown")}">
      <div class="mineral-location-heading"><strong>${escapeHtml(mineralLocationLabel(location))}</strong>${signals.button}</div>
      <small class="mineral-location-path">${escapeHtml([subline, type, ...modes, ...(!signals.button ? ["信号未提供"] : [])].filter(Boolean).join(" · "))}</small>
      ${signals.panel}
    </div>`;
  }).join("")}</div>`;
  return `${areas.length ? `<section class="mineral-location-group" aria-label="分布地区">${renderEntries(areas)}</section>` : ""}
    ${templates.length ? `<details class="mineral-location-group mineral-template-group"${!areas.length ? " open" : ""}><summary>通用区域模板 <small>非精确地点 · ${templates.length} 项</small></summary>${renderEntries(templates)}</details>` : ""}`;
}

function filterMineralSystem(button) {
  const overlay = button.closest(".mineral-overlay");
  const info = mineralLocationInfo(overlay?.dataset.mineralName);
  const system = button.dataset.mineralSystem;
  if (!info || (system !== "all" && !mineralSystems(info).some(item => item.en === system))) return;
  closeLocationSignals();
  mineralSignalDismissedButton = null;
  overlay.querySelectorAll("[data-mineral-system]").forEach(item => item.setAttribute("aria-pressed", String(item === button)));
  overlay.querySelector("[data-mineral-locations]").innerHTML = renderMineralLocationGroups(info, overlay.dataset.mineralName, system);
}

function renderMineralInfo(name) {
  const info = mineralLocationInfo(name);
  const displayName = materialDisplayLabel(name, info?.nameZh || flowcldMaterialLabels[name]);
  const commodity = info?.commodityName && info.commodityName !== name ? info.commodityName : "";
  const mineralMetadata = state.mineralLocations?.metadata || {};
  const latestMineralTimestamp = [mineralMetadata.retrievedAt, mineralMetadata.signalSyncedAt]
    .map((value) => (value ? new Date(value) : null))
    .filter((value) => value && !Number.isNaN(value.getTime()))
    .sort((left, right) => right.getTime() - left.getTime())[0];
  const updatedAt = latestMineralTimestamp
    ? latestMineralTimestamp.toLocaleString("zh-CN", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        timeZone: "Asia/Shanghai",
      })
    : "未知";

  return `
    <div class="mineral-overlay" role="presentation" data-mineral-name="${escapeHtml(name)}">
      <section class="mineral-card" role="dialog" aria-modal="true" aria-label="${escapeHtml(displayName)}矿物分布">
        <header class="mineral-card-head">
          <div>
            <span>矿物分布</span>
            <h3 tabindex="-1">${escapeHtml(displayName)}</h3>
            ${commodity ? `<small>匹配资源：${escapeHtml(commodity)}</small>` : ""}
          </div>
          <button type="button" class="mineral-close" data-close-mineral aria-label="关闭矿点详情">×</button>
        </header>
        <div class="mineral-card-body">
          ${renderMineralSystems(info)}
          <div data-mineral-locations>${renderMineralLocationGroups(info, name)}</div>
          ${info?.hasReliableLocations && mineralMetadata.schemaVersion === 2 ? '<p class="mineral-distribution-note">当前版本产出区域，不保证固定刷新；未提供可验证坐标，区域模板不对应指定空间站。</p>' : ""}
        </div>
        <footer class="mineral-source">
          <span>数据更新 ${escapeHtml(updatedAt)}</span>
          <span class="mineral-author">制作：Ayuan</span>
        </footer>
      </section>
    </div>
  `;
}

function openMineralInfo(name, opener = document.activeElement) {
  closeMineralInfo(false);
  mineralOpener = opener;
  mineralPreviousOverflow = document.body.style.overflow;
  document.body.style.overflow = "hidden";
  els.detailPanel.insertAdjacentHTML("beforeend", renderMineralInfo(name));
  els.detailPanel.querySelector(".mineral-card-head h3").focus({preventScroll: true});
}

function closeMineralInfo(restoreFocus = true) {
  const overlay = els.detailPanel.querySelector(".mineral-overlay");
  if (!overlay) return;
  closeLocationSignals();
  mineralSignalDismissedButton = null;
  overlay.remove();
  document.body.style.overflow = mineralPreviousOverflow;
  if (restoreFocus && mineralOpener?.isConnected) mineralOpener.focus({preventScroll: true});
  mineralOpener = null;
}

function missionTitle(mission) {
  return preferZh(mission.titleZh, mission.title).replace(/\[LOCATION\]/gi, "[地点]").replaceAll("[蓝图]", "").trim();
}

function renderMissionText(text) {
  return escapeHtml(text).replace(/\[[^\[\]\r\n]+\]/g, '<span class="mission-placeholder">$&</span>');
}

function initMissionRewards() {
  state.missions = new Map();
  state.rewardPools = new Map();
  for (const record of state.records) {
    for (const source of record.sources || []) {
      if (!state.rewardPools.has(source.poolId)) state.rewardPools.set(source.poolId, new Map());
      if (source.weight !== 0) state.rewardPools.get(source.poolId).set(record.id, record);
      for (const mission of source.missions || []) {
        if (mission.id) state.missions.set(mission.id, mission);
      }
    }
  }
}

function missionSystemLabels(mission) {
  const systems = [...new Set((mission.systems || []).filter((name) => typeof name === "string" && name.trim()))];
  if (!systems.length) {
    const req = state.data.missionRewards?.missions?.[mission.id]?.requirements;
    return missionChannel(req)?.terminal ? "" : "星系未注明";
  }
  return systems.map((name) => {
    const localized = state.data.missionRewards?.systems?.find((system) => system.name === name)?.nameZh;
    const location = Object.values(state.mineralLocations.materials || {})
      .flatMap((material) => material.locations?.starSystems || [])
      .find((system) => system.en === name);
    const zh = localized || location?.zh;
    return zh && zh !== name ? `${zh} (${name})` : name;
  }).join(" / ");
}

function renderMissionItems(rewards) {
  if (!rewards.length) return '<p class="mission-empty">暂无已记录的物品奖励</p>';
  return rewards.map((reward) => {
    const groups = reward.type === "weighted_choice" ? reward.groups || [] : [{ items: [reward] }];
    const conditions = [reward.awardOnlyToMissionOwner ? "仅任务拥有者" : "",
      reward.sendToPlayerHomeLocation ? "送至家乡仓库" : ""].filter(Boolean);
    const choiceNote = reward.type === "weighted_choice"
      ? `<p class="mission-reward-meta">${groups.length === 1 ? "触发该物品奖励时，以下物品作为一组一起发放。" : "按权重选择以下一个组合；选中组合内的物品一起发放，不是所有组合都获得。"}</p>` : "";
    return choiceNote + groups.map((group, index) => `
      <div class="mission-item-group">
        ${reward.type === "weighted_choice" ? `<p class="mission-reward-meta">${groups.length > 1 ? "备选物品组合" : "物品组合"} ${index + 1}${group.probability != null ? ` · 组合选择概率 ${escapeHtml(formatChance(group.probability))}` : ""}</p>` : ""}
        ${(group.items || []).map((item) => `<div class="mission-item-row">
          <strong>${escapeHtml(preferZh(item.nameZh, item.name))}</strong>
          <span>${item.amount != null ? `×${escapeHtml(formatNumber(item.amount))}` : "数量未注明"}</span>
        </div>`).join("")}
        ${conditions.length ? `<p class="mission-reward-meta">${escapeHtml(conditions.join(" · "))}</p>` : ""}
      </div>`).join("");
  }).join("");
}

function missionTypeLabel(mission) {
  return missionTypeOrder.find(([id]) => id === mission.missionType)?.[1] || mission.missionType || "类型未注明";
}

function missionLabel(item) {
  return preferZh(item?.nameZh, item?.name || "");
}

function missionChannel(req = {}) {
  if (req.scenarioDisabled) return null;
  const {board, parentId, hideInMobiGlas} = req;
  if (board?.kind === "career") {
    return {tone: "board", label: "公会面板", terminal: missionLabel(board) || "公会合约"};
  }
  if (board?.kind === "notice") return {tone: "board", label: "个人合约板"};
  // Only explicit nulls mean the snapshot checked both references.
  if (board === null && parentId === null && hideInMobiGlas === false) {
    return {tone: "wrist", label: "手环接取"};
  }
  return null;
}

function renderMissionTags(mission, req = {}) {
  const tags = [];
  const add = (color, label) => tags.push(`<span class="mission-tag tag-${color}">${escapeHtml(label)}</span>`);
  if (mission.missionType) add("type", missionTypeLabel(mission));
  if (req.scenarioDisabled) add("limited", "任务场景未开放");
  if (typeof req.illegal === "boolean") add(req.illegal ? "illegal" : "legal", req.illegal ? "非法任务" : "合法任务");
  const channel = missionChannel(req);
  if (channel) add(channel.tone, channel.label);
  if (req.parentId) add("subtask", "子任务");
  if (typeof req.canBeShared === "boolean") add("sharing", req.canBeShared ? "可共享" : "不可共享");
  if (req.onceOnly) add("limited", "仅限一次");
  return tags.length ? `<div class="mission-tags">${tags.join("")}</div>` : "";
}

function missionRegionName(region) {
  if (region.system === "Pyro" && /^Region[A-D]$/.test(region.name)) return `派罗区域 ${region.name.slice(-1)}`;
  if (region.nameZh) return region.nameZh;
  const members = (region.locations || []).map(id => state.data.missionRewards?.locations?.[id]);
  if (members.length > 1 && members.every(place => place?.type === "Star" && place.nameZh)) {
    return members.map(place => place.nameZh).join(" / ");
  }
  return /^[A-Za-z]+And[A-Z][A-Za-z]+$/.test(region.name) ? "区域名称未解析" : region.name;
}

function missionRanks(req) {
  const owners = rank => (rank?.owners || []).map(missionLabel).filter(Boolean).join(" / ");
  const ranks = [];
  const {minStanding: min, maxStanding: max} = req;
  if (min && max && (owners(min) !== owners(max) ||
      JSON.stringify(min.owners?.map(o => o.guid)) !== JSON.stringify(max.owners?.map(o => o.guid)))) {
    ranks.push({name: owners(min), min}, {name: owners(max), max});
  } else if (min || max) {
    ranks.push({name: owners(min || max), min, max});
  }
  for (const group of req.additionalStandings || []) {
    ranks.push({name: missionLabel(group.owner), min: group.minStanding, max: group.maxStanding});
  }
  return ranks;
}

function sameMissionRank(min, max) {
  return Boolean(min?.name && max && min.name === max.name && min.nameKey === max.nameKey
    && min.minReputation === max.minReputation && min.includeWhenSharing === max.includeWhenSharing
    && missionLabel(min) === missionLabel(max));
}

function guildMissionScope(reach, guided) {
  switch (reach?.name) {
    case "Global": return guided ? "全星球 · 各公会大厅均可接取" : "全星球";
    case "Regional": return guided ? "区域限定 · 区域内需有合适地点" : "区域限定";
    case "Local": return guided ? "本地限定 · 附近需有合适地点" : "本地限定";
    case "Intra-System": return "星系范围";
    default: return missionLabel(reach);
  }
}

function renderMissionAccess(req, ranks) {
  const rows = [];
  const row = (label, content) => rows.push(`<div><dt>${label}</dt><dd>${content}</dd></div>`);
  const channel = missionChannel(req);
  const guild = channel?.terminal;
  const ids = req.acceptLocations || [];
  const rewards = state.data.missionRewards;
  const guide = guild && !ids.length && req.board.hallGuide && rewards?.version && rewards.version === state.data.version
    && rewards.locations?.[req.board.hallGuide];
  const regions = (req.regions || []).map(missionRegionName);
  if (guide) {
    const planet = guide.nameZh && guide.nameZh !== guide.name ? `${guide.nameZh}（${guide.name}）` : guide.name;
    row("接取地点", `${escapeHtml(planet)}地表公会大厅`);
  } else if (regions.length) {
    row("接取区域", regions.map(label => `<span class="mission-channel">${escapeHtml(label)}</span>`).join(" "));
  }
  if (ids.length) {
    row(guild ? "接取地点" : "接取位置", ids.length <= 2 ? ids.map(id => escapeHtml(missionLocation(id))).join(" / ") : `${formatNumber(ids.length)} 处位置限制`);
  } else if (guild && !guide) {
    row("接取地点", "公会大厅");
  }
  if (guild) {
    const issuer = missionLabel(req.issuer);
    const entry = issuer && issuer !== guild ? ` <span class="mission-channel">→ ${escapeHtml(issuer)}</span>` : "";
    row("接取终端", `${escapeHtml(guild)}${entry}`);
    const scope = guildMissionScope(req.board.reach, guide);
    if (scope) row("任务范围", escapeHtml(scope));
  }
  const parent = req.parentId && state.missions.get(req.parentId);
  if (parent) row("主任务", renderMissionText(missionTitle(parent)));
  if (ranks.length) row("声望要求", ranks.map(({name, min, max}) => {
    const low = missionLabel(min);
    const high = missionLabel(max);
    const range = sameMissionRank(min, max) ? `仅限 ${low}` : low && high ? `${low} 至 ${high}`
      : low ? `最低 ${low}` : high ? `最高 ${high}` : "等级未注明";
    return `<span class="mission-rank">${name ? `<b>${escapeHtml(name)}</b>` : ""}${escapeHtml(range)}</span>`;
  }).join(""));
  if (req.crimeStat) row("犯罪等级", `${req.crimeStat.min}–${req.crimeStat.max}${req.crimeStat.includeWhenSharing === true ? " · 共享时同样要求" : ""}`);
  if (req.requiredIntros?.length) row("必需入门任务", renderMissionText(missionTitles(req.requiredIntros).join(" / ")));
  if (req.completedContracts || req.excludedContracts || req.additionalRestrictions?.length) {
    const count = req.completedContracts?.requiredCount;
    row("其他限制", [req.completedContracts && (count != null ? `需完成 ${formatNumber(count)} 项前置` : "有前置要求"), req.excludedContracts && "有完成记录限制",
      req.additionalRestrictions?.length && "有额外接取条件"].filter(Boolean).join(" · "));
  }
  return rows.length ? `<dl class="mission-access">${rows.join("")}</dl>` : "";
}

function missionTitles(missions) {
  return [...new Set(missions.map(missionTitle))];
}

function renderMissionPrerequisites(req) {
  const entries = [];
  const add = (label, missions, note) => {
    const titles = missionTitles(missions || []);
    const heading = `${label}${note ? ` · ${note}` : ""}`;
    if (titles.length < 2) {
      entries.push(`<p>${escapeHtml(heading)}${titles.length ? `：${renderMissionText(titles[0])}` : "，具体任务未注明"}</p>`);
    } else {
      entries.push(`<details class="mission-places"><summary>${escapeHtml(heading)}</summary><ul>${titles.map(title => `<li>${renderMissionText(title)}</li>`).join("")}</ul></details>`);
    }
  };
  const completed = req.completedContracts;
  if (completed) add("前置任务", completed.candidates, completed.requiredCount != null
    ? `需完成 ${formatNumber(completed.requiredCount)} 项` : "要求数量未注明");
  if (req.excludedContracts) add("完成后可能无法接取", req.excludedContracts.candidates,
    req.excludedContracts.candidates?.length ? "" : `${formatNumber(req.excludedContracts.tagCount)} 项记录`);
  if (req.linkedIntros?.length) add("派系入门（非必需）", req.linkedIntros);
  const extraLabels = {reputationLockout: "其他派系声望限制", requiredScenarios: req.scenarioDisabled ? "所需场景未开放" : "活动状态限制", subLocationVariants: "子地点变体限制"};
  if (req.additionalRestrictions?.length) {
    const limits = req.additionalRestrictions.map(key => extraLabels[key] || "其他条件需在游戏内确认");
    entries.push(`<p>${escapeHtml([...new Set(limits)].join("、"))}</p>`);
  }
  return entries.length ? `<h4>前置与限制</h4><div class="mission-limits">${entries.join("")}</div>` : "";
}

function missionLocation(id) {
  const item = state.data.missionRewards?.locations?.[id];
  if (!item) return "地点未解析";
  const internal = /^@|^<= UNINITIALIZED =>$|^[A-Za-z]+_(Stanton|Nyx|Pyro)$/.test(item.name);
  const name = item.nameZh || (internal ? "地点名称未解析" : item.name);
  const system = item.system && preferZh(item.systemZh, item.system);
  return system && name !== system && name !== `${system}星系` ? `${name} · ${system}` : name;
}

function renderMissionPlaces(req) {
  const list = (label, ids) => ids?.length ? `<details class="mission-places"><summary>${escapeHtml(label)} · ${formatNumber(ids.length)} 处</summary><ul>${ids.map(id => `<li>${escapeHtml(missionLocation(id))}</li>`).join("")}</ul></details>` : "";
  const sections = [];
  if (req.acceptLocations?.length > 2) sections.push(list("接取位置条件", req.acceptLocations));
  const regions = req.regions || [];
  const candidates = req.missionLocations || [];
  // Region GUIDs and mission location keys differ. Compare complete, unique source identities.
  const signature = ids => {
    const rows = ids.map(id => state.data.missionRewards?.locations?.[id]);
    if (!rows.every(item => item?.name && item.system && item.type)) return null;
    const keys = rows.map((item, i) => JSON.stringify([item.system, item.type, item.name, missionLocation(ids[i])]));
    return new Set(keys).size === ids.length ? JSON.stringify(keys.sort()) : null;
  };
  const coverage = regions.length === 1 ? regions[0].locations || [] : [];
  const regionKey = candidates.length && candidates.length === coverage.length && signature(coverage);
  const combined = regionKey && regionKey === signature(candidates);
  for (const region of regions) {
    const title = combined ? "区域覆盖及任务候选地点" : "区域覆盖地点";
    if (region.locations?.length) sections.push(list(`${missionRegionName(region)} · ${title}`, region.locations));
  }
  if (!combined && candidates.length) sections.push(list("任务执行候选地点", candidates));
  if (req.unresolvedLocations) sections.push(`<p class="mission-reward-meta">另有 ${formatNumber(req.unresolvedLocations)} 个地点未解析。</p>`);
  return sections.length ? `<h4>地点明细</h4>${sections.join("")}` : "";
}

function renderMissionRequirements(req) {
  if (!req) return '<p class="mission-reward-meta">接取条件未记录；请以游戏内任务为准。</p>';
  const ranks = missionRanks(req);
  const table = rows => `<dl class="mission-facts">${rows.map(([label, value]) =>
    `<div><dt>${escapeHtml(label)}</dt><dd>${renderMissionText(value)}</dd></div>`).join("")}</dl>`;
  const rankDetails = ranks.map(({name, min, max}) => {
    const rows = [];
    const shared = req.canBeShared && min && max && min.includeWhenSharing === max.includeWhenSharing;
    const note = flag => flag === true ? "共享时同样要求" : flag === false ? "不限制共享接收者" : "";
    const levels = sameMissionRank(min, max) ? [[min, "限定等级"]] : [[min, "最低等级"], [max, "最高等级"]];
    for (const [rank, label] of levels) {
      if (!rank) continue;
      const extra = [!missionLabel(rank) && "等级未注明", rank.minReputation != null && `该级起始 ${formatNumber(rank.minReputation)} XP`,
        req.canBeShared && !shared && note(rank.includeWhenSharing)].filter(Boolean);
      if (extra.length) rows.push([label, extra.join(" · ")]);
    }
    const sharing = shared && note(min.includeWhenSharing);
    if (!rows.length && !sharing) return "";
    return `<h4>${name ? `${escapeHtml(name)}声望` : "声望等级"}${sharing ? `<small>${sharing}</small>` : ""}</h4>${rows.length ? table(rows) : ""}`;
  }).join("");
  const retry = [];
  if (typeof req.onceOnly === "boolean") retry.push(["次数限制", req.onceOnly ? "仅一次" : "非一次性任务"]);
  if (req.hasPersonalCooldown === true && req.personalCooldownTime != null) retry.push(["个人冷却", `${formatNumber(req.personalCooldownTime)} 分钟`]);
  const reaccept = value => typeof value === "boolean" ? (value ? "可以重接" : "不能重接") : "";
  const abandoned = [reaccept(req.canReacceptAfterAbandoning), req.abandonedCooldownTime > 0 && `冷却 ${formatNumber(req.abandonedCooldownTime)} 分钟`].filter(Boolean);
  if (abandoned.length) retry.push(["放弃后", abandoned.join(" · ")]);
  if (reaccept(req.canReacceptAfterFailing)) retry.push(["失败后", reaccept(req.canReacceptAfterFailing)]);
  const places = renderMissionPlaces(req);
  const prerequisites = renderMissionPrerequisites(req);
  const sections = [places && "地点", prerequisites && "前置与限制", rankDetails && "声望明细", retry.length && "重接规则"].filter(Boolean);
  return `${renderMissionAccess(req, ranks)}
    ${sections.length ? `<details class="mission-requirements"><summary>${sections.join(" · ")}</summary>
      ${places}
      ${prerequisites}
      ${rankDetails}
      ${retry.length ? `<h4>重接与冷却</h4>${table(retry)}` : ""}
    </details>` : ""}
    ${req.descriptionZh ? `<details class="mission-requirements mission-briefing"><summary>任务介绍</summary><p>${renderMissionText(req.descriptionZh)}</p></details>` : ""}`;
}

function renderMissionPools(rewardPools) {
  return rewardPools.map((pool, index) => {
    const records = [...(state.rewardPools.get(pool.id)?.values() || [])]
      .sort((left, right) => recordName(left).localeCompare(recordName(right), "zh-CN"));
    const chance = formatChance(pool.chance);
    const trigger = { complete: "完成任务", accept: "接取任务", fail: "任务失败", abandon: "放弃任务" }[pool.trigger] || pool.trigger;
    const types = [...new Set(records.map((record) => record.category.id === "ship_component"
      ? recordComponentType(record) : record.category.label))];
    return `<section class="mission-pool">
      <header class="mission-pool-head">
        <div><h4>蓝图奖励池 ${index + 1}</h4><small>${escapeHtml(types.join(" / "))}</small></div>
        <div class="mission-pool-draw"><strong>${records.length ? `${formatNumber(records.length)} 选 1` : "候选蓝图待补齐"}</strong><small>${escapeHtml([trigger, chance ? `池触发概率 ${chance}` : "池触发概率未注明"].filter(Boolean).join(" · "))}</small></div>
      </header>
      <div class="mission-blueprint-list">${records.map((record) => `
        <button type="button" class="mission-blueprint-row" data-mission-blueprint="${escapeHtml(record.id)}" aria-current="${record.id === state.selectedId}" title="查看${escapeHtml(recordName(record))}蓝图">
          <span><strong>${escapeHtml(recordName(record))}</strong>${renderRecordSummary(record)}</span>
          <span class="mission-reward-marker">${record.id === state.selectedId ? "当前蓝图" : "查看蓝图"}<i aria-hidden="true">›</i></span>
        </button>`).join("") || '<p class="mission-empty">暂无已收录的蓝图</p>'}</div>
    </section>`;
  }).join("");
}

async function shareMission(id, dialog) {
  const link = shareUrl({mission: id});
  const fallback = dialog.querySelector("[data-mission-link]");
  const status = dialog.querySelector("[data-mission-status]");
  try {
    await navigator.clipboard.writeText(link);
    if (!dialog.open) return;
    fallback.hidden = true;
    const notice = document.createElement("span");
    notice.textContent = "任务链接已复制";
    notice.addEventListener("animationend", () => notice.remove(), {once: true});
    status.replaceChildren(notice);
  } catch {
    if (!dialog.open) return;
    status.textContent = "";
    fallback.hidden = false;
    const input = fallback.querySelector("input");
    input.value = link;
    input.focus();
    input.select();
  }
}

function openMissionInfo(id, opener) {
  const mission = state.missions.get(id);
  const rewards = state.data.missionRewards?.missions?.[id];
  if (!mission || !rewards) return;
  if (document.querySelector(".mission-dialog")) return;
  const previousOverflow = document.body.style.overflow;
  const req = rewards.requirements || {};
  const pools = (rewards.pools || []).filter(pool => pool.chance !== 0 && state.rewardPools.get(pool.id)?.size !== 0);
  const faction = missionFaction(mission);
  const guild = missionChannel(req)?.terminal;
  const issuer = !guild && missionLabel(req?.issuer);
  const reach = !guild && missionLabel(req?.board?.reach);
  const byline = [issuer && `发布方：${issuer}`, faction && faction !== issuer && `派系：${faction}`, missionSystemLabels(mission),
    reach && `任务范围：${reach}`].filter(Boolean);
  document.body.insertAdjacentHTML("beforeend", `
    <dialog class="mission-dialog mission-detail" aria-labelledby="missionDialogTitle">
      <header class="mission-dialog-head">
        <span class="mission-eyebrow">任务详情 <span data-mission-status role="status"></span></span>
        <h2 id="missionDialogTitle" tabindex="-1" autofocus>${renderMissionText(missionTitle(mission))}</h2>
        <div class="mission-actions">
          <button class="icon-button" type="button" data-share-mission aria-label="复制任务链接"><span class="action-icon icon-share" aria-hidden="true"></span><span class="action-tooltip" role="tooltip">复制任务链接</span></button>
          <button type="button" class="mission-close" data-close-mission aria-label="关闭任务详情">×</button>
        </div>
        <div class="mission-byline">${byline.map(label => `<span>${escapeHtml(label)}</span>`).join("")}
          ${mission.rewardUEC != null ? `<strong>${formatNumber(mission.rewardUEC)} aUEC</strong>` : ""}
        </div>
        ${renderMissionTags(mission, req)}
      </header>
      <div class="mission-dialog-body">
        <label class="share-link-label" data-mission-link hidden>请手动复制任务链接<input class="share-link-input" readonly aria-label="任务链接"></label>
        ${renderMissionRequirements(req)}
        <section class="mission-reward-section">
          <h3>蓝图奖励${req.scenarioDisabled ? " · 配置参考" : ""}</h3>
          ${pools.length ? `<p class="mission-reward-note">${pools.length === 1 ? "触发后从池中获得 1 张蓝图，集齐后不再发放。" : `本任务含 ${formatNumber(pools.length)} 个蓝图奖励池。各池独立按对应条件及触发概率发放 1 张蓝图，已集齐的池不再发放。以下为候选蓝图，并非一次全部获得。`}</p>
          ${renderMissionPools(pools)}
          <p class="mission-reward-meta">池触发概率不等于单张蓝图的掉率。获得的蓝图可能重复，集齐所需次数不确定。</p>`
          : '<p class="mission-reward-note">暂无可发放的蓝图</p>'}
        </section>
        ${rewards.items?.length ? `<section class="mission-reward-section"><h3>物品奖励</h3><p class="mission-reward-note">以下为实物，与蓝图奖励分开计算。</p>${renderMissionItems(rewards.items)}</section>` : '<p class="mission-reward-meta no-items">暂无已记录的物品奖励</p>'}
      </div>
      <footer class="mission-dialog-footer"><span>${escapeHtml(formatDataUpdatedAt(state.data.dataUpdatedAt).replace(/^更新/, "数据更新"))}</span><span>制作：Ayuan</span></footer>
    </dialog>`);
  const dialog = document.querySelector(".mission-dialog");
  document.body.style.overflow = "hidden";
  dialog.addEventListener("close", () => {
    document.body.style.overflow = previousOverflow;
    dialog.remove();
    if (!dialog.dataset.rerouting && new URLSearchParams(window.location.hash.slice(1)).get("mission") === id) {
      window.history.replaceState(null, "", window.location.pathname + window.location.search);
    }
    if (opener?.isConnected) opener.focus({ preventScroll: true });
  }, { once: true });
  dialog.addEventListener("click", (event) => {
    const share = event.target.closest("[data-share-mission]");
    if (share) { shareMission(id, dialog); return; }
    const target = event.target.closest("[data-mission-blueprint]");
    if (target) {
      const record = state.records.find((record) => record.id === target.dataset.missionBlueprint);
      if (!record) return;
      dialog.close();
      if (opener && state.mode === "craft" && state.filtered.some(item => item.id === record.id)) {
        if (record.id !== state.selectedId) selectRecord(record.id, true);
        return;
      }
      window.clearTimeout(searchInputTimer);
      state.query = recordName(record);
      els.searchInput.value = state.query;
      state.favoritesOnly = false;
      if (state.mode === "dismantle") setMode("craft");
      else resetFilters();
      updateFavoriteControl();
      selectRecord(record.id, true);
      return;
    }
    const rect = dialog.getBoundingClientRect();
    const outside = event.target === dialog && (event.clientX < rect.left || event.clientX > rect.right
      || event.clientY < rect.top || event.clientY > rect.bottom);
    if (event.target.closest("[data-close-mission]") || outside) dialog.close();
  });
  dialog.showModal();
}

function missionFaction(mission) {
  return preferZh(mission.factionZh, mission.faction);
}

function recordFlowcld(record) {
  return record.flowcld || {};
}

function recordClass(record) {
  return Object.hasOwn(record.stats || {}, "componentClass") ? record.stats.componentClass : recordFlowcld(record).itemClass;
}

function recordComponentClass(record) {
  const value = recordClass(record);
  return componentClassOrder.find(([id]) => id !== "all" && id === value)?.[1] || "";
}

function recordComponentType(record) {
  return componentTypeOrder.find(([id]) => id === record.type)?.[1] || recordType(record);
}

function recordWeaponType(record) {
  const subtype = recordSubtype(record);
  if (record.category.id !== "ship_weapon") return subtype;
  const tags = new Set(String(record.stats?.tags || "").split(/\s+/));
  const families = [
    [["MassDriver"], /\bMass Driver Cannon(?:\s*\(S\d+\))?$/i, "质量驱动炮"],
    [["ScatterGun"], /\bScattergun(?:\s*\(S\d+\))?$/i, "霰弹炮"],
    [["BallisticGatling", "LaserGatling"], /\bGatling(?:\s*\(S\d+\))?$/i, "加特林"],
    [["LaserRepeater", "BallisticRepeater", "DistortionRepeater"], /\bRepeater(?:\s*\(S\d+\))?$/i, "速射炮"],
    [["LaserCannon", "BallisticCannon", "DistortionCannon", "NeutronCannon", "BANU_TachyonCannon"], /\bCannon(?:\s*\(S\d+\))?$/i, "加农炮"],
  ];
  const family = families.find(([tokens, pattern]) => tokens.some(token => tags.has(token)) || pattern.test(record.name || ""))?.[2];
  if (!family || !["laser", "ballistic", "distortion", "neutron", "tachyon", "plasma", "electron"].includes(record.subtype)) return subtype;
  return family === "质量驱动炮" ? family : `${subtype}${family}`;
}

function recordSpecificationType(record) {
  if (record.category.id === "ship_component") return recordComponentType(record);
  if (record.category.id === "ship_weapon") return recordWeaponType(record);
  if (record.category.id === "armor") {
    if (record.stats?.attachType === "Char_Clothing_Feet") return "鞋履";
    return preferZh(record.stats?.zh?.attachType) || recordType(record);
  }
  if (record.category.id === "personal_weapon") {
    return {sniper: "狙击步枪", shotgun: "霰弹枪"}[record.subtype] || recordSubtype(record) || recordType(record);
  }
  if (record.category.id === "weapon_attachment" && record.type === "ammo") {
    return `${record.subtype && record.subtype !== "unknown" ? recordSubtype(record) : ""}弹药`;
  }
  return recordType(record);
}

function supportsSize(record) {
  return ["ship_component", "ship_weapon"].includes(record.category?.id);
}

function supportsGrade(record) {
  return record.category?.id === "ship_component" && GRADED_COMPONENT_TYPES.has(record.type);
}

function manufacturingSpecifications(record) {
  const classGrade = recordClassGrade(record, true);
  return [
    ["分类", record.category.label],
    ["类型", recordSpecificationType(record)],
    ...(supportsSize(record) ? [["尺寸", sizeLabel(record.stats?.size)]] : []),
    ...(classGrade ? [["等级", classGrade]] : []),
    ["单件制作耗时", formatTime(getFirstTier(record).craftTimeSeconds)],
  ];
}

function recordClassGrade(record, fullClass = false) {
  if (record.category && !supportsGrade(record)) return "";
  const classLabel = fullClass ? recordComponentClass(record) : { Military: "军", Stealth: "隐", Industrial: "工", Civilian: "民", Competition: "竞" }[recordClass(record)] || "";
  const grade = { 1: "A", 2: "B", 3: "C", 4: "D" }[record.stats?.grade] || "";
  return classLabel ? `${classLabel}${grade}` : "";
}

function recordCompactSpecification(record) {
  const size = supportsSize(record) ? record.stats?.size : null;
  const type = record.category?.id === "ship_component" ? recordComponentType(record)
    : record.category?.id === "ship_weapon" ? recordWeaponType(record) : "";
  return [record.category?.label, type, size == null || size === "" ? "" : sizeLabel(size), recordClassGrade(record)].filter(Boolean).join(" · ");
}

function recordSummary(record, manufacturer = false) {
  const type = record.category.id === "ship_component" ? recordComponentType(record)
    : recordWeaponType(record);
  const parts = [record.category.label, type, recordClassGrade(record), supportsSize(record) ? sizeLabel(record.stats?.size) : ""];
  if (manufacturer) parts.push(recordManufacturer(record));
  return parts.filter(Boolean).join(" · ");
}

function renderRecordSummary(record, manufacturer = false) {
  const full = recordSummary(record, manufacturer);
  const description = [full, recordComponentClass(record), supportsGrade(record) && recordComponentClass(record) && record.stats?.grade ? gradeLabel(record.stats.grade) : ""].filter(Boolean).join(" · ");
  return `<small${record.category.id === "ship_weapon" ? ' class="weapon-summary"' : ""} title="${escapeHtml(description)}">${escapeHtml(full)}</small>`;
}

function scenarioDisabled(mission) {
  return state.data?.missionRewards?.missions?.[mission.id]?.requirements?.scenarioDisabled === true;
}

function currentMissions(record) {
  return recordMissions(record).filter(m => !scenarioDisabled(m));
}

function parentMission(mission) {
  return state.data?.missionRewards?.missions?.[mission.id]?.requirements?.parentId;
}

function routeCount(missions) {
  return new Set(missions.map(m => parentMission(m) || m.id || m)).size;
}

function recordMissionTypes(record) {
  const primary = currentMissions(record).filter(m => Object.hasOwn(m, "missionType"));
  if (primary.length || record.sources?.length || state.data?.sourcePolicy?.schemaVersion === 1) {
    return [...new Set(primary.map(m => m.missionType).filter(Boolean))].map(name => ({name, label: missionTypeOrder.find(([id]) => id === name)?.[1] || name}));
  }
  const meta = recordFlowcld(record);
  const names = Array.isArray(meta.rewardMissionTypes) ? meta.rewardMissionTypes : [];
  const namesCn = Array.isArray(meta.rewardMissionTypesCn) ? meta.rewardMissionTypesCn : [];
  return names.map((name, index) => ({
    name,
    label: namesCn[index] || missionTypeOrder.find(([id]) => id === name)?.[1] || name,
  }));
}

function acquisition(record) {
  if (record._filterValues?.source) return record._filterValues.source[0];
  const sources = record.sources || [];
  const missions = recordMissions(record);
  if (missions.some(m => !scenarioDisabled(m))) return "mission";
  if (record.isDefault === true) return "default";
  if (sources.some(source => source.event)) return "limited";
  return sources.length && sources.every(s => s.unreleased || (s.missions?.length && s.missions.every(scenarioDisabled)))
    ? "unavailable" : "unknown";
}

function recordSearchText(record) {
  const materials = getAllMaterials(record).flatMap((item) => [item.name, item.nameZh, materialZhName(item), materialName(item)]);
  const dismantleOutputs = getDismantleOutputs(record).flatMap((item) => [item.name, item.nameZh, materialZhName(item), materialName(item)]);
  const missionTypes = recordMissionTypes(record).flatMap((type) => [type.name, type.label]);
  const sourceFields = (record.sources || []).flatMap((source) => [
    source.event?.name,
    source.poolName,
    source.poolNameZh,
    source.poolSource,
    source.poolSourceZh,
    ...(source.missions || []).flatMap((mission) => [
      mission.title,
      mission.titleZh,
      mission.faction,
      mission.factionZh,
      mission.category,
      mission.categoryZh,
      missionTitle(mission),
      missionSystemLabels(mission),
      ...(mission.systems || []),
    ]),
  ]);
  const fields = [
    record.name,
    SOURCE_LABELS[acquisition(record)],
    recordName(record),
    ...(record.zh?.nameAliases || []),
    record.category.id,
    record.category.label,
    record.type,
    recordType(record),
    recordComponentType(record),
    record.subtype,
    recordSubtype(record),
    recordWeaponType(record),
    record.manufacturer,
    recordManufacturer(record),
    recordGear(record),
    record.stats?.attachType,
    statZh(record, "attachType"),
    record.stats?.attachSubType,
    statZh(record, "attachSubType"),
    supportsSize(record) ? sizeLabel(record.stats?.size) : "",
    supportsGrade(record) && record.stats?.grade ? gradeLabel(record.stats.grade) : "",
    recordComponentClass(record),
    recordClassGrade(record),
    ...materials,
    ...dismantleOutputs,
    ...missionTypes,
    ...sourceFields,
  ];
  return normalizeSearchText(fields.filter(Boolean).join(" "));
}

function prepareRecord(record) {
  return {
    ...record,
    _missionCount: routeCount(currentMissions(record)),
    _searchText: recordSearchText(record),
    _filterValues: Object.fromEntries([
      ...FILTER_KEYS.map((key) => [key, recordFilterValues(record, key, "craft")]),
      ["recoveredMaterial", recordFilterValues(record, "material", "dismantle")],
    ]),
  };
}

function scheduleSearchApply() {
  window.clearTimeout(searchInputTimer);
  searchInputTimer = window.setTimeout(applyFilters, SEARCH_INPUT_DELAY_MS);
}

function relevanceScore(record) {
  let score = 0;
  if (record.category.id === "ship_component") score += 16;
  if (record.category.id === "ship_weapon") score += 14;
  if (record.category.id === "personal_weapon") score += 12;
  if (record.category.id === "weapon_attachment") score += 10;
  score += Math.min(state.mode === "dismantle" ? getDismantleOutputs(record).length : (record._missionCount || 0), 10);
  if (recordName(record).toLowerCase().includes(state.query.toLowerCase())) score += 20;
  return score;
}

function optionTag(value, label, count, activeValue, triggerLabel = label) {
  const suffix = count === undefined ? "" : `（${formatNumber(count)}）`;
  const display = `${label}${suffix}`;
  const selected = value === activeValue;
  const disabled = value !== "all" && !selected && count === 0;
  return `<button type="button" role="option" aria-selected="${selected}"${disabled ? ' disabled aria-disabled="true"' : ""} class="filter-option${selected ? " active" : ""}" data-value="${escapeHtml(value)}" data-trigger-label="${escapeHtml(triggerLabel)}" title="${escapeHtml(display)}">${escapeHtml(display)}</button>`;
}

function selectedOptionLabel(container, value) {
  const option = Array.from(container.querySelectorAll(".filter-option")).find((item) => item.dataset.value === value);
  return option?.dataset.triggerLabel || option?.textContent || "全部";
}

function renderDropdown(container, optionsHtml, activeValue, disabled = false) {
  if (!container.querySelector(".filter-trigger")) container.innerHTML = `
    <button type="button" class="filter-trigger" aria-haspopup="listbox" aria-expanded="false">
      <span>${escapeHtml("全部")}</span>
      <span class="filter-arrow">⌄</span>
    </button>
    <div class="filter-menu" role="listbox"></div>
  `;
  container.querySelector(".filter-menu").innerHTML = optionsHtml;
  container.classList.toggle("disabled", disabled);
  const trigger = container.querySelector(".filter-trigger");
  trigger.disabled = disabled;
  trigger.setAttribute("aria-label", container.dataset.label);
  if (disabled) {
    container.classList.remove("open");
    trigger.setAttribute("aria-expanded", "false");
  }
  setSelectValue(container, activeValue);
}

function closeDropdowns(except = null) {
  document.querySelectorAll(".filter-select.open").forEach((item) => {
    if (item === except) return;
    item.classList.remove("open");
    item.querySelector(".filter-trigger")?.setAttribute("aria-expanded", "false");
  });
}

function positionFilterMenu(select, viewportWidth = window.innerWidth) {
  const menu = select.querySelector(".filter-menu");
  if (!menu || !select.classList.contains("open")) return;
  menu.style.setProperty("--filter-menu-offset", "0px");
  const rect = menu.getBoundingClientRect();
  const offset = Math.max(8 - rect.left, Math.min(0, viewportWidth - 8 - rect.right));
  menu.style.setProperty("--filter-menu-offset", `${offset}px`);
  const trigger = select.querySelector(".filter-trigger");
  if (!trigger?.getBoundingClientRect) return;
  menu.style.removeProperty("top");
  menu.style.removeProperty("max-height");
  const button = trigger.getBoundingClientRect();
  const height = menu.getBoundingClientRect().height;
  const below = Math.max(0, window.innerHeight - button.bottom - 14);
  const above = Math.max(0, button.top - 14);
  const upwards = height > below && above > below;
  const room = upwards ? above : below;
  menu.style.maxHeight = `${Math.min(height, room)}px`;
  if (upwards) menu.style.top = `${-Math.min(height, room) - 6}px`;
}

function setSelectValue(container, value) {
  container.dataset.value = value;
  container.querySelectorAll(".filter-option").forEach((option) => {
    const selected = option.dataset.value === value;
    option.classList.toggle("active", selected);
    option.setAttribute("aria-selected", String(selected));
  });
  const label = selectedOptionLabel(container, value);
  const triggerLabel = container.querySelector(".filter-trigger span");
  if (triggerLabel) triggerLabel.textContent = label;
  const trigger = container.querySelector(".filter-trigger");
  if (trigger) trigger.title = label;
}

function modeRecords() {
  return state.mode === "dismantle" ? state.records.filter(hasDismantleOutputs) : state.records;
}

function getPopularMaterials(records = modeRecords(), mode = state.mode) {
  const labelByName = new Map();
  const counts = new Map();
  for (const record of records) {
    const materials = mode === "dismantle" ? getDismantleOutputs(record) : getAllMaterials(record);
    const seen = new Set();
    for (const material of materials) {
      if (!labelByName.has(material.name)) labelByName.set(material.name, materialZhName(material));
      if (seen.has(material.name)) continue;
      seen.add(material.name);
      counts.set(material.name, (counts.get(material.name) || 0) + 1);
    }
  }
  const ordered = flowcldMaterialOrder
    .filter((name) => counts.has(name))
    .map((name) => [name, labelByName.get(name) || flowcldMaterialLabels[name] || name, counts.get(name)]);
  const remaining = [...counts.entries()]
    .filter(([name]) => !flowcldMaterialOrder.includes(name))
    .sort((a, b) => b[1] - a[1])
    .map(([name, count]) => [name, labelByName.get(name) || flowcldMaterialLabels[name] || name, count]);
  return [...ordered, ...remaining];
}

function recordFilterValues(record, key, mode = state.mode) {
  const cacheKey = key === "material" && mode === "dismantle" ? "recoveredMaterial" : key;
  if (record._filterValues?.[cacheKey]) return record._filterValues[cacheKey];
  const graded = supportsGrade(record);
  let values = [];
  if (key === "category") values = [record.category.id];
  if (key === "componentType" && record.category.id === "ship_component") values = [record.type];
  if (key === "size" && supportsSize(record)) {
    const size = record.stats?.size;
    if (size !== null && size !== undefined && size !== "" && Number.isInteger(Number(size)) && Number(size) >= 0) values = [String(Number(size))];
  }
  if (key === "grade" && graded && gradeOrder.some(([id]) => id === String(record.stats?.grade))) values = [String(record.stats.grade)];
  if (key === "componentClass" && graded) values = [recordClass(record)];
  if (key === "manufacturer") values = [record.manufacturer];
  if (key === "material") values = (mode === "dismantle" ? getDismantleOutputs(record) : getAllMaterials(record)).map((item) => item.name);
  if (key === "missionType") values = recordMissionTypes(record).map((type) => type.name);
  if (key === "source") values = [acquisition(record)];
  return [...new Set(values.filter((value) => value !== null && value !== undefined && value !== "").map(String))];
}

function filterScope(records, filters) {
  return records.filter((record) => (filters.category === "all" || record.category.id === filters.category)
    && (filters.category !== "ship_component" || ["all", "none"].includes(filters.componentType) || record.type === filters.componentType));
}

function filterDomain(records, key, mode) {
  return new Set(records.flatMap((record) => recordFilterValues(record, key, mode)));
}

function normalizeFilterSelection(filters, records) {
  const next = { ...filters };
  if (next.mode !== "craft" || !Object.hasOwn(SOURCE_LABELS, next.source)) next.source = "all";
  if (!filterDomain(records, "category", next.mode).has(next.category)) next.category = "all";
  const components = records.filter((record) => record.category.id === "ship_component");
  if (next.category !== "ship_component" || !components.length) next.componentType = "none";
  else if (!filterDomain(components, "componentType", next.mode).has(next.componentType)) next.componentType = "all";
  const scope = filterScope(records, next);
  for (const key of ["size", "grade", "componentClass", "material", "missionType", "manufacturer"]) {
    if (key === "missionType" && next.mode === "dismantle") { next[key] = "all"; continue; }
    const domain = key === "componentClass" && next.category !== "ship_component" ? new Set() : filterDomain(scope, key, next.mode);
    if (!domain.size) next[key] = "none";
    else if (!domain.has(next[key])) next[key] = "all";
  }
  return next;
}

function recordMatchesFilters(record, filters, except = "") {
  for (const key of FILTER_KEYS) {
    const value = filters[key];
    if (key === except || value === "all" || value === "none") continue;
    if ((key === "missionType" || key === "source") && filters.mode === "dismantle") continue;
    if (!recordFilterValues(record, key, filters.mode).includes(value)) return false;
  }
  if (filters.favoritesOnly && !filters.favorites.has(record.id)) return false;
  const query = normalizeSearchText(filters.query);
  return !query || (record._searchText || recordSearchText(record)).includes(query);
}

function filterCandidates(records, key, filters) {
  if (key === "source") return filters.mode === "craft" ? Object.entries(SOURCE_LABELS) : [];
  const scope = key === "category" ? records : key === "componentType"
    ? records.filter((record) => record.category.id === filters.category) : filterScope(records, filters);
  if (key === "componentType" && filters.category !== "ship_component") return [];
  if (key === "componentClass" && filters.category !== "ship_component") return [];
  if (key === "missionType" && filters.mode === "dismantle") return [];
  const domain = filterDomain(scope, key, filters.mode);
  const orders = { category: categoryOrder, componentType: componentTypeOrder, grade: gradeOrder, componentClass: componentClassOrder, missionType: missionTypeOrder };
  if (orders[key]) return orders[key].filter(([id]) => domain.has(id));
  if (key === "size") return [...domain].sort((a, b) => Number(a) - Number(b)).map((value) => [value, sizeLabel(value)]);
  if (key === "material") return getPopularMaterials(scope, filters.mode).map(([name, label]) => [name, materialDisplayLabel(name, label)]);
  return [...domain].sort((a, b) => a.localeCompare(b, "en")).map((name) => {
    const record = scope.find((item) => item.manufacturer === name);
    const zh = recordManufacturer(record);
    return [name, zh && zh !== name ? `${zh} (${name})` : name, zh || name];
  });
}

function buildFilterModel(records, filters) {
  return Object.fromEntries(FILTER_KEYS.map((key) => {
    const candidates = filterCandidates(records, key, filters);
    if (!candidates.length) return [key, { disabled: true, value: "none", options: [{ value: "none", label: "无" }] }];
    // A facet ignores its own selection. Parent options use the exact state a click would produce.
    const context = records.filter((record) => recordMatchesFilters(record, filters, key));
    const counts = new Map();
    for (const record of context) for (const value of recordFilterValues(record, key, filters.mode)) counts.set(value, (counts.get(value) || 0) + 1);
    const countOption = (value) => {
      if (!["category", "componentType"].includes(key)) return value === "all" ? context.length : counts.get(value) || 0;
      const selection = normalizeFilterSelection({ ...filters, [key]: value }, records);
      return records.filter((record) => recordMatchesFilters(record, selection)).length;
    };
    const options = [["all", "全部"], ...candidates].map(([value, label, triggerLabel = label]) => ({ value, label, triggerLabel, count: countOption(value) }));
    return [key, { disabled: false, value: filters[key], options }];
  }));
}

function initFilters() {
  const records = modeRecords();
  Object.assign(state, normalizeFilterSelection(state, records));
  const model = buildFilterModel(records, state);
  for (const key of FILTER_KEYS) {
    const { options, value, disabled } = model[key];
    const select = els[`${key}Filters`];
    renderDropdown(select, options.map((option) => optionTag(option.value, option.label, option.count, value, option.triggerLabel)).join(""), value, disabled);
    if (select.classList.contains("open")) positionFilterMenu(select);
  }
}

function updateModeUI() {
  const dismantle = state.mode === "dismantle";
  document.documentElement.dataset.queryMode = state.mode;
  els.modeTabs.forEach((button) => {
    const active = button.dataset.mode === state.mode;
    button.classList.toggle("active", active);
    button.setAttribute("aria-selected", String(active));
  });
  els.filterTitle.textContent = dismantle ? "拆解物品" : "制造蓝图";
  els.filterResultLabel.textContent = dismantle ? "可拆解物品" : "相关蓝图";
  els.summaryLabel.textContent = dismantle ? "可拆解物品" : "蓝图索引";
  els.categoryFilterLabel.textContent = dismantle ? "物品类型" : "类型";
  els.materialFilterLabel.textContent = dismantle ? "回收物" : "材料";
  els.resultMetaLabel.textContent = dismantle ? "回收" : "来源";
  els.sourceSort.textContent = dismantle ? "回收种类" : "来源";
  els.missionTypeGroup.hidden = dismantle;
  els.sourceToggle.hidden = dismantle;
  els.searchInput.placeholder = dismantle
    ? "输入可拆解物品、类型、制造商或回收物"
    : "输入蓝图、武器、组件、制造商或材料";
}

function setMode(mode) {
  if (!['craft', 'dismantle'].includes(mode) || mode === state.mode) return;
  state.mode = mode;
  state.category = "all";
  state.componentType = "none";
  state.size = "all";
  state.grade = "all";
  state.componentClass = "none";
  state.manufacturer = "all";
  state.material = "all";
  state.missionType = "all";
  state.source = "all";
  updateModeUI();
  applyFilters();
}

function resetFilters() {
  state.category = "all";
  state.componentType = "none";
  state.size = "all";
  state.grade = "all";
  state.componentClass = "none";
  state.manufacturer = "all";
  state.material = "all";
  state.missionType = "all";
  state.source = "all";
  setSelectValue(els.categoryFilters, state.category);
  setSelectValue(els.componentTypeFilters, state.componentType);
  setSelectValue(els.sizeFilters, state.size);
  setSelectValue(els.gradeFilters, state.grade);
  setSelectValue(els.componentClassFilters, state.componentClass);
  setSelectValue(els.manufacturerFilters, state.manufacturer);
  setSelectValue(els.materialFilters, state.material);
  setSelectValue(els.missionTypeFilters, state.missionType);
  setSelectValue(els.sourceFilters, state.source);
  applyFilters();
}

function bindFilterSelect(select, key) {
  select.addEventListener("click", (event) => {
    if (select.classList.contains("disabled")) return;
    const trigger = event.target.closest(".filter-trigger");
    const option = event.target.closest(".filter-option");
    if (trigger) {
      const willOpen = !select.classList.contains("open");
      closeDropdowns(select);
      select.classList.toggle("open", willOpen);
      trigger.setAttribute("aria-expanded", String(willOpen));
      if (willOpen) {
        positionFilterMenu(select);
        const menu = select.querySelector(".filter-menu");
        const current = menu.querySelector(".filter-option.active");
        menu.scrollTop = current ? current.offsetTop - (menu.clientHeight - current.offsetHeight) / 2 : 0;
      }
      return;
    }
    if (!option || option.disabled) return;
    state[key] = option.dataset.value;
    setSelectValue(select, state[key]);
    closeDropdowns();
    applyFilters();
    select.querySelector(".filter-trigger")?.focus({ preventScroll: true });
  });

  select.addEventListener("keydown", (event) => {
    if (select.classList.contains("disabled")) return;
    const options = [...select.querySelectorAll(".filter-option:not(:disabled)")];
    const currentIndex = options.indexOf(document.activeElement);

    if (event.key === "Escape" || (event.key === "Tab" && select.classList.contains("open"))) {
      closeDropdowns();
      select.querySelector(".filter-trigger")?.focus({ preventScroll: true });
      return;
    }

    if (event.target.closest(".filter-trigger") && (event.key === "ArrowDown" || event.key === "ArrowUp")) {
      event.preventDefault();
      closeDropdowns(select);
      select.classList.add("open");
      select.querySelector(".filter-trigger")?.setAttribute("aria-expanded", "true");
      positionFilterMenu(select);
      const selectedIndex = options.findIndex((option) => option.getAttribute("aria-selected") === "true");
      options[Math.max(0, selectedIndex)]?.focus();
      return;
    }

    if (currentIndex < 0 || !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    const nextIndex = event.key === "Home"
      ? 0
      : event.key === "End"
        ? options.length - 1
        : (currentIndex + (event.key === "ArrowDown" ? 1 : -1) + options.length) % options.length;
    options[nextIndex]?.focus();
  });
}

function bindEvents() {
  document.querySelector("#openPlan")?.addEventListener("click", event => openCraftPlan(event.currentTarget));
  document.querySelector("#shareFilters")?.addEventListener("click", event => shareFilters(event.currentTarget));
  window.addEventListener("hashchange", restoreSharedLocation);
  window.addEventListener("storage", event => {
    if (event.storageArea !== window.localStorage) return;
    for (const key of [PLAN_STORAGE_KEY, FAVORITES_STORAGE_KEY]) {
      if (event.key === key || event.key === null) syncStorage(key);
    }
  });
  els.searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    if (window.innerWidth > 1100) return;
    window.clearTimeout(searchInputTimer);
    applyFilters();
    els.searchInput.blur();
    els.resultList.closest(".results-panel").scrollIntoView({ block: "start" });
  });

  els.searchInput.addEventListener("input", (event) => {
    state.query = event.target.value.trim();
    scheduleSearchApply();
  });

  els.clearSearch.addEventListener("click", () => {
    window.clearTimeout(searchInputTimer);
    els.searchInput.value = "";
    state.query = "";
    applyFilters();
  });

  bindFilterSelect(els.categoryFilters, "category");
  bindFilterSelect(els.componentTypeFilters, "componentType");
  bindFilterSelect(els.sizeFilters, "size");
  bindFilterSelect(els.gradeFilters, "grade");
  bindFilterSelect(els.componentClassFilters, "componentClass");
  bindFilterSelect(els.manufacturerFilters, "manufacturer");
  bindFilterSelect(els.materialFilters, "material");
  bindFilterSelect(els.missionTypeFilters, "missionType");
  bindFilterSelect(els.sourceFilters, "source");

  els.modeTabs.forEach((button) => {
    button.addEventListener("click", () => setMode(button.dataset.mode));
  });

  els.favoritesToggle.addEventListener("click", () => {
    state.favoritesOnly = !state.favoritesOnly;
    updateFavoriteControl();
    applyFilters();
  });

  els.resetFilters.addEventListener("click", resetFilters);

  document.addEventListener("click", (event) => {
    if (mineralSignal && !mineralSignalContains(event.target) && !event.target.closest("[data-signal-trigger]")) closeLocationSignals();
    if (event.target.closest(".filter-select")) return;
    closeDropdowns();
  });
  document.addEventListener("pointerdown", event => {
    if (mineralSignal && !mineralSignalContains(event.target) && !event.target.closest("[data-signal-trigger]")) closeLocationSignals();
  }, true);

  document.addEventListener("keydown", (event) => {
    const mineral = els.detailPanel.querySelector(".mineral-overlay");
    if (mineral && event.key === "Escape") {
      event.preventDefault();
      if (mineralSignal) closeLocationSignals(true);
      else closeMineralInfo();
      return;
    }
    if (mineral && event.key === "Tab") {
      if (mineralSignal?.mode === "keyboard" && document.activeElement === mineralSignal.button && !event.shiftKey) {
        event.preventDefault();
        mineralSignal.panel.querySelector("[data-close-signal]").focus();
        return;
      }
      if (mineralSignal?.mode === "keyboard" && document.activeElement.matches("[data-close-signal]") && event.shiftKey) {
        event.preventDefault();
        closeLocationSignals(true);
        return;
      }
      const controls = [...mineral.querySelectorAll('button, summary, [href], input, select, textarea, [tabindex="0"]')]
        .filter(control => !control.disabled && control.getClientRects().length
          && (!control.closest("details:not([open])") || control.matches("summary")));
      const first = controls[0];
      const last = controls.at(-1);
      if (!controls.includes(document.activeElement) || (!event.shiftKey && document.activeElement === last)
        || (event.shiftKey && document.activeElement === first)) {
        event.preventDefault();
        (event.shiftKey ? last : first)?.focus();
      }
    }
    if (event.key === "Escape") {
      closeDropdowns();
    }
  });

  document.querySelectorAll(".sort").forEach((button) => {
    button.addEventListener("click", () => {
      state.sort = button.dataset.sort;
      document.querySelectorAll(".sort").forEach((item) => {
        const active = item.dataset.sort === state.sort;
        item.classList.toggle("active", active);
        item.setAttribute("aria-pressed", String(active));
      });
      applyFilters();
    });
  });

  els.resultList.addEventListener("click", (event) => {
    const loadMore = event.target.closest("[data-load-more]");
    if (loadMore) {
      const firstNew = state.visibleResults;
      state.visibleResults = Math.min(state.filtered.length, state.visibleResults + RESULT_BATCH_SIZE);
      renderResults();
      if (event.detail === 0) els.resultList.children[firstNew]?.focus();
      return;
    }

    const card = event.target.closest(".result-card");
    if (!card) return;
    selectRecord(card.dataset.id);
  });

  els.detailPanel.addEventListener("pointerdown", event => { mineralPointerType = event.pointerType; });
  els.detailPanel.addEventListener("pointerover", event => {
    if (event.pointerType === "touch") return;
    if (mineralSignal?.panel.contains(event.target)) { clearTimeout(mineralSignalCloseTimer); return; }
    const button = event.target.closest("[data-signal-trigger]");
    if (button) showLocationSignals(button);
  });
  els.detailPanel.addEventListener("pointerout", event => {
    if (mineralSignalDismissedButton?.contains(event.target) && !mineralSignalDismissedButton.contains(event.relatedTarget)) mineralSignalDismissedButton = null;
    if (mineralSignalContains(event.target)) deferCloseLocationSignals(event.relatedTarget);
  });
  els.detailPanel.addEventListener("focusin", event => {
    if (mineralSignalContains(event.target)) clearTimeout(mineralSignalCloseTimer);
  });
  els.detailPanel.addEventListener("toggle", event => {
    if (event.target.matches(".recipe-preview") && event.target.open) fitQualitySummary();
    if (!event.target.open && mineralSignal && event.target.contains(mineralSignal.button)) closeLocationSignals();
    else if (mineralSignal?.pinned && event.target.closest(".mineral-overlay")) updateLocationSignalPosition();
    if (event.target.matches(".source-more") && event.target.open) {
      event.target.closest(".source-item").querySelectorAll("[data-source-variants]").forEach(button => toggleSourceVariants(button, true));
    }
  }, true);
  document.addEventListener("scroll", event => {
    if (mineralSignal && !mineralSignal.panel.contains(event.target)) updateLocationSignalPosition();
  }, true);
  let resultsWidth = window.innerWidth;
  window.addEventListener("resize", () => {
    if (resultsWidth !== window.innerWidth) {
      resultsWidth = window.innerWidth;
      revealSelectedResult();
    }
    updateLocationSignalPosition();
    document.querySelectorAll(".filter-select.open").forEach(select => positionFilterMenu(select));
    fitQualitySummary();
  });
  window.visualViewport?.addEventListener("resize", updateLocationSignalPosition);
  window.visualViewport?.addEventListener("scroll", updateLocationSignalPosition);

  els.detailPanel.addEventListener("click", (event) => {
    if (event.target.closest("[data-return-results]")) {
      revealSelectedResult()?.focus({ preventScroll: true });
      els.resultList.closest(".results-panel").scrollIntoView({ block: "start" });
      return;
    }
    const variants = event.target.closest("[data-source-variants]");
    if (variants) { toggleSourceVariants(variants); return; }
    if (event.target.closest("[data-close-signal]")) { closeLocationSignals(true); return; }
    if (mineralSignal && !mineralSignalContains(event.target)) closeLocationSignals();
    const qualityCapsule = event.target.closest(".quality-number");
    if (qualityCapsule) {
      const bounds = qualityCapsule.getBoundingClientRect();
      if (event.clientX >= bounds.left && event.clientX <= bounds.right && event.clientY >= bounds.top && event.clientY <= bounds.bottom) {
        qualityCapsule.querySelector("[data-quality-number]").focus();
      }
      return;
    }
    const signalButton = event.target.closest("[data-signal-trigger]");
    if (signalButton) {
      const mode = event.detail === 0 ? "keyboard" : mineralPointerType === "touch" ? "touch" : "click";
      if (mineralSignal?.button === signalButton && mineralSignal.pinned) closeLocationSignals();
      else showLocationSignals(signalButton, mode);
      return;
    }
    const mineralSystem = event.target.closest("[data-mineral-system]");
    if (mineralSystem) { filterMineralSystem(mineralSystem); return; }
    const plan = event.target.closest("[data-add-plan]");
    if (plan) { addToPlan(plan.dataset.addPlan, plan); return; }
    const share = event.target.closest("[data-share-blueprint]");
    if (share) { shareBlueprint(share.dataset.shareBlueprint, share); return; }
    const mission = event.target.closest("[data-mission-id]");
    if (mission) {
      openMissionInfo(mission.dataset.missionId, mission);
      return;
    }
    const close = event.target.closest("[data-close-mineral]");
    if (close || event.target.classList.contains("mineral-overlay")) {
      closeMineralInfo();
      return;
    }

    const favoriteButton = event.target.closest("[data-toggle-favorite]");
    if (favoriteButton) {
      toggleFavorite(favoriteButton.dataset.toggleFavorite);
      return;
    }

    const mineral = event.target.closest("[data-mineral]");
    if (!mineral) return;
    openMineralInfo(mineral.dataset.mineral, mineral);
  });

  els.detailPanel.addEventListener("input", (event) => {
    const input = event.target.closest("[data-quality-input], [data-quality-number]");
    if (!input) return;
    const record = state.records.find((item) => item.id === input.dataset.recordId);
    if (!record) return;
    const slotIndex = Number(input.dataset.slotIndex);
    const slot = getFirstTier(record).slots?.[slotIndex];
    if (!slot) return;
    if (input.matches("[data-quality-number]")) input.closest(".quality-number").style.setProperty("--quality-digits", (input.value || input.placeholder).length);
    const quality = Number(input.value);
    if (!input.value.trim()) {
      if (input.validity?.badInput) { input.value = qualitySlotValue(record, slot, slotIndex); return; }
      input.closest(".quality-number")?.setAttribute("data-confirmed", "false");
      return;
    }
    if (!Number.isFinite(quality)) return;
    if (quality < 0 || quality > 1000 || !Number.isInteger(quality)) {
      setSlotQuality(record, slotIndex, quality);
      return;
    }
    if (quality < qualitySlotMinimum(slot)) { input.closest(".quality-number").dataset.confirmed = "false"; return; }
    setSlotQuality(record, slotIndex, quality);
  });
  els.detailPanel.addEventListener("focusin", event => {
    const input = event.target.closest("[data-quality-number]");
    if (!input) return;
    const record = state.records.find(item => item.id === input.dataset.recordId);
    const slotIndex = Number(input.dataset.slotIndex);
    const slot = record && getFirstTier(record).slots?.[slotIndex];
    if (!slot) return;
    input.placeholder = qualitySlotValue(record, slot, slotIndex);
    input.value = "";
    input.closest(".quality-number").dataset.confirmed = "false";
  });
  els.detailPanel.addEventListener("focusout", event => {
    const input = event.target.closest("[data-quality-number]");
    if (!input) return;
    const record = state.records.find(item => item.id === input.dataset.recordId);
    const slotIndex = Number(input.dataset.slotIndex);
    const slot = record && getFirstTier(record).slots?.[slotIndex];
    if (!slot) return;
    if (input.value.trim()) { setSlotQuality(record, slotIndex, Number(input.value)); return; }
    const confirmed = state.qualityConfirmed[qualitySlotKey(record, slotIndex)] === true;
    input.placeholder = qualitySlotValue(record, slot, slotIndex);
    input.value = confirmed ? input.placeholder : "";
    input.closest(".quality-number").dataset.confirmed = String(confirmed);
  });
  els.detailPanel.addEventListener("beforeinput", event => {
    if (event.target.matches("[data-quality-number]") && event.data && !/^\d+$/.test(event.data)) event.preventDefault();
  });
}

function applyFilters() {
  const share = document.querySelector("#shareFilters .action-tooltip");
  if (share) share.textContent = "分享当前筛选";
  const shareStatus = document.querySelector("#filterShareStatus");
  if (shareStatus) shareStatus.textContent = "";
  initFilters();
  state.filtered = modeRecords().filter((record) => recordMatchesFilters(record, state));

  state.filtered.sort((a, b) => {
    if (state.sort === "name") return recordName(a).localeCompare(recordName(b), "zh-CN");
    if (state.sort === "sources") {
      const aCount = state.mode === "dismantle" ? getDismantleOutputs(a).length : a._missionCount;
      const bCount = state.mode === "dismantle" ? getDismantleOutputs(b).length : b._missionCount;
      return bCount - aCount || recordName(a).localeCompare(recordName(b), "zh-CN");
    }
    return relevanceScore(b) - relevanceScore(a) || recordName(a).localeCompare(recordName(b), "zh-CN");
  });

  const previousId = state.selectedId;
  if (!state.filtered.some((record) => record.id === state.selectedId)) {
    state.selectedId = state.filtered[0]?.id || null;
  }
  const selectedIndex = state.filtered.findIndex(record => record.id === state.selectedId);
  state.visibleResults = Math.min(Math.ceil((selectedIndex + 1) / RESULT_BATCH_SIZE) * RESULT_BATCH_SIZE, state.filtered.length);
  if (previousId && window.location?.hash.startsWith("#blueprint=") && window.history?.replaceState) {
    const url = state.selectedId ? blueprintShareUrl(state.selectedId) : window.location.pathname;
    window.history.replaceState(null, "", url);
  }

  renderResults();
  revealSelectedResult();
  renderDetail();
  renderCounts();
}

function activeFilterCount() {
  const values = [state.category, state.size, state.grade, state.manufacturer, state.material];
  if (state.mode === "craft") values.push(state.missionType, state.source);
  if (state.category === "ship_component") values.push(state.componentType, state.componentClass);
  return values.filter((value) => value !== "all" && value !== "none").length + (state.favoritesOnly ? 1 : 0);
}

function renderCounts() {
  const count = state.filtered.length;
  els.resultTitle.textContent = `${formatNumber(count)} 个`;
  els.modalResultCount.textContent = formatNumber(count);
  els.filterCount.textContent = activeFilterCount();
  updateFavoriteControl();
}

function renderResults() {
  if (!state.filtered.length) {
    const emptyFavorites = state.favoritesOnly && state.favorites.size === 0;
    const title = emptyFavorites ? "暂无收藏" : state.mode === "dismantle" ? "暂无可拆解物品" : "暂无蓝图";
    const explanation = emptyFavorites ? "当前收藏为空。"
      : state.query.trim() ? "当前搜索和筛选条件下没有匹配结果。"
      : state.favoritesOnly ? "当前筛选条件下没有匹配的收藏。"
      : "当前筛选条件下没有匹配结果。";
    els.resultList.innerHTML = `
      <div class="empty-state">
        <h3>${title}</h3>
        <p>${explanation}</p>
      </div>
    `;
    return;
  }

  const visibleRecords = state.filtered.slice(0, state.visibleResults);
  const cards = visibleRecords
    .map((record) => {
      const outputCount = getDismantleOutputs(record).length;
      const source = state.mode === "dismantle" ? "dismantle" : acquisition(record);
      const sourceLabel = state.mode === "dismantle"
        ? `${formatNumber(outputCount)} 种回收物`
        : SOURCE_LABELS[source];
      return `
        <button class="result-card ${escapeHtml(record.category.id)}${record.id === state.selectedId ? " active" : ""}" type="button" data-id="${escapeHtml(record.id)}" aria-current="${record.id === state.selectedId ? "true" : "false"}">
          <span class="row-dot"></span>
          <span class="row-main">
            <strong>${escapeHtml(recordName(record))}</strong>
            <small title="${escapeHtml(recordSummary(record, true))}">（${escapeHtml(recordCompactSpecification(record))}）</small>
          </span>
          <span class="source-badge" data-source="${source}">${sourceLabel}</span>
        </button>
      `;
    })
    .join("");

  const loadMore = state.visibleResults < state.filtered.length
    ? `<button class="load-more-results" type="button" data-load-more>继续加载 <strong>${formatNumber(state.visibleResults)}</strong> / ${formatNumber(state.filtered.length)}</button>`
    : "";
  els.resultList.innerHTML = cards + loadMore;
}

function revealSelectedResult() {
  const card = els.resultList.querySelector(".result-card.active");
  if (!card) return;
  const scroller = card.closest(".results-scroll");
  const bounds = scroller.getBoundingClientRect();
  const rect = card.getBoundingClientRect();
  const header = scroller.querySelector(".result-head").offsetHeight;
  if (rect.top < bounds.top + header || rect.bottom > bounds.bottom) {
    scroller.scrollTop += rect.top - bounds.top - header - Math.max(0, (bounds.height - header - rect.height) / 2);
  }
  return card;
}

function selectRecord(id, focusDetail = false) {
  state.selectedId = id;
  const index = state.filtered.findIndex(record => record.id === id);
  if (index >= state.visibleResults) {
    state.visibleResults = Math.min(state.filtered.length, Math.ceil((index + 1) / RESULT_BATCH_SIZE) * RESULT_BATCH_SIZE);
    renderResults();
  }
  if (window.history?.replaceState) window.history.replaceState(null, "", blueprintShareUrl(id));
  els.resultList.querySelectorAll(".result-card").forEach((card) => {
    const active = card.dataset.id === id;
    card.classList.toggle("active", active);
    card.setAttribute("aria-current", String(active));
  });
  revealSelectedResult();
  renderDetail();
  const stacked = window.innerWidth <= 1100;
  if (stacked || focusDetail) {
    const heading = els.detailPanel.querySelector("h2");
    heading?.setAttribute("tabindex", "-1");
    heading?.focus({ preventScroll: true });
  }
  if (stacked) els.detailPanel.scrollIntoView({ block: "start" });
}

const returnToResults = `<button type="button" class="icon-button" data-return-results aria-label="返回结果列表"><span class="action-icon icon-chevron" aria-hidden="true"></span><span class="action-tooltip" role="tooltip">返回结果列表</span></button>`;

function renderDismantleDetail(record) {
  const componentClass = recordComponentClass(record);
  const componentType = record.category.id === "ship_component" ? recordComponentType(record) : recordType(record);
  const outputs = getDismantleOutputs(record);
  const specs = [
    ["物品", record.category.label],
    ["类型", componentType],
    ["子类", recordSubtype(record) || "无"],
    ["类别", componentClass || "无"],
    ["厂商", recordManufacturer(record)],
    ["尺寸", supportsSize(record) ? sizeLabel(record.stats.size) : "无"],
    ["等级", !supportsGrade(record) ? "无" : record.stats.grade ? gradeLabel(record.stats.grade) : "未知"],
  ];

  els.detailPanel.innerHTML = `
    <div class="detail-scroll dismantle-detail">
      <div class="detail-head">
        ${returnToResults}
        <span class="detail-head-labels"><span>拆解详情</span><strong>${formatNumber(outputs.length)} 种回收物</strong></span>
        <span class="detail-head-actions" role="group" aria-label="物品操作">
          <button type="button" class="favorite-detail-button${isFavorite(record) ? " active" : ""}" data-toggle-favorite="${escapeHtml(record.id)}" aria-pressed="${isFavorite(record)}">${isFavorite(record) ? "已收藏" : "收藏物品"}</button>
          <button type="button" class="favorite-detail-button" data-share-blueprint="${escapeHtml(record.id)}">分享</button>
        </span>
      </div>
      <h2>${escapeHtml(recordName(record))}</h2>

      <section class="detail-section">
        <h3>物品信息</h3>
        <div class="dismantle-info-line">
          ${specs.map(([label, value]) => `<span><small>${escapeHtml(label)}</small><strong>${escapeHtml(value)}</strong></span>`).join("")}
        </div>
      </section>

      ${renderDismantle(record, true)}
    </div>
  `;
}

function renderDetail() {
  closeMineralInfo(false);
  const record = state.records.find((item) => item.id === state.selectedId);
  if (!record) {
    els.detailPanel.innerHTML = `
      <div class="detail-scroll">
        <div class="empty-state">
          <h3>${state.mode === "dismantle" ? "选择一个可拆解物品" : "选择一个蓝图"}</h3>
          <p>${state.mode === "dismantle" ? "左侧点击任意物品，查看拆解后的回收材料。" : "左侧点击任意结果，查看制作材料和任务来源。"}</p>
        </div>
      </div>
    `;
    return;
  }

  if (state.mode === "dismantle") {
    renderDismantleDetail(record);
    return;
  }

  const materials = getAllMaterials(record);
  const specs = manufacturingSpecifications(record);
  const source = acquisition(record);
  const preview = source === "unavailable" || source === "unknown";
  const sourceDetails = renderSources(record);
  const warning = recipeWarning(record);
  const qualitySummary = renderQualitySummary(record);

  els.detailPanel.innerHTML = `
    <div class="detail-scroll">
      <div class="detail-head">
        ${returnToResults}
        <span class="detail-head-labels">蓝图详情 · <span data-source="${source}">${source === "unknown" ? "暂无获取途径" : SOURCE_LABELS[source]}</span></span>
        <span class="detail-head-actions" role="group" aria-label="蓝图操作">
          <button type="button" class="favorite-detail-button" data-add-plan="${escapeHtml(record.id)}">加入制作清单</button>
          <button type="button" class="favorite-detail-button${isFavorite(record) ? " active" : ""}" data-toggle-favorite="${escapeHtml(record.id)}" aria-pressed="${isFavorite(record)}">${isFavorite(record) ? "已收藏" : "收藏蓝图"}</button>
          <button type="button" class="favorite-detail-button" data-share-blueprint="${escapeHtml(record.id)}">分享蓝图</button>
        </span>
      </div>
      <h2>${escapeHtml(recordName(record))}</h2>
      <section class="detail-section craft-spec-section">
        <h3>规格</h3>
        <dl class="craft-specs" aria-label="蓝图规格">
          ${specs.map(([label, value]) => `<div><dt>${escapeHtml(label)}</dt><dd>${escapeHtml(value)}</dd></div>`).join("")}
        </dl>
      </section>

      ${renderBaseStats(record)}
      ${warning ? `<p class="recipe-warning">${escapeHtml(warning)}</p>` : ""}
      ${preview ? `<details class="detail-section recipe-preview"><summary>配方参考</summary>` : ""}
      ${qualitySummary}

      <section class="detail-section">
        <h3>制作材料</h3>
        <div class="material-list">
          ${
            materials.length
              ? materials
                  .map(
                    (item) => {
                      const locationInfo = mineralLocationInfo(item.name);
                      const locationLabel = locationInfo?.hasReliableLocations ? "矿点" : "暂无矿点";
                      const quality = item.optionIndex === 0 ? renderMaterialQuality(record, item.slotData, item.slotIndex) : "";
                      return `
                    <div class="material-item${quality ? " has-quality" : ""}">
                      <button class="material-summary material-item-button" type="button" data-mineral="${escapeHtml(item.name)}">
                        <span>
                          <strong>${escapeHtml(materialName(item))}</strong>
                          <small>${escapeHtml(materialSlot(item))} · ${escapeHtml(materialKind(item))}${["resource", "item"].includes(item.kind) ? ` · <span class="material-unit">${item.kind === "resource" ? "SCU" : "件"}</span>` : ""}${item.minQuality > 1 ? ` · <span class="material-min-quality">最低品质 ${formatNumber(item.minQuality)}</span>` : ""}</small>
                        </span>
                      </button>
                      ${quality}
                      <span class="material-side">
                        <button class="material-location-badge" type="button" data-mineral="${escapeHtml(item.name)}">${locationLabel}</button>
                        <strong>x${formatNumber(item.quantity)}</strong>
                      </span>
                    </div>
                  `;
                    },
                  )
                  .join("")
              : `<div class="material-item"><span><strong>暂无材料</strong><small>无</small></span></div>`
          }
        </div>
      </section>

      ${preview ? "</details>" : ""}
      ${sourceDetails ? `<section class="detail-section">
        <h3>${source === "unavailable" ? "未开放任务" : "获取方法"}</h3>
        <div class="source-list">${sourceDetails}</div>
      </section>` : ""}
    </div>
  `;
  fitQualitySummary();
}

function recordMissions(record) {
  const missions = new Map();
  for (const source of record.sources || []) {
    for (const mission of source.missions || []) {
      if (mission.chance === 0 || source.weight === 0) continue;
      const key = mission.id || JSON.stringify([mission.debugName, mission.title, mission.faction, mission.rewardUEC, mission.systems]);
      if (!missions.has(key)) missions.set(key, mission);
    }
  }
  return [...missions.values()];
}

function missionVariantKey(mission) {
  const rewards = mission.id && state.data.missionRewards?.missions?.[mission.id];
  if (!rewards?.requirements || !Array.isArray(rewards.items) || !rewards.pools?.length
    || rewards.requirements.unresolvedLocations || rewards.requirements.additionalRestrictions?.length
    || rewards.pools.some(pool => !pool.id || !pool.trigger || !Number.isFinite(pool.chance))) return null;
  // Compare every recorded field except identity; unknown fields remain part of the comparison.
  const source = Object.fromEntries(Object.entries(mission).filter(([key]) => !["id", "debugName"].includes(key)));
  const ordered = value => Array.isArray(value) ? value.map(ordered)
    : value && typeof value === "object" ? Object.fromEntries(Object.keys(value).sort().map(key => [key, ordered(value[key])])) : value;
  return JSON.stringify(ordered({source, rewards}));
}

function groupSourceMissions(missions) {
  const groups = new Map();
  for (const mission of missions) {
    const key = missionVariantKey(mission) ?? mission;
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(mission);
  }
  return [...groups.values()];
}

function toggleSourceVariants(button, expanded = button.getAttribute("aria-expanded") !== "true") {
  const list = els.detailPanel.querySelector(`#${button.dataset.sourceVariants}`);
  if (!list) return;
  list.hidden = !expanded;
  button.setAttribute("aria-expanded", String(expanded));
  button.setAttribute("aria-label", `${expanded ? "收起" : "展开"}同条件任务（另有 ${list.children.length} 条）`);
  button.title = button.getAttribute("aria-label");
}

function renderSources(record) {
  const all = recordMissions(record);
  const active = all.filter(m => !scenarioDisabled(m));
  const closed = all.filter(scenarioDisabled);
  const children = active.filter(parentMission);
  const missions = [...active.filter(m => !parentMission(m)), ...children, ...closed];
  const notices = [];
  if (record.isDefault === true) notices.push('<div class="source-item"><strong>默认解锁，无需领取任务。</strong></div>');
  const events = (record.sources || []).map(source => source.event).filter(Boolean);
  for (const event of events) {
    notices.push(`<div class="source-item event-reward">
      <strong>${escapeHtml(event.name)}<small>往期限时活动</small></strong>
      <span>活动进度 <b>${formatNumber(event.percent)}%</b> · 累计 <b>${formatNumber(event.points)}</b> 积分</span>
    </div>`);
  }
  const extra = [...new Set(notices)].join("");
  if (!missions.length) return extra;
  const renderMission = (mission) => {
    const reward = mission.rewardUEC != null ? ` · ${formatNumber(mission.rewardUEC)} aUEC` : "";
    const faction = missionFaction(mission) ? ` · ${escapeHtml(missionFaction(mission))}` : "";
    const type = missionTypeLabel(mission);
    const detail = mission.id && state.data.missionRewards?.missions?.[mission.id];
    const channel = detail?.requirements && missionChannel(detail.requirements);
    const hint = scenarioDisabled(mission) ? (acquisition(record) === "unavailable" ? "" : "未开放") : channel?.tone === "board" ? channel.label : "";
    const cue = hint ? ` <span class="source-channel tag-board">· ${hint}</span>`
      : parentMission(mission) ? " · 子任务" : "";
    const systems = missionSystemLabels(mission);
    const systemText = systems ? `<b>${escapeHtml(systems)}</b> · ` : "";
    const trigger = mission.trigger === "accept" ? " · 接取时触发" : "";
    const content = `<strong>${renderMissionText(missionTitle(mission))}</strong> <small>· ${systemText}<span class="source-mission-type">${escapeHtml(type)}</span>${faction}${reward}${cue}${trigger}</small>`;
    return detail ? `<button type="button" class="source-mission-button" data-mission-id="${escapeHtml(mission.id)}" aria-haspopup="dialog" title="查看任务奖励">${content}<span aria-hidden="true">›</span></button>` : `<div class="source-mission-button">${content}</div>`;
  };
  const rows = groupSourceMissions(missions).map((group, index) => {
    const first = renderMission(group[0]);
    if (group.length === 1) return `<li>${first}</li>`;
    const id = `source-variants-${index}`;
    const label = `展开同条件任务（另有 ${group.length - 1} 条）`;
    return `<li><div class="source-variant-head"><button type="button" class="source-variant-toggle" data-source-variants="${id}" aria-controls="${id}" aria-expanded="false" aria-label="${label}" title="${label}"><span class="action-icon icon-chevron" aria-hidden="true"></span></button>${first}</div>
      <ul class="source-missions source-variant-members" id="${id}" hidden>${group.slice(1).map(mission => `<li>${renderMission(mission)}</li>`).join("")}</ul></li>`;
  });
  const previewCount = rows.length - SOURCE_TASK_PREVIEW_LIMIT < SOURCE_TASK_MIN_HIDDEN
    ? rows.length : SOURCE_TASK_PREVIEW_LIMIT;
  const counts = [
    active.length > children.length && `任务 ${formatNumber(active.length - children.length)}`,
    children.length && `子任务 ${formatNumber(children.length)}`,
  ].filter(Boolean);
  return `
    ${extra}
    <div class="source-item">
      ${active.length ? `<strong>任务来源</strong>
        <span class="source-line">${counts.map(label => `<span>${label}</span>`).join("")}</span>` : ""}
      <ul class="source-missions">${rows.slice(0, previewCount).join("")}</ul>
      ${rows.length > previewCount ? `<details class="source-more">
        <summary><span class="source-expand-label">展开全部 ${formatNumber(missions.length)} 条任务</span><span class="source-collapse-label">收起更多任务</span></summary>
        <ul class="source-missions">${rows.slice(previewCount).join("")}</ul>
      </details>` : ""}
    </div>`;
}

async function fetchJson(path) {
  if (typeof DecompressionStream === "function") {
    try {
      const compressedResponse = await fetch(`${path}.gz?v=${DATA_VERSION}`);
      if (compressedResponse.ok && compressedResponse.body) {
        const decompressedStream = compressedResponse.body.pipeThrough(new DecompressionStream("gzip"));
        return JSON.parse(await new Response(decompressedStream).text());
      }
    } catch (error) {
      console.info("压缩数据不可用，改用兼容数据源。", error);
    }
  }

  const response = await fetch(`${path}?v=${DATA_VERSION}`);
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  return response.json();
}

async function boot() {
  try { state.favorites = readStoredList(FAVORITES_STORAGE_KEY); }
  catch { favoritesSaved = false; }
  try { state.craftPlan = readStoredList(PLAN_STORAGE_KEY); }
  catch { state.craftPlan = []; state.planSaved = false; }
  els.resultList.innerHTML = `<div class="loading-state"><div><h3>正在加载蓝图</h3><p>请稍候...</p></div></div>`;
  try {
    const [blueprintData, mineralData] = await Promise.all([
      fetchJson("./data/blueprint-index.json"),
      fetchJson("./data/mineral-locations.json").catch(() => null),
    ]);
    state.data = blueprintData;
    if (!Array.isArray(state.data.records)) throw new Error("blueprint-index.json 缺少 records 数组");
    if (mineralData) {
      state.mineralLocations = mineralData;
      if (mineralData.metadata?.schemaVersion === 2 && mineralData.metadata.sourceVersion !== state.data.version) {
        state.mineralLocations = {materials: {}, metadata: null};
      }
    }
    state.records = state.data.records.map(prepareRecord);
    initMissionRewards();
    els.versionBadge.textContent = state.data.version;
    els.dataUpdatedBadge.textContent = formatDataUpdatedAt(state.data.dataUpdatedAt);
    els.dataStatus.setAttribute(
      "aria-label",
      `${state.data.version}，${formatDataUpdatedAt(state.data.dataUpdatedAt)}，北京时间`,
    );
    updateModeUI();
    bindEvents();
    applyFilters();
    updatePlanCount();
    restoreSharedLocation();
  } catch (error) {
    console.error("蓝图数据加载失败。", error);
    els.resultList.innerHTML = `
      <div class="empty-state">
        <h3>加载失败</h3>
        <p>请检查网络后重试。</p>
        <button class="retry-load" type="button" data-retry-load>重新加载</button>
      </div>
    `;
    els.resultList.querySelector("[data-retry-load]")?.addEventListener("click", boot, { once: true });
  }
}

boot();
