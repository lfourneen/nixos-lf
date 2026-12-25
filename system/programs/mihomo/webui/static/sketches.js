import {PointCloud, pointLayer, reticle} from "./points.js";
import {TAU} from "./space-render.js";

(() => {
  const root = document.documentElement;

  // The pairing screen retains its printed satellite on the accent plate.
  function drawRelay(ctx, ink, weight) {
    const paths = new Map();
    function geometry(path) {
      if (typeof path !== "string") return path;
      if (!paths.has(path)) paths.set(path, new Path2D(path));
      return paths.get(path);
    }
    function wire(path, alpha = .64, width = 1) {
      ctx.strokeStyle = ink;
      ctx.lineWidth = width * weight;
      ctx.globalAlpha = alpha;
      ctx.stroke(geometry(path));
    }
    function outline(path, alpha = .88) {
      // Remove hidden construction lines without painting a solid face.
      const contour = geometry(path);
      ctx.save();
      ctx.globalAlpha = 1;
      ctx.globalCompositeOperation = "destination-out";
      ctx.fill(contour);
      ctx.restore();
      wire(contour, alpha, 1.28);
    }
    function ring(x, y, radius, start = 0, end = TAU) {
      const path = new Path2D();
      path.arc(x, y, radius, start, end);
      return path;
    }
    function ellipse(x, y, rx, ry, alpha, width = 1) {
      const path = new Path2D();
      path.ellipse(x, y, rx, ry, 0, 0, TAU);
      wire(path, alpha, width);
    }
    function local(x, y, angle, draw) {
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(angle);
      draw();
      ctx.restore();
    }
    function mirror(x, draw) {
      draw();
      ctx.save();
      ctx.translate(2 * x, 0);
      ctx.scale(-1, 1);
      draw();
      ctx.restore();
    }
    function dot(x, y, size, alpha) {
      ctx.globalAlpha = alpha;
      ctx.fillStyle = ink;
      const side = size * weight;
      ctx.fillRect(x - side / 2, y - side / 2, side, side);
    }
    function ticks(x, y, radius, count, alpha) {
      const path = new Path2D();
      for (let i = 0; i < count; i++) {
        const a = TAU * i / count, c = Math.cos(a), s = Math.sin(a);
        const outer = radius + (i % 5 ? 2 : 5);
        path.moveTo(x + c * radius, y + s * radius);
        path.lineTo(x + c * outer, y + s * outer);
      }
      wire(path, alpha, .86);
    }

    // Project rings and radial spars of a paraboloid onto the tilted aperture.
    function reflector() {
      outline("M-90 0A90 41 0 0 1 90 0C90 26 48 58 0 58S-90 26 -90 0Z");
      for (let a = -75; a <= 75; a += 15) {
        const x = Math.sin(a * Math.PI / 180);
        const rib = new Path2D();
        rib.moveTo(90 * x, 41 * Math.sqrt(1 - x * x));
        rib.quadraticCurveTo(80 * x, 50 - 22 * x * x, 32 * x, 58);
        wire(rib, .66);
      }
      wire("M-89 4C-79 66 79 66 89 4", .64, 1.35);
      outline("M-90 0A90 41 0 1 1 90 0A90 41 0 1 1 -90 0Z");
      ellipse(0, 0, 86, 38, .94, 1.25);
      for (let i = 1; i <= 5; i++) {
        const f = i / 6;
        ellipse(0, 19 * (1 - f * f), 86 * f, 38 * f, i % 2 ? .42 : .72, .87);
      }
      for (let i = 0; i < 24; i++) {
        const a = i * TAU / 24, x = Math.cos(a), y = Math.sin(a);
        const rib = new Path2D();
        rib.moveTo(0, 19);
        rib.quadraticCurveTo(43 * x, 19 + 19 * y, 86 * x, 38 * y);
        wire(rib, i % 3 ? .46 : .82, .9);
        dot(88 * x, 39.5 * y, 1.8, 1);
      }
      ellipse(0, 19, 12, 5, 1, 1.5);
      wire("M-2 -47L0 -38L2 -47M0 -44V-38", .86, 1.6);
      mirror(0, () => {
        outline("M3 -47L76 18L71 21L2 -43Z");
        wire("M12 -36L67 15M70 22L80 16", .66);
      });
      outline("M-2 39L-1 -44H2L3 39Z");
      outline("M-6 -60H6V-49L10 -42Q0 -37 -10 -42L-6 -49Z");
      ellipse(0, -60, 6, 3, .98);
      wire("M-6 -54Q0 -51 6 -54M-6 -50Q0 -47 6 -50M-9 -45Q0 -41 9 -45");
      wire("M0 -60V-69", 1, 1.6);
      dot(0, -69, 3.5, 1);
    }

    function solarWing() {
      outline("M31 -6H79V6H31Z");
      wire("M38 0H78M55 -9H66V9H55ZM58 -8V8M63 -8V8", .95, 1.45);
      wire("M65 -3L79 -31M65 3L79 31M69 -3L81 -26M69 3L81 26", .85);
      ctx.transform(1, 0, .28, 1, 0, 0);
      outline("M78 -39H218V39H78Z");
      wire("M78 -39H218V39H78ZM78 0H218", 1, 2);
      for (let j = 0; j < 4; j++) {
        const x = 80 + j * 35;
        for (const y of [-37, 2]) {
          const frame = new Path2D(), cells = new Path2D();
          frame.rect(x, y, 31, 35);
          wire(frame, 1, 1.6);
          for (let i = 1; i < 6; i++) {
            cells.moveTo(x + i * 31 / 6, y);
            cells.lineTo(x + i * 31 / 6, y + 35);
            cells.moveTo(x, y + i * 35 / 6);
            cells.lineTo(x + 31, y + i * 35 / 6);
          }
          wire(cells, .8, .94);
        }
        for (const y of [-39, 0, 39]) dot(x, y, 3.5, 1);
      }
    }

    function satellite() {
      // Two orbital planes and their crossing nodes frame the relay.
      local(240, 160, .44, () => {
        ctx.setLineDash([7, 5]);
        ellipse(0, 0, 224, 82, .52);
        ctx.setLineDash([]);
        ellipse(0, 0, 220, 77, .7);
        for (const a of [.2, 1.38, 3.64, 4.7]) {
          const x = 220 * Math.cos(a), y = 77 * Math.sin(a);
          wire(ring(x, y, 6), .94);
          dot(x, y, 4, 1);
        }
      });
      wire(ring(240, 160, 128), .26);
      ticks(240, 160, 132, 120, .57);
      wire(ring(240, 160, 137, 4.6, 5.05), 1, 2);
      wire(ring(240, 160, 137, 1.4, 1.72), 1, 2);
      wire("M124 160H356M240 44V276M39 93H67M53 79V107M398 208H426M412 194V222", .38);
      for (const [x, y] of [[53,93], [412,208], [89,56], [334,260], [383,168], [145,246], [278,56], [179,38]]) {
        dot(x, y, 3, .95);
      }

      local(240, 160, -.37, () => {
        for (const side of [-1, 1]) {
          ctx.save();
          ctx.scale(side, side);
          solarWing();
          ctx.restore();
        }
        // The service module, radiator fins, and receiver share one axis.
        local(0, 0, -.62, () => {
          mirror(0, () => {
            wire("M22 50L30 87V104M25 49L33 87V100M30 92H35M20 60L38 69", .9);
            dot(30, 104, 4, 1);
            outline("M10 39H25V60L31 72Q19 82 5 72L10 60Z");
            ellipse(18, 72, 13, 5, .97, 1.4);
            wire("M9 62Q18 67 27 62M7 67Q18 73 29 67M12 63L10 70M23 64L26 70", .86);
          });
          outline("M-43 -24L-30 -42H30L43 -24V32L25 54H-25L-43 32Z");
          wire("M-43 -21L-27 -6H27L43 -21M-43 25L-25 43H25L43 25M-25 54V-5M25 54V-5", 1, 1.75);
          mirror(0, () => {
            wire("M29 37V-4L40 -14V24ZM35 -8V28M29 31L40 20", .87);
            for (let y = 1; y < 28; y += 4) wire("M29 " + y + "l11 -11", .8);
          });
          wire("M-20 -1H20V35H-20ZM-15 4H15V30H-15ZM-21 48H21", .91, 1.55);
          wire(ring(0, 17, 10), .97);
          ticks(0, 17, 6, 16, 1);
          dot(0, 17, 4, 1);
          for (const x of [-20, 20]) for (const y of [0, 35]) dot(x, y, 3.2, 1);
          local(0, -49, 0, () => {
            ctx.scale(.64, .64);
            reflector();
            for (const r of [14, 25, 36]) wire(ring(0, -66, r, -2.26, -.88), .95, 2.1);
          });
        });
      });
    }

    satellite();
  }

  function mount(step) {
    const base = new PointCloud(step, 100);
    base.lathe([[179, 16], [179, 37], [184, 42], [190, 46], [196, 49],
      [199, 58], [206, 58], [208, 55], [211, 58], [215, 58]]);
    for (const [y, r] of [[180,37], [196,49], [200,58], [214,58]]) base.ring(y, r, 1.12);
    for (let i = 0; i < 24; i++) {
      const a = TAU * i / 24;
      base.row([39 * Math.cos(a), 181, 39 * Math.sin(a)], [47 * Math.cos(a), 195, 47 * Math.sin(a)]);
    }
    return base;
  }

  function bearing(step, radius) {
    const joint = new PointCloud(step, 101);
    joint.lathe([[-23, radius - 4], [-19, radius], [19, radius], [23, radius - 4],
      [23, 9], [26, 8], [26, 0]]);
    joint.ring(22, radius - 2, 1.36);
    joint.ring(24, radius - 7, 1.24);
    joint.ring(27, 5, 1.1, true);
    return joint;
  }

  function arm(step) {
    const base = mount(step);
    const shoulder = bearing(step, 26), elbow = bearing(step, 24), wrist = bearing(step, 17);
    const upper = new PointCloud(step, 102), lower = new PointCloud(step, 103);
    const tool = new PointCloud(step, 104), jaw = new PointCloud(step, 105);
    const block = new PointCloud(step, 106), pad = new PointCloud(step, 107);
    const view = new DOMMatrix().translate(44, 84).rotate(-12, 0, 0).translate(0, -204);
    const table = view.rotate(0, 14, 0);
    const reach = 117, liftArm = 106, forearm = 147;
    base.lathe([[149, 17], [174, 33], [179, 34]]);
    upper.shell(0, [[0,0,20,14], [27,0,21,17], [73,0,15,12], [liftArm,0,19,15]]);
    lower.shell(0, [[0,0,18,14], [36,1,21,15], [106,0,12,11], [forearm,0,14,11]]);
    // Hydraulic cylinders beside the links and bundled cables over the elbow.
    upper.shell(0, [[0,-25,7,6], [10,-32,6,6], [56,-29,6,6], [60,-29,3,3], [96,-18,3,3]]);
    lower.shell(0, [[10,-17,5,5], [82,-23,5,5], [85,-23,3,3], [142,-14,3,3]]);
    for (const z of [-7, 0, 7]) {
      for (let i = 0; i < 1; i += step / liftArm) {
        upper.dot([i * liftArm, 18 + 16 * Math.sin(Math.PI * i * .85), z], null, 1.18);
      }
      for (let i = 0; i < 1; i += step / forearm) {
        lower.dot([i * forearm, 15 + 17 * Math.sin(Math.PI * (i + .1)), z], null, 1.18);
      }
    }
    for (let x = 34; x < 108; x += 12) {
      lower.row([x, -9, 15], [x + 10, 9, 15], 1.2);
    }
    tool.lathe([[10, 12], [25, 13], [29, 22], [37, 22], [42, 16]]);
    tool.ring(36, 22, 1.15);
    jaw.shell(0, [[0,0,7,9], [11,9,7,9], [21,13,6,8], [42,11,5,8], [47,10,4,8]]);
    jaw.row([31,6,7], [45,6,7], 1.3, true);
    block.shell(0, [[-17,0,17,17], [17,0,17,17]]);
    for (const x of [-17, 17]) {
      block.row([x,-17,14], [x,17,14], 1.5);
      block.row([x,-17,-14], [x,-17,14], 1.5);
    }
    pad.ring(204, 37);
    pad.ring(204, 31);
    pad.ring(204, 20);

    return (draw, time) => {
      // Lower the load, release, clear it vertically, then turn on the
      // pedestal. The workpiece stays on its pad until the jaws close again.
      const t = time % 10;
      const ease = (a, b) => .5 - .5 * Math.cos(Math.PI * Math.max(0, Math.min(1, (t - a) / (b - a))));
      const drop = 34 * (ease(0, 1.8) - ease(8.2, 10));
      const open = ease(1.9, 2.5) - ease(7.5, 8.1);
      const lift = 48 * (ease(2.55, 4.45) - ease(5.55, 7.45));
      const turn = ease(3.75, 5) - ease(5, 6.25);
      const spindle = table.rotate(0, 24 * turn, 0);
      const x = -reach + 12 * turn, y = 67 + drop - lift;
      const dy = y - 155, length = Math.hypot(x, dy);
      const angle = Math.atan2(dy, x)
        + Math.acos((liftArm ** 2 + length ** 2 - forearm ** 2) / (2 * liftArm * length));
      const ex = liftArm * Math.cos(angle), ey = 155 + liftArm * Math.sin(angle);
      const upperPose = spindle.translate(0, 155).rotate(angle * 360 / TAU);
      const lowerPose = spindle.translate(ex, ey).rotate(Math.atan2(y - ey, x - ex) * 360 / TAU);
      const grip = spindle.translate(x, y);

      draw(base, view);
      draw(pad, table.translate(-reach, 0));
      draw(block, table.translate(-reach, 153 + drop));
      draw(upper, upperPose);
      draw(lower, lowerPose);
      draw(tool, grip);
      for (const side of [-1, 1]) {
        draw(jaw, grip.translate(11 * side, 42).rotate(90 - side * open * 19).scale(1, -side, 1));
      }
      draw(shoulder, upperPose.rotate(90, 0, 0));
      draw(elbow, lowerPose.rotate(90, 0, 0));
      draw(wrist, grip.rotate(90, 0, 0));
    };
  }

  function antenna(step) {
    const view = new DOMMatrix().translate(0, 84).rotate(-12, 0, 0).translate(0, -204);
    const base = mount(step), pivot = bearing(step, 21);
    const fork = new PointCloud(step, 201), dish = new PointCloud(step, 202);
    const pulse = new PointCloud(step, 203);
    for (const z of [-15, 15]) {
      fork.shell(z, [[0,0,15,6], [32,2,18,7], [58,0,23,8]]);
    }
    // The reflector opens along -Y. Its radius and focal length determine
    // both the surface and the position of the receiver above its vertex.
    const focus = 74, radius = 87;
    const height = r => -(r * r) / (4 * focus);
    const rim = height(radius);
    const profile = Array.from({length: 15}, (_, i) => {
      const r = radius * i / 14;
      return [height(r), r];
    });
    dish.lathe(profile, .94);
    dish.lathe([[rim, radius], [rim + 4, radius], [rim + 6, radius - 3]]);
    dish.ring(rim, radius, 1.4);
    for (const r of [14, 45, 69, 83]) dish.ring(height(r), r, .92);
    for (let i = 0; i < 24; i++) {
      const a = TAU * i / 24, c = Math.cos(a), s = Math.sin(a);
      for (let r = 12; r < radius; r += step) {
        dish.dot([r * c, height(r) + 4, r * s], null, i % 3 ? .8 : 1.3);
      }
      if (i % 6 === 0) {
        dish.row([81 * c, height(81), 81 * s], [3 * c, -focus, 3 * s], 1.55);
        dish.row([79 * c, height(79), 79 * s], [6 * c, -focus + 5, 6 * s]);
      }
    }
    dish.lathe([[0, 33], [14, 24], [18, 20], [33, 18]]);
    dish.lathe([[-focus - 8, 5], [-focus, 6], [-focus + 7, 10], [-focus + 10, 9]]);
    dish.ring(-focus - 8, 5, 1.3, true);
    dish.ring(-focus, 6, 1.1, true);
    pulse.ring(0, 14, 1, true);

    return (draw, time) => {
      const scan = TAU * time / 9;
      const turn = view.rotate(0, -30 + 24 * Math.sin(scan), 0);
      const hinge = turn.translate(-27, 129);
      const tilt = hinge.rotate(40 + 6 * Math.sin(scan * 2));
      const bowl = tilt.translate(0, -38);
      draw(base, view);
      draw(fork, hinge.rotate(63));
      draw(dish, bowl);
      draw(pivot, tilt.rotate(90, 0, 0));
      for (let i = 0; i < 2; i++) {
        const t = (time / 2.7 + (i + .5) / 2) % 1;
        const size = .48 + t;
        draw(pulse, bowl.translate(0, -focus - 10 - 15 * t).scale(size, 1, size), .82 * Math.sin(Math.PI * t));
      }
    };
  }

  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const viewer = document.querySelector("#space-viewer");
  const frames = new Map();
  const visible = new Set();
  let animation = 0, last = 0, time = 0;

  function prepare(canvas) {
    const {width, height} = canvas.getBoundingClientRect();
    frames.delete(canvas);
    if (!width || !height) return;
    const ratio = Math.min(3, Math.max(2, devicePixelRatio));
    canvas.width = Math.ceil(width * ratio);
    canvas.height = Math.ceil(height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const kind = canvas.parentElement.dataset.draft;
    const [w, h] = kind === "relay" ? [480, 320] : [260, 240];
    const scale = Math.min(canvas.width / w, canvas.height / h);
    ctx.setTransform(scale, 0, 0, scale, canvas.width / 2, canvas.height / 2);
    ctx.translate(-w / 2, -h / 2);
    const style = getComputedStyle(root);
    const color = name => style.getPropertyValue(name).trim();
    if (kind === "relay") {
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      drawRelay(ctx, color("--accent-ink"), Math.max(1, .68 * ratio / scale));
      return;
    }

    const ink = color("--point-ink");
    const accent = color(root.dataset.appearance === "light" ? "--accent-line" : "--accent");
    const step = Math.max(2.85, 2.2 * ratio / scale);
    const instrument = kind === "arm" ? arm(step) : antenna(step);
    const layer = pointLayer(ctx, {ink, accent, scale, radius: .77 * ratio + .22 * scale, depth: 80});
    const paint = seconds => {
      instrument(layer.draw, seconds);
      layer.flush();
      reticle(ctx, 130, 120, 110, ink);
    };
    frames.set(canvas, paint);
    paint(time);
  }

  // Share one clock. A pause must not advance the pick-and-place cycle.
  function tick(now) {
    animation = requestAnimationFrame(tick);
    if (!last) last = now;
    if (now - last < 1000 / 30 - 1) return;
    time += Math.min(now - last, 100) / 1000;
    last = now;
    for (const canvas of visible) frames.get(canvas)?.(time);
  }

  function sync() {
    if (reduced.matches || document.hidden || viewer?.open || !visible.size) {
      cancelAnimationFrame(animation);
      animation = last = 0;
    } else if (!animation) {
      animation = requestAnimationFrame(tick);
    }
  }

  const resize = new ResizeObserver(entries => entries.forEach(entry => prepare(entry.target)));
  const visibility = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (entry.isIntersecting) visible.add(entry.target);
      else visible.delete(entry.target);
    }
    sync();
  });
  const canvases = Array.from(document.querySelectorAll("[data-draft]"), panel => {
    const canvas = document.createElement("canvas");
    canvas.className = panel.dataset.draft === "relay" ? "pair-diagram" : "card-draft";
    canvas.setAttribute("aria-hidden", "true");
    panel.prepend(canvas);
    resize.observe(canvas);
    if (panel.dataset.draft !== "relay") visibility.observe(canvas);
    return canvas;
  });
  new MutationObserver(() => canvases.forEach(prepare)).observe(root, {
    attributes: true, attributeFilter: ["data-palette", "data-appearance", "data-background"],
  });
  reduced.addEventListener("change", () => {
    if (reduced.matches) {
      time = 0;
      for (const paint of frames.values()) paint(time);
    }
    sync();
  });
  document.addEventListener("visibilitychange", sync);
  if (viewer) new MutationObserver(sync).observe(viewer, {attributes: true, attributeFilter: ["open"]});
})();
