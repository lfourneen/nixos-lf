"use strict";

(() => {
  const root = document.documentElement;
  const TAU = 2 * Math.PI;

  // The pairing plate uses dark ink on the palette color. The overview
  // instruments leave the card and its background visible through the lines.
  function drawing(ctx, kind, weight) {
    const style = getComputedStyle(root);
    const color = name => style.getPropertyValue(name).trim();
    const dark = root.dataset.appearance === "dark";
    const relay = kind === "relay";
    const ink = relay ? color("--accent-ink")
      : dark && root.dataset.background === "space" ? "#bce8ff" : color("--sketch-line");
    const detail = relay ? ink : color("--sketch-soft");
    const signal = color("--accent-text");

    // Only the fixed outlines use SVG path strings. Moving links and cables
    // supply their own Path2D for the current pose.
    const paths = new Map();
    function geometry(path) {
      if (typeof path !== "string") return path;
      if (!paths.has(path)) paths.set(path, new Path2D(path));
      return paths.get(path);
    }
    function wire(path, alpha = .64, width = 1, tint = ink) {
      ctx.strokeStyle = tint;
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
    function dot(x, y, size, alpha, tint = ink) {
      ctx.globalAlpha = alpha;
      ctx.fillStyle = tint;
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
      wire(path, alpha, .86, detail);
    }

    if (relay) return satellite;

    const grid = new Path2D();
    const size = 1.1 * weight;
    for (let x = 10; x <= 250; x += 12) {
      for (let y = 12; y <= 228; y += 12) grid.rect(x - size / 2, y - size / 2, size, size);
    }
    function registration() {
      wire("M8 37V19H26M234 19H252V37M8 203V221H26M234 221H252V203", .33, 1, detail);
      wire("M6 120H254M130 9V231", .15, .75, detail);
      wire(ring(130, 120, 96), .16, .85, detail);
      ticks(130, 120, 100, 100, .29);
      wire(ring(130, 120, 108, 3.45, 4.14), .52);
      wire(ring(130, 120, 108, -.45, .1), .52);
      ctx.globalAlpha = .2;
      ctx.fillStyle = detail;
      ctx.fill(grid);
    }

    function bearing(x, y, radius, angle = 0) {
      local(x, y, angle, () => {
        ctx.scale(radius / 25, radius / 25);
        outline(ring(0, 0, 25));
        wire(ring(0, 0, 21), .52);
        ticks(0, 0, 17, 30, .78);
        wire(ring(0, 0, 15), .9, 1.25);
        wire(ring(0, 0, 11, -.5, 2.6), 1, 1.6, signal);
        wire(ring(0, 0, 11, 3.05, 5.7), .82);
        wire("M-7 0L-3.5 -6H3.5L7 0L3.5 6H-3.5Z", .78);
        dot(0, 0, 2.8, 1, signal);
        for (const u of [-16, 16]) for (const v of [-16, 16]) dot(u, v, 2.1, 1);
      });
    }

    function piston(x, y, u, v, sleeve) {
      local(x, y, Math.atan2(v - y, u - x), () => {
        const length = Math.hypot(u - x, v - y);
        const pin = new Path2D();
        pin.rect(0, -2.6, length, 5.2);
        outline(pin, .68);
        const barrel = new Path2D();
        barrel.rect(0, -5.6, sleeve, 11.2);
        outline(barrel);
        const collars = new Path2D();
        for (const h of [3, 6, sleeve - 7, sleeve - 3]) {
          collars.moveTo(h, -6.5);
          collars.lineTo(h, 6.5);
        }
        wire(collars, .75);
        for (let i = 10; i < sleeve - 9; i += 3) dot(i, -2, 1.25, .82);
        for (const h of [0, length]) outline(ring(h, 0, 4));
      });
    }

    function turntable() {
      // The mounting flange shares its projected axis with the turntable.
      ellipse(175, 213, 59, 11, .62);
      ellipse(175, 209, 59, 11, .42);
      ellipse(175, 201, 59, 11, .9, 1.24);
      wire("M116 201V213M234 201V213M122 200L128 185M227 200L222 185", .88, 1.2);
      ellipse(175, 198, 52, 9, .73);
      ellipse(175, 185, 47, 9, .8);
      for (let i = 0; i < 31; i++) {
        const a = Math.PI * i / 30;
        dot(175 + 59 * Math.cos(a), 205 + 11 * Math.sin(a), 1.7, .8);
      }
      wire("M130 203Q167 211 197 207", .86, 1.5, signal);
    }

    function rotate(x, y, angle) {
      const c = Math.cos(angle), s = Math.sin(angle);
      return [x * c - y * s, x * s + y * c];
    }

    function arm(time) {
      // Set the block down before opening the jaws. Retract vertically until
      // they clear the block, move aside, then reverse the sequence.
      const t = time % 10;
      const ease = (a, b) => .5 - .5 * Math.cos(Math.PI * Math.max(0, Math.min(1, (t - a) / (b - a))));
      const drop = 34 * (ease(0, 1.8) - ease(8.2, 10));
      const open = ease(1.9, 2.5) - ease(7.5, 8.1);
      const lift = 48 * (ease(2.55, 4.45) - ease(5.55, 7.45));
      const x = 74 + 13 * (ease(3.75, 5) - ease(5, 6.25));
      const y = 68 + drop - lift;

      // Solve the two rigid links from the target wrist. Their rest pivots
      // are (168,159), (202,58), (74,68) on the original drawing plane.
      const upper = Math.hypot(34, -101), lower = Math.hypot(-128, 10);
      const dx = x - 168, dy = y - 159, reach = Math.hypot(dx, dy);
      const shoulder = Math.atan2(dy, dx) - Math.atan2(-101, 34)
        + Math.acos((upper * upper + reach * reach - lower * lower) / (2 * upper * reach));
      const [u, v] = rotate(34, -101, shoulder);
      const ex = 168 + u, ey = 159 + v;
      const forearm = Math.atan2(y - ey, x - ex) - Math.atan2(10, -128);

      turntable();
      outline("M136 185L144 153L168 138L194 146L211 185Q181 196 136 185Z");
      wire("M144 185L167 159L193 187M190 160L202 185");
      wire("M151 184L158 174L175 182L189 176L196 186M144 180Q176 189 205 180", .48);

      const [sx, sy] = rotate(5, -100, shoulder);
      const [fx, fy] = rotate(-91, 10, forearm);
      piston(137, 163, 168 + sx, 159 + sy, 55);
      piston(126, 139, ex + fx, ey + fy, 36);
      for (const offset of [-4, 0, 4]) {
        const cable = new Path2D();
        cable.moveTo(197 + offset, 170);
        cable.bezierCurveTo(244 + offset, 151, ex + 42 + offset, ey + 35, ex + 27 + offset, ey - 3);
        cable.bezierCurveTo(ex + 8, ey - 51 - offset, ex - 30, ey - 34 - offset, ex - 65, ey - 24 - offset);
        cable.bezierCurveTo(x + 28, ey - 14 - offset, x + 4, y - 46 - offset, x - 11 - offset, y - 8);
        wire(cable, offset ? .55 : .85, offset ? 1 : 1.4);
      }
      local(ex, ey, 0, () => wire("M26 27L38 25M-65 -30V-18", .94, 1.8));
      local(168, 159, shoulder, upperLink);
      outline("M141 159L122 149L116 132L131 128L153 142Z");
      wire(ring(126, 139, 4));
      bearing(168, 159, 28, shoulder);
      local(ex, ey, forearm, lowerLink);
      bearing(ex, ey, 25, forearm);

      // The tool stays level under the wrist, independent of elbow rotation.
      block(drop);
      local(x - 74, y - 68, 0, () => wrist(open));
    }

    function upperLink() {
      ctx.translate(-168, -159);
      outline("M145 156L154 119L173 87L177 51L205 38L225 63L211 101L207 137L193 169L164 176Z");
      wire("M152 144L160 115L179 80L210 74L194 134L181 151M192 86L180 127L168 134L180 96Z");
      wire("M177 82L211 101L160 115L194 134M210 74L206 112L191 155", .38);
      wire("M164 114L174 94L183 90M186 133L196 99L202 97M181 138L192 142L199 136", .74);
      wire("M201 121L205 104", .93, 1.7, signal);
    }

    function lowerLink() {
      ctx.translate(-202, -58);
      piston(181, 79, 86, 93, 50);
      outline("M204 76L163 81L115 80L83 93L61 72L78 51L125 46L165 33L203 36Z");
      wire("M79 57L126 49L164 37L194 44L180 62L111 71L82 81ZM110 71L125 49L159 65L164 37", .76);
      wire("M86 88L116 75L167 69L181 62M83 81L86 88M115 71L115 80M167 65L163 81", .51);
      wire("M91 60L103 57L114 60M131 55L153 45L155 53L133 62ZM169 45L176 46L168 56L164 57Z", .66);
      wire("M110 63L137 57", 1, 1.65, signal);
    }

    function block(drop) {
      ellipse(56, 207, 40, 7, .42);
      ellipse(56, 207, 30, 5, .78);
      ellipse(56, 207, 17, 2.5, .63);
      local(0, drop, 0, () => {
        const guide = new Path2D();
        guide.moveTo(38, 167);
        guide.lineTo(31, 207 - drop);
        guide.moveTo(74, 167);
        guide.lineTo(81, 207 - drop);
        guide.moveTo(56, 177);
        guide.lineTo(56, 211 - drop);
        ctx.setLineDash([2, 4]);
        wire(guide, .56);
        wire("M38 167L56 157L74 167M56 157V136", .42);
        ctx.setLineDash([]);
        wire("M56 136L74 146V167L56 177L38 167V146ZM38 146L56 156L74 146M56 156V177", .98, 1.55);
        wire("M42 153L52 159V170M60 170L70 164V153M50 144L56 141L66 146", .54);
        for (const [x, y] of [[38,146], [56,156], [74,146], [56,177]]) dot(x, y, 3, 1, signal);
      });
    }

    function wrist(open) {
      outline("M60 60L87 79L67 108L44 103Z");
      wire("M54 71L70 84L58 105M49 96L72 97");
      wire("M56 82L52 93M60 84L57 93", .58);
      bearing(74, 68, 18);
      outline("M36 101H76L79 114L68 122H44L33 114Z");
      wire("M36 105H76M35 111H77M38 116H74");
      wire("M47 108H65", .95, 1.6, signal);
      mirror(56, () => local(45, 122, open * .32, () => {
        ctx.translate(-45, -122);
        outline("M43 114L54 122L37 141V157L30 162L23 139L28 124Z");
        wire("M29 128L42 118L48 122L33 139L34 155L29 145ZM24 139H37");
        outline(ring(45, 122, 4.6));
        dot(45, 122, 2, 1);
      }));
    }

    // Project rings and radial spars of a paraboloid onto the tilted aperture.
    // The feed stays on the optical axis even when the whole assembly tilts.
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
      dot(0, -69, 3.5, 1, relay ? ink : signal);
    }

    function antenna(time) {
      // Rotate the dish, feed and rod eye around the elevation bearing.
      const scan = TAU * time / 9;
      // Limit downward travel so the near rim clears the turntable.
      const tilt = .1 * (1 - Math.cos(scan) + Math.sin(scan));
      const [dx, dy] = rotate(66, -19, tilt);
      local(-45, 0, 0, turntable);
      outline("M85 186L95 169H165L175 186Q130 197 85 186Z");
      ellipse(130, 169, 35, 7, .9);
      wire("M89 182Q130 195 171 182M93 176Q130 189 167 176");
      for (let x = 100; x <= 160; x += 6) dot(x, 184 - .005 * (x - 130) ** 2, 1.8, 1);
      wire("M103 178C42 177 36 147 51 112Q61 92 88 92M99 174C43 169 42 140 55 113Q63 96 87 96", .85, 1.3);
      wire("M45 136L53 137M71 173L74 164M54 159L60 154", .92, 2);
      outline("M97 169L92 112L108 97L135 103L164 169Q128 181 97 169Z");
      wire("M100 166L98 136L135 158L141 170M111 173L100 145L130 170M142 145L154 170");
      piston(150, 170, 103 + dx, 124 + dy, 31);
      local(103, 124, tilt, () => {
        ctx.translate(31, -39);
        ctx.rotate(.59);
        outline("M-42 39L-27 68H27L42 39Z");
        wire("M-33 56H33M-29 62H29M-20 55V68M19 55V68");
        reflector();
        for (let i = 0; i < 3; i++) {
          const pulse = (time / 2.7 + (i + .5) / 3) % 1;
          const alpha = Math.sin(Math.PI * pulse);
          wire(ring(0, -65, 7 + pulse * 18, -2.28, -.86), alpha, 1.5, signal);
        }
      });
      outline("M83 117L100 107L130 131L135 166L119 174L96 166Z");
      wire("M93 134L102 162L118 169L128 163L122 133M113 146L121 151L123 161L114 158Z");
      bearing(103, 124, 23, tilt);
      bearing(150, 170, 12);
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

    const instrument = kind === "arm" ? arm : antenna;
    return time => {
      registration();
      instrument(time);
    };
  }

  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const viewer = document.querySelector("#space-viewer");
  const frames = new Map();
  const visible = new Set();
  let animation = 0, last = 0, time = 0;

  // Rebuild the drawing plane only on layout or palette changes.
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
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // Preserve thin linework when narrow cards shrink the drawing plane.
    const paint = drawing(ctx, kind, Math.max(1, .68 * ratio / scale));
    paint(time);
    if (kind !== "relay") {
      frames.set(canvas, seconds => {
        ctx.save();
        ctx.resetTransform();
        ctx.clearRect(0, 0, canvas.width, canvas.height);
        ctx.restore();
        paint(seconds);
      });
    }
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
