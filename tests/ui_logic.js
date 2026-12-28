"use strict";
// Чистая логика ui.js и i18n.js без браузера.
// Запуск: node ui_logic.js <папка static>. Печатает FAIL-строки, код 1 при ошибке.
const path = require("path");
const U = require(path.join(process.argv[2], "ui.js"));
const I = require(path.join(process.argv[2], "i18n.js"));
const fails = [];
function eq(got, want, what) {
  const a = JSON.stringify(got), b = JSON.stringify(want);
  if (a !== b) fails.push(what + ": получено " + a + ", ждали " + b);
}

eq(U.uiBytes(0), "0 Б", "ноль");
eq(U.uiBytes(1023), "1023 Б", "байты");
eq(U.uiBytes(1024), "1.0 КБ", "граница килобайта");
eq(U.uiBytes(1536), "1.5 КБ", "килобайты");
eq(U.uiBytes(5 * 1024 * 1024), "5.0 МБ", "мегабайты");
eq(U.uiBytes(734003200), "700 МБ", "сотни мегабайт без дроби");
eq(U.uiBytes(3 * 1024 ** 3), "3.0 ГБ", "гигабайты");
eq(U.uiBytes(-5), "0 Б", "отрицательное");
eq(U.uiBytes("мусор"), "0 Б", "не число");

eq(U.uiShare(0, 100), 0, "нет трафика - нет полоски");
eq(U.uiShare(1, 1000000), 2, "малый трафик виден");
eq(U.uiShare(50, 100), 50, "половина");
eq(U.uiShare(100, 100), 100, "максимум");
eq(U.uiShare(5, 0), 0, "деление на ноль");

eq(U.uiNextTab(0, 3, "ArrowRight"), 1, "вправо");
eq(U.uiNextTab(2, 3, "ArrowRight"), 0, "вправо по кругу");
eq(U.uiNextTab(0, 3, "ArrowLeft"), 2, "влево по кругу");
eq(U.uiNextTab(1, 3, "Home"), 0, "Home");
eq(U.uiNextTab(1, 3, "End"), 2, "End");
eq(U.uiNextTab(1, 3, "a"), -1, "другая клавиша");
eq(U.uiNextTab(0, 0, "Home"), -1, "нет вкладок");

eq(U.uiQuickText({ domain: "a.com", already: true, group: "G" }).askForce, false, "уже есть - не предлагать");
eq(U.uiQuickText({ domain: "a.com", added: true, group: "G" }).text, "Добавлено в группу «G»", "добавлено");
eq(U.uiQuickText({ domain: "a.com", added: false, need: false, verdict: "v" }).askForce, true, "не нужен туннель - спросить");
eq(U.uiQuickText({ domain: "a.com", added: false, need: true, verdict: "v" }).askForce, false, "нужен, но не добавлен - не спрашивать");

eq(U.uiPickLang(null), "ru", "без выбора - русский");
eq(U.uiPickLang("en"), "en", "выбран английский");
eq(U.uiPickLang("de"), "ru", "мусор - русский");

// перевод
eq(I.zppTranslate("Применить", "en"), "Apply", "кнопка");
eq(I.zppTranslate("Применить", "ru"), "Применить", "русский не трогаем");
eq(I.zppTranslate("  Применить \n", "en"), "  Apply \n", "пробелы по краям сохраняются");
eq(I.zppTranslate("Нечто непереведённое", "en"), "Нечто непереведённое", "нет перевода - как есть");
eq(I.zppTranslate("Ядро:", "en"), "Core:", "метка с двоеточием");
eq(I.zppTranslate("Порт 10818", "en"), "Port 10818", "порт");
eq(I.zppTranslate("120 мс", "en"), "120 ms", "миллисекунды");
eq(I.zppTranslate("применятся через 3 с", "en"), "applies in 3 s", "таймер самоприменения");
eq(I.zppTranslate("Всего 5 доменов в 2 группах", "en"), "Total 5 domains in 2 groups", "счётчик доменов");
eq(I.zppTranslate("Уже в группе «Telegram»", "en"), "Already in group «Telegram»", "быстрое добавление");
eq(I.zppTranslate("", "en"), "", "пусто");
eq(I.zppTranslate("only latin", "en"), "only latin", "без кириллицы");

// словарь: ни пустых значений, ни русских букв в переводе
for (const k of Object.keys(I.ZPP_EN)) {
  if (!I.ZPP_EN[k]) fails.push("пустой перевод: " + k);
  else if (/[А-Яа-яЁё]/.test(I.ZPP_EN[k]) && k !== "Язык") fails.push("в переводе остались русские буквы: " + k);
}
if (fails.length) { console.log(fails.map(function (f) { return "FAIL " + f; }).join("\n")); process.exit(1); }
console.log("ok");
