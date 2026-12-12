import {TAU, fractal, glow, noiseFrom, randomFrom} from "./space-render.js";

const clamp = value => Math.max(0, Math.min(1, value));
const mix = (a, b, amount) => a + (b - a) * amount;
const square = value => value * value;

function smooth(low, high, value) {
  const t = clamp((value - low) / (high - low));
  return t * t * (3 - 2 * t);
}

function raster(size) {
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  return {canvas, context, image: context.createImageData(size, size)};
}

function publish({context, image}) {
  context.putImageData(image, 0, 0);
}

const DISK_EDGE = 1.15;
const ARM_PITCH = 2.82;
const armAt = radius => ARM_PITCH * Math.log((radius + .14) / .28);

function spiralMaterial(noise) {
  const size = 768;
  const disk = raster(size);
  const half = size / 2;
  const pixels = disk.image.data;

  for (let row = 0; row < size; row += 1) {
    const y = (row + .5 - half) * DISK_EDGE / half;
    for (let col = 0; col < size; col += 1) {
      const x = (col + .5 - half) * DISK_EDGE / half;
      const radius = Math.hypot(x, y);
      if (radius >= DISK_EDGE) continue;

      const clouds = fractal(noise, x * 5, y * 5, 8);
      const fine = fractal(noise, x * 18 + 6, y * 18 - 4, 23, 3);
      const armOffset = Math.atan2(y, x) - armAt(radius) + (clouds - .5) * .53;
      const width = .115 + radius * .14 + .19 * clouds * clouds;
      const ridge = Math.exp(-square(Math.sin(armOffset) / width));
      const spur = Math.exp(-square(Math.sin(armOffset - .37 - radius * .17) / (width * .80)));
      const lane = Math.exp(-square(Math.sin(armOffset + .10 + .13 * (fine - .5)) / (.088 + .07 * radius)));
      const extinction = 1 - .89 * lane * smooth(.21, .68, clouds * .46 + fine * .54);
      const taper = Math.exp(-1.68 * radius) * (1 - smooth(.77, DISK_EDGE, radius));
      const texture = .20 + 1.25 * clouds * fine + .60 * smooth(.44, .78, fine);
      const armSpring = smooth(.088, .23, radius);
      const arms = (.023 + armSpring * (.86 * ridge + .58 * spur * smooth(.22, .67, radius))) * taper * texture * extinction;
      const diskLight = arms + .043 * taper;
      const cleft = Math.exp(-square((y - .030 * Math.sin(11 * x) - .013) / .019)) * smooth(.035, .105, radius);
      const bar = Math.exp(-9.6 * Math.hypot(x, y * 2.5)) * (.64 + .48 * clouds) * (1 - .46 * cleft);
      const nucleus = .98 * Math.exp(-38 * radius);
      const warm = (bar + nucleus) / (bar + nucleus + diskLight + .008);
      const knots = ridge * smooth(.60, .84, fine) * smooth(.19, .61, radius);
      const alpha = clamp(diskLight * 1.64 + bar + nucleus);
      const offset = 4 * (row * size + col);
      pixels[offset] = mix(80 + knots * 125, 255, warm);
      pixels[offset + 1] = mix(130 + knots * 22, 222, warm);
      pixels[offset + 2] = mix(219 + knots * 17, 173, warm);
      pixels[offset + 3] = 255 * alpha;
    }
  }
  publish(disk);
  return disk.canvas;
}

const STAR_GROUPS = [
  {color: "#789fdb", opacity: .36}, {color: "#b8d8ff", opacity: .62},
  {color: "#f4e2c2", opacity: .66}, {color: "#e99bb1", opacity: .61},
  {color: "#e1eeff", opacity: .88},
];

function galacticStars(random) {
  const stars = Array.from({length: STAR_GROUPS.length}, () => []);
  for (let i = 0; i < 15000; i += 1) {
    const old = random() < .25;
    const radius = old ? .028 + Math.pow(random(), 2.35) * 1.02 : .083 + Math.pow(random(), .81) * 1.025;
    const side = random() < .27 ? .36 + radius * .17 : 0;
    const angle = random() * TAU;
    const magnitude = random();
    const z = (random() + random() - 1) * (old ? .12 / (1 + 4 * radius) : .037);
    const group = old ? 2 : magnitude > .985 ? 4 : magnitude > .95 ? 3 : magnitude > .56 ? 1 : 0;
    stars[group].push({radius, angle, z, old, side, magnitude, arm: armAt(radius),
      speed: .019 + .035 / (.22 + radius), size: .00065 + .0021 * Math.pow(magnitude, 3.5)});
  }
  return stars;
}

function orbitingDust(random) {
  return Array.from({length: 430}, () => {
    const radius = .21 + .84 * random();
    return {
      radius, around: armAt(radius) + (random() < .5 ? 0 : Math.PI) - .085,
      phase: random() * TAU, speed: .03 + .049 / (radius + .22),
      z: .014 + .028 * random(), size: .001 + random() * .004,
    };
  });
}

function milkyWay(seed) {
  const random = randomFrom(seed);
  const disk = spiralMaterial(noiseFrom(seed));
  const stars = galacticStars(random);
  const dust = orbitingDust(random);
  const tilt = -.47 - .15 * random();
  const inclination = .48 + .14 * random();
  const phase = random() * .62;

  return (ctx, time, view) => {
    const pattern = phase + .020 * time;
    const flatten = inclination + .025 * Math.sin(time * .075);
    const elevation = Math.sqrt(1 - flatten * flatten);
    ctx.save();
    ctx.rotate(tilt + .036 * Math.sin(time * .045));
    ctx.save();
    ctx.scale(1, flatten);
    glow(ctx, 0, 0, 1.26, "84 111 191", .15);
    ctx.rotate(pattern);
    ctx.drawImage(disk, -DISK_EDGE, -DISK_EDGE, DISK_EDGE * 2, DISK_EDGE * 2);
    ctx.restore();

    // Particles orbit continuously and spend longer passing through the arm ridges.
    // Inner and outer stars advance at different rates relative to the spiral pattern.
    for (const [index, group] of stars.entries()) {
      const {color, opacity} = STAR_GROUPS[index];
      ctx.fillStyle = color;
      ctx.globalAlpha = opacity;
      ctx.beginPath();
      for (const star of group) {
        const travel = star.angle + (star.speed - .020) * time;
        const bias = travel - .468 * Math.sin(2 * travel);
        const angle = star.old ? star.angle + phase + star.speed * time : pattern + star.arm + star.side + bias;
        const distance = Math.abs(Math.sin(bias));
        const light = star.old ? 1 : .24 + .76 * (1 - smooth(.14, .56, distance));
        if (light < .36 && star.magnitude < .7) continue;
        const x = star.radius * Math.cos(angle);
        const y = star.radius * Math.sin(angle) * flatten - star.z * elevation;
        const size = Math.max(.38 / view.unit, star.size * light);
        ctx.rect(x - size / 2, y - size / 2, size, size);
      }
      ctx.fill();
    }

    // Near-side knots briefly absorb light as they drift across the luminous arm.
    ctx.globalAlpha = .43;
    ctx.fillStyle = "#080a11";
    ctx.beginPath();
    for (const grain of dust) {
      const stream = .27 * Math.sin(grain.phase + grain.speed * time);
      const angle = grain.around + pattern + stream;
      const x = grain.radius * Math.cos(angle);
      const y = grain.radius * Math.sin(angle) * flatten - grain.z * elevation;
      ctx.rect(x - grain.size / 2, y - grain.size / 2, grain.size, grain.size);
    }
    ctx.fill();
    ctx.globalAlpha = 1;
    glow(ctx, 0, -.01, .27, "255 207 149", .25);
    glow(ctx, 0, -.009, .082, "255 238 202", .78);
    ctx.fillStyle = "#020309";
    ctx.strokeStyle = "#fff4c9";
    ctx.lineWidth = .006;
    ctx.beginPath();
    ctx.arc(0, 0, .036, 0, TAU);
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(0, .003, .109, .004, .12, 0, TAU);
    ctx.fillStyle = "#ffe1a2";
    ctx.fill();
    ctx.restore();
  };
}

const CLOUD_EDGE = 1.14;
const FLOW_SIZE = 244;

function dustPillars(random) {
  return [
    [-.80, .19, .15, .37, .08], [-.58, -.16, .073, .32, -.16],
    [-.40, .02, .075, .26, -.16], [-.20, -.34, .108, .36, -.24],
    [.02, -.59, .097, .39, -.27], [.15, -.49, .099, .25, -.13],
    [.38, -.08, .10, .28, -.02], [.55, -.23, .119, .31, -.05], [.75, -.16, .061, .25, -.10],
  ].map(([x, top, neck, foot, bend]) => ({
    x: x + .045 * (random() - .5), top: top + .075 * (random() - .5),
    neck, foot, bend, curl: random() * TAU, cap: .079 + .12 * random(),
  }));
}

function pillarDistance(pillars, x, y) {
  let distance = -1;
  for (const {x: head, top, neck, foot, bend, curl, cap} of pillars) {
    const reach = clamp((y - top) / 1.46);
    const axis = head + bend * reach + .035 * Math.sin(y * 6.1 + curl);
    const spread = mix(neck, foot, Math.pow(reach, 1.23));
    const overhang = Math.max(0, top - y) / cap;
    const scallop = Math.max(0, Math.sin(y * 16 + curl)) * .042 * reach;
    distance = Math.max(distance, 1 - Math.hypot((x - axis) / (spread + scallop), overhang));
  }
  return distance;
}

function cloudMaterials(noise, pillars) {
  const size = 600;
  const gas = raster(size);
  const dust = raster(size);
  const half = size / 2;
  const dustPixels = dust.image.data;
  const gasPixels = gas.image.data;

  for (let row = 0; row < size; row += 1) {
    const y = (row + .5 - half) * CLOUD_EDGE / half;
    for (let col = 0; col < size; col += 1) {
      const x = (col + .5 - half) * CLOUD_EDGE / half;
      const edge = (1 - smooth(.72, CLOUD_EDGE, Math.abs(x))) * (1 - smooth(.75, CLOUD_EDGE, Math.abs(y)));
      if (edge <= 0) continue;

      const broad = fractal(noise, 3.6 * x, 3.1 * y, 13);
      const drift = fractal(noise, 4.9 * x - 3, 5.5 * y + 8, 4);
      const warpX = x + (broad - .5) * .25;
      const warpY = y + (drift - .5) * .19;
      const grain = fractal(noise, 26 * x + 7, 24 * y + 9, 27, 3);
      const veil = fractal(noise, 8 * warpX, 8 * warpY + 3, 19);
      const filament = Math.pow(1 - Math.abs(veil - .48) * 1.85, 7);
      const chamber = Math.exp(-1.78 * square(warpX - .16) - 3.1 * square(warpY + .29 * warpX - .16));
      const roughX = warpX + .065 * (grain - .5) + .10 * (veil - .5);
      const roughY = warpY + .095 * (veil - .5);
      const distance = pillarDistance(pillars, roughX, roughY);
      const heat = smooth(-.45, .42, warpY + .29 * warpX + (drift - .5) * .70);
      const billows = chamber * (.07 + .48 * broad + .56 * filament * (veil + .32)) * edge;
      const offset = 4 * (row * size + col);

      gasPixels[offset] = mix(62, 216, heat) + 37 * filament * heat;
      gasPixels[offset + 1] = mix(148, 117, heat) + 49 * filament;
      gasPixels[offset + 2] = mix(164, 76, heat) + 39 * filament;
      gasPixels[offset + 3] = 255 * clamp(billows);

      const opacity = .95 * smooth(-.16, .40, distance) * Math.sqrt(chamber) * edge;
      const enclosed = Math.exp(-2.35 * square(warpX - .17) - 9.6 * square(warpY + .22));
      const incidence = smooth(-.19, .28, distance - pillarDistance(pillars, roughX + .023, roughY - .030));
      const rim = Math.exp(-square((distance + .015) / (.063 + .035 * grain)))
        * (.14 + .76 * incidence) * (.19 + .54 * enclosed + .20 * heat + .22 * grain) * edge;
      const scattering = (.62 * veil + grain * .38) * (.45 + .68 * enclosed) * (.65 + .35 * incidence);
      const rimHeat = clamp(heat + .37 * incidence + .27 * enclosed);
      const glowRatio = rim / (rim + opacity + .004);
      dustPixels[offset] = mix(11 + 102 * scattering, 240, glowRatio);
      dustPixels[offset + 1] = mix(7 + 49 * scattering, 178 + 35 * (1 - rimHeat), glowRatio);
      dustPixels[offset + 2] = mix(9 + 29 * scattering, 123 + 99 * (1 - rimHeat), glowRatio);
      dustPixels[offset + 3] = 255 * clamp(opacity + rim * (.62 + .38 * scattering));
    }
  }
  publish(gas);
  publish(dust);
  return {gas: gas.canvas, dust: dust.canvas};
}

function gasFlow(noise) {
  // Sample a persistent 3D density field at three depths. Each slice has a
  // different continuous flow, then contributes emission through the nearer gas.
  // See https://github.com/Darian-Frey/Erebus for the volume-rendering reference.
  const padding = 32;
  const stride = FLOW_SIZE + 2 * padding;
  const step = 2 * CLOUD_EDGE / FLOW_SIZE;
  const output = raster(FLOW_SIZE);
  const layers = [
    {depth: -.58, color: [104, 178, 221], speed: .31, shear: -.41},
    {depth: .08, color: [230, 156, 112], speed: .48, shear: .22},
    {depth: .67, color: [150, 209, 227], speed: .54, shear: .36},
  ].map(layer => {
    const density = new Float32Array(stride * stride);
    const {depth} = layer;
    for (let row = 0; row < stride; row += 1) {
      const y = (row - padding + .5) * step - CLOUD_EDGE;
      for (let col = 0; col < stride; col += 1) {
        const x = (col - padding + .5) * step - CLOUD_EDGE;
        const eddy = fractal(noise, 3.6 * x, 3.8 * y, 29 + 2.4 * depth, 3);
        const streak = fractal(noise, 8 * x + 1.7 * eddy, 7 * y - 2.3 * eddy, 41 + 4.0 * depth, 4);
        const fine = noise(27 * x, 23 * y, 18 + 3 * depth);
        const tube = y + .41 * x - .23 * depth + .22 * Math.sin(3.3 * x + depth) + .41 * (eddy - .5);
        const sheet = Math.exp(-square(tube / (.15 + .29 * eddy)));
        const folds = smooth(.38, .76, streak * .81 + fine * .19);
        density[row * stride + col] = sheet * (.026 + .51 * folds) * smooth(.20, .59, eddy);
      }
    }
    return {...layer, density, xFlow: new Float32Array(FLOW_SIZE), yFlow: new Float32Array(FLOW_SIZE)};
  });
  const envelope = Float32Array.from({length: FLOW_SIZE * FLOW_SIZE}, (_, index) => {
    const x = (index % FLOW_SIZE + .5) * step - CLOUD_EDGE;
    const y = (Math.floor(index / FLOW_SIZE) + .5) * step - CLOUD_EDGE;
    return Math.exp(-1.53 * square(x - .21) - 2.5 * square(y + .31 * x - .08))
      * (1 - smooth(.76, CLOUD_EDGE, Math.abs(x))) * (1 - smooth(.74, CLOUD_EDGE, Math.abs(y)));
  });
  let previousTime;

  return (ctx, time) => {
    if (time !== previousTime) {
      previousTime = time;
      for (const layer of layers) {
        const phase = time * layer.speed;
        for (let index = 0; index < FLOW_SIZE; index += 1) {
          const position = index * step - CLOUD_EDGE;
          layer.xFlow[index] = padding + 15 * Math.sin(phase + 2.8 * position + layer.depth)
            + 6 * Math.sin(phase * .57 - 5.1 * position);
          layer.yFlow[index] = padding + 12 * Math.cos(phase * .81 + 2.7 * position + layer.shear)
            + 7 * Math.sin(phase * .56 + 4.2 * position + layer.depth);
        }
      }
      const pixels = output.image.data;
      for (let row = 0; row < FLOW_SIZE; row += 1) {
        for (let col = 0; col < FLOW_SIZE; col += 1) {
          const index = row * FLOW_SIZE + col;
          const mask = envelope[index];
          if (mask < .001) continue;
          let transmission = 1;
          let red = 0;
          let green = 0;
          let blue = 0;
          for (const {color, density, xFlow, yFlow} of layers) {
            const x = col + xFlow[row];
            const y = row + yFlow[col];
            const i = Math.floor(x);
            const j = Math.floor(y);
            const base = j * stride + i;
            const upper = mix(density[base], density[base + 1], x - i);
            const lower = mix(density[base + stride], density[base + stride + 1], x - i);
            const opacity = mix(upper, lower, y - j) * mask;
            const visible = transmission * opacity;
            red += visible * color[0];
            green += visible * color[1];
            blue += visible * color[2];
            transmission *= 1 - opacity;
          }
          const opacity = 1 - transmission;
          const offset = index * 4;
          pixels[offset] = opacity ? red / opacity : 0;
          pixels[offset + 1] = opacity ? green / opacity : 0;
          pixels[offset + 2] = opacity ? blue / opacity : 0;
          pixels[offset + 3] = 255 * opacity;
        }
      }
      publish(output);
    }
    ctx.save();
    ctx.globalCompositeOperation = "screen";
    ctx.drawImage(output.canvas, -CLOUD_EDGE, -CLOUD_EDGE, CLOUD_EDGE * 2, CLOUD_EDGE * 2);
    ctx.restore();
  };
}

function nebula(seed) {
  const random = randomFrom(seed);
  const noise = noiseFrom(seed);
  const {gas, dust} = cloudMaterials(noise, dustPillars(random));
  const flow = gasFlow(noise);
  const grains = Array.from({length: 230}, () => ({
    x: .15 + (random() + random() - 1) * .99, y: .1 + (random() + random() - 1) * .86,
    phase: random() * TAU, depth: random(), power: random(),
  }));
  const cluster = Array.from({length: 12}, () => ({
    x: .32 + (random() + random() - 1) * .18, y: -.28 + (random() + random() - 1) * .16,
    size: .0013 + .009 * Math.pow(random(), 2.8), phase: random() * TAU,
  }));
  const tilt = -.16 - .07 * random();

  return (ctx, time, view) => {
    ctx.save();
    ctx.rotate(tilt);
    const slow = .032 * Math.sin(time * .086);
    const drift = .026 * Math.sin(time * .112 + .8);
    ctx.drawImage(gas, -CLOUD_EDGE + slow, -CLOUD_EDGE + drift, CLOUD_EDGE * 2, CLOUD_EDGE * 2);
    glow(ctx, .31 + slow, -.28 + drift, .47, "121 185 209", .26);
    for (const {x, y, size, phase} of cluster) {
      const pulse = .79 + .2 * Math.sin(time * .94 + phase);
      const cx = x + slow;
      const cy = y + drift;
      glow(ctx, cx, cy, .019 + size * 4.5, "155 219 255", pulse * .58);
      ctx.fillStyle = "#eaf5ff";
      ctx.globalAlpha = pulse;
      ctx.fillRect(cx - size / 2, cy - size / 2, size, size);
    }
    ctx.globalAlpha = 1;
    const shift = -.022 * Math.sin(time * .077);
    ctx.drawImage(dust, -CLOUD_EDGE + shift, -CLOUD_EDGE - drift * .72, CLOUD_EDGE * 2, CLOUD_EDGE * 2);
    flow(ctx, time);

    for (const grain of grains) {
      const angle = grain.phase + time * (.087 + grain.depth * .13);
      const x = grain.x + .066 * Math.cos(angle) * (1 + grain.depth * .6);
      const y = grain.y + .039 * Math.sin(angle) - drift * grain.depth;
      const size = (.54 + grain.power * 1.01) / view.unit;
      ctx.fillStyle = grain.depth < .53 ? "#a9dae0" : "#f5ba85";
      ctx.globalAlpha = .16 + .29 * grain.power * (1 - grain.depth * .37);
      ctx.fillRect(x, y, size, size);
    }
    ctx.restore();
  };
}

export const cloudScenes = {"milky-way": milkyWay, nebula};
