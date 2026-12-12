"use strict";

(() => {
  const TAU = Math.PI * 2;
  const root = document.documentElement;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const pageCanvas = document.querySelector(".vessel");

  const heroCanvas = document.querySelector(".hero-vessel");

  function mulberry32(seed) {
    let state = seed >>> 0;
    return () => {
      state = (state + 0x6D2B79F5) >>> 0;
      let value = state;
      value = Math.imul(value ^ (value >>> 15), value | 1);
      value ^= value + Math.imul(value ^ (value >>> 7), value | 61);
      return ((value ^ (value >>> 14)) >>> 0) / 4294967296;
    };
  }

  function readPalette() {
    const style = getComputedStyle(root);
    const read = (variable, fallback) => style.getPropertyValue(variable).trim() || fallback;
    return {
      line: read("--orbit-line", "#375b47a6"),
      soft: read("--orbit-line-soft", "#34514355"),
      accent: read("--accent", "#fff500"),
      hull: read("--hero-ink", "#f5f5f0"),
      tick: read("--hero-muted", "#c8c8c1"),
    };
  }

  // The vessel is defined once from industrial primitives, then sampled as a
  // point cloud. A fixed seed keeps the same silhouette on every load.
  function buildVessel(kind = "proxy") {
    const seeds = {
      direct: 0x53434f55,
      proxy: 0x4f524249,
      blocked: 0x42554c57,
    };
    const random = mulberry32(seeds[kind] || seeds.proxy);
    const points = [];
    const lines = [];
    // Wire the same hull sections sampled by the particles. Drawing the
    // rails in one pass keeps their weight consistent as the ship turns.
    function edges(x0, x1, cy, cz, w0, w1, h0, h1) {
      const corners = [[1, 1], [1, -1], [-1, -1], [-1, 1]];
      for (let i = 0; i < 4; i++) {
        const [a, b] = corners[i], [c, d] = corners[(i + 1) % 4];
        const near = [x0, cy + a*h0, cz + b*w0];
        const far = [x1, cy + a*h1, cz + b*w1];
        lines.push([...near, ...far], [...near, x0, cy + c*h0, cz + d*w0], [...far, x1, cy + c*h1, cz + d*w1]);
      }
    }
    const grain = .0055;
    const jitter = () => (random() * 2 - 1) * grain;

    function add(x, y, z, kind = 0) {
      points.push({x: x + jitter(), y: y + jitter(), z: z + jitter(), kind});
    }

    function pick(weights) {
      let total = 0;
      for (const weight of weights) total += weight;
      let value = random() * total;
      for (let index = 0; index < weights.length; index += 1) {
        value -= weights[index];
        if (value <= 0) return index;
      }
      return weights.length - 1;
    }

    function box(cx, cy, cz, hx, hy, hz, count, kind = 0) {
      if (hx > .15) edges(cx - hx, cx + hx, cy, cz, hz, hz, hy, hy);
      const weights = [hy * hz, hy * hz, hx * hz, hx * hz, hx * hy, hx * hy];
      for (let index = 0; index < count; index += 1) {
        const face = pick(weights);
        const u = random() * 2 - 1;
        const v = random() * 2 - 1;
        if (face === 0) add(cx - hx, cy + u * hy, cz + v * hz, kind);
        else if (face === 1) add(cx + hx, cy + u * hy, cz + v * hz, kind);
        else if (face === 2) add(cx + u * hx, cy - hy, cz + v * hz, kind);
        else if (face === 3) add(cx + u * hx, cy + hy, cz + v * hz, kind);
        else if (face === 4) add(cx + u * hx, cy + v * hy, cz - hz, kind);
        else add(cx + u * hx, cy + v * hy, cz + hz, kind);
      }
    }

    function taperX(x0, x1, hw0, hw1, hh0, hh1, count, cy = 0, cz = 0, kind = 0) {
      edges(x0, x1, cy, cz, hw0, hw1, hh0, hh1);
      for (let index = 0; index < count; index += 1) {
        const t = random();
        const x = x0 + (x1 - x0) * t;
        const hw = hw0 + (hw1 - hw0) * t;
        const hh = hh0 + (hh1 - hh0) * t;
        const face = pick([hw, hw, hh, hh]);
        const u = random() * 2 - 1;
        if (face === 0) add(x, cy - hh, cz + u * hw, kind);
        else if (face === 1) add(x, cy + hh, cz + u * hw, kind);
        else if (face === 2) add(x, cy + u * hh, cz - hw, kind);
        else add(x, cy + u * hh, cz + hw, kind);
      }
    }

    function cylinderX(cx, cy, cz, radius, halfLength, count, kind = 0) {
      for (let index = 0; index < count; index += 1) {
        const angle = random() * TAU;
        add(cx + (random() * 2 - 1) * halfLength,
          cy + Math.cos(angle) * radius,
          cz + Math.sin(angle) * radius, kind);
      }
    }

    function torusX(cx, cy, cz, major, minor, count, kind = 0) {
      for (let index = 0; index < count; index += 1) {
        const angle = random() * TAU;
        const tube = random() * TAU;
        const radius = major + Math.cos(tube) * minor;
        add(cx + Math.sin(tube) * minor,
          cy + Math.cos(angle) * radius,
          cz + Math.sin(angle) * radius, kind);
      }
      for (let index = 0; index < 96; index += 1) {
        const a = index / 96 * TAU;
        const b = (index + 1) / 96 * TAU;
        lines.push([
          cx, cy + Math.cos(a) * major, cz + Math.sin(a) * major,
          cx, cy + Math.cos(b) * major, cz + Math.sin(b) * major,
        ]);
      }
    }

    function spar(x0, y0, z0, x1, y1, z1, count, kind = 0) {
      for (let index = 0; index < count; index += 1) {
        const t = random();
        add(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, z0 + (z1 - z0) * t, kind);
      }
      lines.push([x0, y0, z0, x1, y1, z1]);
    }

    function frame(x0, x1, cy, cz, hw, hh, count) {
      for (let step = 0; step <= count; step += 1) {
        const x = x0 + (x1 - x0) * step / count;
        for (let side = 0; side < 4; side += 1) {
          const u = (step % 2 === 0 ? 1 : -1);
          if (side < 2) add(x, cy + (side ? hh : -hh), cz + u * hw);
          else add(x, cy + u * hh, cz + (side === 2 ? -hw : hw));
        }
      }
    }

    function triangle(a, b, c, count, kind = 0) {
      for (let index = 0; index < count; index += 1) {
        let u = random();
        let v = random();
        if (u + v > 1) {
          u = 1 - u;
          v = 1 - v;
        }
        add(
          a[0] + (b[0] - a[0]) * u + (c[0] - a[0]) * v,
          a[1] + (b[1] - a[1]) * u + (c[1] - a[1]) * v,
          a[2] + (b[2] - a[2]) * u + (c[2] - a[2]) * v,
          kind,
        );
      }
      lines.push([a[0], a[1], a[2], b[0], b[1], b[2]]);
      lines.push([b[0], b[1], b[2], c[0], c[1], c[2]]);
      lines.push([c[0], c[1], c[2], a[0], a[1], a[2]]);
    }

    if (kind === "direct") {
      // Arrowhead scout: slim fuselage, swept wings and twin nacelles.
      taperX(-1.45, 2.55, .18, .025, .14, .022, 620);
      box(.15, 0, 0, .30, .15, .20, 220);
      taperX(1.05, 2.55, .22, .025, .15, .022, 300);
      taperX(1.55, 2.05, .15, .045, .095, .035, 120, .10, 0);
      box(1.62, .19, 0, .24, .10, .16, 140);
      for (let slot = 0; slot < 2; slot += 1) {
        const z = -.10 + slot * .20;
        for (let index = 0; index < 7; index += 1) {
          add(1.63 + index * .014, .16 + index * .005, z, 1);
        }
      }
      for (const side of [-1, 1]) {
        cylinderX(-1.30, -.02, side * .52, .13, .48, 240);
        box(-1.82, -.02, side * .52, .16, .13, .16, 120);
        for (let index = 0; index < 24; index += 1) {
          const angle = index / 24 * TAU;
          lines.push([-1.99, -.02 + Math.cos(angle) * .12, side * .52 + Math.sin(angle) * .12,
            -1.99, -.02 + Math.cos(angle + .3) * .12, side * .52 + Math.sin(angle + .3) * .12]);
        }
        spar(-.55, -.02, side * .18, -1.2, -.02, side * .45, 36);
        add(-2.02, -.02, side * .52, 1);
        add(-1.72, -.02, side * .52, 1);
      }
      for (const side of [-1, 1]) {
        triangle([.42, -.02, side * .22], [-1.15, .32, side * 1.30], [-1.48, -.02, side * .26], 420);
        triangle([.92, .04, side * .14], [.22, .15, side * .58], [.16, .04, side * .18], 120);
        add(-1.18, .34, side * 1.31, 1);
        add(-1.48, 0, side * .28, 1);
        spar(-.2, .04, side * .55, -.75, .18, side * .92, 25);
      }
      for (const side of [-1, 1]) {
        triangle([-1.25, .08, side * .18], [-1.95, .88, side * .22], [-1.78, .08, side * .26], 180);
      }
      triangle([-1.20, .10, 0], [-2.0, .98, .02], [-1.72, .10, .04], 220);
      spar(-1.4, .10, 0, 1.3, .13, 0, 90);
      spar(2.55, .02, 0, 3.15, .10, 0, 55);
      box(2.95, .12, 0, .09, .05, .05, 30);
      add(3.17, .10, 0, 1);
      frame(0, 1.2, 0, 0, .22, .18, 4);
      return {points, lines, scale: 1.04};
    }

    if (kind === "blocked") {
      // Bulwark: broad armor, forward mandibles, turrets and a shield ring.
      taperX(-1.6, 1.9, .58, .30, .34, .22, 900);
      box(-1.82, 0, 0, .45, .32, .46, 480);
      box(-2.02, 0, 0, .16, .22, .28, 160);
      taperX(1.55, 2.55, .36, .08, .28, .08, 300);
      for (const side of [-1, 1]) {
        box(-.05, -.04, side * .88, .70, .22, .26, 420);
        box(1.10, -.02, side * .76, .40, .18, .20, 260);
        for (let rib = 0; rib < 5; rib += 1) {
          const x = -.55 + rib * .32;
          lines.push([x, .18, side * .64, x, .18, side * 1.08]);
        }
        taperX(1.25, 2.75, .24, .055, .20, .055, 330, -.02, side * .58);
        box(2.44, -.02, side * .58, .12, .10, .15, 80);
        add(2.58, .02, side * .60, 1);
        box(-1.0, .28, side * 1.02, .52, .025, .24, 220);
        spar(-1.0, .28, side * .75, -1.0, .28, side * .92, 20);
      }
      box(-.35, .48, 0, .46, .26, .36, 320);
      box(-.35, .76, 0, .25, .12, .22, 100);
      for (const [x, z] of [[.12, .32], [.12, -.32], [-1.0, .3], [-1.0, -.3]]) {
        box(x, .62, z, .14, .08, .14, 90);
        spar(x, .70, z, x + .38, .72, z, 32);
        add(x + .42, .73, z, 1);
      }
      torusX(-.45, 0, 0, .82, .05, 520);
      for (const angle of [Math.PI / 2, Math.PI / 2 + TAU / 3, Math.PI / 2 + TAU * 2 / 3]) {
        spar(-.45, Math.cos(angle) * .18, Math.sin(angle) * .18,
          -.45, Math.cos(angle) * .78, Math.sin(angle) * .78, 42);
      }
      for (const angle of [0, TAU / 3, TAU * 2 / 3]) {
        add(-.45, Math.cos(angle) * .82, Math.sin(angle) * .82, 1);
      }
      for (const [y, z] of [[.18, .18], [.18, -.18], [-.18, .18], [-.18, -.18], [.24, 0], [-.24, 0]]) {
        cylinderX(-2.28, y, z, .09, .16, 70);
        add(-2.40, y, z, 1);
        for (let index = 0; index < 18; index += 1) {
          const angle = index / 18 * TAU;
          lines.push([-2.41, y + Math.cos(angle) * .07, z + Math.sin(angle) * .07,
            -2.41, y + Math.cos(angle + .35) * .07, z + Math.sin(angle + .35) * .07]);
        }
      }
      spar(-.85, .60, 0, -.85, 1.15, .10, 60);
      spar(-.72, .60, 0, -.5, .60, 0, 20);
      add(-.85, 1.18, .10, 1);
      frame(1.55, 2.5, 0, 0, .30, .22, 4);
      return {points, lines, scale: .93};
    }

    // Proxy freighter: the original long industrial hull with cargo pods.
    cylinderX(-.15, 0, 0, .18, 1.55, 520);
    box(.35, 0, 0, .46, .24, .30, 420);
    taperX(1.28, 2.55, .43, .05, .31, .055, 780);
    taperX(.78, 1.28, .44, .43, .28, .31, 180);
    box(-1.28, 0, 0, .48, .26, .29, 450);
    box(1.24, .37, .04, .37, .145, .235, 230);
    taperX(1.55, 1.94, .23, .07, .09, .035, 100, .40, .04);
    for (let slot = 0; slot < 2; slot += 1) {
      const z = -.12 + slot * .24;
      for (let index = 0; index < 7; index += 1) {
        add(1.60 + index * .012, .36 + index * .006, z, 1);
      }
    }
    box(.24, -.18, .54, .38, .18, .16, 260);
    box(.24, -.18, -.54, .38, .18, .16, 260);
    box(-.88, -.35, 0, .44, .22, .29, 330);
    box(-1.06, .32, .73, .60, .022, .41, 260);
    box(-1.06, .32, -.73, .60, .022, .41, 260);
    for (const side of [-1, 1]) {
      spar(-.88, .28, side * .30, -1.06, .32, side * .42, 32);
      spar(-1.04, .30, side * 1.06, -1.66, .32, side * 1.10, 34);
      spar(-.42, .30, side * 1.06, -.38, .32, side * .44, 34);
      for (let rib = 0; rib < 4; rib += 1) {
        const x = -.62 - rib * .24;
        lines.push([x, .315, side * .46, x, .315, side * 1.10]);
      }
    }
    box(-1.95, 0, 0, .40, .29, .33, 430);
    box(-2.14, 0, 0, .18, .22, .25, 150);
    for (const [y, z] of [[.16, .16], [.16, -.16], [-.16, .16], [-.16, -.16]]) {
      cylinderX(-2.35, y, z, .095, .16, 90);
      for (let index = 0; index < 4; index += 1) {
        add(-2.49, y + (random() * 2 - 1) * .04, z + (random() * 2 - 1) * .04, 1);
      }
      for (let index = 0; index < 22; index += 1) {
        const angle = index / 22 * TAU;
        lines.push([-2.50, y + Math.cos(angle) * .075, z + Math.sin(angle) * .075,
          -2.50, y + Math.cos(angle + .28) * .075, z + Math.sin(angle + .28) * .075]);
      }
    }
    torusX(-1.02, 0, 0, .61, .055, 720);
    for (const angle of [Math.PI / 2, Math.PI / 2 + TAU / 3, Math.PI / 2 + TAU * 2 / 3]) {
      spar(-1.02, Math.cos(angle) * .17, Math.sin(angle) * .17,
        -1.02, Math.cos(angle) * .58, Math.sin(angle) * .58, 46);
    }
    for (const side of [-1, 1]) {
      spar(-1.72, .26, side * .16, .58, .26, side * .16, 90);
      for (let index = 0; index < 6; index += 1) {
        const x = -1.55 + index * .36;
        lines.push([x, .26, side * .16, x + .36, .26, side * .16]);
        lines.push([x, .26, side * .16, x + .18, .26, side * -.16]);
      }
    }
    spar(-1.58, .25, -.16, -1.60, .98, -.18, 70);
    spar(-1.60, .98, -.18, -1.30, .98, -.18, 24);
    spar(2.55, .02, 0, 3.05, .10, 0, 55);
    box(2.86, .12, 0, .10, .055, .055, 40);
    for (const side of [-1, 1]) {
      add(-1.68, .33, side * 1.11, 1);
      add(-1.50, .34, side * .42, 1);
    }
    add(-1.60, 1.01, -.18, 1);
    add(-1.02, 0, .63, 1);
    add(-1.02, 0, -.63, 1);
    add(-1.02, .63, 0, 1);
    frame(.78, 1.28, 0, 0, .44, .30, 4);
    frame(-1.76, -.80, 0, 0, .25, .27, 5);
    return {points, lines, scale: 1};
  }

  const vessels = {
    direct: buildVessel("direct"),
    proxy: buildVessel("proxy"),
    blocked: buildVessel("blocked"),
  };
  let vesselMode = document.body.dataset.mode || "proxy";
  let vessel = vessels[vesselMode] || vessels.proxy;

  function mountPage(canvas) {
    if (!canvas) return;
    const context = canvas.getContext("2d", {alpha: true});
    if (!context) return;
    const stage = canvas.closest(".vessel-stage") || canvas;
    let width = 0;
    let height = 0;
    let ratio = 1;
    let visible = true;
    let scheduled = 0;
    let lastFrame = 0;
    let interval = 1000 / 20;
    let running = false;
    let stopped = false;
    let scrollOffset = window.scrollY || 0;
    let palette = readPalette();

    function measure() {
      if (root.dataset.background === "space") {
        width = height = 0;
        canvas.width = canvas.height = 1;
        stop();
        return;
      }
      const rect = stage.getBoundingClientRect();
      width = Math.max(0, rect.width);
      height = Math.max(0, rect.height);
      if (width < 1 || height < 1) return;
      ratio = Math.min(window.devicePixelRatio || 1, 2);
      canvas.width = Math.ceil(width * ratio);
      canvas.height = Math.ceil(height * ratio);
      if (reduced.matches) draw(performance.now());
    }

    function draw(now) {
      if (width < 1 || height < 1) return;
      const started = performance.now();
      const time = reduced.matches ? 2.4 : now * .001;
      const line = palette.line;
      const soft = palette.soft;
      const accent = palette.accent;
      const cx = width * .43;
      const cy = height * .36 - (reduced.matches ? 0 : scrollOffset * .028);
      const unit = Math.min(width, height);
      const base = unit * .52;
      const spin = reduced.matches ? .18 : time * .022;

      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      context.globalAlpha = 1;

      const radar = window.MIHOMO_RADAR;
      if (radar) {
        context.save();
        context.globalAlpha = .55;
        context.strokeStyle = accent;
        context.lineWidth = 1.3;
        context.setLineDash([4, 10]);
        context.beginPath();
        context.arc(radar.beamX, radar.beamY, radar.radius, 0, TAU);
        context.stroke();
        context.restore();
      }

      // Broken orbital arcs, drawn as drafting construction circles.
      context.strokeStyle = line;
      context.lineWidth = 1;
      context.globalAlpha = .5;
      const arcs = [
        [spin + .05, 1.52],
        [spin + 1.95, 1.20],
        [spin + 3.60, 1.35],
      ];
      for (const [start, span] of arcs) {
        context.beginPath();
        context.arc(cx, cy, base, start, start + span);
        context.stroke();
      }
      context.globalAlpha = .24;
      context.strokeStyle = soft;
      context.beginPath();
      context.arc(cx, cy, base + unit * .085, spin + 2.5, spin + 5.2);
      context.stroke();

      // Heavy clamps at opposite sides of the ring.
      context.strokeStyle = line;
      context.globalAlpha = .36;
      context.lineWidth = 5;
      for (const [start, span] of [[spin + .62, .25], [spin + 3.78, .21]]) {
        context.beginPath();
        context.arc(cx, cy, base + 3, start, start + span);
        context.stroke();
      }
      context.lineWidth = 1;

      // Fine radial ticks. Long ticks every fifth mark and one accent datum.
      const tickOuter = base + unit * .038;
      for (let index = 0; index < 112; index += 1) {
        const angle = spin * .75 + index / 112 * TAU;
        const long = index % 5 === 0;
        const inner = base + (long ? 9 : 15);
        const outer = tickOuter + (long ? 7 : 0);
        context.globalAlpha = long ? .4 : .23;
        context.strokeStyle = soft;
        context.beginPath();
        context.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
        context.lineTo(cx + Math.cos(angle) * outer, cy + Math.sin(angle) * outer);
        context.stroke();
      }
      context.globalAlpha = .55;
      context.strokeStyle = accent;
      const datum = spin * .75 + 2.36;
      context.beginPath();
      context.moveTo(cx + Math.cos(datum) * (base + 8), cy + Math.sin(datum) * (base + 8));
      context.lineTo(cx + Math.cos(datum) * (base + unit * .062), cy + Math.sin(datum) * (base + unit * .062));
      context.stroke();

      // Sparse orbital dust.
      for (let index = 0; index < 46; index += 1) {
        const angle = spin * 1.7 + index * 2.399;
        const radius = base * (1.03 + (index % 7) * .045);
        const x = cx + Math.cos(angle) * radius;
        const y = cy + Math.sin(angle) * radius;
        context.globalAlpha = .10 + (index % 5) * .028;
        context.fillStyle = line;
        context.fillRect(x, y, index % 9 === 0 ? 2 : 1, 1);
      }
      context.globalAlpha = 1;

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

    function resize() {
      measure();
      if (!reduced.matches) start();
    }
    new ResizeObserver(resize).observe(canvas);
    new MutationObserver(resize).observe(root, {attributes: true, attributeFilter: ["data-background"]});
    if ("IntersectionObserver" in window) {
      new IntersectionObserver((entries) => {
        visible = entries.some((entry) => entry.isIntersecting);
      }, {rootMargin: "140px"}).observe(stage);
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
  }

  function mountHero(canvas) {
    if (!canvas) return;
    const context = canvas.getContext("2d", {alpha: true});
    if (!context) return;
    const stage = canvas.parentElement;
    const viewer = document.querySelector("#space-viewer");
    let width = 0;
    let height = 0;
    let ratio = 1;
    let visible = true;
    let scheduled = 0;
    let lastFrame = 0;
    let interval = 1000 / 24;
    let running = false;
    let stopped = false;
    let palette = readPalette();
    let appear = 1;
    const phase = .28 + Math.random() * .6;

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

    function draw(now) {
      if (width < 1 || height < 1) return;
      const started = performance.now();
      const time = reduced.matches ? .6 : now * .001;
      appear = Math.min(1, appear + (reduced.matches ? 1 : .08));
      const fade = appear;
      const space = root.dataset.background === "space";
      const hull = space ? "#bce8ff" : palette.hull;
      const accent = palette.accent;
      const tick = space ? "#9edaff" : palette.tick;
      const yaw = reduced.matches ? .58 : phase + time * .072;
      const pitch = .17 + Math.sin(time * .19) * .035
        + (vesselMode === "direct" ? .26 : vesselMode === "blocked" ? .04 : 0);
      const roll = -.055 + Math.sin(time * .13) * .025;
      const cy = height * (space && width > 550 ? .56 : .52) + Math.sin(time * .37) * 1.4;
      const cx = width * (space ? .505 : .55);
      const scale = Math.min(width / 7.0, height / 2.35) * (vessel.scale || 1);
      const focal = 9;
      const cY = Math.cos(yaw);
      const sY = Math.sin(yaw);
      const cP = Math.cos(pitch);
      const sP = Math.sin(pitch);
      const cR = Math.cos(roll);
      const sR = Math.sin(roll);

      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      context.clearRect(0, 0, width, height);
      context.globalCompositeOperation = "source-over";

      // Reticle behind the vessel.
      const reticle = height * .79;
      context.strokeStyle = tick;
      context.lineWidth = 1;
      context.globalAlpha = .22;
      context.beginPath();
      context.arc(cx, cy, reticle, -.9, 1.3);
      context.stroke();
      context.beginPath();
      context.arc(cx, cy, reticle, 2.1, 4.2);
      context.stroke();
      context.globalAlpha = .14;
      context.beginPath();
      context.arc(cx, cy, reticle + 21, 1.5, 5.8);
      context.stroke();
      context.globalAlpha = .27;
      for (let index = 0; index < 48; index += 1) {
        const angle = time * .012 + index / 48 * TAU;
        const long = index % 6 === 0;
        const inner = reticle + 5;
        const outer = reticle + (long ? 17 : 11);
        context.beginPath();
        context.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
        context.lineTo(cx + Math.cos(angle) * outer, cy + Math.sin(angle) * outer);
        context.stroke();
      }
      context.globalAlpha = .30;
      context.lineWidth = 4;
      context.beginPath();
      context.arc(cx, cy, reticle - 2, -1.55, -1.28);
      context.stroke();
      context.beginPath();
      context.arc(cx, cy, reticle - 2, 1.65, 1.92);
      context.stroke();
      context.lineWidth = 1;
      context.globalAlpha = 1;

      // Project and paint the point cloud with additive blending for a
      // luminous particle silhouette on the dark hero plate.
      context.globalCompositeOperation = "lighter";
      context.fillStyle = hull;
      const points = vessel.points;
      const pointScale = space ? Math.min(1, .42 + width / 1300) : 1;
      for (let index = 0; index < points.length; index += 1) {
        const point = points[index];
        if (point.kind !== 0) continue;
        const x1 = point.x * cY + point.z * sY;
        const z1 = -point.x * sY + point.z * cY;
        const y2 = point.y * cP - z1 * sP;
        const z2 = point.y * sP + z1 * cP;
        const x3 = x1 * cR - y2 * sR;
        const y3 = x1 * sR + y2 * cR;
        const depth = Math.max(0, Math.min(1, (1.5 - z2) / 3.0));
        const perspective = focal / (focal + z2);
        const sx = cx + x3 * scale * perspective;
        const sy = cy - y3 * scale * perspective;
        if (sx < -12 || sx > width + 12 || sy < -12 || sy > height + 12) continue;
        const size = space ? (.83 + depth * 1.15) * pointScale : .65 + depth * 1.05;
        context.globalAlpha = (space ? .16 + depth ** 1.45 * .70 : .07 + depth ** 1.65 * .50) * fade;
        context.fillRect(sx, sy, size, size);
      }

      context.fillStyle = accent;
      for (let index = 0; index < points.length; index += 1) {
        const point = points[index];
        if (point.kind !== 1) continue;
        const x1 = point.x * cY + point.z * sY;
        const z1 = -point.x * sY + point.z * cY;
        const y2 = point.y * cP - z1 * sP;
        const z2 = point.y * sP + z1 * cP;
        const x3 = x1 * cR - y2 * sR;
        const y3 = x1 * sR + y2 * cR;
        const perspective = focal / (focal + z2);
        const sx = cx + x3 * scale * perspective;
        const sy = cy - y3 * scale * perspective;
        if (sx < -8 || sx > width + 8 || sy < -8 || sy > height + 8) continue;
        context.globalAlpha = (space ? .94 : .55) * fade;
        context.fillRect(sx - .6, sy - .6, 1.8, 1.8);
        context.globalAlpha = (space ? .28 : .16) * fade;
        context.fillRect(sx - 2.2, sy - 2.2, 5, 5);
      }

      // A few structural lines make the cloud read as a built object.
      context.strokeStyle = hull;
      context.lineWidth = space ? .95 : .65;
      context.globalAlpha = (space ? .58 : .13) * fade;
      context.beginPath();
      for (const line of vessel.lines) {
        const ax = line[0] * cY + line[2] * sY;
        const az = -line[0] * sY + line[2] * cY;
        const ay = line[1] * cP - az * sP;
        const az2 = line[1] * sP + az * cP;
        const bx = line[3] * cY + line[5] * sY;
        const bz = -line[3] * sY + line[5] * cY;
        const by = line[4] * cP - bz * sP;
        const bz2 = line[4] * sP + bz * cP;
        const ap = focal / (focal + az2);
        const bp = focal / (focal + bz2);
        context.moveTo(cx + (ax * cR - ay * sR) * scale * ap, cy - (ax * sR + ay * cR) * scale * ap);
        context.lineTo(cx + (bx * cR - by * sR) * scale * bp, cy - (bx * sR + by * cR) * scale * bp);
      }
      context.stroke();
      context.globalAlpha = 1;
      context.globalCompositeOperation = "source-over";

      const cost = performance.now() - started;
      interval = Math.min(1000 / 12, Math.max(1000 / 24, cost * 2.6));
    }

    function frame(now) {
      if (stopped) {
        running = false;
        return;
      }
      scheduled = requestAnimationFrame(frame);
      if (!visible || document.hidden || reduced.matches || viewer?.open) return;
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
    const updateVesselMode = () => {
      const next = document.body.dataset.mode;
      if (!vessels[next] || next === vesselMode) return;
      vesselMode = next;
      vessel = vessels[next];
      appear = reduced.matches ? 1 : 0;
      if (reduced.matches) draw(performance.now());
    };
    new MutationObserver(updateVesselMode).observe(document.body, {
      attributes: true,
      attributeFilter: ["data-mode"],
    });
    updateVesselMode();
    new MutationObserver(() => {
      palette = readPalette();
      if (reduced.matches) draw(performance.now());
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
  }

  mountPage(pageCanvas);
  mountHero(heroCanvas);
})();
