"use strict";

(() => {
  const root = document.documentElement;
  const TAU = 2 * Math.PI;

  // Use the same thin rails and lit nodes as the ship. Coordinates belong to a
  // 260 × 240 drawing plane. The card itself remains visible through the model.
  function paint(ctx, kind, weight) {
    const style = getComputedStyle(root);
    const color = name => style.getPropertyValue(name).trim();
    const dark = root.dataset.appearance === "dark";
    const ink = dark && root.dataset.background === "space" ? "#bce8ff" : color("--sketch-line");
    const detail = color("--sketch-soft");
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

    function arm() {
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

    function helmet() {
      outline("M81 61L95 36L119 25H141L165 36L179 61L168 98L149 117H111L92 98Z");
      mirror(130, () => {
        // Sensor vanes, receiver, temple and separate brow rails.
        outline("M87 81L69 58L62 23L73 34L89 57Z");
        wire("M62 23L79 57L87 81M69 58L79 57L89 57");
        outline("M81 59L92 55L99 87L88 98L78 92L75 69Z");
        wire("M80 69L83 87M79 61L86 67L89 91");
        wire(ring(89, 80, 5.8), .88);
        dot(89, 80, 3, 1, signal);
        outline("M88 66L91 43L111 22L125 18H130V62L110 66Z");
        wire("M92 45L101 50L111 22M101 50L118 56L121 29L111 22M101 50L97 59", .73);
        wire("M95 38L121 29L101 50M121 29L130 49", .4);
        wire("M105 50L113 38L117 36L115 49L112 53Z", .72);
        outline("M86 54L118 57L130 65V78L96 69Z");
        wire("M92 57L117 60L128 67M98 67L118 65L126 71", .64);
        outline("M93 70L99 93L119 108L121 94L114 82L103 79Z");
        wire("M98 80L107 84L111 94L102 90ZM103 96L114 104M103 100L114 108");
      });
      outline("M122 21L130 14L138 21L137 48L130 58L123 48Z");
      wire("M122 21L130 27L138 21M130 27V58M123 48L130 44L137 48");
      dot(130, 34, 3, 1, signal);
      outline("M92 66L116 70L130 75L144 70L168 66L160 81L141 88H119L100 81Z");
      mirror(130, () => {
        wire("M97 70L117 74L127 80L121 83L104 78Z", .9);
        wire("M102 73L117 76L123 80", 1, 2, signal);
        for (let i = 0; i < 5; i++) dot(108 + i * 3, 78 + i * .7, 1.15, .94);
      });
      outline("M116 91L130 80L144 91L141 108L135 115H125L119 108Z");
      wire("M121 95L130 88L139 95L137 105H123ZM125 96H135M125 99H135M126 102H134");
      wire("M125 108H135L132 112H128Z", .71);
    }

    function mecha() {
      outline("M101 91H159L170 131L212 146L200 199L160 223H100L60 199L48 146L90 131Z");
      wire("M108 119H152M109 125H151M110 131H150M100 112L130 152L160 112");
      mirror(130, () => {
        piston(65, 129, 78, 183);
        piston(105, 101, 81, 140);
        bearing(57, 154, 24);
        outline("M31 158L64 160L70 199L51 212L23 199Z");
        wire("M32 161L56 168L49 198L27 190ZM27 190L23 199M49 198L51 212M56 168L64 160");
        wire("M31 176L51 184L50 191L29 183Z");
        wire("M32 171L53 179M35 193L32 200M44 196L42 205", .58);
        // Project the beveled edges of each shoulder and chest assembly.
        outline("M14 158L23 125L48 105L77 109L91 129L73 157L52 153L28 167Z");
        wire("M15 150L46 137L67 140L83 120L74 108M67 140L73 157M23 125L41 126L48 105M41 126L46 137L52 153");
        wire("M23 125L46 137L77 109M41 126L83 120M14 158L52 153", .34);
        wire("M22 145L44 134L66 136M43 110L51 105L61 107L45 125L32 128Z", .79);
        wire("M22 151L44 141", .95, 1.5, signal);
        wire("M28 126L43 113M53 121L65 110M57 123L69 112M61 125L73 114", .61);
        outline("M65 139L88 111L108 118L120 146L90 167L65 164Z");
        wire("M79 126L89 115L99 118L109 142L95 140ZM86 124L94 135M91 123L100 137");
        outline("M51 146L71 132L108 148L125 168L105 185L72 178Z");
        wire("M52 146L88 154L108 148M71 132L88 154L72 178M88 154L117 168M70 153L104 163L109 173L79 165Z");
        wire("M62 145L71 137L80 150ZM79 170L93 175M81 174L95 179", .68);
        wire("M77 157L101 165", .94, 1.7, signal);
        outline("M69 174L76 180L102 188L111 209L81 199Z");
        wire("M77 183L101 190L106 205L83 197ZM81 187L100 193M83 191L101 197M85 195L102 201");
        wire("M81 199L100 222L111 209M85 203L108 215", .42);
        for (const [x, y] of [[29,130], [68,116], [24,155], [66,146], [96,152], [73,171]]) dot(x, y, 2.3, 1);
      });
      outline("M114 200H146L152 224H108Z");
      wire("M113 211H147M111 217H149");
      bearing(130, 176, 28);
      wire(ring(130, 176, 5), 1, 1.5, signal);
      wire("M101 176H159M130 147V205", .42, .8);
      helmet();
    }

    if (kind === "arm") arm();
    else mecha();
  }

  function draw(canvas) {
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height) return;
    const ratio = Math.min(3, Math.max(2, devicePixelRatio));
    canvas.width = Math.ceil(width * ratio);
    canvas.height = Math.ceil(height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    const scale = Math.min(canvas.width / 260, canvas.height / 240);
    ctx.setTransform(scale, 0, 0, scale, canvas.width / 2, canvas.height / 2);
    ctx.translate(-130, -120);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    // Preserve thin linework when narrow cards shrink the drawing plane.
    paint(ctx, canvas.parentElement.dataset.draft, Math.max(1, .68 * ratio / scale));
  }

  const resize = new ResizeObserver(entries => entries.forEach(entry => draw(entry.target)));
  const canvases = Array.from(document.querySelectorAll(".panel[data-draft]"), panel => {
    const canvas = document.createElement("canvas");
    canvas.className = "card-draft";
    canvas.setAttribute("aria-hidden", "true");
    panel.prepend(canvas);
    resize.observe(canvas);
    return canvas;
  });
  new MutationObserver(() => canvases.forEach(draw)).observe(root, {
    attributes: true, attributeFilter: ["data-palette", "data-appearance", "data-background"],
  });
})();
