"use strict";

// Вкладка «Маршруты»: самоприменение правок, состояние серверов, поиск и
// сворачивание групп, экспорт/импорт. Подключается после app.js и пользуется
// его общими именами (state, api, say, el, reload).
//
// Чистая логика (поиск, правила сворачивания, таймер) не трогает страницу:
// её проверяют тесты на node (tests/routes_logic.js).

const ROUTES_APPLY_DELAY = 4000;      // сколько ждать после последней правки
const ROUTES_COLLAPSE_LIMIT = 10;     // больше доменов - группа свёрнута по умолчанию
const ROUTES_POLL = 30000;
const ROUTES_MAX_IMPORT = 2000000;    // байт; больше этого файл групп быть не может

// ---- чистая логика ----

// Какие запросы меняют настройки, попадающие в config.json. После них
// имеет смысл спросить сервер, появилось ли неприменённое.
function routesIsEditPath(path) {
  return /^\/api\/(profiles\/(add|delete|relink|update)|domains\/|groups\/|services\/|sub\/(add|attach|remove|update)|routes\/import)/
    .test(path);
}

function routesPlural(n, one, few, many) {
  const a = Math.abs(n) % 100, b = a % 10;
  if (a > 10 && a < 20) return many;
  if (b > 1 && b < 5) return few;
  if (b === 1) return one;
  return many;
}

// Поиск по доменам и названиям групп. Название группы совпало - показываем
// её целиком; иначе только домены, в которых есть строка запроса.
function routesFilter(groups, query) {
  const q = (query || "").trim().toLowerCase();
  const out = [];
  let found = 0, total = 0;
  (groups || []).forEach(function (g) {
    total += g.domains.length;
    if (!q) { out.push({ group: g, domains: g.domains, byName: false }); found += g.domains.length; return; }
    if ((g.name || "").toLowerCase().indexOf(q) !== -1) {
      out.push({ group: g, domains: g.domains, byName: true });
      found += g.domains.length;
      return;
    }
    const hit = g.domains.filter(function (d) { return d.toLowerCase().indexOf(q) !== -1; });
    if (hit.length) { out.push({ group: g, domains: hit, byName: false }); found += hit.length; }
  });
  return { groups: out, found: found, total: total, searching: !!q };
}

function routesCounterText(res) {
  const d = routesPlural(res.found, "домен", "домена", "доменов");
  const g = routesPlural(res.groups.length, "группе", "группах", "группах");
  if (!res.searching) return "Всего " + res.total + " " + routesPlural(res.total, "домен", "домена", "доменов") +
    " в " + res.groups.length + " " + routesPlural(res.groups.length, "группе", "группах", "группах");
  if (!res.found) return "Ничего не найдено";
  return "Найдено " + res.found + " " + d + " в " + res.groups.length + " " + g;
}

// Свёрнута ли группа. Выбор человека главнее умолчания; при поиске
// группы с совпадениями открыты всегда, иначе найденное не видно.
function routesIsCollapsed(group, override, searching) {
  if (searching) return false;
  if (override === true || override === false) return override;
  return group.domains.length > ROUTES_COLLAPSE_LIMIT;
}

// Текст о серверах профиля. info - запись из /api/routes/status.
function routesServerSummary(info) {
  if (!info || !info.total) return null;
  const dead = info.servers.filter(function (s) { return s.alive === false; });
  let text;
  if (info.current) {
    text = "Сейчас идёт через «" + info.current.name + "», " + info.current.delay + " мс";
  } else if (dead.length === info.total) {
    text = "Ни один сервер не отвечает";
  } else {
    text = "Серверы ещё проверяются";
  }
  return { text: text, dead: dead.map(function (s) { return s.name; }), bad: !info.current && dead.length > 0,
           deadCount: dead.length, total: info.total };
}

// Таймер самоприменения: каждая правка отодвигает срабатывание. timers -
// подменяемый setTimeout/clearTimeout/now, чтобы проверять без ожидания.
function makeApplyTimer(delay, fire, timers) {
  // Обёртки обязательны: браузерный setTimeout нельзя вызвать как метод чужого
  // объекта (Illegal invocation).
  const t = timers || {
    set: function (fn, ms) { return setTimeout(fn, ms); },
    clear: function (id) { clearTimeout(id); },
    now: function () { return Date.now(); },
  };
  let handle = null, deadline = 0;
  return {
    touch: function (minimumDelay = 0) {
      const wait = Math.max(delay, minimumDelay);
      if (handle !== null) t.clear(handle);
      deadline = t.now() + wait;
      handle = t.set(function () { handle = null; fire(); }, wait);
    },
    cancel: function () {
      if (handle !== null) t.clear(handle);
      handle = null;
    },
    active: function () { return handle !== null; },
    remaining: function () { return handle === null ? 0 : Math.max(0, deadline - t.now()); },
  };
}

// Обёртка для обработчиков: ошибка api() не пропадает, а показывается.
// Раньше rename/delete и прочие вызовы без try/catch молча падали в консоль.
function guarded(fn) {
  return async function () {
    try {
      return await fn.apply(this, arguments);
    } catch (e) {
      say((e && e.message) || String(e), true);
      return undefined;
    }
  };
}

// Имя файла экспорта: буквы любого языка, цифры, «_-.»; остальное - в «_».
function routesFileName(profile) {
  const safe = (profile.name || profile.id).replace(/[^\p{L}\p{N}_.-]+/gu, "_").slice(0, 40) || "profile";
  return "zapretpp-groups-" + safe + ".json";
}

// Проверка файла групп на клиенте: сервер всё равно проверит заново,
// здесь отсекаем явный мусор до отправки.
function routesParseImport(text) {
  if (text.length > ROUTES_MAX_IMPORT) throw new Error("Файл слишком большой для списка групп");
  let doc;
  try { doc = JSON.parse(text); } catch (e) { throw new Error("Это не JSON-файл"); }
  if (!doc || doc.format !== "zapretpp-groups") throw new Error("Это не файл групп Zapret++");
  return doc;
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    routesIsEditPath, routesPlural, routesFilter, routesCounterText, routesIsCollapsed,
    routesServerSummary, makeApplyTimer, routesParseImport, routesFileName, guarded, ROUTES_COLLAPSE_LIMIT,
  };
}

// ---- страница ----

let routesStatus = { pending: false, available: false, profiles: {} };
let routesApplying = false;
let routesStatusSeq = 0;
const routesTimer = typeof document === "undefined" ? null :
  makeApplyTimer(ROUTES_APPLY_DELAY, function () { routesApplyNow(); });
let routesTick = null;

function routesStored() {
  try { return JSON.parse(localStorage.getItem("rt-collapsed") || "{}"); } catch (e) { return {}; }
}
function routesStore(key, value) {
  const all = routesStored();
  all[key] = value;
  try { localStorage.setItem("rt-collapsed", JSON.stringify(all)); } catch (e) { /* без хранилища */ }
}

// -- плашка «Есть неприменённые изменения» --

function routesPaintBanner() {
  const box = document.getElementById("routes-pending");
  if (!box) return;
  box.innerHTML = "";
  const btn = document.getElementById("btn-apply");
  if (btn) btn.classList.toggle("dirty", routesStatus.pending);
  if (!routesStatus.pending && !routesApplying) { box.classList.add("hidden"); return; }
  box.classList.remove("hidden");
  if (routesApplying) {
    box.appendChild(el("span", "pending-text", "Применяю настройки…"));
    return;
  }
  const auto = routesTimer.active();
  const text = el("span", "pending-text", "Есть неприменённые изменения");
  box.appendChild(text);
  if (auto) {
    const left = el("span", "pending-left");
    left.id = "routes-pending-left";
    box.appendChild(left);
    routesPaintLeft();
  }
  const now = el("button", "tiny primary", auto ? "Применить сейчас" : "Применить");
  now.addEventListener("click", function () { routesApplyNow(); });
  box.appendChild(now);
  if (auto) {
    const no = el("button", "tiny", "Отменить");
    no.title = "Не применять само; изменения останутся, применить можно кнопкой";
    no.addEventListener("click", function () { routesTimer.cancel(); routesStopTick(); routesPaintBanner(); });
    box.appendChild(no);
  }
}

function routesPaintLeft() {
  const left = document.getElementById("routes-pending-left");
  if (!left) return;
  left.textContent = "применятся через " + Math.ceil(routesTimer.remaining() / 1000) + " с";
}

function routesStopTick() {
  if (routesTick) { clearInterval(routesTick); routesTick = null; }
}

function routesStartTick() {
  routesStopTick();
  routesTick = setInterval(function () {
    if (!routesTimer.active()) { routesStopTick(); return; }
    routesPaintLeft();
  }, 250);
}

async function routesApplyNow() {
  routesTimer.cancel();
  routesStopTick();
  if (routesApplying) return;
  routesApplying = true;
  const btn = document.getElementById("btn-apply");
  if (btn) btn.disabled = true;
  routesPaintBanner();
  try {
    const r = await api("/api/apply", {});
    say(r.message);
    // xray поднимается не мгновенно; перечитываем состояние чуть позже
    setTimeout(function () { reload().catch(function () {}); routesRefresh(); }, 4000);
  } catch (e) {
    say(e.message, true);
  }
  routesApplying = false;
  if (btn) btn.disabled = false;
  await routesRefresh();
}

// После любой правки из окна (вызывается из api()): спросить сервер, осталось
// ли что применять, и если да - отсчитать время до самоприменения.
function routesAfterApi(path) {
  if (routesIsEditPath(path)) routesRefresh(true);
}

async function routesRefresh(edited) {
  const seq = ++routesStatusSeq;
  let st;
  try {
    st = await api("/api/routes/status");
  } catch (e) {
    return;                       // опрос фоновый: не мешаем сообщением
  }
  if (seq !== routesStatusSeq) return;      // пришёл ответ на более старую правку
  routesStatus = st;
  if (st.pending && edited && !routesApplying) {
    const undoUntil = Math.max(0, ...Array.from(deletedDomains.values(), entry => entry.until));
    routesTimer.touch(undoUntil - Date.now());
    routesStartTick();
  } else if (!st.pending) {
    routesTimer.cancel();
    routesStopTick();
  }
  routesPaintBanner();
  routesPaintServers();
}

// -- какой сервер сейчас --

function routesServerBox(profile) {
  const box = el("div", "srv-status hidden");
  box.dataset.rtStatus = profile.id;
  return box;
}

function routesPaintServers() {
  document.querySelectorAll("[data-server-fp]").forEach(chip => {
    const info = (routesStatus.profiles || {})[chip.dataset.profile];
    const pool = (serversExt().pools || {})[chip.dataset.profile] || [];
    const index = pool.findIndex(s => s.fp === chip.dataset.serverFp && s.name === chip.dataset.name);
    const row = info && info.servers[index];
    const observed = row && row.name === chip.dataset.name ? row.alive : null;
    const alive = serversChecking.has(chip.dataset.subscription) ? null :
      typeof observed === "boolean" ? observed : chip.dataset.checked;
    const status = alive === true || alive === "true" ? "доступен" :
      alive === false || alive === "false" ? "недоступен" : "ожидает проверки";
    chip.dataset.health = status;
    chip.title = chip.dataset.name + " — " + status;
    const checkedAt = typeof observed === "boolean"
      ? (row.last_try ? new Date(Number(row.last_try) * 1000).toLocaleTimeString() : "")
      : chip.dataset.checkedAt;
    const delay = typeof observed === "boolean" ? row.delay : chip.dataset.ms;
    if (!serversChecking.has(chip.dataset.subscription)) {
      if (checkedAt) chip.title += " · " + checkedAt;
      if (delay) chip.title += " · " + delay + " мс";
    }
    chip.setAttribute("aria-label", chip.title);
    if (chip.dataset.showTime === "1") chip.textContent = chip.title;
  });
  document.querySelectorAll("[data-rt-status]").forEach(function (box) {
    const info = (routesStatus.profiles || {})[box.dataset.rtStatus];
    const sum = routesServerSummary(info);
    const expanded = Array.from(box.querySelectorAll("details[open]"), d => d.dataset.section);
    box.innerHTML = "";
    if (!sum) {
      // Без данных молчим, кроме случая «настройки ещё не применены»
      const prof = (state.profiles || []).filter(function (p) { return p.id === box.dataset.rtStatus; })[0];
      const pooled = prof && prof.sub_id;
      box.classList.toggle("hidden", !(pooled && routesStatus.pending));
      if (pooled && routesStatus.pending) {
        box.appendChild(el("span", "dim-note", "Какой сервер сейчас, станет видно после применения"));
      }
      return;
    }
    box.classList.remove("hidden");
    box.appendChild(el("span", "srv-now" + (sum.bad ? " bad" : ""), sum.text));
    if (sum.deadCount) {
      box.appendChild(el("span", "srv-dead", "не отвечают: " + sum.deadCount + " из " + sum.total));
    }
    if (sum.deadCount) {
      const failures = el("details", "srv-list");
      failures.dataset.section = "failures";
      failures.open = expanded.includes("failures");
      failures.appendChild(el("summary", null, "Какие серверы и группы затронуты"));
      info.servers.filter(s => s.alive === false).forEach(s => {
        failures.appendChild(el("strong", null, s.name));
        const groups = s.groups || [];
        if (!groups.length) failures.appendChild(el("p", "hint", "Закреплённых групп нет"));
        groups.forEach(g => failures.appendChild(el("p", null, g.name + " — " + g.domains.join(", "))));
      });
      if (sum.deadCount === sum.total) (info.shared || []).forEach(g =>
        failures.appendChild(el("p", null, g.name + " — " + g.domains.join(", "))));
      failures.appendChild(el("small", "hint", "Показаны маршруты через недоступные серверы. Сами сайты здесь не проверяются."));
      box.appendChild(failures);
    }
    const det = el("details", "srv-list");
    det.dataset.section = "servers";
    det.open = expanded.includes("servers");
    det.appendChild(el("summary", null, "Серверы подписки"));
    info.servers.forEach(function (s) {
      const row = el("div", "srv-row " + (s.alive === false ? "dead" : s.alive ? "live" : "unk"));
      row.appendChild(el("span", "srv-dot", s.alive === false ? "✕" : s.alive ? "●" : "…"));
      row.appendChild(el("span", "srv-name", s.name));
      row.appendChild(el("span", "srv-ms", s.alive ? s.delay + " мс" : s.alive === false ? "не отвечает" : "не проверялся"));
      det.appendChild(row);
    });
    box.appendChild(det);
  });
}

// -- группы: поиск и сворачивание --

// Вместо прямого перебора групп в renderProfile. Возвращает узел, который
// перерисовывается сам при поиске и сворачивании, не трогая остальную карточку.
function routesGroupsView(profile, renderGroup) {
  const wrap = el("div", "groups-view");
  const visibleGroups = (profile.groups || []).slice();
  for (const entry of deletedDomains.values()) {
    if (entry.profile === profile.id && entry.until > Date.now() &&
        !visibleGroups.some(g => g.name === entry.name)) {
      visibleGroups.push({id:entry.group, name:entry.name, domains:[], removed:true});
    }
  }
  const groups = visibleGroups.sort((a, b) => a.name.localeCompare(b.name, "ru", {numeric:true}));
  if (!groups.length) return wrap;

  const bar = el("div", "row groups-bar");
  const search = el("input", "groups-search");
  search.type = "search";
  search.placeholder = "Найти домен или группу";
  const counter = el("span", "dim-note groups-count");
  const expand = el("button", "tiny", "Развернуть все");
  const fold = el("button", "tiny", "Свернуть все");
  bar.appendChild(search);
  bar.appendChild(counter);
  bar.appendChild(el("span", "spacer"));
  bar.appendChild(expand);
  bar.appendChild(fold);
  wrap.appendChild(bar);
  const list = el("div", "groups-list");
  wrap.appendChild(list);

  const keyOf = function (g) { return profile.id + "/" + g.id; };
  const paint = function () {
    const res = routesFilter(groups, search.value);
    counter.textContent = routesCounterText(res);
    list.innerHTML = "";
    const stored = routesStored();
    res.groups.forEach(function (item) {
      if (item.group.removed) {
        const ghost = el("div", "group removed-group");
        ghost.append(el("b", null, item.group.name), domainUndoList(profile, item.group));
        list.appendChild(ghost);
        return;
      }
      const collapsed = routesIsCollapsed(item.group, stored[keyOf(item.group)], res.searching);
      list.appendChild(renderGroup(profile, item.group, {
        domains: item.domains,
        total: item.group.domains.length,
        collapsed: collapsed,
        toggle: function (box, fold) {
          if (box && box.classList) {
            const nextCollapsed = !box.classList.contains("is-collapsed");
            routesStore(keyOf(item.group), nextCollapsed);
            if (!nextCollapsed && typeof box._expandFill === "function") box._expandFill();
            box.classList.toggle("is-collapsed", nextCollapsed);
            if (fold) {
              fold.setAttribute("aria-expanded", String(!nextCollapsed));
              fold.title = nextCollapsed ? "Показать домены" : "Свернуть";
            }
            return;
          }
          routesStore(keyOf(item.group), !collapsed);
          paint();
        },
      }));
    });
    if (res.searching && !res.groups.length) list.appendChild(el("p", "empty", "Ничего не найдено"));
  };
  const setAll = function (value) {
    groups.forEach(function (g) { routesStore(keyOf(g), value); });
    search.value = "";
    paint();
  };
  search.addEventListener("input", paint);
  expand.addEventListener("click", function () { setAll(false); });
  fold.addEventListener("click", function () { setAll(true); });
  paint();
  return wrap;
}

// -- экспорт и импорт групп --


function routesToolsRow(profile) {
  const row = el("div", "row routes-tools");
  row.appendChild(el("span", "label", "Группы доменов:"));

  const exp = el("button", "tiny", "Экспорт в файл");
  exp.title = "Только названия, цвета и домены: без ссылок и ключей";
  exp.addEventListener("click", guarded(async function () {
    const doc = await api("/api/routes/export", { id: profile.id });
    const blob = new Blob([JSON.stringify(doc, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = routesFileName(profile);
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
    say("Файл групп сохранён: " + a.download);
  }));

  row.appendChild(exp);
  return row;
}

// -- запуск --

if (typeof document !== "undefined") {
  setInterval(function () {
    if (!document.hidden && !routesApplying) routesRefresh();
  }, ROUTES_POLL);
  // первый раз - как только app.js успел получить состояние
  setTimeout(function () { routesRefresh(); }, 1500);
}
