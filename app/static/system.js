"use strict";

// Шапка, значок в трее, удаление и мастер первого запуска.
// Грузится после app.js и пользуется его общими функциями: api, el, say,
// loadInstall и переменной installState. POST - только через api().

// ---- удаление одним окном ----

async function askUninstall() {
  const dir = installState ? installState.xray_dir : "папку приложения";
  const dlg = el("dialog", "dlg");
  dlg.appendChild(el("h2", null, "Удалить приложение?"));
  dlg.appendChild(el("p", "hint",
    "Будут сняты автозапуск ядра, системный прокси и переменные окружения. " +
    "Туннель перестанет работать. Если нужно только на время выключить - " +
    "есть кнопка «Отключить» вверху, она ничего не удаляет."));

  function option(id, title, note) {
    const label = el("label", "dlg-opt");
    const box = el("input");
    box.type = "checkbox";
    box.id = id;
    const text = el("span");
    text.appendChild(el("b", null, title));
    text.appendChild(el("small", "hint", note));
    label.appendChild(box);
    label.appendChild(text);
    dlg.appendChild(label);
    return box;
  }
  const zapret = option("un-zapret", "Удалить zapret",
    "Служба, драйвер и папка zapret. Без галочки Discord и YouTube продолжат работать.");
  const files = option("un-files", "Удалить файлы приложения",
    "Папка " + dir + " будет стёрта целиком, панель закроется.");

  const row = el("div", "dlg-row");
  const cancel = el("button", "ghost", "Отмена");
  const go = el("button", "danger", "Удалить");
  row.appendChild(cancel);
  row.appendChild(go);
  dlg.appendChild(row);
  document.body.appendChild(dlg);

  cancel.addEventListener("click", function () { dlg.close(); });
  dlg.addEventListener("close", function () { dlg.remove(); });
  go.addEventListener("click", async function () {
    const wantZapret = zapret.checked;
    const wantFiles = files.checked;
    go.disabled = cancel.disabled = true;
    go.textContent = "Жду подтверждения администратора…";
    try {
      const r = await api("/api/uninstall", { zapret: wantZapret, files: wantFiles });
      dlg.close();
      say(r.message);
      if (wantFiles) {
        document.body.innerHTML =
          "<main><section class='card'><h2>Приложение удалено</h2>" +
          "<p class='hint'>Вкладку можно закрыть.</p></section></main>";
      } else {
        await loadInstall();
      }
    } catch (e) {
      dlg.close();
      say(e.message, true);
    }
  });
  dlg.showModal();
}

// ---- значок в трее и уведомления (вкладка «Система») ----

async function loadTrayCard() {
  const text = document.getElementById("tray-text");
  const list = document.getElementById("tray-recent");
  if (!text || !list) return;
  try {
    const s = await api("/api/system/status");
    text.textContent = s.tray
      ? "Значок в трее работает: окно можно закрыть, панель останется. " + s.line + "."
      : "Значка в трее нет: панель закроется через полминуты после закрытия вкладки.";
    list.innerHTML = "";
    s.notifications.slice().reverse().forEach(function (n) {
      list.appendChild(el("li", null, n.time + "  " + n.text));
    });
  } catch (e) { /* панель могла закрыться */ }
}

document.getElementById("btn-notify-test").addEventListener("click", async function () {
  try {
    await api("/api/system/notify-test", {});
    await loadTrayCard();
  } catch (e) { say(e.message, true); }
});

document.getElementById("btn-quit").addEventListener("click", async function () {
  if (!confirm("Закрыть панель? Значок исчезнет. Туннель продолжит работать: " +
               "его держит сторож. Открыть панель снова можно ярлыком.")) return;
  try {
    const r = await api("/api/system/quit", {});
    document.body.innerHTML =
      "<main><section class='card'><h2>Панель закрыта</h2><p class='hint'>" +
      r.message + "</p></section></main>";
  } catch (e) { say(e.message, true); }
});

loadTrayCard();
setInterval(function () { if (!document.hidden) loadTrayCard(); }, 30000);

// ---- мастер первого запуска ----

function stepList(steps) {
  const ul = el("ul", "wiz-steps");
  steps.forEach(function (s) {
    ul.appendChild(el("li", s.ok ? "yes" : "no", s.title + ": " + s.text));
  });
  return ul;
}

// api() бросает исключение на коде 400, а мастер и на отказе отдаёт шаги:
// читаем ответ напрямую.
async function wizardCall(text) {
  const r = await fetch("/api/wizard/run", {
    method: "POST", headers: postHeaders(), body: JSON.stringify({ text: text })
  });
  const data = await r.json();
  reloadIfStale(r, data);
  if (data && data.message !== undefined) return data;
  return { ok: false, message: data.error || "Ошибка запроса", steps: [] };
}

async function runWizard() {
  let needed = false;
  try {
    needed = (await api("/api/wizard")).needed;
  } catch (e) { return; }
  try {
    if (sessionStorage.getItem("wizard-skip")) return;
  } catch (e) { /* хранилище недоступно - показываем */ }
  if (!needed) return;

  const dlg = el("dialog", "dlg");
  dlg.appendChild(el("h2", null, "Первый запуск"));
  dlg.appendChild(el("p", "hint",
    "Вставьте ссылку подписки от продавца (https://…) или ссылку сервера " +
    "(vless://…). Дальше приложение всё настроит само и проверит, что YouTube открывается."));
  const input = el("textarea");
  input.rows = 3;
  input.id = "wiz-input";
  input.placeholder = "https://…/sub/…   или   vless://…";
  input.autocomplete = "off";
  dlg.appendChild(input);
  const result = el("div", "wiz-result");
  dlg.appendChild(result);
  const row = el("div", "dlg-row");
  const skip = el("button", "ghost", "Пропустить");
  const go = el("button", "primary", "Настроить");
  row.appendChild(skip);
  row.appendChild(go);
  dlg.appendChild(row);
  document.body.appendChild(dlg);

  skip.addEventListener("click", function () {
    try { sessionStorage.setItem("wizard-skip", "1"); } catch (e) { /* ок */ }
    dlg.close();
  });
  dlg.addEventListener("close", function () { dlg.remove(); });
  go.addEventListener("click", async function () {
    if (go.dataset.done) { dlg.close(); location.reload(); return; }
    go.disabled = skip.disabled = input.disabled = true;
    go.textContent = "Настраиваю…";
    result.innerHTML = "";
    result.appendChild(el("p", "hint", "Это занимает до минуты: загрузка подписки, " +
      "запуск ядра, проверка YouTube через туннель."));
    let r;
    try {
      r = await wizardCall(input.value);
    } catch (e) {
      r = { ok: false, message: e.message, steps: [] };
    }
    result.innerHTML = "";
    result.appendChild(el("p", r.ok ? "wiz-ok" : "wiz-bad", r.message));
    if (r.steps && r.steps.length) result.appendChild(stepList(r.steps));
    go.disabled = skip.disabled = input.disabled = false;
    if (r.ok) {
      go.textContent = "Закрыть";
      go.dataset.done = "1";
      skip.classList.add("hidden");
    } else {
      go.textContent = "Попробовать ещё раз";
    }
  });
  dlg.showModal();
}

runWizard();
