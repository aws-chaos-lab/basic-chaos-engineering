"use strict";

const booking = document.querySelector("#booking");
const { configs, inventory: initialInventory } = JSON.parse(document.querySelector("#booking-data").textContent);
const tiers = new Map(configs.tiers.map((tier) => [tier.id, tier]));
const seats = new Map(configs.seats.map((seat) => [seat.id, seat]));
const picked = new Set();
const seatMap = document.querySelector("#seat-map");
const seatList = document.querySelector("#seat-list");
const filter = document.querySelector("#tier-filter");
const quantities = [...document.querySelectorAll("[data-quantity]")];
const start = document.querySelector("#start-hold");
const checkout = document.querySelector("#checkout");
const edit = document.querySelector("#edit-selection");
const payment = document.querySelector("#sandbox-payment");
const cardPayment = document.querySelector("#card-payment");
const confirm = document.querySelector("#confirm-booking");
const statusBox = document.querySelector("#booking-status");
const errorBox = document.querySelector("#booking-error");
const formatter = new Intl.NumberFormat("vi-VN", { style: "currency", currency: "VND" });
const seatButtons = new Map();
let stock = initialInventory;
let hold = null;
let pending = null;
let busy = false;
let attemptedConfirmation = false;
let hasUncertainConfirmation = false;
let retryPayment = false;
let zoom = 100;

function displayPrice(amount) {
  return amount ? formatter.format(amount) : "Miễn phí";
}

function requestToken() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 15) | 64;
  bytes[8] = (bytes[8] & 63) | 128;
  const hex = [...bytes].map((byte) => byte.toString(16).padStart(2, "0")).join("");
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join("-");
}

function locationOf(seat) {
  return [seat.section, "Hàng " + seat.row, "Ghế " + seat.number].join(" · ");
}

function showError(message = "") {
  errorBox.textContent = message;
  errorBox.hidden = !message;
}

function showLoading(message = "", button) {
  statusBox.textContent = message;
  statusBox.hidden = !message;
  for (const control of [start, confirm]) {
    control.setAttribute("aria-busy", String(Boolean(message) && control === button));
  }
}

function selection() {
  return seatMap
    ? { seats: [...picked].sort() }
    : { quantities: Object.fromEntries(quantities.filter((field) => field.valueAsNumber > 0)
        .map((field) => [field.dataset.quantity, field.valueAsNumber])) };
}

function selectedItems() {
  if (seatMap) {
    return [...picked].map((id) => {
      const seat = seats.get(id);
      return { ...tiers.get(seat.tier), location: locationOf(seat), seat_id: id, quantity: 1 };
    });
  }
  return quantities.filter((field) => field.valueAsNumber > 0)
    .map((field) => ({ ...tiers.get(field.dataset.quantity), quantity: field.valueAsNumber }));
}

function changeSeat(id, toggle = true) {
  if (!id || hold || busy) return;
  if (picked.has(id) && toggle) picked.delete(id);
  else if (picked.size >= 8 && !picked.has(id)) {
    showError("Mỗi đơn đặt tối đa 8 vé.");
    return;
  } else picked.add(id);
  showError();
  render();
}

function render() {
  const items = hold ? hold.items : selectedItems();
  const total = items.reduce((sum, item) => sum + item.price * item.quantity, 0);
  const count = items.reduce((sum, item) => sum + item.quantity, 0);
  const list = document.querySelector("#order-items");
  list.replaceChildren();
  items.forEach((item) => {
    const row = document.createElement("li");
    const name = document.createElement(item.seat_id && !hold ? "button" : "span");
    name.textContent = item.name + " · " + (item.location || item.quantity + " vé");
    if (name.tagName === "BUTTON") {
      name.type = "button";
      name.textContent += " ×";
      name.setAttribute("aria-label", "Bỏ chọn " + name.textContent);
      name.addEventListener("click", () => {
        changeSeat(item.seat_id);
        seatButtons.get(item.seat_id).focus();
      });
    }
    const amount = document.createElement("strong");
    amount.textContent = displayPrice(item.price * item.quantity);
    row.append(name, amount);
    list.append(row);
  });
  document.querySelector("#order-total").textContent = displayPrice(total);
  document.querySelector("#selection-empty").hidden = count > 0;
  const available = stock.status === "published";
  const valid = quantities.every((field) => field.validity.valid);
  start.disabled = busy || !available || count < 1 || count > 8 || !valid;
  start.hidden = Boolean(hold);
  checkout.hidden = !hold;
  checkout.inert = busy;
  renderPayment();
  checkout.querySelectorAll("button").forEach((button) => { button.disabled = busy; });
  quantities.forEach((field) => {
    const left = stock.quantities[field.dataset.quantity];
    field.disabled = busy || Boolean(hold) || !available || left === 0;
    field.max = Math.min(8, left);
    document.querySelector('[data-remaining="' + field.dataset.quantity + '"]').textContent = "Còn " + left + " vé";
  });
  if (seatMap) renderSeats(available);
}

function renderPayment() {
  payment.hidden = !hold?.total;
  payment.disabled = payment.hidden;
  const card = checkout.elements.payment_method.value === "card";
  cardPayment.hidden = payment.hidden || !card;
  cardPayment.disabled = cardPayment.hidden;
  document.querySelector("#qr-payment").hidden = card;
  confirm.textContent = retryPayment ? "Thử lại thanh toán" : payment.hidden ? "Xác nhận đặt vé" :
    card ? "Xác nhận thanh toán" : "Tôi đã chuyển khoản — Xác nhận";
}

function renderSeats(available) {
  const unavailable = new Set(stock.taken);
  const sold = new Set(stock.booked);
  const blocked = new Set(stock.blocked);
  const options = [];
  for (const [id, button] of seatButtons) {
    const seat = seats.get(id);
    const visible = !filter.value || filter.value === seat.tier;
    const selected = picked.has(id);
    const state = selected ? "selected" : blocked.has(id) ? "blocked" : sold.has(id) ? "sold" : unavailable.has(id) ? "held" : "free";
    const description = button.dataset.label + " · " + {
      free: "Còn trống", selected: "Đang chọn", held: "Đang giữ", sold: "Đã đặt", blocked: "Đã chặn",
    }[state];
    button.hidden = !visible;
    button.disabled = busy || Boolean(hold) || !available || (unavailable.has(id) && !selected);
    button.dataset.state = state;
    button.textContent = { free: "", selected: "✓", held: "–", sold: "×", blocked: "⊘" }[state];
    button.setAttribute("aria-pressed", String(selected));
    button.setAttribute("aria-label", description);
    button.title = description;
    if (visible && !selected && !button.disabled) options.push(new Option(button.dataset.label, id));
  }
  const last = seatList.value;
  seatList.replaceChildren(...options);
  if (options.some((option) => option.value === last)) seatList.value = last;
  seatList.disabled = !options.length;
  document.querySelector("#add-seat").disabled = !options.length;
  document.querySelector("#suggest-seats").disabled = busy || Boolean(hold) || !available;
}

function suggestSeats() {
  const field = document.querySelector("#group-size");
  if (!field.validity.valid || !Number.isInteger(field.valueAsNumber)) {
    showError("Chọn nhóm từ 2 đến 8 ghế.");
    return;
  }
  const unavailable = new Set(stock.taken);
  const rows = new Map();
  for (const seat of seats.values()) {
    const key = JSON.stringify([seat.section, seat.row]);
    if (!rows.has(key)) rows.set(key, []);
    rows.get(key).push(seat);
  }
  for (const row of rows.values()) {
    let consecutive = [];
    for (const seat of row.sort((first, second) => first.x - second.x)) {
      if (unavailable.has(seat.id) || (filter.value && filter.value !== seat.tier)) {
        consecutive = [];
        continue;
      }
      const last = consecutive.at(-1);
      if (last && (last.tier !== seat.tier || last.break_after)) consecutive = [];
      consecutive.push(seat);
      if (consecutive.length === field.valueAsNumber) {
        picked.clear();
        consecutive.forEach((choice) => picked.add(choice.id));
        showError();
        render();
        seatButtons.get(seat.id).focus();
        return;
      }
    }
  }
  showError("Chưa có nhóm ghế liền nhau phù hợp.");
}

async function api(url, options) {
  const response = await fetch(url, options);
  if (response.status === 204) return null;
  const data = await response.json().catch((error) => {
    if (response.ok && error instanceof TypeError) throw error;
    return {};
  });
  if (!response.ok) {
    const error = new Error(data.error || "Yêu cầu chưa thành công. Hãy thử lại.");
    error.status = response.status;
    error.confirmationUrl = data.confirmation_url;
    throw error;
  }
  return data;
}

async function refresh() {
  const updated = await api(booking.dataset.availability);
  stock = updated;
  if (!hold) {
    const unavailable = new Set(stock.taken);
    for (const id of picked) if (unavailable.has(id)) picked.delete(id);
    quantities.forEach((field) => {
      if (field.valueAsNumber > stock.quantities[field.dataset.quantity]) {
        field.value = Math.min(stock.quantities[field.dataset.quantity], 8);
      }
    });
  }
}

start.addEventListener("click", async () => {
  if (busy || hold) return;
  const choice = selection();
  const key = JSON.stringify(choice);
  if (!pending || key !== pending.key) pending = { key, token: requestToken() };
  busy = true;
  showError();
  showLoading("Đang giữ vé…", start);
  render();
  try {
    hold = await api(booking.dataset.hold, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token: pending.token, selection: choice }),
    });
    checkout.elements.request_token.value = hold.token;
    attemptedConfirmation = false;
    hasUncertainConfirmation = false;
    if (hold.total) {
      const qr = new URL(booking.dataset.hold, window.location.href);
      qr.pathname += "/" + hold.token + "/payment-qr.png";
      qr.search = "";
      document.querySelector("#payment-qr-image").src = qr.href;
      document.querySelector("#payment-amount").textContent = displayPrice(hold.total);
      document.querySelector("#transfer-content").textContent = "VEGO-" + hold.token.slice(0, 8);
    }
    updateClock();
  } catch (error) {
    showError(error.message);
    if (error.status === 409) {
      pending = null;
      await refresh().catch(() => {});
    }
  } finally {
    busy = false;
    showLoading();
    render();
    if (hold) checkout.elements.name.focus();
  }
});

payment.querySelectorAll('[name="payment_method"]').forEach((method) => {
  method.addEventListener("change", renderPayment);
});

checkout.elements.card_number.addEventListener("input", (event) => {
  const field = event.target;
  field.value = field.value.replace(/\D/g, "").slice(0, 16).match(/.{1,4}/g)?.join(" ") || "";
});
checkout.elements.card_expiry.addEventListener("input", (event) => {
  const field = event.target;
  const digits = field.value.replace(/\D/g, "").slice(0, 4);
  field.value = digits.length > 2 ? digits.slice(0, 2) + "/" + digits.slice(2) : digits;
});
payment.querySelectorAll("[data-test-card]").forEach((button) => {
  button.addEventListener("click", () => {
    checkout.elements.cardholder.value = "VEGO SANDBOX";
    checkout.elements.card_number.value = button.dataset.testCard;
    checkout.elements.card_expiry.value = "12/30";
    checkout.elements.card_cvv.value = "123";
  });
});

function transient(error) {
  return error instanceof TypeError || [502, 503, 504].includes(error.status);
}

async function confirmWithRetry(body) {
  const delays = [1500, 3000];
  for (let attempt = 0; ; attempt += 1) {
    try {
      return await api(checkout.action, {
        method: "POST", headers: { Accept: "application/json" }, body,
      });
    } catch (error) {
      if (transient(error) || error.status === 500) hasUncertainConfirmation = true;
      if (!transient(error) || attempt === delays.length) throw error;
      showLoading("Máy chủ đang chuyển đổi dự phòng, đang tự động thử lại (lần " +
        (attempt + 1) + "/" + delays.length + ")…", confirm);
      await new Promise((resolve) => window.setTimeout(resolve, delays[attempt]));
    }
  }
}

checkout.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!hold || busy) return;
  const body = new FormData(checkout);
  busy = true;
  attemptedConfirmation = true;
  showError();
  showLoading(hold.total ? "Đang xác nhận thanh toán…" : "Đang xác nhận đặt vé…", confirm);
  render();
  try {
    const result = await confirmWithRetry(body);
    if (!result.confirmation_url) throw new Error("Chưa nhận được mã xác nhận. Hãy thử lại.");
    window.location.assign(result.confirmation_url);
  } catch (error) {
    retryPayment = transient(error);
    if (!hasUncertainConfirmation && [400, 401, 402, 403, 422].includes(error.status)) {
      attemptedConfirmation = false;
    }
    showError(retryPayment ? "Máy chủ vẫn chưa phản hồi. Bấm Thử lại thanh toán để kiểm tra lại cùng lượt giữ vé." :
      error.message);
    if (error.status === 409) await clearHold(false);
    busy = false;
    showLoading();
    render();
    if (hold) confirm.focus();
  }
});

async function clearHold(release) {
  if (release && hold) {
    const url = new URL(booking.dataset.hold, window.location.href);
    url.pathname += "/" + hold.token;
    await api(url, { method: "DELETE" });
  }
  hold = null;
  pending = null;
  attemptedConfirmation = false;
  hasUncertainConfirmation = false;
  retryPayment = false;
  await refresh().catch(() => {});
}

edit.addEventListener("click", async () => {
  if (busy) return;
  busy = true;
  showError();
  render();
  try {
    await clearHold(true);
  } catch (error) {
    if (error.status === 409 && error.confirmationUrl) {
      window.location.assign(error.confirmationUrl);
      return;
    }
    showError(error.message);
  } finally {
    busy = false;
    render();
    if (!hold && !start.disabled) start.focus();
  }
});

function updateClock() {
  if (!hold) return;
  const seconds = Math.max(0, Math.ceil((new Date(hold.expires_at) - Date.now()) / 1000));
  document.querySelector("#countdown").textContent =
    Math.floor(seconds / 60) + ":" + String(seconds % 60).padStart(2, "0");
  if (!seconds && !busy && !attemptedConfirmation) {
    busy = true;
    showError("Đã hết thời gian giữ vé. Chọn vé để tiếp tục.");
    clearHold(false).finally(() => {
      busy = false;
      render();
    });
  }
}

if (seatMap) {
  for (const seat of seats.values()) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "seat";
    button.style.left = seat.x * 100 + "%";
    button.style.top = seat.y * 100 + "%";
    button.dataset.label = locationOf(seat) + " · " + tiers.get(seat.tier).name + " · " +
      displayPrice(tiers.get(seat.tier).price);
    button.addEventListener("click", () => changeSeat(seat.id));
    seatMap.append(button);
    seatButtons.set(seat.id, button);
  }
  filter.addEventListener("change", render);
  document.querySelector("#add-seat").addEventListener("click", () => changeSeat(seatList.value, false));
  document.querySelector("#suggest-seats").addEventListener("click", suggestSeats);
  for (const [id, step] of [["zoom-in", 25], ["zoom-out", -25]]) {
    document.querySelector("#" + id).addEventListener("click", () => {
      zoom = Math.max(100, Math.min(300, zoom + step));
      seatMap.style.width = zoom + "%";
    });
  }
}
quantities.forEach((field) => field.addEventListener("input", () => {
  const count = selectedItems().reduce((sum, item) => sum + item.quantity, 0);
  showError(count > 8 ? "Mỗi đơn đặt tối đa 8 vé." : "");
  render();
}));
window.setInterval(updateClock, 1000);
render();
