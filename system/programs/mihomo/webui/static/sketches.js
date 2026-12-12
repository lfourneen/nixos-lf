"use strict";

(() => {
  const TAU = Math.PI * 2;
  const root = document.documentElement;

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
      accent: read("--accent", "#fff500"),
    };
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

  new MutationObserver(drawCards).observe(root, {
    attributes: true,
    attributeFilter: ["data-palette", "data-appearance"],
  });
})();
