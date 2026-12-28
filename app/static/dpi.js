// Вкладка «Обход DPI», вторая часть (Группа 2): слежение за сайтами и
// предложение подбора, автоподбор, игровой фильтр одним действием, свои
// списки zapret, суточная проверка обновления, история подборов.
// Грузится после app.js: пользуется api(), el(), say() оттуда.
// Данные - только через /api/dpi/*, опрос не запускает процессов на сервере.

let dpiState = null;
let dpiBusy = false;

function dpiAgo(ts) {
  if (!ts) return "ещё не было";
  const m = Math.round((Date.now() / 1000 - ts) / 60);
  if (m < 1) return "только что";
  if (m < 90) return m + " мин назад";
  if (m < 36 * 60) return Math.round(m / 60) + " ч назад";
  return Math.round(m / 1440) + " дн назад";
}

function dpiButton(text, handler, cls) {
  const b = el("button", cls || null, text);
  b.addEventListener("click", async function () {
    if (dpiBusy) return;
    dpiBusy = true;
    const old = b.textContent;
    b.disabled = true;
    b.textContent = "Работаю…";
    try {
      const r = await handler();
      if (r && r.message) say(r.message);
    } catch (e) {
      say((e && e.message) || String(e), true);
    }
    dpiBusy = false;
    b.disabled = false;
    b.textContent = old;
    await dpiLoad();
    if (typeof loadZapret === "function") await loadZapret();
  });
  return b;
}

// Подбор запускаем тем же маршрутом, что и кнопка «Подобрать стратегию»
async function dpiPickNow() {
  if (!confirm("Подобрать стратегию заново?\n\nПонадобится подтверждение администратора. " +
               "Займёт 3-5 минут, служба zapret на это время снимается. " +
               "Если ничего лучше не найдётся, вернётся прежняя стратегия.")) return null;
  const resp = await fetch("/api/zapret/autopick", {
    method: "POST", headers: postHeaders(), body: "{}"
  });
  const data = await resp.json();
  reloadIfStale(resp, data);
  if (typeof showReport === "function") showReport(data.report);
  if (!resp.ok) throw new Error(data.error || "Подбор не удался");
  return data;
}

function dpiRenderBanners(box, s) {
  if (s.pending) {
    const b = el("div", "dpi-banner");
    b.appendChild(el("b", null, "Нужен новый подбор стратегии"));
    b.appendChild(el("div", "hint", s.pending.text || ""));
    const row = el("div", "row");
    row.appendChild(dpiButton("Подобрать сейчас", dpiPickNow));
    b.appendChild(row);
    box.appendChild(b);
  }
  if (s.game && s.game.needs_reinstall) {
    const b = el("div", "dpi-banner");
    b.appendChild(el("b", null, "Игровой фильтр: служба ещё со старым режимом"));
    b.appendChild(el("div", "hint", "Режим «" + dpiModeName(s.game.mode) +
      "» записан, но служба работает по-старому. Переустановка занимает секунды " +
      "и просит подтверждение администратора."));
    const row = el("div", "row");
    row.appendChild(dpiButton("Переустановить службу", function () {
      return api("/api/dpi/reinstall", {});
    }));
    b.appendChild(row);
    box.appendChild(b);
  }
  if (s.update && s.update.outdated) {
    const b = el("div", "dpi-banner");
    b.appendChild(el("b", null, "Вышла новая версия zapret: " + s.update.latest));
    b.appendChild(el("div", "hint", "Стоит " + (s.update.installed || "?") +
      ". Кнопка «Обновить» выше обновит на месте, служба вернётся сама."));
    box.appendChild(b);
  }
}

function dpiModeName(m) {
  return { off: "выключен", all: "TCP и UDP", tcp: "только TCP", udp: "только UDP" }[m] || m;
}

function dpiRenderHealth(box, s) {
  const h = s.health || {};
  const names = { good: "всё открывается", suspect: "что-то не открывается, перепроверю",
                  degraded: "не открывается", offline: "нет связи (проверка не засчитана)",
                  "no-service": "служба не работает", skip: "нечего проверять" };
  const line = el("div", "dpi-line");
  line.appendChild(el("span", null, "Слежение за сайтами: " +
    (h.status ? names[h.status] || h.status : "проверки ещё не было") +
    (h.total ? " (" + h.ok + " из " + h.total + ")" : "") +
    ", " + dpiAgo(h.checked_at)));
  line.appendChild(dpiButton("Проверить сейчас", function () {
    return api("/api/dpi/check-now", {});
  }, "ghost"));
  box.appendChild(line);

  const auto = el("label", "dpi-line");
  const cb = el("input");
  cb.type = "checkbox";
  cb.checked = !!(s.settings && s.settings.auto_pick);
  cb.addEventListener("change", async function () {
    try {
      await api("/api/dpi/settings", { auto_pick: cb.checked });
      say(cb.checked ? "Автоподбор включён" : "Автоподбор выключен");
    } catch (e) { say(e.message, true); }
    await dpiLoad();
  });
  auto.appendChild(cb);
  auto.appendChild(el("span", null, "Подбирать стратегию автоматически, когда сайты перестают открываться"));
  box.appendChild(auto);
  box.appendChild(el("div", "hint", s.admin
    ? "Панель запущена с правами администратора: автоподбор сработает сам, не чаще раза в сутки. " +
      "Прежняя стратегия вернётся, если лучшей не нашлось."
    : "Панель запущена без прав администратора, поэтому сама подбор не начнёт: придёт " +
      "уведомление и появится кнопка. Подтверждение прав без вас не запрашивается."));
  const u = s.update || {};
  box.appendChild(el("div", "hint", "Обновление zapret проверяется раз в сутки: " +
    (u.checked_at ? dpiAgo(u.checked_at) + (u.latest ? ", последняя " + u.latest : "") : "ещё не проверялось") + "."));
}

function dpiRenderHistory(box, s) {
  box.appendChild(el("h3", null, "История подборов"));
  const rows = s.history || [];
  if (!rows.length) {
    box.appendChild(el("div", "hint", "Пока пусто: записи появятся после первого подбора."));
    return;
  }
  const table = el("table", "dpi-history");
  const head = el("tr");
  ["Когда", "Стратегия", "Счёт", "Как", "Итог"].forEach(function (t) { head.appendChild(el("th", null, t)); });
  table.appendChild(head);
  const how = { manual: "вручную", auto: "автоматически", install: "установка" };
  rows.forEach(function (r) {
    const tr = el("tr");
    tr.appendChild(el("td", null, r.time || ""));
    tr.appendChild(el("td", null, r.strategy || "-"));
    tr.appendChild(el("td", null, r.score === null || r.score === undefined ? "-" : r.score + " из " + r.total));
    tr.appendChild(el("td", null, how[r.source] || r.source || ""));
    const res = el("td", r.ok ? null : "bad", r.ok ? "поставлена" : "не вышло, стоит прежняя");
    tr.appendChild(res);
    table.appendChild(tr);
  });
  box.appendChild(table);
}

async function dpiRenderLists(box) {
  box.appendChild(el("h3", null, "Свои списки zapret"));
  let data;
  try {
    data = await api("/api/dpi/lists");
  } catch (e) {
    box.appendChild(el("div", "hint", e.message));
    return;
  }
  if (!data.folder) {
    box.appendChild(el("div", "hint", "zapret не установлен - списков пока нет."));
    return;
  }
  box.appendChild(el("div", "hint", "Один адрес на строку, # - комментарий. Пустым список остаться " +
    "не может (winws на пустом файле падает): вместо него записывается заглушка. " +
    "Изменения вступают в силу после перезапуска службы."));
  Object.keys(data.lists).forEach(function (kind) {
    const item = data.lists[kind];
    const wrap = el("div", "dpi-list");
    wrap.appendChild(el("b", null, item.title));
    wrap.appendChild(el("div", "hint", item.hint));
    const ta = el("textarea");
    ta.value = item.text;
    ta.spellcheck = false;
    ta.dataset.orig = item.text;
    wrap.appendChild(ta);
    const row = el("div", "row");
    row.appendChild(dpiButton("Сохранить", async function () {
      const r = await api("/api/dpi/lists/save", { kind: kind, text: ta.value });
      return r;
    }));
    wrap.appendChild(row);
    box.appendChild(wrap);
  });
}

async function dpiRender() {
  const root = document.getElementById("dpi-extra");
  if (!root || !dpiState) return;
  // Пока в списках есть несохранённая правка, перерисовкой её не затираем
  const dirty = Array.prototype.some.call(root.querySelectorAll("textarea"),
    function (t) { return t.value !== t.dataset.orig; });
  if (dirty) return;
  const s = dpiState;
  const card = el("div", "card dpi-card");
  card.appendChild(el("h2", null, "Слежение и подбор"));
  dpiRenderBanners(card, s);
  dpiRenderHealth(card, s);
  const hist = el("div", "dpi-card");
  dpiRenderHistory(hist, s);
  card.appendChild(hist);
  const lists = el("div", "dpi-lists");
  await dpiRenderLists(lists);
  card.appendChild(lists);
  root.innerHTML = "";
  root.appendChild(card);
}

async function dpiLoad() {
  try {
    dpiState = await api("/api/dpi/state");
  } catch (e) {
    dpiState = null;
    return;
  }
  await dpiRender();
}

dpiLoad();
setInterval(function () {
  if (!document.hidden && !dpiBusy) dpiLoad();
}, 60000);
