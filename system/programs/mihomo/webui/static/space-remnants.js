import {TAU, createSphere, fractal, glow, noiseFrom, randomFrom} from "./space-render.js";

const SHADOW_RADIUS = .234;
const CRITICAL_IMPACT = Math.sqrt(27);
const MIN_IMPACT = .04;
const INNER_DISK = 6;
const OUTER_DISK = 28;
const DISK_ROWS = 154;
const DISK_STEPS = 1024;
const STAR_RADIUS = .126;

const clamp = (x) => Math.max(0, Math.min(1, x));
const lerp = (a, b, t) => a + (b - a) * t;
const fade = (x) => {
  const t = clamp(x);
  return t * t * (3 - 2 * t);
};

function gasDensity(seed) {
  const noise = noiseFrom(seed);
  const density = new Float32Array(DISK_ROWS * DISK_STEPS);
  const omega = new Float32Array(DISK_ROWS);
  for (let row = 0; row < DISK_ROWS; row += 1) {
    const radius = lerp(INNER_DISK, OUTER_DISK, row / (DISK_ROWS - 1));
    const distance = radius / INNER_DISK;
    const phase = 3.4 * Math.log(distance);
    omega[row] = 1.365 / (TAU * distance ** 1.5);
    for (let col = 0; col < DISK_STEPS; col += 1) {
      const angle = col / DISK_STEPS * TAU + phase;
      const x = Math.cos(angle);
      const y = Math.sin(angle);
      const billows = fractal(noise, x * 2.9, y * 2.9, distance * 3.2, 4);
      const twist = (billows - .5) * 2.4;
      const ribbons = fractal(noise, x * 8.1, y * 8.1, distance * 12 + twist, 3);
      const lanes = noise(x * 17, y * 17, distance * 24 + twist);
      const grain = noise(x * 43, y * 43, distance * 51);
      const gas = clamp(.46 * billows + .57 * ribbons + .19 * lanes + .09 * grain - .12);
      density[row * DISK_STEPS + col] = .095 + 1.19 * gas ** 1.45;
    }
  }
  return {density, omega};
}

export function photonTable(observer = Infinity) {
  const impactStep = .01;
  const angleStep = .011;
  const impacts = Math.ceil(36 / impactStep);
  const angles = Math.ceil(3 * Math.PI / angleStep) + 2;
  const table = new Float32Array(impacts * angles);
  const escape = new Float32Array(impacts);
  const force = u => u * (3 * u - 1);

  // For a Schwarzschild ray, u = 1/r obeys u'' = 3u² - u with M = 1.
  // Fixing the camera lets us tabulate u independently of the disk material.
  // Reference: https://ebruneton.github.io/black_hole_shader/paper.pdf
  for (let row = Math.floor(MIN_IMPACT / impactStep); row < impacts; row += 1) {
    let u = 1 / observer;
    let v = Math.sqrt(1 / (row * impactStep) ** 2 - u * u * (1 - 2 * u));
    const base = row * angles;
    table[base] = u;
    for (let col = 1; col < angles; col += 1) {
      const a = force(u);
      const b = force(u + .5 * angleStep * v);
      const c = force(u + .5 * angleStep * (v + .5 * angleStep * a));
      const d = force(u + angleStep * (v + .5 * angleStep * b));
      u += angleStep * v + angleStep ** 2 * (a + b + c) / 6;
      v += angleStep * (a + 2 * b + 2 * c + d) / 6;
      if (u <= 0) {
        const previous = table[base + col - 1];
        escape[row] = (col - 1 + previous / (previous - u)) * angleStep;
        break;
      }
      if (u >= .5) {
        // A zero just beyond the horizon would interpolate to a false disk hit.
        table.fill(.5, base + col, base + angles);
        break;
      }
      table[base + col] = u;
    }
  }
  return {table, escape, impacts, angles, impactStep, angleStep};
}

function photonPaths() {
  const {table, impacts, angles, impactStep, angleStep} = photonTable();
  return (impact, angle) => {
    const row = Math.floor(impact / impactStep);
    const sample = angle / angleStep;
    const col = Math.floor(sample);
    if (row + 1 >= impacts || col + 1 >= angles) return null;
    let blend = impact / impactStep - row;
    if (row * impactStep < CRITICAL_IMPACT && (row + 1) * impactStep >= CRITICAL_IMPACT) {
      blend = impact < CRITICAL_IMPACT ? 0 : 1;
    }
    const offset = row * angles + col;
    const before = lerp(table[offset], table[offset + angles], blend);
    const after = lerp(table[offset + 1], table[offset + angles + 1], blend);
    if (before <= 0 || after <= 0) return null;
    const inverseRadius = lerp(before, after, sample - col);
    if (inverseRadius < 1 / OUTER_DISK || inverseRadius > 1 / INNER_DISK) return null;
    return {radius: 1 / inverseRadius, slope: (before - after) / (angleStep * inverseRadius ** 2)};
  };
}

function diskIntersections(path, sinPitch, cosPitch, x, y, weight, hits) {
  if (!weight) return;
  const distance = Math.hypot(x, y);
  const impact = distance * CRITICAL_IMPACT / SHADOW_RADIUS;
  if (impact < MIN_IMPACT) return;
  const dx = x / distance;
  const dy = y / distance;
  const entry = Math.atan2(sinPitch, dy * cosPitch);
  const sinEntry = Math.sin(entry);
  const cosEntry = Math.cos(entry);
  // The near and far intersections sample the same disk. Higher-order images
  // around the photon sphere are thinner than this raster can resolve.
  for (let pass = 0; pass < 2; pass += 1) {
    const ray = path(impact, entry + pass * Math.PI);
    if (!ray) continue;
    const sign = pass ? -1 : 1;
    const {radius, slope} = ray;
    const cosPhi = sign * cosEntry;
    const sinPhi = sign * sinEntry;
    const along = dx * sinPhi;
    const depth = dy * sinPhi * sinPitch + cosPhi * cosPitch;
    const azimuth = Math.atan2(depth, along);
    const rayLength = Math.hypot(radius, slope);
    const radialSlope = -(slope * sinPhi + radius * cosPhi) / rayLength;
    const toward = Math.cos(azimuth) * (dy * radialSlope * sinPitch
      + cosPitch * (radius * sinPhi - slope * cosPhi) / rayLength)
      - Math.sin(azimuth) * dx * radialSlope;
    const speed = 1 / Math.sqrt(radius - 2);
    const shift = Math.sqrt((1 - 2 / radius) * (1 - speed * speed)) / (1 - speed * toward);
    // Fade unresolved near-critical rays while leaving the foreground disk solid.
    const lensCoverage = pass || dy < 0 ? fade((Math.abs(impact - CRITICAL_IMPACT) - .044) / .125) : 1;
    const light = 5.1 * (INNER_DISK / radius) ** 2 * shift ** 2.72 * lensCoverage
      * fade((radius - INNER_DISK) / 1.6) * fade((OUTER_DISK - radius) / 9) * weight;
    const heat = clamp(.86 * (INNER_DISK / radius) ** .82 * shift);
    const q = (radius - INNER_DISK) / (OUTER_DISK - INNER_DISK) * (DISK_ROWS - 1);
    hits.push({
      band: Math.floor(q), fraction: q % 1, angle: (azimuth / TAU + 1) % 1,
      red: light,
      green: light * (.21 + .77 * heat),
      blue: light * (.05 + .87 * heat ** 1.85),
    });
  }
}

function diskImage(pitch) {
  const canvas = document.createElement("canvas");
  const width = canvas.width = 1040;
  const height = canvas.height = 568;
  const left = -1.43;
  const top = -.78;
  const span = -2 * left;
  const step = span / width;
  const context = canvas.getContext("2d");
  const frame = context.createImageData(width, height);
  const bloom = document.createElement("canvas");
  bloom.width = 63;
  bloom.height = 34;
  const bloomContext = bloom.getContext("2d");
  const path = photonPaths();
  const sinPitch = Math.sin(pitch);
  const cosPitch = Math.cos(pitch);
  const pixels = [];
  for (let row = 0; row < height; row += 1) {
    const y = top + (row + .5) * step;
    for (let col = 0; col < width; col += 1) {
      const x = left + (col + .5) * step;
      const hits = [];
      const distance = Math.hypot(x, y);
      if (Math.abs(distance - SHADOW_RADIUS) < step * 2) {
        // Integrate a narrow beam at the edge where the lens changes fastest.
        const spread = .29 * step / distance;
        diskIntersections(path, sinPitch, cosPitch, x * (1 - spread), y * (1 - spread), .5, hits);
        diskIntersections(path, sinPitch, cosPitch, x * (1 + spread), y * (1 + spread), .5, hits);
      } else {
        const edge = Math.min(col, row, width - 1 - col, height - 1 - row);
        diskIntersections(path, sinPitch, cosPitch, x, y, fade(edge / 18), hits);
      }
      if (hits.length) pixels.push({offset: (row * width + col) * 4, hits});
    }
  }

  const read = (density, band, phase) => {
    const offset = band * DISK_STEPS;
    const col = Math.floor(phase);
    return lerp(density[offset + (col & (DISK_STEPS - 1))], density[offset + ((col + 1) & (DISK_STEPS - 1))], phase - col);
  };

  return (target, density, phases) => {
    for (const {offset, hits} of pixels) {
      let red = 0;
      let green = 0;
      let blue = 0;
      for (const {band, fraction, angle, red: r, green: g, blue: b} of hits) {
        const next = Math.min(DISK_ROWS - 1, band + 1);
        const gas = lerp(read(density, band, (angle - phases[band]) * DISK_STEPS),
          read(density, next, (angle - phases[next]) * DISK_STEPS), fraction);
        red += r * gas;
        green += g * gas;
        blue += b * gas;
      }
      frame.data[offset] = 255;
      frame.data[offset + 1] = 255 * green / (red + .0001);
      frame.data[offset + 2] = 255 * blue / (red + .0001);
      frame.data[offset + 3] = 255 * (1 - Math.exp(-red));
    }
    context.putImageData(frame, 0, 0);
    bloomContext.clearRect(0, 0, bloom.width, bloom.height);
    bloomContext.drawImage(canvas, 0, 0, bloom.width, bloom.height);
    target.globalCompositeOperation = "screen";
    target.globalAlpha = .34;
    target.drawImage(bloom, left, top, span, height * step);
    target.globalAlpha = 1;
    target.drawImage(canvas, left, top, span, height * step);
  };
}

function blackHole(seed) {
  const random = randomFrom(seed ^ 0x411953ab);
  const tilt = -.075 - .07 * random();
  const disk = diskImage(.106 + .031 * random());
  const {density, omega} = gasDensity(seed);
  const phases = new Float32Array(DISK_ROWS);
  return (ctx, time) => {
    ctx.save();
    ctx.rotate(tilt);
    for (let row = 0; row < DISK_ROWS; row += 1) phases[row] = time * omega[row] % 1;
    glow(ctx, .06, .005, 1.05, "103 48 23", .17);
    ctx.beginPath();
    ctx.arc(0, 0, SHADOW_RADIUS, 0, TAU);
    ctx.fillStyle = "#010104";
    ctx.fill();
    disk(ctx, density, phases);
    ctx.restore();
  };
}

function cross(a, b) {
  return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
}

function unit(vector) {
  const length = Math.hypot(...vector);
  return vector.map(value => value / length);
}

function along(a, b, x, y) {
  return [a[0] * x + b[0] * y, a[1] * x + b[1] * y, a[2] * x + b[2] * y];
}

function stroke(ctx, a, b, width, color, alpha) {
  ctx.lineWidth = width;
  ctx.strokeStyle = `rgb(${color} / ${alpha})`;
  ctx.beginPath();
  ctx.moveTo(a[0], a[1]);
  ctx.lineTo(b[0], b[1]);
  ctx.stroke();
}

function neutronStar(seed) {
  const random = randomFrom(seed);
  const noise = noiseFrom(seed ^ 0x1a7f2566);
  const pole = unit([-.44 - random() * .13, -.80, .28]);
  const equator = unit(cross([0, 0, 1], pole));
  const sidereal = cross(pole, equator);
  const precession = .45 + random() * .13;
  const start = random() * TAU;
  const angularSpeed = 1.17;
  const particles = Array.from({length: 124}, () => ({
    start: random(),
    angle: random() * TAU,
    spread: Math.sqrt(random()),
    energy: random(),
    rate: .65 + random() * .8,
  }));
  const plasma = document.createElement("canvas");
  plasma.width = plasma.height = 36;
  glow(plasma.getContext("2d"), 18, 18, 18, "110 170 255", .9);
  const star = createSphere({
    resolution: 340,
    tilt: Math.atan2(-pole[0], pole[1]),
    pitch: Math.asin(pole[2]),
    emissive: true,
    sample(x, y, z) {
      const plate = fractal(noise, x * 5, y * 5, z * 5, 3);
      const grains = noise(x * 36, y * 36, z * 36);
      const arc = Math.pow(.5 + .5 * Math.sin((x + .45 * z) * 11 + plate * 19), 5);
      const field = clamp(plate * .75 + grains * .13 + arc * .21);
      return [78 + 162 * field, 122 + 129 * field, 188 + 67 * field];
    },
  });

  function magneticAxis(time) {
    const phase = start + time * angularSpeed;
    const tilted = along(equator, sidereal, Math.cos(phase), Math.sin(phase));
    return along(pole, tilted, Math.cos(precession), Math.sin(precession));
  }

  function drawWind(ctx, time, front) {
    ctx.save();
    for (let i = 0; i < 54; i += 1) {
      const {start, angle, energy, rate} = particles[i];
      const progress = (start + time * .13 * rate) % 1;
      const radius = .18 + .69 * progress;
      const theta = angle + time * .21;
      const mid = along(equator, sidereal, Math.cos(theta), Math.sin(theta));
      if ((mid[2] > 0) !== front) continue;
      const color = i % 3 ? "119 149 239" : "197 109 163";
      const strength = .29 * energy * Math.sin(progress * Math.PI);
      const span = (.19 + energy * .23) * (1.2 - progress * .4);
      const begin = along(equator, sidereal, radius * Math.cos(theta - span / 2), radius * Math.sin(theta - span / 2));
      const end = along(equator, sidereal, radius * Math.cos(theta + span / 2), radius * Math.sin(theta + span / 2));
      const tail = ctx.createLinearGradient(begin[0], begin[1], end[0], end[1]);
      tail.addColorStop(0, `rgb(${color} / 0)`);
      tail.addColorStop(.45, `rgb(${color} / ${strength})`);
      tail.addColorStop(1, `rgb(${color} / 0)`);
      ctx.strokeStyle = tail;
      ctx.beginPath();
      for (let segment = 0; segment <= 11; segment += 1) {
        const a = theta + (segment / 11 - .5) * span;
        const distorted = radius + .008 * Math.cos(a * 7 + theta * 3 + progress * 4);
        const point = along(equator, sidereal, distorted * Math.cos(a), distorted * Math.sin(a));
        if (!segment) ctx.moveTo(point[0], point[1]);
        else ctx.lineTo(point[0], point[1]);
      }
      ctx.globalAlpha = .29;
      ctx.lineWidth = .008 + energy * .013;
      ctx.stroke();
      ctx.globalAlpha = .79;
      ctx.lineWidth = .001 + energy * .0027;
      ctx.stroke();
    }
    ctx.restore();
  }

  function drawField(ctx, time, magnetic) {
    const a = unit(cross(pole, magnetic));
    const b = cross(magnetic, a);
    for (let i = 0; i < 10; i += 1) {
      const {energy, start: offset, rate} = particles[i + 30];
      const angle = TAU * i / 10;
      const plane = along(a, b, Math.cos(angle), Math.sin(angle));
      const radius = .26 + energy * .26;
      const foot = Math.asin(Math.sqrt(STAR_RADIUS / radius));
      const length = Math.PI - 2 * foot;
      const point = (theta) => {
        const s = Math.sin(theta);
        const r = radius * s * s;
        return along(magnetic, plane, r * Math.cos(theta), r * s);
      };
      ctx.lineWidth = .0014;
      ctx.strokeStyle = `rgb(150 168 255 / ${.038 + energy * .10})`;
      ctx.beginPath();
      for (let j = 0; j <= 30; j += 1) {
        const [x, y] = point(foot + length * j / 30);
        if (!j) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.stroke();
      const theta = foot + ((offset + time * .42 * rate) % 1) * length;
      if (theta < Math.PI - foot - .07) {
        stroke(ctx, point(theta), point(theta + .063), .0031, "168 213 255", .29 + energy * .28);
      }
    }
  }

  function jetPoint(time, distance, sign) {
    const emitted = magneticAxis(time - (distance - STAR_RADIUS) * .51);
    return emitted.map(value => value * sign * distance);
  }

  function drawJet(ctx, time, sign, axis) {
    const base = jetPoint(time, STAR_RADIUS * .96, sign);
    const length = 1.33;
    const tip = jetPoint(time, length, sign);
    if (Math.hypot(base[0] - tip[0], base[1] - tip[1]) < .023) return;

    ctx.save();
    const gradient = ctx.createLinearGradient(base[0], base[1], tip[0], tip[1]);
    const beam = .88 + .12 * Math.sin(time * 2.57 + sign);
    const towardViewer = Math.max(0, sign * axis[2]);
    gradient.addColorStop(0, `rgb(174 218 255 / ${beam * (.42 + .34 * towardViewer)})`);
    gradient.addColorStop(.16, `rgb(95 178 246 / ${beam * .30})`);
    gradient.addColorStop(.52, "rgb(78 119 226 / .10)");
    gradient.addColorStop(.81, "rgb(74 106 226 / .026)");
    gradient.addColorStop(1, "rgb(72 94 217 / 0)");
    const knots = [];
    for (let i = 0; i <= 16; i += 1) {
      const progress = i / 16;
      const distance = lerp(STAR_RADIUS, length, progress);
      const [x, y] = jetPoint(time, distance, sign);
      const across = Math.atan2(y, x) + Math.PI / 2;
      const spread = (.008 + progress * .046) * (.8 + .2 * Math.sin(11 * progress + time));
      knots.push({x, y, dx: Math.cos(across) * spread, dy: Math.sin(across) * spread});
    }
    ctx.fillStyle = gradient;
    // Nested contours taper the glow across each volume instead of drawing a hard-edged ribbon.
    for (const [width, opacity] of [[2.1, .14], [1.2, .24], [.68, .52], [.27, .72]]) {
      ctx.globalAlpha = opacity;
      ctx.beginPath();
      ctx.moveTo(knots[0].x + knots[0].dx * width, knots[0].y + knots[0].dy * width);
      for (const {x, y, dx, dy} of knots) ctx.lineTo(x + dx * width, y + dy * width);
      for (let i = knots.length - 1; i >= 0; i -= 1) {
        const {x, y, dx, dy} = knots[i];
        ctx.lineTo(x - dx * width, y - dy * width);
      }
      ctx.closePath();
      ctx.fill();
    }

    for (let i = 40; i < particles.length; i += 1) {
      const {start, spread, angle, rate, energy} = particles[i];
      const progress = (start + time * .53 * rate) % 1;
      const distance = lerp(STAR_RADIUS + .015, length, progress);
      const a = jetPoint(time, distance, sign);
      const b = jetPoint(time, Math.min(length, distance + .009 + energy * .051), sign);
      const side = Math.sin(angle + time * rate * 1.8) * spread * (.011 + .048 * progress);
      const across = Math.atan2(a[1], a[0]) + Math.PI / 2;
      const x = side * Math.cos(across);
      const y = side * Math.sin(across);
      const light = (.15 + energy * .53) * Math.pow(1 - progress, 1.37);
      const size = .012 + spread * .026 + progress * .013;
      ctx.globalAlpha = light * .79;
      ctx.drawImage(plasma, a[0] + x - size / 2, a[1] + y - size / 2, size, size);
      if (energy < .59) continue;
      ctx.globalAlpha = 1;
      stroke(ctx, [a[0] + x, a[1] + y], [b[0] + x * 1.05, b[1] + y * 1.05],
        .0009 + energy * .0026, "164 215 255", light * .68);
    }
    ctx.restore();
  }

  return (ctx, time) => {
    const magnetic = magneticAxis(time);
    const facing = magnetic[2] < 0 ? -1 : 1;
    ctx.save();
    glow(ctx, -.022, .018, .52, "75 79 180", .12);
    glow(ctx, 0, 0, .29, "93 160 255", .28);
    ctx.globalCompositeOperation = "screen";
    drawWind(ctx, time, false);
    drawField(ctx, time, magnetic);
    drawJet(ctx, time, -facing, magnetic);
    ctx.globalCompositeOperation = "source-over";
    star(ctx, {radius: STAR_RADIUS, spin: start + time * angularSpeed, light: [-.33, -.44, .84]});
    ctx.globalCompositeOperation = "screen";
    glow(ctx, STAR_RADIUS * magnetic[0] * facing, STAR_RADIUS * magnetic[1] * facing,
      .041, "182 229 255", .32 + .34 * Math.abs(magnetic[2]));
    drawJet(ctx, time, facing, magnetic);
    drawWind(ctx, time, true);
    ctx.restore();
  };
}

export const remnantScenes = {"black-hole": blackHole, "neutron-star": neutronStar};
