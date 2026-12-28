"use strict";

// Группа 5: сводка трафика, быстрое добавление сайта, клавиатура, английский язык.
// Грузится последним (после app.js и system.js) и пользуется их общими функциями:
// api, el, say, reload, routesRefresh, showTab. POST - только через api().
// Строки перевода - в i18n.js, стили - блок «Группа 5» в конце style.css.

// ---- чистая логика (проверяется на node: tests/ui_logic.js) ----

function uiBytes(n) {
  n = Number(n);
  if (!isFinite(n) || n < 0) n = 0;
  const units = ["Б", "КБ", "МБ", "ГБ", "ТБ"];
  let i = 0;
  while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
  const text = i === 0 ? String(Math.round(n)) : (n >= 100 ? n.toFixed(0) : n.toFixed(1));
  return text + " " + units[i];
}

// Ширина полоски профиля в процентах от самого загруженного; ненулевой трафик
// всегда виден хоть немного.
function uiShare(total, max) {
  if (!max || total <= 0) return 0;
  return Math.max(2, Math.min(100, Math.round(total * 100 / max)));
}

// Куда перейти стрелкой: соседняя вкладка по кругу, Home/End - крайние.
function uiNextTab(index, count, key) {
  if (count < 1) return -1;
  if (key === "ArrowRight") return (index + 1) % count;
  if (key === "ArrowLeft") return (index - 1 + count) % count;
  if (key === "Home") return 0;
  if (key === "End") return count - 1;
  return -1;
}

// Результат быстрого добавления -> {text, bad, askForce}
// Домен отдельно от текста: текст переводится целиком по словарю i18n.js.
function uiQuickText(r) {
  if (r.already) return { domain: r.domain, text: "Уже в группе «" + r.group + "»", bad: false, askForce: false };
  if (r.added) return { domain: r.domain, text: "Добавлено в группу «" + r.group + "»", bad: false, askForce: false };
  return { domain: r.domain, text: r.verdict, bad: false, askForce: !r.need };
}

// Сохранённый выбор языка -> "en" или "ru"; без выбора и при мусоре - русский.
function uiPickLang(stored) {
  return stored === "en" ? "en" : "ru";
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { uiBytes, uiShare, uiNextTab, uiQuickText, uiPickLang };
}

if (typeof document !== "undefined") {

// ---- язык ----

const UI_LANG_KEY = "zpp-lang";
const uiSeen = new WeakMap();           // узел или элемент -> что в нём было по-русски
let uiLang = "ru";
let uiObserver = null;

function uiLoadLang() {
  try { return uiPickLang(localStorage.getItem(UI_LANG_KEY)); } catch (e) { return "ru"; }
}

function uiTextNode(node) {
  const cur = node.nodeValue;
  let st = uiSeen.get(node);
  if (!st || cur !== st.shown) st = { ru: cur, shown: cur };    // текст поменяло приложение
  if (uiLang === "ru" && st.ru === cur) { uiSeen.delete(node); return; }
  const out = uiLang === "en" ? zppTranslate(st.ru, "en") : st.ru;
  if (out !== cur) node.nodeValue = out;
  st.shown = out;
  uiSeen.set(node, st);
}

const UI_ATTRS = ["placeholder", "title", "aria-label"];

function uiAttrs(elem) {
  let st = uiSeen.get(elem);
  if (!st) { st = {}; uiSeen.set(elem, st); }
  for (const a of UI_ATTRS) {
    if (!elem.hasAttribute(a)) continue;
    const cur = elem.getAttribute(a);
    let rec = st[a];
    if (!rec || rec.shown !== cur) rec = { ru: cur, shown: cur };
    const out = uiLang === "en" ? zppTranslate(rec.ru, "en") : rec.ru;
    if (out !== cur) elem.setAttribute(a, out);
    rec.shown = out;
    st[a] = rec;
  }
}

function uiTranslateTree(root) {
  if (!root) return;
  if (root.nodeType === 3) { uiTextNode(root); return; }
  if (root.nodeType !== 1) return;
  const skip = { SCRIPT: 1, STYLE: 1, TEXTAREA: 1 };
  if (skip[root.tagName]) return;
  uiAttrs(root);
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT, null);
  let n;
  while ((n = walker.nextNode())) {
    if (n.nodeType === 3) {
      if (!skip[n.parentNode.tagName]) uiTextNode(n);
    } else if (!skip[n.tagName]) {
      uiAttrs(n);
    }
  }
}

function uiApplyLang() {
  document.documentElement.lang = uiLang;
  uiTranslateTree(document.body);
  const t = document.querySelector("title");
  if (t && t.firstChild) uiTextNode(t.firstChild);
  const btn = document.getElementById("btn-lang");
  if (btn) {
    btn.textContent = uiLang === "en" ? "RU" : "EN";
    btn.setAttribute("aria-label", uiLang === "en" ? "Язык интерфейса: English. Переключить на русский" : "Interface language: Russian. Switch to English");
    btn.title = btn.getAttribute("aria-label");
  }
}

function uiSetLang(lang) {
  uiLang = lang === "en" ? "en" : "ru";
  try { localStorage.setItem(UI_LANG_KEY, uiLang); } catch (e) { /* режим инкогнито */ }
  uiApplyLang();
}

function uiWatch() {
  uiObserver = new MutationObserver(function (list) {
    if (uiLang !== "en") return;
    for (const m of list) {
      if (m.type === "childList") m.addedNodes.forEach(uiTranslateTree);
      else if (m.type === "characterData") uiTextNode(m.target);
      else if (m.type === "attributes") uiAttrs(m.target);
    }
  });
  uiObserver.observe(document.body, {
    childList: true, subtree: true, characterData: true,
    attributes: true, attributeFilter: UI_ATTRS,
  });
}

function uiWrapDialogs() {
  // confirm() и alert() - родные окна браузера, DOM-обходом их не достать
  for (const name of ["confirm", "alert"]) {
    const orig = window[name].bind(window);
    window[name] = function (msg) { return orig(zppTranslate(msg, uiLang)); };
  }
}

function uiAddLangButton() {
  const box = document.querySelector(".topbar .actions");
  if (!box) return;
  const b = el("button", "ghost lang", "EN");
  b.id = "btn-lang";
  b.type = "button";
  b.addEventListener("click", function () { uiSetLang(uiLang === "en" ? "ru" : "en"); });
  box.appendChild(b);
}

// ---- сводка трафика ----

let uiTrafficBusy = false;

function uiBuildTraffic() {
  const profiles = document.getElementById("profiles");
  if (!profiles || document.getElementById("traffic-card")) return;
  const card = el("div", "card traffic");
  card.id = "traffic-card";
  card.appendChild(el("h2", null, "Трафик через туннель"));
  card.appendChild(el("p", "hint",
    "Сколько данных прошло через туннель с запуска ядра. Xray считает по выходам " +
    "(профилям), а не по группам доменов: у профиля перечислены его группы."));
  const body = el("div", "traffic-body");
  body.id = "traffic-body";
  card.appendChild(body);
  profiles.parentNode.insertBefore(card, profiles);
}

function uiPaintTraffic(t) {
  const body = document.getElementById("traffic-body");
  if (!body) return;
  body.innerHTML = "";
  if (!t || !t.available || !t.profiles.length) {
    body.appendChild(el("p", "hint", "Счётчиков пока нет: ядро не запущено или конфиг ещё не применён."));
    return;
  }
  const head = el("div", "traffic-total");
  head.appendChild(el("span", null, "Всего через туннель"));
  head.appendChild(el("b", null, uiBytes(t.tunnel)));
  body.appendChild(head);
  const max = Math.max.apply(null, t.profiles.map(function (p) { return p.total; }));
  t.profiles.forEach(function (p) {
    const row = el("div", "traffic-row");
    const top = el("div", "traffic-top");
    top.appendChild(el("b", null, p.name));
    top.appendChild(el("span", "traffic-num", uiBytes(p.total)));
    row.appendChild(top);
    const bar = el("div", "traffic-bar");
    const fill = el("div", "traffic-fill");
    fill.style.width = uiShare(p.total, max) + "%";
    bar.appendChild(fill);
    row.appendChild(bar);
    const sub = el("div", "hint traffic-sub");
    sub.appendChild(el("span", null, "↑ " + uiBytes(p.up) + "  ↓ " + uiBytes(p.down)));
    if (p.groups.length) sub.appendChild(el("span", "traffic-groups", p.groups.join(", ")));
    row.appendChild(sub);
    body.appendChild(row);
  });
  const direct = el("div", "traffic-total muted");
  direct.appendChild(el("span", null, "Мимо туннеля"));
  direct.appendChild(el("b", null, uiBytes(t.direct)));
  body.appendChild(direct);
}

async function uiLoadTraffic() {
  if (uiTrafficBusy || document.hidden) return;
  const panel = document.querySelector('[data-panel="routes"]');
  if (!panel || !panel.classList.contains("is-active")) return;
  uiTrafficBusy = true;
  try {
    uiPaintTraffic(await api("/api/ui/traffic"));
  } catch (e) {
    /* опрос фоновый: не мешаем сообщением */
  }
  uiTrafficBusy = false;
}

// ---- быстрое добавление сайта ----

function uiBuildQuickAdd() {
  const panel = document.querySelector('[data-panel="routes"]');
  const anchor = document.getElementById("routes-pending");
  if (!panel || !anchor || document.getElementById("quickadd")) return;
  const card = el("div", "card quickadd");
  card.id = "quickadd";
  card.appendChild(el("h2", null, "Быстрое добавление сайта"));
  card.appendChild(el("p", "hint",
    "Вставь адрес сайта: приложение проверит его напрямую и через туннель " +
    "и добавит в нужную группу каталога."));
  const row = el("div", "row");
  const input = el("textarea");
  input.rows = 2;
  input.id = "qa-input";
  input.setAttribute("aria-label", "Адреса сайтов");
  input.autocomplete = "off";
  input.spellcheck = false;
  input.placeholder = "Домены через пробел или с новой строки";
  const go = el("button", "primary", "Проверить и добавить");
  go.id = "qa-go";
  go.type = "button";
  row.appendChild(input);
  const group = el("select");
  group.setAttribute("aria-label", "Группа для добавления");
  function refreshGroups() {
    const keep = group.value;
    const profiles = (state && state.profiles || []).filter(p => p.enabled !== false);
    const target = profiles.find(p => domainCount(p)) || profiles[0];
    const auto = el("option", null, "Автоматически по каталогу");
    auto.value = "";
    group.replaceChildren(auto);
    (target && target.groups || []).slice().sort((a,b) => a.name.localeCompare(b.name, "ru"))
      .forEach(g => { const o = el("option", null, g.name); o.value = g.name; group.appendChild(o); });
    if (Array.from(group.options).some(o => o.value === keep)) group.value = keep;
    updateTargets();
    preview.refresh();
  }
  function updateTargets() {
    card.querySelectorAll("[data-auto-group]").forEach(label => {
      label.textContent = " → «" + (group.value || label.dataset.autoGroup) + "»";
    });
  }
  const preview = makeDomainPreview(input, () => {
    const profiles = (state && state.profiles || []).filter(p => p.enabled !== false);
    return profiles.find(p => domainCount(p)) || profiles[0];
  }, () => group.value, true);
  group.onchange = () => { updateTargets(); preview.refresh(); };
  document.addEventListener("profiles-loaded", refreshGroups);
  refreshGroups();
  const create = el("button", "tiny", "Создать группу");
  create.onclick = guarded(async function () {
    const value = prompt("Название новой группы");
    if (!value || !value.trim()) return;
    await api("/api/ui/group", {group: value.trim()});
    await reload();
    const opt = Array.from(group.options).find(o => o.value.toLowerCase() === value.trim().toLowerCase());
    if (opt) group.value = opt.value;
    group.onchange();
  });
  row.append(group, create, go);
  card.append(row, preview);
  const out = el("div", "qa-result hidden");
  out.id = "qa-result";
  out.setAttribute("role", "status");
  card.appendChild(out);
  anchor.parentNode.insertBefore(card, anchor.nextSibling);

  async function run(force) {
    const url = input.value.trim();
    if (go.disabled) return;
    if (!url) { input.focus(); return; }
    go.disabled = true;
    input.disabled = group.disabled = true;
    out.replaceChildren();
    out.classList.remove("hidden");
    const pending = el("span", "hint", "Проверяю…");
    out.appendChild(pending);
    const retry = [];
    let changed = false;
    try {
      for (const address of new Set(url.split(/[\s,;]+/).filter(Boolean))) {
        const line = el("div");
        out.appendChild(line);
        try {
          const r = await api("/api/ui/quickadd", {url: address, group: group.value, force: !!force});
          const v = uiQuickText(r);
          line.textContent = r.domain + " — " + v.text;
          if (v.askForce) {
            retry.push(address);
            const label = el("b");
            label.dataset.autoGroup = r.auto_group;
            line.appendChild(label);
            updateTargets();
          }
          changed = changed || r.added;
        } catch (e) {
          line.textContent = address + " — " + e.message;
          retry.push(address);
        }
      }
      input.value = retry.join("\n");
      preview.refresh();
      if (retry.length && !force) {
        const again = el("button", "tiny", "Всё равно добавить оставшиеся");
        again.onclick = () => run(true);
        out.appendChild(again);
      }
      if (changed) { await reload(); routesRefresh(true); }
    } catch (e) { say(e.message, true); }
    finally { pending.remove(); go.disabled = input.disabled = group.disabled = false; }
  }

  go.addEventListener("click", function () { run(false); });
  input.addEventListener("keydown", function (e) {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); run(false); }
    if (e.key === "Escape") { input.value = ""; preview.refresh(); out.classList.add("hidden"); }
  });
}

// ---- клавиатура ----

function uiTabsKeyboard() {
  const wrap = document.querySelector("#tabs .tabs-inner");
  if (!wrap) return;
  const tabs = Array.prototype.slice.call(wrap.querySelectorAll(".tab"));
  wrap.setAttribute("role", "tablist");
  function sync() {
    tabs.forEach(function (b) {
      const on = b.classList.contains("is-active");
      b.setAttribute("aria-selected", on ? "true" : "false");
      b.tabIndex = on ? 0 : -1;
      const panel = document.querySelector('[data-panel="' + b.dataset.tab + '"]');
      if (panel) { panel.setAttribute("role", "tabpanel"); panel.id = "panel-" + b.dataset.tab; b.setAttribute("aria-controls", panel.id); }
    });
  }
  tabs.forEach(function (b) { b.setAttribute("role", "tab"); });
  wrap.addEventListener("keydown", function (e) {
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    const j = uiNextTab(i, tabs.length, e.key);
    if (j < 0) return;
    e.preventDefault();
    showTab(tabs[j].dataset.tab);
    tabs[j].focus();
  });
  new MutationObserver(sync).observe(wrap, { attributes: true, subtree: true, attributeFilter: ["class"] });
  sync();
}

function uiSkipLink() {
  const main = document.querySelector("main");
  if (!main || document.getElementById("skip-link")) return;
  main.id = "main";
  main.tabIndex = -1;
  const a = el("a", "skip", "К содержимому");
  a.id = "skip-link";
  a.href = "#main";
  a.addEventListener("click", function (e) { e.preventDefault(); main.focus(); });
  document.body.insertBefore(a, document.body.firstChild);
}

// Диалоги (удаление, мастер): фокус внутрь при открытии, Enter в поле = главная
// кнопка (в textarea - Ctrl+Enter), Escape закрывает сам браузер.
function uiDialogs() {
  new MutationObserver(function (list) {
    for (const m of list) {
      m.addedNodes.forEach(function (n) {
        if (n.nodeType === 1 && n.tagName === "DIALOG") uiDialogReady(n);
      });
    }
  }).observe(document.body, { childList: true });
}

function uiDialogReady(dlg) {
  dlg.addEventListener("keydown", function (e) {
    if (e.key !== "Enter") return;
    const t = e.target;
    if (t.tagName === "BUTTON" || t.tagName === "SELECT") return;
    if (t.tagName === "TEXTAREA" && !(e.ctrlKey || e.metaKey)) return;
    const main = dlg.querySelector("button.primary:not([disabled]), button.danger:not([disabled])");
    if (main && t.type !== "checkbox") { e.preventDefault(); main.click(); }
  });
  setTimeout(function () {
    if (!dlg.open || dlg.contains(document.activeElement) && document.activeElement !== dlg) return;
    const first = dlg.querySelector("input:not([type=checkbox]), textarea") || dlg.querySelector("button");
    if (first) first.focus();
  }, 0);
}

// ---- запуск ----

function uiInit() {
  uiSkipLink();
  uiBuildQuickAdd();
  uiBuildTraffic();
  uiAddLangButton();
  uiTabsKeyboard();
  uiDialogs();
  uiWrapDialogs();
  uiLang = uiLoadLang();
  uiWatch();
  uiApplyLang();
  uiLoadTraffic();
  setInterval(uiLoadTraffic, 30000);
  document.getElementById("tabs").addEventListener("click", function () { setTimeout(uiLoadTraffic, 0); });
  document.addEventListener("visibilitychange", uiLoadTraffic);
}

uiInit();

}
