// Группа 1: значок при входе, «Что не так?», отчёт (вкладка «Система»).
// Пользуется api(), el(), say() из app.js; грузится после него.

async function loadLoginCard() {
  const box = document.getElementById("g1-login");
  const note = document.getElementById("g1-login-note");
  if (!box || !note) return;
  try {
    const s = await api("/api/tray/status");
    box.checked = s.login;
    box.disabled = false;
    note.textContent = s.disabled
      ? "Приложение отключено: значок при входе не запускается, пока вы его не включите."
      : s.login
        ? (s.registered
            ? "При входе в Windows запускается только значок, без вкладки браузера."
            : "Включено; запись в автозапуск появится при ближайшем запуске панели.")
        : "Значок при входе выключен. Туннель при этом поднимается сам, его держит сторож.";
  } catch (e) { /* панель могла закрыться */ }
}

document.getElementById("g1-login").addEventListener("change", async function () {
  const box = this;
  box.disabled = true;
  try {
    await api("/api/tray/login", { on: box.checked });
  } catch (e) { say(e.message, true); }
  await loadLoginCard();
});

function showDiagnosis(d) {
  const sum = document.getElementById("g1-summary");
  const list = document.getElementById("g1-steps");
  sum.textContent = d.summary;
  sum.className = "hint " + (d.ok ? "wiz-ok" : "wiz-bad");
  list.innerHTML = "";
  d.steps.forEach(function (s) {
    list.appendChild(el("li", s.state, s.title + ": " + s.text));
  });
}

async function runWithButton(btn, label, fn) {
  const was = btn.textContent;
  btn.disabled = true;
  btn.textContent = label;
  try { await fn(); } catch (e) { say(e.message, true); }
  btn.disabled = false;
  btn.textContent = was;
}

document.getElementById("g1-diag").addEventListener("click", function () {
  runWithButton(this, "Проверяю…", async function () {
    showDiagnosis(await api("/api/tray/diagnose", {}));
  });
});

document.getElementById("g1-report").addEventListener("click", function () {
  runWithButton(this, "Собираю…", async function () {
    const r = await api("/api/tray/report", { reveal: true });
    document.getElementById("g1-summary").textContent =
      "Отчёт сохранён: " + r.path + ". Ключей, UUID и адресов серверов в нём нет.";
  });
});

loadLoginCard();
