const $ = (id) => document.getElementById(id);
const SAVED_KEY = "teleosint.tabs.v4";
const LISTS_KEY = "teleosint.lists.v2";
const READ_KEY = "teleosint.read.v1";
const PLACE_KEY = "teleosint.place.v1";
const MAX_SAVED = 12;
const MAX_LIMIT = 1000;
const POLL_MS = 800;
const TAKE = 60;
const UI_SAVE_MS = 350;
const TAB_SAVE_MS = 900;

const state = {
  countries: [],
  country: "",
  city: "",
  limit: 300,
  instagram: false,
  niches: [],
  maxItems: MAX_LIMIT,
  tabs: [],
  activeId: null,
  sort: "default",
  hasSearched: false,
  activeItem: null,
  activeCard: null,
  done: new Map(),
  reply: new Map(),
  read: new Set(),
  specialOpen: { done: true, reply: true },
  specialView: null,
  boost: false,
  pending: false,
  ready: false,
  suppressTabClick: false,
};

const CONF = { high: "высокая", medium: "средняя", low: "низкая" };

/* ------------------------------------------------------------ утилиты */
async function fetchJSON(url, opts = {}, timeout = 20000) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), timeout);
  try {
    const res = await fetch(url, { ...opts, signal: ctrl.signal });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const err = new Error(data.error || "Ошибка запроса (" + res.status + ")");
      err.status = res.status;
      throw err;
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

function countryData(code) {
  return state.countries.find((c) => c.code === code) || state.countries[0];
}

function tabById(id) {
  return state.tabs.find((t) => t.id === id) || null;
}

function activeTab() {
  return tabById(state.activeId);
}

function keyOf(it) {
  return it.dedupe_key || it.id || (it.name || "") + "|" + (it.address || "");
}

function norm(s) {
  return (s || "").toLowerCase().replace(/ё/g, "е").replace(/[^0-9a-zа-я]+/g, " ").trim();
}

function knownScore(it) {
  let s = 0;
  if (it.phones && it.phones.length) s += 4;
  if (it.address) s += 2;
  if (it.email) s += 1;
  if (it.schedule) s += 1;
  const soc = it.socials || {};
  if (soc.instagram || soc.telegram || soc.whatsapp || soc.viber || soc.vk) s += 3;
  if (it.site_check && it.site_check.confidence === "high") s += 1;
  return s;
}

function sortItems(items, mode) {
  const arr = items.slice();
  const byName = (a, b) => (a.name || "").localeCompare(b.name || "", "ru", { sensitivity: "base" });
  if (mode === "az") arr.sort(byName);
  else if (mode === "za") arr.sort((a, b) => byName(b, a));
  else if (mode === "known") arr.sort((a, b) => knownScore(b) - knownScore(a) || byName(a, b));
  else if (mode === "unknown") arr.sort((a, b) => knownScore(a) - knownScore(b) || byName(a, b));
  return arr;
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function toast(text) {
  let el = document.getElementById("toast");
  if (!el) {
    el = document.createElement("div");
    el.id = "toast";
    el.className = "toast";
    document.body.appendChild(el);
  }
  el.textContent = text;
  el.classList.add("show");
  clearTimeout(el._timer);
  el._timer = setTimeout(() => el.classList.remove("show"), 3600);
}

/* ------------------------------------------------------------ инициализация */
async function init() {
  let boot = null;
  try {
    boot = await fetchJSON("/api/init");
  } catch (e) {
    toast("Не удалось загрузить страны и города. Обновите страницу.");
  }
  state.countries = (boot && boot.countries) || [];
  state.maxItems = (boot && boot.max_items) || MAX_LIMIT;
  const def = (boot && boot.default) || {};

  // Сначала состояние с сервера (вкладки, списки, метки, форма). Если его
  // нет — подхватываем то, что осталось в localStorage от прошлых версий.
  const restored = await loadServerState();
  let migrated = false;
  if (!restored) {
    loadRead();
    loadLists();
    loadSaved();
    migrated = true;
  } else if (!state.tabs.length && !state.done.size && !state.reply.size && !state.read.size) {
    loadRead();
    loadLists();
    loadSaved();
    migrated = true;
  }

  // Страна и город: сервер > прошлый выбор в браузере > умолчание.
  const valid = (code) => state.countries.some((c) => c.code === code);
  const savedPlace = loadPlace();
  if (!valid(state.country)) {
    if (savedPlace && valid(savedPlace.country)) state.country = savedPlace.country;
    else if (valid(def.country)) state.country = def.country;
    else state.country = (state.countries[0] || {}).code || "RU";
  }
  const c = countryData(state.country) || {};
  const cities = c.cities || [];
  if (!(state.city || "").trim()) {
    if (savedPlace && savedPlace.country === state.country && (savedPlace.city || "").trim()) {
      state.city = savedPlace.city.trim();
    } else if (c.default_city && cities.includes(c.default_city)) {
      state.city = c.default_city;
    } else {
      state.city = cities[0] || "Москва";
    }
  }

  $("countryLabel").textContent = (countryData(state.country) || {}).name || "Россия";
  $("cityLabel").textContent = state.city;
  applyFormState();
  applyBoost();
  renderCountries();
  renderCities("");
  renderTabs();
  renderSpecialTabs();
  renderSortMenu();
  updateListCounts();
  if (state.specialView) renderSpecialView();
  else renderActiveTab();
  updateActionButtons();
  updateEmpty();
  updateSpinner();
  state.ready = true;
  if (migrated) {
    saveUiNow();
    state.tabs.forEach((t) => saveTabNow(t));
  }
  // В турбо-режиме карточки подтягиваются чаще; интервал задаётся
  // заново после каждого прохода, чтобы переключение работало на лету.
  const pollLoop = () => {
    pollAll();
    setTimeout(pollLoop, state.boost ? 300 : POLL_MS);
  };
  setTimeout(pollLoop, POLL_MS);
}

function applyFormState() {
  const limit = Math.max(1, Math.min(state.maxItems || MAX_LIMIT, state.limit || 300));
  state.limit = limit;
  $("limitInput").value = String(limit);
  $("igToggle").classList.toggle("active", !!state.instagram);
  $("igToggle").setAttribute("aria-pressed", state.instagram ? "true" : "false");
  const niches = Array.isArray(state.niches) && state.niches.length ? state.niches : ["site"];
  $("niches").querySelectorAll("li").forEach((li) => {
    li.classList.toggle("active", niches.includes(li.dataset.niche));
  });
}

/* ------------------------------------------------------------ ускорение */
// «Молния» включает турбо-режим: больше параллельных проверок, короткие
// таймауты, автоповтор сбоев и быстрое обновление карточек. Состояние
// хранится на сервере вместе с остальными настройками.
function applyBoost() {
  const btn = $("boostBtn");
  if (!btn) return;
  btn.classList.toggle("on", !!state.boost);
  btn.setAttribute("aria-pressed", state.boost ? "true" : "false");
  btn.title = state.boost
    ? "Ускоренный режим включён: до 10× быстрее, ошибки чинятся автоматически"
    : "Ускоренный режим выключен";
}

$("boostBtn").onclick = () => {
  state.boost = !state.boost;
  applyBoost();
  scheduleUiSave();
  toast(state.boost
    ? "Ускоренный режим включён: поиск до 10× быстрее."
    : "Ускоренный режим выключен.");
};

/* ------------------------------------------------- сохранение на сервере */
// Всё, что наработано (вкладки с карточками, списки, метки, форма), лежит
// в базе рядом с программой, а не в localStorage: так данные переживают
// закрытие программы и не зависят от браузера (Chrome и Edge хранят
// localStorage раздельно).
let uiSaveTimer = null;
const tabSaveTimers = new Map();

function uiSnapshot() {
  return {
    version: 2,
    activeId: state.activeId,
    sort: state.sort,
    country: state.country,
    city: state.city,
    limit: state.limit,
    instagram: state.instagram,
    niches: activeNiches(),
    hasSearched: state.hasSearched,
    boost: !!state.boost,
    specialOpen: { done: true, reply: true },
    specialView: state.specialView,
    tabOrder: state.tabs.map((t) => t.id),
    done: listItems("done").map(compactItem).slice(-4000),
    reply: listItems("reply").map(compactItem).slice(-4000),
    read: Array.from(state.read).slice(-8000),
  };
}

function saveUiNow() {
  clearTimeout(uiSaveTimer);
  uiSaveTimer = null;
  fetchJSON("/api/state", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ui: uiSnapshot() }),
  }, 20000).catch(() => {});
}

function scheduleUiSave() {
  if (!state.ready) return;
  clearTimeout(uiSaveTimer);
  uiSaveTimer = setTimeout(saveUiNow, UI_SAVE_MS);
}

function tabSnapshot(tab) {
  return {
    id: tab.id,
    params: tab.params,
    status: tab.status,
    stage: tab.stage,
    found: tab.found,
    total: tab.total,
    checked: tab.checked,
    saved: !!tab.saved,
    createdAt: tab.createdAt,
    message: tab.message || "",
    items: tab.items.map(compactItem),
  };
}

function saveTabNow(tab) {
  tabSaveTimers.delete(tab.id);
  fetchJSON("/api/tab", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ tab: tabSnapshot(tab) }),
  }, 30000).catch(() => {});
}

function scheduleTabSave(tab) {
  if (!tab || !tab.id) return;
  // Троттлинг, а не дебаунс: при непрерывном поступлении карточек
  // сохранение всё равно происходит раз в TAB_SAVE_MS, а не откладывается
  // до конца поиска.
  if (tabSaveTimers.has(tab.id)) return;
  tabSaveTimers.set(tab.id, setTimeout(() => saveTabNow(tab), TAB_SAVE_MS));
}

function flushSaves() {
  if (!state.ready) return;
  saveUiNow();
  state.tabs.forEach((tab) => {
    if (tabSaveTimers.has(tab.id)) saveTabNow(tab);
  });
}

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "hidden") flushSaves();
});
window.addEventListener("pagehide", flushSaves);

function dropTabSaved(id) {
  const timer = tabSaveTimers.get(id);
  if (timer) clearTimeout(timer);
  tabSaveTimers.delete(id);
  fetch("/api/tab/" + encodeURIComponent(id) + "/delete", { method: "POST" }).catch(() => {});
}

async function loadServerState() {
  let data = null;
  try {
    data = await fetchJSON("/api/state", {}, 15000);
  } catch (e) {
    return false;
  }
  if (!data || typeof data !== "object") return false;
  const ui = data.ui && typeof data.ui === "object" ? data.ui : {};
  const tabs = Array.isArray(data.tabs) ? data.tabs : [];

  ["done", "reply"].forEach((kind) => {
    (Array.isArray(ui[kind]) ? ui[kind] : []).forEach((raw) => {
      if (!raw || !raw.name) return;
      const it = normalizeSavedItem(raw);
      const k = keyOf(it);
      listMap(kind).set(k, it);
      if (k) state.read.add(k);
    });
  });
  (Array.isArray(ui.read) ? ui.read : []).forEach((k) => {
    if (typeof k === "string" && k) state.read.add(k);
  });

  tabs.forEach((raw) => {
    if (!raw || !raw.id) return;
    if (state.tabs.some((t) => t.id === raw.id)) return;
    const items = Array.isArray(raw.items) ? raw.items : [];
    const params = raw.params || {
      country: "BY", city: "Гродно", limit: items.length || 300,
      instagram: false, niches: ["site"], mode: "search",
    };
    const tab = makeTab(params, raw.id);
    tab.items = items.map(normalizeSavedItem);
    tab.keys = new Set(tab.items.map(keyOf));
    tab.jobBase = tab.items.length;
    tab.jobFrom = 0;
    tab.jobFound = 0;
    tab.fetched = tab.items.length;
    tab.rendered = 0;
    tab.found = tab.items.length;
    tab.total = raw.total || tab.items.length;
    tab.checked = raw.checked || tab.items.length;
    tab.saved = !!raw.saved;
    tab.createdAt = raw.createdAt || Date.now();
    tab.stage = "done";
    if (raw.status === "running") {
      tab.status = "stopped";
      tab.message = "Поиск был прерван. Нажмите «Новые», чтобы продолжить этот список.";
    } else {
      tab.status = raw.status || "done";
      tab.message = raw.message || "";
    }
    state.tabs.push(tab);
  });

  if (typeof ui.sort === "string" && ui.sort) state.sort = ui.sort;
  if (Number.isFinite(ui.limit) && ui.limit > 0) state.limit = ui.limit;
  state.instagram = !!ui.instagram;
  state.boost = !!ui.boost;
  if (Array.isArray(ui.niches) && ui.niches.length) state.niches = ui.niches;
  if (typeof ui.country === "string") state.country = ui.country;
  if (typeof ui.city === "string") state.city = ui.city;
  // «Выполненные» и «Отклики» теперь постоянные вкладки: их нельзя закрыть,
  // поэтому состояние «открыто» больше не хранится.
  state.specialOpen = { done: true, reply: true };
  if (ui.specialView === "done" || ui.specialView === "reply") {
    state.specialView = ui.specialView;
  }
  if (ui.activeId && tabById(ui.activeId)) state.activeId = ui.activeId;
  else if (state.tabs.length) state.activeId = state.tabs[state.tabs.length - 1].id;
  state.hasSearched = !!ui.hasSearched || state.tabs.length > 0;
  return true;
}


/* ------------------------------------------------------------ страна */
function loadPlace() {
  try {
    const p = JSON.parse(localStorage.getItem(PLACE_KEY) || "null");
    if (p && typeof p === "object" && typeof p.country === "string") {
      return { country: p.country, city: typeof p.city === "string" ? p.city : "" };
    }
  } catch (e) {
    /* повреждённое хранилище игнорируем */
  }
  return null;
}

function savePlace() {
  if (!state.country || !state.city) return;
  try {
    localStorage.setItem(PLACE_KEY, JSON.stringify({ country: state.country, city: state.city }));
  } catch (e) {
    /* нет места — выбор просто не сохранится */
  }
  scheduleUiSave();
}

function renderCountries() {
  const list = $("countryList");
  list.innerHTML = "";
  state.countries.forEach((c) => {
    const li = document.createElement("li");
    li.textContent = c.name;
    if (c.code === state.country) li.classList.add("active");
    li.onclick = () => pickCountry(c.code);
    list.appendChild(li);
  });
}

function pickCountry(code) {
  if (code === state.country) {
    closeMenus();
    return;
  }
  state.country = code;
  const c = countryData(code);
  const cities = (c && c.cities) || [];
  if (!cities.includes(state.city)) {
    state.city = (c && c.default_city && cities.includes(c.default_city))
      ? c.default_city
      : (cities[0] || "");
  }
  $("countryLabel").textContent = c ? c.name : "";
  $("cityLabel").textContent = state.city;
  savePlace();
  renderCountries();
  renderCities("");
  closeMenus();
}

$("countryBtn").onclick = (e) => {
  e.stopPropagation();
  const m = $("countryMenu");
  const wasHidden = m.classList.contains("hidden");
  closeMenus();
  if (wasHidden) {
    renderCountries();
    m.classList.remove("hidden");
  }
};
$("countryMenu").onclick = (e) => e.stopPropagation();

/* ------------------------------------------------------------ город */
function renderCities(filter) {
  const list = $("cityList");
  list.innerHTML = "";
  const c = countryData(state.country);
  const cities = (c && c.cities) || [];
  const f = (filter || "").trim().toLowerCase().replace(/ё/g, "е");
  const found = cities.filter((x) => x.toLowerCase().replace(/ё/g, "е").includes(f));
  found.forEach((name) => {
    const li = document.createElement("li");
    li.textContent = name;
    if (name === state.city) li.classList.add("active");
    li.onclick = () => pickCity(name);
    list.appendChild(li);
  });
  if (!found.length && f) {
    const li = document.createElement("li");
    li.className = "custom";
    li.textContent = "Искать «" + filter.trim() + "»";
    li.onclick = () => pickCity(filter.trim());
    list.appendChild(li);
  }
}

function pickCity(name) {
  state.city = name;
  $("cityLabel").textContent = name;
  savePlace();
  renderCities("");
  closeMenus();
}

$("cityBtn").onclick = (e) => {
  e.stopPropagation();
  const m = $("cityMenu");
  const wasHidden = m.classList.contains("hidden");
  closeMenus();
  if (wasHidden) {
    $("citySearch").value = "";
    renderCities("");
    m.classList.remove("hidden");
    $("citySearch").focus();
    const a = $("cityList").querySelector(".active");
    if (a) a.scrollIntoView({ block: "center" });
  }
};
$("citySearch").oninput = (e) => renderCities(e.target.value);
$("citySearch").onkeydown = (e) => {
  if (e.key === "Enter") {
    const first = $("cityList").querySelector("li");
    if (first) first.click();
  }
};
$("cityMenu").onclick = (e) => e.stopPropagation();

function closeMenus() {
  ["countryMenu", "cityMenu", "sortMenu", "limitMenu"].forEach((id) => {
    const el = $(id);
    if (el) el.classList.add("hidden");
  });
  $("countryBtn").classList.remove("open");
  $("cityBtn").classList.remove("open");
  $("limitBtn").classList.remove("open");
}
document.addEventListener("click", closeMenus);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") {
    closeMenus();
    closePanel();
  }
});

/* ------------------------------------------------------------ фильтры */
$("igToggle").onclick = () => {
  state.instagram = !state.instagram;
  $("igToggle").classList.toggle("active", state.instagram);
  $("igToggle").setAttribute("aria-pressed", state.instagram ? "true" : "false");
  scheduleUiSave();
};

$("niches").querySelectorAll("li").forEach((li) => {
  li.onclick = () => {
    const active = $("niches").querySelectorAll("li.active");
    if (li.classList.contains("active") && active.length <= 1) return;
    li.classList.toggle("active");
    scheduleUiSave();
  };
});

/* ------------------------------------------------------------ лимит */
function readLimit() {
  const raw = ($("limitInput").value || "").replace(/\D/g, "");
  let n = parseInt(raw, 10);
  if (!Number.isFinite(n) || n < 1) n = 300;
  return Math.max(1, Math.min(MAX_LIMIT, n));
}

function commitLimit() {
  const n = readLimit();
  state.limit = n;
  $("limitInput").value = String(n);
  renderLimitMenu();
  scheduleUiSave();
}

$("limitInput").oninput = (e) => {
  e.target.value = e.target.value.replace(/\D/g, "").slice(0, 4);
};
$("limitInput").onchange = commitLimit;
$("limitInput").onblur = commitLimit;
$("limitInput").onkeydown = (e) => {
  if (e.key === "Enter") {
    commitLimit();
    e.target.blur();
  }
};

$("limitBtn").onclick = (e) => {
  e.stopPropagation();
  const m = $("limitMenu");
  const wasHidden = m.classList.contains("hidden");
  closeMenus();
  if (wasHidden) {
    renderLimitMenu();
    m.classList.remove("hidden");
    $("limitBtn").classList.add("open");
  }
};
$("limitMenu").onclick = (e) => e.stopPropagation();

function renderLimitMenu() {
  const n = readLimit();
  $("limitMenu").querySelectorAll("button").forEach((b) => {
    b.classList.toggle("active", Number(b.dataset.limit) === n);
  });
}

$("limitMenu").querySelectorAll("button").forEach((b) => {
  b.onclick = () => {
    $("limitInput").value = b.dataset.limit;
    commitLimit();
    closeMenus();
  };
});

/* ------------------------------------------------------------ ниши */
function activeNiches() {
  const out = Array.from($("niches").querySelectorAll("li.active")).map((li) => li.dataset.niche);
  return out.length ? out : ["site"];
}

/* ------------------------------------------------------------ поиск */
$("searchBtn").onclick = () => startSearch("search");
$("repeatBtn").onclick = () => startSearch("repeat");
$("newBtn").onclick = () => startSearch("new");
$("freshBtn").onclick = () => startSearch("unseen");

function anyRunning() {
  return state.pending || state.tabs.some((t) => t.status === "running");
}

function collectKeys() {
  const keys = new Set();
  state.tabs.forEach((tab) => {
    tab.items.forEach((it) => {
      if (it.id) keys.add(it.id);
      if (it.dedupe_key) keys.add(it.dedupe_key);
    });
  });
  return keys;
}

function collectExclude(mode) {
  const keys = new Set();
  [state.done, state.reply].forEach((map) => {
    map.forEach((it, k) => {
      keys.add(k);
      if (it.id) keys.add(it.id);
    });
  });
  // «Новые» и «Искать без просмотра» не должны повторять то, что уже
  // есть в открытых вкладках. Режим «без просмотра» дополнительно
  // исключает всё, что пользователь когда-либо открывал.
  if (mode === "new" || mode === "unseen") collectKeys().forEach((k) => keys.add(k));
  if (mode === "unseen") {
    state.read.forEach((k) => { if (k) keys.add(k); });
  }
  return Array.from(keys).slice(0, 8000);
}

function makeTab(params, id) {
  return {
    id: id || "tab_" + Date.now().toString(36) + Math.random().toString(36).slice(2, 7),
    params: { ...params },
    items: [],
    keys: new Set(),
    fetched: 0,
    jobBase: 0,
    jobFrom: 0,
    jobFound: 0,
    rendered: 0,
    status: "running",
    stage: "queued",
    total: 0,
    checked: 0,
    found: 0,
    rejected_site: 0,
    message: "",
    error: "",
    jobId: "",
    saved: false,
    polling: false,
    createdAt: Date.now(),
  };
}

function compactItem(it) {
  return {
    id: it.id,
    name: it.name,
    city: it.city || "",
    category: it.category,
    description: it.description,
    address: it.address,
    phones: it.phones || [],
    schedule: it.schedule || "",
    email: it.email || "",
    socials: it.socials || {},
    lat: it.lat,
    lon: it.lon,
    osm_logo: it.osm_logo || "",
    site_check: it.site_check || null,
    social_check: it.social_check || null,
    logo_check: it.logo_check || null,
    dedupe_key: it.dedupe_key || keyOf(it),
  };
}

function normalizeSavedItem(it) {
  return {
    ...it,
    phones: Array.isArray(it.phones) ? it.phones : [],
    socials: it.socials || {},
    dedupe_key: it.dedupe_key || keyOf(it),
  };
}

async function startSearch(mode) {
  if (anyRunning()) {
    toast("Дождитесь окончания текущего поиска.");
    return;
  }
  const city = (state.city || "").trim();
  if (!city) {
    toast("Сначала выберите город.");
    return;
  }
  commitLimit();
  closeMenus();
  closePanel();
  state.specialView = null;

  // «Новые» не открывают ещё одну вкладку, если текущая собрала меньше
  // выбранного количества: продолжаем этот же список с того места, где
  // остановились, и дописываем карточки в конец.
  let tab = activeTab();
  const cont = mode === "new" && tab && tab.status !== "running"
    && tab.items.length > 0
    && tab.items.length < (state.limit || 0)
    && tab.params.city === city
    && tab.params.country === state.country;

  const params = cont
    ? { ...tab.params, limit: state.limit, instagram: state.instagram, niches: activeNiches() }
    : {
        country: state.country,
        city,
        limit: state.limit,
        instagram: state.instagram,
        niches: activeNiches(),
        mode,
      };
  const exclude = collectExclude(mode);
  if (cont) {
    tab.params = params;
    tab.status = "running";
    tab.stage = "queued";
    tab.error = "";
    tab.message = "";
    tab.pollFails = 0;
    tab.finished = false;
    tab.jobBase = tab.items.length;
    tab.jobFrom = 0;
    tab.jobFound = 0;
    tab.fetched = tab.items.length;
    tab.found = tab.items.length;
  } else {
    tab = makeTab(params);
    tab.jobBase = 0;
    tab.jobFrom = 0;
    state.tabs.push(tab);
  }
  state.activeId = tab.id;
  state.hasSearched = true;
  state.pending = true;
  renderTabs();
  renderSpecialTabs();
  renderActiveTab();
  updateActionButtons();
  updateEmpty();
  updateSpinner();
  scheduleUiSave();

  // Серверу передаём только остаток до выбранного количества: уже
  // найденные карточки остаются в этой же вкладке.
  const remaining = Math.max(1, (state.limit || 1) - tab.jobBase);
  // «Повторный» и «Новые» проверяют заведения заново, «Без просмотра» —
  // просто ищет новые и пользуется кэшем, чтобы стартовать быстрее.
  const force = mode === "repeat" || mode === "new";
  const body = JSON.stringify({
    ...params,
    limit: remaining,
    force,
    exclude,
    boost: !!state.boost,
  });

  try {
    let data = null;
    let lastErr = null;
    // В турбо-режиме сами чиним временные сбои: повторяем запуск, если
    // сервер не ответил. 409 (уже идёт поиск) не повторяем.
    const tries = state.boost ? 3 : 1;
    for (let i = 0; i < tries; i += 1) {
      try {
        data = await fetchJSON("/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body,
        }, 30000);
        break;
      } catch (e) {
        lastErr = e;
        if (e.status === 409) break;
        if (i + 1 < tries) await sleep(320 * (i + 1));
      }
    }
    if (!data) throw lastErr || new Error("Не удалось запустить поиск");
    tab.jobId = data.job_id;
    pollTab(tab);
  } catch (e) {
    tab.status = "error";
    tab.error = e.message || "Не удалось запустить поиск";
    updateTabLabel(tab);
    toast(tab.error);
  } finally {
    state.pending = false;
    updateActionButtons();
    updateEmpty();
    updateSpinner();
    scheduleTabSave(tab);
  }
}

function pollAll() {
  state.tabs.forEach((tab) => {
    if (tab.status === "running" && tab.jobId) pollTab(tab);
  });
}

async function pollTab(tab) {
  if (!tab || !tab.jobId || tab.polling) return;
  if (tab.status !== "running" && tab.jobFrom >= (tab.jobFound || 0)) return;
  tab.polling = true;
  let items = [];
  let again = false;
  try {
    const data = await fetchJSON(
      "/api/job/" + encodeURIComponent(tab.jobId) +
      "?from=" + (tab.jobFrom || 0) + "&limit=" + TAKE
    );
    items = data.items || [];
    tab.pollFails = 0;
    const jobNext = typeof data.next === "number" ? data.next : (tab.jobFrom || 0) + items.length;
    tab.jobFrom = jobNext;
    tab.jobFound = data.found || 0;
    tab.fetched = (tab.jobBase || 0) + jobNext;
    tab.found = (tab.jobBase || 0) + tab.jobFound;
    tab.total = data.total || 0;
    tab.checked = data.checked || 0;
    tab.rejected_site = data.rejected_site || 0;
    tab.stage = data.stage || tab.stage;
    tab.message = data.message || "";
    tab.error = data.error || "";
    tab.status = data.status || tab.status;
    appendItems(tab, items);
    // При продолжении списка задание ищет только остаток, поэтому его
    // сообщение «найдено N из M» относится к остатку. Показываем общий итог.
    if (tab.jobBase > 0 && data.status === "done") {
      const target = tab.params.limit || 0;
      if (tab.items.length < target) {
        tab.message = tab.jobFound
          ? "Найдено " + tab.items.length + " из " + target + ". В городе больше нет подходящих заведений."
          : "Новых заведений больше нет. В списке " + tab.items.length + " из " + target + ".";
      } else if (tab.jobFound) {
        tab.message = "Список дополнен: " + tab.items.length + " из " + target + ".";
      }
    }
    updateTabLabel(tab);
    if (tab.saved && data.done) persistSaved();
    if (tab.status === "running" && (jobNext < tab.jobFound || items.length >= TAKE)) {
      again = true;
    } else if (jobNext < tab.jobFound) {
      again = true;
    }
  } catch (e) {
    tab.pollFails = (tab.pollFails || 0) + 1;
    // Одиночный сетевой сбой (обрыв соединения, таймаут) не должен
    // превращать уже найденные карточки в ошибку. Пробуем ещё пару раз.
    if (tab.pollFails < (state.boost ? 8 : 4)) {
      tab.error = "";
      again = true;
    } else {
      tab.status = "error";
      tab.error = e.message || "Сервер не ответил";
      updateTabLabel(tab);
      toast(tab.error);
    }
  } finally {
    tab.polling = false;
    scheduleTabSave(tab);
  }
  if (tab.id === state.activeId) {
    updateEmpty();
    updateSpinner();
  }
  updateActionButtons();
  if (again) setTimeout(() => pollTab(tab), state.boost ? 60 : 140);
}

/* ------------------------------------------------------------ карточки */
function appendItems(tab, items) {
  let added = 0;
  items.forEach((it) => {
    const k = keyOf(it);
    if (tab.keys.has(k)) return;
    tab.keys.add(k);
    tab.items.push(it);
    added += 1;
  });
  if (!added) return;
  updateTabLabel(tab);
  scheduleTabSave(tab);
  if (state.specialView || tab.id !== state.activeId) return;
  if (state.sort !== "default") {
    renderActiveTab();
    return;
  }
  tab.view = tab.items;
  const start = tab.rendered;
  if (start >= tab.items.length) return;
  const frag = document.createDocumentFragment();
  for (let i = start; i < tab.items.length; i += 1) {
    frag.appendChild(makeCard(tab.items[i], true));
  }
  $("grid").appendChild(frag);
  tab.rendered = tab.items.length;
  $("empty").classList.add("hidden");
}

function paintTab(tab) {
  const view = tab.view || tab.items;
  $("grid").innerHTML = "";
  tab.rendered = 0;
  const step = () => {
    if (state.specialView || tab.id !== state.activeId) return;
    if (tab.rendered >= view.length) {
      updateEmpty();
      return;
    }
    const end = Math.min(view.length, tab.rendered + 80);
    const frag = document.createDocumentFragment();
    for (let i = tab.rendered; i < end; i += 1) {
      frag.appendChild(makeCard(view[i], true));
    }
    $("grid").appendChild(frag);
    tab.rendered = end;
    if (tab.rendered < view.length) requestAnimationFrame(step);
    else updateEmpty();
  };
  if (view.length) {
    $("empty").classList.add("hidden");
    step();
  } else {
    updateEmpty();
  }
}

function renderActiveTab() {
  const tab = activeTab();
  if (!tab) {
    $("grid").innerHTML = "";
    updateEmpty();
    return;
  }
  tab.view = state.sort === "default" ? tab.items : sortItems(tab.items, state.sort);
  paintTab(tab);
}

function makeMarkButton(kind, it) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "act act-" + kind;
  btn.dataset.kind = kind;
  const map = kind === "done" ? state.done : state.reply;
  if (map.has(keyOf(it))) btn.classList.add("on");
  btn.setAttribute("aria-pressed", map.has(keyOf(it)) ? "true" : "false");
  btn.title = kind === "done" ? "Выполнено" : "Отклик";
  btn.setAttribute("aria-label", btn.title);
  if (kind === "done") {
    btn.innerHTML = '<svg viewBox="0 0 20 20" aria-hidden="true"><path d="M8.3 15L3.9 10.6l1.9-1.9 2.5 2.5 6.1-6.2 1.9 1.9z" fill="currentColor"/></svg>';
  } else {
    btn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M2.8 12s3.6-6.1 9.2-6.1S21.2 12 21.2 12s-3.6 6.1-9.2 6.1S2.8 12 2.8 12z" fill="none" stroke="currentColor" stroke-width="1.8"/><circle cx="12" cy="12" r="2.6" fill="currentColor"/></svg>';
  }
  btn.onclick = (e) => {
    e.stopPropagation();
    toggleList(kind, it, btn.closest(".card"));
  };
  return btn;
}

function makeCard(it, animate) {
  const card = document.createElement("article");
  const ck = keyOf(it);
  card.className = "card" + (animate ? " enter" : "") + (state.read.has(ck) ? " read" : "");
  card.dataset.key = ck;
  card.tabIndex = 0;

  const top = document.createElement("div");
  top.className = "c-top";
  const name = document.createElement("div");
  name.className = "c-name";
  name.textContent = it.name || "Без названия";
  const actions = document.createElement("div");
  actions.className = "c-actions";
  const read = document.createElement("span");
  read.className = "c-read";
  read.title = "Прочитано";
  read.innerHTML =
    '<svg viewBox="0 0 28 18" aria-hidden="true">' +
    '<path d="M1 10.4l4 4L14 5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
    '<path d="M11.4 10.4l4 4L24.4 5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/>' +
    '</svg>';
  actions.append(read, makeMarkButton("done", it), makeMarkButton("reply", it));
  top.append(name, actions);

  const desc = document.createElement("div");
  desc.className = "c-desc";
  desc.textContent = it.description || it.category || "";

  const addr = document.createElement("div");
  addr.className = "c-addr";
  addr.textContent = it.address || "";

  const badges = document.createElement("div");
  badges.className = "c-badges";
  if (it.socials && it.socials.instagram) {
    const ig = document.createElement("span");
    ig.className = "badge";
    ig.textContent = "IG";
    ig.title = "Есть Instagram";
    badges.appendChild(ig);
  }
  const sc = it.site_check;
  if (sc) {
    const b = document.createElement("span");
    b.className = "badge" + (sc.status === "no_site" && sc.confidence === "low" ? " warn" : "");
    b.textContent = sc.status === "has_site"
      ? "сайт есть"
      : "без сайта · " + (CONF[sc.confidence] || "средняя");
    b.title = (sc.checked || []).join(" · ");
    badges.appendChild(b);
  }
  const soc = it.social_check;
  if (soc) {
    const b = document.createElement("span");
    b.className = "badge" + (soc.has_social ? "" : " warn");
    b.textContent = soc.has_social
      ? "соцсети есть"
      : "нет соцсетей · " + (CONF[soc.confidence] || "средняя");
    b.title = (soc.evidence || []).join(" · ");
    badges.appendChild(b);
  }
  const lg = it.logo_check;
  if (lg) {
    const b = document.createElement("span");
    b.className = "badge" + (lg.has_logo ? "" : " warn");
    b.textContent = lg.has_logo
      ? "логотип есть"
      : "нет логотипа · " + (CONF[lg.confidence] || "средняя");
    b.title = (lg.evidence || []).join(" · ");
    badges.appendChild(b);
  }

  const phone = document.createElement("div");
  phone.className = "c-phone" + (it.phones && it.phones.length ? "" : " none");
  phone.textContent = (it.phones && it.phones[0]) || "Телефон не указан";

  card.append(top, desc);
  if (addr.textContent) card.appendChild(addr);
  if (badges.children.length) card.appendChild(badges);
  card.appendChild(phone);

  card.onclick = () => openPanel(it, card);
  card.onkeydown = (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      openPanel(it, card);
    }
  };
  return card;
}

/* ------------------------------------------------------------ списки */
function listMap(kind) {
  return kind === "done" ? state.done : state.reply;
}

function listItems(kind) {
  return Array.from(listMap(kind).values());
}

function persistLists() {
  const payload = {
    done: listItems("done").map(compactItem).slice(-4000),
    reply: listItems("reply").map(compactItem).slice(-4000),
  };
  try {
    localStorage.setItem(LISTS_KEY, JSON.stringify(payload));
  } catch (e) {
    /* localStorage может быть переполнен — главное хранилище на сервере */
  }
  scheduleUiSave();
}

function loadLists() {
  let data = null;
  try {
    data = JSON.parse(localStorage.getItem(LISTS_KEY) || "null");
  } catch (e) {
    data = null;
  }
  if (!data || typeof data !== "object") return;
  ["done", "reply"].forEach((kind) => {
    const arr = Array.isArray(data[kind]) ? data[kind] : [];
    arr.forEach((raw) => {
      if (!raw || !raw.name) return;
      const it = normalizeSavedItem(raw);
      const k = keyOf(it);
      listMap(kind).set(k, it);
      // Всё, что лежит в списках, уже прочитано — даже если запись
      // появилась до появления меток «прочитано».
      if (k) state.read.add(k);
    });
  });
  persistRead();
}

function updateListCounts() {
  const wrap = $("specialTabs");
  if (!wrap) return;
  [["done", state.done.size], ["reply", state.reply.size]].forEach(([kind, total]) => {
    const tab = wrap.querySelector('.special-tab[data-kind="' + kind + '"]');
    if (!tab) return;
    const count = tab.querySelector(".count");
    if (count) count.textContent = String(total);
    tab.classList.toggle("active", state.specialView === kind);
  });
}

/* ------------------------------------------------------------ прочитано */
let readTimer = null;

function loadRead() {
  try {
    const arr = JSON.parse(localStorage.getItem(READ_KEY) || "[]");
    if (Array.isArray(arr)) {
      arr.forEach((k) => { if (typeof k === "string" && k) state.read.add(k); });
    }
  } catch (e) {
    /* повреждённое хранилище просто игнорируем */
  }
}

function persistRead() {
  clearTimeout(readTimer);
  readTimer = setTimeout(() => {
    try {
      localStorage.setItem(READ_KEY, JSON.stringify(Array.from(state.read).slice(-8000)));
    } catch (e) {
      /* нет места — метки останутся на сервере */
    }
  }, 400);
  scheduleUiSave();
}

function markRead(it) {
  if (!it) return;
  const k = keyOf(it);
  if (!k || state.read.has(k)) return;
  state.read.add(k);
  persistRead();
  document.querySelectorAll("#grid .card").forEach((c) => {
    if (c.dataset.key === k) c.classList.add("read");
  });
}

function updatePanelMarks() {
  const it = state.activeItem;
  const k = it ? keyOf(it) : "";
  $("markDone").classList.toggle("on", !!k && state.done.has(k));
  $("markReply").classList.toggle("on", !!k && state.reply.has(k));
  $("markDone").setAttribute("aria-pressed", k && state.done.has(k) ? "true" : "false");
  $("markReply").setAttribute("aria-pressed", k && state.reply.has(k) ? "true" : "false");
}

function toggleList(kind, it, card) {
  const map = listMap(kind);
  const k = keyOf(it);
  if (map.has(k)) map.delete(k);
  else map.set(k, compactItem(it));
  if (map.has(k)) markRead(it);
  persistLists();
  updateListCounts();

  const on = map.has(k);
  if (card) {
    const btn = card.querySelector(".act-" + kind);
    if (btn) {
      btn.classList.toggle("on", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    }
  }
  if (state.activeItem && keyOf(state.activeItem) === k) updatePanelMarks();

  if (state.specialView === kind) {
    closePanel();
    renderSpecialView();
  }
}

function renderSpecialTabs() {
  const wrap = $("specialTabs");
  wrap.classList.remove("hidden");
  wrap.innerHTML = "";
  [["done", "Выполненные"], ["reply", "Отклики"]].forEach(([kind, label]) => {
    const el = document.createElement("button");
    el.type = "button";
    el.className = "special-tab" + (state.specialView === kind ? " active" : "");
    el.dataset.kind = kind;
    el.setAttribute("aria-pressed", state.specialView === kind ? "true" : "false");
    el.onclick = () => {
      // Повторное нажатие возвращает к обычной вкладке. Сами вкладки
      // «Выполненные» и «Отклики» при этом никуда не исчезают.
      if (state.specialView === kind) {
        state.specialView = null;
        closePanel();
        scheduleUiSave();
        renderTabs();
        renderSpecialTabs();
        renderActiveTab();
        updateActionButtons();
        updateEmpty();
        updateSpinner();
        return;
      }
      openSpecial(kind);
    };
    const text = document.createElement("span");
    text.textContent = label;
    const count = document.createElement("span");
    count.className = "count";
    count.textContent = String(listMap(kind).size);
    el.append(text, count);
    wrap.appendChild(el);
  });
  updateListCounts();
}

function openSpecial(kind) {
  state.specialView = kind;
  closePanel();
  scheduleUiSave();
  renderTabs();
  renderSpecialTabs();
  updateListCounts();
  renderSpecialView();
  updateActionButtons();
  updateEmpty();
  updateSpinner();
}

function renderSpecialView() {
  const kind = state.specialView;
  if (!kind) {
    renderActiveTab();
    return;
  }
  const mode = state.sort === "default" ? "az" : state.sort;
  const items = sortItems(listItems(kind), mode);
  $("grid").innerHTML = "";
  const step = (i) => {
    if (state.specialView !== kind) return;
    if (i >= items.length) {
      updateEmpty();
      return;
    }
    const end = Math.min(items.length, i + 80);
    const frag = document.createDocumentFragment();
    for (let j = i; j < end; j += 1) frag.appendChild(makeCard(items[j], true));
    $("grid").appendChild(frag);
    if (end < items.length) requestAnimationFrame(() => step(end));
    else updateEmpty();
  };
  if (items.length) {
    $("empty").classList.add("hidden");
    step(0);
  } else {
    updateEmpty();
  }
}

/* ------------------------------------------------------------ вкладки */
function renderTabs() {
  const wrap = $("tabs");
  wrap.innerHTML = "";
  if (!state.tabs.length) {
    const s = document.createElement("span");
    s.className = "tabs-empty";
    s.textContent = "Вкладок пока нет";
    wrap.appendChild(s);
    return;
  }
  state.tabs.forEach((tab) => {
    const el = document.createElement("div");
    el.className = "tab" +
      (tab.id === state.activeId && !state.specialView ? " active" : "") +
      (tab.saved ? " saved" : "");
    el.dataset.id = tab.id;
    el.title = tab.params.city + " · " + tab.items.length + " карточек" + (tab.saved ? " · сохранена" : "");
    el.onclick = () => {
      if (state.suppressTabClick) {
        state.suppressTabClick = false;
        return;
      }
      setActive(tab.id);
    };
    el.addEventListener("pointerdown", (e) => beginTabDrag(e, tab, el));

    const label = document.createElement("span");
    label.className = "tab-label";
    label.textContent = String(tab.items.length);

    const x = document.createElement("button");
    x.type = "button";
    x.className = "tab-x";
    x.setAttribute("aria-label", "Закрыть вкладку");
    x.innerHTML = '<svg viewBox="0 0 10 10"><path d="M1 1l8 8M9 1L1 9" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
    x.onclick = (e) => {
      e.stopPropagation();
      closeTab(tab.id);
    };

    el.append(label, x);
    wrap.appendChild(el);
  });
}

/* ---------------------------------------------------- перетаскивание вкладок */
// Вкладку можно взять мышью и двигать по горизонтали: она чуть
// увеличивается, а остальные раздвигаются, освобождая место. При отпускании
// вкладка встаёт на место той, над которой её отпустили.
let tabDrag = null;

function beginTabDrag(e, tab, el) {
  if (tabDrag) return;
  if (e.pointerType === "mouse" && e.button !== 0) return;
  if (e.target.closest(".tab-x")) return;
  const rect = el.getBoundingClientRect();
  tabDrag = {
    tab,
    el,
    pointerId: e.pointerId,
    startX: e.clientX,
    startY: e.clientY,
    rect,
    started: false,
    ph: null,
  };
  try {
    el.setPointerCapture(e.pointerId);
  } catch (err) {
    /* старые браузеры — обойдёмся без захвата */
  }
  el.addEventListener("pointermove", onTabDragMove);
  el.addEventListener("pointerup", onTabDragEnd);
  el.addEventListener("pointercancel", onTabDragEnd);
}

function startTabDragVisual(d) {
  d.started = true;
  const { el, rect } = d;
  const ph = document.createElement("div");
  ph.className = "tab-placeholder";
  ph.style.width = rect.width + "px";
  ph.style.height = rect.height + "px";
  el.parentNode.insertBefore(ph, el.nextSibling);
  el.classList.add("dragging");
  el.style.position = "fixed";
  el.style.left = rect.left + "px";
  el.style.top = rect.top + "px";
  el.style.width = rect.width + "px";
  el.style.height = rect.height + "px";
  el.style.margin = "0";
  d.ph = ph;
}

function onTabDragMove(e) {
  const d = tabDrag;
  if (!d || e.pointerId !== d.pointerId) return;
  const dx = e.clientX - d.startX;
  const dy = e.clientY - d.startY;
  if (!d.started) {
    if (Math.abs(dx) < 5 || Math.abs(dx) < Math.abs(dy)) return;
    startTabDragVisual(d);
  }
  if (e.cancelable) e.preventDefault();
  const el = d.el;
  el.style.transform = "translateX(" + dx + "px) scale(1.06)";

  const center = d.rect.left + d.rect.width / 2 + dx;
  const wrap = $("tabs");
  const ph = d.ph;
  if (!ph) return;
  const others = Array.from(wrap.querySelectorAll(".tab:not(.dragging)"));
  let before = null;
  for (const t of others) {
    const r = t.getBoundingClientRect();
    if (center < r.left + r.width / 2) {
      before = t;
      break;
    }
  }
  const currentNext = ph.nextElementSibling;
  let need = false;
  if (before) {
    if (before !== currentNext) need = true;
  } else if (currentNext) {
    need = true;
  }
  if (!need) return;

  const nodes = Array.from(wrap.querySelectorAll(".tab"));
  const beforeRects = new Map(nodes.map((n) => [n, n.getBoundingClientRect()]));
  if (before) wrap.insertBefore(ph, before);
  else wrap.appendChild(ph);
  nodes.forEach((n) => {
    if (n.classList.contains("dragging")) return;
    const b = beforeRects.get(n);
    if (!b) return;
    const a = n.getBoundingClientRect();
    const shift = b.left - a.left;
    if (Math.abs(shift) < 0.5) return;
    if (typeof n.animate !== "function") return;
    n.animate(
      [{ transform: "translateX(" + shift + "px)" }, { transform: "translateX(0)" }],
      { duration: 170, easing: "cubic-bezier(.2,.8,.2,1)" }
    );
  });
}

function onTabDragEnd(e) {
  const d = tabDrag;
  if (!d || (e.pointerId !== undefined && e.pointerId !== d.pointerId)) return;
  const { el, ph, tab, started } = d;
  el.removeEventListener("pointermove", onTabDragMove);
  el.removeEventListener("pointerup", onTabDragEnd);
  el.removeEventListener("pointercancel", onTabDragEnd);
  try {
    el.releasePointerCapture(d.pointerId);
  } catch (err) {
    /* ignore */
  }
  tabDrag = null;
  if (!started) return;

  // Клик после перетаскивания не должен открывать вкладку.
  state.suppressTabClick = true;
  setTimeout(() => { state.suppressTabClick = false; }, 350);

  const wrap = $("tabs");
  const ids = [];
  Array.from(wrap.children).forEach((node) => {
    if (node === ph) ids.push(tab.id);
    else if (node !== el && node.classList.contains("tab")) ids.push(node.dataset.id);
  });
  const byId = new Map(state.tabs.map((t) => [t.id, t]));
  const ordered = ids.map((id) => byId.get(id)).filter(Boolean);
  state.tabs.forEach((t) => {
    if (!ordered.includes(t)) ordered.push(t);
  });
  state.tabs = ordered;

  el.classList.remove("dragging");
  el.style.cssText = "";
  if (ph && ph.parentNode) ph.parentNode.removeChild(ph);
  renderTabs();
  scheduleUiSave();
}

function updateTabLabel(tab) {
  const el = $("tabs").querySelector('.tab[data-id="' + tab.id + '"]');
  if (!el) return;
  const label = el.querySelector(".tab-label");
  if (label) label.textContent = String(tab.items.length);
  el.title = tab.params.city + " · " + tab.items.length + " карточек" + (tab.saved ? " · сохранена" : "");
  el.classList.toggle("saved", tab.saved);
}

function setActive(id) {
  if (state.activeId === id && !state.specialView) return;
  closePanel();
  state.activeId = id;
  state.specialView = null;
  scheduleUiSave();
  renderTabs();
  renderSpecialTabs();
  updateListCounts();
  renderActiveTab();
  updateActionButtons();
  updateEmpty();
  updateSpinner();
  const tab = activeTab();
  if (tab && tab.status === "running" && tab.jobId) pollTab(tab);
}

function closeTab(id) {
  const idx = state.tabs.findIndex((t) => t.id === id);
  if (idx < 0) return;
  const tab = state.tabs[idx];
  if (tab.status === "running" && tab.jobId) {
    fetch("/api/job/" + encodeURIComponent(tab.jobId) + "/cancel", { method: "POST" }).catch(() => {});
  }
  if (tab.saved) {
    tab.saved = false;
    persistSaved();
  }
  dropTabSaved(id);
  state.tabs.splice(idx, 1);
  if (state.activeId === id) {
    const next = state.tabs[idx] || state.tabs[idx - 1] || null;
    state.activeId = next ? next.id : null;
  }
  scheduleUiSave();
  closePanel();
  renderTabs();
  renderSpecialTabs();
  updateListCounts();
  if (state.specialView) renderSpecialView();
  else renderActiveTab();
  updateActionButtons();
  updateEmpty();
  updateSpinner();
}

function updateActionButtons() {
  const running = anyRunning();
  const tab = activeTab();
  $("repeatBtn").disabled = running || !state.hasSearched;
  $("newBtn").disabled = running || !state.hasSearched;
  $("freshBtn").disabled = running;
  $("searchBtn").disabled = running;
  $("sortBtn").disabled = !tab || !!state.specialView;
  $("saveTabBtn").disabled = !tab || !tab.items.length || !!state.specialView;
}

/* ------------------------------------------------------------ сохранение */
$("saveTabBtn").onclick = () => {
  const tab = activeTab();
  if (!tab || !tab.items.length) return;
  tab.saved = true;
  persistSaved();
  updateTabLabel(tab);
  scheduleTabSave(tab);
  scheduleUiSave();
  const btn = $("saveTabBtn");
  const old = btn.textContent;
  btn.textContent = "Сохранено";
  setTimeout(() => { btn.textContent = old; }, 1200);
};

function persistSaved() {
  const saved = state.tabs
    .filter((t) => t.saved)
    .map((t) => ({
      id: t.id,
      params: t.params,
      savedAt: Date.now(),
      items: t.items.map(compactItem),
    }));
  if (!saved.length) {
    try { localStorage.removeItem(SAVED_KEY); } catch (e) { /* ignore */ }
    return;
  }
  while (saved.length > MAX_SAVED) saved.shift();
  while (true) {
    try {
      localStorage.setItem(SAVED_KEY, JSON.stringify(saved));
      return;
    } catch (e) {
      if (saved.length <= 1) {
        toast("Не хватило места в localStorage. Закройте старые сохранённые вкладки.");
        return;
      }
      saved.shift();
      toast("Хранилище переполнено — сохранены только последние вкладки.");
    }
  }
}

function loadSaved() {
  let arr = [];
  try {
    arr = JSON.parse(localStorage.getItem(SAVED_KEY) || "[]");
  } catch (e) {
    return;
  }
  if (!Array.isArray(arr) || !arr.length) return;
  arr.slice(-MAX_SAVED).forEach((s, idx) => {
    if (!s || !Array.isArray(s.items)) return;
    const params = s.params || {
      country: "BY",
      city: "Гродно",
      limit: s.items.length,
      instagram: false,
      niches: ["site"],
      mode: "search",
    };
    const tab = makeTab(params, s.id || "saved_" + idx + "_" + Date.now().toString(36));
    tab.items = s.items.map(normalizeSavedItem);
    tab.keys = new Set(tab.items.map(keyOf));
    tab.fetched = tab.items.length;
    tab.rendered = 0;
    tab.status = "done";
    tab.stage = "done";
    tab.saved = true;
    tab.found = tab.items.length;
    tab.total = tab.items.length;
    tab.checked = tab.items.length;
    state.tabs.push(tab);
  });
  if (state.tabs.length) {
    state.activeId = state.tabs[state.tabs.length - 1].id;
    state.hasSearched = true;
  }
}

/* ------------------------------------------------------------ сортировка */
$("sortBtn").onclick = (e) => {
  e.stopPropagation();
  const m = $("sortMenu");
  const wasHidden = m.classList.contains("hidden");
  closeMenus();
  if (wasHidden) {
    renderSortMenu();
    m.classList.remove("hidden");
  }
};
$("sortMenu").onclick = (e) => e.stopPropagation();

function renderSortMenu() {
  $("sortMenu").querySelectorAll("button").forEach((b) => {
    b.classList.toggle("active", b.dataset.sort === state.sort);
  });
}

  $("sortMenu").querySelectorAll("button").forEach((b) => {
  b.onclick = () => {
    state.sort = b.dataset.sort;
    closeMenus();
    renderSortMenu();
    scheduleUiSave();
    if (state.specialView) renderSpecialView();
    else renderActiveTab();
  };
});

/* ------------------------------------------------------------ пустое состояние */
function showEmpty(title, text) {
  const el = $("empty");
  el.innerHTML = "";
  const t = document.createElement("div");
  t.className = "empty-title";
  t.textContent = title;
  const p = document.createElement("div");
  p.className = "empty-note";
  p.textContent = text;
  el.append(t, p);
  el.classList.remove("hidden");
}

function updateEmpty() {
  const gridHasCards = $("grid").children.length > 0;
  if (state.specialView) {
    if (gridHasCards) {
      $("empty").classList.add("hidden");
    } else if (state.specialView === "done") {
      showEmpty("Выполненных пока нет", "Нажмите галочку на карточке — заведение попадёт сюда.");
    } else {
      showEmpty("Откликов пока нет", "Нажмите глазик на карточке — заведение попадёт сюда.");
    }
    return;
  }
  const tab = activeTab();
  if (!tab) {
    showEmpty("Выберите страну и город", "Нажмите «Искать» — здесь появятся заведения без сайта.");
    return;
  }
  if (gridHasCards) {
    $("empty").classList.add("hidden");
    return;
  }
  if (tab.status === "running") {
    $("empty").classList.add("hidden");
    return;
  }
  if (tab.status === "error") {
    showEmpty("Не удалось загрузить данные", tab.error || "Повторите поиск.");
    return;
  }
  if (tab.status === "cancelled") {
    showEmpty("Поиск остановлен", tab.message || "Закройте вкладку или начните новый поиск.");
    return;
  }
  showEmpty(
    "Ничего не найдено",
    tab.message || "Попробуйте другой город, измените количество или включите фильтр Instagram."
  );
}

function updateSpinner() {
  const tab = activeTab();
  const running = !!tab && tab.status === "running" && !state.specialView;
  $("spinner").classList.toggle("hidden", !running);
}

/* ------------------------------------------------------------ ссылки */
const digits = (s) => (s || "").replace(/\D/g, "");

function tgLink(it) {
  const s = it.socials || {};
  const v = s.telegram;
  if (v) {
    if (/^https?:/i.test(v)) return v;
    if (/^\+?[\d\s()-]{9,}$/.test(v)) return "https://t.me/+" + digits(v);
    return "https://t.me/" + v.replace(/^@/, "");
  }
  return it.phones && it.phones[0] ? "https://t.me/+" + digits(it.phones[0]) : "";
}

function waLink(it) {
  const s = it.socials || {};
  const v = s.whatsapp;
  if (v && /^https?:/i.test(v)) return v;
  const num = v ? digits(v) : digits(it.phones && it.phones[0]);
  return num ? "https://wa.me/" + num : "";
}

function vbLink(it) {
  const s = it.socials || {};
  const v = s.viber;
  if (v && /^(https?|viber):/i.test(v)) return v;
  const num = v ? digits(v) : digits(it.phones && it.phones[0]);
  return num ? "viber://chat?number=%2B" + num : "";
}

function igLink(it) {
  const v = (it.socials || {}).instagram;
  if (!v) return "";
  if (/^https?:/i.test(v)) return v;
  return "https://instagram.com/" + v.replace(/^@/, "").replace(/\/$/, "");
}

function mapLink(it) {
  if (it.lat != null && it.lon != null) {
    return "https://www.google.com/maps/search/?api=1&query=" + it.lat + "," + it.lon;
  }
  const q = [it.name, it.address || state.city].join(", ");
  return "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(q);
}

function setBtn(el, href) {
  if (href) {
    el.href = href;
    el.classList.remove("off");
  } else {
    el.removeAttribute("href");
    el.classList.add("off");
  }
}

/* ------------------------------------------------------------ правая панель */
function openPanel(it, card) {
  if (state.activeCard) state.activeCard.classList.remove("active");
  state.activeCard = card;
  state.activeItem = it;
  if (card) card.classList.add("active");
  markRead(it);

  $("pName").textContent = it.name || "Без названия";
  $("pSchedule").textContent = it.schedule || "Не указан";
  $("pDesc").textContent = it.description || "Не указано";
  $("pAddr").textContent = it.address || "Не указан";
  $("pPhone").textContent = it.phones && it.phones.length ? it.phones.join("\n") : "Не указан";
  $("pEmailBlock").classList.toggle("hidden", !it.email);
  $("pEmail").textContent = it.email || "";

  const sc = it.site_check;
  const badge = $("pSiteBadge");
  const conf = $("pSiteConf");
  const sources = $("pSiteSources");
  if (sc && sc.status === "no_site") {
    badge.className = "badge" + (sc.confidence === "low" ? " warn" : "");
    badge.textContent = "Сайт не найден";
    conf.textContent = "уверенность: " + (CONF[sc.confidence] || "средняя");
    sources.textContent = (sc.checked || []).join(" · ") || "Проверено несколько источников.";
  } else if (sc && sc.status === "has_site") {
    badge.className = "badge warn";
    badge.textContent = "Сайт найден";
    conf.textContent = "";
    sources.textContent = (sc.evidence || []).join(" · ");
  } else {
    badge.className = "badge warn";
    badge.textContent = "Не проверено";
    conf.textContent = "";
    sources.textContent = "Запустите новый поиск, чтобы проверить сайт.";
  }

  const soc = it.social_check;
  if (soc) {
    $("pSocial").textContent = soc.has_social
      ? "Найдены: " + ((soc.evidence || []).join(" · ") || "да")
      : "Не найдены · уверенность: " + (CONF[soc.confidence] || "средняя");
  } else {
    const s = it.socials || {};
    const names = { instagram: "Instagram", telegram: "Telegram", vk: "VK", facebook: "Facebook", whatsapp: "WhatsApp", viber: "Viber" };
    const parts = Object.keys(names).filter((k) => s[k]).map((k) => names[k]);
    $("pSocial").textContent = parts.length ? parts.join(" · ") : "Не указаны";
  }

  const lg = it.logo_check;
  if (lg) {
    $("pLogo").textContent = lg.has_logo
      ? "Есть · " + ((lg.evidence || [])[0] || "найден")
      : "Нет · уверенность: " + (CONF[lg.confidence] || "средняя");
  } else {
    $("pLogo").textContent = it.osm_logo ? "Есть (OSM)" : "Не проверено";
  }

  const q = encodeURIComponent([it.name, it.address || state.city, "сайт"].filter(Boolean).join(" "));
  $("aCheckGoogle").href = "https://www.google.com/search?q=" + q;
  $("aCheckYandex").href = "https://yandex.ru/search/?text=" + q;

  setBtn($("aTg"), tgLink(it));
  setBtn($("aWa"), waLink(it));
  setBtn($("aVb"), vbLink(it));
  setBtn($("aIg"), igLink(it));
  setBtn($("aMap"), mapLink(it));
  setBtn($("aCall"), it.phones && it.phones[0] ? "tel:" + it.phones[0] : "");

  updatePanelMarks();
  $("panel").classList.add("open");
}

function closePanel() {
  $("panel").classList.remove("open");
  if (state.activeCard) state.activeCard.classList.remove("active");
  state.activeCard = null;
  state.activeItem = null;
  updatePanelMarks();
}

$("closeBtn").onclick = closePanel;
$("markDone").onclick = () => {
  if (state.activeItem) toggleList("done", state.activeItem, state.activeCard);
};
$("markReply").onclick = () => {
  if (state.activeItem) toggleList("reply", state.activeItem, state.activeCard);
};

init();
