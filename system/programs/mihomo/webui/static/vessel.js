import {PointCloud, pointLayer, reticle} from "./points.js";
import {TAU} from "./space-render.js";

(() => {
  const root = document.documentElement;
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const pageCanvas = document.querySelector(".vessel");
  const heroCanvas = document.querySelector(".hero-vessel");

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

  // The ship uses X along the keel, Y up and Z across the two engines.
  function buildVessel(mode, step) {
    const ship = new PointCloud(step, 0x4f524249);
    const hull = (z, stations) => ship.shell(z, stations);

    function thruster(y, z, radius, length) {
      // A hot annulus at the nozzle, thinning to a spray of exhaust.
      for (let i = 0; i < TAU * radius / step; i++) {
        const a = i * step / radius;
        ship.dot([-3.38, y + radius * Math.cos(a), z + radius * Math.sin(a)], null, 1.35, true);
      }
      for (let i = 0; i < 1.2 * radius * length / step ** 2; i++) {
        const a = ship.random() * TAU, t = ship.random() ** 1.5;
        const r = radius * (.24 + .76 * ship.random()) * (1 + .22 * t);
        ship.dot([-3.4 - length * t, y + r * Math.cos(a), z + r * Math.sin(a)], null, 1.2 * (1 - t), true);
      }
    }

    function outriggers(side) {
      const z = side * (mode === "direct" ? 1.16 : 1.36);
      const mounts = mode === "direct" ? [-1.89, -1.57, -.81] : [-1.89, -1.57, -.81, .82, 1.2, 1.64];
      for (const x of mounts) {
        const mount = side * (Math.abs(x) > 1.4 ? .67 : .45);
        const a = [x, .16, mount], b = [x - .42, -.12, z];
        ship.patch(a, b, [b[0] + .16, -.12, z], [x + .16, .16, mount]);
        ship.row(a, b);
        ship.row([x + .12, -.18, mount], b);
      }
      thruster(-.16, z, .18, 1.55);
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

    outriggers(-1);
    outriggers(1);
    for (const z of [-.21, .21]) thruster(.03, z, .15, 1.3);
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
    // Portholes, deck seams, radiator vanes and antenna masts.
    for (const side of [-1, 1]) {
      const z = side * .47;
      for (let i = 0; i < 28; i++) {
        ship.dot([-1.13 + i * .07, .13, z], null, i % 7 === 0 ? .4 : 1.45);
      }
      for (const x of [-2.63, -2.33, -2.03, 1.5, 1.83, 2.16]) {
        ship.row([x, -.24, side * .71], [x, .36, side * .71], 1.14);
      }
      for (let i = 0; i < 9; i++) {
        const x = -2.57 + .115 * i;
        ship.row([x, .4, side * .37], [x, .57, side * .52]);
      }
      ship.row([3.66, .14, side * .19], [4.06, .14, side * .19], 1.4);
    }
    for (const [x, y, z, height] of [[1.24,1.22,0,.47], [1.34,1.22,0,.25], [1.68,1.22,.29,.15],
      [-2.17,.87,0,.35], [-1.94,.89,0,.26], [-1.65,-1,0,-.26]]) {
      ship.row([x,y,z], [x,y + height,z], 1.36);
      ship.dot([x,y + height,z], null, 2);
    }

    const drive = new PointCloud(step, 0x72696e67);
    drive.lathe([[-.13,1.45], [-.13,1.56], [-.09,1.59], [.09,1.59],
      [.13,1.56], [.13,1.45], [.08,1.41], [-.08,1.41], [-.13,1.45]]);
    for (const y of [-.13, .13]) drive.ring(y, 1.54, 1.25);
    for (let i = 0; i < 36; i++) {
      const a = i * TAU / 36;
      drive.row([1.6 * Math.cos(a), -.12, 1.6 * Math.sin(a)], [1.6 * Math.cos(a), .12, 1.6 * Math.sin(a)]);
    }
    const drives = mode === "direct" ? [-.65] : mode === "blocked" ? [-.92, .18, 1.26] : [.34];
    return {ship, drive, drives};
  }

  function buildEscort() {
    const craft = new PointCloud(.3, 0x77696e67);
    const nose = [3, 0, 0], cabin = [-.24, .64, 0], tail = [-1.8, .1, 0];
    for (const side of [-1, 1]) {
      const intake = [.25, -.12, side * .58], engine = [-1.97, -.17, side * .68];
      const wing = [-2.32, .16, side * 1.82];
      craft.patch(cabin, intake, engine, tail);
      craft.patch(cabin, nose, intake, intake);
      craft.patch(intake, wing, engine, engine);
      for (const [a, b] of [[nose,cabin], [nose,intake], [intake,wing], [wing,engine], [engine,tail]]) {
        craft.row(a, b, 1.35);
      }
      craft.row(engine, [-3.34, -.17, side * .68], 1, true);
    }
    return craft;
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
    let vessel, escort, layer, scale;

    function prepareLayer() {
      if (!width || !height) return;
      layer = pointLayer(context, {
        ink: palette.hull, accent: palette.accent, scale: scale * ratio, radius: ratio * Math.min(1.38, .74 + .0038 * scale),
        depth: 2.8, distance: 11,
      });
    }

    function measure() {
      const rect = stage.getBoundingClientRect();
      width = rect.width;
      height = rect.height;
      if (width < 1 || height < 1) return;
      ratio = Math.min(2, Math.max(1.5, window.devicePixelRatio));
      canvas.width = Math.ceil(width * ratio);
      canvas.height = Math.ceil(height * ratio);
      scale = Math.min(width / 9.95, height / 4.3);
      prepareLayer();
      if (reduced.matches) draw(performance.now());
    }

    function draw(now) {
      if (!width || !height) return;
      const started = performance.now();
      const time = reduced.matches ? .6 : now * .001;
      appear = Math.min(1, appear + (reduced.matches ? 1 : .08));
      const cx = width * .534;
      const cy = height * .5 + Math.sin(time * .37) * 1.4;
      const yaw = 29 + 16 * Math.sin(time * .235);
      const pitch = 20 + 5 * Math.sin(time * .33);
      const roll = 11 + 4 * Math.cos(time * .28);
      const pose = (x, y) => new DOMMatrix().translate((cx - width / 2) / scale + x, (cy - height / 2) / scale + y)
        .rotate(-roll).rotate(-pitch, 0, 0).rotate(0, -yaw, 0).scale(1, -1, 1);
      const step = scale < 45 ? .08 : scale < 62 ? .059 : .045;
      if (vessel?.ship.step !== step) vessel = buildVessel(vesselMode, step);
      const keel = pose(0, 0);
      layer.draw(vessel.ship, keel, appear);
      for (const x of vessel.drives) layer.draw(vessel.drive, keel.translate(x, 0).rotate(-90), appear);
      if (width > 480) {
        escort ??= buildEscort();
        const bank = Math.sin(time * .12);
        layer.draw(escort, pose(3.2, 1.55 + .17 * bank).scale(.15, .15, .15), appear);
        layer.draw(escort, pose(3.95, 1.04 + .19 * bank).scale(.088, .088, .088), appear * .85);
      }
      layer.flush();

      context.setTransform(ratio, 0, 0, ratio, 0, 0);
      reticle(context, width * .7, height / 2, Math.min(height * .46, width * .27), palette.tick, .032 * time);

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
      prepareLayer();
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
