"use strict";

const scanner = document.querySelector("#scanner");
const ticketField = document.querySelector("#scan-ticket");
const video = document.querySelector("#scan-camera");
const cameraButton = document.querySelector("#use-camera");
const result = document.querySelector("#scan-result");
const submit = scanner.querySelector("[type=submit]");
const canvas = document.createElement("canvas");
const context = canvas.getContext("2d", { willReadFrequently: true });
let camera;
let schedule;
let busy = false;
let cameraPending = false;
let lastCode = "";

function show(message, error = false) {
  result.textContent = message;
  result.hidden = false;
  result.classList.toggle("error", error);
}

scanner.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  submit.disabled = true;
  try {
    const response = await fetch(scanner.action, { method: "POST", body: new FormData(scanner) });
    const reply = await response.json();
    show(reply.message || reply.error || "Phiên soát vé đã hết hạn. Hãy đăng nhập lại.", !response.ok);
    if (response.ok || response.status === 409) ticketField.value = "";
  } catch {
    show("Máy chủ chưa phản hồi. Giữ mã và thử lại, hoặc đăng nhập lại nếu phiên đã hết hạn.", true);
  } finally {
    busy = false;
    submit.disabled = false;
    ticketField.focus();
  }
});

function stopCamera() {
  clearInterval(schedule);
  camera?.getTracks().forEach((track) => track.stop());
  camera = null;
  video.srcObject = null;
  video.hidden = true;
  cameraButton.textContent = "Bật camera";
  lastCode = "";
}

function readCamera() {
  if (busy || !scanner.elements.show.value || video.readyState < 2 || !video.videoWidth) return;
  canvas.width = Math.min(video.videoWidth, 600);
  canvas.height = Math.round(video.videoHeight * canvas.width / video.videoWidth);
  context.drawImage(video, 0, 0, canvas.width, canvas.height);
  const frame = context.getImageData(0, 0, canvas.width, canvas.height);
  const code = window.jsQR(frame.data, canvas.width, canvas.height, { inversionAttempts: "dontInvert" })?.data || "";
  if (!code) {
    lastCode = "";
    return;
  }
  if (code === lastCode || !/^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(code)) return;
  lastCode = code;
  ticketField.value = code;
  scanner.requestSubmit();
}

cameraButton.addEventListener("click", async () => {
  if (camera) {
    stopCamera();
    return;
  }
  if (cameraPending) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.jsQR || !context) {
    show("Camera không khả dụng. Hãy nhập mã hoặc dùng máy quét mã.", true);
    return;
  }
  if (!scanner.elements.show.value) {
    show("Chọn suất trước khi bật camera.", true);
    scanner.elements.show.focus();
    return;
  }
  cameraPending = true;
  try {
    camera = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
    video.srcObject = camera;
    video.hidden = false;
    await video.play();
    cameraButton.textContent = "Tắt camera";
    schedule = setInterval(readCamera, 250);
    show("Đưa QR của vé vào khung camera.");
  } catch {
    stopCamera();
    show("Không mở được camera. Hãy nhập mã hoặc dùng máy quét mã.", true);
  } finally {
    cameraPending = false;
  }
});
window.addEventListener("pagehide", stopCamera);
submit.disabled = false;
cameraButton.disabled = false;
