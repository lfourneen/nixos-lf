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

  // Build the hull in sections along the keel. Keep vertices and hidden-line
  // masks separate so the card shows through the finished line drawing.
  function buildVessel(mode) {
    const random = mulberry32(0x4f524249);
    const vertices = [], parts = [];
    function vertex(x, y, z) {
      const v = {x, y, z, u: 0, v: 0};
      vertices.push(v);
      return v;
    }
    function part() {
      const faces = [];
      parts.push(faces);
      return faces;
    }
    function face(part, rim = []) {
      const lines = [[], [], [], []];
      part.push({rim, lines});
      const line = (a, b, style = 0) => lines[style].push(a, b);
      for (let i = 0; i < rim.length; i++) line(rim[i], rim[(i + 1) % rim.length], 1);
      return line;
    }

    // The outriders share the flagship's projection, at a smaller scale.
    if (mode === "escort") {
      const edge = face(part());
      const nose = vertex(3, 0, 0), cabin = vertex(-.24, .64, 0), tail = vertex(-1.8, .1, 0);
      edge(tail, cabin, 1);
      edge(cabin, nose, 1);
      for (const side of [-1, 1]) {
        const intake = vertex(.25, -.12, side * .58);
        const engine = vertex(-1.97, -.17, side * .68);
        const wing = vertex(-2.32, .16, side * 1.82);
        edge(nose, intake, 2);
        edge(cabin, intake);
        edge(engine, intake, 1);
        edge(wing, intake, 1);
        edge(wing, engine, 1);
        edge(tail, engine, 1);
        edge(tail, intake);
        edge(engine, vertex(-2.46, -.17, side * .68), 2);
        edge(engine, vertex(-4.83, -.17, side * .68));
        edge(wing, vertex(-2.09, .18, side * 1.82), 3);
      }
      return {vertices, parts};
    }

    // Map seams, ribs and lit rows of windows onto each beveled panel.
    function panel(part, a, b, c, d, side) {
      const line = face(part, [a, b, c, d]);
      const length = b.x - a.x;
      if (length < .2 || side > 3) return;
      function at(u, v) {
        return vertex(a.x + length * u,
          (a.y + v * (d.y - a.y)) * (1 - u) + (b.y + v * (c.y - b.y)) * u,
          (a.z + v * (d.z - a.z)) * (1 - u) + (b.z + v * (c.z - b.z)) * u);
      }
      const bays = Math.ceil(length * 2.4);
      const span = Math.hypot(d.y - a.y, d.z - a.z);
      // Flecks of reflected light cluster along the upper bevels.
      for (let i = 0; i < span * length * (side === 1 ? 146 : 35); i++) {
        const p = at(random(), random() ** 2);
        line(p, p, random() < .13 ? 2 : 1);
      }
      for (let i = 0; i < bays; i++) {
        const left = (i + .07) / bays, right = (i + .93) / bays;
        line(at(left, .06), at(left, .94));
        line(at(left, .14), at(right, .14), side === 1 && random() > .66 ? 2 : 0);
        line(at(right, .14), at(right, .86));
        line(at(left, .86), at(right, .86));
        if (side === 2) {
          for (let j = 0; j < 7; j++) {
            const x = left + j * (right - left) / 7;
            line(at(x, .36), at(x + .06 / bays, .36), random() < .77 ? 2 : 0);
          }
          line(at(left, .62), at(right, .62), i % 4 === 1 ? 3 : 0);
          if (span > .42) {
            for (let j = 0; j < 11; j++) {
              const x = left + j * (right - left) / 11;
              if (random() < .7) line(at(x, .72), at(x + .035 / bays, .72), 1);
            }
          }
        } else if (side === 0 && i % 2 === 0) {
          for (let j = 1; j <= 4; j++) {
            const x = left + j * .16 / bays;
            line(at(x, .32), at(x + .06 / bays, .72));
          }
        }
      }
    }

    // Each station gives longitudinal position, elevation and half extents.
    function hull(z, stations) {
      const body = part();
      const section = [[1,-.65], [1,.65], [.55,1], [-.55,1], [-1,.65], [-1,-.65], [-.55,-1], [.55,-1]];
      let aft;
      for (const [x, y, h, w] of stations) {
        const fore = section.map(([dy, dz]) => vertex(x, y + dy * h, z + dz * w));
        if (aft) {
          for (let i = 0; i < 8; i++) {
            const j = (i + 1) % 8;
            panel(body, aft[i], fore[i], fore[j], aft[j], i);
          }
        } else face(body, fore);
        aft = fore;
      }
      const line = face(body, aft.slice().reverse());
      const [x, y, h, w] = stations.at(-1);
      for (const radius of [.56, .79]) {
        const rim = section.map(([dy, dz]) => vertex(x, y + dy * h * radius, z + dz * w * radius));
        for (let i = 0; i < 8; i++) line(rim[i], rim[(i + 1) % 8], i === 2 ? 3 : 0);
      }
      line(vertex(x, y, z - w * .44), vertex(x, y, z + w * .44), 2);
    }

    // Split the annulus at the midplane to pass the central spine through
    // the drive. Each segment has two rims, a truss and a luminous rail.
    function drive(x, radius, near) {
      const line = face(part());
      const start = near ? 0 : Math.PI;
      const node = (a, dx, r) => vertex(x + dx, r * Math.cos(a), r * Math.sin(a));
      for (let i = 0; i < 54; i++) {
        const a = start + Math.PI * i / 54, b = a + Math.PI / 54;
        const outer = radius + (i % 9 < 3 ? .045 : 0);
        if (i % 9 === 0 || i % 9 === 3) {
          for (const dx of [-.13, .13]) line(node(a, dx, radius), node(a, dx, radius + .045), 1);
        }
        for (const dx of [-.13, .13]) {
          line(node(a, dx, outer), node(b, dx, outer), 1);
          line(node(a, dx, radius - .14), node(b, dx, radius - .14), 1);
          if (i % 3 === 0) line(node(a, dx, outer), node(a, dx, radius - .14));
        }
        line(node(a, -.13, outer), node(a, .13, outer), i % 3 ? 0 : 1);
        line(node(a, .14, radius - .06), node(b, .14, radius - .06), i % 9 < 2 ? 3 : 2);
        if (i % 9 === 0) {
          line(node(a, -.13, radius), node(b, .13, radius - .14));
          line(node(a, -.13, outer), node(b, .13, outer), 2);
        }
        if (i % 9 < 7) line(node(a, .08, radius - .21), node(b, .08, radius - .21), 0);
      }
    }

    function outriggers(side) {
      const z = side * (mode === "direct" ? 1.16 : 1.36);
      const link = face(part());
      const mounts = mode === "direct" ? [-1.89, -1.57, -.81] : [-1.89, -1.57, -.81, .82, 1.2, 1.64];
      for (const x of mounts) {
        const mount = side * (Math.abs(x) > 1.4 ? .67 : .45);
        link(vertex(x, .16, mount), vertex(x - .42, -.12, z), 1);
        link(vertex(x + .12, -.18, mount), vertex(x - .42, -.12, z));
        link(vertex(x + .12, .16, mount), vertex(x - .31, -.12, z), 1);
        link(vertex(x, .16, mount), vertex(x + .12, -.18, mount));
      }
      const trails = face(part());
      for (let i = 0; i < 38; i++) {
        const a = random() * TAU, r = random() * .19;
        const y = -.16 + r * Math.cos(a), offset = z + r * Math.sin(a);
        trails(vertex(-3.25, y, offset), vertex(-3.5 - random() * 1.47, y, offset), i % 9 ? 0 : 2);
      }
      hull(z, [[-3.37,-.16,.23,.23], [-3.05,-.16,.19,.19], [-2.87,-.16,.28,.28],
        [-2.12,-.11,.35,.34], [-1.59,-.09,.35,.34], [-.92,-.09,.19,.19], [.34,-.12,.11,.14]]);
      hull(z, [[-2.64,.11,.06,.15], [-2.35,.28,.11,.19], [-1.55,.28,.11,.19], [-1.05,.12,.05,.13]]);
      hull(z, [[-2.82,.89,.025,.04], [-2.63,.96,.09,.05], [-2.18,.61,.29,.075], [-1.71,.38,.045,.07]]);
      if (mode !== "direct") {
        const bow = mode === "blocked" ? 2.18 : 3.48;
        hull(z, [[.04,-.14,.12,.12], [.53,-.13,.23,.25], [1.39,-.1,.26,.25],
          [bow - .58,-.11,.18,.24], [bow,-.04,.08,.16]]);
        hull(z, [[.84,.12,.025,.1], [1.29,.18,.09,.16], [1.95,.13,.055,.14], [bow,.05,.02,.08]]);
        hull(z, [[.72,-.28,.04,.14], [1.18,-.4,.1,.18], [1.71,-.4,.08,.17], [bow - .12,-.12,.035,.08]]);
      }
    }

    // Far-side engine, keel, observation decks, then the near-side engine.
    // The camera stays in this quadrant as the ship banks.
    const drives = mode === "direct" ? [-.65] : mode === "blocked" ? [-.92, .18, 1.26] : [.34];
    for (const x of drives) drive(x, 1.59, false);
    outriggers(-1);
    hull(0, [[-3.34,.03,.27,.48], [-2.69,.04,.54,.72], [-1.87,.03,.57,.72],
      [-1.16,0,.39,.47], [.87,0,.4,.46], [1.47,.07,.58,.69], [2.27,.1,.53,.68],
      [3.35,.06,.21,.43], [3.75,.08,.15,.27]]);
    hull(0, [[-2.86,.51,.04,.26], [-2.11,.7,.19,.47], [-1.56,.67,.18,.41], [-.87,.38,.09,.29]]);
    hull(0, [[-2.52,-.48,.07,.38], [-1.77,-.66,.31,.37], [-1.48,-.68,.34,.37], [-.73,-.4,.06,.17]]);
    hull(0, [[.82,-.36,.09,.25], [1.41,-.56,.25,.43], [2.3,-.51,.21,.42], [3.32,-.21,.06,.19]]);
    hull(0, [[.79,.45,.07,.31], [1.35,.67,.18,.45], [2.05,.7,.12,.38], [2.83,.43,.05,.22]]);
    hull(0, [[1.2,.91,.17,.18], [1.56,.93,.19,.2], [1.83,.81,.09,.14]]);
    hull(0, [[1,1.12,.05,.38], [1.2,1.15,.08,.48], [1.74,1.15,.08,.46], [1.86,1.15,.04,.29]]);
    hull(.56, [[1.26,.18,.035,.17], [1.61,.21,.115,.26], [2.38,.23,.095,.25], [3.18,.16,.02,.11]]);
    hull(.42, [[2.23,.46,.05,.065], [2.53,.48,.075,.09], [3.1,.35,.02,.055]]);
    const aerial = face(part());
    for (const [x, y, z, height] of [[1.24,1.22,0,.47], [1.34,1.22,0,.25], [1.68,1.22,.29,.15],
      [-2.17,.87,0,.35], [-1.94,.89,0,.26], [-1.65,-1,0,-.26]]) {
      const tip = vertex(x, y + height, z);
      aerial(vertex(x, y, z), tip, 1);
      aerial(vertex(x + .09, y, z), vertex(x, y + height * .64, z));
      aerial(tip, vertex(x, y + height + .023, z), 3);
    }
    for (const z of [-.19, .19]) {
      aerial(vertex(3.66, .14, z), vertex(4.03, .14, z), 1);
      aerial(vertex(3.6, .18, z), vertex(3.93, .17, z));
      aerial(vertex(4.03, .14, z), vertex(4.06, .14, z), 3);
    }
    for (const x of drives) drive(x, 1.59, true);
    outriggers(1);
    return {vertices, parts};
  }

  function drawVessel(ctx, model, cx, cy, scale, time, hull, accent, fade) {
    // Keep the stepped decks and both outriggers in view at every angle.
    const yaw = .54 + .17 * Math.sin(time * .16);
    const pitch = .36 + .09 * Math.sin(time * .12);
    const roll = .225 + .036 * Math.cos(time * .18);
    const cyaw = Math.cos(yaw), syaw = Math.sin(yaw);
    const cp = Math.cos(pitch), sp = Math.sin(pitch);
    const cr = Math.cos(roll), sr = Math.sin(roll);
    for (const p of model.vertices) {
      const x = p.x * cyaw - p.z * syaw;
      const depth = p.x * syaw + p.z * cyaw;
      const y = p.y * cp - depth * sp;
      const factor = scale * 11 / (11 - depth * cp - p.y * sp);
      p.u = cx + (x * cr - y * sr) * factor;
      p.v = cy - (x * sr + y * cr) * factor;
    }

    const weight = Math.min(1.2, Math.max(.66, scale / 85));
    const styles = [[hull, .56, .7], [hull, .96, 1.06], ["#68dfff", 1, 1.57], [accent, 1, 1.7]];
    for (const part of model.parts) {
      const visible = [];
      ctx.beginPath();
      for (const surface of part) {
        const {rim} = surface;
        if (rim.length) {
          const [a, b, c] = rim;
          if ((b.u - a.u) * (c.v - a.v) <= (b.v - a.v) * (c.u - a.u)) continue;
          ctx.moveTo(a.u, a.v);
          for (let i = 1; i < rim.length; i++) ctx.lineTo(rim[i].u, rim[i].v);
          ctx.closePath();
        }
        visible.push(surface);
      }
      if (part[0].rim.length) {
        // Clear occluded wires, never fill the panels with a solid color.
        ctx.globalCompositeOperation = "destination-out";
        ctx.globalAlpha = 1;
        ctx.fill();
        ctx.globalCompositeOperation = "source-over";
      }
      for (let j = 0; j < styles.length; j++) {
        ctx.beginPath();
        for (const {lines} of visible) {
          const edges = lines[j];
          for (let i = 0; i < edges.length; i += 2) {
            ctx.moveTo(edges[i].u, edges[i].v);
            ctx.lineTo(edges[i + 1].u, edges[i + 1].v);
          }
        }
        const [color, alpha, width] = styles[j];
        ctx.strokeStyle = color;
        ctx.globalAlpha = alpha * fade;
        ctx.lineWidth = width * weight;
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
  }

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
    let vesselMode = "proxy";
    let vessel, escort;

    function measure() {
      const rect = stage.getBoundingClientRect();
      width = Math.max(0, rect.width);
      height = Math.max(0, rect.height);
      if (width < 1 || height < 1) return;
      ratio = Math.min(2, Math.max(1.5, window.devicePixelRatio));
      canvas.width = Math.ceil(width * ratio);
      canvas.height = Math.ceil(height * ratio);
      if (reduced.matches) draw(performance.now());
    }

    function draw(now) {
      if (width < 1 || height < 1) return;
      const started = performance.now();
      const time = reduced.matches ? .6 : now * .001;
      appear = Math.min(1, appear + (reduced.matches ? 1 : .08));
      const space = root.dataset.background === "space";
      const hull = space ? "#bce8ff" : palette.hull;
      const tick = space ? "#9edaff" : palette.tick;
      const cx = width * .518;
      const cy = height * .515 + Math.sin(time * .37) * 1.4;
      const scale = Math.min(width / 9.55, height / 4.06);

      context.resetTransform();
      context.clearRect(0, 0, canvas.width, canvas.height);
      context.scale(ratio, ratio);
      context.lineCap = "round";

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
      context.beginPath();
      for (let index = 0; index < 48; index += 1) {
        const angle = time * .012 + index / 48 * TAU;
        const long = index % 6 === 0;
        const inner = reticle + 5;
        const outer = reticle + (long ? 17 : 11);
        context.moveTo(cx + Math.cos(angle) * inner, cy + Math.sin(angle) * inner);
        context.lineTo(cx + Math.cos(angle) * outer, cy + Math.sin(angle) * outer);
      }
      context.stroke();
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

      vessel ??= buildVessel(vesselMode);
      drawVessel(context, vessel, cx, cy, scale, time, hull, palette.accent, appear);
      if (width > 480) {
        escort ??= buildVessel("escort");
        const bank = Math.sin(time * .12);
        drawVessel(context, escort, cx + 3.2 * scale, cy + (1.55 + .17 * bank) * scale,
          scale * .15, time, hull, palette.accent, appear);
        drawVessel(context, escort, cx + 3.95 * scale, cy + (1.04 + .19 * bank) * scale,
          scale * .088, time, hull, palette.accent, appear * .85);
      }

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
      if (next === vesselMode || !["proxy", "direct", "blocked"].includes(next)) return;
      vesselMode = next;
      vessel = null;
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
        measure();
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
