import {TAU, createSphere, fractal, glow, noiseFrom, randomFrom} from "./space-render.js";

const clamp = value => Math.max(0, Math.min(1, value));
const smooth = value => {
  const t = clamp(value);
  return t * t * (3 - 2 * t);
};
const normalized = (x, y, z) => {
  const length = Math.hypot(x, y, z);
  return [x / length, y / length, z / length];
};

function colorRamp(stops, amount) {
  const index = clamp(amount) * (stops.length - 1);
  const start = Math.min(stops.length - 2, Math.floor(index));
  return stops[start].map((value, channel) => value + (stops[start + 1][channel] - value) * (index - start));
}

const giantColors = [[38, 2, 12], [108, 9, 20], [182, 24, 21], [231, 52, 24], [254, 127, 49], [255, 215, 138]];
const sunColors = [[93, 17, 6], [161, 42, 9], [233, 89, 16], [255, 146, 30], [255, 200, 82], [255, 242, 174]];

function starSurface(noise, colors) {
  return (x, y, z) => {
    const largeCells = fractal(noise, x * 5, y * 5, z * 5, 3);
    const warp = noise(13 + x * 12, y * 12, z * 12) - .5;
    const granules = fractal(noise, x * 31 + warp * 5, y * 31 - warp * 5, z * 31 + warp * 4, 3);
    const lanes = Math.abs(noise(x * 21 + warp * 3, y * 21 + 51, z * 21) - .5);
    const heat = .18 + .63 * largeCells + .40 * granules - .17 * Math.exp(-24 * lanes);
    return colorRamp(colors, heat);
  };
}

function surfaceProjector(tilt, pitch) {
  const cosTilt = Math.cos(tilt);
  const sinTilt = Math.sin(tilt);
  const cosPitch = Math.cos(pitch);
  const sinPitch = Math.sin(pitch);
  return (latitude, longitude, radius) => {
    const across = radius * Math.cos(latitude);
    const x = across * Math.sin(longitude);
    const y = radius * Math.sin(latitude) * cosPitch - across * Math.cos(longitude) * sinPitch;
    return [x * cosTilt - y * sinTilt, x * sinTilt + y * cosTilt];
  };
}

function makeProminences(random, tilt, pitch, color, count) {
  const project = surfaceProjector(tilt, pitch);
  const eruptions = Array.from({length: count}, (_, index) => ({
    latitude: (random() - .5) * 1.53,
    longitude: (index / count + random() * .09) * TAU,
    span: .13 + random() * .30,
    height: .045 + random() ** 2 * .19 + (count > 10 && index % 4 === 0 ? .13 : 0),
  }));
  return (ctx, radius, spin, time) => {
    ctx.save();
    ctx.lineCap = "round";
    for (const eruption of eruptions) {
      for (let thread = 0; thread < 4; thread += 1) {
        const pulse = .83 + .17 * Math.sin(time * .74 + eruption.longitude * 5 + thread * .21);
        const height = eruption.height * pulse * (.75 + thread * .11);
        ctx.beginPath();
        for (let step = 0; step <= 24; step += 1) {
          const along = step / 24;
          const arch = Math.sin(along * Math.PI);
          const longitude = eruption.longitude + spin + (along - .5) * eruption.span * (1 + thread * .046);
          const latitude = eruption.latitude + arch * (.06 + thread * .011);
          const [x, y] = project(latitude, longitude, radius * (.994 + height * arch ** .79));
          if (step === 0) ctx.moveTo(x, y);
          else ctx.lineTo(x, y);
        }
        if (thread === 0) {
          ctx.lineWidth = radius * .037;
          ctx.strokeStyle = `rgb(${color} / .07)`;
          ctx.stroke();
        }
        ctx.lineWidth = radius * (.0032 + (4 - thread) * .0014);
        ctx.strokeStyle = `rgb(${color} / ${.45 - thread * .068})`;
        ctx.stroke();
      }
    }
    ctx.restore();
  };
}

function drawChromosphere(ctx, radius, color) {
  ctx.beginPath();
  ctx.arc(0, 0, radius * 1.003, 0, TAU);
  ctx.lineWidth = radius * .012;
  ctx.strokeStyle = `rgb(${color} / .33)`;
  ctx.stroke();
}

function redGiant(seed) {
  const tilt = .18;
  const pitch = .12;
  const radius = .645;
  const drawSurface = createSphere({resolution: 420, tilt, pitch, emissive: true, sample: starSurface(noiseFrom(seed), giantColors)});
  const prominences = makeProminences(randomFrom(seed ^ 0x389E9275), tilt, pitch, "255 79 38", 13);
  const phase = randomFrom(seed)() * TAU;
  return (ctx, time) => {
    const spin = phase + time * .165;
    glow(ctx, 0, 0, radius * 1.65, "190 12 26", .36);
    prominences(ctx, radius, spin, time);
    drawSurface(ctx, {radius, spin});
    drawChromosphere(ctx, radius, "255 91 47");
  };
}

const saturnColors = [[103, 77, 59], [147, 109, 74], [191, 153, 107], [221, 188, 135], [246, 221, 174]];
const saturnAngle = -.42;
const saturnOpening = .43;
const saturnDepth = Math.sqrt(1 - saturnOpening ** 2);
const saturnRadius = .45;
const saturnLight = normalized(.49, -.57, .66);

function saturnSurface(noise) {
  const stormsAt = [[.37, -.48], [-1.66, -.22], [2.27, -.62]];
  return (x, y, z) => {
    const eddies = fractal(noise, x * 9, y * 30, z * 9, 3);
    const latitude = Math.asin(y) + (eddies - .5) * .104;
    const band = .59 + .12 * Math.sin(12 * latitude + .8) + .12 * Math.sin(29 * latitude * (1 + Math.abs(y) * .18));
    const wisps = .097 * Math.sin(75 * latitude + 2 * Math.sin(9 * latitude));
    const longitude = Math.atan2(x, z);
    let storms = 0;
    for (const [az, lat] of stormsAt) {
      const dx = Math.sin((longitude - az) * .5) * 8.8, dy = (y - lat) * 21;
      const r = Math.hypot(dx, dy);
      if (r > 3) continue;
      storms += Math.exp(-r * r * .63) * (.27 + .21 * Math.cos(7 * r + 2 * Math.atan2(dy, dx)));
      storms -= Math.exp(-(((r - 1.15) / .3) ** 2)) * .17;
    }
    return colorRamp(saturnColors, band + wisps + (eddies - .5) * .55 + storms - .21 * smooth((Math.abs(y) - .72) / .26));
  };
}

// The bands use radii in the plane of the ring. Cassini's division and a
// narrower outer gap remain visible from any projected position.
const ringZones = [
  [.54, .625, .19, 7], [.625, .704, .40, 8], [.704, .826, .72, 13],
  [.846, .953, .48, 11], [.960, 1.020, .35, 7], [1.032, 1.037, .23, 1],
];

function ringLighting(radius, angle, light) {
  const along = radius * Math.cos(angle);
  const across = radius * Math.sin(angle);
  const x = along * Math.cos(saturnAngle) - across * saturnOpening * Math.sin(saturnAngle);
  const y = along * Math.sin(saturnAngle) + across * saturnOpening * Math.cos(saturnAngle);
  const z = across * saturnDepth;
  const towardLight = x * light[0] + y * light[1] + z * light[2];
  if (towardLight >= 0) return 1;
  const distance = Math.sqrt(Math.max(0, radius * radius - towardLight * towardLight));
  return .14 + .86 * smooth((distance - saturnRadius + .014) / .028);
}

function ringEdges(radius, start, light) {
  const cos = Math.cos(saturnAngle);
  const sin = Math.sin(saturnAngle);
  const along = light[0] * cos + light[1] * sin;
  const across = (light[1] * cos - light[0] * sin) * saturnOpening + light[2] * saturnDepth;
  const center = Math.atan2(across, along) + Math.PI;
  const amplitude = Math.hypot(along, across);
  const end = start + Math.PI;
  const edges = [start, end];
  for (const penumbra of [-.013, -.006, .006, .013]) {
    const threshold = Math.sqrt(1 - ((saturnRadius + penumbra) / radius) ** 2);
    if (threshold >= amplitude) continue;
    const half = Math.acos(threshold / amplitude);
    for (const boundary of [center - half, center + half]) {
      const angle = (boundary + TAU) % TAU;
      if (angle > start && angle < end) edges.push(angle);
    }
  }
  return edges.sort((first, second) => first - second);
}

function ringPaths(random) {
  const bands = [];
  for (const [inner, outer, density, count] of ringZones) {
    const separation = (outer - inner) / count;
    for (let index = 0; index < count; index += 1) {
      const radius = inner + separation * (index + .5);
      const width = separation * (.66 + random() * .37);
      const alpha = density * (.48 + random() * .40);
      const color = random() < .31 ? "180 180 180" : "223 198 154";
      const paths = [0, Math.PI].map(start => {
        const edges = ringEdges(radius, start, saturnLight);
        const arcs = [];
        for (let sector = 1; sector < edges.length; sector += 1) {
          const [from, to] = [edges[sector - 1], edges[sector]];
          const lighting = ringLighting(radius, (from + to) / 2, saturnLight);
          const path = new Path2D();
          path.arc(0, 0, radius, from, to + .0004);
          arcs.push({path, color: `rgb(${color} / ${alpha * lighting})`});
        }
        return arcs;
      });
      bands.push({paths, width});
    }
  }
  return bands;
}

function ringShadow() {
  const canvas = document.createElement("canvas");
  const size = 360;
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d");
  const pixels = ctx.createImageData(size, size);
  const normal = [Math.sin(saturnAngle) * saturnDepth, -Math.cos(saturnAngle) * saturnDepth, saturnOpening];
  const lightDot = normal.reduce((value, coordinate, i) => value + coordinate * saturnLight[i], 0);
  for (let row = 0; row < size; row += 1) {
    const y = (2 * (row + .5) / size - 1) * saturnRadius;
    for (let col = 0; col < size; col += 1) {
      const x = (2 * (col + .5) / size - 1) * saturnRadius;
      const height = saturnRadius ** 2 - x ** 2 - y ** 2;
      if (height <= 0) continue;
      const z = Math.sqrt(height);
      const travel = -(x * normal[0] + y * normal[1] + z * normal[2]) / lightDot;
      if (travel <= 0) continue;
      const crossing = Math.hypot(x + saturnLight[0] * travel, y + saturnLight[1] * travel, z + saturnLight[2] * travel);
      const zone = ringZones.find(([inner, outer]) => crossing > inner && crossing < outer);
      if (!zone) continue;
      const edge = Math.min(crossing - zone[0], zone[1] - crossing);
      const alpha = zone[2] * .76 * smooth(edge / .018);
      pixels.data[(row * size + col) * 4 + 3] = Math.round(alpha * 255);
    }
  }
  ctx.putImageData(pixels, 0, 0);
  return canvas;
}

function saturn(seed) {
  const random = randomFrom(seed);
  const drawSurface = createSphere({resolution: 392, tilt: saturnAngle, pitch: -Math.asin(saturnOpening), sample: saturnSurface(noiseFrom(seed))});
  const bands = ringPaths(random);
  const shadow = ringShadow();
  const phase = random() * TAU;
  const grains = Array.from({length: 470}, () => {
    const [inner, outer] = ringZones[Math.floor(random() * (ringZones.length - 1))];
    const radius = inner + random() * (outer - inner);
    return {radius, angle: random() * TAU, speed: .58 * (.71 / radius) ** 1.5, size: .008 + random() ** 3 * .074};
  });
  function drawRings(ctx, front, time) {
    ctx.save();
    ctx.rotate(saturnAngle);
    ctx.scale(1, saturnOpening);
    for (const {paths, width} of bands) {
      ctx.lineWidth = width;
      for (const {path, color} of paths[front ? 0 : 1]) {
        ctx.strokeStyle = color;
        ctx.stroke(path);
      }
    }
    // Clip the rotating arcs at the plane split, including those that
    // straddle it. The far half is drawn before the planet.
    ctx.beginPath();
    ctx.rect(-1.1, front ? 0 : -1.1, 2.2, 1.1);
    ctx.clip();
    for (let i = 0; i < 19; i++) {
      const angle = phase + i * 2.4 - time * .44;
      const shade = ringLighting(.76, angle, saturnLight);
      for (let j = 0; j < 7; j++) {
        const start = angle + j * .012;
        ctx.beginPath();
        ctx.arc(0, 0, .70 + j * .017, start, start + .025 + .012 * Math.cos(i));
        ctx.lineWidth = .018;
        ctx.strokeStyle = `rgb(22 18 21 / ${shade * (.22 - .055 * Math.abs(j - 3))})`;
        ctx.stroke();
      }
    }
    ctx.lineWidth = .0045;
    for (const grain of grains) {
      const angle = (grain.angle - time * grain.speed) % TAU;
      const alpha = ringLighting(grain.radius, angle, saturnLight) * .56;
      ctx.strokeStyle = `rgb(252 230 186 / ${alpha})`;
      ctx.beginPath();
      ctx.arc(0, 0, grain.radius, angle, angle + grain.size);
      ctx.stroke();
    }
    ctx.restore();
  }
  return (ctx, time) => {
    glow(ctx, .14, -.20, .81, "124 96 66", .095);
    drawRings(ctx, false, time);
    drawSurface(ctx, {radius: saturnRadius, spin: phase + time * .44, light: saturnLight});
    ctx.drawImage(shadow, -saturnRadius, -saturnRadius, saturnRadius * 2, saturnRadius * 2);
    drawRings(ctx, true, time);
  };
}

const planets = [
  {name: "mercury", orbit: .385, radius: .028, speed: .58, angle: 3.39, colors: [[79, 68, 63], [141, 125, 112], [187, 171, 153]]},
  {name: "venus", orbit: .50, radius: .042, speed: .46, angle: 5.62, atmosphere: "252 211 150", colors: [[135, 95, 60], [211, 167, 104], [240, 218, 165]]},
  {name: "earth", orbit: .63, radius: .053, speed: .365, angle: 4.18, atmosphere: "84 175 255"},
  {name: "mars", orbit: .77, radius: .039, speed: .275, angle: 2.32, atmosphere: "225 110 71", colors: [[91, 46, 35], [178, 78, 49], [221, 139, 93]]},
  {name: "jupiter", orbit: .94, radius: .119, speed: .19, angle: -.28},
  {name: "saturn", orbit: 1.16, radius: .089, speed: .15, angle: 3.13},
  {name: "uranus", orbit: 1.33, radius: .056, speed: .12, angle: .996, atmosphere: "123 217 217", colors: [[60, 135, 143], [116, 190, 191], [178, 224, 219]]},
  {name: "neptune", orbit: 1.50, radius: .049, speed: .095, angle: 4.59, atmosphere: "109 174 255", colors: [[30, 60, 154], [53, 109, 195], [117, 172, 225]]},
];

function planetMaterial(planet, noise) {
  if (planet.name === "saturn") return saturnSurface(noise);
  return (x, y, z) => {
    const clouds = fractal(noise, x * 9, y * 18, z * 9, 3);
    const latitude = Math.asin(y);
    if (planet.name === "earth") {
      const terrain = fractal(noise, x * 3.8, y * 3.8, z * 3.8, 5);
      const sea = terrain < .51 ? [23, 73 + terrain * 49, 138 + terrain * 82] : [72 + terrain * 83, 112 + terrain * 34, 66];
      const haze = smooth((clouds - .51) * 4.8);
      const ice = smooth((Math.abs(y) - .85) * 11);
      return sea.map((channel, i) => channel + ([236, 244, 238][i] - channel) * Math.max(ice, haze * .88));
    }
    if (planet.name === "jupiter") {
      const longitude = Math.atan2(x, z);
      const spot = Math.exp(-((Math.sin((longitude - .56) / 2) / .21) ** 2 + ((y - .24) / .13) ** 2));
      const flow = 13 * latitude + (clouds - .50) * 2.4 + .38 * Math.sin(longitude * 6);
      const band = .56 + .27 * Math.sin(flow) + .095 * Math.cos(flow * 2.8);
      const tones = [[115, 58, 43], [182, 115, 81], [206, 168, 124], [234, 216, 181]];
      return colorRamp(tones, band).map((channel, i) => channel + ([198, 91, 55][i] - channel) * spot * .80);
    }
    if (planet.name === "mercury" || planet.name === "mars") {
      const rock = fractal(noise, x * 6, y * 6, z * 6, 4);
      const icyCape = planet.name === "mars" ? .34 * smooth((Math.abs(y) - .87) * 13) : 0;
      return colorRamp(planet.colors, rock + icyCape);
    }
    const stripes = .12 * Math.cos(15 * latitude + (clouds - .50) * 3);
    return colorRamp(planet.colors, clouds + stripes);
  };
}

const orbitAngle = -.21;

const orbitCos = Math.cos(orbitAngle);
const orbitSin = Math.sin(orbitAngle);

function orbitPosition(radius, angle, tilt = 0) {
  const orbitOpening = .53 + tilt;
  const orbitDepth = Math.sqrt(1 - orbitOpening ** 2);
  const along = radius * Math.cos(angle);
  const across = radius * Math.sin(angle);
  return {x: along * orbitCos - across * orbitOpening * orbitSin, y: along * orbitSin + across * orbitOpening * orbitCos, z: across * orbitDepth};
}

function miniatureRings(ctx, {x, y, radius, light}, front) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(saturnAngle);
  ctx.scale(radius / saturnRadius, radius * saturnOpening / saturnRadius);
  const start = front ? 0 : Math.PI;
  for (const [inner, outer, density] of ringZones) {
    const mid = (inner + outer) / 2;
    ctx.lineWidth = outer - inner;
    const edges = ringEdges(mid, start, light);
    for (let sector = 1; sector < edges.length; sector += 1) {
      const [from, to] = [edges[sector - 1], edges[sector]];
      ctx.strokeStyle = `rgb(220 193 145 / ${density * ringLighting(mid, (from + to) / 2, light)})`;
      ctx.beginPath();
      ctx.arc(0, 0, mid, from, to + .002);
      ctx.stroke();
    }
  }
  ctx.restore();
}

function drawAtmosphere(ctx, {x, y, radius, light, atmosphere}) {
  const [lx, ly, lz] = light;
  const angle = Math.atan2(ly, lx);
  const dx = radius * Math.cos(angle);
  const dy = radius * Math.sin(angle);
  const limb = ctx.createLinearGradient(x - dx, y - dy, x + dx, y + dy);
  const glow = .24 + .32 * clamp(-lz);
  limb.addColorStop(.30, `rgb(${atmosphere} / 0)`);
  limb.addColorStop(.87, `rgb(${atmosphere} / ${glow * .76})`);
  limb.addColorStop(1, `rgb(${atmosphere} / ${glow})`);
  ctx.lineWidth = radius * .058;
  ctx.strokeStyle = limb;
  ctx.beginPath();
  ctx.arc(x, y, radius * 1.011, 0, TAU);
  ctx.stroke();
}

// Keep the inner planets legible at the same time as the outer ones.
// Compress distance, retaining orbital inclination, depth and angular order.
export function solarPositions(seed) {
  const random = randomFrom(seed);
  const tracks = planets.map(body => ({
    angle: body.angle + (random() - .5) * .15,
    tilt: (random() - .5) * .095, body,
  }));
  const values = new Float32Array(4 * planets.length);
  return time => {
    tracks.forEach(({angle, tilt, body}, i) => {
      const longitude = angle + time * body.speed;
      const {x, y, z} = orbitPosition(body.orbit, longitude, tilt);
      const perspective = 1 / (1 - .11 * z);
      values.set([x * perspective, y * perspective, z, body.radius * 1.24 * perspective], 4 * i);
    });
    return values;
  };
}

function solarSystem(seed) {
  const orbits = solarPositions(seed);
  const random = randomFrom(seed);
  const sun = createSphere({resolution: 240, emissive: true, sample: starSurface(noiseFrom(seed ^ 0xB516E4BC), sunColors)});
  const prominences = makeProminences(random, 0, 0, "255 146 55", 9);
  const bodies = planets.map((planet, index) => ({
    ...planet,
    phase: random() * TAU,
    draw: createSphere({
      resolution: planet.name === "jupiter" ? 113 : planet.name === "saturn" ? 85 : 60,
      tilt: planet.name === "saturn" ? saturnAngle : -.11 - random() * .16,
      pitch: planet.name === "saturn" ? -Math.asin(saturnOpening) : -.12,
      sample: planetMaterial(planet, noiseFrom(seed ^ Math.imul(index + 5, 0x730243A7))),
    }),
  }));
  const asteroids = Array.from({length: 145}, () => ({
    radius: .795 + random() * .084,
    angle: random() * TAU,
    size: .0012 + random() ** 2 * .0034,
    alpha: .10 + random() * .26,
  }));
  function drawBelt(ctx, time, foreground) {
    for (const asteroid of asteroids) {
      const p = orbitPosition(asteroid.radius, asteroid.angle + time * .21);
      if ((p.z > 0) !== foreground) continue;
      ctx.fillStyle = `rgb(195 161 132 / ${asteroid.alpha})`;
      ctx.fillRect(p.x, p.y, asteroid.size, asteroid.size);
    }
  }
  function drawBody(ctx, body, time) {
    if (body.name === "saturn") miniatureRings(ctx, body, false);
    body.draw(ctx, {...body, spin: body.phase + time * (body.name === "jupiter" ? .42 : .26)});
    if (body.atmosphere) drawAtmosphere(ctx, body);
    if (body.name === "saturn") miniatureRings(ctx, body, true);
  }
  return (ctx, time) => {
    const tracks = orbits(time);
    const positions = bodies.map((body, i) => {
      const [x, y, z, radius] = tracks.subarray(i * 4, i * 4 + 4);
      return {...body, x, y, z, radius, light: normalized(-x, -y, -z)};
    }).sort((first, second) => first.z - second.z);

    for (const {x, y, radius, name} of positions) {
      const outer = radius * (name === "saturn" ? 3 : 1.8);
      const mask = ctx.createRadialGradient(x, y, outer * .8, x, y, outer);
      mask.addColorStop(0, "#03050b");
      mask.addColorStop(1, "rgb(3 5 11 / 0)");
      ctx.fillStyle = mask;
      ctx.fillRect(x - outer, y - outer, 2 * outer, 2 * outer);
    }
    glow(ctx, 0, 0, .58, "253 94 19", .27);
    drawBelt(ctx, time, false);
    for (const body of positions) if (body.z < 0) drawBody(ctx, body, time);
    const radius = .267;
    const spin = time * .21;
    prominences(ctx, radius, spin, time);
    sun(ctx, {radius, spin});
    drawChromosphere(ctx, radius, "255 171 76");
    drawBelt(ctx, time, true);
    for (const body of positions) if (body.z >= 0) drawBody(ctx, body, time);
  };
}

export const planetScenes = {"red-giant": redGiant, saturn, "solar-system": solarSystem};
