"use strict";

const editor = document.querySelector("#event-editor");
const initial = JSON.parse(document.querySelector("#admin-data").textContent);
const mode = document.querySelector("#admin-mode");
const tiers = document.querySelector("#admin-tiers");
const questions = document.querySelector("#admin-questions");
const map = document.querySelector("#admin-map");
const image = document.querySelector("#map-image");
const mapTier = document.querySelector("#map-tier");
const seatSelect = document.querySelector("#seat-edit-select");
const seatFields = document.querySelector("#seat-fields");
const seatPanel = document.querySelector("#seat-editor-panel");
const mapStatus = document.querySelector("#admin-status");
const regionBox = document.querySelector("#scan-region");
const reviewed = editor.elements.reviewed;
const seats = new Map((initial.seats || []).map((seat) => [seat.id, seat]));
let selected = "";
let tool = "scan";
let region = [0, 0, 1, 1];
let pointer = null;
let busy = false;
let nextId = 1;

function status(message, isError = false) {
  mapStatus.textContent = message;
  mapStatus.hidden = !message;
  mapStatus.classList.toggle("error", isError);
}

function field(label, key, value, options = {}) {
  const wrapper = document.createElement("label");
  wrapper.append(label);
  const input = document.createElement(options.control || "input");
  input.dataset.field = key;
  if (input.tagName === "INPUT") input.type = options.type || "text";
  if (options.type === "checkbox") {
    wrapper.className = "checkbox";
    input.checked = Boolean(value);
  } else input.value = value ?? "";
  for (const attr of ["maxLength", "min", "max", "step", "pattern", "required"]) {
    if (attr in options) input[attr] = options[attr];
  }
  wrapper.append(input);
  return wrapper;
}

function removeButton(remove) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "button secondary";
  button.textContent = "Xóa";
  button.addEventListener("click", remove);
  return button;
}

function addTier(tier = {}) {
  const row = document.createElement("div");
  row.className = "admin-row";
  const options = { maxLength: 30, required: true, pattern: "[a-z0-9][a-z0-9_\\-]{0,29}" };
  const capacity = field("Số lượng", "capacity", tier.capacity || 100, { type: "number", min: 1, max: 100000, required: true });
  capacity.classList.add("capacity-field");
  row.append(field("Mã hạng", "id", tier.id, options), field("Tên hạng", "name", tier.name, { maxLength: 60, required: true }),
    field("Giá (đ)", "price", tier.price ?? 0, { type: "number", min: 0, max: 100000000, required: true }),
    capacity, removeButton(() => {
      row.remove();
      reviewed.checked = false;
      renderTierOptions();
    }));
  const id = row.querySelector('[data-field="id"]');
  let previous = id.value;
  id.addEventListener("change", () => {
    for (const seat of seats.values()) if (previous && seat.tier === previous) seat.tier = id.value;
    previous = id.value;
    reviewed.checked = false;
    renderTierOptions();
    renderSeats();
  });
  row.querySelector('[data-field="name"]').addEventListener("change", renderTierOptions);
  tiers.append(row);
  modeChanged();
}

function addQuestion(question = {}) {
  const row = document.createElement("div");
  row.className = "admin-row question-row";
  row.append(field("Mã câu hỏi", "id", question.id, { maxLength: 30, required: true, pattern: "[a-z0-9][a-z0-9_\\-]{0,29}" }),
    field("Câu hỏi", "label", question.label, { maxLength: 150, required: true }),
    field("Phương án, mỗi dòng một mục (bỏ trống để nhập văn bản)", "options", (question.options || []).join("\n"), { control: "textarea", maxLength: 1300 }),
    field("Bắt buộc", "required", question.required, { type: "checkbox" }),
    removeButton(() => row.remove()));
  questions.append(row);
}

function readRows(container) {
  return [...container.children].map((row) => Object.fromEntries([...row.querySelectorAll("[data-field]")].map((input) => {
    const key = input.dataset.field;
    const value = input.type === "number" ? input.valueAsNumber : input.type === "checkbox" ? input.checked
      : key === "options" ? input.value.split("\n").map((line) => line.trim()).filter(Boolean) : input.value.trim();
    return [key, value];
  })));
}

function renderTierOptions() {
  fillTiers(mapTier);
  const tierField = seatFields.querySelector('[data-field="tier"]');
  if (tierField) fillTiers(tierField, seats.get(selected)?.tier);
}

function fillTiers(select, value = select.value) {
  const options = readRows(tiers).filter((tier) => tier.id).map((tier) => new Option(tier.name || tier.id, tier.id));
  select.replaceChildren(...options);
  if (options.some((option) => option.value === value)) select.value = value;
}

function modeChanged() {
  const seating = mode.value === "seating";
  document.querySelector("#admin-seating").hidden = !seating;
  tiers.querySelectorAll(".capacity-field").forEach((label) => {
    label.hidden = seating;
    label.querySelector("input").disabled = seating;
  });
  renderTierOptions();
}

function findId() {
  while (seats.has("s" + nextId)) nextId += 1;
  return "s" + nextId++;
}

function seatLabel(seat) {
  return seat.section + " · Hàng " + seat.row + " · Ghế " + seat.number;
}

function makeMarker(seat) {
  const marker = document.createElement("button");
  marker.type = "button";
  marker.className = "seat editor-marker";
  marker.dataset.id = seat.id;
  marker.dataset.state = selected === seat.id ? "selected" : "free";
  marker.style.left = seat.x * 100 + "%";
  marker.style.top = seat.y * 100 + "%";
  marker.textContent = seat.number;
  marker.title = seatLabel(seat);
  marker.setAttribute("aria-label", seatLabel(seat));
  marker.addEventListener("click", (event) => {
    event.stopPropagation();
    if (selected !== seat.id) {
      selected = seat.id;
      seatPanel.open = true;
      renderSeats();
      seatSelect.focus();
    }
  });
  return marker;
}

function renderSeats() {
  map.querySelectorAll(".editor-marker").forEach((marker) => marker.remove());
  const options = [];
  for (const seat of seats.values()) {
    options.push(new Option(seatLabel(seat), seat.id));
    map.append(makeMarker(seat));
  }
  if (!seats.has(selected)) selected = options[0]?.value || "";
  seatSelect.replaceChildren(...options);
  seatSelect.value = selected;
  seatSelect.disabled = !options.length;
  document.querySelector("#delete-seat").disabled = !options.length;
  document.querySelector("#seat-count").textContent = "(" + options.length + ")";
  updateSeatFields();
}

function updateSeatFields() {
  seatFields.replaceChildren();
  const seat = seats.get(selected);
  if (!seat) return;
  seatFields.append(field("Khu", "section", seat.section, { maxLength: 30 }),
    field("Hàng", "row", seat.row, { maxLength: 30 }),
    field("Số ghế", "number", seat.number, { maxLength: 30 }),
    field("Hạng vé", "tier", seat.tier, { control: "select" }),
    field("Có lối đi sau ghế này", "break_after", seat.break_after, { type: "checkbox" }),
    field("Vị trí ngang (0–1)", "x", seat.x, { type: "number", min: 0, max: 1, step: "any" }),
    field("Vị trí dọc (0–1)", "y", seat.y, { type: "number", min: 0, max: 1, step: "any" }));
  fillTiers(seatFields.querySelector("select"), seat.tier);
}

function updateSeat(event) {
  const entry = event.target;
  const seat = seats.get(selected);
  const key = entry.dataset.field;
  if (!seat || !key) return;
  if (!entry.validity.valid || !entry.value.trim()) {
    entry.reportValidity();
    entry.value = seat[key];
    return;
  }
  seat[key] = entry.type === "checkbox" ? entry.checked : entry.type === "number" ? entry.valueAsNumber : entry.value.trim();
  seatSelect.selectedOptions[0].textContent = seatLabel(seat);
  const marker = map.querySelector('[data-id="' + seat.id + '"]');
  if (marker) marker.replaceWith(makeMarker(seat));
  reviewed.checked = false;
}

function point(event) {
  const bounds = image.getBoundingClientRect();
  return [
    Math.round(Math.max(0, Math.min(1, (event.clientX - bounds.left) / bounds.width)) * 1e6) / 1e6,
    Math.round(Math.max(0, Math.min(1, (event.clientY - bounds.top) / bounds.height)) * 1e6) / 1e6,
  ];
}

function setRegion(start, end) {
  region = [Math.min(start[0], end[0]), Math.min(start[1], end[1]),
    Math.max(start[0], end[0]), Math.max(start[1], end[1])];
  regionBox.hidden = false;
  regionBox.style.left = region[0] * 100 + "%";
  regionBox.style.top = region[1] * 100 + "%";
  regionBox.style.width = (region[2] - region[0]) * 100 + "%";
  regionBox.style.height = (region[3] - region[1]) * 100 + "%";
}

function switchTool(name) {
  tool = name;
  for (const [button, value] of [["scan-mode", "scan"], ["add-mode", "add"], ["move-mode", "move"]]) {
    document.querySelector("#" + button).setAttribute("aria-pressed", String(value === tool));
  }
  status({ scan: "Kéo trên ảnh để khoanh vùng cần quét.", add: "Bấm vào ảnh để đặt ghế mới.", move: "Kéo điểm ghế trên ảnh để đổi vị trí." }[tool]);
}

function createSeat(data) {
  const seat = { ...data, id: findId(), section: document.querySelector("#map-section").value.trim(), tier: mapTier.value };
  seats.set(seat.id, seat);
  return seat;
}

function validSeatDefaults() {
  if (mapTier.value && document.querySelector("#map-section").value.trim()) return true;
  status("Nhập tên khu và chọn hạng vé cho ghế.", true);
  return false;
}

function manualSeat(x, y) {
  if (!validSeatDefaults()) return;
  if (seats.size >= 500) {
    status("Sơ đồ có tối đa 500 ghế.", true);
    return;
  }
  const used = new Set([...seats.values()].filter((seat) => seat.section === document.querySelector("#map-section").value.trim()
    && seat.row === "1").map((seat) => seat.number));
  let number = 1;
  while (used.has(String(number))) number += 1;
  selected = createSeat({ x, y, row: "1", number: String(number) }).id;
  reviewed.checked = false;
  seatPanel.open = true;
  renderSeats();
}

async function call(url, body, type) {
  const headers = { "X-CSRF-Token": editor.elements.csrf.value };
  if (type) headers["Content-Type"] = type;
  const response = await fetch(url, { method: "POST", headers, body });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(result.error || "Yêu cầu chưa thành công. Hãy thử lại.");
  return result;
}

document.querySelector("#upload-image").addEventListener("click", async () => {
  if (busy) return;
  const file = document.querySelector("#map-upload").files[0];
  if (!file) return status("Chọn ảnh PNG hoặc JPEG để tải lên.", true);
  if (seats.size && !window.confirm("Thay ảnh sẽ xóa toàn bộ ghế hiện có. Tiếp tục thay ảnh?")) return;
  const body = new FormData();
  body.set("image", file);
  body.set("draft_version", editor.elements.draft_version.value);
  try {
    busy = true;
    status("Đang tải ảnh…");
    const data = await call(editor.dataset.upload, body);
    editor.elements.draft_version.value = data.draft_version;
    image.src = data.url + "?v=" + Date.now();
    document.querySelector("#map-editor").hidden = false;
    region = [0, 0, 1, 1];
    regionBox.hidden = true;
    seats.clear();
    reviewed.checked = false;
    renderSeats();
    switchTool("scan");
  } catch (error) {
    status(error.message, true);
  } finally {
    busy = false;
  }
});

document.querySelector("#scan-seats").addEventListener("click", async () => {
  if (busy || !image.complete || !image.naturalWidth || !validSeatDefaults()) return;
  try {
    busy = true;
    status("Đang phân tích ảnh…");
    const data = await call(editor.dataset.detect, JSON.stringify({
      region,
      draft_version: editor.elements.draft_version.value,
      min_size: document.querySelector("#min-size").valueAsNumber,
      max_size: document.querySelector("#max-size").valueAsNumber,
    }), "application/json");
    const matches = data.seats.filter((point) => ![...seats.values()].some((seat) =>
      Math.hypot((seat.x - point.x) * image.naturalWidth, (seat.y - point.y) * image.naturalHeight) < 5));
    if (seats.size + matches.length > 500) {
      status("Sơ đồ có tối đa 500 ghế. Hãy thu hẹp vùng quét.", true);
      return;
    }
    matches.forEach(createSeat);
    if (matches.length) {
      selected = "";
      reviewed.checked = false;
      renderSeats();
    }
    status(matches.length ? "Thêm " + matches.length + " ghế đề xuất. Hãy kiểm tra nhãn và vị trí."
      : "Không có ghế mới. Chỉnh vùng hoặc kích thước, hoặc đặt ghế thủ công.");
  } catch (error) {
    status(error.message, true);
  } finally {
    busy = false;
  }
});

map.addEventListener("pointerdown", (event) => {
  if (busy || event.button !== 0 || !image.naturalWidth) return;
  const marker = event.target.closest(".editor-marker");
  const start = point(event);
  if (tool === "add" && !marker) {
    manualSeat(...start);
    return;
  }
  if ((tool === "scan" && !marker) || (tool === "move" && marker)) {
    pointer = { id: event.pointerId, start, marker, moved: false };
    map.setPointerCapture(event.pointerId);
  }
});

map.addEventListener("pointermove", (event) => {
  if (!pointer || pointer.id !== event.pointerId) return;
  const current = point(event);
  pointer.moved = pointer.moved || Math.hypot(current[0] - pointer.start[0], current[1] - pointer.start[1]) > 0.004;
  if (!pointer.moved) return;
  if (pointer.marker) {
    pointer.marker.style.left = current[0] * 100 + "%";
    pointer.marker.style.top = current[1] * 100 + "%";
  } else setRegion(pointer.start, current);
});

map.addEventListener("pointerup", (event) => {
  if (!pointer || pointer.id !== event.pointerId) return;
  if (pointer.marker) {
    selected = pointer.marker.dataset.id;
    if (pointer.moved) {
      const [x, y] = point(event);
      Object.assign(seats.get(selected), { x, y });
      reviewed.checked = false;
    }
    seatPanel.open = true;
    renderSeats();
  }
  pointer = null;
});

map.addEventListener("pointercancel", () => {
  pointer = null;
  renderSeats();
});

document.querySelector("#delete-seat").addEventListener("click", () => {
  seats.delete(selected);
  reviewed.checked = false;
  renderSeats();
});
document.querySelector("#bulk-seats").addEventListener("click", () => {
  if (!validSeatDefaults()) return;
  const area = document.querySelector("#map-section").value.trim();
  const rowName = document.querySelector("#bulk-row").value.trim();
  const start = document.querySelector("#bulk-start");
  if (!start.reportValidity() || !Number.isInteger(start.valueAsNumber)) return;
  const rows = new Map();
  for (const seat of seats.values()) {
    if (seat.section !== area || (rowName && seat.row !== rowName)) continue;
    if (!rows.has(seat.row)) rows.set(seat.row, []);
    rows.get(seat.row).push(seat);
  }
  if (!rows.size) return status("Không tìm thấy ghế thuộc khu hoặc hàng vừa nhập.", true);
  let count = 0;
  for (const row of rows.values()) {
    row.sort((first, second) => first.x - second.x);
    row.forEach((seat, index) => {
      seat.number = String(start.valueAsNumber + index);
      seat.tier = mapTier.value;
      count += 1;
    });
  }
  reviewed.checked = false;
  renderSeats();
  status("Đã đánh số và gán hạng " + count + " ghế.");
});
seatSelect.addEventListener("change", () => { selected = seatSelect.value; renderSeats(); });
seatFields.addEventListener("change", updateSeat);
document.querySelector("#scan-mode").addEventListener("click", () => switchTool("scan"));
document.querySelector("#add-mode").addEventListener("click", () => switchTool("add"));
document.querySelector("#move-mode").addEventListener("click", () => switchTool("move"));
document.querySelector("#add-tier").addEventListener("click", () => addTier());
document.querySelector("#add-question").addEventListener("click", () => addQuestion());
mode.addEventListener("change", modeChanged);

editor.addEventListener("submit", (event) => {
  if (busy) {
    event.preventDefault();
    return;
  }
  document.querySelector("#admin-settings").value = JSON.stringify({
    tiers: readRows(tiers), questions: readRows(questions), seats: [...seats.values()],
  });
});
(initial.tiers || []).forEach(addTier);
(initial.questions || []).forEach(addQuestion);
modeChanged();
renderSeats();
