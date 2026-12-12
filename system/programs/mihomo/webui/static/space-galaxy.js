import {randomFrom, TAU} from "./space-render.js";

// One static vertex buffer holds orbital elements and photometry. The
// camera projects the disk, old central bulge and young clusters in 3D.
const vertex = `#version 300 es
precision highp float;
layout(location=0) in vec4 elements;
layout(location=1) in vec4 star;
uniform float t, unit, pixel;
uniform vec2 size, center;
uniform sampler2D uMaterial;
out vec3 energy;
out float halo;
void main() {
  float r=elements.x, speed=elements.w;
  float az=elements.y+speed*t;
  float height=elements.z;
  vec2 disk=r*vec2(cos(az),sin(az));
  float z=.82849*disk.y+.56*height;
  vec2 view=vec2(disk.x,.56*disk.y-.82849*height);
  mat2 tilt=mat2(.891568,-.452886,.452886,.891568);
  vec2 q=tilt*view;
  float d=length(view);
  vec2 ndc=(center+unit*q)/size*2.-1.;
  gl_Position=vec4(ndc.x,-ndc.y,0.,1.);
  float pattern=az-.020*t/(.68+.46*r);
  float opacity=textureLod(uMaterial,.5+r*vec2(cos(pattern),sin(pattern))/3.,0.).a;
  float extinction=1.-opacity*clamp(.80-7.*height,.19,.98);
  float visible=smoothstep(.069,.134,d)*(1.-smoothstep(1.04,1.39,r));
  float phase=star.w;
  float scintillation=1.+.29*sin(t*(2.6+2.7*star.z)+phase)+.12*sin(phase*4.+t*6.);
  vec3 blue=mix(vec3(.29,.52,1.),vec3(.87,.933,1.),smoothstep(.07,.59,star.x));
  vec3 color=mix(blue,vec3(1.,.531,.238),smoothstep(.55,.96,star.x));
  float footprint=clamp(unit/(495.*pixel),.58,1.7);
  energy=color*star.y*visible*extinction*scintillation*footprint;
  halo=star.z;
  gl_PointSize=clamp(pixel*footprint*(2.58+2.1*star.z+17.*pow(star.z,9.))*(1.+.14*z),2.,52.);
}`;

const fragment = `#version 300 es
precision highp float;
in vec3 energy;
in float halo;
out vec4 frag;
void main(){
  vec2 q=gl_PointCoord-.5;
  float r=length(q);
  float hot=pow(halo,9.);
  float core=exp(-dot(q,q)*(31.+256.*hot));
  float spike=exp(-min(abs(q.x),abs(q.y))*64.)*exp(-r*8.);
  float glow=hot*(.19*exp(-r*5.2)+.21*spike);
  frag=vec4(energy*(core+glow)*(1.-smoothstep(.32,.5,r)),0.);
}`;

function starCatalog(seed) {
  const random = randomFrom(seed ^ 0x5cd44e37);
  const data = new Float32Array(8 * 160000);
  const gaussian = () => random() + random() + random() + random() - 2;
  let offset = 0;
  function add(radius, angle, height, tint, intensity, cluster = false) {
    const m = random();
    const bright = m ** 31;
    const size = .55 * m ** 5 + .45 * m ** 270;
    const omega = .020 / (.68 + .46 * radius) * (1.05 + .34 * gaussian() + (cluster ? 0 : .07));
    data[offset++] = radius;
    data[offset++] = angle;
    data[offset++] = height;
    data[offset++] = omega;
    data[offset++] = tint;
    data[offset++] = intensity * (.066 + .135 * m * m + .71 * bright);
    data[offset++] = size;
    data[offset++] = random() * TAU;
  }
  const spiral = r => 3.67 * Math.log(.13 + r);
  for (let i = 0; i < 86000; i++) {
    const r = .11 + 1.22 * Math.sqrt(random());
    const arm = (i % 2) * Math.PI + (i % 6 < 2 ? 1.51 : 0);
    add(r, spiral(r) + arm + gaussian() * .35, gaussian() * .045,
      .045 + random() * .64, .94);
  }
  for (let i = 0; i < 28000; i++) {
    const r = .10 + random() * 1.18;
    add(r, random() * TAU, gaussian() * .093, .24 + random() * .73, .63);
  }
  for (let i = 0; i < 26000; i++) {
    const r = .058 + .47 * random() ** 1.75;
    add(r, random() * TAU, gaussian() * (.058 + .17 * r), .54 + random() * .44, .65);
  }
  // Associations of young blue stars stay close to their parent's orbit.
  for (let i = 0; i < 250; i++) {
    const r = .22 + random() * .96;
    const az = spiral(r) + Math.PI * (i % 2) + gaussian() * .235;
    const h = .047 * gaussian();
    const tint = random() < .24 ? .78 : .12;
    for (let j = 0; j < 80; j++) {
      add(r + gaussian() * .017, az + gaussian() * .063, h + gaussian() * .014,
        tint + random() * .24, 1.19, true);
    }
  }
  return data;
}

export function galacticStars(gl, makeProgram, seed) {
  const program = makeProgram(gl, fragment, vertex);
  const vao = gl.createVertexArray();
  gl.bindVertexArray(vao);
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  const stars = starCatalog(seed);
  gl.bufferData(gl.ARRAY_BUFFER, stars, gl.STATIC_DRAW);
  for (let i = 0; i < 2; i++) {
    gl.vertexAttribPointer(i, 4, gl.FLOAT, false, 32, 16 * i);
    gl.enableVertexAttribArray(i);
  }
  gl.bindVertexArray(null);
  const count = stars.length / 8;
  function draw(time, view) {
    const {result, fields} = program;
    gl.useProgram(result);
    gl.uniform1f(fields.get("t"), time);
    gl.uniform1f(fields.get("unit"), view.unit * view.ratio);
    gl.uniform1f(fields.get("pixel"), view.ratio);
    gl.uniform2f(fields.get("size"), gl.drawingBufferWidth, gl.drawingBufferHeight);
    gl.uniform2f(fields.get("center"), view.x * view.ratio, view.y * view.ratio);
    gl.uniform1i(fields.get("uMaterial"), 2);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE);
    gl.bindVertexArray(vao);
    gl.drawArrays(gl.POINTS, 0, count);
    gl.bindVertexArray(null);
    gl.disable(gl.BLEND);
  }
  return {
    draw,
    dispose() {
      gl.deleteBuffer(buffer);
      gl.deleteVertexArray(vao);
      gl.deleteProgram(program.result);
    },
  };
}
