export const TAU = Math.PI * 2;

export function randomFrom(seed) {
  let state = seed >>> 0;
  return () => {
    state = (state + 0x6D2B79F5) >>> 0;
    let bit = Math.imul(state ^ (state >>> 15), state | 1);
    bit ^= bit + Math.imul(bit ^ (bit >>> 7), bit | 61);
    return ((bit ^ (bit >>> 14)) >>> 0) / 4294967296;
  };
}

const mix = (a, b, amount) => a + (b - a) * amount;
const ease = value => value * value * (3 - 2 * value);

export function noiseFrom(seed) {
  const random = randomFrom(seed);
  const values = Float32Array.from({length: 4096}, random);
  const sample = (index, x) => mix(values[index & 4095], values[(index + 1) & 4095], x);
  return (x, y, z = 0) => {
    const i = Math.floor(x);
    const j = Math.floor(y);
    const k = Math.floor(z);
    const base = i + 57 * j + 113 * k;
    const u = ease(x - i);
    const v = ease(y - j);
    const w = ease(z - k);
    return mix(mix(sample(base, u), sample(base + 57, u), v), mix(sample(base + 113, u), sample(base + 170, u), v), w);
  };
}

export function fractal(noise, x, y, z = 0, octaves = 4) {
  let sum = 0;
  let weight = .5;
  let total = 0;
  for (let band = 0; band < octaves; band += 1) {
    sum += noise(x, y, z) * weight;
    total += weight;
    x *= 2.03;
    y *= 2.03;
    z *= 2.03;
    weight *= .51;
  }
  return sum / total;
}

export function glow(ctx, x, y, radius, color, alpha) {
  const light = ctx.createRadialGradient(x, y, 0, x, y, radius);
  light.addColorStop(0, `rgb(${color} / ${alpha})`);
  light.addColorStop(.28, `rgb(${color} / ${alpha * .48})`);
  light.addColorStop(.65, `rgb(${color} / ${alpha * .10})`);
  light.addColorStop(1, `rgb(${color} / 0)`);
  ctx.fillStyle = light;
  ctx.fillRect(x - radius, y - radius, radius * 2, radius * 2);
}

const DEFAULT_LIGHT = [-.58, -.40, .71];

export function createSphere({resolution = 240, tilt = 0, pitch = 0, emissive = false, sample}) {
  // Generate the surface material in body coordinates. Each frame maps the
  // visible hemisphere back to this material after applying axial rotation.
  const rows = Math.min(256, Math.max(64, resolution));
  const columns = 2 * rows;
  const colors = new Uint8ClampedArray(rows * columns * 3);
  const longitude = Array.from({length: columns}, (_, i) => (i / columns - .5) * TAU);
  const sin = longitude.map(Math.sin);
  const cos = longitude.map(Math.cos);
  for (let row = 0; row < rows; row += 1) {
    const latitude = (row / (rows - 1) - .5) * Math.PI;
    const y = Math.sin(latitude);
    const radius = Math.cos(latitude);
    for (let col = 0; col < columns; col += 1) {
      colors.set(sample(radius * sin[col], y, radius * cos[col]), (row * columns + col) * 3);
    }
  }

  const canvas = document.createElement("canvas");
  const size = resolution + 2;
  canvas.width = size;
  canvas.height = size;
  const context = canvas.getContext("2d");
  const image = context.createImageData(size, size);
  const half = resolution / 2;
  const center = size / 2;
  const count = size * size;
  const coordinates = new Float32Array(count * 5);
  const sinTilt = Math.sin(tilt);
  const cosTilt = Math.cos(tilt);
  const sinPitch = Math.sin(pitch);
  const cosPitch = Math.cos(pitch);
  for (let row = 0; row < size; row += 1) {
    for (let col = 0; col < size; col += 1) {
      const index = row * size + col;
      const dx = (col + .5 - center) / half;
      const dy = (row + .5 - center) / half;
      const distance = Math.hypot(dx, dy);
      const coverage = Math.max(0, Math.min(1, .5 + (1 - distance) * half));
      if (!coverage) continue;

      const normalScale = 1 / Math.max(1, distance);
      const x = dx * normalScale;
      const y = dy * normalScale;
      const z = Math.sqrt(Math.max(0, 1 - x * x - y * y));
      const rotatedX = x * cosTilt + y * sinTilt;
      const rotatedY = y * cosTilt - x * sinTilt;
      const surfaceY = Math.max(-1, Math.min(1, rotatedY * cosPitch + z * sinPitch));
      const u = (.5 + Math.atan2(rotatedX, z * cosPitch - rotatedY * sinPitch) / TAU) * columns;
      const v = (.5 + Math.asin(surfaceY) / Math.PI) * (rows - 1);
      coordinates.set([x, y, z, u, v], index * 5);
      image.data[index * 4 + 3] = Math.round(coverage * 255);
    }
  }

  let previousSpin;
  let previousLight;
  return (ctx, {x = 0, y = 0, radius, spin = 0, light = DEFAULT_LIGHT}) => {
    const [lx, ly, lz] = light;
    if (spin !== previousSpin || (!emissive && light.some((value, i) => value !== previousLight?.[i]))) {
      previousSpin = spin;
      previousLight = [lx, ly, lz];
      const shift = ((spin / TAU) % 1 + 1) % 1 * columns;
      for (let index = 0; index < count; index += 1) {
        const offset = index * 4;
        if (!image.data[offset + 3]) continue;
        const from = index * 5;
        const nx = coordinates[from];
        const ny = coordinates[from + 1];
        const nz = coordinates[from + 2];
        const u = (coordinates[from + 3] - shift + columns) % columns;
        const v = coordinates[from + 4];
        const col = Math.floor(u);
        const row = Math.floor(v);
        const east = (col + 1) % columns;
        const south = Math.min(rows - 1, row + 1);
        const a = (row * columns + col) * 3;
        const b = (row * columns + east) * 3;
        const c = (south * columns + col) * 3;
        const d = (south * columns + east) * 3;
        const diffuse = Math.max(0, nx * lx + ny * ly + nz * lz);
        const shade = emissive ? .62 + .38 * Math.sqrt(nz) : .035 + .89 * diffuse + .075 * Math.sqrt(diffuse);
        for (let color = 0; color < 3; color += 1) {
          image.data[offset + color] = shade * mix(mix(colors[a + color], colors[b + color], u - col),
            mix(colors[c + color], colors[d + color], u - col), v - row);
        }
      }
      context.putImageData(image, 0, 0);
    }
    const extent = radius * size / resolution;
    ctx.drawImage(canvas, x - extent, y - extent, 2 * extent, 2 * extent);
  };
}
