"use strict";

(() => {
  const root = document.documentElement;
  const TAU = 2 * Math.PI;

  // The pairing plate uses dark ink on the palette color. The overview
  // instruments leave the card and its background visible through the lines.
  function paint(ctx, kind, weight) {
    const style = getComputedStyle(root);
    const color = name => style.getPropertyValue(name).trim();
    const dark = root.dataset.appearance === "dark";
    const relay = kind === "relay";
    const ink = relay ? color("--accent-ink")
      : dark && root.dataset.background === "space" ? "#bce8ff" : color("--sketch-line");
    const detail = relay ? ink : color("--sketch-soft");
    const signal = color("--accent-text");

    function wire(path, alpha = .64, width = 1, tint = ink) {
      ctx.strokeStyle = tint;
      ctx.lineWidth = width * weight;
      ctx.globalAlpha = alpha;
      ctx.stroke(typeof path === "string" ? new Path2D(path) : path);
    }
    function outline(path, alpha = .88) {
      // Remove hidden construction lines without painting a solid face.
      const contour = typeof path === "string" ? new Path2D(path) : path;
      ctx.save();
      ctx.clip(contour);
      ctx.resetTransform();
      ctx.clearRect(0, 0, ctx.canvas.width, ctx.canvas.height);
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

    if (relay) {
      satellite();
      return;
    }

    // Keep the registration marks faint behind the model.
    wire("M8 37V19H26M234 19H252V37M8 203V221H26M234 221H252V203", .33, 1, detail);
    wire("M6 120H254M130 9V231", .15, .75, detail);
    wire(ring(130, 120, 96), .16, .85, detail);
    ticks(130, 120, 100, 100, .29);
    wire(ring(130, 120, 108, 3.45, 4.14), .52);
    wire(ring(130, 120, 108, -.45, .1), .52);
    for (let x = 10; x <= 250; x += 12) {
      for (let y = 12; y <= 228; y += 12) dot(x, y, 1.1, .2, detail);
    }

    function bearing(x, y, radius) {
      local(x, y, 0, () => {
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

    function piston(x, y, u, v) {
      local(x, y, Math.atan2(v - y, u - x), () => {
        const length = Math.hypot(u - x, v - y);
        const sleeve = length * .52;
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

    function arm() {
      turntable();
      outline("M136 185L144 153L168 138L194 146L211 185Q181 196 136 185Z");
      wire("M144 185L167 159L193 187M190 160L202 185");
      wire("M151 184L158 174L175 182L189 176L196 186M144 180Q176 189 205 180", .48);

      // Twin actuators and the cable return follow the linkage pivots.
      piston(137, 163, 173, 59);
      piston(126, 145, 111, 68);
      wire("M193 170C245 151 245 93 229 55C210 7 172 24 137 34S78 22 63 60", .85, 1.4);
      wire("M198 171C250 149 249 91 232 54C212 2 171 20 136 30S75 18 60 60", .56);
      wire("M202 161C238 144 241 91 220 43Q204 17 164 32L109 42Q77 34 69 63", .48);
      wire("M222 138L232 145M228 85L240 83M149 26L152 37", .94, 1.8);
      outline("M145 156L154 119L173 87L177 51L205 38L225 63L211 101L207 137L193 169L164 176Z");
      wire("M152 144L160 115L179 80L210 74L194 134L181 151M192 86L180 127L168 134L180 96Z");
      wire("M177 82L211 101L160 115L194 134M210 74L206 112L191 155", .38);
      wire("M164 114L174 94L183 90M186 133L196 99L202 97M181 138L192 142L199 136", .74);
      wire("M201 121L205 104", .93, 1.7, signal);
      outline("M141 159L122 149L116 132L131 128L153 142Z");
      wire(ring(126, 139, 4));
      bearing(168, 159, 28);

      piston(181, 79, 86, 93);
      outline("M204 76L163 81L115 80L83 93L61 72L78 51L125 46L165 33L203 36Z");
      wire("M79 57L126 49L164 37L194 44L180 62L111 71L82 81ZM110 71L125 49L159 65L164 37", .76);
      wire("M86 88L116 75L167 69L181 62M83 81L86 88M115 71L115 80M167 65L163 81", .51);
      wire("M91 60L103 57L114 60M131 55L153 45L155 53L133 62ZM169 45L176 46L168 56L164 57Z", .66);
      wire("M110 63L137 57", 1, 1.65, signal);
      bearing(202, 58, 25);
      outline("M60 60L87 79L67 108L44 103Z");
      wire("M54 71L70 84L58 105M49 96L72 97");
      wire("M56 82L52 93M60 84L57 93", .58);
      bearing(74, 68, 18);
      wrist();
    }

    function wrist() {
      ellipse(56, 207, 40, 7, .42);
      ellipse(56, 207, 30, 5, .78);
      ellipse(56, 207, 17, 2.5, .63);
      ctx.setLineDash([2, 4]);
      wire("M38 167L31 207M74 167L81 207M56 177V207", .56);
      wire("M38 167L56 157L74 167M56 157V136", .42);
      ctx.setLineDash([]);
      wire("M56 136L74 146V167L56 177L38 167V146ZM38 146L56 156L74 146M56 156V177", .98, 1.55);
      wire("M42 153L52 159V170M60 170L70 164V153M50 144L56 141L66 146", .54);
      for (const [x, y] of [[38,146], [56,156], [74,146], [56,177]]) dot(x, y, 3, 1, signal);

      outline("M36 101H76L79 114L68 122H44L33 114Z");
      wire("M36 105H76M35 111H77M38 116H74");
      wire("M47 108H65", .95, 1.6, signal);
      mirror(56, () => {
        outline("M43 114L54 122L37 141V157L30 162L23 139L28 124Z");
        wire("M29 128L42 118L48 122L33 139L34 155L29 145ZM24 139H37");
        outline(ring(45, 122, 4.6));
        dot(45, 122, 2, 1);
      });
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

    function antenna() {
      local(-45, 0, 0, turntable);
      outline("M85 186L95 169H165L175 186Q130 197 85 186Z");
      ellipse(130, 169, 35, 7, .9);
      wire("M89 182Q130 195 171 182M93 176Q130 189 167 176");
      for (let x = 100; x <= 160; x += 6) dot(x, 184 - .005 * (x - 130) ** 2, 1.8, 1);
      wire("M103 178C42 177 36 147 51 112Q61 92 88 92M99 174C43 169 42 140 55 113Q63 96 87 96", .85, 1.3);
      wire("M45 136L53 137M71 173L74 164M54 159L60 154", .92, 2);
      outline("M97 169L92 112L108 97L135 103L164 169Q128 181 97 169Z");
      wire("M100 166L98 136L135 158L141 170M111 173L100 145L130 170M142 145L154 170");
      piston(151, 164, 169, 105);
      local(134, 85, .59, () => {
        outline("M-42 39L-27 68H27L42 39Z");
        wire("M-33 56H33M-29 62H29M-20 55V68M19 55V68");
        reflector();
        for (const radius of [10, 16, 22]) {
          wire(ring(0, -65, radius, -2.28, -.86), radius === 16 ? 1 : .74, 1.5, signal);
        }
      });
      outline("M83 117L100 107L130 131L135 166L119 174L96 166Z");
      wire("M93 134L102 162L118 169L128 163L122 133M113 146L121 151L123 161L114 158Z");
      bearing(103, 124, 23);
      bearing(156, 165, 12);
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

    if (kind === "arm") arm();
    else antenna();
  }

  function draw(canvas) {
    const {width, height} = canvas.getBoundingClientRect();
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
    paint(ctx, kind, Math.max(1, .68 * ratio / scale));
  }

  const resize = new ResizeObserver(entries => entries.forEach(entry => draw(entry.target)));
  const canvases = Array.from(document.querySelectorAll("[data-draft]"), panel => {
    const canvas = document.createElement("canvas");
    canvas.className = panel.dataset.draft === "relay" ? "pair-diagram" : "card-draft";
    canvas.setAttribute("aria-hidden", "true");
    panel.prepend(canvas);
    resize.observe(canvas);
    return canvas;
  });
  new MutationObserver(() => canvases.forEach(draw)).observe(root, {
    attributes: true, attributeFilter: ["data-palette", "data-appearance", "data-background"],
  });
})();
