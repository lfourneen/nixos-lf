import {randomFrom} from "./space-render.js";
import {galacticStars} from "./space-galaxy.js";
import {photonTable} from "./space-remnants.js";
import {bodies} from "./space-bodies.js";
import {solarPositions} from "./space-planets.js";
import {deepSky, lens, pulsar} from "./space-deep.js";

const vertex = `#version 300 es
void main(){
  vec2 corner=vec2((gl_VertexID<<1)&2,gl_VertexID&2);
  gl_Position=vec4(corner*2.-1.,0.,1.);
}`;

const shared = `#version 300 es
precision highp float;
precision highp sampler2D;
out vec4 frag;
uniform sampler2D uNoise, uSky, uMaterial;
uniform vec2 size, center;
uniform float unit, pixel, t, seed, roll;
const float PI=3.14159265359, TAU=6.28318530718;
float sat(float v){return clamp(v,0.,1.);}
float sq(float v){return v*v;}
float bell(float v){return exp(-v*v);}
float ramp(float a,float b,float x){float r=sat((x-a)/(b-a));return r*r*(3.-2.*r);}
mat2 turn(float a){float c=cos(a),s=sin(a);return mat2(c,s,-s,c);}
float hash(vec2 p){
  vec3 q=fract(vec3(p.xyx)*vec3(.1031,.1030,.0973));
  q+=dot(q,q.yzx+33.33);
  return fract((q.x+q.y)*q.z);
}
vec2 coord(){
  return (vec2(gl_FragCoord.x,size.y-gl_FragCoord.y)-center)/unit;
}
// Adjacent z slices of the periodic lattice share one bilinear fetch.
float noise3(vec3 p){
  vec3 i=floor(p),f=fract(p);
  f=f*f*(3.-2.*f);
  vec2 uv=i.xy+vec2(37,17)*i.z+f.xy;
  vec2 n=textureLod(uNoise,(uv+.5)/256.,0.).rg;
  return mix(n.r,n.g,f.z);
}
const mat3 twist=mat3(0.,.8,.6, -.8,.36,-.48, -.6,-.48,.64);
float fbm(vec3 p){
  float a=.51, v=0.;
  for(int i=0;i<6;i++){
    v+=a*noise3(p);
    p=twist*p*2.035+7.32;
    a*=.5;
  }
  return v;
}
float ridges(vec3 p){
  float a=.52, v=0.;
  for(int i=0;i<5;i++){
    v+=a*abs(noise3(p)*2.-1.);
    p=twist*p*2.15-1.75;
    a*=.51;
  }
  return v;
}
vec3 starsAt(vec2 p) {
  vec2 uv=(p*unit+center)/size;
  vec4 s=texture(uSky,vec2(uv.x,1.-uv.y));
  // A different period and phase per star. The halo follows the core.
  float phi=s.a*TAU;
  float v=.34*sin(t*(3.1+4.3*s.a)+phi*9.)+.15*sin(t*8.25+phi*5.);
  return s.rgb*(1.+v*sat(4.*s.a));
}
vec3 farDust(vec2 p) {
  vec3 k=vec3(p,seed);
  float band=bell((p.y+.36*p.x+.38+(noise3(k*2.4)-.5)*.65)*1.8);
  float depth=band*sq(fbm(k*3.1))*.68;
  return vec3(.006,.010,.025)+depth*mix(vec3(.135,.068,.11),vec3(.054,.17,.31),noise3(k*4.));
}
vec3 maskedSky(vec2 p,float visibility) {
  if(visibility>=1.)return starsAt(p);
  return mix(farDust(p),starsAt(p),visibility);
}
vec3 temper(vec3 c) {return 1.-exp(-max(c,vec3(0.)));}
`;

// Bake the far field at the actual framebuffer resolution. Alpha stores the
// phase of the dominant light in a pixel, so the dark dust stays still.
const starMap = `
vec4 cluster(vec2 p,float cell,float chance,float brightness,float scale){
  vec2 id=floor(p/cell);
  float key=hash(id+seed);
  if(key>chance) return vec4(0.);
  vec2 offset=vec2(hash(id+13.72),hash(37.1-id));
  vec2 q=(fract(p/cell)-.14-.72*offset)*cell;
  float d=length(q), power=pow(hash(id+4.3),5.);
  float radius=(.31+power*.45)*scale;
  float core=bell(d/radius);
  float rays=exp(-min(abs(q.x),abs(q.y))*3.)*exp(-d/(3.5*scale));
  float halo=(.19*exp(-d/(radius*2.8))+.035*exp(-d/(radius*6.)))*power;
  float v=brightness*(core*(.32+power)+halo+rays*power*max(0.,brightness-1.)*.65);
  v*=ramp(.16,.09,d/cell);
  vec3 color=mix(vec3(.46,.68,1.),vec3(.98,.98,1.),ramp(.08,.64,offset.x));
  color=mix(color,vec3(1.,.66,.37),ramp(.67,.97,offset.x));
  return vec4(v*color, v>.005 ? .26+.74*hash(id+21.768) : 0.);
}
void main(){
  vec2 p=coord();
  vec3 k=vec3(p,seed);
  float band=bell((p.y+.36*p.x+.38+(noise3(k*2.4)-.5)*.65)*1.8);
  float gas=fbm(k*3.1);
  float depth=band*sq(gas)*.68;
  vec3 haze=farDust(p);
  vec2 pt=gl_FragCoord.xy/pixel;
  vec4 a=cluster(pt,8.,.16+depth,.39,.96);
  vec4 b=cluster(pt+53.,19.,.30+depth,.7,1.1);
  vec4 c=cluster(pt-14.,62.,.48,1.08,1.25);
  vec4 d=cluster(pt+37.,166.,.45,1.68,1.75);
  frag=vec4(haze+a.rgb+b.rgb+c.rgb+d.rgb,max(max(a.a,b.a),max(c.a,d.a)));
}`;

function makeProgram(gl, source, vertexSource = null) {
  function shader(type, body) {
    const object = gl.createShader(type);
    gl.shaderSource(object, body);
    gl.compileShader(object);
    if (!gl.getShaderParameter(object, gl.COMPILE_STATUS)) {
      const error = gl.getShaderInfoLog(object);
      gl.deleteShader(object);
      throw new Error(error);
    }
    return object;
  }
  const result = gl.createProgram();
  for (const part of [shader(gl.VERTEX_SHADER, vertexSource || vertex), shader(gl.FRAGMENT_SHADER, vertexSource ? source : shared + source)]) {
    gl.attachShader(result, part);
    gl.deleteShader(part);
  }
  gl.linkProgram(result);
  if (!gl.getProgramParameter(result, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(result));
  const fields = new Map();
  for (let i = 0; i < gl.getProgramParameter(result, gl.ACTIVE_UNIFORMS); i++) {
    const name = gl.getActiveUniform(result, i).name;
    fields.set(name, gl.getUniformLocation(result, name));
  }
  return {result, fields};
}

function noiseTable(seed) {
  const random = randomFrom(seed);
  const texels = new Uint8Array(256 * 256 * 2);
  for (let i = 0; i < texels.length; i += 2) texels[i] = random() * 256;
  for (let y = 0; y < 256; y++) for (let x = 0; x < 256; x++) {
    texels[(y * 256 + x) * 2 + 1] = texels[(((y + 17) & 255) * 256 + ((x + 37) & 255)) * 2];
  }
  return texels;
}

export function spaceGL(canvas, scene) {
  const gl = canvas.getContext("webgl2", {
    depth: false, stencil: false, antialias: false, alpha: false, powerPreference: "low-power",
  });
  if (!gl) return null;
  const {id, seed} = scene;
  const cloud = deepSky[id];
  const material = cloud || (id === "black-hole" ? lens : id === "neutron-star" ? pulsar : bodies[id]);
  const shader = makeProgram(gl, material.draw);
  const sky = makeProgram(gl, starMap);
  const gas = cloud && makeProgram(gl, material.bake);
  const stars = id === "milky-way" && galacticStars(gl, makeProgram, seed);
  const buffer = gl.createFramebuffer();
  const textures = [];
  const maxSize = gl.getParameter(gl.MAX_TEXTURE_SIZE);
  const random = randomFrom(seed);
  const phase = random() * 27;
  const orbits = id === "solar-system" && solarPositions(seed);
  let geometry;
  function texture(slot, w, h, internal = gl.RGBA8, format = gl.RGBA, type = gl.UNSIGNED_BYTE, data = null) {
    gl.activeTexture(gl.TEXTURE0 + slot);
    const tex = textures[slot] ??= gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, tex);
    for (const axis of [gl.TEXTURE_WRAP_S, gl.TEXTURE_WRAP_T]) {
      gl.texParameteri(gl.TEXTURE_2D, axis, slot === 0 ? gl.REPEAT : gl.CLAMP_TO_EDGE);
    }
    for (const filter of [gl.TEXTURE_MIN_FILTER, gl.TEXTURE_MAG_FILTER]) gl.texParameteri(gl.TEXTURE_2D, filter, internal === gl.R32F ? gl.NEAREST : gl.LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, internal, w, h, 0, format, type, data);
    return tex;
  }
  texture(0, 256, 256, gl.RG8, gl.RG, gl.UNSIGNED_BYTE, noiseTable(seed));
  if (id === "black-hole") {
    const observer = 64;
    const {table, escape, angles, impacts, impactStep, angleStep} = photonTable(observer);
    if (impacts > maxSize) throw new Error("ray table exceeds texture limit");
    texture(2, angles, impacts, gl.R32F, gl.RED, gl.FLOAT, table);
    texture(3, 1, impacts, gl.R32F, gl.RED, gl.FLOAT, escape);
    gl.useProgram(shader.result);
    gl.uniform1i(shader.fields.get("uEscape"), 3);
    gl.uniform1f(shader.fields.get("observer"), observer);
    gl.uniform2f(shader.fields.get("rayStep"), angleStep, impactStep);
  }
  function drawPass(pass, time, view, target = null, w = canvas.width, h = canvas.height) {
    gl.bindFramebuffer(gl.FRAMEBUFFER, target ? buffer : null);
    if (target) {
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, target, 0);
      if (gl.checkFramebufferStatus(gl.FRAMEBUFFER) !== gl.FRAMEBUFFER_COMPLETE) throw new Error("incomplete sky map");
    }
    gl.viewport(0, 0, w, h);
    gl.useProgram(pass.result);
    const field = name => pass.fields.get(name) ?? null;
    gl.uniform1i(field("uNoise"), 0);
    gl.uniform1i(field("uSky"), 1);
    gl.uniform1i(field("uMaterial"), 2);
    gl.uniform2f(field("size"), w, h);
    gl.uniform2f(field("center"), view.x * view.ratio, view.y * view.ratio);
    gl.uniform1f(field("unit"), view.unit * view.ratio);
    gl.uniform1f(field("pixel"), view.ratio);
    gl.uniform1f(field("roll"), view.roll);
    gl.uniform1f(field("sinPitch"), view.sinPitch);
    gl.uniform1f(field("seed"), phase);
    gl.uniform1f(field("t"), time);
    if (orbits && pass === shader) gl.uniform4fv(field("orbit[0]"), orbits(time));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
  return {
    maxSize,
    dispose() {
      gl.useProgram(null);
      gl.deleteFramebuffer(buffer);
      for (const tex of textures) gl.deleteTexture(tex);
      for (const pass of [sky, shader, gas]) if (pass) gl.deleteProgram(pass.result);
      if (stars) stars.dispose();
    },
    draw(time, view) {
      if (gl.isContextLost()) return;
      if (view !== geometry) {
        drawPass(sky, 0, view, texture(1, canvas.width, canvas.height));
        if (gas) {
          const side = Math.min(maxSize, 3072, Math.ceil(view.unit * view.ratio * 3));
          drawPass(gas, 0, view, texture(2, side, side), side, side);
        }
        geometry = view;
      }
      drawPass(shader, time, view);
      if (stars) stars.draw(time, view);
    },
  };
}
