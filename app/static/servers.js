// Серверы и подписки (группа 3): закрепление группы, проверка всех серверов,
// замер скорости, резервная ссылка, несколько подписок на профиль, импорт.
// Грузится после app.js; app.js зовёт эти функции через typeof-проверки.
// Любой запрос через api() здесь - внутри guarded()/sButton()/try (проверяет test_routes_ui).

const SERVERS_ROWS_LIMIT = 60;

function serversExt() {
  return (typeof state !== "undefined" && state && state.servers_ext) || {};
}

// ---------- чистые функции (проверяются на node, без DOM) ----------

// Вариант соответствует одной записи пула: и имя, и адрес могут повторяться.
function serversPinOptions(pool, group) {
  const count = {};
  pool.forEach(function (s) { count[s.name] = (count[s.name] || 0) + 1; });
  let selected = -1;
  if (group.pin && !group.pin_needs_selection) {
    if (group.pin_fp) {
      // Как subs.resolve_pin: сначала имя и адрес, при переименовании — адрес.
      selected = pool.findIndex(function (s) { return s.fp === group.pin_fp && s.name === group.pin; });
      if (selected === -1) selected = pool.findIndex(function (s) { return s.fp === group.pin_fp; });
    } else if (count[group.pin] === 1) {
      selected = pool.findIndex(function (s) { return s.name === group.pin; });
    }
  }
  const options = pool.map(function (s, i) {
    return {
      value: String(i),
      label: "Только " + s.name + (count[s.name] > 1 ? " (" + s.fp + ")" : ""),
      name: s.name,
      selected: i === selected,
    };
  });
  return { options: options, gone: !!group.pin && selected === -1 };
}

function serversPinHint(group, broken) {
  if (broken) {
    return { bad: true, text: "⚠ " + broken.text[0].toUpperCase() + broken.text.slice(1) +
      ". После применения доступ к группе заблокирован. " +
      "Выберите сервер заново или снимите закрепление." };
  }
  if (group.pin) {
    return { bad: false, text: "Только через «" + group.pin +
      "». Если сервер недоступен, соединение не пройдёт. Внешний IP определяет прокси-провайдер." };
  }
  return null;
}

function serversRowView(row, speed) {
  let mark = "?", cls = "unk", text = row.note || "не проверялся";
  if (row.ok === true) { mark = "●"; cls = "ok"; text = row.ms + " мс"; }
  else if (row.ok === false) { mark = "✕"; cls = "bad"; text = "недоступен"; }
  return { mark: mark, cls: cls, text: text,
           speed: speed ? speed.mbps + " Мбит/с" : "" };
}

// ---------- закрепление группы ----------

function serversPinSelect(profile, group) {
  const pool = (serversExt().pools || {})[profile.id] || [];
  if (!pool.length && !group.pin) return null;
  const view = serversPinOptions(pool, group);
  const sel = el("select", "pin");
  const auto = el("option", null, "Авто — переключается");
  auto.value = "";
  if (!group.pin) auto.selected = true;
  sel.appendChild(auto);
  view.options.forEach(function (opt) {
    const o = el("option", null, opt.label);
    o.value = opt.value;
    if (opt.selected) o.selected = true;
    sel.appendChild(o);
  });
  if (view.gone) {
    const gone = el("option", null, "Только " + group.pin + " (сервера нет!)");
    gone.value = "__gone";
    gone.selected = true;
    sel.appendChild(gone);
  }
  sel.title = "Выбрать единственный сервер для группы";
  sel.addEventListener("change", guarded(async function () {
    if (sel.value === "__gone") return;
    const item = pool[sel.value];
    if (!item && sel.value !== "") return;
    try {
      const unpin = !!group.pin && !item;
      if (unpin) {
        const msg = "Снять закрепление группы «" + group.name +
          "»? После применения сервер будет выбираться автоматически.";
        const ok = typeof uiConfirmDialog === "function"
          ? await uiConfirmDialog("Снять закрепление", msg, "Снять закрепление", true)
          : confirm(msg);
        if (!ok) return;
      }
      const r = await api("/api/groups/pin", {
        id: profile.id, group: group.id,
        server: item ? item.name : "", fp: item ? item.fp : "", confirm_unpin: unpin });
      say(r.message);
    } finally {
      await reload();
    }
  }));
  return sel;
}

function serversPinNote(profile, group) {
  const broken = ((serversExt().pin_broken || {})[profile.id] || {})[group.id];
  const hint = serversPinHint(group, broken);
  if (!hint) return null;
  const port = group.pin_http_port;
  return el("div", hint.bad ? "hint pin-broken" : "hint", hint.text +
    (port ? " HTTP-прокси этой группы для приложений: http://127.0.0.1:" + port : ""));
}

// ---------- карточка подписки ----------

function serversBoundProfile(s) {
  const extra = serversExt().extra_subs || {};
  return (state.profiles || []).filter(function (p) {
    return p.sub_id === s.id || (extra[p.id] || []).indexOf(s.id) !== -1;
  })[0] || null;
}

function serversCheckTable(s) {
  const check = (serversExt().checks || {})["sub:" + s.id];
  if (!check) return null;
  const owner = serversBoundProfile(s);
  const speeds = owner ? (((serversExt().checks || {})["profile:" + owner.id] || {}).speed || {}) : {};
  const box = el("div", "srv-check");
  const dead = check.rows.filter(function (r) { return r.ok === false; }).length;
  box.appendChild(el("div", "hint", "Проверка в " + check.at + ": серверов " +
    check.rows.length + ", недоступных " + dead +
    ". Меряется соединение с этого компьютера до сервера, не скорость туннеля."));
  check.rows.slice(0, SERVERS_ROWS_LIMIT).forEach(function (row) {
    const v = serversRowView(row, speeds[row.fp]);
    const line = el("div", "srv-row " + v.cls);
    line.appendChild(el("span", "srv-mark", v.mark));
    line.appendChild(el("span", "srv-name", row.name));
    line.appendChild(el("span", "srv-ms", v.text));
    line.appendChild(el("span", "srv-speed", v.speed));
    if (owner && row.ok !== false) {
      const b = sButton("Скорость", async function () {
        return await api("/api/servers/speed",
          { profile: owner.id, server: row.name, fp: row.fp });
      });
      b.classList.add("tiny");
      b.title = "Скачать тестовый файл через этот сервер (до 8 секунд)";
      line.appendChild(b);
    }
    box.appendChild(line);
  });
  if (check.rows.length > SERVERS_ROWS_LIMIT) {
    box.appendChild(el("div", "hint", "…и ещё " + (check.rows.length - SERVERS_ROWS_LIMIT)));
  }
  return box;
}

const serversChecking = new Set();

function serversDecorateSub(card, s) {
  const box = el("div", "srv-tools");

  const row = el("div", "row");
  row.appendChild(sButton("Проверить все серверы", async function () {
    serversChecking.add(s.id);
    routesPaintServers();
    try {
      return await api("/api/servers/check", { sub: s.id });
    } finally {
      serversChecking.delete(s.id);
    }
  }));
  box.appendChild(row);
  const table = serversCheckTable(s);
  if (table) box.appendChild(table);

  // Резервная ссылка
  if (s.source === "backup") {
    box.appendChild(el("div", "hint pin-broken",
      "Основная ссылка не ответила, список взят с резервной."));
  }
  const back = el("div", "row");
  const url = el("input");
  url.type = "text";
  url.autocomplete = "off";
  url.placeholder = s.backups ? "Резервных ссылок: " + s.backups + " (введите новую, чтобы заменить)"
                              : "Резервная ссылка, если основная не отвечает";
  back.appendChild(url);
  back.appendChild(sButton("Сохранить резервную", async function () {
    if (!url.value.trim()) return { message: "Введите ссылку" };
    return await api("/api/servers/backups", { id: s.id, url: url.value.trim() });
  }));
  if (s.backups) {
    back.appendChild(sButton("Убрать", async function () {
      return await api("/api/servers/backups", { id: s.id, urls: [] });
    }));
  }
  box.appendChild(back);

  // Несколько подписок на один профиль
  const extra = serversExt().extra_subs || {};
  const used = (state.profiles || []).filter(function (p) {
    return (extra[p.id] || []).indexOf(s.id) !== -1;
  });
  used.forEach(function (p) {
    const line = el("div", "row");
    line.appendChild(el("span", "label", "Дополняет профиль «" + p.name + "»"));
    line.appendChild(sButton("Отключить", async function () {
      return await api("/api/servers/extra-sub", { profile: p.id, id: s.id, on: false });
    }));
    box.appendChild(line);
  });
  const free = (state.profiles || []).filter(function (p) {
    return p.sub_id && p.sub_id !== s.id && (extra[p.id] || []).indexOf(s.id) === -1;
  });
  if (free.length) {
    const line = el("div", "row");
    const sel = el("select");
    free.forEach(function (p) {
      const o = el("option", null, p.name);
      o.value = p.id;
      sel.appendChild(o);
    });
    line.appendChild(el("span", "label", "Добавить серверы к профилю:"));
    line.appendChild(sel);
    line.appendChild(sButton("Добавить", async function () {
      return await api("/api/servers/extra-sub", { profile: sel.value, id: s.id, on: true });
    }));
    box.appendChild(line);
  }
  card.appendChild(box);
}

// ---------- импорт из Happ и v2rayN ----------

function serversImportSummary(p) {
  const parts = [];
  if (p.domains) parts.push("доменов: " + p.domains);
  if (p.servers) {
    const by = Object.keys(p.servers_by_protocol || {}).map(function (k) {
      return k + " " + p.servers_by_protocol[k];
    }).join(", ");
    parts.push("серверов: " + p.servers + (by ? " (" + by + ")" : ""));
  }
  if (p.sub_urls) parts.push("подписок: " + p.sub_urls);
  const lines = [parts.length ? "Найдено: " + parts.join(", ") : "Ничего подходящего не найдено"];
  const sk = Object.keys(p.skipped || {});
  if (sk.length) {
    lines.push("Пропущено: " + sk.map(function (k) { return k + " " + p.skipped[k]; }).join(", "));
  }
  if (p.ignored_rules) lines.push("Правил «напрямую»/«блок» не берём: " + p.ignored_rules);
  return lines.join(". ");
}

let serversImportBox = null;
function serversImportProfile() {
  return document.getElementById("srv-import-profile");
}

function serversRenderImport() {
  const mount = document.getElementById("servers-import");
  if (!mount) return;
  if (!serversImportBox) {
    const box = el("div", "srv-import");
    const text = document.getElementById("sub-url");
    const row = el("div", "row");
    const sel = el("select");
    sel.id = "srv-import-profile";
    row.appendChild(el("span", "label", "Домены в профиль:"));
    row.appendChild(sel);
    const result = el("div", "hint");
    row.appendChild(sButton("Посмотреть", async function () {
      const r = await api("/api/servers/import-preview", { text: text.value });
      result.textContent = serversImportSummary(r.preview);
      return null;
    }));
    box.appendChild(row);
    box.appendChild(result);
    mount.appendChild(box);
    serversImportBox = box;
  }
  const sel = document.getElementById("srv-import-profile");
  const keep = sel.value;
  sel.innerHTML = "";
  (state.profiles || []).forEach(function (p) {
    const o = el("option", null, p.name);
    o.value = p.id;
    sel.appendChild(o);
  });
  if (Array.from(sel.options).some(o => o.value === keep)) sel.value = keep;
}
