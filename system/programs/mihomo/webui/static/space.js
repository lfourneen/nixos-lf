import {cloudScenes} from "./space-clouds.js";
import {planetScenes} from "./space-planets.js";
import {remnantScenes} from "./space-remnants.js";
import {fractal, glow, noiseFrom, randomFrom} from "./space-render.js";

const factories = {...remnantScenes, ...planetScenes, ...cloudScenes};
const compositions = {
  "black-hole": {x: .74, y: .59, tint: [63, 29, 24]},
  "neutron-star": {x: .74, y: .58, tint: [22, 38, 78]},
  "red-giant": {x: .79, y: .66, tint: [70, 24, 23]},
  saturn: {x: .74, y: .59, tint: [36, 34, 55]},
  "solar-system": {x: .59, y: .62, tint: [42, 34, 65]},
  nebula: {x: .73, y: .57, tint: [24, 39, 65]},
  "milky-way": {x: .73, y: .59, tint: [35, 40, 77]},
};
const STORAGE_KEY = "mihomo-space-scenes";
const FRAME_INTERVAL = 1000 / 24;
const MOTION_RATE = .6;

function nextScene() {
  const names = Object.keys(factories);
  let prior;
  try { prior = JSON.parse(sessionStorage.getItem(STORAGE_KEY)); } catch {}
  const remaining = Array.isArray(prior?.remaining) ? names.filter(id => prior.remaining.includes(id)) : [];
  const round = remaining.length ? remaining : names;
  const choices = remaining.length ? remaining : names.filter(id => id !== prior?.last);
  const id = choices[Math.floor(Math.random() * choices.length)];
  try { sessionStorage.setItem(STORAGE_KEY, JSON.stringify({last: id, remaining: round.filter(name => name !== id)})); } catch {}
  return id;
}

function sky(width, height, seed, tint) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d", {alpha: false});
  const gas = document.createElement("canvas");
  gas.width = 192;
  gas.height = Math.round(Math.max(105, Math.min(260, 192 * height / width)));
  const gasContext = gas.getContext("2d", {alpha: false});
  const pixels = gasContext.createImageData(gas.width, gas.height);
  const noise = noiseFrom(seed ^ 0xF18C192B);

  // Generate a faint, irregular dust band behind the foreground scene.
  for (let row = 0; row < gas.height; row += 1) {
    const y = row / gas.height;
    for (let col = 0; col < gas.width; col += 1) {
      const x = col / gas.width;
      const texture = fractal(noise, 9 * x, 7 * y, 1.2);
      const fold = y - (.76 - .51 * x + .095 * Math.sin(8 * x));
      const light = Math.max(0, texture - .23) ** 1.75 * Math.exp(-12 * fold * fold) * .72;
      const index = (row * gas.width + col) * 4;
      pixels.data[index] = 2 + light * tint[0];
      pixels.data[index + 1] = 3 + light * tint[1];
      pixels.data[index + 2] = 7 + light * tint[2];
      pixels.data[index + 3] = 255;
    }
  }
  gasContext.putImageData(pixels, 0, 0);
  context.drawImage(gas, 0, 0, width, height);

  const random = randomFrom(seed ^ 0x9584F353);
  const starColors = ["153 179 212", "177 206 246", "224 214 202", "229 189 150"];
  const count = Math.min(1900, Math.round(width * height / 820));
  const skyScale = Math.min(1.4, Math.sqrt(width * height / 670000));
  for (let i = 0; i < count; i += 1) {
    const x = random() * width;
    const y = random() * height;
    const strength = random() ** 3;
    const radius = Math.max(.3, skyScale * (.34 + strength * 1.02));
    const color = starColors[Math.floor(random() * starColors.length)];
    if (strength > .82 && i % 3 === 0) glow(context, x, y, radius * 4.4, color, strength * .27);
    context.fillStyle = `rgb(${color} / ${.095 + strength * .65})`;
    context.beginPath();
    context.arc(x, y, radius, 0, Math.PI * 2);
    context.fill();
  }
  return canvas;
}

function mountSpace(stage) {
  const canvas = stage.querySelector(".space-scene");
  const context = canvas.getContext("2d", {alpha: false});
  if (!context) return;
  const preview = document.querySelector(".space-preview");
  const previewContext = preview?.getContext("2d");
  const settings = document.querySelector("#view-settings");
  const root = document.documentElement;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let scene;
  let backdrop;
  let view;
  let frame = 0;
  let lastFrame = 0;
  let nextFrame = 0;
  let time = 0;
  let lastPreview = -Infinity;

  function drawPreview() {
    if (!previewContext) return;
    const aspect = preview.width / preview.height;
    const width = Math.min(canvas.width, canvas.height * aspect, 2.7 * view.unit * view.ratio);
    const height = width / aspect;
    const x = Math.max(0, Math.min(canvas.width - width, view.x * view.ratio - width / 2));
    const y = Math.max(0, Math.min(canvas.height - height, view.y * view.ratio - height / 2));
    previewContext.drawImage(canvas, x, y, width, height, 0, 0, preview.width, preview.height);
  }

  function draw(includePreview = false) {
    context.resetTransform();
    context.drawImage(backdrop, 0, 0);
    context.save();
    const scale = view.unit * view.ratio;
    context.setTransform(scale, 0, 0, scale, view.x * view.ratio, view.y * view.ratio);
    context.lineCap = "round";
    scene.paint(context, time, view);
    context.restore();
    if (includePreview || (!settings?.hidden && time - lastPreview >= .12)) {
      drawPreview();
      lastPreview = time;
    }
  }

  function animate(now) {
    frame = requestAnimationFrame(animate);
    if (now < nextFrame) return;
    const elapsed = lastFrame ? Math.min(120, now - lastFrame) : 0;
    time += elapsed * MOTION_RATE / 1000;
    lastFrame = now;
    nextFrame = nextFrame && now - nextFrame < FRAME_INTERVAL ? nextFrame + FRAME_INTERVAL : now + FRAME_INTERVAL;
    draw();
  }

  function stop() {
    cancelAnimationFrame(frame);
    frame = 0;
    lastFrame = 0;
    nextFrame = 0;
  }

  function update() {
    if (root.dataset.background !== "space" || document.hidden) {
      stop();
      return;
    }

    const {width, height} = stage.getBoundingClientRect();
    if (width < 1 || height < 1) return;
    if (!scene) {
      const id = nextScene();
      const seed = Math.floor(Math.random() * 4294967296);
      scene = {id, seed, ...compositions[id], paint: factories[id](seed)};
      stage.dataset.scene = id;
    }

    const ratio = Math.min(window.devicePixelRatio || 1, 1.4, Math.sqrt(1350000 / (width * height)));
    const pixelWidth = Math.ceil(width * ratio);
    const pixelHeight = Math.ceil(height * ratio);
    if (!backdrop || canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
      backdrop = sky(pixelWidth, pixelHeight, scene.seed, scene.tint);
    }

    const narrow = width < 560;
    const unit = Math.min(width * (narrow ? .55 : .39), height * .49);
    const x = width * (narrow ? Math.min(.66, scene.x) : scene.x);
    const y = height * scene.y;
    view = {
      x, y, unit, ratio,
      left: -x / unit, right: (width - x) / unit,
      top: -y / unit, bottom: (height - y) / unit,
    };

    if (reduced.matches) stop();
    draw(true);
    if (!reduced.matches && !frame) frame = requestAnimationFrame(animate);
  }

  new ResizeObserver(update).observe(stage);
  new MutationObserver(update).observe(root, {attributes: true, attributeFilter: ["data-background"]});
  reduced.addEventListener("change", update);
  document.addEventListener("visibilitychange", update);
  window.addEventListener("pagehide", stop);
  window.addEventListener("pageshow", update);
  update();
}

const stage = document.querySelector(".space-stage");
if (stage) mountSpace(stage);
