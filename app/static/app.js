"use strict";

// Состояние с сервера и результат последней проверки держим отдельно:
// проверка долгая, и перерисовка списка не должна её терять.
let state = null;
let checkResult = null;
let services = [];

// Ключ этой вкладки: сервер вписывает его в страницу и без него не
// выполняет ни одной команды. Так чужой сайт, открытый в соседней вкладке,
// не может управлять панелью - ключа он не знает.
const TOKEN = (document.querySelector('meta[name="panel-token"]') || {}).content || "";

function postHeaders() {
  return { "Content-Type": "application/json", "X-Panel-Token": TOKEN };
}

// Сервер отверг ключ: панель перезапускали, у вкладки ключ прошлого
// запуска. Перезагрузка страницы даёт новый.
function reloadIfStale(r, data) {
  if (r.status === 403 && data && data.reload) location.reload();
}

async function api(path, body) {
  const options = body
    ? { method: "POST", headers: postHeaders(), body: JSON.stringify(body) }
    : {};
  let r;
  try {
    r = await fetch(path, options);
  } catch (e) {
    throw new Error("Нет связи с панелью: она закрыта или перезапускается");
  }
  let data;
  try {
    data = await r.json();
  } catch (e) {
    throw new Error("Панель ответила непонятно (код " + r.status + ")");
  }
  reloadIfStale(r, data);
  if (!r.ok) throw new Error(data.error || "Ошибка запроса");
  // «Маршруты»: после правки узнать, есть ли неприменённое (routes.js)
  if (body && typeof routesAfterApi === "function") routesAfterApi(path);
  return data;
}

// Вкладки. Выбранную помним в localStorage: после «Применить» панель
// перечитывает состояние, и возвращать человека каждый раз на первую
// вкладку - верный способ его разозлить.
function showTab(name) {
  document.querySelectorAll(".tab").forEach(function (b) {
    b.classList.toggle("is-active", b.dataset.tab === name);
  });
  document.querySelectorAll(".panel").forEach(function (p) {
    p.classList.toggle("is-active", p.dataset.panel === name);
  });
  try { localStorage.setItem("tab", name); } catch (e) { /* режим инкогнито */ }
}

document.getElementById("tabs").addEventListener("click", function (e) {
  const btn = e.target.closest(".tab");
  if (btn) showTab(btn.dataset.tab);
});

function say(text, isError) {
  const box = document.getElementById("message");
  box.textContent = text;
  if (typeof uiToast === "function") {
    box.className = "message is-toast-backed " + (isError ? "err" : "ok");
    if (!text) box.classList.add("hidden");
    else uiToast(text, { isError: !!isError, duration: isError ? 8000 : 4500 });
    return;
  }
  box.className = "message " + (isError ? "err" : "ok");
  if (!text) box.classList.add("hidden");
}

// Сообщение об обновлении: кнопка «Обновить» в шапке, а текст - под вкладками.
// Прокрутили вниз - текста не видно, и казалось, что ничего не происходит.
function updateSay(text, isError) {
  say(text, isError);
  try { window.scrollTo({ top: 0, behavior: "smooth" }); } catch (e) { window.scrollTo(0, 0); }
}

function showReport(text) {
  // Таблица подбора живёт в отдельном узле: loadZapret перерисовывает
  // только #zapret-controls, и отчёт после обновления не пропадает.
  const box = document.getElementById("zapret-report");
  if (!box) return;
  box.textContent = text || "";
  box.classList.toggle("hidden", !text);
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Ядро в шапке: честно "наше держит порт", а не "есть какой-то xray.exe".
// Фолбэк на старое поле нужен, пока сервер не прислал state.core.
function coreItem() {
  const c = state.core;
  if (!c) return ["Ядро", state.xray_running ? "работает" : "не запущено", state.xray_running];
  let text = c.label;
  if (c.latency_ms) text += ", " + c.latency_ms + " мс";
  else if (c.tunnel_ok === false) text += ", туннель не отвечает";
  return ["Ядро", text, c.ok && c.tunnel_ok !== false];
}

function renderStatus() {
  const box = document.getElementById("status");
  box.innerHTML = "";
  renderPower();
  if (state.disabled) {
    // Порты и прокси у выключенного приложения закрыты нарочно - красным
    // их не рисуем, это не поломка.
    box.appendChild(el("b", "warn", "Приложение отключено"));
    box.appendChild(document.createTextNode(
      "   ·   туннель, системный прокси и zapret выключены"));
    return;
  }
  const p = state.proxy || {};
  const parts = [
    coreItem(),
    ["Порт " + state.socks_port, state.socks_open ? "слушает" : "закрыт", state.socks_open],
    ["Порт " + state.http_port, state.http_open ? "слушает" : "закрыт", state.http_open],
    ["Системный прокси", p.enabled ? (p.server || "включён") : "выключен", !!p.enabled]
  ];
  parts.forEach(function (item, i) {
    if (i === parts.length - 1) box.appendChild(document.createElement("br"));
    else if (i) box.appendChild(document.createTextNode("   ·   "));
    box.appendChild(document.createTextNode(item[0] + ": "));
    box.appendChild(el("b", item[2] ? "ok" : "bad", item[1]));
  });
  // Про PAC отдельно: витрина в реестре может показывать одно,
  // а блоб после перезагрузки восстановит своё.
  if (p.pac_in_blob) {
    box.appendChild(document.createTextNode("   ·   "));
    box.appendChild(el("b", "warn",
      "в системных настройках остался PAC - панель это чинит сама"));
  }
}

function domainCount(profile) {
  return (profile.groups || []).reduce(function (n, g) { return n + g.domains.length; }, 0);
}

function badgeFor(profile) {
  // Пустая влеска не занимает порт, поэтому и проверять там нечего -
  // иначе она вечно висела бы с надписью «Порт закрыт».
  if (!domainCount(profile)) return el("span", "badge empty", "Нет доменов, порт не занят");
  const r = checkResult && checkResult.profiles ? checkResult.profiles[profile.id] : null;
  if (!r) return el("span", "badge idle", "Не проверялась");
  const names = {
    ok: "Живая", dead: "Не отвечает",
    leak: "Трафик мимо туннеля", off: "Порт закрыт"
  };
  let text = names[r.state] || r.state;
  if (r.ip) text += "  " + r.ip + (r.ms ? ", " + r.ms + " мс" : "");
  return el("span", "badge " + r.state, text);
}

function targetSelect(currentId, onPick) {
  const sel = el("select");
  state.profiles.forEach(function (p) {
    const o = el("option", null, p.name);
    o.value = p.id;
    if (p.id === currentId) o.selected = true;
    sel.appendChild(o);
  });
  sel.addEventListener("change", function () { onPick(sel.value); });
  return sel;
}

function poolNames(profile) {
  // Имена серверов, между которыми профиль переключается. Берём из
  // привязанной подписки; у профиля с одной ссылкой пул пустой.
  if (!profile.sub_id) return [];
  const sub = (state.subscriptions || []).filter(function (s) {
    return s.id === profile.sub_id;
  })[0];
  return sub ? (sub.names || []) : [];
}

function renderProfile(profile) {
  const card = el("div", "card");

  const head = el("div", "profile-head");
  const name = el("input", "name");
  name.value = profile.name;
  name.addEventListener("change", guarded(async function () {
    await api("/api/profiles/update", { id: profile.id, name: name.value });
    await reload();
  }));
  head.appendChild(name);
  head.appendChild(badgeFor(profile));
  // Замена ссылки и удаление профиля: при наличии uiActionMenu убираем в
  // компактное меню действий, чтобы шапка карточки оставалась спокойной.
  const doRelink = async function () {
    // Старую ссылку не подставляем: в ней UUID и ключ, а окно их больше
    // не получает вовсе
    const link = prompt("Новая ссылка (vless://, vmess://, trojan://, ss:// или hysteria2://) для «" +
                        profile.name + "».\nДомены и порт сохранятся.", "");
    if (!link || !link.trim()) return;
    try {
      const r = await api("/api/profiles/relink", { id: profile.id, link: link });
      say("Сервер заменён: " + r.name + " (" + r.host + ":" + r.port +
          "). Домены на месте.");
      await reload();
    } catch (e) {
      say(e.message, true);
    }
  };
  const doDeleteProfile = guarded(async function () {
    await api("/api/profiles/delete", { id: profile.id });
    await reload();
  });
  head.appendChild(el("span", "spacer"));
  if (typeof uiActionMenu === "function") {
    head.appendChild(uiActionMenu("Действия профиля", [
      { label: "Заменить ссылку", onClick: doRelink },
      { label: "Удалить профиль", danger: true, confirmText: "Подтвердить", onClick: doDeleteProfile },
    ]));
  } else {
    const relink = el("button", "tiny", "Заменить ссылку");
    relink.title = "Новый сервер, все домены останутся";
    relink.addEventListener("click", doRelink);
    head.appendChild(relink);

    const del = el("button", "tiny", "Удалить");
    del.addEventListener("click", guarded(async function () {
      if (!confirm("Удалить " + profile.name + " вместе с её доменами?")) return;
      await api("/api/profiles/delete", { id: profile.id });
      await reload();
    }));
    head.appendChild(del);
  }
  card.appendChild(head);

  const meta = el("div", "meta");
  meta.appendChild(el("span", null, "Сервер " + profile.host + ":" + profile.server_port));
  meta.appendChild(el("span", null, profile.security + " / " + profile.network));
  if (profile.sni) meta.appendChild(el("span", null, "SNI " + profile.sni));
  card.appendChild(meta);
  card.appendChild(routesServerBox(profile));
  const checked = checkResult && checkResult.profiles && checkResult.profiles[profile.id];
  if (checked && checked.state !== "ok" && domainCount(profile)) {
    const affected = el("details", "srv-list");
    affected.appendChild(el("summary", null, checked.text + " · группы профиля"));
    profile.groups.forEach(g => affected.appendChild(el("p", null, g.name + " — " + g.domains.join(", "))));
    card.appendChild(affected);
  }

  const empty = !domainCount(profile);
  const portRow = el("div", "row" + (empty ? " dimmed" : ""));
  portRow.appendChild(el("span", null, "Свой порт, всё в туннель:"));
  const port = el("input", "port");
  port.value = profile.port;
  port.disabled = empty;
  port.addEventListener("change", async function () {
    try {
      await api("/api/profiles/update", { id: profile.id, port: port.value });
      say("Порт изменён");
    } catch (e) {
      say(e.message, true);
    }
    await reload();
  });
  portRow.appendChild(port);
  if (empty) {
    portRow.appendChild(el("span", "dim-note", "не занимается, пока нет доменов"));
  }
  card.appendChild(portRow);

  if (empty) {
    card.appendChild(el("p", "empty",
      "Доменов нет. Добавь домен или готовый сервис - тогда влеска заработает."));
  }
  card.appendChild(routesGroupsView(profile, renderGroup));

  const svcRow = el("div", "services");
  svcRow.appendChild(el("span", null, "Готовый сервис:"));
  const svcSel = el("select");
  services.slice().sort((a, b) => a.name.localeCompare(b.name, "ru")).forEach(function (s) {
    const o = el("option", null, s.name + "  (" + s.count + ")");
    o.value = s.key;
    svcSel.appendChild(o);
  });
  const svcBtn = el("button", null, "Добавить группу");
  svcBtn.addEventListener("click", guarded(async function () {
    const r = await api("/api/services/add", { id: profile.id, key: svcSel.value });
    say(r.added.length
      ? "Добавлено в «" + r.name + "»: " + r.added.join(", ")
      : "Всё из «" + r.name + "» уже привязано");
    await reload();
  }));
  // Кнопка на случай «поставил и хочу, чтобы просто всё работало»:
  // каталог собран из доменов, проверенных на блокировку, лишнего там нет.
  const allBtn = el("button", null, "Добавить все сервисы");
  allBtn.title = "Все " + services.length + " сервисов каталога разом";
  allBtn.addEventListener("click", async function () {
    if (!confirm("Добавить все сервисы каталога (" + services.length +
                 " шт.) в «" + profile.name + "»?\n\n" +
                 "Это домены, которые из России не открываются: мессенджеры, " +
                 "ИИ-сервисы, соцсети. Лишние потом легко убрать.")) return;
    allBtn.disabled = true;
    const was = allBtn.textContent;
    allBtn.textContent = "Добавляю…";
    try {
      const r = await api("/api/services/add-all", { id: profile.id });
      say("Добавлено доменов: " + r.added + ", групп стало " + r.groups);
      await reload();
    } catch (e) {
      say(e.message, true);
    }
    allBtn.disabled = false;
    allBtn.textContent = was;
  });

  const filter = el("input");
  filter.type = "search";
  filter.placeholder = "Найти сервис";
  filter.setAttribute("aria-label", filter.placeholder);
  const options = Array.from(svcSel.options);
  filter.oninput = () => {
    const matches = options.filter(o => o.textContent.toLowerCase().includes(filter.value.trim().toLowerCase()));
    svcSel.replaceChildren(...matches);
    svcBtn.disabled = !matches.length;
  };
  svcRow.appendChild(filter);
  svcRow.appendChild(svcSel);
  svcRow.appendChild(svcBtn);
  svcRow.appendChild(allBtn);
  card.appendChild(svcRow);
  card.appendChild(routesToolsRow(profile));

  return card;
}

function renderGroup(profile, group, view) {
  // view (routes.js): какие домены показать, свёрнута ли группа
  const shown = view ? view.domains : group.domains;
  const collapsed = !!(view && view.collapsed);
  const box = el("div", "group " + group.color + (collapsed ? " is-collapsed" : ""));
  const head = el("div", "group-head");
  let fold = null;
  if (view) {
    fold = el("button", "fold", "▸");
    fold.type = "button";
    fold.setAttribute("aria-expanded", String(!collapsed));
    fold.title = collapsed ? "Показать домены" : "Свернуть";
    fold.addEventListener("click", function () { view.toggle(box, fold); });
    head.appendChild(fold);
  }
  head.appendChild(el("span", "group-name", group.name));
  head.appendChild(el("span", "group-count", shown.length === group.domains.length
    ? group.domains.length + " шт."
    : shown.length + " из " + group.domains.length));
  head.appendChild(el("span", "spacer"));
  if (state.profiles.length > 1) {
    const move = targetSelect(profile.id, guarded(async function (targetId) {
      if (targetId === profile.id) return;
      const dest = state.profiles.find(p => p.id === targetId);
      const target = dest.groups.find(g => g.name.toLowerCase() === group.name.toLowerCase());
      const sameServer = target && group.pin_fp && group.pin_fp === target.pin_fp &&
        domainRoute(profile, group) === domainRoute(dest, target) && domainRoute(profile, group) !== "Автовыбор";
      if (!sameServer && !confirm(profile.name + " / " + domainRoute(profile, group) + " → " +
                   dest.name + " / " + domainRoute(dest, target) + "?")) {
        move.value = profile.id;
        return;
      }
      await api("/api/groups/move",
        { group: group.id, from: profile.id, to: targetId });
      await reload();
    }));
    move.title = "Перенести всю группу к другой влеске";
    head.appendChild(move);
  }
  // Закрепление за сервером (servers.js): сервер узнаётся по имени и
  // адресу host:port, нарушенное закрепление помечается в карточке группы
  const pinSel = typeof serversPinSelect === "function" ? serversPinSelect(profile, group) : null;
  if (pinSel) head.appendChild(pinSel);

  const doDeleteGroup = guarded(async function () {
    await api("/api/groups/delete", { id: profile.id, group: group.id });
    await reload();
  });
  const add = el("button", "tiny", "+ Домен");
  add.setAttribute("aria-label", "Добавить домен в «" + group.name + "»");
  const form = el("form", "row");
  form.hidden = true;
  const field = el("input");
  field.placeholder = "example.com";
  field.setAttribute("aria-label", add.getAttribute("aria-label"));
  const submit = el("button", "tiny", "Добавить");
  const result = el("span", "hint");
  result.setAttribute("role", "status");
  add.onclick = () => {
    form.hidden = !form.hidden;
    add.setAttribute("aria-expanded", String(!form.hidden));
    if (!form.hidden) field.focus();
  };
  add.setAttribute("aria-expanded", "false");
  form.onsubmit = guarded(async function (event) {
    event.preventDefault();
    if (!field.value.trim() || submit.disabled) return;
    submit.disabled = true;
    try {
      const r = await api("/api/domains/add", {id: profile.id, group_id: group.id, domains: field.value});
      if (r.added.length) await reload();
      else result.textContent = r.existing ? "Уже в группе «" + r.existing + "»" : "Проверьте адрес";
    } finally { submit.disabled = false; }
  });
  const preview = makeDomainPreview(field, () => profile, () => group.name, false);
  form.append(field, submit, result, preview);
  head.append(add);
  if (typeof uiActionMenu === "function") {
    head.appendChild(uiActionMenu("Действия группы", [
      { label: "Удалить группу", danger: true, confirmText: "Подтвердить", onClick: doDeleteGroup },
    ]));
  } else {
    const del = el("button", "tiny", "Удалить группу");
    del.addEventListener("click", guarded(async function () {
      if (!confirm("Удалить группу «" + group.name + "» целиком? Доменов в ней: " +
                   group.domains.length)) return;
      await api("/api/groups/delete", { id: profile.id, group: group.id });
      await reload();
    }));
    head.appendChild(del);
  }
  box.append(head, form, domainUndoList(profile, group));
  const pinNote = typeof serversPinNote === "function" ? serversPinNote(profile, group) : null;
  if (pinNote) box.appendChild(pinNote);

  const collapseWrap = el("div", "group-collapse");
  const collapseInner = el("div", "group-collapse-inner");
  const chips = el("div", "chips");
  collapseInner.appendChild(chips);
  collapseWrap.appendChild(collapseInner);
  box.appendChild(collapseWrap);

  let filled = false;
  function fillChips() {
    if (filled) return;
    filled = true;
    shown.forEach(function (domain) {
      const chip = el("span", "chip");
      chip.appendChild(document.createTextNode(domain));
      const x = el("button", null, "×");
      x.title = "Убрать домен";
      x.addEventListener("click", guarded(async function () {
        if (x.disabled) return;
        x.disabled = true;
        try {
          const receipt = await api("/api/domains/remove", {id: profile.id, source: group.id, domain});
          rememberDomainUndo(receipt.token, profile, group, domain);
        } finally { x.disabled = false; }
        await reload();
      }));
      chip.appendChild(x);
      chips.appendChild(chip);
    });
  }
  box._expandFill = fillChips;
  if (!collapsed) fillChips();
  return box;
}

function renderProfiles() {

  const box = document.getElementById("profiles");
  box.innerHTML = "";
  if (!state.profiles.length) {
    const card = el("div", "card");
    card.appendChild(el("p", "empty",
      "Пока ни одной влески. Вставь ссылку vless:// в поле выше."));
    box.appendChild(card);
    return;
  }
  state.profiles.forEach(function (p) { box.appendChild(renderProfile(p)); });
  routesPaintServers();
}

function renderSuggested() {
  const box = document.getElementById("suggested");
  const list = document.getElementById("suggested-list");
  const target = document.getElementById("suggested-target");
  if (!state.suggested.length || !state.profiles.length) {
    box.classList.add("hidden");
    return;
  }
  box.classList.remove("hidden");
  list.innerHTML = "";
  state.suggested.forEach(function (d) { list.appendChild(el("span", "chip", d)); });
  target.innerHTML = "";
  state.profiles.forEach(function (p) {
    const o = el("option", null, p.name);
    o.value = p.id;
    target.appendChild(o);
  });
}

// Такая же кнопка, как в карточке zapret, но перерисовывает состояние
// целиком: привязка подписки меняет профили, а не службу.
function sButton(text, handler) {
  const b = el("button", null, text);
  b.addEventListener("click", async function () {
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "Работаю…";
    try {
      const r = await handler();
      if (r && r.message) say(r.message);
    } catch (e) {
      say(e.message, true);
    }
    b.disabled = false;
    b.textContent = old;
    await reload();
  });
  return b;
}

function renderLegacy() {
  // Показываем только когда прежняя установка реально мешает. Пока она
  // держит порты, все новые настройки собираются вхолостую - работает
  // старое ядро со старым конфигом, а человек видит «всё настроено».
  const box = document.getElementById("legacy");
  const info = state.legacy || {};
  if (!info.found) {
    box.classList.add("hidden");
    box.innerHTML = "";
    return;
  }
  box.innerHTML = "";
  box.classList.remove("hidden");
  box.appendChild(el("b", null, "Осталась прежняя установка"));
  box.appendChild(el("div", "hint", info.text));
  // Порт может держать и не ядро - такую программу перехват не гасит,
  // и кнопка, после которой ничего не меняется, только запутает.
  if (!info.can_takeover) return;
  const row = el("div", "row");
  row.appendChild(sButton("Забрать управление", async function () {
    if (!confirm("Снять задачу автозапуска прежней установки, погасить её ядро " +
                 "и поднять своё?\n\nПотребуется подтверждение администратора. " +
                 "Файлы прежней папки останутся на месте.")) return null;
    return await api("/api/legacy/takeover", {});
  }));
  row.appendChild(el("span", "hint",
    "Файлы прежней папки не трогаем - удалишь сам, когда убедишься."));
  box.appendChild(row);
}

function renderSubs() {
  const box = document.getElementById("sub-list");
  box.innerHTML = "";
  const list = state.subscriptions || [];
  if (!list.length) {
    box.appendChild(el("p", "empty",
      "Подписки нет. Без неё приложение работает по одной влеске, " +
      "но переключаться на живой сервер ему будет не на что."));
    return;
  }
  list.forEach(function (s) {
    const card = el("div", "subrow");

    const head = el("div", "subhead");
    head.appendChild(el("b", null, s.title || "Подписка"));
    head.appendChild(el("span", "badge", s.count + " серв."));
    card.appendChild(head);

    // Что именно показывать: сколько осталось и когда обновляли.
    // Трафик показываем только если продавец назвал лимит - иначе
    // «израсходовано 2138 ГБ» выглядит как приговор, хотя лимита нет.
    const u = s.userinfo || {};
    const facts = [];
    if (u.expire) {
      facts.push("до " + u.expire + (u.days_left >= 0 ? " (" + u.days_left + " дн.)" : ""));
    }
    if (u.total_gb) facts.push((u.used_gb || 0) + " из " + u.total_gb + " ГБ");
    else if (u.used_gb) facts.push(u.used_gb + " ГБ израсходовано");
    if (s.updated) facts.push("обновлено " + s.updated);
    if (facts.length) card.appendChild(el("div", "hint", facts.join(" · ")));

    // К какому профилю привязана
    const bound = (state.profiles || []).filter(function (p) { return p.sub_id === s.id; });
    const row = el("div", "row");
    const sel = el("select");
    const none = el("option", null, "— не привязана —");
    none.value = "";
    sel.appendChild(none);
    (state.profiles || []).forEach(function (p) {
      const o = el("option", null, p.name);
      o.value = p.id;
      if (bound.length && bound[0].id === p.id) o.selected = true;
      sel.appendChild(o);
    });
    row.appendChild(el("span", "label", "Профиль:"));
    row.appendChild(sel);
    row.appendChild(sButton("Привязать", async function () {
      // Сначала снимаем со всех, потом вешаем на выбранный: иначе одна
      // подписка осталась бы висеть на двух профилях сразу.
      for (const p of (state.profiles || [])) {
        if (p.sub_id === s.id && p.id !== sel.value) {
          await api("/api/sub/attach", { profile: p.id, id: "" });
        }
      }
      if (!sel.value) return { message: "Подписка отвязана" };
      return await api("/api/sub/attach", { profile: sel.value, id: s.id });
    }));
    row.appendChild(sButton("Обновить", async function () {
      return await api("/api/sub/update", { id: s.id });
    }));
    if (typeof uiInlineConfirm === "function") {
      const rmBtn = el("button", null, "Убрать");
      uiInlineConfirm(rmBtn, {
        label: "Подтвердить",
        onConfirm: guarded(async function () {
          const r = await api("/api/sub/remove", { id: s.id });
          if (r && r.message) say(r.message);
          await reload();
        }),
      });
      row.appendChild(rmBtn);
    } else {
      row.appendChild(sButton("Убрать", async function () {
        if (!confirm("Убрать подписку «" + (s.title || s.id) + "»?")) return null;
        return await api("/api/sub/remove", { id: s.id });
      }));
    }
    card.appendChild(row);

    if (typeof serversDecorateSub === "function") serversDecorateSub(card, s);

    if (s.names && s.names.length) {
      const chips = el("div", "chips");
      s.names.forEach(function (n, i) {
        const chip = el("span", "chip", n);
        const owner = serversBoundProfile(s);
        chip.dataset.serverFp = (s.fingerprints || [])[i] || "";
        chip.dataset.name = n;
        chip.dataset.subscription = s.id;
        chip.dataset.profile = owner ? owner.id : "";
        const check = (serversExt().checks || {})["sub:" + s.id];
        const row = check && check.rows.find(r => r.fp === chip.dataset.serverFp && r.name === n);
        chip.dataset.checked = row ? String(row.ok) : "";
        chip.dataset.checkedAt = row ? check.at : "";
        chip.dataset.ms = row && row.ms != null ? String(row.ms) : "";
        chip.tabIndex = 0;
        chip.setAttribute("role", "button");
        chip.setAttribute("aria-expanded", "false");
        chip.onclick = () => {
          const show = chip.dataset.showTime !== "1";
          chip.dataset.showTime = show ? "1" : "0";
          chip.setAttribute("aria-expanded", String(show));
          chip.textContent = show ? chip.title : n;
        };
        chip.onkeydown = e => {
          if (e.key === "Enter" || e.key === " ") { e.preventDefault(); chip.click(); }
        };
        chips.appendChild(chip);
      });
      card.appendChild(chips);
    }
    box.appendChild(card);
  });
}

async function reload() {
  state = await api("/api/state");
  if (!services.length) services = await api("/api/services");
  renderStatus();
  renderLegacy();
  renderSubs();
  routesPaintServers();
  if (typeof serversRenderImport === "function") serversRenderImport();
  renderProfiles();
  renderSuggested();
  document.dispatchEvent(new Event("profiles-loaded"));
}

document.getElementById("btn-mtu-check").addEventListener("click", async function () {
  const btn = document.getElementById("btn-mtu-check");
  const text = document.getElementById("mtu-text");
  const fix = document.getElementById("mtu-fix");
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "Меряю…";
  fix.classList.add("hidden");
  fix.innerHTML = "";
  try {
    const r = await api("/api/mtu/check", {});
    text.textContent = r.text;
    if (r.need_fix) {
      // Кнопку показываем только когда есть что чинить: предлагать
      // поменять MTU на исправной сети - верный способ его сломать.
      fix.classList.remove("hidden");
      fix.appendChild(el("span", "label",
        "Поставить адаптеру «" + r.interface + "» значение " + r.suggest + "?"));
      const go = el("button", "primary", "Исправить");
      go.addEventListener("click", async function () {
        go.disabled = true;
        go.textContent = "Работаю…";
        try {
          const res = await api("/api/mtu/apply",
            { index: r.index, value: r.suggest });
          say(res.message);
          text.textContent = res.message;
          fix.classList.add("hidden");
        } catch (e) {
          // Показываем ответ системы целиком: по нему видно, что не так
          // на чужой машине, а не гадаем по «не вышло»
          say(e.message, true);
          text.textContent = e.message;
          go.disabled = false;
          go.textContent = "Исправить";
        }
      });
      fix.appendChild(go);
      fix.appendChild(el("span", "hint",
        "Нужен администратор. Значение сохранится после перезагрузки."));
    }
  } catch (e) {
    text.textContent = "";
    say(e.message, true);
  }
  btn.disabled = false;
  btn.textContent = old;
});

document.getElementById("btn-sub-add").addEventListener("click", async function () {
  const field = document.getElementById("sub-url");
  const url = field.value.trim();
  if (!url) return;
  const btn = document.getElementById("btn-sub-add");
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "Тяну…";
  try {
    if (url.split(/\r?\n/).filter(line => line.trim()).every(line =>
      /^(vless|vmess|trojan|ss|hysteria2|hy2):\/\//i.test(line.trim()))) {
      const result = await api("/api/profiles/add", {links: url});
      const messages = [];
      if (result.added.length) messages.push("Добавлено: " + result.added.join(", "));
      if (result.errors.length) messages.push("Ошибок: " + result.errors.length);
      say(messages.join(". "), !result.added.length);
      if (!result.errors.length || result.added.length) field.value = "";
    } else {
      const profile = serversImportProfile();
      const result = /^https?:\/\/\S+$/i.test(url)
        ? await api("/api/sub/add", {url})
        : await api("/api/servers/import", {text: url, profile: profile ? profile.value : ""});
      say(result.message);
      field.value = "";
    }
    await reload();
  } catch (e) {
    say(e.message, true);
  }
  btn.disabled = false;
  btn.textContent = old;
});

document.getElementById("btn-check").addEventListener("click", async function () {
  const btn = document.getElementById("btn-check");
  btn.disabled = true;
  btn.classList.add("is-checking");
  btn.textContent = "Проверяю…";
  say("");
  try {
    checkResult = await api("/api/check", {});
    renderProfiles();
    // Итог словами, а не намёк: раньше здесь было «у живой влески он должен
    // отличаться», и по этой строке нельзя было понять, всё ли в порядке.
    const list = Object.keys(checkResult.profiles || {})
      .map(function (k) { return checkResult.profiles[k]; });
    // Считаем каждое состояние отдельно. Раньше «порт закрыт» не попадал
    // ни в живые, ни в проблемные, и выходило «Все влески живы: 0 из 1».
    const counts = { ok: 0, dead: 0, leak: 0, off: 0, other: 0 };
    list.forEach(function (r) {
      if (counts[r.state] === undefined) { counts.other += 1; }
      else { counts[r.state] += 1; }
    });
    const problems = counts.dead + counts.leak + counts.off + counts.other;

    let text;
    if (!list.length) {
      text = "Проверять нечего: ни одной влески с доменами";
    } else if (!problems) {
      text = list.length === 1 ? "Влеска живая" : "Все влески живы, " + list.length;
    } else {
      const parts = [];
      if (counts.ok) parts.push("живых " + counts.ok);
      if (counts.dead) parts.push("не отвечают " + counts.dead);
      if (counts.leak) parts.push("трафик мимо туннеля у " + counts.leak);
      if (counts.off) parts.push("порт закрыт у " + counts.off + " - примени настройки");
      if (counts.other) parts.push("непонятное состояние у " + counts.other);
      text = "Проверено влесок " + list.length + ": " + parts.join(", ");
    }
    text += ". IP провайдера без туннеля: " + (checkResult.direct || "не определился");
    say(text, problems > 0);
  } catch (e) {
    say(e.message, true);
  }
  btn.disabled = false;
  btn.classList.remove("is-checking");
  btn.textContent = "Проверить все";
});

// Подпись кнопки не меняется ни до, ни после нажатия; само применение - routes.js
document.getElementById("btn-apply").addEventListener("click", function () {
  routesApplyNow();
});

document.getElementById("btn-suggested").addEventListener("click", guarded(async function () {
  const target = document.getElementById("suggested-target").value;
  await api("/api/domains/add", { id: target, domains: state.suggested.join("\n") });
  await reload();
  say("Домены привязаны");
}));

reload().catch(function (e) { say(e.message, true); });

// ---- блок zapret ----

let zapret = null;

function zKV(box, key, value, cls) {
  box.appendChild(el("span", "k", key));
  box.appendChild(el("span", "v " + (cls || ""), value));
}

function renderZapret() {
  const box = document.getElementById("zapret-status");
  box.innerHTML = "";
  const z = zapret;
  if (!z) { box.textContent = "Состояние не прочиталось"; return; }

  if (!z.folder) {
    zKV(box, "Установлен", "нет", "bad");
  } else {
    zKV(box, "Служба", z.service, z.service === "работает" ? "ok" : "bad");
    const zv = versionInfo && versionInfo.zapret ? versionInfo.zapret : null;
    zKV(box, "Версия", (z.version || "неизвестна") +
        (zv && zv.latest ? (zv.outdated ? "  (доступна " + zv.latest + ")"
                                        : "  (новее нет)") : ""),
        zv && zv.outdated ? "warn" : "");
    zKV(box, "Папка приложения", z.folder);
    // Служба может работать из другой папки - например из Downloads,
    // куда её когда-то распаковали руками. Установка пойдёт из нашей.
    if (!z.same_folder && z.service_folder) {
      zKV(box, "Служба работает из", z.service_folder, "warn");
      zKV(box, "", "«Установить службу» переставит её на папку приложения", "warn");
    }

    zKV(box, "Стратегия", z.strategy || "неизвестна");
    // Метка меняется сразу, а служба помнит старое до переустановки -
    // поэтому показываем оба состояния, иначе непонятно, почему не работает.
    const modes = { off: "выключен", all: "TCP и UDP", tcp: "только TCP", udp: "только UDP" };
    zKV(box, "Game Filter (метка)", modes[z.game_filter] || z.game_filter);
    zKV(box, "Game Filter в службе",
        z.game_filter_applied ? "включён" : "выключен",
        z.game_filter_applied === (z.game_filter !== "off") ? "ok" : "warn");
    if (z.game_filter_applied !== (z.game_filter !== "off")) {
      zKV(box, "", "метка и служба разошлись - переустанови службу", "warn");
    }
  }
  renderZapretControls();
}

function zButton(text, handler) {
  const b = el("button", null, text);
  b.addEventListener("click", async function () {
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "Работаю…";
    try {
      const r = await handler();
      if (r && r.message) say(r.message);
    } catch (e) {
      say(e.message, true);
    }
    b.disabled = false;
    b.textContent = old;
    // Версии перечитываем тоже. Раньше обновляли только состояние
    // службы: zapret уже стоял свежий, а кнопка «Обновить до 1.10.3»
    // и пометка «доступна 1.10.3» оставались от прошлой загрузки -
    // выглядело так, будто обновление не прошло.
    await loadVersions();
    await loadZapret();
  });
  return b;
}

function renderZapretControls() {
  const box = document.getElementById("zapret-controls");
  box.innerHTML = "";
  const z = zapret;

  const top = el("div", "zrow");
  top.appendChild(zButton("Проверить обновление", async function () {
    const r = await api("/api/zapret/latest", {});
    return { message: "На GitHub " + r.tag + ", установлено " + (r.installed || "ничего") };
  }));
  if (!z.folder) {
    // Первый раз ставим из вшитого архива: работает и без интернета
    top.appendChild(zButton("Поставить из сборки", async function () {
      return await api("/api/zapret/bundle", {});
    }));
  }
  const zapretOld = versionInfo && versionInfo.zapret && versionInfo.zapret.outdated;
  if (!z.folder || zapretOld) {
  top.appendChild(zButton(z.folder ? ("Обновить до " + versionInfo.zapret.latest)
                                   : "Скачать с GitHub", async function () {
    // При обновлении на месте служба снимается и возвращается: иначе
    // распаковка упирается в заблокированный winws.exe
    return await api(z.folder ? "/api/zapret/update" : "/api/zapret/install", {});
  }));
  }
  if (z.folder) {
    // Свой перебор, а не родной blockcheck: тот в конце переустанавливает
    // службу сам и затирает выбор панели. Здесь замер и установка
    // победителя идут внутри одного запроса прав, и ставится ровно та
    // стратегия, которая только что открыла закрытые сайты на этой машине.
    top.appendChild(zButton("Подобрать стратегию", async function () {
      if (!confirm("Перебрать все стратегии и поставить лучшую?\n\n" +
                   "Проверка та же, что в официальном тесте zapret, плюс второй " +
                   "круг для равных. Займёт 3-5 минут. На это время служба zapret " +
                   "снимается, Discord и YouTube будут без обхода.")) return null;
      // Свой fetch, а не api(): таблицу надо показать и когда подбор
      // ничего не нашёл - именно она объясняет, почему не нашёл.
      const resp = await fetch("/api/zapret/autopick", {
        method: "POST",
        headers: postHeaders(),
        body: "{}"
      });
      const data = await resp.json();
      reloadIfStale(resp, data);
      showReport(data.report);
      if (!resp.ok) throw new Error(data.error || "Подбор не удался");
      return data;
    }));
    // Кнопки «поставить лучшую по официальному тесту» здесь больше нет:
    // при равном счёте тот называет лучшей случайную из равных, и она
    // спорила бы с подбором выше. Сам тест открывается кнопкой ниже.
    top.appendChild(zButton("Открыть проверку вручную", async function () {
      return await api("/api/zapret/tests", {});
    }));
    top.appendChild(zButton("Открыть меню zapret", async function () {
      return await api("/api/zapret/manager", {});
    }));
  }
  box.appendChild(top);

  if (!z.folder) return;

  const sRow = el("div", "zrow");
  sRow.appendChild(el("span", "label", "Стратегия:"));
  const sel = el("select");
  z.strategies.forEach(function (name) {
    const o = el("option", null, name.replace(/\.bat$/, ""));
    o.value = name;
    if (z.strategy && name.replace(/\.bat$/, "") === z.strategy) o.selected = true;
    sel.appendChild(o);
  });
  sRow.appendChild(sel);
  sRow.appendChild(zButton("Установить службу", async function () {
    return await api("/api/zapret/service", { do: "install", strategy: sel.value });
  }));
  if (typeof uiInlineConfirm === "function") {
    const delSvc = el("button", null, "Удалить службу");
    uiInlineConfirm(delSvc, {
      label: "Подтвердить",
      onConfirm: guarded(async function () {
        const r = await api("/api/zapret/service", { do: "remove" });
        if (r && r.message) say(r.message);
        await loadVersions();
        await loadZapret();
      }),
    });
    sRow.appendChild(delSvc);
  } else {
    sRow.appendChild(zButton("Удалить службу", async function () {
      if (!confirm("Удалить службу zapret? Discord и YouTube снова упрутся в блокировки.")) {
        return null;
      }
      return await api("/api/zapret/service", { do: "remove" });
    }));
  }
  box.appendChild(sRow);

  const gRow = el("div", "zrow");
  gRow.appendChild(el("span", "label", "Game Filter:"));
  const gsel = el("select");
  [["off", "Выключен"], ["all", "TCP и UDP"], ["tcp", "Только TCP"], ["udp", "Только UDP"]]
    .forEach(function (pair) {
      const o = el("option", null, pair[1]);
      o.value = pair[0];
      if (z.game_filter === pair[0]) o.selected = true;
      gsel.appendChild(o);
    });
  gRow.appendChild(gsel);
  gRow.appendChild(zButton("Записать режим", async function () {
    return await api("/api/zapret/gamefilter", { mode: gsel.value });
  }));
  gRow.appendChild(el("span", "label", "после смены нужна переустановка службы"));
  box.appendChild(gRow);
}

async function loadZapret() {
  try {
    zapret = await api("/api/zapret");
  } catch (e) {
    zapret = null;
  }
  renderZapret();
}

loadZapret();

// ---- связь с фоновым сервером ----
// Сервер живёт, пока открыта вкладка. Раз в пять секунд говорим ему,
// что мы здесь; при закрытии отправляем прощание. Без этого фоновый
// процесс висел бы после закрытия браузера, а окна у него нет.
setInterval(function () {
  fetch("/api/ping").catch(function () {});
}, 5000);
fetch("/api/ping").catch(function () {});

window.addEventListener("pagehide", function () {
  if (navigator.sendBeacon) {
    // sendBeacon не умеет заголовки - ключ едет в адресе
    navigator.sendBeacon("/api/bye?t=" + encodeURIComponent(TOKEN),
                         new Blob(["{}"], { type: "application/json" }));
  }
});

// ---- установка и удаление ----

let installState = null;
let versionInfo = null;

function checkItem(list, ok, text) {
  const li = el("li", ok ? "yes" : "no");
  li.appendChild(el("span", "mark", ok ? "✓" : "✕"));
  li.appendChild(document.createTextNode(text));
  list.appendChild(li);
}

function renderInstall() {
  const box = document.getElementById("setup");
  const s = installState;
  box.innerHTML = "";
  if (!s) { box.textContent = "Состояние установки не прочиталось"; return; }
  box.className = "card setup" + (s.ready ? " ready" : "");

  const line = el("div", "setup-line");
  if (s.disabled) {
    // Выключенное приложение - не «недонастроенное»: кнопка настройки
    // здесь включила бы его в обход «Включить», и то наполовину.
    box.appendChild(line);
    line.appendChild(el("h2", "grow", "Приложение отключено"));
    const drop = el("button", "danger", "Удалить приложение");
    drop.addEventListener("click", askUninstall);
    line.appendChild(drop);
    box.appendChild(el("p", "hint",
      "Туннель, системный прокси и zapret выключены, из автозагрузки ядро убрано. " +
      "Профили, подписки и настройки на месте - кнопка «Включить» вверху вернёт всё как было."));
    return;
  }
  if (s.ready) {
    line.appendChild(el("h2", "grow", "Всё настроено и переживёт перезагрузку"));
  } else {
    line.appendChild(el("h2", "grow", "Настройка не закончена"));
    const btn = el("button", "primary", "Настроить автозапуск");
    btn.addEventListener("click", async function () {
      btn.disabled = true;
      btn.textContent = "Настраиваю, это может занять пару минут…";
      try {
        const wantShortcut = confirm(
          "Создать ярлык в меню «Пуск»?\n\n" +
          "Называться будет «Zapret++» и найдётся по запросу в меню «Пуск».");
        const r = await api("/api/setup", { shortcut: wantShortcut });
        say(r.message);
        setTimeout(function () { say("Настройки прокси изменились. Закрой браузер полностью и открой заново: он держит прокси в памяти, а закрытие окна его не выключает - проверь значок возле часов, в трее он часто остаётся."); }, 2500);
      } catch (e) {
        say(e.message, true);
      }
      btn.disabled = false;
      btn.textContent = "Настроить автозапуск";
      await loadInstall();
      await reload();
    });
    line.appendChild(btn);
  }

  if (!s.proxy_ok) {
    // Системный прокси иногда сбрасывается сам: Windows восстанавливает
    // старые настройки из блоба. Чинится без прав администратора.
    const fix = el("button", "primary", "Починить прокси");
    fix.title = "Вернуть системный прокси на туннель";
    fix.addEventListener("click", async function () {
      fix.disabled = true;
      const was = fix.textContent;
      fix.textContent = "Чиню…";
      try {
        const r = await api("/api/proxy/fix", {});
        say(r.message + ". " + "Настройки прокси изменились. Закрой браузер полностью и открой заново: он держит прокси в памяти, а закрытие окна его не выключает - проверь значок возле часов, в трее он часто остаётся.".slice(31));
      } catch (e) {
        say(e.message, true);
      }
      fix.disabled = false;
      fix.textContent = was;
      await loadInstall();
    });
    line.appendChild(fix);
  }

  if (!s.core_ok && s.bundle_core) {
    const put = el("button", "primary", "Поставить ядро из сборки");
    put.title = "Без интернета: архив уже внутри программы";
    put.addEventListener("click", async function () {
      put.disabled = true;
      const was = put.textContent;
      put.textContent = "Разворачиваю…";
      try {
        const r = await api("/api/core/bundle", {});
        say(r.message);
      } catch (e) {
        say(e.message, true);
      }
      put.disabled = false;
      put.textContent = was;
      await loadInstall();
    });
    line.appendChild(put);
  }

  const coreOld = versionInfo && versionInfo.core && versionInfo.core.outdated;
  if (s.core_ok && coreOld) {
    // Кнопку показываем, только когда новое действительно новее:
    // ядро из Happ бывает свежее официального релиза.
    const upd = el("button", null,
      "Обновить ядро до " + versionInfo.core.latest);
    upd.title = "Скачать свежий Xray с GitHub";
    upd.addEventListener("click", async function () {
      upd.disabled = true;
      const was = upd.textContent;
      upd.textContent = "Качаю…";
      try {
        const r = await api("/api/core/update", {});
        say(r.message);
      } catch (e) {
        say(e.message, true);
      }
      upd.disabled = false;
      upd.textContent = was;
      await loadInstall();
    });
    line.appendChild(upd);
  }

  const del = el("button", "danger", "Удалить приложение");
  del.addEventListener("click", askUninstall);
  line.appendChild(del);
  box.appendChild(line);

  const list = el("ul", "checklist");
  const v = versionInfo || {};
  const coreLine = (v.core && v.core.latest)
    ? (v.core.outdated
        ? "  (установлено " + v.core.installed + ", доступно " + v.core.latest + ")"
        : "  (версия " + (v.core.installed || "?") + ", новее нет)")
    : "";
  checkItem(list, s.core_ok, "Ядро Xray и базы geoip/geosite на месте" + coreLine +
    (!s.core_ok && s.bundle_core ? " - есть внутри сборки, поставится без интернета" : ""));
  checkItem(list, s.ports_ok, "Порты туннеля открыты");
  checkItem(list, s.system_ok, "Ядро в автозагрузке - поднимется само после перезагрузки");
  checkItem(list, s.proxy_ok, "Системный прокси: " + (s.proxy_now || "не задан") +
                              (s.pac_in_blob ? " (в настройках остался PAC)" : ""));
  checkItem(list, s.env_ok, "Переменные окружения: " + (s.env_now || "не заданы"));
  box.appendChild(list);

  if (!s.ready) {
    box.appendChild(el("p", "hint",
      "«Настроить автозапуск» при необходимости скачает ядро Xray с GitHub, " +
      "поставит его в автозагрузку, добавит папку " +
      s.xray_dir + " в исключения Defender и пропишет системный прокси. " +
      "Понадобится подтверждение администратора, один раз. " +
      "Если ядра ещё нет, загрузка занимает несколько минут - окно в это время молчит."));
  }
}

// askUninstall() - в system.js (одно окно с галочками)

async function loadVersions() {
  try {
    versionInfo = await api("/api/versions");
  } catch (e) {
    versionInfo = null;
  }
}

async function loadInstall() {
  await loadVersions();
  try {
    installState = await api("/api/install");
  } catch (e) {
    installState = null;
  }
  renderInstall();
}

loadInstall();

// ---- полоса долгих операций ----
// Сервер держит состояние сам, окно только опрашивает. Так полоса
// переживает перезагрузку вкладки и показывает то, что происходит
// на самом деле, а не догадки интерфейса.

function mb(bytes) {
  return (bytes / 1048576).toFixed(1) + " МБ";
}

function renderProgress(p) {
  const box = document.getElementById("progress");
  if (!p || !p.active) {
    box.classList.add("hidden");
    if (typeof uiUpdateProgress === "function") uiUpdateProgress(null, false);
    return;
  }
  box.classList.remove("hidden");
  box.querySelector(".progress-title").textContent = p.title || "Работаю…";
  const fill = box.querySelector(".progress-fill");
  const note = box.querySelector(".progress-note");
  if (p.total > 0 && p.unit === "count") {
    // Счёт шагов, а не байты: у подбора стратегии «12 из 22» понятно,
    // а «0.0 МБ из 0.0 МБ» - нет.
    const percent = Math.min(100, Math.round(p.done * 100 / p.total));
    fill.classList.remove("unknown");
    fill.style.width = percent + "%";
    note.textContent = p.text || (p.done + " из " + p.total);
    if (typeof uiUpdateProgress === "function") uiUpdateProgress(percent, true);
  } else if (p.total > 0) {
    const percent = Math.min(100, Math.round(p.done * 100 / p.total));
    fill.classList.remove("unknown");
    fill.style.width = percent + "%";
    note.textContent = mb(p.done) + " из " + mb(p.total) + "  ·  " + percent + "%";
    if (typeof uiUpdateProgress === "function") uiUpdateProgress(percent, true);
  } else {
    // размер неизвестен - показываем бегущую полосу и сколько уже пришло
    fill.classList.add("unknown");
    fill.style.width = "";
    note.textContent = p.done ? mb(p.done) : (p.text || "идёт работа");
    if (typeof uiUpdateProgress === "function") uiUpdateProgress(null, true);
  }
}

setInterval(function () {
  fetch("/api/progress")
    .then(function (r) { return r.json(); })
    .then(renderProgress)
    .catch(function () {});
}, 900);

// ---- подключение Telegram одной кнопкой ----
// Тот же приём, что был у MTProto-ссылок: Telegram сам понимает tg://socks
// и показывает своё окно «включить прокси?». Порт берём из настроек -
// он мог быть изменён.
document.getElementById("btn-telegram").addEventListener("click", function () {
  if (!state) return;
  const port = state.socks_port;
  const link = "tg://socks?server=127.0.0.1&port=" + port;
  say("Открываю Telegram: SOCKS5 127.0.0.1:" + port +
      ". Подтверди в его окне «Включить прокси». Если Telegram не открылся - " +
      "он не установлен или не связан со ссылками tg://");
  window.location.href = link;
});

// ---- отключить и включить ----
// Отключить - не удалить: гаснут туннель, прокси и zapret, а профили,
// подписки и настройки остаются. Удаление - в «Системе», как и было.

function renderPower() {
  const btn = document.getElementById("btn-power");
  const off = !!(state && state.disabled);
  if (!btn.disabled) {
    btn.textContent = off ? "Включить" : "Отключить";
    btn.className = off ? "primary" : "danger";
  }
  btn.title = off ? "Вернуть туннель, системный прокси и zapret"
                  : "Выключить туннель, прокси и zapret, ничего не удаляя";
  // Проверять влески и подключать Telegram к выключенному туннелю незачем
  ["btn-check", "btn-telegram"].forEach(function (id) {
    document.getElementById(id).classList.toggle("hidden", off);
  });
}

document.getElementById("btn-power").addEventListener("click", async function () {
  const btn = document.getElementById("btn-power");
  const turnOn = !!(state && state.disabled);
  const powerMsg =
    "Остановятся туннель и zapret, выключится системный прокси, ядро уйдёт " +
    "из автозагрузки. Ничего не удаляется: профили, подписки и настройки " +
    "останутся, «Включить» вернёт всё как было.\n\n" +
    "Если Telegram подключён к прокси приложения, выключи прокси и в нём - " +
    "иначе он не соединится.\n\n" +
    "Для zapret понадобится подтверждение администратора.";
  if (!turnOn) {
    const ok = typeof uiConfirmDialog === "function"
      ? await uiConfirmDialog("Отключить приложение", powerMsg, "Отключить", true)
      : confirm("Отключить приложение?\n\n" + powerMsg);
    if (!ok) return;
  }
  btn.disabled = true;
  btn.textContent = turnOn ? "Включаю…" : "Отключаю…";
  try {
    const r = await api("/api/power", { on: turnOn });
    say(r.message + (turnOn ? "" :
      ". Если какой-то сайт теперь не открывается - перезапусти браузер: " +
      "он мог запомнить прокси."));
  } catch (e) {
    say(e.message, true);
  }
  btn.disabled = false;
  await reload();
  await loadInstall();
  await loadZapret();
});

// ---- обновление самого приложения ----
// Кнопка в шапке появляется, только когда на GitHub есть версия новее.
// Сервер ходит в сеть не чаще раза в шесть часов, окно лишь спрашивает.

let updateInfo = null;

function renderUpdate() {
  const btn = document.getElementById("btn-update");
  const text = document.getElementById("upd-text");
  const u = updateInfo || {};
  const show = !!(u.available && u.can_apply);
  if (!btn.disabled) {
    btn.classList.toggle("hidden", !show);
    if (show) btn.textContent = "Обновить до " + u.latest;
  }
  if (show) {
    btn.title = "Сейчас " + u.current + ". Скачается " + (u.asset || "новая версия") +
                (u.size ? ", " + mb(u.size) : "");
  }
  if (!text) return;
  let line = "Установлена версия " + (u.current || (state && state.version) || "?");
  if (u.error) line += ". Проверить обновление не вышло: " + u.error;
  else if (u.available) line += ", на GitHub есть " + u.latest;
  else if (u.latest) line += " - это последняя";
  else if (u.checking) line += ". Проверяю GitHub…";
  if (u.available && !u.can_apply) line += " (панель запущена из исходников - обнови через git pull)";
  text.textContent = line + ".";
}

async function loadUpdate() {
  try {
    updateInfo = await api("/api/update");
  } catch (e) {
    return;
  }
  renderUpdate();
}

// Ждём, пока на порту заговорит новая версия, и перезагружаем вкладку
function waitForVersion(from) {
  const started = Date.now();
  const timer = setInterval(async function () {
    try {
      const r = await fetch("/api/state");
      const s = await r.json();
      if (s.version && s.version !== from) {
        clearInterval(timer);
        location.reload();
        return;
      }
    } catch (e) {
      /* старая панель уже погашена, новая ещё поднимается */
    }
    if (Date.now() - started > 90000) {
      clearInterval(timer);
      updateSay("Новая версия не отозвалась за полторы минуты. Файл уже лежит рядом " +
                "со старым: закрой панель через значок в трее («Выйти») и запусти " +
                "новый файл сам.", true);
      renderUpdate();
    }
  }, 1500);
}

document.getElementById("btn-update").addEventListener("click", async function () {
  const btn = document.getElementById("btn-update");
  const u = updateInfo || {};
  if (!confirm("Обновить Zapret++ до " + u.latest + "?\n\n" +
               "Скачается новая версия" + (u.size ? " (" + mb(u.size) + ")" : "") +
               ", панель перезапустится сама. Туннель и zapret при этом " +
               "не прерываются.")) return;
  const from = state ? state.version : u.current;
  btn.disabled = true;
  btn.textContent = "Скачиваю…";
  updateSay("Скачиваю Zapret++ " + (u.latest || "") + ". Это может занять минуту, " +
            "вкладку не закрывай.");
  try {
    const r = await api("/api/update/apply", {});
    updateSay(r.message + "…");
  } catch (e) {
    // Обрыв связи - не обязательно ошибка: новая панель могла погасить
    // старую раньше, чем та успела ответить.
    if (!(e instanceof TypeError)) {
      updateSay(e.message, true);
      btn.disabled = false;
      renderUpdate();
      return;
    }
  }
  btn.textContent = "Перезапускаюсь…";
  updateSay("Новая версия скачана, жду, пока она займёт место старой (до полутора минут)…");
  waitForVersion(from);
});

document.getElementById("btn-upd-check").addEventListener("click", async function () {
  const btn = document.getElementById("btn-upd-check");
  btn.disabled = true;
  const was = btn.textContent;
  btn.textContent = "Проверяю…";
  try {
    updateInfo = await api("/api/update/check", {});
    renderUpdate();
    if (!updateInfo.error) {
      say(updateInfo.available ? "Доступна версия " + updateInfo.latest +
                                 " - кнопка обновления появилась вверху"
                               : "Стоит последняя версия " + updateInfo.current);
    }
  } catch (e) {
    say(e.message, true);
  }
  btn.disabled = false;
  btn.textContent = was;
});

loadUpdate();
// Первая проверка идёт в фоне при запуске панели - спросим ещё раз,
// когда она наверняка закончится, а дальше раз в десять минут.
setTimeout(loadUpdate, 15000);
setInterval(loadUpdate, 600000);

// ---- звонки через туннель ----
// Сервер описывает состояние фактами: включено ли, есть ли адаптер и
// маршрут, что пишет ядро звонков. Здесь это переводится в слова.

let callsInfo = null;

function renderCalls() {
  const btn = document.getElementById("btn-calls");
  const text = document.getElementById("calls-text");
  const c = callsInfo;
  if (!c) { text.textContent = "Состояние не прочиталось"; return; }
  if (!btn.disabled) {
    btn.textContent = c.enabled ? "Выключить" : "Включить";
    btn.className = c.enabled ? "ghost" : "primary";
  }
  let line;
  if (!c.enabled) {
    line = "Выключено: звук и видео FaceTime идут напрямую.";
  } else if (c.mode === "on" && c.routed) {
    line = "Работает: трафик к сетям Apple, включая звук и видео, идёт через профиль «" +
           c.profile + "».";
  } else if (c.mode === "wait") {
    line = "Включено, но основное ядро не отвечает - пока приложение выключено, " +
           "звонки идут напрямую, как без этой функции.";
  } else if (c.mode === "error") {
    line = "Ядро звонков не смогло создать адаптер. Выключи и включи снова; " +
           "если не поможет - перезагрузи компьютер.";
  } else {
    line = "Включено, но ядро звонков не запущено - перезагрузи компьютер " +
           "или выключи и включи функцию.";
  }
  text.textContent = line;
}

async function loadCalls() {
  try {
    callsInfo = await api("/api/calls");
  } catch (e) {
    callsInfo = null;
  }
  renderCalls();
}

document.getElementById("btn-calls").addEventListener("click", async function () {
  const btn = document.getElementById("btn-calls");
  const on = !(callsInfo && callsInfo.enabled);
  if (on && !confirm(
      "Включить звонки через туннель?\n\n" +
      "Будет создан виртуальный сетевой адаптер, и весь трафик к сетям Apple " +
      "(FaceTime, iCloud, пуши) пойдёт через туннель. Остальной трафик не " +
      "изменится.\n\nПонадобится подтверждение администратора.")) return;
  btn.disabled = true;
  btn.textContent = on ? "Включаю…" : "Выключаю…";
  try {
    const r = await api("/api/calls", { on: on });
    say(r.message);
  } catch (e) {
    say(e.message, true);
  }
  btn.disabled = false;
  await loadCalls();
  await reload();
});

loadCalls();
setInterval(function () { if (!document.hidden) loadCalls(); }, 30000);

// ---- состояние обновляется само ----
// Раньше строка статуса рисовалась один раз при загрузке, и надпись
// «остался PAC» висела даже после того, как панель всё починила.
// Обновляем только шапку и список проверок: карточки не трогаем,
// чтобы не сбрасывать наполовину введённый домен.
async function refreshStatus() {
  if (document.hidden) return;   // вкладка не на виду - сервер зря не дёргаем
  try {
    state = await api("/api/state");
    renderStatus();
    renderLegacy();
    installState = await api("/api/install");
    renderInstall();
  } catch (e) {
    /* панель могла закрыться - молчим */
  }
}
setInterval(refreshStatus, 20000);

// ---- исключение из Defender ----
document.getElementById("btn-defender").addEventListener("click", async function () {
  const btn = this;
  const text = document.getElementById("defender-text");
  btn.disabled = true;
  text.textContent = "Жду подтверждения прав администратора…";
  try {
    const r = await api("/api/defender/exclude", {});
    text.textContent = r.message;
  } catch (e) {
    text.textContent = e.message;
  }
  btn.disabled = false;
});

// ---- интернет пропал или сломалось приложение ----
// Проверка идёт в обход приложения (см. server.net_status): плашка
// появляется, только когда что-то не так, и говорит, чья это вина.
async function refreshNet() {
  if (document.hidden) return;
  const bar = document.getElementById("netbar");
  try {
    const n = await api("/api/net");
    bar.innerHTML = "";
    bar.className = "netbar " + n.state;
    if (n.state === "ok") {
      bar.classList.add("hidden");
      return;
    }
    const title = n.state === "provider"
      ? "Нет интернета" + (n.down_sec >= 60
          ? " уже " + Math.round(n.down_sec / 60) + " мин" : "")
      : "Сломалось приложение";
    bar.appendChild(el("b", null, title));
    bar.appendChild(el("span", null, n.text));
  } catch (e) {
    /* панель могла закрыться - молчим */
  }
}
refreshNet();
setInterval(refreshNet, 10000);

// Возвращаем вкладку, на которой человек был в прошлый раз.
try {
  const saved = localStorage.getItem("tab");
  if (saved && document.querySelector('.tab[data-tab="' + saved + '"]')) {
    showTab(saved);
  }
} catch (e) { /* localStorage может быть недоступен */ }


// ---- ярлык в меню «Пуск» ----
async function shortcutStatus(say_) {
  const out = document.getElementById("shortcut-text");
  if (!out) return;
  try {
    const r = await api("/api/system/shortcut", { do: "status" });
    out.textContent = r.exists
      ? (r.same ? "Ярлык есть и ведёт на эту копию программы."
                : "Ярлык есть, но ведёт на другой файл: " + r.target)
      : "Ярлыка в меню «Пуск» нет.";
    document.getElementById("btn-shortcut").textContent =
      r.exists && !r.same ? "Перенаправить ярлык сюда" : "Создать ярлык в меню «Пуск»";
    if (say_) say(out.textContent);
  } catch (e) {
    out.textContent = e.message;
  }
}

document.getElementById("btn-shortcut").addEventListener("click", async function () {
  const btn = document.getElementById("btn-shortcut");
  btn.disabled = true;
  try {
    const r = await api("/api/system/shortcut", { do: "create" });
    say(r.message);
  } catch (e) {
    say(e.message, true);
  }
  btn.disabled = false;
  await shortcutStatus(false);
});

shortcutStatus(false);
