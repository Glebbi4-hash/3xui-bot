"use strict";

const tg = window.Telegram?.WebApp;
const byId = id => document.getElementById(id);
const directory = byId("directory");
const detail = byId("detail");
const query = byId("query");
const group = byId("group");
const notice = byId("notice");
let clients = [];
let lastScroll = 0;
let screen = 0;

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

async function api(path, body) {
  const response = await fetch("api/" + path, {
    method: body ? "POST" : "GET",
    headers: {"X-Telegram-Init-Data": tg?.initData || "", ...(body && {"Content-Type": "application/json"})},
    body: body && JSON.stringify(body),
    cache: "no-store",
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Запрос не выполнен.");
  return result;
}

function option(label, value) {
  const item = element("option", label);
  item.value = value;
  return item;
}

function validEmail(value) {
  const text = value.trim();
  return text.length <= 120 && /^[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}$/.test(text);
}

function clientStatus(client) {
  const marker = element("span", undefined, "client-status-dot");
  const states = (group.value === "all" ? client.status : client.statusByGroup?.[group.value.slice(2)]) || [];
  const colors = {active:"#a9efc8", expired:"#ffd085", paused:"#ffaaa0"};
  const labels = {active:"Активная подписка", expired:"Срок подписки истёк", paused:"Подписка приостановлена"};
  if (states.length > 1) {
    const stops = states.map((state, index) => colors[state] + " " +
      (100 * index / states.length) + "% " + (100 * (index + 1) / states.length) + "%");
    marker.style.background = "conic-gradient(" + stops.join(",") + ")";
    marker.title = "Подписки в разных состояниях";
  } else {
    marker.style.background = colors[states[0]] || "#b3a5b8";
    marker.title = labels[states[0]] || "Без подписки";
  }
  marker.setAttribute("role", "img");
  marker.setAttribute("aria-label", marker.title);
  return marker;
}

function paint() {
  const search = query.value.trim().toLocaleLowerCase("ru");
  const filtered = clients.filter(client => {
    const matchesGroup = group.value === "all" || client.records.some(record =>
      (record.group || "") === group.value.slice(2));
    return matchesGroup && (!search || String(client.telegram).includes(search) ||
      (client.contactEmail || "").toLocaleLowerCase("ru").includes(search) ||
      client.records.some(record => (record.email || "").toLocaleLowerCase("ru").includes(search)));
  });
  byId("count").textContent = "Найдено: " + filtered.length;
  directory.replaceChildren(...filtered.map(client => {
    const name = client.records[0].email || "Клиент " + client.id;
    const button = element("button", undefined, "client");
    const label = element("span", undefined, "client-name-with-status");
    label.append(clientStatus(client), element("span", name));
    button.append(label, element("small", client.subscriptions ? "Подписок: " + client.subscriptions : "Доступ"));
    button.onclick = () => openCard(client.id, name);
    return button;
  }));
  if (!filtered.length) directory.append(element("p", "Клиенты не найдены."));
}

async function load(initial) {
  const data = await api("clients");
  clients = data.clients;
  const previous = group.value;
  group.replaceChildren(option("Все группы", "all"), ...data.groups.map(name => option(name, "g:" + name)),
    option("Без группы", "g:"));
  const next = initial ? "g:" + data.defaultGroup : previous;
  group.value = [...group.options].some(item => item.value === next) ? next : "all";
  paint();
}

const clientsBack = element("button", "← Назад к клиентам", "clients-back");
clientsBack.type = "button";
clientsBack.hidden = true;
clientsBack.onclick = showDirectory;
byId("toolbar").append(clientsBack);

function showDirectory() {
  clientsBack.hidden = true;
  screen++;
  detail.hidden = true;
  directory.hidden = false;
  byId("filters").hidden = false;
  byId("count").hidden = false;
  byId("new").hidden = false;
  byId("title").textContent = "Клиенты";
  notice.textContent = "";
  window.scrollTo(0, lastScroll);
}

function showDetail(title, {backToClients = false} = {}) {
  screen++;
  if (!directory.hidden) lastScroll = window.scrollY;
  clientsBack.hidden = !backToClients;
  clientsBack.disabled = false;
  directory.hidden = true;
  byId("filters").hidden = true;
  byId("count").hidden = true;
  byId("new").hidden = true;
  byId("title").textContent = title;
  detail.replaceChildren();
  detail.hidden = false;
  notice.textContent = "";
  window.scrollTo(0, 0);
  return screen;
}

function addSubscriptionClipboard(row, record, active) {
  const report = text => {
    if (active === screen) notice.textContent = text;
  };

  const copy = element("button", "Копировать подписку", "btn-primary");
  copy.type = "button";
  copy.onclick = async () => {
    try {
      await navigator.clipboard.writeText(record.subscriptionUrl);
      report("Ссылка подписки скопирована.");
    } catch {
      report("Не удалось скопировать ссылку. Попробуйте ещё раз.");
    }
  };

  const qr = element("button", "QR");
  qr.type = "button";
  qr.setAttribute("aria-label", "Показать QR-код");
  const preview = element("div", undefined, "qr-preview");
  preview.id = "admin-qr-" + record.id;
  preview.hidden = true;
  qr.setAttribute("aria-controls", preview.id);
  qr.setAttribute("aria-expanded", "false");
  let png;

  const copyQr = element("button", "Копировать QR-код");
  copyQr.type = "button";
  copyQr.onclick = async () => {
    if (typeof ClipboardItem !== "function" || !navigator.clipboard?.write) {
      report("В этой версии Telegram копирование изображений недоступно.");
      return;
    }
    try {
      await navigator.clipboard.write([new ClipboardItem({"image/png": png})]);
      report("QR-код скопирован как изображение.");
    } catch {
      report("Не удалось скопировать QR-код.");
    }
  };

  qr.onclick = async () => {
    if (!preview.hidden) {
      preview.hidden = true;
      qr.setAttribute("aria-expanded", "false");
      return;
    }
    qr.disabled = true;
    try {
      if (!png) {
        png = await privateAsset("clients/" + record.id + "/qr");
        if (active !== screen) return;
        const url = URL.createObjectURL(png);
        const image = element("img");
        image.alt = "QR-код подписки";
        image.width = 224;
        image.onload = image.onerror = () => URL.revokeObjectURL(url);
        image.src = url;
        preview.append(image, copyQr);
      }
      preview.hidden = false;
      qr.setAttribute("aria-expanded", "true");
    } catch {
      report("Не удалось загрузить QR-код подписки.");
    } finally {
      qr.disabled = false;
    }
  };

  actions(row, copy, qr);
  row.append(preview);
}

async function openCard(id, name) {
  const active = showDetail(name, {backToClients:true});
  notice.textContent = "Загружаем карточку…";
  try {
    const {records} = await api("clients/" + id);
    if (active !== screen) return;
    notice.textContent = "";
    const cards = element("div", undefined, "cards");
    for (const record of records) {
      const row = element("article", undefined, "record sub-card");
      const head = element("div", undefined, "sub-head");
      const summary = element("div", undefined, "record-summary");
      function updateSummary() {
        head.replaceChildren(element("h2", record.email), subscriptionStatusBadge(record));
        const meta = [record.group || "Без группы", record.contactEmail && ("Email: " + record.contactEmail)]
          .filter(Boolean).join(" · ");
        summary.replaceChildren(element("p", meta, "sub-meta"), subscriptionSummary(record, {includeBadge: false}));
      }
      updateSummary();
      row.append(head, summary);
      if (record.subscriptionUrl) {
        addSubscriptionClipboard(row, record, active);
      }
      addRecordActions(row, record, updateSummary);
      cards.append(row);
    }
    detail.append(cards);
  } catch (error) {
    if (active === screen) notice.textContent = error.message;
  }
}

function field(form, label, input, name, required = true) {
  const wrapper = element("label", label);
  input.name = name;
  input.required = required;
  wrapper.append(input);
  form.append(wrapper);
}

async function addClient() {
  const active = showDetail("Новый клиент", {backToClients:true});
  const cancel = element("button", "Отмена");
  cancel.type = "button";
  cancel.onclick = () => {
    if (active === screen && !cancel.disabled) showDirectory();
  };
  detail.append(cancel);
  notice.textContent = "Загружаем параметры…";
  try {
    const options = await api("create-options");
    if (active !== screen) return;
    notice.textContent = "";
    const form = element("form");
    const email = element("input");
    email.maxLength = 100;
    email.autocapitalize = "none";
    field(form, "Имя записи", email, "email");
    const inbound = element("select");
    inbound.append(option("Выберите инбаунд", ""), ...options.inbounds.map(item => option(item.name, item.id)));
    field(form, "Инбаунд", inbound, "inbound");
    const clientGroup = element("select");
    clientGroup.append(option("Выберите группу", ""), ...options.groups.map(name => option(name, "g:" + name)),
      option("Без группы", "g:"));
    field(form, "Группа", clientGroup, "group");
    const days = element("select");
    days.append(...[[30,"1 месяц"],[90,"3 месяца"],[180,"6 месяцев"],[365,"1 год"],[0,"Бессрочно"]]
      .map(([value,label]) => option(label, value)));
    field(form, "Срок", days, "days");
    const limit = element("select");
    limit.append(...[1,2,3,5,0].map(value => option(value || "Без лимита", value)));
    field(form, "Устройства", limit, "limit");
    limit.value = "3";
    const contact = element("input");
    contact.type = "email";
    contact.maxLength = 120;
    contact.autocapitalize = "none";
    contact.placeholder = "name@example.com";
    field(form, "Контактный email (необязательно)", contact, "contactEmail", false);
    const submit = element("button", "Создать клиента");
    submit.type = "submit";
    actions(form, submit, cancel);
    form.onsubmit = async event => {
      event.preventDefault();
      if (submit.disabled || active !== screen) return;
      const contactEmail = contact.value.trim().toLowerCase();
      if (contactEmail && !validEmail(contactEmail)) {
        notice.textContent = "Введите корректный email.";
        contact.focus();
        return;
      }
      submit.disabled = cancel.disabled = clientsBack.disabled = true;
      notice.textContent = "";
      try {
        const result = await api("clients", {email: email.value.trim(), inbound: Number(inbound.value),
          group: clientGroup.value.slice(2), days: Number(days.value), limit: Number(limit.value),
          contactEmail});
        if (active !== screen) return;
        const newGroup = clientGroup.value;
        showDirectory();
        query.value = "";
        group.value = newGroup;
        notice.textContent = "Клиент «" + result.email + "» создан.";
        try { await load(false); } catch { notice.textContent += " Обновите список, открыв приложение заново."; }
      } catch (error) {
        if (active === screen) {
          notice.textContent = error.message;
          clientsBack.disabled = false;
        }
        submit.disabled = cancel.disabled = false;
      }
    };
    detail.append(form);
  } catch (error) {
    if (active === screen) notice.textContent = error.message;
  }
}

query.oninput = paint;
group.onchange = paint;
byId("new").onclick = addClient;
notice.title = "Нажмите, чтобы скрыть";
notice.onclick = () => { if (notice.textContent) notice.textContent = ""; };
