"use strict";

// Карточка «Безопасность» на вкладке «Система»: шифрование ключей в
// profiles.json и сообщение об откате обновления. Грузится после app.js
// (пользуется api, el, say). Карточку создаёт сама, index.html не правится.

(function () {
  const panel = document.querySelector('[data-panel="system"]');
  if (!panel) return;

  const card = el("div", "card safetycard");
  card.id = "safety-card";
  panel.appendChild(card);

  async function act(path, button) {
    button.disabled = true;
    try {
      const r = await api(path, {});
      say(r.message || "Готово", false);
    } catch (e) {
      say(e.message, true);
    }
    await safetyLoad();
  }

  function button(text, path, cls) {
    const b = el("button", cls || "ghost", text);
    b.addEventListener("click", function () { act(path, b); });
    return b;
  }

  function render(s) {
    card.textContent = "";
    card.appendChild(el("h2", null, "Безопасность"));

    const f = s.update_failure || {};
    if (f.version) {
      const box = el("div", "message err");
      box.appendChild(el("b", null, "Обновление до " + f.version + " не удалось"));
      box.appendChild(el("p", "hint", (f.reason || "причина не записана") +
        (f.restored ? ". Вернулась версия " + (f.from_version || "прежняя") + "." :
                      ". Прежний файл вернуть не удалось - смотри update.log.") +
        " (" + (f.at || "") + ")"));
      box.appendChild(button("Скрыть", "/api/safety/update-failure/dismiss"));
      card.appendChild(box);
    }

    const k = s.secrets || {};
    card.appendChild(el("p", "hint",
      "Ключи серверов в profiles.json можно хранить зашифрованными средствами Windows (DPAPI): " +
      "файл, унесённый на другой компьютер или в другую учётную запись, их не откроет. " +
      "Панель и сторож работают как раньше. Файл config.json для ядра остаётся открытым - " +
      "его читает сам xray."));
    if (!k.available) {
      card.appendChild(el("p", "hint", "Шифрование Windows здесь недоступно."));
    } else {
      const on = k.mode === "dpapi";
      card.appendChild(el("p", on ? "wiz-ok" : "hint", on
        ? "Шифрование включено. Зашифровано полей: " + k.sealed + (k.plain ? ", открытых осталось: " + k.plain : "")
        : "Шифрование выключено. Открытых полей: " + k.plain));
      const row = el("div", "row");
      row.appendChild(on ? button("Выключить шифрование", "/api/safety/secrets/disable")
                         : button("Включить шифрование", "/api/safety/secrets/enable", "primary"));
      if ((k.leftovers || []).some(function (n) { return n.endsWith(".pre-dpapi"); })) {
        row.appendChild(button("Удалить открытую копию", "/api/safety/secrets/cleanup"));
      }
      card.appendChild(row);
      if ((k.leftovers || []).length) {
        card.appendChild(el("p", "hint",
          "Рядом лежат файлы с открытыми ключами: " + k.leftovers.join(", ") +
          ". Копия .pre-dpapi нужна для отката; удали её, когда убедишься, что всё работает."));
      }
    }
  }

  async function safetyLoad() {
    try {
      render(await api("/api/safety/status"));
    } catch (e) {
      card.textContent = "";
      card.appendChild(el("p", "hint", "Безопасность: " + e.message));
    }
  }

  safetyLoad();
})();
