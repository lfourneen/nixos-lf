"use strict";

(() => {
  const TAU = Math.PI * 2;
  const canvas = document.querySelector(".radar");
  if (!canvas) return;
  const context = canvas.getContext("2d", {alpha: true});
  if (!context) return;
  const stage = canvas.closest(".vessel-stage") || canvas;
  const root = document.documentElement;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  let width = 0;
  let height = 0;
  let ratio = 1;
  let visible = true;
  let running = false;
  let stopped = false;
  let scheduled = 0;
  let lastFrame = 0;
  let interval = 1000 / 24;
  let palette = readPalette();
  let stationScale = 1;
  let stationX = 0;
  let stationBase = 0;
  let dishY = 0;
  let radius = 0;

  function readPalette() {
    const style = getComputedStyle(root);
    const read = (name, fallback) => style.getPropertyValue(name).trim() || fallback;
    return {
      line: read("--sketch-line", "#33423c"),
      soft: read("--sketch-soft", "#4b5b54"),
      base: read("--base", "#e8e8e2"),
      accent: read("--accent", "#fff500"),
    };
  }

  function measure() {
    const rect = stage.getBoundingClientRect();
    width = Math.max(0, rect.width);
    height = Math.max(0, rect.height);
    if (width < 1 || height < 1) return;
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(width * ratio);
    canvas.height = Math.ceil(height * ratio);
    const radar = window.MIHOMO_RADAR;
    stationScale = radar ? radar.scale : Math.min(1, Math.max(.85, height / 1200)) * .5;
    stationX = radar ? radar.x : width * .56;
    stationBase = radar ? radar.base : height - 20;
    dishY = stationBase - 98 * stationScale;
    radius = radar ? radar.radius : Math.max(240, Math.min(680, Math.min(width, height) * .56));
    if (reduced.matches) draw(performance.now());
  }

  function drawStation(scale) {
    const paper = palette.base;
    const line = palette.line;
    context.save();
    context.translate(stationX, stationBase);
    context.scale(scale, scale);
    context.lineCap = "round";
    context.lineJoin = "round";
    context.lineWidth = .95;
    context.strokeStyle = line;

    // Ground plinth, control hut and equipment box.
    context.globalAlpha = .72;
    context.fillStyle = paper;
    context.beginPath();
    context.moveTo(-31, 0);
    context.lineTo(-25, -11);
    context.lineTo(25, -11);
    context.lineTo(31, 0);
    context.closePath();
    context.fill();
    context.stroke();
    context.globalAlpha = .32;
    context.beginPath();
    context.moveTo(-14, -9);
    context.lineTo(-14, -1);
    context.moveTo(0, -9);
    context.lineTo(0, -1);
    context.moveTo(14, -9);
    context.lineTo(14, -1);
    context.stroke();

    context.globalAlpha = .8;
    context.beginPath();
    context.rect(-76, -28, 25, 16);
    context.fill();
    context.stroke();
    context.globalAlpha = .3;
    for (let index = 0; index < 3; index += 1) {
      context.beginPath();
      context.moveTo(-71 + index * 7, -25);
      context.lineTo(-71 + index * 7, -14);
      context.stroke();
    }
    context.beginPath();
    context.moveTo(-76, -20);
    context.lineTo(-51, -20);
    context.stroke();
    context.globalAlpha = .36;
    context.beginPath();
    context.moveTo(-51, -22);
    context.lineTo(-31, -14);
    context.stroke();
    context.beginPath();
    context.rect(42, -24, 18, 12);
    context.fill();
    context.stroke();

    // A solid, braced pedestal rises directly from the plinth to the mount.
    context.globalAlpha = .78;
    context.fillStyle = paper;
    context.beginPath();
    context.moveTo(-18, -11);
    context.lineTo(-13, -58);
    context.lineTo(13, -58);
    context.lineTo(18, -11);
    context.closePath();
    context.fill();
    context.stroke();
    context.globalAlpha = .32;
    context.beginPath();
    context.moveTo(-7, -12);
    context.lineTo(-5, -57);
    context.moveTo(7, -12);
    context.lineTo(5, -57);
    context.stroke();
    for (let index = 0; index < 4; index += 1) {
      const y = -21 - index * 10;
      context.beginPath();
      context.moveTo(-16 + index * 1.2, y);
      context.lineTo(16 - index * 1.2, y - 10);
      context.moveTo(16 - index * 1.2, y);
      context.lineTo(-16 + index * 1.2, y - 10);
      context.stroke();
    }

    // Yoke, bearing and neck connect the pedestal directly to the dish.
    context.globalAlpha = .66;
    context.beginPath();
    context.moveTo(-13, -56);
    context.lineTo(-4, -76);
    context.lineTo(4, -76);
    context.lineTo(13, -56);
    context.stroke();
    context.beginPath();
    context.arc(0, -78, 7, 0, TAU);
    context.stroke();
    context.beginPath();
    context.arc(0, -78, 3, 0, TAU);
    context.stroke();
    context.globalAlpha = .6;
    context.beginPath();
    context.moveTo(-5, -77);
    context.lineTo(-8, -88);
    context.lineTo(8, -88);
    context.lineTo(5, -77);
    context.stroke();

    // Parabolic reflector and its feed; everything connects to the mount.
    context.save();
    context.translate(0, -98);
    context.rotate(-.32);
    context.globalAlpha = .88;
    context.fillStyle = paper;
    context.beginPath();
    context.ellipse(0, 0, 48, 17, 0, 0, TAU);
    context.fill();
    context.stroke();
    context.globalAlpha = .34;
    context.beginPath();
    context.ellipse(0, 6, 48, 15, 0, 0, TAU);
    context.stroke();
    context.globalAlpha = .28;
    for (let index = 0; index < 9; index += 1) {
      const angle = index / 9 * TAU;
      const x = Math.cos(angle) * 43;
      const y = Math.sin(angle) * 14;
      context.beginPath();
      context.moveTo(x, y);
      context.lineTo(x * .8, y * .6 + 6);
      context.stroke();
    }
    context.globalAlpha = .4;
    context.beginPath();
    context.ellipse(0, 0, 36, 11, 0, .15, Math.PI - .15);
    context.stroke();
    context.restore();

    // Feed horn on a tripod, all legs meeting the reflector rim.
    context.globalAlpha = .65;
    context.beginPath();
    context.moveTo(-31, -103);
    context.lineTo(8, -130);
    context.moveTo(31, -105);
    context.lineTo(8, -130);
    context.moveTo(0, -84);
    context.lineTo(8, -130);
    context.stroke();
    context.globalAlpha = .82;
    context.beginPath();
    context.arc(8, -132, 3.2, 0, TAU);
    context.fill();
    context.stroke();
    context.beginPath();
    context.moveTo(8, -132);
    context.lineTo(8, -140);
    context.stroke();

    context.globalAlpha = .46;
    context.fillStyle = line;
    context.font = '8px "IBM Plex Mono", ui-monospace, monospace';
    context.textAlign = "left";
    context.textBaseline = "top";
    context.fillText("RADAR / R-07", -76, -52);
    context.fillText("S-BAND", 42, -52);
    context.restore();
  }

  function drawSweep(time) {
    const angle = reduced.matches ? Math.PI : time * .55;
    const trail = .95;
    const slices = 42;
    const lead = .2;
    context.save();
    context.translate(stationX, dishY);
    context.rotate(angle);
    context.fillStyle = palette.accent;
    for (let index = 0; index < slices; index += 1) {
      const from = -trail * (index + 1) / slices;
      const to = -trail * index / slices;
      context.beginPath();
      context.moveTo(0, 0);
      context.arc(0, 0, radius, from, to);
      context.closePath();
      context.globalAlpha = lead * Math.pow(1 - index / slices, 1.35);
      context.fill();
    }
    context.globalAlpha = .28;
    context.strokeStyle = palette.accent;
    context.lineWidth = 1;
    context.beginPath();
    context.moveTo(0, 0);
    context.lineTo(radius, 0);
    context.stroke();
    context.restore();
  }

  function draw(now) {
    if (width < 1 || height < 1) return;
    const started = performance.now();
    const time = reduced.matches ? 1.2 : now * .001;
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.clearRect(0, 0, width, height);
    drawSweep(time);
    drawStation(stationScale);
    const cost = performance.now() - started;
    interval = Math.min(1000 / 15, Math.max(1000 / 30, cost * 3));
  }

  function frame(now) {
    if (stopped) {
      running = false;
      return;
    }
    scheduled = requestAnimationFrame(frame);
    if (!visible || document.hidden || reduced.matches) return;
    if (now - lastFrame < interval) return;
    lastFrame = now;
    draw(now);
  }

  function start() {
    if (running || stopped) return;
    running = true;
    lastFrame = 0;
    scheduled = requestAnimationFrame(frame);
  }

  function stop() {
    running = false;
    cancelAnimationFrame(scheduled);
    scheduled = 0;
  }

  new ResizeObserver(() => {
    measure();
    if (!reduced.matches) start();
  }).observe(canvas);
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((entries) => {
      visible = entries.some((entry) => entry.isIntersecting);
    }, {rootMargin: "80px"}).observe(stage);
  }
  new MutationObserver(() => {
    palette = readPalette();
    if (reduced.matches) draw(performance.now());
  }).observe(root, {attributes: true, attributeFilter: ["data-palette", "data-appearance"]});
  reduced.addEventListener("change", () => {
    if (reduced.matches) {
      stop();
      draw(performance.now());
    } else {
      start();
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && !reduced.matches) start();
  });
  window.addEventListener("pagehide", () => {
    stopped = true;
    stop();
  }, {once: true});

  measure();
  if (!reduced.matches) start();
})();
