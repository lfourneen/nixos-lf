"use strict";

(() => {
  const TAU = Math.PI * 2;
  const root = document.documentElement;
  const canvas = document.querySelector(".sketches");
  if (!canvas) return;
  const context = canvas.getContext("2d", {alpha: true});
  if (!context) return;
  const stage = canvas.closest(".vessel-stage") || canvas;

  function randomSeed() {
    if (window.crypto && typeof window.crypto.getRandomValues === "function") {
      return window.crypto.getRandomValues(new Uint32Array(1))[0];
    }
    return (Date.now() ^ Math.floor(Math.random() * 0xffffffff)) >>> 0;
  }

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

  function readStyle() {
    const style = getComputedStyle(root);
    const read = (variable, fallback) => style.getPropertyValue(variable).trim() || fallback;
    return {
      line: read("--sketch-line", "#33423c"),
      soft: read("--sketch-soft", "#4b5b54"),
      base: read("--panel", "#f2f2ec"),
      ink: read("--ink", "#101110"),
      accent: read("--accent", "#fff500"),
      error: read("--error-accent", "#9a3429"),
    };
  }

  function between(random, min, max) {
    return min + (max - min) * random();
  }

  function makeOccupancy() {
    const boxes = [];
    return {
      add(box) { boxes.push(box); },
      fits(box, gap = 4) {
        const x = box.x - gap;
        const y = box.y - gap;
        const right = box.x + box.w + gap;
        const bottom = box.y + box.h + gap;
        return !boxes.some((item) =>
          x < item.x + item.w && right > item.x && y < item.y + item.h && bottom > item.y);
      },
      place(box, gap = 4) {
        if (!this.fits(box, gap)) return false;
        boxes.push(box);
        return true;
      },
    };
  }

  function domBox(selector, padding = 8) {
    const element = document.querySelector(selector);
    if (!element) return null;
    const rect = element.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) return null;
    const base = stage.getBoundingClientRect();
    return {
      x: rect.left - base.left - padding,
      y: rect.top - base.top - padding,
      w: rect.width + padding * 2,
      h: rect.height + padding * 2,
    };
  }

  function textWidth(ctx, text) {
    ctx.save();
    ctx.font = '9px "IBM Plex Mono", ui-monospace, monospace';
    const width = ctx.measureText(text).width;
    ctx.restore();
    return width;
  }

  function placeText(ctx, occupancy, text, x, y, width, height) {
    const textW = textWidth(ctx, text) + 2;
    const candidates = [[0, 0], [0, 14], [0, -14], [22, 0], [-22, 0], [0, 28], [0, -28], [36, 0], [-36, 0]];
    for (const [dx, dy] of candidates) {
      const box = {x: x + dx, y: y + dy, w: textW, h: 11};
      if (box.x < 4 || box.y < 4 || box.x + box.w > width - 4 || box.y + box.h > height - 4) continue;
      if (occupancy.place(box, 3)) {
        label(ctx, text, box.x, box.y);
        return true;
      }
    }
    return false;
  }

  function tryGlyph(ctx, occupancy, glyph, random, x, y, scale, alpha, style, width, height) {
    const half = 15 * scale;
    const box = {x: x - half, y: y - half, w: half * 2, h: half * 2};
    if (box.x < 0 || box.y < 0 || box.x + box.w > width || box.y + box.h > height) return false;
    if (!occupancy.place(box, 4)) return false;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(random() * TAU);
    ctx.scale(scale, scale);
    ctx.globalAlpha = alpha;
    ctx.strokeStyle = random() < .35 ? style.soft : style.line;
    ctx.fillStyle = ctx.strokeStyle;
    ctx.lineWidth = .9;
    glyph(ctx, random);
    ctx.restore();
    return true;
  }

  function line(ctx, x1, y1, x2, y2) {
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.stroke();
  }

  function path(ctx, points, closed = true) {
    ctx.beginPath();
    points.forEach(([x, y], index) => {
      if (index === 0) ctx.moveTo(x, y);
      else ctx.lineTo(x, y);
    });
    if (closed) ctx.closePath();
    ctx.stroke();
  }

  function circle(ctx, x, y, radius) {
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, TAU);
    ctx.stroke();
  }

  function dot(ctx, x, y, radius) {
    ctx.beginPath();
    ctx.arc(x, y, radius, 0, TAU);
    ctx.fill();
  }

  function arrow(ctx, x, y, dx, dy) {
    const length = Math.hypot(dx, dy) || 1;
    const ux = dx / length;
    const uy = dy / length;
    line(ctx, x, y, x + ux * 8 + uy * 3, y + uy * 8 - ux * 3);
    line(ctx, x, y, x + ux * 8 - uy * 3, y + uy * 8 + ux * 3);
  }

  function dimension(ctx, x1, y1, x2, y2, label) {
    line(ctx, x1, y1, x2, y2);
    line(ctx, x1, y1, x1 + (x1 === x2 ? -4 : 0), y1 + (y1 === y2 ? -4 : 0));
    line(ctx, x2, y2, x2 + (x1 === x2 ? 4 : 0), y2 + (y1 === y2 ? 4 : 0));
    arrow(ctx, x1, y1, x2 - x1, y2 - y1);
    arrow(ctx, x2, y2, x1 - x2, y1 - y2);
    if (!label) return;
    const cx = (x1 + x2) / 2;
    const cy = (y1 + y2) / 2;
    ctx.save();
    ctx.font = '9px "IBM Plex Mono", ui-monospace, monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "bottom";
    ctx.fillText(label, cx, cy - 4);
    ctx.restore();
  }

  function hatch(ctx, x, y, width, height, gap = 7, angle = Math.PI / 4) {
    ctx.save();
    ctx.beginPath();
    ctx.rect(x, y, width, height);
    ctx.clip();
    ctx.translate(x + width / 2, y + height / 2);
    ctx.rotate(angle);
    const span = Math.max(width, height);
    for (let offset = -span; offset <= span; offset += gap) {
      line(ctx, offset, -span, offset, span);
    }
    ctx.restore();
  }

  function gear(ctx, x, y, radius, teeth) {
    const points = [];
    for (let index = 0; index < teeth * 2; index += 1) {
      const angle = index / (teeth * 2) * TAU;
      const r = index % 2 === 0 ? radius : radius * .82;
      points.push([x + Math.cos(angle) * r, y + Math.sin(angle) * r]);
    }
    path(ctx, points);
    circle(ctx, x, y, radius * .62);
    circle(ctx, x, y, radius * .26);
  }

  function boltRing(ctx, x, y, radius, count) {
    circle(ctx, x, y, radius);
    for (let index = 0; index < count; index += 1) {
      const angle = index / count * TAU;
      circle(ctx, x + Math.cos(angle) * radius * .58, y + Math.sin(angle) * radius * .58, radius * .07);
    }
  }

  function label(ctx, text, x, y) {
    ctx.save();
    ctx.font = '9px "IBM Plex Mono", ui-monospace, monospace';
    ctx.textAlign = "left";
    ctx.textBaseline = "top";
    ctx.fillText(text, x, y);
    ctx.restore();
  }

  function mechAxis(x1, y1, x2, y2) {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const length = Math.hypot(dx, dy) || 1;
    const ux = dx / length;
    const uy = dy / length;
    return {length: length, ux: ux, uy: uy, nx: -uy, ny: ux};
  }

  function mechLink(ctx, x1, y1, x2, y2, w1, w2) {
    const axis = mechAxis(x1, y1, x2, y2);
    path(ctx, [
      [x1 + axis.nx * w1, y1 + axis.ny * w1],
      [x2 + axis.nx * w2, y2 + axis.ny * w2],
      [x2 - axis.nx * w2, y2 - axis.ny * w2],
      [x1 - axis.nx * w1, y1 - axis.ny * w1]
    ]);
    line(ctx,
      x1 + axis.ux * axis.length * .16, y1 + axis.uy * axis.length * .16,
      x1 + axis.ux * axis.length * .84, y1 + axis.uy * axis.length * .84);
  }

  function mechRibs(ctx, x1, y1, x2, y2, half, count) {
    const axis = mechAxis(x1, y1, x2, y2);
    for (let index = 0; index < count; index += 1) {
      const t = count === 1 ? .5 : .28 + index / (count - 1) * .44;
      const cx = x1 + axis.ux * axis.length * t;
      const cy = y1 + axis.uy * axis.length * t;
      const h = half * (1 - t * .16);
      line(ctx, cx + axis.nx * h, cy + axis.ny * h, cx - axis.nx * h, cy - axis.ny * h);
    }
  }

  function mechPiston(ctx, x1, y1, x2, y2, half) {
    const axis = mechAxis(x1, y1, x2, y2);
    const mid = .54;
    const mx = x1 + axis.ux * axis.length * mid;
    const my = y1 + axis.uy * axis.length * mid;
    line(ctx, x1 + axis.nx * half, y1 + axis.ny * half, mx + axis.nx * half, my + axis.ny * half);
    line(ctx, x1 - axis.nx * half, y1 - axis.ny * half, mx - axis.nx * half, my - axis.ny * half);
    line(ctx, mx + axis.nx * half, my + axis.ny * half, mx - axis.nx * half, my - axis.ny * half);
    line(ctx, mx + axis.nx * half * .36, my + axis.ny * half * .36,
      x2 + axis.nx * half * .36, y2 + axis.ny * half * .36);
    line(ctx, mx - axis.nx * half * .36, my - axis.ny * half * .36,
      x2 - axis.nx * half * .36, y2 - axis.ny * half * .36);
    circle(ctx, x1, y1, half * 1.05);
    circle(ctx, x2, y2, half * .85);
    dot(ctx, x1, y1, .7);
    dot(ctx, x2, y2, .7);
  }

  function mechCable(ctx, x1, y1, cx, cy, x2, y2) {
    ctx.save();
    ctx.setLineDash([4, 3]);
    ctx.beginPath();
    ctx.moveTo(x1, y1);
    ctx.quadraticCurveTo(cx, cy, x2, y2);
    ctx.stroke();
    ctx.restore();
  }

  function drawMecha(ctx, rng, style) {
    const crest = 6 + rng() * 5;
    const lift = rng() * 2.5;
    const vents = 3 + Math.floor(rng() * 2);
    const servo = String(3 + Math.floor(rng() * 7)).padStart(2, "0");
    const curl = .85 + rng() * .3;
    ctx.lineWidth = 1.05;

    // Neck and shoulder actuators sit behind the shell.
    for (const side of [-1, 1]) {
      mechPiston(ctx, side * 13, -80, side * 19, -62, 2.1);
      mechPiston(ctx, side * 25, -49, side * 47, -58 + lift, 2.3);
    }

    // Torso shell from clavicle to waist.
    path(ctx, [
      [-20, -45], [-35, -41], [-45, -25], [-47, -6], [-40, 8],
      [-30, 16], [-25, 28], [-23, 47], [-12, 55], [12, 55],
      [23, 47], [25, 28], [30, 16], [40, 8], [47, -6],
      [45, -25], [35, -41], [20, -45]
    ]);
    line(ctx, -20, -42, -28, -31);
    line(ctx, 20, -42, 28, -31);
    line(ctx, -34, -38, -41, -24);
    line(ctx, 34, -38, 41, -24);
    line(ctx, -47, -6, -37, 2);
    line(ctx, 47, -6, 37, 2);
    line(ctx, -30, 16, -36, 25);
    line(ctx, 30, 16, 36, 25);

    // Cockpit and chest core.
    path(ctx, [[-17, -33], [17, -33], [21, -15], [15, 4], [-15, 4], [-21, -15]]);
    path(ctx, [[-12, -29], [12, -29], [15, -16], [10, -1], [-10, -1], [-15, -16]]);
    line(ctx, -12, -21, 12, -21);
    line(ctx, -10, -11, 10, -11);
    line(ctx, 0, -29, 0, -21);
    ctx.save();
    ctx.fillStyle = style.accent;
    ctx.globalAlpha = .45;
    ctx.fillRect(-5, -17, 10, 4);
    ctx.restore();

    // Intake vents and rib hatching on both flanks.
    for (const side of [-1, 1]) {
      path(ctx, [[side * 27, -38], [side * 40, -34], [side * 39, -16], [side * 28, -19]]);
      for (let index = 0; index < vents; index += 1) {
        const y = -33 + index * 14 / Math.max(1, vents - 1);
        line(ctx, side * 29.5, y, side * 37.5, y + 1.2);
      }
      hatch(ctx, side > 0 ? 36 : -46, -26, 10, 19, 4, Math.PI / 4);
    }

    // Abdominal stack.
    path(ctx, [[-17, 8], [17, 8], [15, 40], [-15, 40]]);
    for (let index = 0; index < 3; index += 1) {
      line(ctx, -13, 17 + index * 8, 13, 17 + index * 8);
    }
    line(ctx, 0, 8, 0, 12);
    for (const side of [-1, 1]) {
      circle(ctx, side * 12, 45, 1.5);
      line(ctx, side * 23, 28, side * 27, 43);
    }

    // Arms: upper arm, elbow, forearm, wrist and three-finger claw.
    for (const side of [-1, 1]) {
      const s = side;
      mechLink(ctx, s * 61, -10, s * 74, 28, 12.5, 10.5);
      mechRibs(ctx, s * 61, -10, s * 74, 28, 10.5, 2);
      mechLink(ctx, s * 74, 30, s * 78, 71, 11.5, 9.5);
      mechRibs(ctx, s * 74, 30, s * 78, 71, 10, 2);
      line(ctx, s * 84, 33, s * 86, 67);
      circle(ctx, s * 74, 28, 11);
      circle(ctx, s * 74, 28, 5);
      dot(ctx, s * 74, 28, 1.6);
      circle(ctx, s * 78, 74, 9.5);
      circle(ctx, s * 78, 74, 4);
      path(ctx, [[s * 67, 77], [s * 87, 77], [s * 89, 88], [s * 77, 96], [s * 65, 88]]);
      line(ctx, s * 69, 83, s * 85, 83);
      for (let finger = -1; finger <= 1; finger += 1) {
        const bx = s * (77 + finger * 9.5);
        const mx = s * (77 + finger * 7);
        const my = 100 + Math.abs(finger) * 1.2;
        const tx = s * (77 + finger * 4.6 + finger * curl * 1.5);
        const ty = 106 + Math.abs(finger) * .4;
        mechLink(ctx, bx, 92, mx, my, 3, 2.1);
        circle(ctx, mx, my, 1.9);
        mechLink(ctx, mx, my, tx, ty, 2.1, 1);
      }
    }
    line(ctx, -14, -45, -17, -33);
    line(ctx, 14, -45, 17, -33);

    // Pauldrons, bearings and exposed arm rams.
    for (const side of [-1, 1]) {
      const s = side;
      path(ctx, [
        [s * 25, -50 - lift], [s * 46, -58 - lift], [s * 71, -52 - lift],
        [s * 86, -34 - lift], [s * 86, -14], [s * 79, 3],
        [s * 60, 5], [s * 43, -1], [s * 30, -16]
      ]);
      path(ctx, [
        [s * 31, -46 - lift], [s * 47, -52 - lift], [s * 68, -47 - lift],
        [s * 80, -33 - lift], [s * 79, -17], [s * 73, -2],
        [s * 61, 0], [s * 48, -7], [s * 37, -19]
      ]);
      hatch(ctx, s > 0 ? 63 : -85, -18 - lift, 21, 11, 4.5, Math.PI / 4);
      circle(ctx, s * 45, -51 - lift, 1.6);
      circle(ctx, s * 77, -30 - lift, 2);
      circle(ctx, s * 66, -10, 1.4);
      circle(ctx, s * 61, -10, 10.5);
      circle(ctx, s * 61, -10, 4.5);
      dot(ctx, s * 61, -10, 1.5);
      mechPiston(ctx, s * 84, -6, s * 85, 45, 2.4);
      line(ctx, s * 85, 45, s * 79, 45);
    }

    // Collar and neck, then the helmet.
    path(ctx, [[-11, -82], [-8, -64], [8, -64], [11, -82]]);
    line(ctx, -9, -75, 9, -75);
    line(ctx, -8.5, -69, 8.5, -69);
    hatch(ctx, -8, -80, 16, 9, 3, Math.PI / 2);
    path(ctx, [
      [-24, -67], [-32, -61], [-30, -49], [-21, -44],
      [21, -44], [30, -49], [32, -61], [24, -67]
    ]);
    path(ctx, [
      [-19, -62], [19, -62], [24, -54], [18, -47],
      [-18, -47], [-24, -54]
    ]);
    circle(ctx, 0, -55, 6);
    circle(ctx, 0, -55, 2.4);
    for (const side of [-1, 1]) {
      circle(ctx, side * 27, -54, 1.6);
      line(ctx, side * 20, -49, side * 25, -52);
    }

    path(ctx, [
      [-12, -133], [12, -133], [22, -126], [27, -112], [28, -96],
      [21, -84], [12, -79], [-12, -79], [-21, -84], [-28, -96],
      [-27, -112], [-22, -126]
    ]);
    path(ctx, [[-7, -132], [-5, -136 - crest], [5, -136 - crest], [7, -132]]);
    line(ctx, 0, -136 - crest + 1, 0, -132);
    line(ctx, 0, -132, 0, -116);
    line(ctx, -15, -128, -17, -119);
    line(ctx, 15, -128, 17, -119);
    line(ctx, -21, -119, 21, -119);
    path(ctx, [[-23, -116], [23, -116], [20, -102], [11, -98], [-11, -98], [-20, -102]]);
    line(ctx, -14, -108, 14, -108);
    line(ctx, -9, -108, -9, -100);
    line(ctx, 9, -108, 9, -100);
    ctx.save();
    ctx.fillStyle = style.accent;
    ctx.globalAlpha = .5;
    ctx.fillRect(-17, -113, 6, 2.5);
    ctx.restore();
    line(ctx, -22, -99, -24, -93);
    line(ctx, 22, -99, 24, -93);
    for (let x = -8; x <= 8; x += 5) {
      line(ctx, x, -93, x * .82, -84);
    }
    line(ctx, -11, -89, 11, -89);
    for (const side of [-1, 1]) {
      line(ctx, side * 21, -108, side * 25, -108);
      circle(ctx, side * 27, -107, 6.5);
      circle(ctx, side * 27, -107, 2.5);
      dot(ctx, side * 27, -107, .8);
    }
    line(ctx, 24, -124, 29, -134 - lift);
    circle(ctx, 29.5, -135 - lift, 1.3);

    // Dimensions and service tag.
    dimension(ctx, -92, 110, 92, 110, "MECHA / FRAME 07");
    dimension(ctx, -100, -140, -100, 88, "");
    line(ctx, 91, 52, 84, 46);
    label(ctx, "P-" + (20 + Math.floor(rng() * 8)), 92, 48);
    label(ctx, "SERVO " + servo, -96, 114);
  }

  function drawArm(ctx, rng, style) {
    const elbowLift = rng() * 4;
    const reach = 80 + rng() * 6;
    const grip = .9 + rng() * .3;
    const hyd = 18 + Math.floor(rng() * 8);
    ctx.lineWidth = 1.05;

    // Base bracket, pedestal and mounting flange.
    path(ctx, [[-38, 58], [38, 58], [50, 80], [38, 96], [-38, 96], [-50, 80]]);
    path(ctx, [[-28, 64], [28, 64], [34, 77], [26, 87], [-26, 87], [-34, 77]]);
    hatch(ctx, -27, 68, 54, 15, 5, Math.PI / 3);
    line(ctx, -50, 80, 50, 80);
    path(ctx, [[-38, 96], [-29, 96], [-29, 101], [-44, 101]]);
    path(ctx, [[38, 96], [29, 96], [29, 101], [44, 101]]);
    line(ctx, -44, 101, -29, 101);
    line(ctx, 44, 101, 29, 101);
    for (const x of [-42, -24, 24, 42]) {
      circle(ctx, x, 86, 1.8);
      dot(ctx, x, 86, .65);
    }
    path(ctx, [[-20, 64], [-14, 46], [14, 46], [20, 64]]);
    line(ctx, -10, 64, -7, 46);
    line(ctx, 10, 64, 7, 46);
    line(ctx, -20, 58, 20, 58);

    // Shoulder bearing.
    boltRing(ctx, 0, 36, 24, 8);
    circle(ctx, 0, 36, 14);
    circle(ctx, 0, 36, 6);
    dot(ctx, 0, 36, 2);
    line(ctx, -31, 62, -13, 48);
    line(ctx, 31, 62, 13, 48);

    const ex = 54;
    const ey = -16 - elbowLift;
    const wx = reach;
    const wy = -70;
    const fore = mechAxis(ex, ey, wx, wy);

    // Boom ram from the base to the upper arm, and its service cable.
    const upper = mechAxis(0, 36, ex, ey);
    const ramTopX = ex * .8 + upper.nx * 12.5;
    const ramTopY = 36 + (ey - 36) * .8 + upper.ny * 12.5;
    mechPiston(ctx, 31, 74, ramTopX, ramTopY, 4);
    line(ctx, 31, 74, 24, 71);
    line(ctx, ramTopX, ramTopY, ramTopX + upper.ux * 7, ramTopY + upper.uy * 7);
    ctx.save();
    ctx.strokeStyle = style.soft;
    ctx.lineWidth = .85;
    mechCable(ctx, 14, 64, 84, 26, 52, -8);
    ctx.restore();

    // Upper arm.
    mechLink(ctx, 0, 36, ex, ey, 15, 12);
    mechRibs(ctx, 0, 36, ex, ey, 13, 2);
    line(ctx, upper.nx * -6, 36 + upper.ny * -6, ex + upper.nx * -5, ey + upper.ny * -5);

    // Elbow bearing.
    circle(ctx, ex, ey, 17);
    circle(ctx, ex, ey, 7);
    dot(ctx, ex, ey, 2);
    for (let index = 0; index < 4; index += 1) {
      const angle = index / 4 * Math.PI * 2 + Math.PI / 4;
      circle(ctx, ex + Math.cos(angle) * 12, ey + Math.sin(angle) * 12, 1.3);
    }

    // Forearm casing.
    mechLink(ctx, ex, ey, wx, wy, 12.5, 10);
    mechRibs(ctx, ex, ey, wx, wy, 10.5, 2);
    line(ctx, ex + fore.nx * 8, ey + fore.ny * 8, wx + fore.nx * 7, wy + fore.ny * 7);

    // Wrist bearing and palm.
    circle(ctx, wx, wy, 12);
    circle(ctx, wx, wy, 5);
    dot(ctx, wx, wy, 1.7);
    const baseX = wx + fore.ux * 8;
    const baseY = wy + fore.uy * 8;
    const palmX = wx + fore.ux * 27;
    const palmY = wy + fore.uy * 27;
    mechLink(ctx, wx, wy, baseX, baseY, 8.5, 9.5);
    mechLink(ctx, baseX, baseY, palmX, palmY, 10.5, 11.5);
    line(ctx, palmX + fore.nx * 11.5, palmY + fore.ny * 11.5,
      palmX - fore.nx * 11.5, palmY - fore.ny * 11.5);

    // Short wrist ram and its brackets.
    const ramAX = wx + fore.nx * 13;
    const ramAY = wy + fore.ny * 13;
    const ramBX = palmX + fore.nx * 10;
    const ramBY = palmY + fore.ny * 10;
    mechPiston(ctx, ramAX, ramAY, ramBX, ramBY, 2.3);
    line(ctx, ramAX, ramAY, wx + fore.nx * 8, wy + fore.ny * 8);
    line(ctx, ramBX, ramBY, palmX + fore.nx * 7, palmY + fore.ny * 7);

    // Three-finger gripper.
    const baseAngle = Math.atan2(fore.uy, fore.ux);
    for (let finger = -1; finger <= 1; finger += 1) {
      const bx = palmX + fore.nx * finger * 11;
      const by = palmY + fore.ny * finger * 11;
      const angle = baseAngle + finger * .22;
      const x1 = bx + Math.cos(angle) * (16 + grip * 2);
      const y1 = by + Math.sin(angle) * (16 + grip * 2);
      const bend = angle - finger * .58;
      const x2 = x1 + Math.cos(bend) * 12.5;
      const y2 = y1 + Math.sin(bend) * 12.5;
      mechLink(ctx, bx, by, x1, y1, 4.2, 2.8);
      circle(ctx, x1, y1, 2.5);
      mechLink(ctx, x1, y1, x2, y2, 2.8, 1.1);
      line(ctx, x2 - fore.nx * 3, y2 - fore.ny * 3, x2 + fore.nx * 3, y2 + fore.ny * 3);
    }

    // Dimensioning and service labels.
    dimension(ctx, -58, -126, -58, 90, "");
    dimension(ctx, -54, 112, 122, 112, "");
    label(ctx, "MANIPULATOR / A-2", -54, 116);
    label(ctx, "HYD. " + hyd + " MPa", 58, 96);
    ctx.save();
    ctx.fillStyle = style.accent;
    ctx.globalAlpha = .4;
    ctx.fillRect(-3, 32, 6, 4);
    ctx.restore();
  }

  function drawDrive(ctx, rng, style) {
    ctx.lineWidth = 1.05;
    gear(ctx, -4, 0, 54 + rng() * 7, 17);
    gear(ctx, 72, 29, 25 + rng() * 4, 11);
    circle(ctx, -4, 0, 13);
    circle(ctx, -4, 0, 6);
    for (let index = 0; index < 6; index += 1) {
      const angle = index / 6 * TAU;
      circle(ctx, -4 + Math.cos(angle) * 33, Math.sin(angle) * 33, 4);
    }
    ctx.setLineDash([5, 5]);
    line(ctx, -92, 0, 116, 0);
    line(ctx, -4, -85, -4, 82);
    line(ctx, 72, 29, 72, -36);
    ctx.setLineDash([]);
    path(ctx, [[-86, 48], [-54, 48], [-46, 82], [-91, 82]]);
    circle(ctx, -70, 82, 11);
    circle(ctx, -70, 82, 5);
    hatch(ctx, -86, 48, 40, 34, 6, Math.PI / 4);
    path(ctx, [[-88, -61], [-52, -61], [-46, -85], [-94, -85]]);
    line(ctx, -81, -61, -81, -85);
    line(ctx, -70, -61, -70, -85);
    line(ctx, -59, -61, -59, -85);
    dimension(ctx, -90, 106, 100, 106, "DRIVE TRAIN / R-4");
    dimension(ctx, 122, -57, 122, 84, "");
    label(ctx, "RATIO 4:1", -90, 120);
    ctx.save();
    ctx.fillStyle = style.accent;
    ctx.globalAlpha = .4;
    ctx.fillRect(68, 23, 8, 5);
    ctx.restore();
  }

  function drawFrame(ctx, rng) {
    ctx.lineWidth = 1.05;
    path(ctx, [[-72, -100], [72, -100], [72, 100], [-72, 100]]);
    for (let index = 1; index < 4; index += 1) {
      const x = -72 + index * 36;
      line(ctx, x, -100, x, 100);
    }
    for (let index = 1; index < 5; index += 1) {
      const y = -100 + index * 40;
      line(ctx, -72, y, 72, y);
    }
    for (let index = 0; index < 4; index += 1) {
      const x = -72 + index * 36;
      const y = -100 + (index % 2) * 80;
      line(ctx, x, y, x + 36, y + (index % 2 === 0 ? 40 : -40));
      line(ctx, x, y + (index % 2 === 0 ? 40 : -40), x + 36, y + (index % 2 === 0 ? 40 : -40));
    }
    for (const [x, y] of [[-72, -100], [72, -100], [72, 100], [-72, 100], [0, -60], [0, 60]]) {
      circle(ctx, x, y, 5);
      line(ctx, x - 7, y, x + 7, y);
      line(ctx, x, y - 7, x, y + 7);
    }
    path(ctx, [[98, -42], [128, -42], [128, 42], [98, 42]]);
    line(ctx, 98, -42, 84, -24);
    line(ctx, 98, 42, 84, 24);
    line(ctx, 128, -42, 142, -24);
    line(ctx, 128, 42, 142, 24);
    hatch(ctx, 102, -34, 20, 68, 6, Math.PI / 3);
    dimension(ctx, -80, 115, 142, 115, "FRAME / 12");
    dimension(ctx, 156, -100, 156, 100, "");
    label(ctx, String(1 + Math.floor(rng() * 9)).padStart(2, "0") + " / 03", -72, 122);
  }


  function drawBuilding(ctx, rng, style, x, y, width, height, angle, alpha) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.globalAlpha = alpha * .58;
    ctx.fillStyle = style.soft;
    ctx.fillRect(-width / 2 + 3, -height / 2 + 3, width, height);
    ctx.globalAlpha = alpha;
    ctx.fillStyle = style.base;
    ctx.fillRect(-width / 2, -height / 2, width, height);
    ctx.globalAlpha = alpha * 1.15;
    ctx.strokeStyle = style.line;
    ctx.lineWidth = .9;
    ctx.strokeRect(-width / 2, -height / 2, width, height);
    ctx.globalAlpha = alpha * .42;
    const ribs = Math.max(2, Math.floor(width / 7));
    for (let index = 1; index < ribs; index += 1) {
      const rx = -width / 2 + index / ribs * width;
      line(ctx, rx, -height / 2 + 2, rx, height / 2 - 2);
    }
    line(ctx, -width / 2 + 3, 0, width / 2 - 3, 0);
    if (rng() < .55) {
      ctx.globalAlpha = alpha * .55;
      ctx.fillStyle = style.line;
      ctx.fillRect(-width / 2 + 3, -height / 2 + 3, 3, 3);
      ctx.fillRect(width / 2 - 6, height / 2 - 6, 3, 3);
    }
    ctx.restore();
  }


  function structureBase(ctx, style, width, height, alpha) {
    ctx.globalAlpha = alpha * .55;
    ctx.fillStyle = style.soft;
    ctx.fillRect(-width / 2 + 3, -height / 2 + 3, width, height);
    ctx.globalAlpha = alpha;
    ctx.fillStyle = style.base;
    ctx.fillRect(-width / 2, -height / 2, width, height);
    ctx.globalAlpha = Math.min(1, alpha * 1.15);
    ctx.strokeStyle = style.line;
    ctx.lineWidth = .9;
    ctx.strokeRect(-width / 2, -height / 2, width, height);
  }

  function drawWarehouse(ctx, rng, style, width, height, alpha) {
    const hw = width / 2;
    const hh = height / 2;
    structureBase(ctx, style, width, height, alpha);
    ctx.globalAlpha = alpha * .38;
    const bays = Math.max(2, Math.round(width / 9));
    for (let index = 1; index < bays; index += 1) {
      const x = -hw + index / bays * width;
      line(ctx, x, -hh + 2, x, hh - 2);
    }
    ctx.globalAlpha = alpha * .55;
    const doors = Math.max(2, Math.round(width / 12));
    for (let index = 0; index < doors; index += 1) {
      const x = -hw + (index + .5) / doors * width;
      ctx.strokeRect(x - 3, hh - 3, 6, 2);
      line(ctx, x, hh - 5, x, hh - 1);
    }
    ctx.globalAlpha = alpha * .5;
    for (let index = 0; index < 2; index += 1) {
      const x = -hw + (index + .7) / 3 * width;
      circle(ctx, x, -hh + 5, 2.5);
      line(ctx, x - 3, -hh + 5, x + 3, -hh + 5);
    }
    hatch(ctx, hw - 12, -hh + 3, 8, 7, 3, Math.PI / 3);
    ctx.globalAlpha = alpha * .55;
    ctx.fillStyle = style.accent;
    ctx.fillRect(-2, hh - 5, 4, 2);
  }

  function drawOffice(ctx, rng, style, width, height, alpha) {
    const hw = width / 2;
    const hh = height / 2;
    const wing = width * .64;
    ctx.globalAlpha = alpha * .55;
    ctx.fillStyle = style.soft;
    ctx.fillRect(-hw + 3, -hh + 3, width, height);
    ctx.globalAlpha = alpha;
    ctx.fillStyle = style.base;
    ctx.beginPath();
    ctx.moveTo(-hw, -hh);
    ctx.lineTo(hw, -hh);
    ctx.lineTo(hw, -hh + height * .62);
    ctx.lineTo(-hw + wing, -hh + height * .62);
    ctx.lineTo(-hw + wing, hh);
    ctx.lineTo(-hw, hh);
    ctx.closePath();
    ctx.fill();
    ctx.stroke();
    ctx.globalAlpha = alpha * .35;
    for (let index = 1; index < 5; index += 1) {
      const y = -hh + index / 5 * height * .55;
      line(ctx, -hw + 3, y, hw - 3, y);
    }
    for (let index = 1; index < 4; index += 1) {
      const x = -hw + index / 4 * wing;
      line(ctx, x, -hh + 3, x, hh - 3);
    }
    ctx.globalAlpha = alpha * .5;
    circle(ctx, hw - 8, -hh + 7, 3);
    circle(ctx, hw - 16, -hh + 7, 2);
    hatch(ctx, -hw + wing + 3, -hh + 2, 8, 6, 3, Math.PI / 4);
  }

  function drawTankFarm(ctx, rng, style, width, height, alpha) {
    const radius = Math.min(width, height) * .2;
    const positions = [[-width * .22, 0], [width * .22, 0], [0, height * .24]];
    ctx.globalAlpha = alpha * .5;
    ctx.strokeStyle = style.soft;
    line(ctx, positions[0][0], positions[0][1], positions[1][0], positions[1][1]);
    line(ctx, positions[1][0], positions[1][1], positions[2][0], positions[2][1]);
    for (const [x, y] of positions) {
      drawTank(ctx, rng, style, x, y, radius, alpha);
    }
    ctx.globalAlpha = alpha * .32;
    ctx.strokeStyle = style.line;
    for (const [x, y] of positions) {
      line(ctx, x - radius - 4, y, x - radius - 8, y);
      line(ctx, x + radius + 4, y, x + radius + 8, y);
    }
    ctx.globalAlpha = alpha * .5;
    ctx.fillStyle = style.accent;
    ctx.fillRect(-2, height * .42, 4, 2);
  }

  function drawSilo(ctx, rng, style, width, height, alpha) {
    const radius = Math.min(width, height) * .22;
    for (const [x, y] of [[-width * .22, 0], [width * .18, -height * .12], [0, height * .22]]) {
      drawTank(ctx, rng, style, x, y, radius, alpha);
    }
    ctx.globalAlpha = alpha * .42;
    ctx.strokeStyle = style.line;
    line(ctx, -width * .45, height * .33, width * .4, height * .33);
    for (let index = 0; index < 4; index += 1) {
      const x = -width * .4 + index * width * .2;
      line(ctx, x, height * .28, x, height * .38);
    }
    ctx.globalAlpha = alpha * .3;
    hatch(ctx, width * .28, -height * .45, width * .2, height * .2, 3, Math.PI / 3);
  }

  function drawSubstation(ctx, rng, style, width, height, alpha) {
    const hw = width / 2;
    const hh = height / 2;
    ctx.globalAlpha = alpha * .55;
    ctx.strokeStyle = style.soft;
    ctx.setLineDash([3, 4]);
    ctx.strokeRect(-hw, -hh, width, height);
    ctx.setLineDash([]);
    ctx.globalAlpha = alpha * .55;
    ctx.strokeStyle = style.line;
    for (const [x, y] of [[-hw + 10, -hh + 10], [hw - 10, -hh + 10], [-hw + 10, hh - 10], [hw - 10, hh - 10]]) {
      circle(ctx, x, y, 2);
    }
    for (const [x, y] of [[-hw * .35, 0], [hw * .25, 0]]) {
      ctx.globalAlpha = alpha * .55;
      ctx.fillStyle = style.base;
      ctx.fillRect(x - 7, y - 7, 14, 14);
      ctx.strokeRect(x - 7, y - 7, 14, 14);
      circle(ctx, x, y, 4);
      circle(ctx, x, y, 2);
    }
    ctx.globalAlpha = alpha * .4;
    line(ctx, -hw * .35, 0, hw * .25, 0);
    line(ctx, -hw * .35, -4, -hw * .35, 4);
    line(ctx, hw * .25, -4, hw * .25, 4);
  }

  function drawTower(ctx, rng, style, width, height, alpha) {
    const hw = width / 2;
    const hh = height / 2;
    structureBase(ctx, style, width, height, alpha);
    ctx.globalAlpha = alpha * .5;
    circle(ctx, 0, 0, Math.min(width, height) * .34);
    circle(ctx, 0, 0, Math.min(width, height) * .18);
    line(ctx, -hw + 3, 0, hw - 3, 0);
    line(ctx, 0, -hh + 3, 0, hh - 3);
    ctx.globalAlpha = alpha * .55;
    ctx.fillStyle = style.accent;
    ctx.fillRect(-1.5, -1.5, 3, 3);
    hatch(ctx, -hw + 4, hh - 10, 7, 7, 3, Math.PI / 3);
  }

  function drawStructure(ctx, rng, style, x, y, width, height, angle, alpha, type) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    if (type === "office") drawOffice(ctx, rng, style, width, height, alpha);
    else if (type === "tanks") drawTankFarm(ctx, rng, style, width, height, alpha);
    else if (type === "silo") drawSilo(ctx, rng, style, width, height, alpha);
    else if (type === "power") drawSubstation(ctx, rng, style, width, height, alpha);
    else if (type === "tower") drawTower(ctx, rng, style, width, height, alpha);
    else drawWarehouse(ctx, rng, style, width, height, alpha);
    ctx.restore();
  }

  function drawTank(ctx, rng, style, x, y, radius, alpha) {
    ctx.save();
    ctx.translate(x, y);
    ctx.globalAlpha = alpha;
    ctx.fillStyle = style.base;
    circle(ctx, 0, 0, radius);
    ctx.fill();
    ctx.strokeStyle = style.line;
    circle(ctx, 0, 0, radius);
    circle(ctx, 0, 0, radius * .72);
    circle(ctx, 0, 0, radius * .24);
    ctx.globalAlpha = alpha * .45;
    for (let index = 0; index < 8; index += 1) {
      const angle = index / 8 * TAU;
      line(ctx, Math.cos(angle) * radius * .72, Math.sin(angle) * radius * .72,
        Math.cos(angle) * radius, Math.sin(angle) * radius);
    }
    ctx.restore();
  }

  function distanceToRiver(x, y, river) {
    if (!river) return Infinity;
    let best = Infinity;
    for (const [px, py] of river.points) {
      best = Math.min(best, Math.hypot(x - px, y - py));
    }
    return best;
  }

  function terrainBuildable(terrain, river, x, y, radius, width, height) {
    if (!terrain) return true;
    const nx = x / width;
    const ny = y / height;
    const gradient = terrain.gradientAt(nx, ny);
    if (gradient.slope > 2.4) return false;
    const elevation = terrain.heightAt(nx, ny);
    for (let index = 0; index < terrain.count; index += 1) {
      if (Math.abs(elevation - terrain.level(index)) < .004) return false;
    }
    if (distanceToRiver(x, y, river) < river.half + radius + 12) return false;
    return true;
  }

  function candidateGrid(width, height, rng, terrain, river, columns, rows) {
    const points = [];
    for (let row = 0; row < rows; row += 1) {
      for (let column = 0; column < columns; column += 1) {
        const x = (column + .18 + rng() * .64) / columns * width;
        const y = (row + .18 + rng() * .64) / rows * height;
        if (x < 70 || x > width - 70 || y < 70 || y > height - 70) continue;
        if (terrainBuildable(terrain, river, x, y, 30, width, height)) {
          points.push({x, y});
        }
      }
    }
    return points;
  }

  function shuffled(list, rng) {
    const result = list.slice();
    for (let index = result.length - 1; index > 0; index -= 1) {
      const swap = Math.floor(rng() * (index + 1));
      [result[index], result[swap]] = [result[swap], result[index]];
    }
    return result;
  }

  function drawErrorZones(ctx, width, height, occupancy, style, random) {
    const target = width < 700 ? 1 : 2;
    let placed = 0;
    for (let attempt = 0; attempt < 20 && placed < target; attempt += 1) {
      const zoneW = 100 + random() * 70;
      const zoneH = 58 + random() * 34;
      const side = random() < .6;
      const x = side
        ? (random() < .5 ? 40 + random() * Math.max(1, width * .12) : width - zoneW - 40 - random() * Math.max(1, width * .12))
        : 70 + random() * Math.max(1, width - zoneW - 140);
      const y = 80 + random() * Math.max(1, height - zoneH - 150);
      const box = {x, y, w: zoneW, h: zoneH};
      if (!occupancy.fits(box, 12)) continue;
      ctx.save();
      ctx.globalAlpha = .24;
      ctx.strokeStyle = style.error;
      ctx.lineWidth = 1;
      ctx.setLineDash([5, 6]);
      ctx.strokeRect(x, y, zoneW, zoneH);
      ctx.setLineDash([]);
      ctx.globalAlpha = .12;
      ctx.beginPath();
      ctx.moveTo(x, y + zoneH);
      ctx.lineTo(x + zoneW, y);
      ctx.moveTo(x, y);
      ctx.lineTo(x + zoneW, y + zoneH);
      ctx.stroke();
      ctx.globalAlpha = .5;
      ctx.fillStyle = style.error;
      ctx.font = '8px "IBM Plex Mono", ui-monospace, monospace';
      ctx.textAlign = "left";
      ctx.textBaseline = "top";
      ctx.fillText("ERROR / RESTRICTED AIRSPACE", x + 6, y + 6);
      ctx.restore();
      occupancy.add(box);
      placed += 1;
    }
  }

  function drawSite(ctx, rng, style, scale, kind) {
    ctx.save();
    ctx.scale(scale, scale);
    ctx.globalAlpha = .32;
    ctx.strokeStyle = style.soft;
    ctx.setLineDash([3, 7]);
    line(ctx, -128, 34, 128, -6);
    ctx.setLineDash([]);
    ctx.globalAlpha = .42;
    ctx.strokeStyle = style.line;
    line(ctx, -125, 41, 125, 1);
    line(ctx, -125, 46, 125, 6);
    line(ctx, -125, 43.5, 125, 3.5);

    const count = 2 + Math.floor(rng() * 2);
    const lots = makeOccupancy();
    const candidates = [
      {x: -42, y: 8, w: 38, h: 24, type: "works"},
      {x: 42, y: -2, w: 30, h: 20, type: "office"},
      {x: 4, y: 33, w: 38, h: 24, type: "tanks"},
      {x: -42, y: -28, w: 28, h: 20, type: "power"},
    ];
    const order = shuffled(candidates, rng);
    let placed = 0;
    for (const candidate of order) {
      if (placed >= count) break;
      const type = kind === "tanks" ? (rng() < .7 ? "tanks" : "silo")
        : kind === "office" ? (rng() < .7 ? "office" : "works")
          : kind === "power" ? (rng() < .7 ? "power" : "tower")
            : (rng() < .7 ? "works" : (rng() < .5 ? "office" : "silo"));
      const width = candidate.w + rng() * 8;
      const height = candidate.h + rng() * 5;
      const box = {x: candidate.x - width / 2, y: candidate.y - height / 2, w: width, h: height};
      if (!lots.place(box, 5)) continue;
      drawStructure(ctx, rng, style, candidate.x, candidate.y, width, height,
        rng() < .7 ? 0 : Math.PI / 2, between(rng, .68, .8), type);
      placed += 1;
    }
    ctx.globalAlpha = .46;
    ctx.fillStyle = style.line;
    label(ctx, kind.toUpperCase() + " / SITE " + String(1 + Math.floor(rng() * 20)).padStart(2, "0"), -58, 96);
    ctx.globalAlpha = .32;
    label(ctx, String(Math.round(200 + rng() * 900)) + " m", -58, 108);
    ctx.restore();
  }

  function placeStructures(ctx, width, height, rng, style, terrain, river, occupancy, count) {
    const candidates = shuffled(candidateGrid(width, height, rng, terrain, river, 8, 5), rng);
    const types = ["works", "office", "tanks", "silo", "power", "tower"];
    const anchors = [];
    let placed = 0;
    for (const candidate of candidates) {
      if (placed >= count) break;
      const type = types[Math.floor(rng() * types.length)];
      const w = 16 + rng() * 18;
      const h = 12 + rng() * 14;
      const size = Math.max(w, h) + 8;
      if (!terrainBuildable(terrain, river, candidate.x, candidate.y, size / 2, width, height)) continue;
      if (!occupancy.place({x: candidate.x - size / 2, y: candidate.y - size / 2, w: size, h: size}, 7)) continue;
      drawStructure(ctx, rng, style, candidate.x, candidate.y, w, h, rng() < .7 ? 0 : Math.PI / 2,
        between(rng, .58, .72), type);
      anchors.push({x: candidate.x, y: candidate.y, type});
      placed += 1;
    }
    return anchors;
  }

  function smoothPath(ctx, points) {
    if (points.length < 2) return;
    ctx.beginPath();
    ctx.moveTo(points[0][0], points[0][1]);
    for (let index = 1; index < points.length - 1; index += 1) {
      const x = (points[index][0] + points[index + 1][0]) / 2;
      const y = (points[index][1] + points[index + 1][1]) / 2;
      ctx.quadraticCurveTo(points[index][0], points[index][1], x, y);
    }
    const last = points[points.length - 1];
    ctx.lineTo(last[0], last[1]);
  }

  function buildRiverPath(terrain, width, height) {
    const cols = 72;
    const rows = 44;
    const heights = Array.from({length: cols + 1}, () => new Float32Array(rows + 1));
    for (let x = 0; x <= cols; x += 1) {
      for (let y = 0; y <= rows; y += 1) {
        heights[x][y] = terrain.heightAt(x / cols, y / rows);
      }
    }
    let previous = new Float32Array(rows + 1);
    for (let y = 0; y <= rows; y += 1) previous[y] = heights[0][y] * 1.1;
    const back = Array.from({length: cols + 1}, () => new Int16Array(rows + 1));
    for (let x = 1; x <= cols; x += 1) {
      const current = new Float32Array(rows + 1);
      for (let y = 0; y <= rows; y += 1) {
        let best = Infinity;
        let bestY = y;
        const low = Math.max(0, y - 7);
        const high = Math.min(rows, y + 7);
        for (let py = low; py <= high; py += 1) {
          const cost = previous[py] + Math.abs(y - py) * .045;
          if (cost < best) {
            best = cost;
            bestY = py;
          }
        }
        current[y] = best + heights[x][y] * 1.1;
        back[x][y] = bestY;
      }
      previous = current;
    }
    let endY = Math.round(rows * .5);
    let endCost = Infinity;
    for (let y = 3; y <= rows - 3; y += 1) {
      if (previous[y] < endCost) {
        endCost = previous[y];
        endY = y;
      }
    }
    const points = [];
    let y = endY;
    for (let x = cols; x >= 0; x -= 1) {
      points.push([x / cols * width, y / rows * height]);
      if (x > 0) y = back[x][y];
    }
    points.reverse();
    // Three-point smoothing keeps the channel readable at map scale.
    for (let pass = 0; pass < 2; pass += 1) {
      for (let index = 1; index < points.length - 1; index += 1) {
        points[index][1] = (points[index - 1][1] + points[index][1] * 2 + points[index + 1][1]) / 4;
      }
    }
    return points;
  }

  function drawRiver(ctx, width, height, rng, style, terrain) {
    const points = buildRiverPath(terrain, width, height);
    const half = between(rng, 4, 8);
    const banks = [[], []];
    for (let index = 0; index < points.length; index += 1) {
      const [x, y] = points[index];
      const prev = points[Math.max(0, index - 1)];
      const next = points[Math.min(points.length - 1, index + 1)];
      const tx = next[0] - prev[0];
      const ty = next[1] - prev[1];
      const length = Math.hypot(tx, ty) || 1;
      const nx = -ty / length * half;
      const ny = tx / length * half;
      banks[0].push([x + nx, y + ny]);
      banks[1].push([x - nx, y - ny]);
    }
    ctx.save();
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.strokeStyle = style.base;
    ctx.globalAlpha = .48;
    ctx.lineWidth = half * 2;
    smoothPath(ctx, points);
    ctx.stroke();
    ctx.globalAlpha = .42;
    ctx.strokeStyle = style.line;
    ctx.lineWidth = 1;
    smoothPath(ctx, banks[0]);
    ctx.stroke();
    smoothPath(ctx, banks[1]);
    ctx.stroke();
    ctx.globalAlpha = .2;
    for (let index = 1; index < points.length - 1; index += 4) {
      const [x, y] = points[index];
      const prev = points[index - 1];
      const next = points[index + 1];
      const tx = next[0] - prev[0];
      const ty = next[1] - prev[1];
      const length = Math.hypot(tx, ty) || 1;
      line(ctx, x - tx / length * 3, y - ty / length * 3,
        x + tx / length * 5, y + ty / length * 5);
    }
    ctx.restore();
    const labelIndex = Math.max(1, Math.round(points.length * .28));
    const labelPoint = points[labelIndex];
    return {
      points,
      half,
      label: {
        text: "RIVER " + String(1 + Math.floor(rng() * 9)).padStart(2, "0"),
        x: labelPoint[0] + 10,
        y: labelPoint[1] - half - 12,
      },
    };
  }

  function drawBridge(ctx, river, width, height, rng, style) {
    const index = Math.max(2, Math.min(river.points.length - 3,
      Math.round(river.points.length * (.35 + rng() * .3))));
    const point = river.points[index];
    const prev = river.points[index - 1];
    const next = river.points[index + 1];
    const tx = next[0] - prev[0];
    const ty = next[1] - prev[1];
    const length = Math.hypot(tx, ty) || 1;
    const nx = -ty / length;
    const ny = tx / length;
    const span = river.half + 16;
    ctx.save();
    ctx.translate(point[0], point[1]);
    ctx.rotate(Math.atan2(ny, nx));
    ctx.globalAlpha = .34;
    ctx.strokeStyle = style.line;
    ctx.lineWidth = .9;
    for (const offset of [-3.5, 3.5]) {
      line(ctx, -span, offset, span, offset);
    }
    for (const edge of [-river.half - 4, river.half + 4]) {
      line(ctx, edge, -7, edge, 7);
      line(ctx, edge - 2, -7, edge - 2, 7);
    }
    ctx.globalAlpha = .2;
    for (let offset = -span + 8; offset < span; offset += 8) {
      line(ctx, offset, -3.5, offset, 3.5);
    }
    ctx.restore();
    return {
      x: point[0],
      y: point[1],
      label: {
        text: "BRIDGE " + String(1 + Math.floor(rng() * 20)).padStart(2, "0"),
        x: point[0] + 14,
        y: point[1] - span - 10,
      },
    };
  }

  function glyphHatch(ctx, rng) {
    const size = 10 + rng() * 8;
    path(ctx, [[-size, -size], [size, -size], [size, size], [-size, size]]);
    hatch(ctx, -size, -size, size * 2, size * 2, 5, Math.PI / 4);
  }

  function glyphDimension(ctx) {
    dimension(ctx, -14, 0, 14, 0, "");
    line(ctx, -14, -5, -14, 5);
    line(ctx, 14, -5, 14, 5);
  }

  function glyphCross(ctx) {
    line(ctx, -7, 0, 7, 0);
    line(ctx, 0, -7, 0, 7);
    circle(ctx, 0, 0, 3.5);
  }

  function glyphPeak(ctx) {
    path(ctx, [[-7, 5], [7, 5], [0, -7]]);
    line(ctx, 0, -7, 0, 5);
    line(ctx, -3, 1, 3, 1);
  }

  function glyphTown(ctx) {
    path(ctx, [[-6, -6], [6, -6], [6, 6], [-6, 6]]);
    circle(ctx, 0, 0, 3);
    line(ctx, -10, 0, 10, 0);
    line(ctx, 0, -10, 0, 10);
  }

  function glyphBridge(ctx) {
    line(ctx, -10, -4, 10, -4);
    line(ctx, -10, 4, 10, 4);
    for (let index = -8; index <= 8; index += 4) {
      line(ctx, index, -4, index, 4);
    }
    line(ctx, -13, 0, 13, 0);
  }

  function glyphRail(ctx) {
    line(ctx, -12, 0, 12, 0);
    for (let index = -10; index <= 10; index += 4) {
      line(ctx, index - 1.5, -4, index + 1.5, 4);
    }
  }

  function glyphTower(ctx) {
    line(ctx, -7, 7, 0, -7);
    line(ctx, 7, 7, 0, -7);
    line(ctx, -4, 2, 4, 2);
    line(ctx, -2, -2, 2, -2);
    line(ctx, -7, 7, 7, 7);
  }

  function glyphTree(ctx) {
    path(ctx, [[-4, 4], [0, -4], [4, 4]]);
    line(ctx, 0, 4, 0, 8);
  }

  function glyphWater(ctx) {
    for (let index = -1; index <= 1; index += 1) {
      ctx.beginPath();
      ctx.moveTo(-10, index * 4);
      ctx.quadraticCurveTo(-5, index * 4 - 3, 0, index * 4);
      ctx.quadraticCurveTo(5, index * 4 + 3, 10, index * 4);
      ctx.stroke();
    }
  }

  function glyphNorth(ctx) {
    line(ctx, 0, 10, 0, -10);
    line(ctx, 0, -10, -4, -3);
    line(ctx, 0, -10, 4, -3);
    circle(ctx, 0, 0, 5);
  }

  function glyphCulvert(ctx) {
    circle(ctx, 0, 0, 5);
    circle(ctx, 0, 0, 2);
    line(ctx, -9, 0, -5, 0);
    line(ctx, 5, 0, 9, 0);
  }

  const glyphs = [glyphHatch, glyphDimension, glyphCross, glyphPeak, glyphTown, glyphBridge,
    glyphRail, glyphTower, glyphTree, glyphWater, glyphNorth, glyphCulvert];
  function createLayer(width, height, ratio, seed, style) {
    const layer = document.createElement("canvas");
    layer.width = Math.max(1, Math.ceil(width * ratio));
    layer.height = Math.max(1, Math.ceil(height * ratio));
    const ctx = layer.getContext("2d");
    if (!ctx) return layer;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.strokeStyle = style.line;
    ctx.fillStyle = style.line;
    const random = mulberry32(seed);
    const between = (min, max) => min + (max - min) * random();
    const terrain = window.MIHOMO_TERRAIN;
    const occupancy = makeOccupancy();
    for (const selector of [".draft-title", ".draft-notes", ".ghost-word"]) {
      const box = domBox(selector, selector === ".ghost-word" ? 10 : 26);
      if (box) occupancy.add(box);
    }
    const radar = window.MIHOMO_RADAR;
    const radarScale = radar ? radar.scale : Math.min(1, Math.max(.85, height / 1200)) * .5;
    const radarX = radar ? radar.x : width * .56;
    const radarBase = radar ? radar.base : height - 20;
    occupancy.add({
      x: radarX - 86 * radarScale,
      y: radarBase - 146 * radarScale,
      w: 162 * radarScale,
      h: 152 * radarScale,
    });
    for (const box of window.MIHOMO_CONTOUR_LABELS || []) occupancy.add(box);

    // Long plotted datums cross the sheet before the figures are placed.
    ctx.globalAlpha = .12;
    for (let index = 0; index < 5; index += 1) {
      const y = between(.12, .88) * height;
      const inset = between(.02, .16) * width;
      ctx.setLineDash([between(3, 8), between(9, 20)]);
      line(ctx, inset, y, width - between(10, 70), y + between(-8, 8));
    }
    ctx.setLineDash([]);

    // Map furniture: rivers, a bridge and the survey labels that frame the sheet.
    const river = drawRiver(ctx, width, height, random, style, terrain);
    const bridge = drawBridge(ctx, river, width, height, random, style);
    const dimensionLabels = [];

    // Edge rulers, dimensions and small assemblies stay visible in the gutters.
    ctx.strokeStyle = style.line;
    ctx.fillStyle = style.line;
    ctx.lineWidth = .8;
    ctx.globalAlpha = .28;
    for (let y = 0; y < height; y += 24) {
      const long = y % 96 === 0;
      line(ctx, 0, y, long ? 11 : 5, y);
      line(ctx, width - (long ? 11 : 5), y, width, y);
    }
    for (let x = 0; x < width; x += 24) {
      const long = x % 96 === 0;
      line(ctx, x, height - (long ? 11 : 5), x, height);
    }
    ctx.globalAlpha = .32;
    for (const x of [18, width - 18]) {
      const top = between(.18, .3) * height;
      const bottom = between(.7, .88) * height;
      dimension(ctx, x, top, x, bottom, "");
      dimensionLabels.push([
        String(Math.round(between(1200, 4800))),
        x + (x < width / 2 ? 5 : -34),
        (top + bottom) / 2,
      ]);
    }
    ctx.globalAlpha = .28;
    hatch(ctx, 4, height * .55, 18, 42, 4, Math.PI / 3);
    hatch(ctx, width - 22, height * .36, 18, 42, 4, Math.PI / 3);

    const siteKinds = ["works", "tanks", "office", "power"];
    const siteCandidates = shuffled(candidateGrid(width, height, random, terrain, river, 6, 4), random);
    const siteScale = width < 700 ? .72 : .88;
    const desiredSites = width < 700 ? 2 : 3;
    const siteAnchors = [];
    let siteCount = 0;
    for (const candidate of siteCandidates) {
      if (siteCount >= desiredSites) break;
      const reachX = 138 * siteScale;
      const reachY = 110 * siteScale;
      const siteBox = {x: candidate.x - reachX, y: candidate.y - reachY, w: reachX * 2, h: reachY * 2};
      if (siteBox.x < 6 || siteBox.y < 6 || siteBox.x + siteBox.w > width - 6
        || siteBox.y + siteBox.h > height - 6) continue;
      if (!terrainBuildable(terrain, river, candidate.x, candidate.y, 74, width, height)) continue;
      if (!occupancy.fits(siteBox, 7)) continue;
      const kind = siteKinds[Math.floor(random() * siteKinds.length)];
      ctx.save();
      ctx.translate(candidate.x, candidate.y);
      ctx.rotate((random() - .5) * .08);
      ctx.globalAlpha = .82;
      drawSite(ctx, random, style, siteScale, kind);
      ctx.restore();
      occupancy.add(siteBox);
      siteAnchors.push({x: candidate.x, y: candidate.y, kind});
      siteCount += 1;
    }
    const structures = placeStructures(ctx, width, height, random, style, terrain, river, occupancy,
      width < 700 ? 5 : 10);

    drawErrorZones(ctx, width, height, occupancy, style, random);

    let highest = {x: .5, y: .5, value: -Infinity};
    if (terrain) {
      for (let row = 0; row <= 12; row += 1) {
        for (let column = 0; column <= 16; column += 1) {
          const value = terrain.heightAt(column / 16, row / 12);
          if (value > highest.value) highest = {x: column / 16, y: row / 12, value};
        }
      }
    }
    const siteAnchor = siteAnchors[0] || {x: width * .42, y: height * .42};
    const siteAnchor2 = siteAnchors[1] || siteAnchor;
    const structureAnchor = structures[0] || {x: width * .62, y: height * .58};
    const structureAnchor2 = structures[1] || structureAnchor;
    const riverPoint = river.points[Math.round(river.points.length * .6)];
    const riverPoint2 = river.points[Math.round(river.points.length * .78)];
    const sector = String.fromCharCode(65 + Math.floor(random() * 8)) + "-" + String(1 + Math.floor(random() * 9)).padStart(2, "0");
    const labels = [];
    const addLabel = (text, x, y) => labels.push([text, x, y]);
    addLabel("SECTOR " + sector, width * .13, height * .18);
    addLabel("GRID " + String(Math.round(100 + random() * 800)) + " / " + String(Math.round(100 + random() * 800)), width * .1, height * .86);
    addLabel("SURVEY 1:2000", width * .6, height * .48);
    if (highest.value > -Infinity) {
      const elevation = Math.round(240 + Math.max(0, Math.min(1, (highest.value + .68) / 1.35)) * 360);
      addLabel("ELEV " + String(elevation).padStart(3, "0"), highest.x * width + 10, highest.y * height - 16);
    }
    addLabel("WATER " + String(1 + Math.floor(random() * 12)).padStart(2, "0"), riverPoint[0] + 12, riverPoint[1] + 14);
    addLabel("CULVERT " + String(1 + Math.floor(random() * 20)).padStart(2, "0"), riverPoint2[0] + 10, riverPoint2[1] - 16);
    addLabel("PAD " + String(1 + Math.floor(random() * 20)).padStart(2, "0"), siteAnchor.x + 24, siteAnchor.y + 20);
    addLabel("DATUM " + String(1 + Math.floor(random() * 20)).padStart(2, "0"), siteAnchor2.x - 36, siteAnchor2.y - 18);
    addLabel("ACCESS " + String(1 + Math.floor(random() * 9)), structureAnchor.x + 12, structureAnchor.y + 16);
    addLabel("BORE " + String(1 + Math.floor(random() * 30)).padStart(2, "0"), structureAnchor2.x - 30, structureAnchor2.y + 16);
    addLabel("TEST " + String(Math.round(100 + random() * 800)), structureAnchor.x - 30, structureAnchor.y - 18);
    addLabel(river.label.text, river.label.x, river.label.y);
    addLabel(bridge.label.text, bridge.label.x, bridge.label.y);
    for (const [text, x, y] of dimensionLabels) addLabel(text, x, y);
    for (const [text, x, y] of labels) {
      ctx.globalAlpha = .27;
      ctx.fillStyle = style.line;
      placeText(ctx, occupancy, text, x, y, width, height);
    }

    // Symbols fill the gaps around the text, with a hard total cap of 24.
    let glyphTotal = 0;
    const glyphBudget = 24;
    const randomGlyphs = width < 700 ? 8 : 16;
    for (let index = 0; index < randomGlyphs && glyphTotal < randomGlyphs; index += 1) {
      const glyph = glyphs[Math.floor(random() * glyphs.length)];
      const scale = between(.45, 1.45);
      const alpha = between(.16, .3);
      for (let attempt = 0; attempt < 12; attempt += 1) {
        const band = random();
        let x;
        let y;
        if (band < .42) {
          x = random() < .5 ? random() * width * .15 : width - random() * width * .15;
          y = random() * height;
        } else if (band < .68) {
          x = random() * width;
          y = height - random() * height * .14;
        } else {
          x = random() * width;
          y = random() * height;
        }
        if (tryGlyph(ctx, occupancy, glyph, random, x, y, scale, alpha, style, width, height)) {
          glyphTotal += 1;
          break;
        }
      }
    }

    const edgeCount = width < 700 ? 3 : 4;
    for (let index = 0; index < edgeCount && glyphTotal < glyphBudget; index += 1) {
      const glyph = glyphs[Math.floor(random() * glyphs.length)];
      const scale = between(.7, 1.5);
      const alpha = between(.2, .34);
      for (let attempt = 0; attempt < 6; attempt += 1) {
        const right = random() < .5;
        const x = right ? width - between(8, 44) : between(8, 44);
        const y = between(.08, .92) * height;
        if (tryGlyph(ctx, occupancy, glyph, random, x, y, scale, alpha, style, width, height)) {
          glyphTotal += 1;
          break;
        }
      }
    }

    const bottomCount = width < 700 ? 2 : 4;
    for (let index = 0; index < bottomCount && glyphTotal < glyphBudget; index += 1) {
      const glyph = glyphs[Math.floor(random() * glyphs.length)];
      const scale = between(.7, 1.3);
      const alpha = between(.18, .3);
      for (let attempt = 0; attempt < 6; attempt += 1) {
        const x = between(.04, .96) * width;
        const y = height - between(8, 42);
        if (tryGlyph(ctx, occupancy, glyph, random, x, y, scale, alpha, style, width, height)) {
          glyphTotal += 1;
          break;
        }
      }
    }

    // A few tiny accent registration marks keep the sheet tied to the theme.
    ctx.save();
    ctx.fillStyle = style.accent;
    ctx.globalAlpha = .34;
    for (let index = 0; index < 3; index += 1) {
      const x = between(.04, .96) * width;
      const y = between(.2, .94) * height;
      ctx.fillRect(x, y, 3, 3);
    }
    ctx.restore();
    ctx.globalAlpha = 1;
    return layer;
  }


  const cardSeeds = new WeakMap();
  const cardPanels = Array.from(document.querySelectorAll("[data-draft]"));

  function drawCard(panel) {
    let canvas = panel.querySelector(":scope > .card-draft");
    if (!canvas) {
      canvas = document.createElement("canvas");
      canvas.className = "card-draft";
      canvas.setAttribute("aria-hidden", "true");
      panel.prepend(canvas);
    }
    const rect = panel.getBoundingClientRect();
    if (rect.width < 180 || rect.height < 76) return;
    let cardSeed = cardSeeds.get(panel);
    if (cardSeed === undefined) {
      cardSeed = randomSeed();
      cardSeeds.set(panel, cardSeed);
    }
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(rect.width * ratio);
    canvas.height = Math.ceil(rect.height * ratio);
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
    ctx.clearRect(0, 0, rect.width, rect.height);
    const style = readStyle();
    const kind = panel.dataset.draft;
    const figure = kind === "arm" ? drawArm
      : kind === "drive" ? drawDrive
        : kind === "frame" ? drawFrame : drawMecha;
    const random = mulberry32(cardSeed);
    const scale = Math.min(rect.width / 560, rect.height / 255)
      * (kind === "arm" ? .92 : .84);
    ctx.save();
    ctx.translate(rect.width * .76, rect.height * .55);
    ctx.scale(scale, scale);
    ctx.globalAlpha = .3;
    ctx.strokeStyle = style.line;
    ctx.fillStyle = style.line;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    figure(ctx, random, style);
    ctx.restore();
  }

  function drawCards() {
    for (const panel of cardPanels) drawCard(panel);
  }

  for (const panel of cardPanels) {
    drawCard(panel);
    new ResizeObserver(() => drawCard(panel)).observe(panel);
  }

  let width = 0;
  let height = 0;
  let ratio = 1;
  let layer = null;
  let seed = randomSeed();

  function render() {
    const rect = stage.getBoundingClientRect();
    width = Math.max(0, rect.width);
    height = Math.max(0, rect.height);
    if (width < 1 || height < 1) return;
    ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(width * ratio);
    canvas.height = Math.ceil(height * ratio);
    layer = createLayer(width, height, ratio, seed, readStyle());
    context.setTransform(1, 0, 0, 1, 0, 0);
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.drawImage(layer, 0, 0);
    drawCards();
  }

  new ResizeObserver(render).observe(canvas);
  new MutationObserver(render).observe(root, {
    attributes: true,
    attributeFilter: ["data-palette", "data-appearance"],
  });
  render();
})();
