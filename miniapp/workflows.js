"use strict";

const sections = byId("sections");
let isAdmin = false;
let currentSection = "clients";
const statuses = {
  pending:"Ожидает", applying:"Требует сверки", approved:"Одобрена", rejected:"Отклонено",
  claimed:"Ожидает подтверждения", applied:"Подтверждён", cancelled:"Отменён",
};

function button(label, handler) {
  const item = element("button", label);
  item.type = "button";
  item.onclick = handler;
  return item;
}

function view(title) {
  const active = showDetail(title);
  return {
    active: () => active === screen,
    report: text => { if (active === screen) notice.textContent = text; },
    add: node => { if (active === screen) detail.append(node); },
  };
}

function card(title, text) {
  const item = element("article", undefined, "record");
  item.append(element("h2", title), element("p", text, "lines"));
  return item;
}

function actions(parent, ...items) {
  const row = element("div", undefined, "actions");
  row.append(...items);
  parent.append(row);
}

function choice(items, selected) {
  const input = element("select");
  input.append(...items.map(([value, name]) => option(name, value)));
  if (selected !== undefined) input.value = selected;
  return input;
}

function confirmAction(message) {
  const hasTelegramBridge = window.parent !== window
    || Boolean(window.TelegramWebviewProxy)
    || Boolean(window.external?.notify);
  if (hasTelegramBridge && tg?.isVersionAtLeast?.("6.2")) {
    return new Promise(resolve => tg.showConfirm(message, resolve));
  }
  return Promise.resolve(window.confirm(message));
}

async function submitOperation(control, path, body, after) {
  control.disabled = true;
  try {
    const result = await api(path, body);
    await after(result);
  } catch (error) {
    notice.textContent = error.message;
  } finally {
    control.disabled = false;
  }
}

async function privateAsset(path) {
  const result = await fetch("api/" + path, {headers: {"X-Telegram-Init-Data": tg.initData}});
  if (!result.ok) throw new Error("Не удалось получить файл.");
  return result.blob();
}

function subscriptionQrControls(title, path, subscriptionUrl = "") {
  const qrBtn = button("QR-код", openQrModal);
  qrBtn.classList.add("btn-primary");
  qrBtn.setAttribute("aria-label", "Открыть QR-код подписки");
  let png;
  let loading;

  function prepare() {
    if (png) return Promise.resolve(png);
    if (!loading) {
      loading = privateAsset(path).then(blob => {
        png = blob;
        return png;
      }).finally(() => { loading = undefined; });
    }
    return loading;
  }

  async function openQrModal() {
    document.querySelector(".qr-modal-backdrop")?.remove();
    const backdrop = element("div", undefined, "qr-modal-backdrop");
    const modal = element("div", undefined, "qr-modal");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-label", "QR-код подписки");

    const heading = element("h2", title || "QR-код подписки");
    const subtitle = element("small", "Отсканируйте камерой или поделитесь");
    const frame = element("div", "Загружаем QR-код…", "qr-modal-frame");
    const status = element("small", undefined, "qr-status");
    status.setAttribute("role", "status");

    const shareBtn = button("Поделиться", shareQr);
    shareBtn.classList.add("btn-primary");
    const closeBtn = button("Закрыть", closeModal);
    const modalActions = element("div", undefined, "qr-modal-actions");
    modalActions.append(shareBtn, closeBtn);

    modal.append(heading, subtitle, frame, status, modalActions);
    backdrop.append(modal);

    function onKeyDown(event) {
      if (event.key === "Escape") closeModal();
    }

    function closeModal() {
      document.removeEventListener("keydown", onKeyDown);
      backdrop.remove();
    }

    backdrop.onclick = event => {
      if (event.target === backdrop) closeModal();
    };
    document.addEventListener("keydown", onKeyDown);

    async function shareQr() {
      if (!png) {
        shareBtn.disabled = true;
        status.textContent = "Подготавливаем QR-код…";
        try {
          await prepare();
          status.textContent = "QR-код готов. Нажмите «Поделиться» ещё раз.";
        } catch (error) {
          status.textContent = error.message;
        } finally {
          shareBtn.disabled = false;
        }
        return;
      }
      shareBtn.disabled = true;
      status.textContent = "";
      try {
        const file = new File([png], "glebot-qr.png", {type:"image/png"});
        if (typeof navigator.share === "function") {
          if (!navigator.canShare || navigator.canShare({files:[file]})) {
            try {
              await navigator.share({files:[file], title:"QR-код подписки"});
              return;
            } catch (error) {
              if (error.name === "AbortError") return;
            }
          }
          if (subscriptionUrl) {
            try {
              await navigator.share({title:"Подписка GleBot", url:subscriptionUrl});
              return;
            } catch (error) {
              if (error.name === "AbortError") return;
            }
          }
        }
        if (subscriptionUrl && typeof tg?.openTelegramLink === "function") {
          tg.openTelegramLink("https://t.me/share/url?url=" + encodeURIComponent(subscriptionUrl));
          return;
        }
        if (typeof ClipboardItem === "function" && navigator.clipboard?.write) {
          try {
            await navigator.clipboard.write([new ClipboardItem({"image/png": png})]);
            status.textContent = "QR-код скопирован — вставьте его в нужный чат.";
            return;
          } catch {}
        }
        status.textContent = "Поделиться на этом устройстве недоступно. Скопируйте ссылку в кабинете.";
      } finally {
        shareBtn.disabled = false;
      }
    }

    document.body.append(backdrop);
    shareBtn.focus();
    try {
      const url = URL.createObjectURL(await prepare());
      if (!backdrop.isConnected) {
        URL.revokeObjectURL(url);
        return;
      }
      const image = element("img");
      image.alt = "QR-код подписки";
      image.onload = image.onerror = () => URL.revokeObjectURL(url);
      image.src = url;
      frame.replaceChildren(image);
    } catch (error) {
      if (backdrop.isConnected) {
        frame.textContent = "Не удалось загрузить QR-код";
        status.textContent = error.message;
      }
    }
  }

  prepare().catch(() => {});
  return [qrBtn];
}

function copyButton(parent, value) {
  const btn = button("Копировать ссылку", async () => {
    try {
      await navigator.clipboard.writeText(value);
      notice.textContent = "Ссылка скопирована.";
    } catch {
      const input = element("input");
      input.readOnly = true;
      input.value = value;
      parent.append(input);
      input.select();
    }
  });
  btn.classList.add("btn-primary");
  return btn;
}

function addInboundField(parent, record, clientId) {
  const panel = element("fieldset", undefined, "client-inbounds");
  const legend = element("legend", "Инбаунды");
  const header = element("div", undefined, "client-inbound-header");
  const summary = element("p", "", "client-inbound-summary");
  const settings = button("Настроить", configure);
  const editor = element("div", undefined, "client-inbound-editor");
  const message = element("p", "", "client-inbound-message");
  message.setAttribute("role", "status");
  let attached = record.inbounds;

  function showCurrent() {
    legend.textContent = "Инбаунды · " + attached.length;
    summary.textContent = attached.map(row => row.name).join(" · ") || "Инбаунды не назначены";
    editor.replaceChildren();
    settings.hidden = false;
  }

  async function configure() {
    if (panel.disabled) return;
    panel.disabled = true;
    message.textContent = "";
    try {
      const {inbounds} = await api("create-options");
      const choices = new Map([...attached, ...inbounds].map(row => [row.id, row]));
      const initial = new Set(attached.map(row => row.id));
      const checklist = element("div", undefined, "client-inbound-list");
      const preview = element("p", "", "client-inbound-preview");
      preview.setAttribute("aria-live", "polite");
      const checked = new Map();
      for (const [id, row] of choices) {
        const label = element("label", undefined, "client-inbound-choice");
        const input = element("input");
        input.type = "checkbox";
        input.checked = initial.has(id);
        input.onchange = updatePreview;
        label.append(input, element("span", row.name));
        checked.set(id, input);
        checklist.append(label);
      }
      const save = button("Сохранить", saveChanges);
      const cancel = button("Отмена", () => { showCurrent(); message.textContent = ""; });
      editor.replaceChildren(checklist, preview);
      actions(editor, save, cancel);
      settings.hidden = true;
      updatePreview();

      function changes() {
        const added = [];
        const removed = [];
        for (const [id, input] of checked) {
          if (input.checked && !initial.has(id)) added.push(choices.get(id));
          if (!input.checked && initial.has(id)) removed.push(choices.get(id));
        }
        return {added, removed};
      }

      function updatePreview() {
        const {added, removed} = changes();
        const lines = [];
        if (added.length) lines.push("Добавить: " + added.map(row => row.name).join(", "));
        if (removed.length) lines.push("Убрать: " + removed.map(row => row.name).join(", "));
        preview.textContent = lines.join("\n");
        save.disabled = !lines.length;
      }

      async function saveChanges() {
        if (panel.disabled || save.disabled) return;
        panel.disabled = true;
        const {added, removed} = changes();
        try {
          const counts = [added.length ? "добавить " + added.length : "",
            removed.length ? "убрать " + removed.length : ""].filter(Boolean).join(", ");
          if (!(await confirmAction("Сохранить привязки для «" + record.email + "» (" + counts + ")?"))) return;
          message.textContent = "Сохраняем изменения…";
          const path = "clients/" + record.id + "/actions";
          let error = "";
          try {
            for (const row of added) await api(path, {action:"attach", value:row.id});
            for (const row of removed) await api(path, {action:"detach", value:row.id});
          } catch (failure) {
            error = failure.message;
          }
          try {
            const updated = (await api("clients/" + clientId)).records.find(row => row.id === record.id);
            if (!updated) throw new Error("Запись недоступна.");
            attached = updated.inbounds;
            showCurrent();
            message.textContent = error ? error + " Показаны текущие привязки." : "Привязки сохранены.";
          } catch {
            showCurrent();
            settings.disabled = true;
            message.textContent = "Не удалось обновить список после сохранения. Откройте карточку заново.";
          }
        } finally {
          panel.disabled = false;
        }
      }
    } catch (error) {
      message.textContent = error.message;
    } finally {
      panel.disabled = false;
    }
  }

  header.append(summary, settings);
  panel.append(legend, header, editor, message);
  parent.append(panel);
  showCurrent();
}

function addRecordActions(parent, record, updateSummary) {
  const group = element("div", undefined, "compact-group record-settings-group");
  const panel = element("details", undefined, "compact-acc record-settings");
  panel.append(accSummary("Настройки записи"));
  const panelBody = element("div", undefined, "compact-acc-body");
  panel.append(panelBody);
  const path = "clients/" + record.id + "/actions";
  const list = element("div", undefined, "record-setting-list");
  const editor = element("div", undefined, "record-setting-editor");
  editor.id = "record-setting-editor-" + record.id;
  const message = element("p", "", "record-setting-message");
  message.setAttribute("role", "status");
  const groupName = value => value || "Без группы";
  const limitName = value => value ? String(value) : "Без лимита";
  const expiryName = value => !value ? "Бессрочно" : value < 0 ? "С первого подключения" :
    new Intl.DateTimeFormat("ru", {timeZone:"Europe/Moscow"}).format(value);
  let busy = false;
  let editVersion = 0;
  let expandedRow = null;

  function settingsRow(label, read, open) {
    const row = open ? button("", () => {
      if (expandedRow === row) {
        closeEditor();
      } else if (!busy) {
        closeEditor();
        expandedRow = row;
        row.setAttribute("aria-expanded", "true");
        branch.append(editor);
        return open();
      }
    }) : element("div");
    row.className = "record-setting-row";
    const value = element("span", read(), "record-setting-value");
    row.append(element("span", label), value);
    if (open) {
      row.setAttribute("aria-expanded", "false");
      row.setAttribute("aria-controls", editor.id);
      const chevron = element("span", "›", "record-setting-chevron");
      chevron.setAttribute("aria-hidden", "true");
      row.append(chevron);
    }
    const branch = element("div", undefined, "record-setting-branch");
    branch.append(row);
    list.append(branch);
    return () => { value.textContent = read(); };
  }

  function closeEditor() {
    editVersion++;
    if (expandedRow) expandedRow.setAttribute("aria-expanded", "false");
    expandedRow = null;
    editor.replaceChildren();
  }

  async function apply(control, action, value, after, confirmation) {
    if (busy) return;
    busy = true;
    control.disabled = true;
    try {
      if (confirmation && !(await confirmAction(confirmation))) return;
      message.textContent = "";
      const result = await api(path, {action, value, confirm:Boolean(confirmation)});
      after(result);
    } catch (error) {
      message.textContent = error.message;
    } finally {
      busy = false;
      control.disabled = false;
    }
  }

  async function edit(label, options, current, action, parse, after, hint) {
    if (busy) return;
    const version = ++editVersion;
    message.textContent = "";
    editor.replaceChildren();
    try {
      const values = await options();
      if (version !== editVersion || !panel.open) return;
      const select = choice(values, current);
      select.setAttribute("aria-label", label);
      const save = button("Сохранить", () => {
        const value = parse(select.value);
        return apply(save, action, value, result => {
          after(value, result);
          closeEditor();
          message.textContent = "Настройки сохранены.";
        });
      });
      save.hidden = true;
      select.onchange = () => { save.hidden = !select.value || select.value === String(current); };
      if (hint) editor.append(element("p", hint, "record-setting-message"));
      actions(editor, select, save, button("Отмена", closeEditor));
    } catch (error) {
      if (version === editVersion) message.textContent = error.message;
    }
  }

  const showLimit = settingsRow("Лимит устройств", () => limitName(record.limitIp), () =>
    edit("Лимит устройств", () => [...new Set([record.limitIp || 0,1,2,3,5,0])].map(value => [value, limitName(value)]),
      record.limitIp || 0, "limit", Number, value => {
        record.limitIp = value;
        showLimit();
        updateSummary();
      }));
  const showGroup = settingsRow("Группа", () => groupName(record.group), () =>
    edit("Группа", async () => {
      const {groups} = await api("create-options");
      const names = [...new Set([record.group || "", "", ...groups])];
      return names.map(name => ["g:" + name, groupName(name)]);
    }, "g:" + (record.group || ""), "group", value => value.slice(2), value => {
      record.group = value;
      showGroup();
      updateSummary();
    }));
  const showExpiry = settingsRow("Срок", () => expiryName(record.expiryTime), () => {
    const current = record.expiryTime ? "" : "0";
    return edit("Срок", () => [["", "Выберите срок"], [1, "1 месяц"], [3, "3 месяца"],
      [6, "6 месяцев"], [12, "1 год"], [0, "Бессрочно"]], current, "term", Number, (_, result) => {
      record.expiryTime = result.expiryTime;
      showExpiry();
      updateSummary();
    }, "Новый срок считается от даты сохранения.");
  });
  const showContactEmail = settingsRow("Контактный email", () => record.contactEmail || "Не указан", () => {
    if (busy) return;
    editVersion++;
    message.textContent = "";
    const input = element("input");
    input.type = "email";
    input.maxLength = 120;
    input.autocapitalize = "none";
    input.placeholder = "name@example.com";
    input.value = record.contactEmail || "";
    input.setAttribute("aria-label", "Контактный email");
    const save = button("Сохранить", () => {
      const value = input.value.trim().toLowerCase();
      if (value && !validEmail(value)) {
        message.textContent = "Введите корректный email.";
        input.focus();
        return;
      }
      return apply(save, "contact_email", value, result => {
        record.contactEmail = result.contactEmail;
        showContactEmail();
        updateSummary();
        closeEditor();
        message.textContent = value ? "Контактный email сохранён." : "Контактный email очищен.";
        load(false).catch(() => {});
      });
    });
    const controls = [save];
    if (record.contactEmail) {
      const clear = button("Очистить", () => apply(clear, "contact_email", "", () => {
        record.contactEmail = "";
        showContactEmail();
        updateSummary();
        closeEditor();
        message.textContent = "Контактный email очищен.";
        load(false).catch(() => {});
      }));
      controls.push(clear);
    }
    controls.push(button("Отмена", closeEditor));
    editor.replaceChildren(input);
    actions(editor, ...controls);
    input.focus();
  });

  const accessLabel = () => record.enable ? "Приостановить доступ" : "Возобновить доступ";
  const access = button(accessLabel(), () => apply(access, "enabled", !record.enable, () => {
    record.enable = !record.enable;
    access.textContent = accessLabel();
    updateSummary();
    message.textContent = "Статус доступа обновлён.";
  }, accessLabel() + " для «" + record.email + "»?"));

  const extra = element("details", undefined, "compact-acc record-settings-extra");
  extra.append(accSummary("Дополнительные действия"));
  const extraBody = element("div", undefined, "compact-acc-body");
  const reset = button("Сбросить трафик", () => apply(reset, "reset", null, () => {
    message.textContent = "Счётчики трафика сброшены.";
  }, "Обнулить счётчики трафика записи «" + record.email + "»?"));
  const remove = button("Удалить запись", () => apply(remove, "delete", null, () => {
    const cards = parent.parentElement;
    parent.remove();
    if (!cards?.children.length) showDirectory();
    load(false).catch(error => { notice.textContent = error.message; });
  }, "Удалить запись «" + record.email + "» из 3x-ui? Доступ по этой записи будет потерян."));
  remove.className = "server-danger sub-renew-btn";
  const extraControls = element("div", undefined, "sub-actions-grid");
  extraControls.append(access, reset, remove);
  extraBody.append(extraControls);
  extra.append(extraBody);
  panelBody.append(list);
  addInboundField(panelBody, record, record.id);
  panel.addEventListener("toggle", () => { if (!panel.open) closeEditor(); });
  group.append(panel, extra);
  parent.append(group, message);
}

const accessTerms = [[30,"1 месяц"],[90,"3 месяца"],[180,"6 месяцев"],[365,"1 год"],[0,"Бессрочно"]];

function requestedTerm(row) {
  const term = accessTerms.find(([value]) => value === row.requested_days);
  return term ? " · Запрошенный срок: " + term[1] : "";
}

function formatStamp(value) {
  const num = Number(value);
  if (!Number.isFinite(num) || num <= 0) return "";
  const ms = num < 1e12 ? num * 1000 : num;
  return new Intl.DateTimeFormat("ru", {
    timeZone: "Europe/Moscow", day: "2-digit", month: "2-digit", year: "numeric",
    hour: "2-digit", minute: "2-digit",
  }).format(ms) + " МСК";
}

function subscriptionStatusBadge(row) {
  const state = !row.enable ? "paused" : row.expiryTime > 0 && row.expiryTime <= Date.now() ? "expired" : "active";
  const badge = element("span", {active:"Активна", expired:"Срок истёк", paused:"Приостановлена"}[state], "subscription-status");
  badge.dataset.status = state;
  return badge;
}

function kvRow(label, value, accent = false) {
  const row = element("div", undefined, "kv-row");
  row.append(
    element("span", label, "kv-label"),
    element("span", String(value), accent ? "kv-val kv-accent" : "kv-val"),
  );
  return row;
}

function subscriptionSummary(row, {includeBadge = true} = {}) {
  const expiry = row.expiryTime > 0 ? new Intl.DateTimeFormat("ru", {timeZone:"Europe/Moscow"}).format(row.expiryTime)
    : row.expiryTime < 0 ? "с первого подключения" : "бессрочно";
  const item = element("div", undefined, "record-summary");
  if (includeBadge) item.append(subscriptionStatusBadge(row));
  const list = element("div", undefined, "kv-list");
  list.append(
    kvRow("Срок действия", expiry),
    kvRow("Устройства", row.limitIp || "без лимита"),
  );
  if (row.traffic) {
    const {total, month, monthSince, monthMixed} = row.traffic;
    const since = monthSince ? new Intl.DateTimeFormat("ru", {
      timeZone:"Europe/Moscow", day:"numeric", month:"short",
    }).format(monthSince * 1000) : "";
    const monthly = month === null ? "данные собираются" : serverBytes(month) +
      (monthMixed ? " · доступный период" : since ? " · с " + since : "");
    list.append(
      kvRow("Трафик за месяц", monthly),
      kvRow("Трафик за всё время", serverBytes(total), true),
    );
  }
  item.append(list);
  return item;
}

function accSummary(title, count) {
  const summary = element("summary");
  summary.append(element("span", title));
  if (count !== undefined && count !== null) {
    const meta = element("span", undefined, "acc-meta");
    meta.append(element("span", String(count), "acc-count"));
    summary.append(meta);
  }
  return summary;
}

function openAccessWizard(initialEmail = "") {
  document.documentElement.dataset.section = "subscriptions";
  const page = view("Новая подписка");
  const wizardState = {
    step: 1,
    name: "",
    email: initialEmail || "",
    devices: 3,
    days: 30,
  };
  const cardEl = element("article", undefined, "record wizard-card");
  const stepsBar = element("div", undefined, "wizard-steps");
  const body = element("div", undefined, "wizard-body");
  cardEl.append(stepsBar, body);
  page.add(cardEl);

  const termMap = new Map(accessTerms);
  const shortTerms = [[30,"1 мес"],[90,"3 мес"],[180,"6 мес"],[365,"1 год"],[0,"Бессрочно"]];

  function renderStepsBar() {
    stepsBar.replaceChildren(...[1, 2, 3].map(n => {
      const seg = element("span", undefined, "wizard-step-bar");
      if (n <= wizardState.step) seg.dataset.active = "true";
      return seg;
    }));
  }

  function validNameText(value) {
    const t = value.trim();
    return t.length >= 2 && t.length <= 48 && /^[A-Za-z .'-]+$/.test(t) && /[A-Za-z]/.test(t);
  }

  function renderStep() {
    if (!page.active()) return;
    renderStepsBar();
    body.replaceChildren();

    if (wizardState.step === 1) {
      const head = element("div", undefined, "wizard-head");
      head.append(
        element("h2", "Ваши данные"),
        element("small", "Шаг 1 из 3 · Чтобы владелец сервиса мог вас узнать"),
      );
      const form = element("form", undefined, "wizard-form");
      const nameInput = element("input");
      nameInput.maxLength = 48;
      nameInput.autocapitalize = "words";
      nameInput.placeholder = "Alex Petrov";
      nameInput.value = wizardState.name;
      field(form, "Имя (латиницей)", nameInput, "name");
      const nameErr = element("small", undefined, "field-error");
      nameErr.hidden = true;
      form.append(nameErr);

      const emailInput = element("input");
      emailInput.type = "email";
      emailInput.maxLength = 120;
      emailInput.autocapitalize = "none";
      emailInput.placeholder = "name@example.com";
      emailInput.value = wizardState.email;
      field(form, "Контактный email", emailInput, "email");
      form.append(element("small", "Резервный канал связи, если Telegram будет недоступен."));
      const emailErr = element("small", undefined, "field-error");
      emailErr.hidden = true;
      form.append(emailErr);

      nameInput.oninput = () => { wizardState.name = nameInput.value; nameErr.hidden = true; };
      emailInput.oninput = () => { wizardState.email = emailInput.value; emailErr.hidden = true; };

      const cancelBtn = button("Отмена", () => userHome());
      const nextBtn = element("button", "Далее", "btn-primary");
      nextBtn.type = "submit";
      const row = element("div", undefined, "wizard-actions");
      row.append(cancelBtn, nextBtn);
      form.append(row);

      form.onsubmit = event => {
        event.preventDefault();
        const nameOk = validNameText(nameInput.value);
        const emailOk = validEmail(emailInput.value);
        nameErr.textContent = nameOk ? "" : "Введите имя латиницей (от 2 до 48 знаков).";
        nameErr.hidden = nameOk;
        emailErr.textContent = emailOk ? "" : "Введите корректный email.";
        emailErr.hidden = emailOk;
        if (!nameOk || !emailOk) return;
        wizardState.name = nameInput.value.trim();
        wizardState.email = emailInput.value.trim().toLowerCase();
        wizardState.step = 2;
        renderStep();
      };
      body.append(head, form);
    } else if (wizardState.step === 2) {
      const head = element("div", undefined, "wizard-head");
      head.append(
        element("h2", "Параметры подписки"),
        element("small", "Шаг 2 из 3 · Выберите устройства и желаемый срок"),
      );
      const devGroup = element("div", undefined, "wizard-group");
      devGroup.append(element("div", "Количество устройств", "wizard-label"));
      const devPills = element("div", undefined, "wizard-pills cols-4");
      for (const d of [1, 2, 3, 5]) {
        const pill = button(String(d), () => { wizardState.devices = d; renderStep(); });
        pill.className = "wizard-pill tabular";
        pill.setAttribute("aria-pressed", String(wizardState.devices === d));
        devPills.append(pill);
      }
      devGroup.append(devPills);

      const termGroup = element("div", undefined, "wizard-group");
      termGroup.append(element("div", "Срок подписки", "wizard-label"));
      const termPills = element("div", undefined, "wizard-pills cols-3");
      for (const [val, lbl] of shortTerms) {
        const pill = button(lbl, () => { wizardState.days = val; renderStep(); });
        pill.className = "wizard-pill";
        pill.setAttribute("aria-pressed", String(wizardState.days === val));
        termPills.append(pill);
      }
      termGroup.append(termPills);

      const backBtn = button("Назад", () => { wizardState.step = 1; renderStep(); });
      const nextBtn = button("Далее", () => { wizardState.step = 3; renderStep(); });
      nextBtn.className = "btn-primary";
      const row = element("div", undefined, "wizard-actions");
      row.append(backBtn, nextBtn);
      body.append(head, devGroup, termGroup, row);
    } else {
      const head = element("div", undefined, "wizard-head");
      head.append(
        element("h2", "Проверьте заявку"),
        element("small", "Шаг 3 из 3 · После отправки её рассмотрит администратор"),
      );
      const summary = element("div", undefined, "kv-list wizard-summary");
      summary.append(
        kvRow("Имя", wizardState.name),
        kvRow("Email", wizardState.email),
        kvRow("Устройства", wizardState.devices),
        kvRow("Срок", termMap.get(wizardState.days) || "—", true),
      );
      const backBtn = button("Назад", () => { wizardState.step = 2; renderStep(); });
      const submitBtn = button("Отправить заявку", () => {
        submitOperation(submitBtn, "me/requests", {
          name: wizardState.name,
          email: wizardState.email,
          devices: wizardState.devices,
          days: wizardState.days,
        }, async result => {
          if (!page.active()) return;
          await userHome(true);
          notice.textContent = "Заявка №" + result.id + " отправлена.";
        });
      });
      submitBtn.className = "btn-primary";
      const row = element("div", undefined, "wizard-actions");
      row.append(backBtn, submitBtn);
      body.append(head, summary, row);
    }
  }

  renderStep();
}

async function userHome(showRequests = false) {
  document.documentElement.dataset.section = "subscriptions";
  const page = view("Личный кабинет");
  const newBtn = byId("new");
  newBtn.textContent = "+ Доступ";
  newBtn.hidden = false;
  newBtn.disabled = true;
  page.report("Загружаем подписки…");
  try {
    const data = await api("me/subscriptions");
    if (!page.active()) return;
    page.report("");
    newBtn.disabled = false;
    newBtn.onclick = () => openAccessWizard(data.contactEmail || "");

    const hasSubscriptions = Array.isArray(data.subscriptions) && data.subscriptions.length > 0;
    if (!hasSubscriptions) {
      const empty = card("Подписки", "У вас пока нет активных подписок.");
      const reqBtn = button("Запросить доступ", () => openAccessWizard(data.contactEmail || ""));
      reqBtn.className = "btn-primary";
      actions(empty, reqBtn);
      page.add(empty);
    }
    for (const row of data.subscriptions) {
      const item = element("article", undefined, "record sub-card");
      const head = element("div", undefined, "sub-head");
      head.append(element("h2", row.email), subscriptionStatusBadge(row));
      item.append(head, subscriptionSummary(row, {includeBadge: false}));
      const controls = element("div", undefined, "sub-actions-grid");
      if (row.subscriptionUrl) {
        controls.append(
          copyButton(item, row.subscriptionUrl),
          ...subscriptionQrControls(row.email, "me/subscriptions/" + row.id + "/qr", row.subscriptionUrl),
        );
      }
      if (row.expiryTime) {
        const renewBtn = button("Продлить", () => renew(row, data));
        renewBtn.classList.add("sub-renew-btn");
        controls.append(renewBtn);
      }
      if (controls.childElementCount) item.append(controls);
      page.add(item);
    }

    if (data.requests.length || data.payments.length) {
      const group = element("div", undefined, "compact-group");
      if (data.requests.length) {
        const history = element("details", undefined, "compact-acc");
        history.open = showRequests === true;
        history.append(accSummary("Мои заявки", data.requests.length));
        const inner = element("div", undefined, "compact-acc-body");
        for (const item of data.requests) {
          const created = formatStamp(item.created_at);
          inner.append(card("Заявка №" + item.id,
            (statuses[item.status] || item.status) + requestedTerm(item) + (created ? "\n" + created : "")));
        }
        history.append(inner);
        group.append(history);
      }
      if (data.payments.length) {
        const history = element("details", undefined, "compact-acc");
        history.open = false;
        history.append(accSummary("История платежей", data.payments.length));
        const inner = element("div", undefined, "compact-acc-body");
        for (const item of data.payments) {
          const created = formatStamp(item.created_at);
          const entry = card("Взнос №" + item.id,
            item.amount + " ₽ · " + (statuses[item.status] || item.status) + (created ? "\n" + created : ""));
          if (item.status === "pending") {
            const open = button("Открыть платёж", () => openPayment(item.id));
            const cancel = button("Отменить", async () => {
              if (await confirmAction("Отменить взнос №" + item.id + "?")) {
                await submitOperation(cancel, "me/payments/" + item.id, {action: "cancel"}, () => userHome());
              }
            });
            actions(entry, open, cancel);
          }
          inner.append(entry);
        }
        history.append(inner);
        group.append(history);
      }
      page.add(group);
    }

    const footer = element("div", undefined, "client-footer-actions");
    if (hasSubscriptions) {
      footer.append(button("Как подключить", () => openConnectGuide()));
    }
    footer.append(
      button("Правила", () => openRulesView(data)),
      button("Поддержка", () => openSupportView(data)),
    );
    page.add(footer);
  } catch (error) {
    if (page.active()) page.report(error.message);
  }
}

function contactEmailSection(page, currentEmail, hasSubscriptions) {
  const section = element("details", undefined, "server-panel broadcast-section contact-email");
  section.open = hasSubscriptions && !currentEmail;
  section.append(element("summary", currentEmail ? "Контактный email · " + currentEmail : "Контактный email · не указан"));
  const form = element("form");
  const input = element("input");
  input.type = "email";
  input.maxLength = 120;
  input.autocapitalize = "none";
  input.placeholder = "name@example.com";
  input.value = currentEmail;
  input.setAttribute("aria-describedby", "contact-email-hint contact-email-error");
  field(form, "Email для связи", input, "contactEmail");
  const hint = element("small", "Резервный канал связи, если Telegram будет недоступен.");
  hint.id = "contact-email-hint";
  form.append(hint);
  const error = element("small");
  error.id = "contact-email-error";
  error.setAttribute("aria-live", "polite");
  error.style.color = "#ffb6a8";
  error.hidden = true;
  form.append(error);
  function checkEmail(showEmpty = false) {
    const value = input.value.trim();
    const ok = validEmail(value);
    const invalid = !ok && (Boolean(value) || showEmpty);
    error.textContent = invalid ? "Введите корректный email." : "";
    error.hidden = !invalid;
    input.setAttribute("aria-invalid", String(invalid));
    return ok;
  }
  input.oninput = () => checkEmail();
  const submit = element("button", "Сохранить email");
  submit.type = "submit";
  form.append(submit);
  form.onsubmit = event => {
    event.preventDefault();
    if (submit.disabled || !checkEmail(true)) return;
    submitOperation(submit, "me/contact", {email: input.value.trim().toLowerCase()}, async () => {
      if (!page.active()) return;
      await userHome();
      notice.textContent = "Контактный email сохранён.";
    });
  };
  section.append(form);
  return section;
}

function accessForm(page, initialEmail = "") {
  const section = element("details", undefined, "server-panel broadcast-section subscription-access");
  section.append(element("summary", "Запросить доступ"));
  const form = element("form");
  const name = element("input");
  name.setAttribute("aria-describedby", "access-name-hint access-name-error");
  field(form, "Ваше имя", name, "name");
  const hint = element("small",
    "Вводите имя латиницей. Представьтесь, чтобы владелец сервиса мог вас идентифицировать.");
  hint.id = "access-name-hint";
  form.append(hint);
  const error = element("small");
  error.id = "access-name-error";
  error.setAttribute("aria-live", "polite");
  error.style.color = "#ffb6a8";
  error.hidden = true;
  form.append(error);
  function validateName(showEmpty = false) {
    const value = name.value.trim();
    const valid = value.length >= 2 && value.length <= 48 && /^[A-Za-z .'-]+$/.test(value) && /[A-Za-z]/.test(value);
    const invalid = !valid && (Boolean(value) || showEmpty);
    error.textContent = invalid ? "Введите имя латиницей (от 2 до 48 знаков)." : "";
    error.hidden = !invalid;
    name.setAttribute("aria-invalid", String(invalid));
    return valid;
  }
  name.oninput = () => validateName();

  const emailInput = element("input");
  emailInput.type = "email";
  emailInput.maxLength = 120;
  emailInput.autocapitalize = "none";
  emailInput.placeholder = "name@example.com";
  emailInput.value = initialEmail;
  emailInput.setAttribute("aria-describedby", "access-email-hint access-email-error");
  field(form, "Email", emailInput, "email");
  const emailHint = element("small", "Резервный канал связи, если Telegram будет недоступен.");
  emailHint.id = "access-email-hint";
  form.append(emailHint);
  const emailError = element("small");
  emailError.id = "access-email-error";
  emailError.setAttribute("aria-live", "polite");
  emailError.style.color = "#ffb6a8";
  emailError.hidden = true;
  form.append(emailError);
  function validateEmail(showEmpty = false) {
    const value = emailInput.value.trim();
    const valid = validEmail(value);
    const invalid = !valid && (Boolean(value) || showEmpty);
    emailError.textContent = invalid ? "Введите корректный email." : "";
    emailError.hidden = !invalid;
    emailInput.setAttribute("aria-invalid", String(invalid));
    return valid;
  }
  emailInput.oninput = () => validateEmail();

  field(form, "Устройства", choice([1,2,3,5].map(x => [x,x]), 3), "devices");
  field(form, "Срок подписки", choice([["","Выберите срок"], ...accessTerms]), "days");
  form.elements.name.maxLength = 48;
  const submit = element("button", "Отправить заявку");
  submit.type = "submit";
  form.append(submit);
  form.onsubmit = event => {
    event.preventDefault();
    const nameOk = validateName(true);
    const emailOk = validateEmail(true);
    if (submit.disabled || !nameOk || !emailOk) return;
    if (!form.elements.days.value) return;
    submitOperation(submit, "me/requests", {
      name: form.elements.name.value,
      email: emailInput.value.trim().toLowerCase(),
      devices: Number(form.elements.devices.value),
      days: Number(form.elements.days.value),
    },
      async result => {
        if (!page.active()) return;
        await userHome(true);
        notice.textContent = "Заявка №" + result.id + " отправлена.";
      });
  };
  section.append(form);
  return section;
}

function renderCharge(page, data) {
  const created = formatStamp(data.created_at);
  const subtitle = [data.email, data.amount + " ₽", statuses[data.status] || data.status].filter(Boolean).join(" · ")
    + (created ? "\n" + created : "");
  const item = card("Взнос №" + data.id, subtitle);
  const controls = [];
  if (data.status === "pending") {
    if (data.phone) {
      item.append(element("p", [data.phone, data.recipient, data.bank,
        data.reference && ("Комментарий: " + data.reference)].filter(Boolean).join("\n"), "lines"));
      const claim = button("Я оплатил", () => submitOperation(claim, "me/payments/" + data.id, {action: "claim"}, () => userHome()));
      controls.push(claim);
    } else {
      item.append(element("p", "Оплата пока не настроена. Напишите администратору."));
    }
    const cancel = button("Отменить", async () => {
      if (await confirmAction("Отменить взнос №" + data.id + "?")) {
        await submitOperation(cancel, "me/payments/" + data.id, {action: "cancel"}, () => userHome());
      }
    });
    controls.push(cancel);
  }
  controls.push(button("Назад", () => userHome()));
  actions(item, ...controls);
  page.add(item);
}

async function loadCharge(request) {
  const page = view("Членский взнос");
  page.report("Загружаем реквизиты…");
  try {
    const data = await request();
    if (!page.active()) return;
    page.report("");
    renderCharge(page, data);
  } catch (error) {
    page.report(error.message);
  }
}

function openCharge(row) {
  return loadCharge(() => api("me/subscriptions/" + row.id + "/payment", {}));
}

function openPayment(paymentId) {
  return loadCharge(() => api("me/payments/" + paymentId));
}

function renew(row, data) {
  if (data.accepted) return openCharge(row);
  const page = view("Правила клуба");
  const item = card("Версия " + data.ruleVersion, data.rules);
  const accept = button("Принимаю правила", () => submitOperation(accept, "me/rules", {version:data.ruleVersion}, () => openCharge(row)));
  item.append(accept);
  page.add(item);
}

function openConnectGuide() {
  document.documentElement.dataset.section = "help";
  const page = view("Подключение устройств");
  const back = button("← Назад в кабинет", () => userHome());
  back.className = "client-back-btn";
  page.add(back);

  const platforms = [
    {
      name: "iOS (App Store РФ)",
      install: "Установите OneOk на iPhone или iPad из российского App Store.",
      apps: [["OneOk в App Store", "https://apps.apple.com/ru/app/oneok/id6823981386"]],
    },
    {
      name: "Android",
      install: "Установите Happ на устройство Android из Google Play или скачайте официальный APK с GitHub.",
      apps: [
        ["Happ в Google Play", "https://play.google.com/store/apps/details?id=com.happproxy"],
        ["Happ APK (GitHub)", "https://github.com/Happ-proxy/happ-android/releases/latest"],
      ],
    },
  ];
  for (const platform of platforms) {
    const section = element("article", undefined, "record connect-card");
    section.append(element("h2", platform.name));
    const steps = element("ol", undefined, "connect-steps");
    for (const step of [
      platform.install,
      "В «Личном кабинете» скопируйте ссылку подписки или поделитесь QR-кодом.",
      "Откройте приложение и добавьте подписку по ссылке или отсканируйте QR-код.",
      "Выберите сервер и подключитесь. При первом запуске разрешите добавление VPN-конфигурации.",
    ]) steps.append(element("li", step));
    section.append(steps);
    actions(section, ...platform.apps.map(([label, url]) => {
      const b = button(label, () => tg.openLink(url));
      if (label.includes("OneOk") || label.includes("Google Play")) b.classList.add("btn-primary");
      return b;
    }));
    page.add(section);
  }
}

function openRulesView(data) {
  document.documentElement.dataset.section = "help";
  const page = view("Правила клуба");
  const back = button("← Назад в кабинет", () => userHome());
  back.className = "client-back-btn";
  page.add(back);

  const title = data.ruleVersion ? "Версия " + data.ruleVersion : "Правила клуба";
  const rules = card(title, data.rules || "");
  if (data.support) {
    const supportBtn = button("Написать администратору", () => tg.openTelegramLink("https://t.me/" + data.support));
    supportBtn.className = "btn-primary";
    actions(rules, supportBtn);
  }
  page.add(rules);
}

function openSupportView(data) {
  document.documentElement.dataset.section = "help";
  const page = view("Поддержка");
  const back = button("← Назад в кабинет", () => userHome());
  back.className = "client-back-btn";
  page.add(back);

  const handle = (data.support || "").replace(/^@/, "");
  const contactText = handle
    ? "По вопросам подключения, доступа и оплаты напишите администратору @" + handle + ".\nЕсли вопрос по оплате, укажите номер платежа («Взнос №…»)."
    : "По вопросам подключения, доступа и оплаты обратитесь к администратору бота.";
  const contact = card("Связаться с администратором", contactText);
  if (handle) {
    const openChat = button("Открыть чат с @" + handle, () => tg.openTelegramLink("https://t.me/" + handle));
    openChat.className = "btn-primary";
    const copyHandle = button("Скопировать @" + handle, async () => {
      try {
        await navigator.clipboard.writeText("@" + handle);
        notice.textContent = "Контакт @" + handle + " скопирован.";
      } catch {
        notice.textContent = "Не удалось скопировать контакт.";
      }
    });
    actions(contact, openChat, copyHandle);
  }
  page.add(contact);

  const faqItems = [
    ["Не подключается на мобильном интернете",
      "Обновите подписку в приложении (OneOk или Happ), чтобы загрузились актуальные настройки и маршрутизация."],
    ["Банки или сервисы РФ предупреждают о VPN",
      "Обновите подписку: для российских банков и сервисов настроен прямой выход (Direct)."],
    ["Как перенести подписку на другое устройство",
      "В «Личном кабинете» нажмите «Копировать ссылку» или откройте «QR-код» и нажмите «Поделиться»."],
  ];
  const group = element("div", undefined, "compact-group");
  for (const [question, answer] of faqItems) {
    const acc = element("details", undefined, "compact-acc");
    acc.append(accSummary(question));
    const inner = element("div", undefined, "compact-acc-body");
    inner.append(element("p", answer, "lines"));
    acc.append(inner);
    group.append(acc);
  }
  page.add(group);
}

async function approveForm(row) {
  const page = view("Заявка №" + row.id);
  try {
    const data = await api("create-options");
    if (!page.active()) return;
    const form = element("form");
    const email = element("input");
    email.value = row.suggested_name || "";
    email.maxLength = 100;
    email.autocapitalize = "none";
    email.pattern = "[A-Za-z0-9][A-Za-z0-9_.@\\-]{0,99}";
    email.title = "Начните с латинской буквы или цифры. Допустимы знаки _, ., @, -.";
    field(form, "Имя записи в 3x-ui", email, "email");
    const contactInput = element("input");
    contactInput.type = "email";
    contactInput.maxLength = 120;
    contactInput.autocapitalize = "none";
    contactInput.placeholder = "name@example.com";
    contactInput.value = row.contact_email || "";
    field(form, "Контактный email (в комментарий 3x-ui)", contactInput, "contactEmail", false);
    const inboundField = element("fieldset", undefined, "client-inbounds");
    inboundField.append(element("legend", "Инбаунды"));
    const inboundList = element("div", undefined, "client-inbound-list");
    const inboundHint = element("small", data.inbounds.length ? "Выберите один или несколько инбаундов." : "Доступных инбаундов нет.");
    inboundHint.setAttribute("role", "status");
    inboundField.append(inboundList, inboundHint);
    const inboundChoices = data.inbounds.map(item => {
      const row = element("label", undefined, "client-inbound-choice");
      const check = element("input");
      check.type = "checkbox";
      check.onchange = () => { inboundHint.textContent = "Выбрано: " + selectedInbounds().length; };
      row.append(check, element("span", item.name));
      inboundList.append(row);
      return {id:item.id, check};
    });
    const selectedInbounds = () => inboundChoices.filter(item => item.check.checked).map(item => item.id);
    form.append(inboundField);
    field(form, "Группа", choice([["","Выберите группу"], ...data.groups.map(x => ["g:" + x,x]),["g:","Без группы"]]), "group");
    field(form, "Срок", choice([[7,"7 дней"], ...accessTerms], row.requested_days ?? 30), "days");
    field(form, "Устройства", choice([0,1,2,3,5].map(x => [x,x || "Без лимита"]),row.devices), "devices");
    const submit = element("button", "Одобрить и создать клиента");
    submit.type = "submit";
    const formActions = element("div", undefined, "wizard-actions");
    formActions.append(submit, button("Отмена", () => { if (!submit.disabled) queue(); }));
    form.append(formActions);
    form.onsubmit = event => {
      event.preventDefault();
      if (submit.disabled || !page.active()) return;
      const inbounds = selectedInbounds();
      if (!inbounds.length) {
        inboundHint.textContent = "Выберите хотя бы один инбаунд.";
        inboundChoices[0]?.check.focus();
        return;
      }
      const contactEmail = contactInput.value.trim().toLowerCase();
      if (contactEmail && !validEmail(contactEmail)) {
        page.report("Введите корректный email.");
        contactInput.focus();
        return;
      }
      submitOperation(submit, "queue/requests/" + row.id, {
        action:"approve", email:email.value.trim(), contactEmail, inbounds, group:form.elements.group.value.slice(2),
        days:Number(form.elements.days.value), devices:Number(form.elements.devices.value),
      }, queue);
    };
    page.add(form);
  } catch (error) { page.report(error.message); }
}

async function queue() {
  const page = view("Заявки и платежи");
  page.report("Загружаем очередь…");
  try {
    const data = await api("queue");
    page.report("");
    const group = element("div", undefined, "compact-group");

    const requestsAcc = element("details", undefined, "compact-acc");
    requestsAcc.open = data.requests.some(row => row.status === "pending" || row.status === "applying");
    requestsAcc.append(accSummary("Заявки на доступ", data.requests.length));
    const requestsBody = element("div", undefined, "compact-acc-body");
    if (!data.requests.length) requestsBody.append(element("p", "Заявок пока нет.", "server-muted"));
    for (const row of data.requests) {
      const created = formatStamp(row.created_at);
      const emailLine = row.contact_email ? "\nEmail: " + row.contact_email : "";
      const item = card("№" + row.id + " · " + row.name,
        (statuses[row.status] || row.status) + " · устройств: " + row.devices + requestedTerm(row) + emailLine + (created ? "\n" + created : ""));
      if (row.status === "pending") {
        const approveBtn = button("Настроить и одобрить", () => approveForm(row));
        approveBtn.classList.add("btn-primary");
        const reject = button("Отклонить", async () => {
          if (await confirmAction("Отклонить заявку?")) await submitOperation(reject, "queue/requests/" + row.id, {action:"reject"}, queue);
        });
        const controls = element("div", undefined, "sub-actions-grid");
        controls.append(approveBtn, reject);
        item.append(controls);
      } else if (row.status === "applying") {
        const reconcile = button("Сверить с панелью", () => submitOperation(reconcile, "queue/requests/" + row.id,
          {action:"reconcile"}, queue));
        item.append(reconcile);
      }
      requestsBody.append(item);
    }
    requestsAcc.append(requestsBody);

    const paymentsAcc = element("details", undefined, "compact-acc");
    paymentsAcc.open = data.payments.some(row => row.status === "claimed" || row.status === "applying");
    paymentsAcc.append(accSummary("Платежи", data.payments.length));
    const paymentsBody = element("div", undefined, "compact-acc-body");
    if (!data.payments.length) paymentsBody.append(element("p", "Платежей пока нет.", "server-muted"));
    for (const row of data.payments) {
      const created = formatStamp(row.created_at);
      const item = card("Взнос №" + row.id + " · " + row.email,
        row.amount + " ₽ · " + (statuses[row.status] || row.status) + (created ? "\n" + created : ""));
      if (row.status === "claimed") {
        const controls = element("div", undefined, "sub-actions-grid");
        for (const [label, action] of [["Взнос получен", "approve"],["Отклонить", "reject"]]) {
          const control = button(label, async () => {
            if (await confirmAction(label + " · №" + row.id + "?")) await submitOperation(control, "queue/payments/" + row.id, {action}, queue);
          });
          if (action === "approve") control.classList.add("btn-primary");
          controls.append(control);
        }
        item.append(controls);
      } else if (row.status === "applying") {
        const reconcile = button("Сверить срок", () => submitOperation(reconcile, "queue/payments/" + row.id,
          {action:"reconcile"}, queue));
        item.append(reconcile);
      }
      paymentsBody.append(item);
    }
    paymentsAcc.append(paymentsBody);

    group.append(requestsAcc, paymentsAcc);
    page.add(group);
  } catch (error) { page.report(error.message); }
}

function serverBytes(value) {
  const size = Math.max(0, Number(value) || 0);
  const index = size ? Math.min(4, Math.floor(Math.log(size) / Math.log(1024))) : 0;
  return new Intl.NumberFormat("ru", {maximumFractionDigits: index ? 1 : 0})
    .format(size / 1024 ** index) + " " + ["Б", "КБ", "МБ", "ГБ", "ТБ"][index];
}

function serverPanel(title, text) {
  const section = element("section", undefined, "server-panel");
  section.append(element("h2", title));
  if (text) section.append(element("p", text, "server-muted"));
  return section;
}

function serverMetric(label, value, caption, percent) {
  const section = element("article", undefined, "server-metric");
  section.append(element("span", label, "server-muted"), element("strong", value));
  if (percent !== undefined) {
    const gauge = element("progress", undefined, "server-gauge");
    gauge.max = 100;
    gauge.value = percent;
    gauge.dataset.level = percent >= 90 ? "high" : percent >= 75 ? "medium" : "normal";
    gauge.setAttribute("aria-label", label);
    section.append(gauge);
  }
  section.append(element("small", caption));
  return section;
}

function statusPill(label, status) {
  const badge = element("span", label, "server-pill");
  badge.dataset.status = status;
  return badge;
}

function trafficChart(rows, emptyText) {
  const chart = element("div", undefined, "server-chart");
  const maximum = rows[0]?.bytes || 1;
  if (!rows.length) chart.append(element("p", emptyText, "server-muted"));
  for (const row of rows) {
    const line = element("article", undefined, "server-traffic-row");
    const title = element("div", undefined, "server-line");
    const names = element("div", undefined, "server-labels");
    names.append(element("strong", row.email || "Запись"), element("small", row.inbound));
    title.append(names, element("strong", serverBytes(row.bytes), "server-amount"));
    const track = element("div", undefined, "server-track");
    track.setAttribute("aria-hidden", "true");
    const sent = element("span", undefined, "server-sent");
    const received = element("span", undefined, "server-received");
    sent.style.width = 100 * row.up / maximum + "%";
    received.style.width = 100 * row.down / maximum + "%";
    track.append(sent, received);
    const meta = element("div", undefined, "server-line");
    meta.append(element("small", "↑ " + serverBytes(row.up) + " · ↓ " + serverBytes(row.down)),
      statusPill(!row.enabled ? "Отключён" : row.online ? "Онлайн" : "Офлайн",
        !row.enabled ? "disabled" : row.online ? "good" : "idle"));
    line.append(title, track, meta);
    chart.append(line);
  }
  return chart;
}

function overviewPanel(data) {
  const content = element("div", undefined, "server-stack");
  const resources = data.resources;
  const grid = element("div", undefined, "server-grid");
  grid.append(
    serverMetric("Процессор", resources.cpu + "%", resources.cores + " лог. ядер", resources.cpu),
    serverMetric("Память", resources.memory + "%", serverBytes(resources.memoryUsed) + " из " + serverBytes(resources.memoryTotal), resources.memory),
    serverMetric("Диск", resources.disk + "%", serverBytes(resources.diskUsed) + " из " + serverBytes(resources.diskTotal), resources.disk),
    serverMetric("Время работы", resources.uptime.replace(" days, ", " д · ").replace(" day, ", " д · "), "С последней загрузки")
  );
  const summary = serverPanel("Подписки");
  const counts = element("div", undefined, "server-summary");
  for (const [label, value] of [["Клиенты", data.subscriptions.clients],
    ["Подписки", data.subscriptions.total], ["С двумя и более", data.subscriptions.multiple]]) {
    const item = element("div");
    item.append(element("strong", value), element("small", label));
    counts.append(item);
  }
  summary.append(counts);
  const listeners = serverPanel("Инбаунды");
  for (const inbound of data.inbounds) {
    const line = element("div", undefined, "server-line server-item");
    const names = element("div", undefined, "server-labels");
    names.append(element("strong", inbound.name),
      element("small", inbound.protocol + " · порт " + inbound.port + " · записей: " + inbound.clients));
    line.append(names, statusPill(inbound.enabled ? "Включён" : "Отключён", inbound.enabled ? "good" : "disabled"));
    listeners.append(line);
  }
  if (!data.inbounds.length) listeners.append(element("p", "Инбаундов нет.", "server-muted"));
  const extra = element("details", undefined, "server-panel");
  extra.append(element("summary", "Подробная статистика"), element("p", data.summary, "lines server-muted"));
  content.append(grid, summary, listeners, extra);
  return content;
}

function trafficPanel(data, state) {
  const panel = serverPanel("Трафик по клиентам", "Топ‑15 по объёму. Длина полосы показывает объём относительно первой записи.");
  const filter = choice([["all", "Все инбаунды"], ...data.inbounds.map(row => [String(row.id), row.name])], state.inbound);
  filter.setAttribute("aria-label", "Инбаунд");
  if (filter.selectedIndex < 0) filter.value = "all";
  const legend = element("div", undefined, "server-legend");
  legend.append(element("span", "↑ Отправлено", "server-key-sent"),
    element("span", "↓ Получено", "server-key-received"));
  const result = element("div");
  function paint() {
    state.inbound = filter.value;
    const rows = data.traffic.filter(row => filter.value === "all" || String(row.inboundId) === filter.value);
    result.replaceChildren(trafficChart(rows.slice(0, 15), "Для выбранного инбаунда нет данных о трафике."));
  }
  filter.onchange = paint;
  panel.append(filter, legend, result);
  paint();
  return panel;
}

function managementPanel(page) {
  const content = element("div", undefined, "server-stack");
  const backup = serverPanel("Резервная копия", "Скачайте копию базы 3x-ui в формате .db.");
  const download = button("Скачать копию", async () => {
    download.disabled = true;
    try {
      const blob = URL.createObjectURL(await privateAsset("server/backup"));
      const link = element("a");
      link.href = blob;
      link.download = "x-ui-backup.db";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(blob), 15000);
      page.report("Резервная копия готова к скачиванию.");
    } catch (error) {
      page.report(error.message);
    } finally {
      download.disabled = false;
    }
  });
  download.className = "server-primary";
  backup.append(download);
  const restart = serverPanel("Перезапуск служб", "Во время перезапуска выбранная служба временно недоступна.");
  for (const [label, action, title] of [["Перезапустить Xray", "xray", "Xray"], ["Перезапустить панель", "panel", "Панель 3x-ui"]]) {
    const control = button(label, async () => {
      if (await confirmAction(label + "?")) await submitOperation(control, "server", {action, confirm:true},
        async () => { page.report(title + ": перезапуск выполнен."); });
    });
    const row = element("div", undefined, "server-line server-item");
    row.append(element("strong", title), control);
    restart.append(row);
  }
  const recovery = serverPanel("Восстановление базы", "Заменяет действующую базу 3x-ui и перезапускает панель. Файл .db до 12 МБ.");
  recovery.classList.add("server-recovery");
  const upload = element("input");
  upload.type = "file";
  upload.accept = ".db";
  upload.setAttribute("aria-label", "Резервная копия для восстановления");
  const restore = button("Восстановить базу", async () => {
    const file = upload.files[0];
    if (!file) return page.report("Выберите файл .db.");
    if (file.size > 12 * 1024 * 1024) return page.report("Размер файла превышает 12 МБ.");
    if (!(await confirmAction("Заменить действующую базу 3x-ui и перезапустить панель?"))) return;
    restore.disabled = true;
    try {
      const response = await fetch("api/server/restore", {
        method:"POST", body:file, headers:{"Content-Type":"application/octet-stream",
          "X-Confirm-Restore":"yes", "X-Telegram-Init-Data":tg.initData},
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Восстановление не выполнено.");
      page.report("База восстановлена.");
    } catch (error) {
      page.report(error.message);
    } finally {
      restore.disabled = false;
    }
  });
  restore.className = "server-danger";
  actions(recovery, upload, restore);
  content.append(backup, restart, recovery);
  return content;
}

async function server() {
  const page = view("Сервер");
  const shell = element("div", undefined, "server-stack");
  const heading = element("div", undefined, "server-panel server-hero");
  const title = element("div", undefined, "server-labels");
  const stamp = element("small");
  title.append(element("h2", "PRX"), stamp);
  const refresh = button("Обновить", load);
  heading.append(title, refresh);
  const tabs = element("div", undefined, "server-tabs");
  tabs.setAttribute("role", "group");
  tabs.setAttribute("aria-label", "Разделы сервера");
  const content = element("div");
  const state = {tab:"overview", inbound:"all", data:null};
  const controls = [];
  for (const [key, label] of [["overview","Обзор"], ["traffic","Трафик"], ["management","Управление"]]) {
    const item = button(label, () => {
      state.tab = key;
      paint();
    });
    controls.push([key, item]);
    tabs.append(item);
  }
  shell.append(heading, tabs, content);
  page.add(shell);
  function paint() {
    for (const [key, item] of controls) item.setAttribute("aria-pressed", String(key === state.tab));
    if (state.tab === "management") content.replaceChildren(managementPanel(page));
    else if (!state.data) content.replaceChildren();
    else content.replaceChildren(state.tab === "overview" ? overviewPanel(state.data) : trafficPanel(state.data, state));
  }
  async function load() {
    refresh.disabled = true;
    page.report(state.data ? "Обновляем показатели…" : "Загружаем показатели…");
    try {
      const data = await api("server");
      if (!page.active()) return;
      state.data = data;
      stamp.textContent = "Снимок в " + new Intl.DateTimeFormat("ru", {
        timeZone:"Europe/Moscow", hour:"2-digit", minute:"2-digit",
      }).format(data.sampledAt) + " МСК";
      page.report("");
      if (state.tab !== "management") paint();
    } catch (error) {
      page.report(error.message);
    } finally {
      refresh.disabled = false;
    }
  }
  paint();
  await load();
}

async function broadcast() {
  const page = view("Рассылки");
  page.report("Загружаем получателей…");
  try {
    const data = await api("broadcast");
    if (!page.active()) return;
    page.report("");
    const selected = new Set();
    const groups = [...new Set(data.people.flatMap(person => person.records.map(row => row.group)))]
      .sort((a, b) => a.localeCompare(b, "ru"));
    const names = new Map(data.people.map(person => [person.id, person.records[0].name || "Telegram " + person.id]));
    const container = element("div", undefined, "server-stack");
    const result = serverPanel("Отправка");
    result.hidden = true;
    const body = element("div", undefined, "server-stack");
    container.append(body, result);
    page.add(container);

    const recipients = element("details", undefined, "server-panel broadcast-section");
    recipients.open = true;
    const audienceTitle = element("summary", "Получатели");
    recipients.append(audienceTitle);
    const message = element("details", undefined, "server-panel broadcast-section");
    const messageTitle = element("summary");
    const excerpt = element("small", "", "broadcast-excerpt");
    messageTitle.append(element("span", "Сообщение"), excerpt);
    message.append(messageTitle);
    const text = element("textarea", undefined, "broadcast-text");
    text.value = data.text;
    text.rows = 9;
    text.maxLength = 4096;
    text.setAttribute("aria-label", "Текст рассылки");
    const length = element("p", "", "broadcast-count");
    let selectedOnly = false;
    let sending = false;
    let busy = false;
    let poll;
    const filters = element("div", undefined, "broadcast-filters");
    const query = element("input");
    query.type = "search";
    query.placeholder = "Имя записи или Telegram ID";
    query.setAttribute("aria-label", "Поиск получателей");
    const group = choice([["all", "Все группы"], ...groups.map(name => ["g:" + name, name || "Без группы"])]);
    group.setAttribute("aria-label", "Группа получателей");
    const state = choice([["all", "Любой статус"], ["active", "Активные"],
      ["expired", "Истёкшие"], ["disabled", "Приостановленные"]]);
    state.setAttribute("aria-label", "Статус подписки");
    filters.append(query, group, state);

    const count = element("p", "", "broadcast-count");
    count.setAttribute("aria-live", "polite");
    const rows = element("div", undefined, "broadcast-recipients");
    rows.setAttribute("role", "group");
    rows.setAttribute("aria-label", "Получатели рассылки");
    const selectAll = button("Выбрать по фильтру", () => {
      for (const person of matches()) selected.add(person.id);
      paint();
    });
    const clear = button("Снять все отметки", () => {
      selected.clear();
      paint();
    });
    const selectedFilter = button("Только выбранные", () => {
      selectedOnly = !selectedOnly;
      selectedFilter.setAttribute("aria-pressed", String(selectedOnly));
      paint();
    });
    selectedFilter.setAttribute("aria-pressed", "false");
    const send = button("", sendBroadcast);
    send.className = "server-primary broadcast-send";
    function matches() {
      if (selectedOnly) return data.people.filter(person => selected.has(person.id));
      const term = query.value.trim().toLocaleLowerCase("ru");
      return data.people.filter(person => person.records.some(row =>
        (group.value === "all" || row.group === group.value.slice(2)) &&
        (state.value === "all" || row.status === state.value) &&
        (!term || String(person.id).includes(term) || row.name.toLocaleLowerCase("ru").includes(term))));
    }

    function updateCount(visible) {
      count.textContent = "Выбрано: " + selected.size + " · по фильтру: " + visible.length;
      clear.disabled = !selected.size;
      audienceTitle.textContent = selected.size ? "Получатели · " + selected.size : "Получатели";
      send.textContent = selected.size ? "Отправить · " + selected.size : "Отправить";
      updateMessage();
      selectedFilter.disabled = !selected.size && !selectedOnly;
      selectAll.disabled = !visible.some(person => !selected.has(person.id));
    }

    function updateMessage() {
      length.textContent = text.value.length + " / " + text.maxLength;
      const empty = !text.value.trim();
      excerpt.textContent = text.value.trim().split(/\r?\n/, 1)[0] || "";
      send.disabled = empty || !selected.size || sending || busy;
    }

    function paint() {
      const visible = matches();
      rows.replaceChildren();
      for (const person of visible) {
        const item = element("label", undefined, "broadcast-recipient");
        const check = element("input");
        check.type = "checkbox";
        check.checked = selected.has(person.id);
        check.onchange = () => {
          if (check.checked) selected.add(person.id);
          else selected.delete(person.id);
          if (selectedOnly) paint();
          else updateCount(visible);
        };
        const description = element("span", undefined, "server-labels");
        const labels = [...new Set(person.records.map(row => row.group || "Без группы"))];
        description.append(element("strong", names.get(person.id)),
          element("small", [String(person.id), ...labels].join(" · ")));
        item.append(check, description);
        rows.append(item);
      }
      if (!visible.length) rows.append(element("p", "Получатели по этому фильтру не найдены.", "server-muted"));
      updateCount(visible);
    }

    query.oninput = group.onchange = state.onchange = paint;
    recipients.append(filters, count);
    actions(recipients, selectAll, clear, selectedFilter);
    recipients.append(rows);
    text.oninput = updateMessage;
    message.append(text, length);
    body.append(recipients, message, send);
    paint();

    function sendState(status) {
      sending = status.status === "running";
      updateMessage();
      if (status.status === "idle") {
        result.hidden = true;
        return;
      }
      const failed = status.failed || [];
      result.hidden = false;
      const title = sending ? "Рассылка выполняется" : status.status === "interrupted" ? "Рассылка прервана" : "Результат рассылки";
      const outcome = "Отправлено: " + status.delivered + " из " + status.total +
        (failed.length ? " · не удалось: " + failed.length : "") +
        (status.unsent ? " · не отправлено: " + status.unsent : "");
      result.replaceChildren(element("h2", title), element("p", outcome));
      if (failed.length) {
        const list = element("details");
        list.append(element("summary", "Кому не удалось отправить"));
        const items = element("ul");
        for (const id of failed) items.append(element("li", (names.get(id) || "Telegram") + " · " + id));
        list.append(items);
        result.append(list);
      }
    }

    async function checkStatus() {
      if (!page.active()) return;
      clearTimeout(poll);
      try {
        sendState(await api("broadcast/status"));
        if (sending && page.active()) poll = setTimeout(checkStatus, 2000);
      } catch (error) {
        page.report(error.message);
        if (sending && page.active()) poll = setTimeout(checkStatus, 5000);
      }
    }

    async function sendBroadcast() {
      if (send.disabled) return;
      const audience = [...selected];
      const draft = text.value;
      busy = true;
      updateMessage();
      try {
        if (!(await confirmAction("Отправить объявление выбранным получателям (" + audience.length + ")?"))) return;
        sendState(await api("broadcast", {confirm:true, recipientIds:audience, text:draft}));
        selected.clear();
        selectedOnly = false;
        selectedFilter.setAttribute("aria-pressed", "false");
        paint();
        page.report("");
        await checkStatus();
      } catch (error) {
        page.report(error.message);
      } finally {
        busy = false;
        updateMessage();
      }
    }
    await checkStatus();
  } catch (error) {
    page.report(error.message);
  }
}

function tab(key, title, action) {
  const item = button(title, () => {
    currentSection = key;
    document.documentElement.dataset.section = key;
    for (const child of sections.children) child.setAttribute("aria-current", child === item ? "page" : "false");
    action();
  });
  item.dataset.key = key;
  sections.append(item);
}

async function launch() {
  byId("new").disabled = true;
  byId("new").hidden = true;
  tg?.BackButton?.hide();
  tg?.ready();
  tg?.expand();
  notice.textContent = "Загружаем приложение…";
  const profile = await api("profile");
  isAdmin = profile.admin;
  document.documentElement.dataset.theme = "retro";
  document.documentElement.dataset.role = isAdmin ? "admin" : "client";
  if (isAdmin) {
    sections.hidden = false;
    document.documentElement.dataset.section = "clients";
    tab("clients", "Клиенты", showDirectory);
    tab("queue", "Заявки", queue);
    tab("broadcast", "Рассылки", broadcast);
    tab("server", "Сервер", server);
    sections.firstElementChild.setAttribute("aria-current", "page");
    await load(true);
    byId("new").hidden = false;
    byId("new").disabled = false;
    notice.textContent = "";
  } else {
    sections.hidden = true;
    document.documentElement.dataset.section = "subscriptions";
    await userHome();
  }
}

launch().catch(error => { notice.textContent = error.message; });
