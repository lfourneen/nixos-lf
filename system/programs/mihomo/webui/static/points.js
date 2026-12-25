import {randomFrom, TAU} from "./space-render.js";

const mix = (a, b, t) => a.map((v, i) => v + t * (b[i] - v));
const distance = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

// Sample each rigid part once, in its own coordinates. A little jitter breaks
// up the grid without making the surface sparkle randomly between frames.
export class PointCloud {
  constructor(step, seed) {
    this.step = step;
    this.random = randomFrom(seed);
    this.points = [];
  }

  dot([x, y, z], normal, power = 1, accent = false) {
    const [nx, ny, nz] = normal || [0, 0, 0];
    const size = .78 + .46 * this.random();
    const gain = power * (.34 + this.random() ** 2);
    this.points.push({x, y, z, nx, ny, nz, size, gain, accent});
  }

  row(a, b, power = 1, accent = false) {
    const count = Math.max(1, Math.round(distance(a, b) / (.85 * this.step)));
    for (let i = 0; i < count; i++) this.dot(mix(a, b, i / count), null, power, accent);
  }

  // Bilinear panels, wound so that (b - a) x (d - a) faces out.
  patch(a, b, c, d, power = 1) {
    const u = b.map((v, i) => v - a[i]), v = d.map((x, i) => x - a[i]);
    const n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
    const length = Math.hypot(...n);
    if (!length) return;
    const normal = n.map(x => x / length);
    const columns = Math.max(1, Math.round((distance(a, b) + distance(c, d)) / (2 * this.step)));
    const rows = Math.max(1, Math.round((distance(a, d) + distance(b, c)) / (2 * this.step)));
    for (let j = 0; j < rows; j++) {
      for (let i = 0; i < columns; i++) {
        const s = (i + .18 + .64 * this.random()) / columns;
        const t = (j + .18 + .64 * this.random()) / rows;
        this.dot(mix(mix(a, b, s), mix(d, c, s), t), normal, power);
      }
    }
  }

  // Revolve [height, radius] pairs around Y. The slope supplies the normal
  // for everything from a flat flange to the inside of the reflector.
  lathe(profile, power = 1) {
    for (let i = 1; i < profile.length; i++) {
      const [y, r] = profile[i - 1], [end, outer] = profile[i];
      const dy = end - y, dr = outer - r, length = Math.hypot(dy, dr);
      const rows = Math.max(1, Math.round(length / this.step));
      for (let j = 0; j < rows; j++) {
        const count = Math.round(TAU * (r + dr * (j + .5) / rows) / this.step);
        const start = this.random();
        for (let k = 0; k < count; k++) {
          const a = TAU * (k + start + .5 * this.random()) / count;
          const c = Math.cos(a), s = Math.sin(a);
          const t = (j + .2 + .6 * this.random()) / rows;
          const radius = r + dr * t;
          this.dot([radius * c, y + dy * t, radius * s], [dy * c / length, -dr / length, dy * s / length], power);
        }
      }
    }
  }

  ring(y, r, power = 1, accent = false) {
    const count = Math.round(TAU * r / (.85 * this.step));
    for (let i = 0; i < count; i++) {
      const a = TAU * i / count;
      this.dot([r * Math.cos(a), y, r * Math.sin(a)], null, power, accent);
    }
  }

  // Join beveled cross sections along X. Stations specify x, center height,
  // half height and half width. Longitudinal ridges catch the light.
  shell(z, stations, power = 1) {
    const section = [[-1,-.65], [-1,.65], [-.55,1], [.55,1], [1,.65], [1,-.65], [.55,-1], [-.55,-1]];
    let last;
    for (const [x, y, h, w] of stations) {
      const rim = section.map(([dy, dz]) => [x, y + dy * h, z + dz * w]);
      if (last) {
        for (let i = 0; i < rim.length; i++) {
          const j = (i + 1) % rim.length;
          this.patch(last[i], rim[i], rim[j], last[j], power);
          if (i % 2 === 1) this.row(last[i], rim[i], 1.12 * power);
        }
      }
      last = rim;
    }
    for (const [x, y, h, w] of [stations[0], stations.at(-1)]) {
      const sign = x === stations[0][0] ? -1 : 1;
      for (let i = 0; i < 3.6 * h * w / this.step ** 2; i++) {
        const u = this.random() * 2 - 1, v = this.random() * 2 - 1;
        if (Math.abs(u) + Math.abs(v) < 1.65) this.dot([x, y + u * h, z + v * w], [sign, 0, 0], power);
      }
    }
  }
}

// The cards are transparent. Accumulate small, soft discs into one reusable
// buffer, so even dense clouds need only one canvas upload per frame.
export function pointLayer(ctx, {ink, accent, scale, radius, depth, distance = Infinity}) {
  const {width, height} = ctx.canvas;
  const frame = ctx.createImageData(width, height);
  const pixels = frame.data;
  const colors = [ink, accent].map(hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)));
  const perspective = 1 / distance;

  function splat(x, y, r, alpha, color) {
    const x0 = Math.max(0, Math.ceil(x - r)), x1 = Math.min(width - 1, x + r);
    const y0 = Math.max(0, Math.ceil(y - r)), y1 = Math.min(height - 1, y + r);
    const falloff = alpha / (r * r);
    for (let v = y0; v <= y1; v++) {
      const row = alpha - (v - y) ** 2 * falloff;
      for (let u = x0; u <= x1; u++) {
        const coverage = row - (u - x) ** 2 * falloff;
        if (coverage <= 0) continue;
        const i = (v * width + u) * 4;
        // A faint edge of a passing point shouldn't recolor a bright one.
        if (coverage * 255 >= pixels[i + 3]) {
          pixels[i] = color[0];
          pixels[i + 1] = color[1];
          pixels[i + 2] = color[2];
        }
        pixels[i + 3] += (255 - pixels[i + 3]) * coverage;
      }
    }
  }

  // Rotate normals with each part, stripping the uniform scale used for
  // escorts. The light stays above and to the left of the viewer.
  function draw(cloud, pose, opacity = 1) {
    const m = pose.toFloat64Array();
    const normalScale = 1 / Math.hypot(m[0], m[1], m[2]);
    for (const p of cloud.points) {
      const z = m[2] * p.x + m[6] * p.y + m[10] * p.z + m[14];
      const nx = (m[0] * p.nx + m[4] * p.ny + m[8] * p.nz) * normalScale;
      const ny = (m[1] * p.nx + m[5] * p.ny + m[9] * p.nz) * normalScale;
      const nz = (m[2] * p.nx + m[6] * p.ny + m[10] * p.nz) * normalScale;
      const diffuse = Math.max(0, -.46 * nx - .72 * ny + .52 * nz);
      const highlight = Math.max(0, -.26 * nx - .41 * ny + .87 * nz) ** 2;
      const shine = (highlight * highlight * highlight) ** 2;
      // Rows of rivets have no surface normal. They still fade with depth.
      const facing = Math.max(.06, Math.min(1, .55 + nz));
      const shade = p.nx || p.ny || p.nz ? facing * (.22 + diffuse + 1.3 * shine) : 1;
      const light = Math.max(.26, Math.min(1.3, .83 + .5 * z / depth));
      const alpha = opacity * p.gain * (p.accent ? 1.35 : shade * light);
      if (alpha < .025) continue;
      const zoom = 1 / (1 - z * perspective);
      const x = (m[0] * p.x + m[4] * p.y + m[8] * p.z + m[12]) * scale * zoom;
      const y = (m[1] * p.x + m[5] * p.y + m[9] * p.z + m[13]) * scale * zoom;
      const r = radius * p.size * Math.sqrt(zoom) * (p.accent ? 1.38 : 1);
      splat(width / 2 + x, height / 2 + y, r, Math.min(1, alpha), colors[p.accent ? 1 : 0]);
    }
  }

  function flush() {
    ctx.putImageData(frame, 0, 0);
    pixels.fill(0);
  }
  return {draw, flush};
}

// Only the dial behind the model uses continuous strokes.
export function reticle(ctx, x, y, radius, ink, angle = 0) {
  ctx.save();
  ctx.translate(x, y);
  ctx.rotate(angle);
  ctx.scale(radius / 110, radius / 110);
  ctx.globalCompositeOperation = "destination-over";
  ctx.strokeStyle = ink;
  ctx.globalAlpha = .22;
  ctx.lineWidth = .85;
  ctx.beginPath();
  ctx.arc(0, 0, 93, 0, TAU);
  ctx.stroke();
  ctx.globalAlpha = .36;
  ctx.lineWidth = 2.8;
  for (let i = 0; i < 4; i++) {
    const a = (i + .32) * TAU / 4;
    ctx.beginPath();
    ctx.arc(0, 0, 109, a, a + .42);
    ctx.stroke();
  }
  ctx.lineWidth = 1;
  ctx.beginPath();
  for (let i = 0; i < 96; i++) {
    if (i % 24 >= 7 && i % 24 <= 15) continue;
    const a = TAU * i / 96, c = Math.cos(a), s = Math.sin(a);
    ctx.moveTo(c * 107, s * 107);
    ctx.lineTo(c * 111, s * 111);
  }
  ctx.stroke();
  ctx.restore();
}
