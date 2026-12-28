"use strict";

const deletedDomains = new Map();

function domainRoute(profile, group) {
  if (profile.enabled === false) return group && group.pin ? "Доступ заблокирован" : "профиль выключен";
  const ext = serversExt();
  const pool = (ext.pools || {})[profile.id] || [];
  const broken = ((ext.pin_broken || {})[profile.id] || {});
  if (group && group.pin) return broken[group.id] ? "Доступ заблокирован" : group.pin;
  if (pool.length === 1) return pool[0].name;
  return "Автовыбор";
}

function coveringRule(group, domain) {
  return group.domains.find(rule => {
    if (rule.startsWith("full:")) return rule.slice(5) === domain;
    const suffix = rule.replace(/^domain:/, "");
    return !suffix.includes(":") && (domain === suffix || domain.endsWith("." + suffix));
  });
}

function makeDomainPreview(field, getProfile, getGroup, quick) {
  const box = el("div", "domain-preview");
  box.setAttribute("aria-live", "polite");
  const refresh = () => {
    box.replaceChildren();
    const profile = getProfile();
    if (!profile) return;
    const groups = profile.groups || [];
    const words = field.value.trim().split(quick ? /[\s,;]+/ : /[,\n]+/);
    for (const value of new Set(words)) {
      let domain = value.trim().toLowerCase().replace(/^.*?:\/\//, "").split(/[/?]/)[0];
      if (quick) domain = domain.split("@").pop().split(":")[0].replace(/^\.+|\.+$/g, "").replace(/^www\./, "");
      else domain = domain.replace(/^(\*\.|\.)+/, "");
      if (!domain || !domain.includes(".")) continue;
      const exact = groups.find(g => g.domains.includes(domain));
      const service = services.find(s => (s.domains || []).some(rule => domain === rule || domain.endsWith("." + rule)));
      const name = getGroup() || (service ? service.name : "Прочее");
      const dest = groups.find(g => g.name === name);
      const line = el("div", "domain-preview-line");
      if (exact) {
        line.appendChild(el("span", null, domain + " · уже в «" + exact.name + "» · " + domainRoute(profile, exact)));
        if (getGroup() && dest && dest.id !== exact.id) {
          let from = domainRoute(profile, exact), to = domainRoute(profile, dest);
          if (from === to && exact.pin_fp && dest.pin_fp && exact.pin_fp !== dest.pin_fp) {
            from += " (" + exact.pin_fp + ")";
            to += " (" + dest.pin_fp + ")";
          }
          const transfer = el("button", "tiny", "Перенести в «" + dest.name + "»");
          transfer.type = "button";
          if (from !== to || (exact.pin_fp || "") !== (dest.pin_fp || ""))
            line.appendChild(el("b", null, from + " → " + to));
          transfer.onclick = guarded(async function () {
            transfer.disabled = true;
            try {
              await api("/api/domains/transfer", {id:profile.id, source:exact.id, target:dest.id, domain});
              await reload();
              refresh();
            } finally { transfer.disabled = false; }
          });
          line.appendChild(transfer);
        }
      } else {
        for (const g of groups) {
          const parent = coveringRule(g, domain);
          if (parent) line.appendChild(el("span", null, domain + " · уже покрыт " + parent + " · «" +
            g.name + "» · " + domainRoute(profile, g)));
        }
        line.appendChild(el("span", null, domain + " → «" + name + "» · " + domainRoute(profile, dest)));
      }
      for (const other of state.profiles) {
        if (other.id === profile.id || other.enabled === false) continue;
        for (const g of other.groups || []) {
          const rule = coveringRule(g, domain);
          if (rule) line.appendChild(el("span", null, other.name + " / «" + g.name + "» · " +
            rule + " · " + domainRoute(other, g)));
        }
      }
      box.appendChild(line);
    }
  };
  field.addEventListener("input", refresh);
  box.refresh = refresh;
  return box;
}

function rememberDomainUndo(token, profile, group, domain) {
  const entry = {token, profile:profile.id, group:group.id, name:group.name, domain, until:Date.now()+10000};
  deletedDomains.set(token, entry);
  if (typeof uiToast === "function") {
    uiToast("Удалён " + domain, {
      token, duration: 10000, actionLabel: "Отменить",
      onAction: guarded(async function () {
        const cur = deletedDomains.get(token);
        if (!cur || Date.now() >= cur.until) return;
        await api("/api/domains/undo", {token});
        deletedDomains.delete(token);
        await reload();
      }),
    });
  }
  setTimeout(() => {
    deletedDomains.delete(token);
    const row = document.querySelector('[data-undo-token="' + token + '"]');
    if (row) {
      const ghost = row.closest(".removed-group");
      row.remove();
      if (ghost && !ghost.querySelector("[data-undo-token]")) ghost.remove();
    }
  }, 10000);
}

function domainUndoList(profile, group) {
  const box = el("div", "undo-list");
  for (const entry of deletedDomains.values()) {
    if (entry.profile !== profile.id || entry.name !== group.name || entry.until <= Date.now()) continue;
    const row = el("div", "domain-preview-line");
    row.dataset.undoToken = entry.token;
    row.appendChild(el("span", null, "Удалён " + entry.domain));
    const undo = el("button", "tiny", "Отменить");
    undo.type = "button";
    undo.onclick = guarded(async function () {
      if (Date.now() >= entry.until || undo.disabled) return;
      undo.disabled = true;
      try {
        await api("/api/domains/undo", {token:entry.token});
        deletedDomains.delete(entry.token);
        if (typeof uiDismissToast === "function") uiDismissToast(entry.token);
        await reload();
      } finally { undo.disabled = false; }
    });
    row.appendChild(undo);
    box.appendChild(row);
  }
  return box;
}
