"use strict";

const telegram = window.Telegram?.WebApp;
const telegramBack = telegram?.initData && telegram.isVersionAtLeast?.("6.1") ? telegram.BackButton : null;
const preview = window.BALTIKA_PREVIEW;
const $ = (selector, root = document) => root.querySelector(selector);
const icons = {
  store: '<path d="M3 9h18l-2-5H5L3 9Zm1 0v11h16V9M9 20v-6h6v6M3 9a3 3 0 0 0 6 0 3 3 0 0 0 6 0 3 3 0 0 0 6 0"/>',
  orders: '<rect x="4" y="5" width="16" height="15" rx="3"/><path d="M4 10h16M9 5V3m6 2V3m-6 12h6"/>',
  user: '<circle cx="12" cy="8" r="3.5"/><path d="M4.5 21v-2a4 4 0 0 1 4-4h7a4 4 0 0 1 4 4v2"/>',
  chat: '<path d="M20 11.5a7.5 7.5 0 0 1-7.5 7.5H4l2-3a7.5 7.5 0 0 1 6.5-12A7.5 7.5 0 0 1 20 11.5Z"/><path d="M9 11.5h7"/>',
  "arrow-right": '<path d="M4 12h15m-6-6 6 6-6 6"/>',
  close: '<path d="m6 6 12 12M6 18 18 6"/>',
  search: '<circle cx="10.5" cy="10.5" r="5.5"/><path d="m15 15 4 4"/>',
  snow: '<path d="M12 2v20M3.3 7l17.4 10M3.3 17 20.7 7M9 3.5l3 2 3-2M9 20.5l3-2 3 2"/>',
};

function hydrateIcons(root) {
  for (const placeholder of root.querySelectorAll("i[data-icon]:empty")) {
    placeholder.setAttribute("aria-hidden", "true");
    placeholder.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">' +
      (icons[placeholder.dataset.icon] || "") + "</svg>";
  }
}

function element(tag, classes, value) {
  const node = document.createElement(tag);
  if (classes) node.className = classes;
  if (value !== undefined) node.textContent = value;
  return node;
}

function action(label, classes, attrs = {}) {
  const button = element("button", classes, label);
  button.type = "button";
  for (const [key, value] of Object.entries(attrs)) button.setAttribute(key, value);
  return button;
}

const moneyFormat = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", minimumFractionDigits: 0 });
const dateFormat = new Intl.DateTimeFormat("ru-RU", { day: "numeric", month: "short", year: "numeric" });
const plural = new Intl.PluralRules("ru-RU");
const currency = (kop) => moneyFormat.format(kop / 100);
const date = (timestamp) => dateFormat.format(new Date(timestamp * 1000));
const productArt = { mail: "gmail-fresh", shield: "gmail-aged", gift: "gmail-usa" };
const asset = (name) => preview?.assets[name] ?? "/miniapp/assets/" + name + ".webp";
const artSource = (art) => asset(productArt[art] || "digital-product");
const telegramName = (value) => typeof value === "string" && /^[a-z\d_]{5,32}$/i.test(value) ? value : "";
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

let products = [];
let catalogReady = false;
let catalogFailed = false;
let maintenance = false;
let promosEnabled = false;
let catalogRequest;
let account;
let accountRequest;
let accountError = "";
let bot = "";
let support = "";
let view = "shop";
let availability = "all";
let toastTimer;
let productButton;
const dialog = $("#product-dialog");

function notice(message) {
  const box = $("#toast");
  box.textContent = message;
  box.hidden = false;
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => { box.hidden = true; }, 3400);
}

async function request(path, headers, body) {
  const options = { headers, cache: "no-store" };
  if (body !== undefined) {
    options.method = "POST";
    options.headers = { ...headers, "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  const response = await fetch("/miniapp/api/" + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Сервис сейчас недоступен.");
  return result;
}

async function customerAction(path, body) {
  if (preview || !telegram?.initData) throw new Error("Откройте магазин из меню бота в Telegram.");
  return request(path, { "X-Telegram-Init-Data": telegram.initData }, body);
}

function loadCatalog() {
  if (catalogRequest) return catalogRequest;
  catalogRequest = Promise.resolve(preview?.catalog ?? request("catalog"))
    .then((result) => {
      products = result.products;
      maintenance = result.maintenance;
      promosEnabled = Boolean(result.promo_enabled);
      bot = telegramName(result.bot_username);
      support = telegramName(result.support_username);
      $("#support-handle").hidden = !support;
      $("#support-handle").textContent = support ? "@" + support : "";
      if (result.shop_name) {
        document.title = result.shop_name;
        $("#hero-title").textContent = result.shop_name;
      }
      catalogReady = true;
      catalogFailed = false;
    })
    .catch(() => {
      catalogFailed = true;
    })
    .finally(() => {
      catalogRequest = null;
      renderCatalog();
    });
  return catalogRequest;
}

function renderCatalog() {
  const term = $("#catalog-search").value.trim().toLocaleLowerCase("ru");
  const matches = products.filter((p) => {
    if (availability === "available" && p.stock <= 0) return false;
    return !term || (p.title + " " + p.description).toLocaleLowerCase("ru").includes(term);
  });
  const count = $("#catalog-count");
  const forms = { one: "товар", few: "товара", many: "товаров", other: "товара" };
  count.hidden = !catalogReady || maintenance;
  count.textContent = matches.length + " " + forms[plural.select(matches.length)];

  const status = $("#catalog-status");
  status.hidden = matches.length > 0;
  if (catalogFailed && !catalogReady) {
    status.replaceChildren("Каталог недоступен. ", action("Обновить", "product-link", { "data-retry": "catalog" }));
  } else if (maintenance) {
    status.textContent = "Идут технические работы. Загляните чуть позже.";
  } else if (catalogReady) {
    status.textContent = term || availability === "available" ? "Ничего не найдено. Измените запрос или фильтр." : "Каталог пока пуст.";
  }

  const grid = $("#products");
  grid.replaceChildren();
  for (const product of matches) {
    const card = $("#product-template").content.cloneNode(true);
    $(".product-art img", card).src = artSource(product.art);
    $(".product-art", card).setAttribute("aria-label", product.title + " — подробнее");
    $(".product h3", card).textContent = product.title;
    $(".product-meta", card).textContent = product.warranty ? "Гарантия · " + product.warranty : "Цена за 1 шт.";
    $(".product-bottom strong", card).textContent = currency(product.price_kop);
    const badge = $(".badge", card);
    badge.textContent = product.stock > 0 ? "В наличии · " + product.stock + " шт." : "Нет в наличии";
    badge.classList.toggle("in-stock", product.stock > 0);
    for (const button of card.querySelectorAll("[data-product]")) button.dataset.product = product.id;
    hydrateIcons(card);
    grid.append(card);
  }
}

function showProduct(button) {
  if (productButton || dialog.open) return;
  const id = Number(button.dataset.product);
  if (reducedMotion.matches) {
    openProduct(id);
    return;
  }
  productButton = button;
  button.classList.add("is-freezing");
  window.setTimeout(() => {
    button.classList.remove("is-freezing");
    productButton = null;
    if (view === "shop" && button.isConnected) openProduct(id);
  }, 320);
}

function openProduct(id) {
  const product = products.find((entry) => entry.id === id);
  if (!product) return;
  const image = element("img", "dialog-image");
  image.src = artSource(product.art);
  image.alt = "";
  const body = element("div", "dialog-body");
  const name = element("h2", "", product.title);
  name.id = "dialog-title";
  body.append(name);
  if (product.description) body.append(element("p", "", product.description));
  const facts = element("p", "dialog-facts");
  facts.append(element("span", "", product.stock > 0 ? "В наличии · " + product.stock + " шт." : "Нет в наличии"));
  if (product.warranty) facts.append(element("span", "", "Гарантия · " + product.warranty));
  body.append(facts);
  const cta = element("div", "dialog-buy");
  const message = element("p", "dialog-message");
  message.setAttribute("role", "status");
  message.hidden = true;
  const showMessage = (text) => {
    message.textContent = text;
    message.hidden = false;
  };
  if (product.stock > 0) {
    const checkout = action("Оформить в Telegram", "primary", { "data-telegram": "product_" + product.id });
    cta.append(element("strong", "", currency(product.price_kop)), checkout);
    if (promosEnabled) body.append(promoForm(showMessage));
  } else {
    cta.append(restockButton(product.id, showMessage));
  }
  body.append(cta, action("Написать в поддержку", "dialog-support", { "data-telegram": "support" }), message);
  $("#dialog-content").replaceChildren(image, body);
  dialog.showModal();
  telegramBack?.show();
}

function promoForm(showMessage) {
  const form = element("form", "promo-form");
  const input = element("input");
  input.type = "text";
  input.placeholder = "Промокод";
  input.setAttribute("aria-label", "Промокод");
  input.autocomplete = "off";
  input.spellcheck = false;
  input.minLength = 3;
  input.maxLength = 24;
  input.required = true;
  const submit = action("Применить", "secondary");
  submit.type = "submit";
  const remove = action("Убрать промокод", "dialog-support");
  remove.hidden = !account?.promo_applied;
  form.append(input, submit, remove);
  Promise.resolve(loadAccount()).then(() => { remove.hidden = !account?.promo_applied; });

  async function save(code) {
    submit.disabled = remove.disabled = true;
    try {
      const { applied } = await customerAction("promo", { code });
      if (account) account.promo_applied = applied;
      input.value = "";
      remove.hidden = !applied;
      showMessage(applied ? "Промокод применён. Бот рассчитает скидку при оформлении." : "Промокод убран.");
    } catch (error) {
      showMessage(error.message);
    } finally {
      submit.disabled = remove.disabled = false;
    }
  }
  form.addEventListener("submit", (event) => { event.preventDefault(); save(input.value.trim()); });
  remove.addEventListener("click", () => save(""));
  return form;
}

function restockButton(productId, showMessage) {
  const button = action("Сообщить о поступлении", "primary");
  let subscribed = Boolean(account?.restock_subscriptions?.includes(productId));
  const label = () => { button.textContent = subscribed ? "Отписаться от поступления" : "Сообщить о поступлении"; };
  label();
  button.disabled = Boolean(telegram?.initData);
  Promise.resolve(loadAccount()).then(() => {
    subscribed = Boolean(account?.restock_subscriptions?.includes(productId));
    label();
    button.disabled = false;
  });
  button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      const result = await customerAction("restock", { product_id: productId, enabled: !subscribed });
      subscribed = result.subscribed;
      const subscriptions = (account?.restock_subscriptions ?? []).filter((id) => id !== productId);
      if (subscribed) subscriptions.push(productId);
      if (account) account.restock_subscriptions = subscriptions;
      label();
      showMessage(subscribed ? "Отправим одно сообщение в Telegram, когда товар появится." : "Подписка отменена.");
    } catch (error) {
      showMessage(error.message);
    } finally {
      button.disabled = false;
    }
  });
  return button;
}

function loadAccount() {
  if (preview || !telegram?.initData || accountRequest) return accountRequest;
  accountError = "";
  accountRequest = request("account", { "X-Telegram-Init-Data": telegram.initData })
    .then((result) => { account = result; })
    .catch((error) => {
      account = null;
      accountError = error.message || "Не удалось получить данные профиля.";
    })
    .finally(() => {
      accountRequest = null;
      renderAccount();
    });
  renderAccount();
  return accountRequest;
}

function panelMessage(title, text, button) {
  const panel = element("div", "panel");
  panel.append(element("h2", "", title), element("p", "", text));
  if (button) panel.append(button);
  return panel;
}

function renderAccount() {
  const orders = $("#orders-content");
  const profile = $("#profile-content");
  const signedIn = Boolean(account && !preview);
  const headerLabel = signedIn ? account.name : "Войти через Telegram";
  $("#header-account-label").textContent = headerLabel;
  $("#header-account").setAttribute("aria-label", headerLabel);
  orders.replaceChildren();
  profile.replaceChildren();

  if (!account) {
    for (const container of [orders, profile]) {
      if (accountRequest) container.append(panelMessage("Загрузка", "Получаем данные из магазина…"));
      else if (accountError) container.append(panelMessage(
        "Личный кабинет недоступен", accountError, action("Попробовать ещё раз", "secondary", { "data-retry": "account" })
      ));
      else container.append(panelMessage(
        "Личный кабинет в Telegram", "Откройте магазин из меню бота, чтобы увидеть свои заказы и баланс.",
        action("Открыть бота", "primary", { "data-telegram": "home" })
      ));
    }
    return;
  }

  const avatar = element("img");
  avatar.width = 64;
  avatar.height = 64;
  avatar.alt = "";
  avatar.referrerPolicy = "no-referrer";
  avatar.src = account.photo_url?.startsWith("https://") ? account.photo_url : asset("baltika-logo");
  avatar.addEventListener("error", () => { avatar.src = asset("baltika-logo"); }, { once: true });
  const identity = element("div", "panel profile-card");
  const nameBox = element("div");
  nameBox.append(element("h2", "", account.name));
  if (account.username) nameBox.append(element("p", "", "@" + account.username));
  identity.append(avatar, nameBox);

  const balance = element("div", "panel balance-card");
  balance.append(
    element("p", "", "Баланс магазина"),
    element("strong", "", currency(account.balance_kop)),
    action("Управлять балансом в Telegram", "secondary", { "data-telegram": "home" })
  );
  profile.append(identity, balance);

  if (!account.orders.length) {
    orders.append(panelMessage("Покупок пока нет", "Здесь появятся ваши оформленные покупки.", action("К каталогу", "primary", { "data-catalog": "" })));
    return;
  }
  for (const order of account.orders) {
    const row = action("", "panel order-row", { "data-telegram": "order_" + order.id });
    const details = element("span", "order-info");
    details.append(element("strong", "", order.title), element("small", "", "#" + order.id + " · " + date(order.created_at) + " · " + order.qty + " шт."));
    const sum = element("span", "order-price");
    sum.append(element("strong", "", currency(order.total_kop)), element("small", "", order.status_label));
    row.append(details, sum);
    orders.append(row);
  }
  if (account.total_orders > account.orders.length) {
    orders.append(panelMessage("Показаны последние заказы", "Полная история доступна в Telegram.", action("Открыть бота", "secondary", { "data-telegram": "home" })));
  }
}

function openBot(payload) {
  const contact = payload === "support" ? support : "";
  if (preview || !(contact || bot)) {
    const message = preview ? "В предпросмотре переход в бот отключён." : "Не удалось получить ссылку на бота. Обновите страницу.";
    if (dialog.open) {
      const note = $(".dialog-message", dialog);
      note.hidden = false;
      note.textContent = message;
    } else notice(message);
    return;
  }
  const path = contact || bot + (payload === "home" ? "" : "?start=" + encodeURIComponent(payload));
  const link = "https://t.me/" + path;
  if (telegram?.initData && telegram.openTelegramLink) telegram.openTelegramLink(link);
  else window.location.assign(link);
}

function showView(next) {
  for (const name of ["shop", "orders", "profile", "support"]) $("#view-" + name).hidden = next !== name;
  for (const tab of document.querySelectorAll(".tabs [data-view]")) {
    if (tab.dataset.view === next) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  view = next;
  if (view === "shop") telegramBack?.hide();
  else telegramBack?.show();
  if (next === "profile" || next === "orders") loadAccount();
  window.scrollTo(0, 0);
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("button");
  if (!button) return;
  const data = button.dataset;
  if (data.catalog !== undefined) {
    if (view !== "shop") showView("shop");
    const title = $("#catalog-title");
    title.focus({ preventScroll: true });
    $("#catalog").scrollIntoView({ behavior: reducedMotion.matches ? "instant" : "smooth" });
  } else if (data.view) showView(data.view);
  else if (data.stock) {
    availability = data.stock;
    for (const option of document.querySelectorAll("[data-stock]")) {
      option.setAttribute("aria-pressed", String(option === button));
    }
    renderCatalog();
  } else if (data.product) showProduct(button);
  else if (data.close !== undefined) dialog.close();
  else if (data.telegram) openBot(data.telegram);
  else if (data.retry === "catalog") loadCatalog();
  else if (data.retry === "account") loadAccount();
});
dialog.addEventListener("click", (event) => { if (event.target === dialog) dialog.close(); });
dialog.addEventListener("close", () => { if (view === "shop") telegramBack?.hide(); });
$("#catalog-search").addEventListener("input", renderCatalog);
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible" && !preview) {
    loadCatalog();
    if (view === "orders" || view === "profile") loadAccount();
  }
});

hydrateIcons(document);
if (preview) {
  $("#demo-label").hidden = false;
  account = preview.account;
} else if (telegram?.initData) {
  telegram.ready();
  telegram.expand();
  telegramBack?.onClick(() => {
    if (dialog.open) dialog.close();
    else showView("shop");
  });
}
renderAccount();
loadCatalog();
