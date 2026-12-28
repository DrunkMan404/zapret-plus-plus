"use strict";

// Взаимодействия по мотивам open-ui (21ar/open-ui):
//   - скользящий индикатор активной вкладки (ref 1471171147);
//   - встроенное подтверждение и аккуратный диалог (ref 1911637659, 1652307974);
//   - компактное меню действий на карточке профиля/группы (ref 1379141033);
//   - тикер процентов для прогресса (ref 1932119436);
//   - плавающий toast с полоской обратного отсчёта и отменой (Toast + Delete).
// Прямых fetch здесь нет: запросы делает вызывающий код через api().

function uiReducedMotion() {
  try {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  } catch (e) {
    return false;
  }
}

// ---- скользящий индикатор активной вкладки ----

let _tabIndicatorEl = null;

function syncTabIndicator() {
  const wrap = document.querySelector("#tabs .tabs-inner");
  if (!wrap) return;
  if (!_tabIndicatorEl || !wrap.contains(_tabIndicatorEl)) {
    _tabIndicatorEl = document.createElement("span");
    _tabIndicatorEl.className = "tab-indicator";
    _tabIndicatorEl.setAttribute("aria-hidden", "true");
    wrap.appendChild(_tabIndicatorEl);
    wrap.classList.add("has-indicator");
  }
  const active = wrap.querySelector(".tab.is-active");
  if (!active || active.offsetWidth === 0) {
    _tabIndicatorEl.style.width = "0px";
    _tabIndicatorEl.style.opacity = "0";
    return;
  }
  _tabIndicatorEl.style.opacity = "1";
  _tabIndicatorEl.style.width = active.offsetWidth + "px";
  _tabIndicatorEl.style.transform = "translateX(" + active.offsetLeft + "px)";
}

function initTabIndicator() {
  const wrap = document.querySelector("#tabs .tabs-inner");
  if (!wrap) return;
  new MutationObserver(syncTabIndicator).observe(wrap, {
    attributes: true, subtree: true, attributeFilter: ["class"],
  });
  window.addEventListener("resize", syncTabIndicator);
  requestAnimationFrame(syncTabIndicator);
  setTimeout(syncTabIndicator, 120);
  if (document.fonts && document.fonts.ready) {
    document.fonts.ready.then(syncTabIndicator).catch(function () {});
  }
}

// ---- встроенное подтверждение (2 шага прямо в строке) ----

function uiInlineConfirm(triggerBtn, opts) {
  const o = opts || {};
  const label = o.label || "Подтвердить";
  const cancelLabel = o.cancelLabel || "Отмена";
  const timeout = o.timeout || 4500;
  let strip = null;
  let timer = null;

  function revert() {
    if (timer) { clearTimeout(timer); timer = null; }
    if (strip) { strip.remove(); strip = null; }
    triggerBtn.classList.remove("hidden");
  }

  function show() {
    if (strip || triggerBtn.disabled) return;
    strip = document.createElement("span");
    strip.className = "inline-confirm";
    const yes = document.createElement("button");
    yes.type = "button";
    yes.className = "tiny danger";
    yes.textContent = label;
    const no = document.createElement("button");
    no.type = "button";
    no.className = "tiny ghost";
    no.textContent = cancelLabel;
    strip.appendChild(yes);
    strip.appendChild(no);

    yes.addEventListener("click", function () {
      if (timer) { clearTimeout(timer); timer = null; }
      yes.disabled = no.disabled = true;
      Promise.resolve()
        .then(function () { return o.onConfirm ? o.onConfirm() : undefined; })
        .catch(function (e) {
          if (typeof say === "function") say((e && e.message) || String(e), true);
        })
        .finally(revert);
    });
    no.addEventListener("click", revert);
    strip.addEventListener("keydown", function (e) {
      if (e.key === "Escape") {
        e.preventDefault();
        revert();
        triggerBtn.focus();
      }
    });

    triggerBtn.classList.add("hidden");
    triggerBtn.parentNode.insertBefore(strip, triggerBtn.nextSibling);
    yes.focus();
    timer = setTimeout(revert, timeout);
  }

  triggerBtn.addEventListener("click", function (e) {
    e.preventDefault();
    e.stopPropagation();
    show();
  });
  return { show: show, revert: revert };
}

// ---- аккуратный диалог подтверждения ----

function uiConfirmDialog(title, text, confirmLabel, danger) {
  return new Promise(function (resolve) {
    let settled = false;
    const dlg = document.createElement("dialog");
    dlg.className = "dlg confirm-dlg";

    const h = document.createElement("h2");
    h.textContent = title || "Подтвердить";
    dlg.appendChild(h);

    String(text || "").split(/\n\n+/).forEach(function (part) {
      const p = document.createElement("p");
      p.className = "hint";
      p.textContent = part;
      dlg.appendChild(p);
    });

    const row = document.createElement("div");
    row.className = "dlg-row";
    const cancel = document.createElement("button");
    cancel.type = "button";
    cancel.className = "ghost";
    cancel.textContent = "Отмена";
    const ok = document.createElement("button");
    ok.type = "button";
    ok.className = danger ? "danger" : "primary";
    ok.textContent = confirmLabel || "Подтвердить";
    row.appendChild(cancel);
    row.appendChild(ok);
    dlg.appendChild(row);

    function finish(val) {
      if (settled) return;
      settled = true;
      if (dlg.open) dlg.close();
      dlg.remove();
      resolve(val);
    }

    cancel.addEventListener("click", function () { finish(false); });
    ok.addEventListener("click", function () { finish(true); });
    dlg.addEventListener("cancel", function (e) {
      e.preventDefault();
      finish(false);
    });
    dlg.addEventListener("click", function (e) {
      if (e.target === dlg) finish(false);
    });

    document.body.appendChild(dlg);
    if (typeof dlg.showModal === "function") dlg.showModal();
    else dlg.open = true;
  });
}

// ---- контекстное меню действий (поповер) ----

let _openActionMenu = null;

function _closeOpenActionMenu() {
  if (_openActionMenu) {
    const closeFn = _openActionMenu;
    _openActionMenu = null;
    closeFn();
  }
}

document.addEventListener("click", function (e) {
  if (_openActionMenu && (!e.target.closest || !e.target.closest(".action-menu"))) {
    _closeOpenActionMenu();
  }
});

document.addEventListener("keydown", function (e) {
  if (e.key === "Escape" && _openActionMenu) {
    _closeOpenActionMenu();
  }
});

function uiActionMenu(ariaLabel, items) {
  const wrap = document.createElement("div");
  wrap.className = "action-menu";

  const trigger = document.createElement("button");
  trigger.type = "button";
  trigger.className = "tiny ghost action-menu-btn";
  trigger.setAttribute("aria-haspopup", "menu");
  trigger.setAttribute("aria-expanded", "false");
  trigger.setAttribute("aria-label", ariaLabel);
  trigger.title = ariaLabel;
  trigger.textContent = "⋯";

  const pop = document.createElement("div");
  pop.className = "action-popover hidden";
  pop.setAttribute("role", "menu");

  let resetFns = [];

  function close() {
    pop.classList.add("hidden");
    trigger.setAttribute("aria-expanded", "false");
    resetFns.forEach(function (fn) { fn(); });
    if (_openActionMenu === close) _openActionMenu = null;
  }

  function open() {
    _closeOpenActionMenu();
    pop.classList.remove("hidden");
    trigger.setAttribute("aria-expanded", "true");
    _openActionMenu = close;
    const first = pop.querySelector(".action-item:not(:disabled)");
    if (first) first.focus();
  }

  trigger.addEventListener("click", function (e) {
    e.stopPropagation();
    if (pop.classList.contains("hidden")) open();
    else close();
  });

  pop.addEventListener("keydown", function (e) {
    const btns = Array.prototype.slice.call(
      pop.querySelectorAll("button.action-item:not(.hidden):not(:disabled)")
    );
    const idx = btns.indexOf(document.activeElement);
    if (e.key === "ArrowDown" && btns.length) {
      e.preventDefault();
      btns[(idx + 1) % btns.length].focus();
    } else if (e.key === "ArrowUp" && btns.length) {
      e.preventDefault();
      btns[(idx - 1 + btns.length) % btns.length].focus();
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      close();
      trigger.focus();
    }
  });

  (items || []).forEach(function (item) {
    if (!item) return;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "action-item" + (item.danger ? " danger" : "");
    btn.setAttribute("role", "menuitem");
    btn.textContent = item.label;

    if (item.confirmText) {
      let confirmRow = null;
      let timer = null;
      function reset() {
        if (timer) { clearTimeout(timer); timer = null; }
        if (confirmRow) { confirmRow.remove(); confirmRow = null; }
        btn.classList.remove("hidden");
      }
      resetFns.push(reset);
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        if (confirmRow) return;
        confirmRow = document.createElement("div");
        confirmRow.className = "inline-confirm action-confirm";
        const note = item.confirmNote ? document.createElement("span") : null;
        if (note) {
          note.className = "action-confirm-note";
          note.textContent = item.confirmNote;
          confirmRow.appendChild(note);
        }
        const yes = document.createElement("button");
        yes.type = "button";
        yes.className = "tiny danger";
        yes.textContent = item.confirmText;
        const no = document.createElement("button");
        no.type = "button";
        no.className = "tiny ghost";
        no.textContent = "Отмена";
        confirmRow.appendChild(yes);
        confirmRow.appendChild(no);
        yes.addEventListener("click", function (ev) {
          ev.stopPropagation();
          close();
          if (item.onClick) item.onClick();
        });
        no.addEventListener("click", function (ev) {
          ev.stopPropagation();
          reset();
          btn.focus();
        });
        btn.classList.add("hidden");
        pop.insertBefore(confirmRow, btn.nextSibling);
        yes.focus();
        timer = setTimeout(reset, 4000);
      });
    } else {
      btn.addEventListener("click", function (e) {
        e.stopPropagation();
        close();
        if (item.onClick) item.onClick();
      });
    }
    pop.appendChild(btn);
  });

  wrap.appendChild(trigger);
  wrap.appendChild(pop);
  return wrap;
}

// ---- тикер процентов для полосы прогресса ----

let _pctValue = 0;
let _pctRaf = null;

function uiTweenPercent(targetEl, targetPct) {
  const goal = Math.max(0, Math.min(100, Math.round(targetPct)));
  if (_pctRaf) { cancelAnimationFrame(_pctRaf); _pctRaf = null; }
  if (uiReducedMotion()) {
    _pctValue = goal;
    targetEl.textContent = goal + "%";
    return;
  }
  const start = _pctValue;
  const started = performance.now();
  const dur = 200;
  function frame(now) {
    const t = Math.min(1, (now - started) / dur);
    const eased = 1 - Math.pow(1 - t, 3);
    const cur = Math.round(start + (goal - start) * eased);
    _pctValue = cur;
    targetEl.textContent = cur + "%";
    if (t < 1) _pctRaf = requestAnimationFrame(frame);
    else _pctRaf = null;
  }
  _pctRaf = requestAnimationFrame(frame);
}

function uiUpdateProgress(percent, active) {
  const box = document.getElementById("progress");
  if (!box) return;
  let head = box.querySelector(".progress-head");
  let pctEl = box.querySelector(".progress-pct");
  if (!head) {
    const title = box.querySelector(".progress-title");
    if (!title) return;
    head = document.createElement("div");
    head.className = "progress-head";
    title.parentNode.insertBefore(head, title);
    head.appendChild(title);
    pctEl = document.createElement("span");
    pctEl.className = "progress-pct";
    pctEl.textContent = "";
    head.appendChild(pctEl);
  }
  box.classList.toggle("is-live", !!active);
  if (!active || percent === null || percent === undefined || !isFinite(percent)) {
    if (_pctRaf) { cancelAnimationFrame(_pctRaf); _pctRaf = null; }
    _pctValue = 0;
    if (pctEl) pctEl.textContent = "";
    return;
  }
  uiTweenPercent(pctEl, percent);
}

// ---- плавающие toast-уведомления с обратным отсчётом ----

const _toasts = new Map();
let _toastStack = null;
const MAX_TOASTS = 4;

function _ensureToastStack() {
  if (!_toastStack || !document.body.contains(_toastStack)) {
    _toastStack = document.createElement("div");
    _toastStack.className = "toast-stack";
    _toastStack.setAttribute("aria-live", "polite");
    _toastStack.setAttribute("aria-atomic", "false");
    document.body.appendChild(_toastStack);
  }
  return _toastStack;
}

function uiDismissToast(token) {
  if (!token) return;
  const entry = _toasts.get(token);
  if (!entry) return;
  _toasts.delete(token);
  if (entry.timer) clearTimeout(entry.timer);
  entry.node.classList.add("is-leaving");
  setTimeout(function () { entry.node.remove(); }, uiReducedMotion() ? 0 : 180);
}

function uiToast(text, opts) {
  if (!text) return null;
  const o = opts || {};
  const duration = o.duration !== undefined ? o.duration : (o.isError ? 8000 : 4500);
  const token = o.token || ("t-" + Date.now() + "-" + Math.random().toString(36).slice(2, 7));
  if (o.token && _toasts.has(o.token)) uiDismissToast(o.token);

  const stack = _ensureToastStack();
  while (_toasts.size >= MAX_TOASTS) {
    const oldest = _toasts.keys().next().value;
    uiDismissToast(oldest);
  }

  const node = document.createElement("div");
  node.className = "toast" + (o.isError ? " toast-err" : "");
  node.setAttribute("role", o.isError ? "alert" : "status");
  node.style.setProperty("--toast-ms", duration + "ms");

  const body = document.createElement("div");
  body.className = "toast-body";
  const msg = document.createElement("span");
  msg.className = "toast-text";
  msg.textContent = text;
  body.appendChild(msg);

  const ctrls = document.createElement("div");
  ctrls.className = "toast-actions";
  if (o.actionLabel && typeof o.onAction === "function") {
    const act = document.createElement("button");
    act.type = "button";
    act.className = "tiny primary";
    act.textContent = o.actionLabel;
    act.addEventListener("click", function () {
      if (act.disabled) return;
      act.disabled = true;
      Promise.resolve()
        .then(function () { return o.onAction(); })
        .catch(function (e) {
          if (typeof say === "function") say((e && e.message) || String(e), true);
        })
        .finally(function () { uiDismissToast(token); });
    });
    ctrls.appendChild(act);
  }

  const closeBtn = document.createElement("button");
  closeBtn.type = "button";
  closeBtn.className = "toast-close";
  closeBtn.setAttribute("aria-label", "Закрыть уведомление");
  closeBtn.textContent = "×";
  closeBtn.addEventListener("click", function () { uiDismissToast(token); });
  ctrls.appendChild(closeBtn);
  body.appendChild(ctrls);
  node.appendChild(body);

  if (duration > 0) {
    const bar = document.createElement("div");
    bar.className = "toast-bar";
    bar.setAttribute("aria-hidden", "true");
    node.appendChild(bar);
  }

  stack.appendChild(node);
  const timer = duration > 0 ? setTimeout(function () { uiDismissToast(token); }, duration) : null;
  _toasts.set(token, { node: node, timer: timer });
  return token;
}

if (typeof document !== "undefined") {
  initTabIndicator();
}
