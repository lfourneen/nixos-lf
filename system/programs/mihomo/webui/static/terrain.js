"use strict";

(() => {
  const canvas = document.querySelector(".terrain");
  const context = canvas?.getContext("2d", {alpha: true});
  if (!context) return;

  const stage = canvas.closest(".terrain-stage") || canvas;
  const root = document.documentElement;
  const random = (min, max) => min + (max - min) * Math.random();
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const corners = [[0, 0], [1, 0], [1, 1], [0, 1]];
  const values = new Float64Array(4);
  const crossings = new Float64Array(8);

  // A handful of signed gaussian ridges and three very slow waves. The field is
  // re-sampled and re-contoured every frame, so rings merge and split instead of
  // sliding a fixed bitmap around.
  const features = Array.from({length: 15}, (_, index) => ({
    x: random(.02, 1.02),
    y: random(.02, 1.02),
    sx: random(.07, .22),
    sy: random(.08, .24),
    amp: (index % 5 === 0 ? -1 : 1) * random(.4, 1.12),
    driftX: random(.014, .052),
    driftY: random(.012, .046),
    speed: random(.45, 1.35),
    phase: random(0, Math.PI * 2),
  }));

  let width = 0;
  let height = 0;
  let scale = 1;
  let columns = 0;
  let rows = 0;
  let stride = 1;
  let stepX = 1;
  let stepY = 1;
  let heights = null;
  let palette = readPalette();
  let scheduled = 0;
  let lastFrame = 0;
  let interval = 1000 / 24;
  let visible = true;
  let running = false;
  let stopped = false;
  let scrollOffset = window.scrollY || 0;

  function readPalette() {
    const style = getComputedStyle(root);
    return {
      major: style.getPropertyValue("--terrain-major").trim() || "rgba(55, 91, 71, .63)",
      minor: style.getPropertyValue("--terrain-minor").trim() || "rgba(52, 81, 67, .41)",
      fiducial: style.getPropertyValue("--terrain-fiducial").trim() || "rgba(55, 91, 71, .53)",
    };
  }

  function heightAt(x, y, time) {
    let value = .06 * Math.sin(6.2 * x + 4.4 * y + time * 1.15)
      + .05 * Math.cos(10.5 * y - 3.6 * x - time * .86)
      + .035 * Math.sin(4.8 * (x - y) + time * .61);
    for (let index = 0; index < features.length; index += 1) {
      const feature = features[index];
      const cx = feature.x + feature.driftX * Math.sin(time * feature.speed + feature.phase);
      const cy = feature.y + feature.driftY * Math.cos(time * feature.speed * .81 + feature.phase * 1.7);
      const dx = (x - cx) / feature.sx;
      const dy = (y - cy) / feature.sy;
      value += feature.amp * Math.exp(-.5 * (dx * dx + dy * dy));
    }
    return value;
  }

  function traceCell(x, y, level) {
    const top = y * stride + x;
    const a = heights[top];
    const b = heights[top + 1];
    const c = heights[top + stride + 1];
    const d = heights[top + stride];
    const low = Math.min(a, b, c, d);
    const high = Math.max(a, b, c, d);
    if (level <= low || level > high) return;
    values[0] = a;
    values[1] = b;
    values[2] = c;
    values[3] = d;
    let count = 0;
    for (let edge = 0; edge < 4; edge += 1) {
      const next = (edge + 1) % 4;
      const from = values[edge];
      const to = values[next];
      if ((from >= level) === (to >= level)) continue;
      const fraction = (level - from) / (to - from);
      const [startX, startY] = corners[edge];
      const [endX, endY] = corners[next];
      crossings[count * 2] = (x + startX + (endX - startX) * fraction) * stepX;
      crossings[count * 2 + 1] = (y + startY + (endY - startY) * fraction) * stepY;
      count += 1;
    }
    if (count === 4 && ((a + b + c + d) / 4 >= level) !== (a >= level)) {
      context.moveTo(crossings[6], crossings[7]);
      context.lineTo(crossings[0], crossings[1]);
      context.moveTo(crossings[2], crossings[3]);
      context.lineTo(crossings[4], crossings[5]);
      return;
    }
    for (let index = 0; index < count * 2; index += 4) {
      context.moveTo(crossings[index], crossings[index + 1]);
      context.lineTo(crossings[index + 2], crossings[index + 3]);
    }
  }

  function fiducial(x, y, label) {
    context.moveTo(x - 5, y);
    context.lineTo(x + 5, y);
    context.moveTo(x, y - 5);
    context.lineTo(x, y + 5);
    context.fillText(label, x + 8, y - 6);
  }

  function draw(now) {
    if (!heights || width < 1 || height < 1) return;
    const started = performance.now();
    const time = reduced.matches ? 1.8 : now * .00042;
    // A slow field shift tied to scroll gives the fixed backdrop a parallax
    // response without moving the canvas itself.
    const shift = reduced.matches ? 0 : scrollOffset * .00015;
    const shiftX = reduced.matches ? 0 : scrollOffset * .00004;
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.setTransform(scale, 0, 0, scale, 0, 0);
    context.lineCap = "round";
    context.lineJoin = "round";

    for (let y = 0; y <= rows; y += 1) {
      const row = y / rows;
      for (let x = 0; x <= columns; x += 1) {
        heights[y * stride + x] = heightAt(x / columns + shiftX, row + shift, time);
      }
    }

    const levels = width < 640 ? 11 : 18;
    for (let index = 0; index < levels; index += 1) {
      const level = -.64 + index * (1.34 / (levels - 1));
      const major = index % 4 === 0;
      context.strokeStyle = major ? palette.major : palette.minor;
      context.beginPath();
      for (let y = 0; y < rows; y += 1) {
        for (let x = 0; x < columns; x += 1) {
          traceCell(x, y, level);
        }
      }
      if (major) {
        context.save();
        context.globalAlpha = .22;
        context.lineWidth = 3.8;
        context.stroke();
        context.restore();
      }
      context.lineWidth = major ? 1.5 : .9;
      context.stroke();
    }

    context.strokeStyle = palette.fiducial;
    context.fillStyle = palette.fiducial;
    context.lineWidth = 1;
    context.font = "9px ui-monospace, SFMono-Regular, monospace";
    context.beginPath();
    for (const [x, y, label] of [[.18, .3, "A-04"], [.54, .57, "B-17"], [.82, .79, "C-09"]]) {
      fiducial(((x + shiftX) % 1) * width, ((y + shift) % 1) * height, label);
    }
    context.stroke();

    const cost = performance.now() - started;
    interval = Math.min(1000 / 12, Math.max(1000 / 24, cost * 2.4));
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

  function measure() {
    const rect = stage.getBoundingClientRect();
    width = Math.max(0, rect.width);
    height = Math.max(0, rect.height);
    if (width < 1 || height < 1) return;
    scale = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(width * scale);
    canvas.height = Math.ceil(height * scale);
    const cell = width < 640 ? 12 : width > 1200 ? 12 : 10;
    columns = Math.max(8, Math.ceil(width / cell));
    rows = Math.max(8, Math.ceil(height / cell));
    stride = columns + 1;
    stepX = width / columns;
    stepY = height / rows;
    heights = new Float32Array(stride * (rows + 1));
    if (reduced.matches) draw(performance.now());
  }

  const observer = new ResizeObserver(() => {
    measure();
    if (!reduced.matches) start();
  });
  observer.observe(canvas);

  if ("IntersectionObserver" in window) {
    new IntersectionObserver((entries) => {
      visible = entries.some((entry) => entry.isIntersecting);
    }, {rootMargin: "120px"}).observe(stage);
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

  window.addEventListener("scroll", () => {
    scrollOffset = window.scrollY || 0;
  }, {passive: true});

  window.addEventListener("pagehide", () => {
    stopped = true;
    stop();
  }, {once: true});

  measure();
  if (!reduced.matches) start();
})();
