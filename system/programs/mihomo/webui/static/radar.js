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
  let accent = readAccent();

  function readAccent() {
    return getComputedStyle(root).getPropertyValue("--accent").trim() || "#fff500";
  }

  function measure() {
    const rect = stage.getBoundingClientRect();
    width = Math.max(0, rect.width);
    height = Math.max(0, rect.height);
    if (width < 1 || height < 1) return;
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(width * ratio);
    canvas.height = Math.ceil(height * ratio);
    if (reduced.matches) draw(performance.now());
  }

  function drawSweep(time, {beamX, beamY, radius}) {
    const angle = reduced.matches ? Math.PI : time * .55;
    const trail = .95;
    const slices = 42;
    const lead = .2;
    context.save();
    context.translate(beamX, beamY);
    context.rotate(angle);
    context.fillStyle = accent;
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
    context.strokeStyle = accent;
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
    const radar = window.MIHOMO_RADAR;
    if (radar) {
      drawSweep(time, radar);
      const {artwork, box, pixelRatio} = radar;
      context.drawImage(artwork, box.x, box.y, artwork.width / pixelRatio, artwork.height / pixelRatio);
    }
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
    if (running || stopped || root.dataset.background === "space") return;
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
    accent = readAccent();
    if (root.dataset.background === "space") stop();
    else if (reduced.matches) draw(performance.now());
    else start();
  }).observe(root, {attributes: true, attributeFilter: ["data-palette", "data-appearance", "data-background"]});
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
