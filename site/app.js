"use strict";

const canvas = document.querySelector("#pose");
const ctx = canvas.getContext("2d");
const status = document.querySelector("#pose-status");
const promptButton = document.querySelector("#play-prompt");
const tabs = Array.from(document.querySelectorAll("[data-mode]"));
const actionButtons = Array.from(document.querySelectorAll("[data-motion]"));
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");

const motions = {
  idle: "待机 · 站立",
  walk: "行走 · 双腿交替",
  crouch: "蹲下 · 髋膝弯曲",
  look: "转头 · 双手保持位置",
  calibrate: "校准 · T-pose",
  wave: "播放 · 右手挥手",
  sit: "播放 · 坐下",
};

const profiles = {
  minimal: { label: "3 点 · 髋、双脚", points: ["hip", "leftFoot", "rightFoot"] },
  standard: { label: "4 点 · 髋、胸、双脚", points: ["hip", "chest", "leftFoot", "rightFoot"] },
  full: {
    label: "8 点 · 髋、胸、双脚、双膝、双肘",
    points: ["hip", "chest", "leftFoot", "rightFoot", "leftKnee", "rightKnee", "leftElbow", "rightElbow"],
  },
};

let mode = "desktop";
let motion = "idle";
let profile = "standard";
let started = performance.now();
let timer;
let pointerAngle = null;
let frame = 0;
let onScreen = false;
let width = 0;
let height = 0;

function setMotion(next, duration = 0) {
  clearTimeout(timer);
  motion = next;
  pointerAngle = null;
  started = performance.now();
  status.textContent = motions[motion];
  promptButton.disabled = false;
  for (const button of actionButtons) {
    if (button.hasAttribute("aria-pressed")) {
      button.setAttribute("aria-pressed", String(button.dataset.motion === motion));
    }
  }
  if (duration) timer = setTimeout(() => setMotion("idle"), duration);
  scheduleFrame();
}

function doDesktopAction(action) {
  if (motion === action) {
    setMotion("idle");
    return;
  }
  setMotion(action, action === "calibrate" ? 3500 : 0);
}

function selectMode(tab) {
  mode = tab.dataset.mode;
  for (const candidate of tabs) {
    const selected = candidate === tab;
    candidate.setAttribute("aria-selected", String(selected));
    candidate.tabIndex = selected ? 0 : -1;
    document.getElementById(candidate.getAttribute("aria-controls")).hidden = !selected;
  }
  setMotion("idle");
}

for (const tab of tabs) {
  tab.addEventListener("click", () => selectMode(tab));
  tab.addEventListener("keydown", (event) => {
    const index = tabs.indexOf(tab);
    const destinations = {
      ArrowLeft: (index + tabs.length - 1) % tabs.length,
      ArrowUp: (index + tabs.length - 1) % tabs.length,
      ArrowRight: (index + 1) % tabs.length,
      ArrowDown: (index + 1) % tabs.length,
      Home: 0,
      End: tabs.length - 1,
    };
    if (!Object.hasOwn(destinations, event.key)) return;
    event.preventDefault();
    const next = tabs[destinations[event.key]];
    selectMode(next);
    next.focus();
  });
}

for (const button of actionButtons) {
  button.addEventListener("click", () => {
    const action = button.dataset.motion;
    if (mode === "desktop") doDesktopAction(action);
    else setMotion(action, 3000);
  });
}

promptButton.addEventListener("click", () => {
  const action = document.querySelector("#prompt-choice").value;
  setMotion("idle");
  status.textContent = "模拟生成中…";
  promptButton.disabled = true;
  timer = setTimeout(() => setMotion(action, 3000), 650);
});

document.querySelector("#reset-pose").addEventListener("click", () => setMotion("idle"));

canvas.addEventListener("keydown", (event) => {
  if (mode !== "desktop" || event.altKey || event.ctrlKey || event.metaKey) return;
  const keys = { w: "walk", a: "walk", s: "walk", d: "walk", c: "crouch", f7: "calibrate", f9: "idle" };
  const key = event.key.toLowerCase();
  if (!Object.hasOwn(keys, key)) return;
  event.preventDefault();
  if (event.repeat) return;
  if (keys[key] === "idle") setMotion("idle");
  else doDesktopAction(keys[key]);
});

function aimHead(event) {
  if (mode !== "desktop" || !["idle", "look"].includes(motion)) return;
  if (motion === "idle") setMotion("look");
  const bounds = canvas.getBoundingClientRect();
  pointerAngle = Math.max(-1, Math.min(1, (event.clientX - bounds.left) / bounds.width * 2 - 1));
  scheduleFrame();
}

canvas.addEventListener("pointermove", (event) => {
  if (event.pointerType === "mouse" || event.buttons === 1) aimHead(event);
});
canvas.addEventListener("pointerdown", aimHead);
canvas.addEventListener("pointerleave", () => {
  if (pointerAngle !== null) setMotion("idle");
});

const routes = {
  glass: {
    text: "GlassVR 给 SteamVR 提供虚拟设备。vdvr 将头显、右手柄和左手柄姿态分别发到三个本地 UDP 端口。",
    packets: ["9100 · 头显", "9101 · 右手柄", "9102 · 左手柄"],
  },
  osc: {
    text: "VRChat 的 OSC 接收身体追踪器的位置与旋转、空间对齐数据和部分输入，例如跳跃与麦克风开关。",
    packets: ["/tracking/trackers/1…8", "/tracking/trackers/head", "/input/*"],
  },
};

const routeButtons = document.querySelectorAll("[data-route]");
for (const button of routeButtons) {
  button.addEventListener("click", () => {
    const route = routes[button.dataset.route];
    for (const candidate of routeButtons) candidate.setAttribute("aria-pressed", String(candidate === button));
    document.querySelector("#route-description").textContent = route.text;
    const items = route.packets.map((packet) => {
      const item = document.createElement("li");
      item.textContent = packet;
      return item;
    });
    document.querySelector("#route-packets").replaceChildren(...items);
  });
}

const profileButtons = document.querySelectorAll("[data-profile]");
for (const button of profileButtons) {
  button.addEventListener("click", () => {
    profile = button.dataset.profile;
    for (const candidate of profileButtons) candidate.setAttribute("aria-pressed", String(candidate === button));
    document.querySelector("#profile-description").textContent = profiles[profile].label;
    scheduleFrame();
  });
}

async function copyText(text) {
  if (navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(text);
      return true;
    } catch {
      // Some local file and embedded browser contexts restrict the Clipboard API.
    }
  }
  const focused = document.activeElement;
  const field = document.createElement("textarea");
  field.value = text;
  field.readOnly = true;
  field.style.cssText = "position:fixed;inset:0 auto auto 0;opacity:0";
  document.body.append(field);
  field.select();
  let copied = false;
  try {
    copied = document.execCommand("copy");
  } finally {
    field.remove();
    focused?.focus({ preventScroll: true });
  }
  return copied;
}

for (const button of document.querySelectorAll("[data-copy]")) {
  button.addEventListener("click", async () => {
    const output = document.getElementById(button.dataset.copy);
    const message = document.querySelector("#copy-status");
    if (await copyText(output.textContent.trim()).catch(() => false)) {
      for (const candidate of document.querySelectorAll("[data-copy]")) candidate.textContent = "复制";
      button.textContent = "已复制";
      message.textContent = "命令已复制。";
      return;
    }
    const range = document.createRange();
    range.selectNodeContents(output);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    message.textContent = "已选中命令，可按 Ctrl+C 复制。";
  });
}

function buildPose(elapsed) {
  const phase = reducedMotion.matches ? 0.9 : elapsed;
  const stride = motion === "walk" ? Math.sin(phase * 6.4) : 0;
  const bend = motion === "crouch" ? 26 : motion === "sit" ? 45 : 0;
  const bob = reducedMotion.matches ? 0 : Math.sin(phase * 2.8) * 1.5 - Math.abs(stride) * 5;
  const hips = bend + bob;
  const angle = motion === "look" ? pointerAngle ?? Math.sin(phase * 2.35) * .82 : 0;
  const wave = motion === "wave";
  const tPose = motion === "calibrate";
  return {
    head: [angle * 9, 32 + hips],
    angle,
    chest: [0, 87 + hips],
    hip: [0, 137 + hips],
    leftShoulder: [36, 78 + hips],
    rightShoulder: [-36, 78 + hips],
    leftElbow: [tPose ? 75 : 48, (tPose ? 78 : 116) + hips],
    rightElbow: [tPose ? -75 : -48, (wave ? 55 : tPose ? 78 : 116) + hips],
    leftHand: [tPose ? 117 : 43, (tPose ? 78 : 151) + hips],
    rightHand: [wave ? -65 - Math.sin(phase * 8) * 15 : tPose ? -117 : -43, (wave ? 20 : tPose ? 78 : 151) + hips],
    leftKnee: [22 + bend * .55 + stride * 16, 179 + hips * .48 - Math.max(stride, 0) * 13],
    rightKnee: [-22 - bend * .55 + stride * 16, 179 + hips * .48 + Math.min(stride, 0) * 13],
    leftFoot: [24 + stride * 27, 228 - Math.max(stride, 0) * 23],
    rightFoot: [-24 + stride * 27, 228 + Math.min(stride, 0) * 23],
  };
}

function stroke(points, color, thickness = 1) {
  ctx.beginPath();
  ctx.moveTo(...points[0]);
  for (const point of points.slice(1)) ctx.lineTo(...point);
  ctx.strokeStyle = color;
  ctx.lineWidth = thickness;
  ctx.stroke();
}

function dot(point, color, radius) {
  ctx.beginPath();
  ctx.arc(...point, radius, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

function drawFloor() {
  const ground = height * .89;
  const center = width / 2;
  const radius = Math.min(width * .335, height * .58);
  ctx.save();
  for (let offset = -5; offset <= 5; offset++) {
    stroke([[center + offset * radius / 19, height * .55], [center + offset * width / 5, height]], "#3e542f68");
  }
  for (const row of [.64, .69, .76, .86, .98]) {
    stroke([[0, height * row], [width, height * row]], "#3e542f68");
  }
  for (const scale of [1, .72]) {
    ctx.beginPath();
    ctx.ellipse(center, ground, radius * scale, radius * .18 * scale, 0, 0, Math.PI * 2);
    ctx.strokeStyle = scale === 1 ? "#8baa4b83" : "#6c8e444f";
    ctx.stroke();
  }
  ctx.restore();
}

function drawPose(time) {
  frame = 0;
  if (!ctx || !height || !width) return;
  ctx.clearRect(0, 0, width, height);
  drawFloor();
  const pose = buildPose((time - started) / 1000);
  const scale = Math.min(height / 286, width / 282);
  ctx.save();
  ctx.translate(width / 2, height * .89 - 228 * scale);
  ctx.scale(scale, scale);
  ctx.lineCap = "round";
  ctx.lineJoin = "round";

  const limbs = [
    [pose.leftHand, pose.leftElbow, pose.leftShoulder, pose.chest, pose.rightShoulder, pose.rightElbow, pose.rightHand],
    [pose.head, pose.chest, pose.hip],
    [pose.leftFoot, pose.leftKnee, pose.hip, pose.rightKnee, pose.rightFoot],
  ];
  for (const limb of limbs) {
    stroke(limb, "#384b2b", 15);
    stroke(limb, "#8ea97c", 3);
  }

  const [headX, headY] = pose.head;
  ctx.fillStyle = "#192819";
  ctx.strokeStyle = "#bbcdb1";
  ctx.lineWidth = 2;
  ctx.beginPath();
  ctx.ellipse(headX, headY, 17, 21, 0, 0, Math.PI * 2);
  ctx.fill();
  ctx.stroke();
  const visorX = headX + pose.angle * 7;
  stroke([[visorX - 11, headY - 3], [visorX + 11, headY - 3]], "#e3eddb", 7);
  stroke([[visorX - 6, headY - 3], [visorX + 6, headY - 3]], "#96b982", 2);
  for (const hand of [pose.leftHand, pose.rightHand]) {
    dot(hand, "#385030", 10);
    dot(hand, "#e3eddb", 4.5);
  }
  for (const point of profiles[profile].points) {
    dot(pose[point], "#c7fa6633", 13);
    dot(pose[point], "#c7fa66", 5.5);
    dot(pose[point], "#f4ffd9", 2);
  }
  ctx.restore();
  if (onScreen && !reducedMotion.matches) scheduleFrame();
}

function scheduleFrame() {
  if (!frame && ctx) frame = requestAnimationFrame(drawPose);
}

if (ctx) {
  const observer = new ResizeObserver(() => {
    width = canvas.clientWidth;
    height = canvas.clientHeight;
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(height * ratio);
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    scheduleFrame();
  });
  observer.observe(canvas);

  new IntersectionObserver(([entry]) => {
    onScreen = entry.isIntersecting;
    if (onScreen) scheduleFrame();
  }).observe(canvas);
  reducedMotion.addEventListener("change", scheduleFrame);
}
