"use strict";
// Чистая логика вкладки «Маршруты» (app/static/routes.js), без браузера.
// Запуск: node routes_logic.js <путь к routes.js>. Печатает FAIL-строки и
// завершается с кодом 1, если что-то не так.
const R = require(process.argv[2]);
const fails = [];
function eq(got, want, what) {
  const a = JSON.stringify(got), b = JSON.stringify(want);
  if (a !== b) fails.push(what + ": получено " + a + ", ждали " + b);
}
function dom(n, prefix) {
  const out = [];
  for (let i = 0; i < n; i++) out.push((prefix || "d") + i + ".example");
  return out;
}

// поиск
const groups = [
  { id: "g1", name: "YouTube", domains: ["youtube.com", "ytimg.com", "googlevideo.com"] },
  { id: "g2", name: "Банк", domains: ["bank.example", "pay.bank.example"] },
  { id: "g3", name: "Прочее", domains: ["youtube-nocookie.com", "x.example"] },
];
let r = R.routesFilter(groups, "");
eq([r.found, r.total, r.groups.length, r.searching], [7, 7, 3, false], "без запроса видно всё");
r = R.routesFilter(groups, "  YOUTUBE ");
eq([r.found, r.groups.length, r.searching], [4, 2, true], "по группе и домену без учёта регистра");
eq(r.groups[0].domains.length, 3, "совпало имя группы - показана целиком");
eq(r.groups[1].domains, ["youtube-nocookie.com"], "совпал домен - только он");
r = R.routesFilter(groups, "bank");
eq([r.found, r.groups.length], [2, 1], "по домену");
r = R.routesFilter(groups, "банк");
eq([r.found, r.groups.length], [2, 1], "по имени группы");
r = R.routesFilter(groups, "nothing-here");
eq([r.found, r.groups.length], [0, 0], "ничего не найдено");
eq(R.routesCounterText(r), "Ничего не найдено", "счётчик при пустом поиске");
eq(R.routesCounterText(R.routesFilter(groups, "bank")), "Найдено 2 домена в 1 группе", "счётчик");
eq(R.routesCounterText(R.routesFilter(groups, "")), "Всего 7 доменов в 3 группах", "счётчик без запроса");
eq(R.routesCounterText(R.routesFilter(groups, "x.example")), "Найдено 1 домен в 1 группе", "склонение 1");
eq(R.routesFilter([], "a").found, 0, "пустой список групп");

// регистр: домен в файле мог оказаться с заглавными буквами
r = R.routesFilter([{ id: "g9", name: "Разное", domains: ["Cdn.EXAMPLE", "other.example"] }], "cdn.exa");
eq(r.found, 1, "поиск не зависит от регистра домена");

// склонение
eq([1, 2, 5, 11, 12, 21, 22, 25].map(function (n) { return R.routesPlural(n, "a", "b", "c"); }),
   ["a", "b", "c", "c", "c", "a", "b", "c"], "plural");

// сворачивание
const ten = { domains: dom(10) }, eleven = { domains: dom(11) };
eq(R.ROUTES_COLLAPSE_LIMIT, 10, "порог сворачивания");
eq(R.routesIsCollapsed(ten, undefined, false), false, "10 доменов открыта");
eq(R.routesIsCollapsed(eleven, undefined, false), true, "11 доменов свёрнута");
eq(R.routesIsCollapsed(eleven, false, false), false, "выбор человека главнее (развернул)");
eq(R.routesIsCollapsed(ten, true, false), true, "выбор человека главнее (свернул)");
eq(R.routesIsCollapsed(eleven, true, true), false, "при поиске всегда открыта");

// серверы
const info = { total: 3, current: { name: "B", delay: 80 },
  servers: [{ name: "A", alive: false, delay: null }, { name: "B", alive: true, delay: 80 },
            { name: "C", alive: null, delay: null }] };
let s = R.routesServerSummary(info);
eq([s.text, s.dead, s.deadCount, s.bad], ["Сейчас идёт через «B», 80 мс", ["A"], 1, false], "текущий сервер");
s = R.routesServerSummary({ total: 2, current: null, servers: [{ name: "A", alive: false }, { name: "B", alive: false }] });
eq([s.text, s.bad, s.deadCount], ["Ни один сервер не отвечает", true, 2], "все мертвы");
s = R.routesServerSummary({ total: 2, current: null, servers: [{ name: "A", alive: null }, { name: "B", alive: null }] });
eq([s.text, s.bad], ["Серверы ещё проверяются", false], "ещё не проверены");
eq(R.routesServerSummary(undefined), null, "нет данных");
eq(R.routesServerSummary({ total: 0, servers: [] }), null, "нет серверов");

// какие запросы считаются правкой
["/api/domains/add", "/api/domains/delete", "/api/groups/pin", "/api/groups/move", "/api/groups/delete",
 "/api/profiles/update", "/api/profiles/delete", "/api/profiles/add", "/api/profiles/relink",
 "/api/services/add", "/api/services/add-all", "/api/sub/add", "/api/sub/attach", "/api/sub/remove",
 "/api/sub/update", "/api/routes/import"].forEach(function (p) {
  eq(R.routesIsEditPath(p), true, "правка: " + p);
});
["/api/apply", "/api/power", "/api/mtu/apply", "/api/routes/export", "/api/routes/status",
 "/api/diagnose", "/api/check", "/api/state", "/api/zapret/service"].forEach(function (p) {
  eq(R.routesIsEditPath(p), false, "не правка: " + p);
});

// таймер самоприменения на подменённых часах
(function () {
  let now = 0, next = 1;
  const jobs = {};
  const timers = {
    set: function (fn, ms) { const id = next++; jobs[id] = { fn: fn, at: now + ms }; return id; },
    clear: function (id) { delete jobs[id]; },
    now: function () { return now; },
  };
  function advance(ms) {
    now += ms;
    Object.keys(jobs).forEach(function (id) {
      if (jobs[id] && jobs[id].at <= now) { const j = jobs[id]; delete jobs[id]; j.fn(); }
    });
  }
  let fired = 0;
  const t = R.makeApplyTimer(4000, function () { fired++; }, timers);
  eq(t.active(), false, "таймер не запущен");
  t.touch(); advance(3000);
  eq([fired, t.active(), t.remaining()], [0, true, 1000], "ещё ждём");
  t.touch(); advance(3000);                               // правка отодвинула срабатывание
  eq(fired, 0, "новая правка отодвигает применение");
  advance(1000);
  eq([fired, t.active()], [1, false], "сработал один раз, через 4 с после последней правки");
  t.touch(); advance(1000); t.cancel(); advance(10000);
  eq([fired, t.active(), t.remaining()], [1, false, 0], "отмена не даёт сработать");
  t.touch(); advance(4000); t.touch(); advance(4000);
  eq(fired, 3, "после срабатывания можно запускать снова");
})();

// настоящие таймеры: без своих часов функция берёт setTimeout. В браузере его нельзя
// вызывать как метод объекта (Illegal invocation), поэтому имитируем это ограничение.
(function () {
  const realSet = global.setTimeout, realClear = global.clearTimeout;
  global.setTimeout = function (fn, ms) {
    if (this !== undefined && this !== global && this !== null) throw new TypeError("Illegal invocation");
    return realSet(fn, ms);
  };
  global.clearTimeout = function (id) {
    if (this !== undefined && this !== global && this !== null) throw new TypeError("Illegal invocation");
    return realClear(id);
  };
  const t = R.makeApplyTimer(50, function () {});
  try { t.touch(); t.cancel(); } catch (e) { fails.push("таймер по умолчанию: " + e.message); }
  global.setTimeout = realSet; global.clearTimeout = realClear;
})();

// имя файла экспорта
eq(R.routesFileName({ name: "Основной", id: "p1" }), "zapretpp-groups-Основной.json", "кириллица в имени файла");
eq(R.routesFileName({ name: "a/b|c:d", id: "p1" }), "zapretpp-groups-a_b_c_d.json", "служебные символы");
eq(R.routesFileName({ name: "", id: "p7" }), "zapretpp-groups-p7.json", "пустое имя");

// разбор файла групп на клиенте
function throwsMsg(fn) { try { fn(); return ""; } catch (e) { return e.message; } }
eq(throwsMsg(function () { R.routesParseImport("{oops"); }), "Это не JSON-файл", "не JSON");
eq(throwsMsg(function () { R.routesParseImport("[]"); }), "Это не файл групп Zapret++", "массив");
eq(throwsMsg(function () { R.routesParseImport('{"format":"x"}'); }), "Это не файл групп Zapret++", "чужой формат");
eq(throwsMsg(function () { R.routesParseImport('{"format":"zapretpp-groups","groups":[]}'); }), "", "верный файл");
eq(throwsMsg(function () { R.routesParseImport(" ".repeat(2000001)); }).length > 0, true, "слишком большой");

// guarded: ошибка показывается, успех проходит насквозь
(async function () {
  const said = [];
  global.say = function (text, isError) { said.push([text, isError]); };
  const bad = R.guarded(async function () { throw new Error("Профиль не найден"); });
  eq(await bad(), undefined, "guarded: после ошибки результата нет");
  eq(said, [["Профиль не найден", true]], "guarded: ошибка показана пользователю");
  const good = R.guarded(async function (a, b) { return a + b; });
  eq(await good(2, 3), 5, "guarded: аргументы и результат проходят");
  eq(said.length, 1, "guarded: при успехе тихо");
  fails.forEach(function (f) { console.log("FAIL " + f); });
  console.log(fails.length ? "FAILED" : "OK");
  process.exit(fails.length ? 1 : 0);
})();
