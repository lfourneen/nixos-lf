"use strict";

(() => {
  const canvas = document.querySelector(".terrain");
  const context = canvas?.getContext("2d");
  if (!context) return;
  const stage = canvas.closest(".vessel-stage");
  const root = document.documentElement;
  const TAU = Math.PI * 2;
  const INTERVAL = 100;
  const STEP_HEIGHT = .44 * INTERVAL;
  const PITCH = Math.PI / 3;
  const GROUND_SCALE = Math.cos(PITCH);
  const ELEVATIONS = [
    [180, [26, 59, 100]], [310, [38, 100, 121]], [425, [76, 132, 77]],
    [545, [200, 170, 84]], [675, [141, 85, 57]], [790, [168, 63, 52]],
  ];
  const RADAR = {box: {x: -60, y: -115, w: 120, h: 149}, dish: {x: 2, y: -79}};
  const seed = window.crypto?.getRandomValues(new Uint32Array(1))[0] ?? Date.now();

  function randomFrom(seed) {
    let state = seed >>> 0;
    return () => {
      state = (state + 0x6D2B79F5) >>> 0;
      let bit = Math.imul(state ^ (state >>> 15), state | 1);
      bit ^= bit + Math.imul(bit ^ (bit >>> 7), bit | 61);
      return ((bit ^ (bit >>> 14)) >>> 0) / 4294967296;
    };
  }

  function elevationField(random) {
    const phase = random() * TAU;
    const center = x => .53 + .16 * Math.sin(x * TAU * .94 + phase)
      + .046 * Math.sin(x * TAU * 2.25 - phase);
    const summits = Array.from({length: 12}, (_, index) => ({
      x: random(), y: random(),
      spanX: .08 + random() * .16, spanY: .085 + random() * .15,
      rise: (index % 4 === 0 ? -1 : 1) * (35 + random() * 140),
    }));

    // Carve a valley around a graded bed. Both flanks rise from the same
    // downstream profile, so the contour bends and the river agree.
    const valleyHeight = (x, y) => {
      let land = 95 + 11 * Math.sin(29 * x + 13 * y + phase)
        + 8 * Math.sin(17 * x - 35 * y - phase);
      for (const summit of summits) {
        const dx = (x - summit.x) / summit.spanX;
        const dy = (y - summit.y) / summit.spanY;
        land += summit.rise * Math.exp(-.5 * (dx * dx + dy * dy));
      }
      const crossSection = (y - center(x)) / .107;
      const flank = 1 - Math.exp(-crossSection * crossSection);
      const bed = 420 - 235 * x;
      return bed + flank * (Math.max(48, land) + 150 * x);
    };
    // Blend in broad upland benches where a whole structure can fit on one
    // contour band, including on narrow maps. The benches sit above the valley.
    const benches = [.17, .87].map(y => {
      const x = .28 + random() * .44;
      const elevation = (Math.floor(valleyHeight(x, y) / INTERVAL) + .5) * INTERVAL;
      return {x, y, elevation};
    });
    const heightAt = (x, y) => {
      let height = valleyHeight(x, y);
      for (const bench of benches) {
        const dx = x - bench.x;
        const dy = y - bench.y;
        if (Math.abs(dy) >= .12) continue;
        const distance = Math.hypot(dx / .34, dy / .12);
        if (distance >= 1) continue;
        const t = Math.min(1, (1 - distance) / .42);
        height += (bench.elevation + 16 * dx - height) * t * t * (3 - 2 * t);
      }
      // Ease the uplands into broad contour bands without flattening the riverbed.
      const t = Math.min(1, Math.max(0, (Math.abs(y - center(x)) - .11) / .085));
      const land = t * t * (3 - 2 * t);
      return height + land * INTERVAL * .115 * Math.sin(height * TAU / INTERVAL);
    };
    return {center, heightAt, benches};
  }

  function sampleGround(width, depth, heightAt, margin) {
    const columns = Math.ceil(width / 6);
    const rows = Math.ceil((depth + 2 * margin) / 6);
    const dx = width / columns;
    const dy = (depth + 2 * margin) / rows;
    const values = Array.from({length: rows + 1}, (_, row) => Float32Array.from(
      {length: columns + 1}, (_, column) => heightAt(column / columns, (row * dy - margin) / depth),
    ));
    return {columns, rows, dx, dy, values, top: -margin};
  }

  function terrainProjection(ground) {
    let steepest = 0;
    for (let row = 1; row <= ground.rows; row += 1) {
      for (let col = 0; col <= ground.columns; col += 1) {
        steepest = Math.max(steepest, (ground.values[row][col] - ground.values[row - 1][col]) / ground.dy);
      }
    }
    // Project the height field around the X axis. Limit vertical exaggeration
    // on steep maps so the foreground cannot fold over and hide the channel.
    const lift = Math.min(.34 * Math.sin(PITCH), .86 * GROUND_SCALE / steepest);
    return (depth, elevation) => depth * GROUND_SCALE - (elevation - 400) * lift;
  }

  function projectGround(ground, height, project) {
    const {columns, dx, values, dy: step, top} = ground;
    const rows = Math.ceil(height / 4);
    const dy = height / rows;
    const projected = Array.from({length: rows + 1}, () => new Float32Array(columns + 1));
    for (let col = 0; col <= columns; col += 1) {
      let source = 0;
      let y1 = project(top, values[0][col]);
      let y2 = project(top + step, values[1][col]);
      for (let row = 0; row <= rows; row += 1) {
        const y = row * dy;
        while (y > y2 && source < ground.rows - 1) {
          source += 1;
          y1 = y2;
          y2 = project(top + (source + 1) * step, values[source + 1][col]);
        }
        const t = Math.max(0, Math.min(1, (y - y1) / (y2 - y1)));
        const z = values[source][col];
        projected[row][col] = z + (values[source + 1][col] - z) * t;
      }
    }
    return {columns, rows, dx, dy, values: projected};
  }

  function contourLevels(ground, project) {
    const {columns, rows, dx, dy, top, values} = ground;
    const levels = new Map();
    for (let row = 0; row < rows; row += 1) {
      for (let col = 0; col < columns; col += 1) {
        const a = values[row][col];
        const b = values[row][col + 1];
        const c = values[row + 1][col + 1];
        const d = values[row + 1][col];
        const low = Math.min(a, b, c, d);
        const high = Math.max(a, b, c, d);
        const first = Math.ceil(low / INTERVAL) * INTERVAL;
        if (first > high) continue;
        const corners = [[col, row, a], [col + 1, row, b], [col + 1, row + 1, c], [col, row + 1, d]];
        for (let elevation = first; elevation <= high; elevation += INTERVAL) {
          const crossings = [];
          for (let i = 0; i < 4; i += 1) {
            const [x1, y1, z1] = corners[i];
            const [x2, y2, z2] = corners[(i + 1) % 4];
            if ((z1 < elevation) === (z2 < elevation)) continue;
            const t = (elevation - z1) / (z2 - z1);
            crossings.push([(x1 + t * (x2 - x1)) * dx, top + (y1 + t * (y2 - y1)) * dy]);
          }
          if (crossings.length === 0) continue;
          if (!levels.has(elevation)) levels.set(elevation, {segments: [], path: new Path2D(), face: new Path2D()});
          const {segments, path, face} = levels.get(elevation);
          const saddle = (a + b + c + d) / 4;
          if (crossings.length === 4 && (saddle >= elevation) !== (a >= elevation)) crossings.unshift(crossings.pop());
          for (let i = 0; i < crossings.length; i += 2) {
            const from = crossings[i];
            const to = crossings[i + 1];
            const start = [from[0], project(from[1], elevation)];
            const end = [to[0], project(to[1], elevation)];
            segments.push([start, end]);
            path.moveTo(...start);
            path.lineTo(...end);

            // Only the downhill-facing edge exposes the vertical face.
            const u = (from[0] + to[0]) / (2 * dx) - col;
            if ((d - a) * (1 - u) + (c - b) * u >= 0) continue;
            const bottom = elevation - STEP_HEIGHT;
            const [left, right] = from[0] <= to[0] ? [from, to] : [to, from];
            face.moveTo(left[0], project(left[1], elevation));
            face.lineTo(right[0], project(right[1], elevation));
            face.lineTo(right[0], project(right[1], bottom));
            face.lineTo(left[0], project(left[1], bottom));
            face.closePath();
          }
        }
      }
    }
    return [...levels].sort(([a], [b]) => a - b).map(([elevation, level]) => ({
      ...level, elevation, major: elevation % (2 * INTERVAL) === 0,
    }));
  }

  function riverChannel(width, height, field, project) {
    const count = Math.max(64, Math.ceil(width / 7));
    // Keep the banks inside the tightest bends on tall viewports.
    const half = Math.min(11, width * .027, height * .025, width * width / (21 * height));
    const extension = Math.ceil(half * count / width) + 1;
    const plan = Array.from({length: count + 2 * extension + 1}, (_, i) => {
      const x = (i - extension) / count;
      return [x * width, field.center(x) * height];
    });
    const surface = (x, y) => [x, project(y / GROUND_SCALE, field.heightAt(x / width, y / height))];
    const points = plan.map(([x, y]) => surface(x, y));
    const banks = [[], []];
    let bankReach = half;
    const cross = plan.map(([x, y], i) => {
      const from = Math.max(0, i - 1);
      const to = Math.min(points.length - 1, i + 1);
      const planAngle = Math.atan2(plan[to][1] - plan[from][1], plan[to][0] - plan[from][0]);
      const progress = Math.min(1, Math.max(0, (i - extension) / count));
      const bank = half * (.49 + .51 * progress);
      const nx = -Math.sin(planAngle) * bank;
      const ny = Math.cos(planAngle) * bank;
      const left = surface(x + nx, y + ny);
      const right = surface(x - nx, y - ny);
      banks[0].push(left);
      banks[1].push(right);
      const [, screenY] = points[i];
      bankReach = Math.max(bankReach, Math.hypot(left[0] - x, left[1] - screenY), Math.hypot(right[0] - x, right[1] - screenY));
      const angle = Math.atan2(points[to][1] - points[from][1], points[to][0] - points[from][0]);
      const across = Math.atan2(left[1] - right[1], left[0] - right[0]);
      const span = Math.hypot(left[0] - right[0], left[1] - right[1]) / 2;
      return {x, y: screenY, angle, across, span};
    });
    const path = new Path2D();
    path.moveTo(...banks[0][0]);
    for (const point of banks[0].slice(1)) path.lineTo(...point);
    for (const point of banks[1].slice().reverse()) path.lineTo(...point);
    path.closePath();
    return {points, plan, cross: cross.slice(extension, -extension), path, half: bankReach};
  }

  function boxAt(x, y, w, h) {
    return {x: x - w / 2, y: y - h / 2, w, h};
  }

  function intersects(box, other, gap) {
    return box.x - gap < other.x + other.w && box.x + box.w + gap > other.x
      && box.y - gap < other.y + other.h && box.y + box.h + gap > other.y;
  }

  function reserve(map, box, gap) {
    if (box.x < 8 || box.y < 8 || box.x + box.w > map.width - 8 || box.y + box.h > map.height - 8
      || map.occupied.some(other => intersects(box, other, gap))) return false;
    map.occupied.push(box);
    return true;
  }

  function dryLot(river, box, gap) {
    const x = box.x + box.w / 2;
    const y = box.y + box.h / 2;
    const radius = river.half + Math.hypot(box.w, box.h) / 2 + gap;
    for (let i = 1; i < river.points.length; i += 1) {
      const [ax, ay] = river.points[i - 1];
      const [bx, by] = river.points[i];
      if (bx < x - radius || ax > x + radius) continue;
      const dx = bx - ax;
      const dy = by - ay;
      const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)));
      if (Math.hypot(x - ax - t * dx, y - ay - t * dy) < radius) return false;
    }
    return true;
  }

  function terrace(map, box) {
    const {clearance} = map;
    if (!dryLot(map.river, box, 8)) return false;
    const {dx, dy, columns, rows, values} = map.ground;
    const left = Math.max(0, Math.floor((box.x - clearance) / dx));
    const right = Math.min(columns, Math.ceil((box.x + box.w + clearance) / dx));
    const top = Math.max(0, Math.floor((box.y - clearance) / dy));
    const bottom = Math.min(rows, Math.ceil((box.y + box.h + clearance) / dy));
    let low = Infinity;
    let high = -Infinity;
    for (let row = top; row <= bottom; row += 1) {
      for (let col = left; col <= right; col += 1) {
        low = Math.min(low, values[row][col]);
        high = Math.max(high, values[row][col]);
      }
    }
    // Test every contour cell touched by the padded footprint, including its corners.
    return Math.floor(low / INTERVAL) === Math.floor(high / INTERVAL) && high - low < 32;
  }

  function buildingPosition(map, random, attempt) {
    const band = attempt % 7;
    if (band >= 5) {
      const [x, y] = map.benches[band - 5];
      return [x + (random() - .5) * map.width * .24, y + (random() - .5) * map.height * .10];
    }
    const x = band === 0 ? .045 + random() * .17 : band === 1 ? .785 + random() * .17 : .08 + random() * .84;
    const y = band === 2 ? .77 + random() * .16 : .145 + random() * .77;
    return [x * map.width, y * map.height];
  }

  function locateRadar(map, random) {
    const nominal = Math.min(.60, Math.max(.49, map.height / 1950), map.width / 730);
    for (const scale of [nominal, nominal * .83, nominal * .68]) {
      for (let i = 0; i < 150; i += 1) {
        const [x, base] = buildingPosition(map, random, i);
        const box = {x: x + RADAR.box.x * scale, y: base + RADAR.box.y * scale, w: RADAR.box.w * scale, h: RADAR.box.h * scale};
        if (!terrace(map, box) || !reserve(map, box, 9)) continue;
        const radius = Math.max(240, Math.min(680, Math.min(map.width, map.height) * .56));
        return {x, base, scale, radius, box, beamX: x + RADAR.dish.x * scale, beamY: base + RADAR.dish.y * scale};
      }
    }
    return null;
  }

  const siteTypes = [
    {name: "Warehouse", code: "W"}, {name: "Operations", code: "O"}, {name: "Tank farm", code: "T"},
  ];

  function createMap(width, height, seed, occupied) {
    const random = randomFrom(seed);
    const field = elevationField(random);
    const surface = sampleGround(width, height / GROUND_SCALE, field.heightAt, 160 / GROUND_SCALE);
    const project = terrainProjection(surface);
    const ground = projectGround(surface, height, project);
    const river = riverChannel(width, height, field, project);
    const benches = field.benches.map(({x, y}) => [x * width, project(y * height / GROUND_SCALE, field.heightAt(x, y))]);
    const clearance = Math.max(6, Math.ceil(project(0, 0) - project(0, STEP_HEIGHT) + 1));
    const land = new Path2D();
    land.rect(0, 0, width, height);
    land.addPath(river.path);
    const map = {width, height, river, ground, land, benches, clearance, levels: contourLevels(surface, project), occupied: occupied.slice()};
    map.radar = locateRadar(map, random);
    for (const fraction of [.63, .49, .74, .35]) {
      const bridge = river.cross[Math.round(fraction * (river.cross.length - 1))];
      const size = 2 * bridge.span + 28;
      if (reserve(map, boxAt(bridge.x, bridge.y, size, size), 8)) {
        map.bridge = bridge;
        break;
      }
    }

    const compact = width < 640;
    const target = Math.round(Math.min(14, Math.max(3, width * height / 82000)));
    map.buildings = [];
    for (let i = 0; i < 500 && map.buildings.length < target; i += 1) {
      const [x, y] = buildingPosition(map, random, i);
      const size = (compact ? 28 : 46) + random() * (compact ? 10 : 20);
      const box = boxAt(x, y, size, size);
      if (!terrace(map, box) || !reserve(map, box, 14)) continue;
      const number = map.buildings.length;
      map.buildings.push({x, y, size, box, type: number % siteTypes.length, id: 1 + Math.floor(number / siteTypes.length)});
    }
    return map;
  }

  function readPalette() {
    const css = getComputedStyle(root);
    const value = name => css.getPropertyValue(name).trim();
    return {
      shadowStroke: `rgb(${value("--terrain-shadow")})`,
      major: value("--contour-major"), minor: value("--contour-minor"),
      water: value("--terrain-water"), bank: value("--terrain-bank"),
      line: value("--sketch-line"), base: value("--base"),
      roof: value("--terrain-roof"), wall: value("--terrain-wall"),
    };
  }

  function drawRelief(ctx, map) {
    const {columns, rows, dx, dy, values} = map.ground;
    const relief = document.createElement("canvas");
    relief.width = columns + 1;
    relief.height = rows + 1;
    const raster = relief.getContext("2d");
    const image = raster.createImageData(relief.width, relief.height);
    for (let row = 0; row <= rows; row += 1) {
      const up = Math.max(0, row - 1);
      const down = Math.min(rows, row + 1);
      for (let col = 0; col <= columns; col += 1) {
        const left = Math.max(0, col - 1);
        const right = Math.min(columns, col + 1);
        const gx = (values[row][right] - values[row][left]) / ((right - left) * dx);
        const gy = (values[down][col] - values[up][col]) / ((down - up) * dy);
        const illumination = (.45 * gx + .55 * gy + .64) / Math.hypot(gx, gy, 1);
        const elevation = values[row][col];
        let high = 1;
        while (high < ELEVATIONS.length - 1 && elevation > ELEVATIONS[high][0]) high += 1;
        const [lowZ, lowColor] = ELEVATIONS[high - 1];
        const [highZ, highColor] = ELEVATIONS[high];
        const t = Math.max(0, Math.min(1, (elevation - lowZ) / (highZ - lowZ)));
        const light = .85 + .28 * illumination;
        const offset = (row * relief.width + col) * 4;
        for (let channel = 0; channel < 3; channel += 1) {
          image.data[offset + channel] = (lowColor[channel] + (highColor[channel] - lowColor[channel]) * t) * light;
        }
        image.data[offset + 3] = 255;
      }
    }
    raster.putImageData(image, 0, 0);
    ctx.drawImage(relief, -dx / 2, -dy / 2, map.width + dx, map.height + dy);
  }

  function drawContours(ctx, map, palette) {
    ctx.save();
    ctx.clip(map.land, "evenodd");
    drawRelief(ctx, map);
    for (const level of map.levels) {
      ctx.fillStyle = palette.shadowStroke;
      ctx.globalAlpha = .44;
      ctx.fill(level.face);
      ctx.lineWidth = level.major ? 1.35 : .95;
      ctx.strokeStyle = level.major ? palette.major : palette.minor;
      ctx.globalAlpha = level.major ? .94 : .82;
      ctx.stroke(level.path);
    }
    ctx.restore();
  }

  function polygon(ctx, points, fill) {
    ctx.beginPath();
    ctx.moveTo(...points[0]);
    for (const point of points.slice(1)) ctx.lineTo(...point);
    ctx.closePath();
    ctx.fillStyle = fill;
    ctx.fill();
    ctx.stroke();
  }

  const iso = (x, y, z = 0) => [x - y, (x + y) * .47 - z + 6];

  function walls(ctx, w, d, h, palette) {
    polygon(ctx, [iso(-w, d), iso(w, d), iso(w, d, h), iso(-w, d, h)], palette.wall);
    polygon(ctx, [iso(w, -d), iso(w, d), iso(w, d, h), iso(w, -d, h)], palette.shadowStroke);
  }

  function warehouse(ctx, palette) {
    walls(ctx, 16, 11, 13, palette);
    polygon(ctx, [iso(16, 11, 13), iso(16, 0, 23), iso(16, -11, 13)], palette.wall);
    polygon(ctx, [iso(-17, 12, 12), iso(17, 12, 12), iso(17, 0, 23), iso(-17, 0, 23)], palette.roof);
    ctx.save();
    ctx.globalAlpha *= .52;
    ctx.strokeStyle = palette.shadowStroke;
    ctx.beginPath();
    for (const x of [-9, 0, 9]) {
      ctx.moveTo(...iso(x, 1, 22));
      ctx.lineTo(...iso(x, 11, 13));
    }
    ctx.stroke();
    ctx.restore();
    for (const x of [-12, 0]) {
      polygon(ctx, [iso(x, 11), iso(x + 8, 11), iso(x + 8, 11, 8), iso(x, 11, 8)], palette.shadowStroke);
      polygon(ctx, [iso(x - 1, 11, 8), iso(x + 9, 11, 8), iso(x + 9, 14, 7), iso(x - 1, 14, 7)], palette.roof);
    }
    polygon(ctx, [iso(16, 1, 5), iso(16, -6, 5), iso(16, -6, 9), iso(16, 1, 9)], palette.wall);
  }

  function operations(ctx, palette) {
    walls(ctx, 13, 10, 22, palette);
    polygon(ctx, [iso(-13, -10, 22), iso(13, -10, 22), iso(13, 10, 22), iso(-13, 10, 22)], palette.roof);
    polygon(ctx, [iso(-5, 4, 22), iso(5, 4, 22), iso(5, 4, 27), iso(-5, 4, 27)], palette.wall);
    polygon(ctx, [iso(5, -3, 22), iso(5, 4, 22), iso(5, 4, 27), iso(5, -3, 27)], palette.shadowStroke);
    polygon(ctx, [iso(-5, -3, 27), iso(5, -3, 27), iso(5, 4, 27), iso(-5, 4, 27)], palette.roof);
    for (const h of [7, 14]) {
      polygon(ctx, [iso(-9, 10, h), iso(10, 10, h), iso(10, 10, h + 3), iso(-9, 10, h + 3)], palette.base);
      ctx.beginPath();
      for (const x of [-3, 4]) {
        ctx.moveTo(...iso(x, 10, h));
        ctx.lineTo(...iso(x, 10, h + 3));
      }
      ctx.stroke();
    }
    polygon(ctx, [iso(-4, 10), iso(3, 10), iso(3, 10, 4), iso(-4, 10, 4)], palette.base);
    for (const h of [7, 14]) {
      polygon(ctx, [iso(13, -6, h), iso(13, 5, h), iso(13, 5, h + 3), iso(13, -6, h + 3)], palette.wall);
    }
  }

  function tank(ctx, x, y, radius, height, palette) {
    const rim = radius * .38;
    const wall = ctx.createLinearGradient(x - radius, 0, x + radius, 0);
    wall.addColorStop(0, palette.wall);
    wall.addColorStop(.4, palette.wall);
    wall.addColorStop(1, palette.shadowStroke);
    ctx.beginPath();
    ctx.moveTo(x - radius, y - height);
    ctx.lineTo(x - radius, y);
    ctx.ellipse(x, y, radius, rim, 0, Math.PI, 0, true);
    ctx.lineTo(x + radius, y - height);
    ctx.closePath();
    ctx.fillStyle = wall;
    ctx.fill();
    ctx.stroke();
    ctx.save();
    ctx.globalAlpha *= .58;
    ctx.beginPath();
    ctx.ellipse(x, y - height * .36, radius, rim, 0, 0, Math.PI);
    ctx.stroke();
    ctx.restore();
    ctx.beginPath();
    ctx.ellipse(x, y - height, radius, rim, 0, 0, TAU);
    ctx.fillStyle = palette.roof;
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(x, y - height, radius * .62, rim * .62, 0, 0, TAU);
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(x - 1, y - height - 1, 2.5, 1.4, 0, 0, TAU);
    ctx.fillStyle = palette.wall;
    ctx.fill();
  }

  function drawBuilding(ctx, building, palette) {
    ctx.save();
    ctx.translate(building.x, building.y);
    ctx.scale(building.size / 72, building.size / 72);
    ctx.lineWidth = 1.3;
    ctx.strokeStyle = palette.shadowStroke;
    ctx.globalAlpha = .42;
    polygon(ctx, [[-27, 11], [2, -4], [31, 11], [4, 26]], palette.shadowStroke);
    ctx.strokeStyle = palette.line;
    ctx.globalAlpha = .88;
    if (building.type === 0) warehouse(ctx, palette);
    else if (building.type === 1) operations(ctx, palette);
    else {
      ctx.beginPath();
      ctx.moveTo(-7, 12);
      ctx.lineTo(2, 12);
      ctx.lineTo(7, 8);
      ctx.lineTo(12, 8);
      ctx.lineWidth = 3;
      ctx.stroke();
      ctx.lineWidth = 1.3;
      tank(ctx, 11, 4, 13, 19, palette);
      tank(ctx, -12, 12, 12, 15, palette);
    }
    ctx.restore();
  }

  function drawRadarStation(ctx, {x, base, scale}, palette) {
    ctx.save();
    ctx.translate(x, base);
    ctx.scale(scale, scale);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.lineWidth = 1.7;
    ctx.strokeStyle = palette.line;

    function block(left, back, right, front, bottom, top) {
      polygon(ctx, [iso(left, front, bottom), iso(right, front, bottom), iso(right, front, top), iso(left, front, top)], palette.wall);
      polygon(ctx, [iso(right, back, bottom), iso(right, front, bottom), iso(right, front, top), iso(right, back, top)], palette.shadowStroke);
      polygon(ctx, [iso(left, back, top), iso(right, back, top), iso(right, front, top), iso(left, front, top)], palette.roof);
    }

    block(-31, -19, 28, 21, 0, 3);
    block(-28, 1, -15, 16, 3, 17);
    polygon(ctx, [iso(-25, 16, 3), iso(-19, 16, 3), iso(-19, 16, 12), iso(-25, 16, 12)], palette.shadowStroke);

    // Tapered tower with a solid front, side bracing and a bearing at the top.
    polygon(ctx, [iso(-14, 12, 3), iso(14, 12, 3), iso(8, 7, 52), iso(-8, 7, 52)], palette.wall);
    polygon(ctx, [iso(14, -12, 3), iso(14, 12, 3), iso(8, 7, 52), iso(8, -7, 52)], palette.shadowStroke);
    polygon(ctx, [iso(-7, 12, 7), iso(7, 12, 7), iso(4, 7, 48), iso(-4, 7, 48)], palette.roof);
    for (const [z, w, y] of [[12, 5.9, 11], [25, 5, 9.7], [38, 4.3, 8.4]]) {
      const front = y + 1.1;
      polygon(ctx, [iso(-w, front, z), iso(w, front, z), iso(w, front, z + 4), iso(-w, front, z + 4)], palette.shadowStroke);
    }
    block(-10, -9, 10, 9, 50, 57);
    block(-5, -5, 7, 5, 57, 72);

    // The rim, scooped reflector, ribs and feed horn share the dish's tilt.
    ctx.save();
    ctx.translate(RADAR.dish.x, RADAR.dish.y);
    ctx.rotate(-.29);
    const shell = ctx.createLinearGradient(-45, 0, 45, 0);
    shell.addColorStop(0, palette.wall);
    shell.addColorStop(.35, palette.wall);
    shell.addColorStop(1, palette.shadowStroke);
    ctx.beginPath();
    ctx.moveTo(-45, 0);
    ctx.bezierCurveTo(-38, 17, -21, 32, 0, 32);
    ctx.bezierCurveTo(20, 32, 38, 17, 45, 0);
    ctx.closePath();
    ctx.fillStyle = shell;
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(0, 0, 45, 19, 0, 0, TAU);
    ctx.fillStyle = palette.roof;
    ctx.fill();
    ctx.stroke();

    const basin = ctx.createLinearGradient(0, -16, 0, 17);
    basin.addColorStop(0, palette.shadowStroke);
    basin.addColorStop(.65, palette.wall);
    basin.addColorStop(1, palette.roof);
    ctx.beginPath();
    ctx.ellipse(0, 0, 40, 15.5, 0, 0, TAU);
    ctx.fillStyle = basin;
    ctx.fill();
    ctx.stroke();
    ctx.beginPath();
    ctx.moveTo(-32, -8);
    ctx.quadraticCurveTo(-18, 12, 1, 11);
    ctx.moveTo(31, -9);
    ctx.quadraticCurveTo(16, 13, 1, 11);
    ctx.moveTo(-7, -15);
    ctx.quadraticCurveTo(-7, 2, 1, 11);
    ctx.stroke();

    ctx.beginPath();
    ctx.moveTo(-28, 4);
    ctx.lineTo(1, -27);
    ctx.lineTo(29, 5);
    ctx.moveTo(1, -27);
    ctx.lineTo(1, 11);
    ctx.stroke();
    ctx.beginPath();
    ctx.ellipse(1, -27, 5, 3.8, 0, 0, TAU);
    ctx.fillStyle = palette.roof;
    ctx.fill();
    ctx.stroke();
    ctx.restore();
    ctx.restore();
  }

  function radarWithArtwork(radar, palette, ratio) {
    const {box} = radar;
    const artwork = document.createElement("canvas");
    artwork.width = Math.ceil(box.w * ratio);
    artwork.height = Math.ceil(box.h * ratio);
    const ctx = artwork.getContext("2d");
    ctx.setTransform(ratio, 0, 0, ratio, -box.x * ratio, -box.y * ratio);
    drawRadarStation(ctx, radar, palette);
    return {...radar, artwork, pixelRatio: ratio};
  }

  function drawWater(ctx, map, palette) {
    ctx.fillStyle = palette.water;
    ctx.fill(map.river.path);
    ctx.strokeStyle = palette.bank;
    ctx.lineWidth = 1.1;
    ctx.stroke(map.river.path);
    ctx.save();
    ctx.clip(map.river.path);
    ctx.globalAlpha = .58;
    for (let i = 8; i < map.river.cross.length - 3; i += 13) {
      const {x, y, angle} = map.river.cross[i];
      ctx.save();
      ctx.translate(x, y);
      ctx.rotate(angle);
      ctx.beginPath();
      ctx.moveTo(-6, 0);
      ctx.lineTo(5, 0);
      ctx.moveTo(2, -2.6);
      ctx.lineTo(5, 0);
      ctx.lineTo(2, 2.6);
      ctx.stroke();
      ctx.restore();
    }
    ctx.restore();
    if (!map.bridge) return;
    const {x, y, across, span} = map.bridge;
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(across);
    ctx.fillStyle = palette.roof;
    ctx.strokeStyle = palette.line;
    ctx.lineWidth = 1.15;
    ctx.fillRect(-span - 8, -3.5, 2 * span + 16, 7);
    ctx.strokeRect(-span - 8, -3.5, 2 * span + 16, 7);
    ctx.fillStyle = palette.wall;
    for (const end of [-span - 7, span + 7]) {
      ctx.fillRect(end - 1.75, -5, 3.5, 10);
      ctx.strokeRect(end - 1.75, -5, 3.5, 10);
    }
    ctx.restore();
  }

  function mapLabel(ctx, map, occupied, text, x, y, angle, color, palette) {
    const w = ctx.measureText(text).width + 8;
    const h = 13;
    const sin = Math.abs(Math.sin(angle));
    const cos = Math.abs(Math.cos(angle));
    const box = boxAt(x, y, w * cos + h * sin, h * cos + w * sin);
    if (box.x < 8 || box.y < 8 || box.x + box.w > map.width - 8 || box.y + box.h > map.height - 8
      || !dryLot(map.river, box, 2) || occupied.some(other => intersects(box, other, 4))) return false;
    occupied.push(box);
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(angle);
    ctx.strokeStyle = palette.base;
    ctx.lineWidth = 2.4;
    ctx.strokeText(text, 0, 0);
    ctx.fillStyle = color;
    ctx.fillText(text, 0, 0);
    ctx.restore();
    return true;
  }

  function waterLabel(ctx, map, occupied, label, station, clearance, color, palette) {
    const distance = map.river.half + Math.hypot(ctx.measureText(label).width + 8, 13) / 2 + clearance;
    const nx = -Math.sin(station.angle);
    const ny = Math.cos(station.angle);
    for (const offset of [distance, -distance, distance + 12, -distance - 12]) {
      if (mapLabel(ctx, map, occupied, label, station.x + nx * offset, station.y + ny * offset, 0, color, palette)) return true;
    }
    return false;
  }

  function lotLabel(ctx, map, occupied, label, box, palette) {
    const x = box.x + box.w / 2;
    return mapLabel(ctx, map, occupied, label, x, box.y + box.h + 12, 0, palette.line, palette)
      || mapLabel(ctx, map, occupied, label, x, box.y - 12, 0, palette.line, palette);
  }

  function drawLabels(ctx, map, palette) {
    ctx.save();
    ctx.font = '600 9px "Noto Sans Mono", "DejaVu Sans Mono", monospace';
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    const occupied = map.occupied.slice();
    for (const fraction of [.33, .22, .44]) {
      const station = map.river.cross[Math.round(fraction * (map.river.cross.length - 1))];
      if (waterLabel(ctx, map, occupied, "River", station, 4, palette.bank, palette)) break;
    }
    if (map.bridge) waterLabel(ctx, map, occupied, "Bridge", map.bridge, 17, palette.line, palette);
    const compact = map.width < 640;
    if (map.radar) lotLabel(ctx, map, occupied, compact ? "R-07" : "Radar R-07", map.radar.box, palette);
    for (const building of map.buildings) {
      const {name, code} = siteTypes[building.type];
      const id = code + "-" + String(building.id).padStart(2, "0");
      if (compact || !lotLabel(ctx, map, occupied, name + " " + id, building.box, palette)) {
        lotLabel(ctx, map, occupied, id, building.box, palette);
      }
    }
    let labels = 0;
    const limit = compact ? 4 : 7;
    for (const level of map.levels.filter(level => level.major)) {
      const half = Math.floor(level.segments.length / 2);
      for (let i = 0; i < level.segments.length && labels < limit; i += 11) {
        const [[x1, y1], [x2, y2]] = level.segments[(half + i) % level.segments.length];
        let angle = Math.atan2(y2 - y1, x2 - x1);
        if (angle > Math.PI / 2) angle -= Math.PI;
        if (angle < -Math.PI / 2) angle += Math.PI;
        if (mapLabel(ctx, map, occupied, level.elevation + " m", (x1 + x2) / 2, (y1 + y2) / 2, angle, palette.major, palette)) {
          labels += 1;
          break;
        }
      }
    }
    ctx.restore();
  }

  let map;
  function render() {
    if (root.dataset.background === "space") {
      window.MIHOMO_RADAR = null;
      return;
    }
    const rect = stage.getBoundingClientRect();
    if (rect.width < 1 || rect.height < 1) return;
    if (!map || rect.width !== map.width || rect.height !== map.height) {
      const fixed = [".draft-title", ".draft-notes", ".ghost-word"].flatMap(selector => {
        const box = document.querySelector(selector)?.getBoundingClientRect();
        return box?.width ? [{x: box.left - rect.left, y: box.top - rect.top, w: box.width, h: box.height}] : [];
      });
      map = createMap(rect.width, rect.height, seed, fixed);
    }
    const ratio = Math.min(window.devicePixelRatio || 1, 2);
    canvas.width = Math.ceil(map.width * ratio);
    canvas.height = Math.ceil(map.height * ratio);
    context.setTransform(ratio, 0, 0, ratio, 0, 0);
    context.lineCap = "round";
    context.lineJoin = "round";
    const palette = readPalette();
    window.MIHOMO_RADAR = map.radar && radarWithArtwork(map.radar, palette, ratio);
    drawContours(context, map, palette);
    drawWater(context, map, palette);
    for (const building of map.buildings) drawBuilding(context, building, palette);
    drawLabels(context, map, palette);
  }

  new ResizeObserver(render).observe(stage);
  new MutationObserver(render).observe(root, {attributes: true, attributeFilter: ["data-palette", "data-appearance", "data-background"]});
  const legend = document.querySelector(".draft-elevation-ramp");
  if (legend) {
    const low = ELEVATIONS[0][0];
    const high = ELEVATIONS[ELEVATIONS.length - 1][0];
    const stops = ELEVATIONS.map(([elevation, rgb]) => `rgb(${rgb.join(" ")}) ${100 * (elevation - low) / (high - low)}%`);
    legend.style.backgroundImage = `linear-gradient(to right, ${stops.join(", ")})`;
  }
  render();
})();
