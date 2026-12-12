import {spaceGL} from "./space-gl.js";
import {cloudScenes} from "./space-clouds.js";
import {planetScenes} from "./space-planets.js";
import {remnantScenes} from "./space-remnants.js";
import {fractal, glow, noiseFrom, randomFrom} from "./space-render.js";

const factories = {...remnantScenes, ...planetScenes, ...cloudScenes};
const compositions = {
  "black-hole": {x: .62, y: .59, tint: [63, 29, 24]},
  "neutron-star": {x: .675, y: .61, tint: [22, 38, 78]},
  "red-giant": {x: .659, y: .589, tint: [70, 24, 23]},
  saturn: {x: .573, y: .614, tint: [36, 34, 55]},
  "solar-system": {x: .50, y: .557, tint: [42, 34, 65]},
  nebula: {x: .605, y: .602, tint: [24, 39, 65]},
  "milky-way": {x: .585, y: .60, tint: [35, 40, 77]},
};
const labels = {
  "black-hole": ["黑洞", "Black hole"], "neutron-star": ["中子星", "Neutron star"],
  "red-giant": ["红巨星", "Red giant"], saturn: ["土星", "Saturn"],
  "solar-system": ["太阳系", "Solar system"], nebula: ["星云", "Nebula"],
  "milky-way": ["银河系", "Milky Way"],
};
const STORAGE_KEY = "mihomo-space-scenes";
const FRAME_INTERVAL = 1000 / 24;
const MOTION_RATE = .3;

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

// Canvas fallback keeps stars out of the silhouettes, including the gaps
// in Saturn's rings. Moving planets add a soft mask at their own positions.
function clearOfBody(id, x, y, roll) {
  const radius = Math.hypot(x, y);
  if (id === "black-hole") return Math.min(radius - .89, Math.abs(y + x * .108) * 2.3 - .55);
  if (id === "neutron-star") return radius - .65;
  if (id === "red-giant") return radius - .89;
  if (id === "solar-system") return radius - .34;
  if (id === "saturn") {
    const c = Math.cos(.42 + roll), s = Math.sin(.42 + roll);
    return Math.min(radius - .57, Math.hypot(x * c - y * s, (x * s + y * c) / .43) - 1.25);
  }
  return .4;
}

function sky(width, height, {seed, tint, id}, view) {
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
  const twinkles = [];
  const starColors = ["153 179 212", "177 206 246", "224 214 202", "229 189 150"];
  const count = Math.min(1900, Math.round(width * height / 820));
  const skyScale = Math.min(1.4, Math.sqrt(width * height / 670000));
  for (let i = 0; i < count; i += 1) {
    const x = random() * width;
    const y = random() * height;
    const clearance = clearOfBody(id, (x / view.ratio - view.x) / view.unit, (y / view.ratio - view.y) / view.unit, view.roll);
    if (clearance < .02) continue;
    const strength = random() ** 3 * Math.min(1, clearance * 5);
    const radius = Math.max(.3, skyScale * (.34 + strength * 1.02));
    const color = starColors[Math.floor(random() * starColors.length)];
    if (strength > .32) {
      twinkles.push({x, y, radius, color, strength, phase: random() * Math.PI * 2, rate: 2.8 + random() * 4});
      continue;
    }
    context.fillStyle = `rgb(${color} / ${.095 + strength * .65})`;
    context.beginPath();
    context.arc(x, y, radius, 0, Math.PI * 2);
    context.fill();
  }
  return (ctx, time) => {
    ctx.drawImage(canvas, 0, 0);
    for (const star of twinkles) {
      const {x, y, radius, color, strength, phase, rate} = star;
      const light = strength * (.59 + .31 * Math.sin(time * rate + phase));
      if (strength > .88) glow(ctx, x, y, radius * 5.2, color, light * .36);
      ctx.fillStyle = "rgb(" + color + " / " + light + ")";
      ctx.beginPath();
      ctx.arc(x, y, radius, 0, Math.PI * 2);
      ctx.fill();
    }
  };
}

function mountSpace(stage) {
  let canvas = stage.querySelector(".space-scene");
  let gpu, context;
  const origin = stage.parentElement;
  const viewer = document.querySelector("#space-viewer");
  const title = document.querySelector("#space-name");
  const angle = document.querySelector("#space-angle");
  const degrees = document.querySelector("#space-degrees");
  const sinPitch = () => Math.sin(angle.valueAsNumber * Math.PI / 180);
  let lost = false;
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
    if (gpu) {
      gpu.draw(time, view);
    } else {
      context.resetTransform();
      backdrop(context, time);
      context.save();
      const scale = view.unit * view.ratio * (scene.id === "black-hole" ? 1.86 : scene.id === "neutron-star" ? 3.45 : 1);
      context.setTransform(scale, 0, 0, scale, view.x * view.ratio, view.y * view.ratio);
      context.lineCap = "round";
      context.rotate(-view.roll);
      scene.paint(context, time, view);
      context.restore();
    }
    if (!stage.dataset.ready) stage.dataset.ready = "true";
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

  function fallback() {
    // A canvas which already owns a GL context cannot switch to 2D.
    if (!context) {
      const replacement = canvas.cloneNode(false);
      canvas.replaceWith(replacement);
      canvas = replacement;
      context = canvas.getContext("2d", {alpha: false});
    }
    scene.paint = factories[scene.id](scene.seed);
    stage.dataset.renderer = "canvas";
  }

  function prepare(id, seed = Math.floor(Math.random() * 4294967296)) {
    stop();
    gpu?.dispose();
    gpu = null;
    view = null;
    backdrop = null;
    time = 0;
    lastPreview = -Infinity;
    scene = {id, seed, ...compositions[id]};
    delete stage.dataset.ready;
    stage.dataset.scene = id;
    title.textContent = labels[id][root.lang === "en" ? 1 : 0];
    if (!context) {
      try {
        gpu = spaceGL(canvas, scene);
      } catch (error) {
        console.warn("Space renderer unavailable", error.message);
      }
    }
    if (gpu) stage.dataset.renderer = "webgl2";
    else fallback();
  }

  function update() {
    if (root.dataset.background !== "space") {
      stop();
      if (stage.dataset.ready) {
        // Keep the selected scene and its seed across background changes.
        // The ray table and full-size render targets can be rebuilt on demand.
        gpu?.dispose();
        gpu = view = backdrop = null;
        scene.paint = null;
        canvas.width = canvas.height = 1;
        delete stage.dataset.ready;
      }
      return;
    }
    if (document.hidden || lost) {
      stop();
      return;
    }
    const {width, height} = stage.getBoundingClientRect();
    if (width < 1 || height < 1) return;
    if (!scene) prepare(nextScene());
    else if (!gpu && !scene.paint) prepare(scene.id, scene.seed);

    const ratio = Math.min(window.devicePixelRatio || 1, 2.5,
      (gpu?.maxSize || 8192) / Math.max(width, height),
      Math.sqrt((gpu ? 8388608 : 4194304) / (width * height)));
    const pixelWidth = Math.round(width * ratio);
    const pixelHeight = Math.round(height * ratio);
    if (!view || view.ratio !== ratio || canvas.width !== pixelWidth || canvas.height !== pixelHeight) {
      canvas.width = pixelWidth;
      canvas.height = pixelHeight;
      const narrow = width < height * .92;
      const solar = scene.id === "solar-system";
      const roll = narrow ? (solar ? 1.14 : scene.id === "saturn" ? .57 : 0) : 0;
      const unit = solar ? (narrow ? Math.min(width * .465, height * .282) : Math.min(width * .30, height * .431))
        : Math.min(width * (narrow ? .582 : .45), height * .542);
      const active = document.body.dataset.session === "active";
      const x = width * (narrow || viewer.open ? .5 : active ? .529 : scene.x);
      const y = height * (viewer.open ? .482 : narrow ? .672 : active ? .517 : scene.y);
      view = {x, y, unit, ratio, roll, sinPitch: sinPitch()};
      if (!gpu) backdrop = sky(pixelWidth, pixelHeight, scene, view);
    }

    if (reduced.matches) stop();
    try {
      draw(true);
    } catch (error) {
      if (!gpu) throw error;
      console.warn("Space framebuffer unavailable", error.message);
      gpu.dispose();
      gpu = null;
      fallback();
      view = null;
      update();
      return;
    }
    if (!reduced.matches && !frame) frame = requestAnimationFrame(animate);
  }

  function cycle(step) {
    if (!viewer.open || lost) return;
    const names = Object.keys(compositions);
    prepare(names[(names.indexOf(scene.id) + step + names.length) % names.length]);
    update();
  }

  canvas.addEventListener("webglcontextlost", event => {
    event.preventDefault();
    lost = true;
    stop();
  });
  canvas.addEventListener("webglcontextrestored", () => {
    lost = false;
    gpu = null;
    update();
  });
  document.querySelector("#space-open").addEventListener("click", () => {
    viewer.showModal();
    viewer.prepend(stage);
    view = null;
    update();
    if (scene) title.textContent = labels[scene.id][root.lang === "en" ? 1 : 0];
  });
  viewer.addEventListener("close", () => {
    origin.prepend(stage);
    view = null;
    update();
  });
  viewer.addEventListener("keydown", event => {
    if (event.repeat || event.target === angle) return;
    if (event.key === "ArrowLeft") cycle(-1);
    if (event.key === "ArrowRight") cycle(1);
  });
  angle.addEventListener("input", () => {
    degrees.value = angle.value + "°";
    if (!view || !gpu || scene.id !== "black-hole" || lost) return;
    view.sinPitch = sinPitch();
    if (reduced.matches) draw(true);
  });
  document.querySelector("#space-prev").addEventListener("click", () => cycle(-1));
  document.querySelector("#space-next").addEventListener("click", () => cycle(1));
  document.querySelector("#space-close").addEventListener("click", () => viewer.close());
  new ResizeObserver(update).observe(stage);
  new MutationObserver(update).observe(root, {attributes: true, attributeFilter: ["data-background"]});
  new MutationObserver(() => {
    view = null;
    update();
  }).observe(document.body, {attributes: true, attributeFilter: ["data-session"]});
  reduced.addEventListener("change", update);
  document.addEventListener("visibilitychange", update);
  window.addEventListener("pagehide", stop);
  window.addEventListener("pageshow", update);
  update();
}

const stage = document.querySelector(".space-stage");
if (stage) mountSpace(stage);
