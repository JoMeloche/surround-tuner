"use strict";

const $ = (id) => document.getElementById(id);
const STEP = 0.02;
const SETTLE_MS = 900; // ignore the PC's older volume this long after a touch
const SILENT_MS = 25000; // the PC sends something at least every 10 s

let state = null;
let drawn = "";
let level = 0;
let touchedAt = 0;
let dragging = false;
let source = null;
let lastHeard = 0;
let retry = 0;
let retryDelay = 500;

const buzz = (ms) => { if (navigator.vibrate) navigator.vibrate(ms); };

async function post(path, data) {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(body.error || "failed"), { status: res.status });
  return body;
}

function command(data) {
  return post("/api/command", data).catch((err) => {
    if (err.status === 401) showPair();
    else { offline(); connect(); }
  });
}

// ---- volume ----

let sending = false;
let wanted = null;

async function sendVolume() {
  if (sending) return;
  sending = true;
  while (wanted !== null) {
    const value = wanted;
    wanted = null;
    await command({ cmd: "volume", value });
  }
  sending = false;
}

function setLevel(value) {
  level = Math.min(1, Math.max(0, value));
  touchedAt = Date.now();
  wanted = Math.round(level * 1000) / 1000;
  drawVolume();
  sendVolume();
  if (state && state.volume && state.volume.muted) {
    state.volume.muted = false;
    command({ cmd: "mute", on: false });
  }
}

function drawVolume() {
  const percent = Math.round(level * 100);
  const muted = Boolean(state && state.volume && state.volume.muted);
  $("vol-text").textContent = muted ? "Muted" : percent;
  $("fill").style.transform = `scaleX(${level})`;
  $("volume").classList.toggle("muted", muted);
  $("slider").classList.toggle("high", level > 0.5); // the hint would sit on the fill
  $("mute").setAttribute("aria-pressed", muted);
  $("mute").textContent = muted ? "Unmute" : "Mute";
  $("slider").setAttribute("aria-valuenow", percent);
  $("slider").setAttribute("aria-valuetext", muted ? "Muted" : `${percent} percent`);
}

// Sliding moves the volume from where it is. A tap does nothing, so brushing
// the bar can't make it suddenly loud.
let startX = 0;
let startLevel = 0;
const slider = $("slider");
slider.addEventListener("pointerdown", (e) => {
  dragging = true;
  startX = e.clientX;
  startLevel = level;
  slider.setPointerCapture(e.pointerId);
  slider.classList.add("drag");
});
slider.addEventListener("pointermove", (e) => {
  if (!dragging || e.clientX === startX) return;
  slider.classList.add("used");
  const before = Math.round(level * 20);
  setLevel(startLevel + (e.clientX - startX) / slider.clientWidth);
  if (Math.round(level * 20) !== before) buzz(4);
});
for (const type of ["pointerup", "pointercancel"]) {
  slider.addEventListener(type, () => {
    dragging = false;
    slider.classList.remove("drag");
  });
}
slider.addEventListener("keydown", (e) => {
  const step = { ArrowRight: STEP, ArrowUp: STEP, ArrowLeft: -STEP, ArrowDown: -STEP }[e.key];
  if (step) { e.preventDefault(); setLevel(level + step); }
});

// Hold a button to keep going.
for (const [id, step] of [["up", STEP], ["down", -STEP]]) {
  let timer = 0;
  let held = false;
  const stop = () => { clearTimeout(timer); timer = 0; };
  const go = () => {
    held = true;
    setLevel(level + step);
    buzz(6);
    timer = setTimeout(go, 110);
  };
  const button = $(id);
  button.addEventListener("pointerdown", () => { held = false; stop(); timer = setTimeout(go, 400); });
  for (const type of ["pointerup", "pointercancel", "pointerleave"]) button.addEventListener(type, stop);
  button.addEventListener("contextmenu", (e) => e.preventDefault());
  button.addEventListener("click", () => {
    if (!held) { setLevel(level + step); buzz(6); }
    held = false;
  });
}

$("mute").addEventListener("click", () => {
  if (!state || !state.volume) return;
  state.volume.muted = !state.volume.muted;
  drawVolume();
  buzz(8);
  command({ cmd: "mute", on: state.volume.muted });
});

// ---- profiles and switches ----

function tileButton(cls, icon, pressed) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = cls;
  button.setAttribute("aria-pressed", pressed);
  const tile = document.createElement("span");
  tile.className = "tile";
  const image = document.createElement("span");
  image.className = `icon i-${icon}`;
  tile.append(image);
  button.append(tile);
  return button;
}

function draw() {
  const connected = state.power ? `Connected to ${state.pc}` : `Processing is off on ${state.pc}`;
  $("status").textContent = state.playing.length ? `Playing: ${state.playing.join(", ")}` : connected;
  $("volume").hidden = !state.volume;
  if (state.volume && !dragging && Date.now() - touchedAt > SETTLE_MS) level = state.volume.level;
  drawVolume();
  $("auto").checked = state.auto;

  // Only rebuild the buttons when they change, so a tap or the keyboard
  // focus isn't lost to an unrelated update.
  const shown = JSON.stringify([state.profiles, state.active, state.toggles]);
  if (shown === drawn) return;
  drawn = shown;

  $("profiles").replaceChildren(...state.profiles.map((p) => {
    const button = tileButton("profile", p.icon, p.id === state.active);
    const name = document.createElement("span");
    name.textContent = p.name;
    button.append(name);
    button.addEventListener("click", () => {
      state.active = p.id;
      draw();
      buzz(12);
      command({ cmd: "profile", id: p.id });
    });
    return button;
  }));

  const icons = { night: "night", dialogue: "voice" };
  $("toggles").replaceChildren(...state.toggles.map((t) => {
    const button = tileButton("toggle", icons[t.key] || "star", t.on);
    const text = document.createElement("span");
    text.textContent = t.label;
    const small = document.createElement("small");
    small.textContent = t.on ? "On" : "Off";
    text.append(small);
    button.append(text);
    button.addEventListener("click", () => {
      t.on = !t.on;
      draw();
      buzz(12);
      command({ cmd: "toggle", key: t.key, on: t.on });
    });
    return button;
  }));
}

$("auto").addEventListener("change", (e) => command({ cmd: "auto", on: e.target.checked }));

$("forget").addEventListener("click", async () => {
  if (!confirm("Unpair this phone? You'll need a new code to use the remote again.")) return;
  await post("/api/unpair", {}).catch(() => {});
  showPair();
});

// ---- connection ----

function offline() {
  $("remote").classList.add("offline");
  $("status").textContent = "Looking for your PC…";
}

function disconnect() {
  clearTimeout(retry);
  if (source) source.close();
  source = null;
}

async function connect() {
  disconnect();
  let res;
  try {
    res = await fetch("/api/state", { signal: AbortSignal.timeout(5000) });
  } catch {
    offline();
    retry = setTimeout(connect, retryDelay);
    retryDelay = Math.min(5000, retryDelay * 1.6);
    return;
  }
  if (res.status === 401) return showPair();
  disconnect(); // another call may have connected meanwhile
  retryDelay = 500;
  lastHeard = Date.now();
  source = new EventSource("/api/events");
  source.onmessage = (e) => {
    lastHeard = Date.now();
    state = JSON.parse(e.data);
    $("remote").classList.remove("offline");
    $("pair").hidden = true;
    $("remote").hidden = false;
    draw();
  };
  source.addEventListener("ping", () => { lastHeard = Date.now(); });
  source.addEventListener("unpaired", showPair);
  source.onerror = () => {
    disconnect();
    offline();
    retry = setTimeout(connect, retryDelay);
  };
}

setInterval(() => {
  if (source && Date.now() - lastHeard > SILENT_MS) { offline(); connect(); }
}, 5000);
// Phones freeze pages in the background; catch up at once when it is back.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) { if ($("pair").hidden) connect(); } else disconnect();
});

// ---- pairing ----

const ERRORS = {
  wrong: "That code isn't right. Check it on your PC.",
  closed: "Pairing isn't open. Press “Pair a phone” on your PC.",
};

function showPair() {
  disconnect();
  $("remote").hidden = true;
  $("pair").hidden = false;
}

async function pair(proof) {
  const button = $("pair-form").querySelector("button");
  button.disabled = true;
  $("pair-error").textContent = "";
  try {
    await post("/api/pair", { proof });
    buzz(30);
    $("code").value = "";
    connect();
  } catch (err) {
    showPair();
    $("pair-error").textContent = ERRORS[err.message] || "Couldn't reach your PC. Is the phone on the same Wi-Fi?";
    $("code").select();
  }
  button.disabled = false;
}

$("code").addEventListener("input", (e) => {
  const digits = e.target.value.replace(/\D/g, "").slice(0, 6);
  e.target.value = digits.length > 3 ? `${digits.slice(0, 3)} ${digits.slice(3)}` : digits;
});
$("pair-form").addEventListener("submit", (e) => {
  e.preventDefault();
  const digits = $("code").value.replace(/\D/g, "");
  if (digits.length === 6) pair(digits);
  else $("pair-error").textContent = "The code has 6 digits.";
});

function start() {
  const secret = location.hash.slice(1);
  if (secret) {
    history.replaceState(null, "", location.pathname);
    pair(secret);
  } else {
    connect();
  }
}
window.addEventListener("hashchange", start);
start();
