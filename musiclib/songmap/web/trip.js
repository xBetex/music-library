// Step inside the song. Every picture is made from the one before: pulled, twisted and faded a little, with new shapes
// drawn on top. The music decides how hard it pulls and what the shapes are.
//
// On flicker: beats move the shapes and never flash the screen, and the brightness of every part of the picture can only
// change slowly, whatever the music or your hands do (see `steady`). Fast flashing can trigger seizures, so keep it that way when changing anything here.

import { createHands } from './hands.js';

const TAU = Math.PI * 2;
const mix = (a, b, t) => a + (b - a) * t;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x));
const smooth = (a, b, x) => { const t = clamp((x - a) / (b - a)); return t * t * (3 - 2 * t); };

// How each world moves. Per frame at 60 a second: zoom (towards you), spin and swirl (around the middle), flow (wandering),
// fall. keep: how much of a picture is left a frame later. folds, fold: mirrors of the kaleidoscope, and how strong it is.
const WORLDS = [
  { name: 'Tunnel', zoom: 0.020, spin: 0.0026, swirl: 0.003, flow: 0.0014, fall: 0, keep: 0.982, folds: 6, fold: 0 },
  { name: 'Hypercube', zoom: 0.011, spin: -0.0030, swirl: 0.006, flow: 0.0012, fall: 0, keep: 0.945, folds: 6, fold: 0.8 },
  { name: 'Water', zoom: 0.0025, spin: 0.0004, swirl: 0.003, flow: 0.0050, fall: 0, keep: 0.980, folds: 4, fold: 0 },
  { name: 'Smoke', zoom: 0.0030, spin: 0.0006, swirl: 0.005, flow: 0.0070, fall: -0.0018, keep: 0.985, folds: 2, fold: 0.5 },
  { name: 'Flower', zoom: 0.0085, spin: 0.0030, swirl: 0.002, flow: 0.0014, fall: 0, keep: 0.935, folds: 12, fold: 0.5 },
  { name: 'Shards', zoom: 0.0045, spin: 0.0008, swirl: 0, flow: 0.0018, fall: 0.0050, keep: 0.945, folds: 4, fold: 0.35 },
];
const PARTS = [48, 27];                              // in how many parts the brightness is held steady
const MOVES = ['zoom', 'spin', 'swirl', 'flow', 'fall', 'keep', 'fold'];
const PARTNER = [1, 0, 4, 2, 2, 3];                  // where a world goes at a drop, and comes back from
const LIKES = [                                     // the first that fits decides
  [/psy|trance|techno|rave|drum and bass|dnb|breakbeat/, 1],
  [/reggae|dub\b|ska\b|rocksteady|lovers rock|ambient|downtempo|chill|trip hop|dream/, 2],
  [/hip.?hop|boom bap|\brap\b|trap|grime|drill|conscious|gangsta/, 3],
  [/psychedelic|beatlesque|progressive|prog\b|baroque|mpb|samba|bossa|tropic|soul|funk|jazz|blues|folk|r&b|afro|classic(al)?\b(?! rock)|opera|baile/, 4],
  [/rock|metal|punk|grunge|hardcore|emo|shoegaze/, 5],
  [/./, 0],
];
const MOODS = { nature: 2, heartbreak: 5, loneliness: 2, dreams: 4, faith: 4 };

export function worldOf(song) {
  const genres = song.genres.join(' ; ');
  const byGenre = LIKES.find(([words]) => words.test(genres))?.[1];
  const byMood = MOODS[song.about?.[0]];
  if (byGenre === undefined) return byMood ?? (song.bright < 0.5 ? 2 : 0);
  return byGenre === 1 || byGenre === 3 || byMood === undefined ? byGenre : byMood;
}

// ---- Shaders ---------------------------------------------------------------------------------------------------------
const VERTEX = `#version 300 es
  void main() { vec2 p = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0; gl_Position = vec4(p, 0, 1); }`;

const COMMON = `#version 300 es
  precision highp float;
  const float TAU = 6.2831853;
  uniform vec2 res; uniform float time, bass, treble, pulse, energy, open_;
  uniform vec3 inks[3];
  uniform sampler2D wordsA, wordsB; uniform vec4 placeA, placeB; uniform vec2 showA, showB;  // x, y, size, turn; clear, melting
  uniform sampler2D catA, catB; uniform vec4 placeCat; uniform vec4 cat;    // a visitor: x, y, size, turn; shown, facing, shape, between two pictures
  out vec4 o;
  mat2 turned(float a) { float c = cos(a), s = sin(a); return mat2(c, s, -s, c); }
  float hash(vec2 p) { p = fract(p * vec2(123.34, 456.21)); p += dot(p, p + 45.32); return fract(p.x * p.y); }
  vec3 ink(float t) {                                // the song's three colours, one flowing into the next
    vec3 w = pow(0.5 + 0.5 * cos(TAU * (t - vec3(0.0, 1.0, 2.0) / 3.0)), vec3(1.6));
    return (inks[0] * w.x + inks[1] * w.y + inks[2] * w.z) / (w.x + w.y + w.z);
  }
  vec2 wordAt(vec2 p, vec4 place) { vec2 q = turned(-place.w) * (p - place.xy) / place.z; return vec2(q.x, q.y * 2.0) * 0.5 + 0.5; }
  vec4 catAt(vec2 p) {                               // the visitor, without the shadow it may have; colours already times alpha
    if (cat.x <= 0.0) return vec4(0);
    vec2 q = turned(-placeCat.w) * (p - placeCat.xy) / placeCat.z; q.x *= cat.y;
    vec2 uv = q * vec2(0.5, 0.5 * cat.z) + 0.5;
    if (any(lessThan(uv, vec2(0.0))) || any(greaterThan(uv, vec2(1.0)))) return vec4(0);
    vec4 c = mix(texture(catA, uv), texture(catB, uv), cat.w);
    float fur = max(smoothstep(0.45, 0.8, c.a), smoothstep(0.10, 0.30, dot(c.rgb, vec3(0.34))));   // the shadow is black and faint
    return c * fur * cat.x;
  }
  float inside(vec2 uv) { vec2 e = step(vec2(0), uv) * step(uv, vec2(1)); return e.x * e.y; }
`;

const MELT = COMMON + `
  uniform sampler2D before, map_; uniform float frames, zoom, spin, swirl, flow, fall, keep, hue, seed, arriving, blend, travel;
  uniform vec2 middle; uniform int worldA, worldB; uniform vec3 corners[16];
  uniform vec4 palms[2], drags[2], tips[10];       // x, y, there, open; how far it moved in this picture; a fingertip: to where, from where

  float line(float d, float w) { d = abs(d) / w; return exp(-d * d); }
  float segment(vec2 p, vec2 a, vec2 b) { vec2 v = b - a, w = p - a; return length(w - v * clamp(dot(w, v) / dot(v, v), 0.0, 1.0)); }
  float polygon(vec2 p, float sides) { float a = atan(p.y, p.x), s = TAU / sides; return cos(floor(0.5 + a / s) * s - a) * length(p); }

  // Each world gives how much new ink goes here, and which of the song's colours.
  vec2 tunnel(vec2 p) {                              // rings near the middle; the pull turns them into a tunnel
    float sides = 3.0 + floor(seed * 5.0), r = 0.15 + 0.16 * pulse + 0.05 * bass;
    float d = polygon(turned(time * 0.35) * p, sides) - r, e = polygon(turned(-time * 0.22 + 1.0) * p, sides) - r * 0.55;
    float spokes = line(sin(atan(p.y, p.x) * sides + time), 0.10) * smoothstep(0.55, 0.1, length(p)) * treble;
    float band = smoothstep(-0.1, 0.5, sin(travel * 9.0)), other = smoothstep(-0.1, 0.5, -sin(travel * 9.0));     // with gaps, or it fills up
    return vec2(line(d, 0.012 + 0.014 * bass) * band + 0.8 * line(e, 0.008) * other + 0.35 * spokes, travel * 0.48 + 0.33 * other + length(p) * 0.3);
  }
  vec2 hypercube(vec2 p) {                           // the 32 edges of a cube in four dimensions
    float most = 0.0, tone = 0.0;
    for (int i = 0; i < 16; i++) for (int b = 1; b < 16; b <<= 1) {
      if ((i & b) != 0) continue;
      vec3 from = corners[i], to = corners[i | b];
      float l = line(segment(p, from.xy, to.xy), 0.005 + 0.006 * from.z) * (0.45 + 0.55 * from.z);
      if (l > most) { most = l; tone = float(b) * 0.09 + from.z * 0.3; }
    }
    return vec2(most, tone + time * 0.05);
  }
  vec2 water(vec2 p) {                               // light on the floor of a pool, and drops falling into it
    vec2 q = p * 1.5; float t = time * 0.45;
    for (int i = 0; i < 4; i++) { float k = float(i) + 1.0; q += 0.42 * vec2(sin(q.y * 1.7 * k * 0.7 + t * 1.1 + k), cos(q.x * 1.5 * k * 0.7 - t + k * 2.0)) / k * 1.6; }
    float light = pow(0.5 + 0.5 * sin(q.x * 2.2 + q.y * 1.8), 7.0);
    vec2 c = 0.7 * vec2(sin(floor(travel) * 2.4), cos(floor(travel) * 3.7)) * vec2(res.x / res.y, 1.0) * 0.8;
    float age = fract(travel), ring = line(length(p - c) - age * 1.3, 0.02 + 0.03 * age) * (1.0 - age);
    return vec2(light * (0.18 + 0.30 * energy) + ring * 0.8, q.x * 0.10 + time * 0.03 + ring * 0.3);
  }
  vec2 smoke(vec2 p) {                               // glowing threads that the wandering currents pull into smoke
    float most = 0.0, tone = 0.0;
    for (int i = 0; i < 6; i++) {
      float k = float(i), t = time * (0.16 + 0.025 * k) + k * 1.7 + seed * 9.0;
      vec2 c = vec2(sin(t * 1.3 + k) * res.x / res.y * 0.72, cos(t + k * 2.2) * 0.6 - 0.12), v = p - c;
      float r = 0.05 + 0.11 * pulse * (0.6 + 0.4 * sin(k * 2.0)) + 0.03 * sin(t * 3.0), d = length(v) - r * (1.0 + 0.25 * sin(3.0 * atan(v.y, v.x) + t * 4.0));
      float l = max(line(d, 0.007 + 0.006 * bass), 0.85 * exp(-pow(length(v) / 0.022, 2.0)));
      if (l > most) { most = l; tone = k * 0.17; }
    }
    return vec2(most, tone + time * 0.04);
  }
  vec2 flower(vec2 p) {                              // the flower of life, and a merkaba turning in it
    float R = 0.27 * (1.0 + 0.10 * pulse + 0.05 * sin(time * 0.5)), most = 0.0;
    vec2 q = turned(time * 0.10) * p;
    for (int i = -2; i <= 2; i++) for (int j = -2; j <= 2; j++) {
      vec2 c = R * vec2(float(i) + 0.5 * float(j), 0.8660254 * float(j));
      if (length(c) < 2.1 * R) most = max(most, line(length(q - c) - R, 0.005 + 0.004 * bass));
    }
    most = max(most, line(length(q) - 3.0 * R, 0.007));
    vec2 u = turned(-time * 0.27) * p, v = turned(time * 0.27 + TAU / 6.0) * p;
    float star = max(line(polygon(u, 3.0) - 0.30 - 0.08 * pulse, 0.008), line(polygon(v, 3.0) - 0.30 - 0.08 * pulse, 0.008));
    return vec2(max(most * 0.75, star), length(p) * 0.45 - time * 0.06 + star * 0.33);
  }
  vec2 shards(vec2 p) {                              // broken glass, falling
    vec2 q = p * (2.2 + seed) + vec2(0.3 * sin(time * 0.2), travel * 1.2), cell = floor(q); float near = 9.0, next = 9.0; vec2 id = vec2(0);
    for (int i = -1; i <= 1; i++) for (int j = -1; j <= 1; j++) {
      vec2 c = cell + vec2(i, j), h = vec2(hash(c), hash(c + 7.7));
      float d = length(q - c - 0.5 - 0.42 * sin(TAU * h + time * 0.35 + pulse * 0.9));
      if (d < near) { next = near; near = d; id = c; } else if (d < next) next = d;
    }
    float h = hash(id + 3.1), edge = line(next - near, 0.035 + 0.05 * bass);
    return vec2(edge * (0.35 + 0.65 * h) + step(0.86, h) * 0.22 * energy, h * 0.6 + time * 0.03);
  }
  vec2 world(int which, vec2 p) {
    return which == 0 ? tunnel(p) : which == 1 ? hypercube(p) : which == 2 ? water(p) : which == 3 ? smoke(p) : which == 4 ? flower(p) : shards(p);
  }
  vec3 shifted(vec3 c, float a) {                    // the colours wander as a picture gets older
    const vec3 k = vec3(0.57735); float s = sin(a), d = cos(a);
    return max(c * d + cross(k, c) * s + k * dot(k, c) * (1.0 - d), 0.0);
  }
  void main() {
    vec2 p = (2.0 * gl_FragCoord.xy - res) / res.y, q = p - middle;
    float r = length(q);
    q = turned((spin + swirl * exp(-1.6 * r)) * frames) * q * (1.0 - zoom * frames);
    q += flow * frames * vec2(sin(q.y * 2.3 + time * 0.50) + 0.5 * sin(q.y * 4.7 - time * 0.7 + q.x * 1.7) + 0.32 * sin(q.y * 11.0 + time * 0.9 - q.x * 3.1),
                              sin(q.x * 2.1 - time * 0.45) + 0.5 * sin(q.x * 5.1 + time * 0.6 + q.y * 1.3) + 0.32 * sin(q.x * 10.3 - time * 0.8 + q.y * 2.7));
    q += middle + vec2(0, fall * frames);
    for (int i = 0; i < 2; i++) {                    // a hand drags the picture along, and a fist draws it in
      vec2 v = p - palms[i].xy; float d = dot(v, v), near = exp(-d / 0.10) * palms[i].z;
      q -= drags[i].xy * near * 0.85;
      q += v * (1.0 - palms[i].w) * exp(-d / 0.28) * palms[i].z * 0.030 * frames;
    }
    vec3 old = shifted(texture(before, (q * res.y / res + 1.0) * 0.5).rgb, hue * frames) * pow(keep, frames);

    vec2 w = world(worldA, p);
    if (blend > 0.0) { vec2 v = world(worldB, p); w = vec2(max(w.x * (1.0 - blend), v.x * blend), mix(w.y, v.y, blend)); }
    float much = 1.0 - pow(1.0 - 0.42 * clamp(w.x, 0.0, 1.0), frames);
    vec3 now = mix(old, ink(w.y) * (0.95 + 0.35 * w.x), much);

    vec2 grid = floor(gl_FragCoord.xy / 2.0);        // the treble, as sparks where there is light already; the pull draws them out
    float spark = step(1.0 - 0.00016 * treble * frames, hash(grid + fract(time * 7.13) * 61.0)) * smoothstep(0.02, 0.3, dot(old, vec3(0.34)));
    now = mix(now, vec3(1.3), spark);

    vec2 a = wordAt(p, placeA), b = wordAt(p, placeB);          // words leave their colour behind, and melt when they go
    now = mix(now, ink(time * 0.05 + 0.15) * 1.25, clamp(texture(wordsA, a).a * inside(a) * showA.y * frames, 0.0, 1.0));
    now = mix(now, ink(time * 0.05 + 0.15) * 1.25, clamp(texture(wordsB, b).a * inside(b) * showB.y * frames, 0.0, 1.0));

    for (int i = 0; i < 10; i++) {                   // and its fingertips draw with light
      float there = palms[i / 5].z; if (there < 0.02) continue;
      float l = line(segment(p, tips[i].zw, tips[i].xy), 0.011) * there * (0.35 + 0.65 * palms[i / 5].w);
      now = mix(now, ink(time * 0.05 + float(i) * 0.09) * 1.35, 1.0 - pow(1.0 - 0.55 * l, frames));
    }

    float fur = catAt(p).a;                          // it leaves its shape behind in colours
    now = mix(now, ink(time * 0.11 + 0.5) * 1.1, 1.0 - pow(1.0 - 0.085 * fur, frames));

    if (arriving > 0.0) now = max(now, texture(map_, gl_FragCoord.xy / res).rgb * arriving);    // on the way in: your stars
    o = vec4(min(now, vec3(1.6)), 1);
  }`;

// What the melting picture looks like on the screen: through the kaleidoscope, and from closer by or further away.
const LOOK = COMMON + `
  uniform sampler2D picture, steady; uniform vec2 screen; uniform float folds, fold, turn, closer, soft, guard;
  vec3 see(vec2 p) {                                 // colours part a little towards the edges, and light spreads
    vec2 k = res.y / res; float s = (0.0025 + 0.006 * treble + 0.010 * open_) * dot(p, p);
    vec3 c = vec3(textureLod(picture, (p * (1.0 - s) * k + 1.0) * 0.5, soft).r, textureLod(picture, (p * k + 1.0) * 0.5, soft).g, textureLod(picture, (p * (1.0 + s) * k + 1.0) * 0.5, soft).b);
    vec2 uv = (p * k + 1.0) * 0.5;
    return c + 0.30 * textureLod(picture, uv, max(3.0, soft)).rgb + 0.28 * textureLod(picture, uv, 5.0).rgb;
  }
  vec3 look(vec2 p) {
    p *= closer * (1.0 - 0.05 * bass * exp(-dot(p, p)) - 0.05 * open_);
    vec3 c = see(p);
    if (fold > 0.01) {
      float s = TAU / folds, a = abs(mod(atan(p.y, p.x) + turn, s) - 0.5 * s) + turn * 0.3;
      c = mix(c, see(length(p) * vec2(cos(a), sin(a))), fold);
    }
    return 1.0 - exp(-1.45 * c);
  }
`;

// The brightness of each part of the screen, now and as it slowly follows. A few pixels are enough.
const STEADY = LOOK + `
  uniform float follow; uniform vec2 parts;
  void main() {
    vec2 uv = gl_FragCoord.xy / parts;
    float now = dot(look((2.0 * uv - 1.0) * vec2(screen.x / screen.y, 1.0)), vec3(0.2126, 0.7152, 0.0722));
    o = vec4(mix(textureLod(steady, uv, 0.0).r, now, follow), now, 0, 1);
  }`;

const SHOW = LOOK + `
  void word(inout vec3 c, sampler2D words, vec2 p, vec4 place, float clear) {
    if (clear <= 0.0) return;
    vec2 uv = wordAt(p, place); float in_ = inside(uv);
    c *= 1.0 - 0.62 * clear * in_ * smoothstep(0.0, 0.35, textureLod(words, uv, 4.5).a);       // a soft shadow, to read them by
    c = mix(c, vec3(1.0, 0.985, 0.95), texture(words, uv).a * in_ * clear);
  }
  void main() {
    vec2 p = (2.0 * gl_FragCoord.xy - screen) / screen.y;
    vec3 c = look(p);
    vec4 light = textureLod(steady, gl_FragCoord.xy / screen, 0.0);
    c = min(c * pow(clamp((light.r + 0.02) / (light.g + 0.02), 0.25, 2.5), guard), vec3(1));
    c *= 1.0 - 0.28 * smoothstep(0.7, 2.0, length(p));
    vec2 raw = (2.0 * gl_FragCoord.xy - screen) / screen.y;
    vec4 kitty = catAt(raw);                         // lit by the colours around it
    vec3 glow_ = textureLod(picture, (raw * res.y / res + 1.0) * 0.5, 6.0).rgb + 0.25 * ink(time * 0.05);
    c = mix(c, kitty.rgb / max(kitty.a, 0.001) * (0.85 + 0.35 * bass) * (0.55 + 1.5 * glow_), kitty.a);
    word(c, wordsA, raw, placeA, showA.x); word(c, wordsB, raw, placeB, showB.x);
    c += (hash(gl_FragCoord.xy + fract(time)) - 0.5) / 255.0;     // no bands in the dark parts
    o = vec4(c, 1);
  }`;

// ---- The trip --------------------------------------------------------------------------------------------------------
export function createTrip({ audio, meter, map, calm, leaving, home = 'the map', small = false }) {
  const canvas = document.createElement('canvas'), hint = document.createElement('p');
  canvas.id = 'trip';
  hint.id = 'triphint';
  canvas.hidden = hint.hidden = true;
  document.body.append(canvas, hint);
  let gl, melt, steadyP, show, pictures, lights, mapTexture, empty;
  let crawling = false;                              // the browser draws without the graphics card
  let on = false, scale = 1, W = 0, H = 0, song = null, ahead = null, asked = 0;
  let time = 0, travel = 0, turn = 0, arriving = 0, visible = 0, slow = 0, frames = 0;
  let at = 0, to = 0, blend = 0, own = 0, chosen = null, changedAt = -99, seed = 0.5, seedTo = 0.5, drops = 0, open = 0, spinWay = 1;
  let strength = clamp(parseFloat(localStorage.getItem('tripStrength')) || (calm ? 0.35 : 1), 0.2, 2);
  const now = { ...WORLDS[0] }, ear = { bass: 0, treble: 0, energy: 0.5, pulse: 0 };
  const inks = Array.from({ length: 3 }, () => [0.5, 0.5, 0.5]);
  let inksTo = inks.map(c => [...c]);

  function start() {
    gl = canvas.getContext('webgl2', { antialias: false, alpha: false, powerPreference: 'high-performance' });
    if (!gl || !gl.getExtension('EXT_color_buffer_float')) { gl = null; return false; }
    const card = gl.getExtension('WEBGL_debug_renderer_info');
    crawling = /swiftshader|basic render|llvmpipe|software/i.test(card ? gl.getParameter(card.UNMASKED_RENDERER_WEBGL) : '');
    const program = fragment => {
      const p = gl.createProgram();
      for (const [kind, text] of [[gl.VERTEX_SHADER, VERTEX], [gl.FRAGMENT_SHADER, fragment]]) {
        const shader = gl.createShader(kind);
        gl.shaderSource(shader, text);
        gl.compileShader(shader);
        if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(shader));
        gl.attachShader(p, shader);
      }
      gl.linkProgram(p);
      if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
      const slots = {};
      for (let i = gl.getProgramParameter(p, gl.ACTIVE_UNIFORMS); i--;) {
        const { name, type } = gl.getActiveUniform(p, i), slot = gl.getUniformLocation(p, name);
        slots[name.replace('[0]', '')] = value => type === gl.FLOAT ? gl.uniform1f(slot, value) : type === gl.FLOAT_VEC2 ? gl.uniform2fv(slot, value)
          : type === gl.FLOAT_VEC3 ? gl.uniform3fv(slot, value) : type === gl.FLOAT_VEC4 ? gl.uniform4fv(slot, value) : gl.uniform1i(slot, value);
      }
      return { p, slots };
    };
    [melt, steadyP, show] = [MELT, STEADY, SHOW].map(program);
    gl.bindVertexArray(gl.createVertexArray());
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, true);
    mapTexture = texture(gl.CLAMP_TO_EDGE);
    empty = texture(gl.CLAMP_TO_EDGE);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, 1, 1, 0, gl.RGBA, gl.UNSIGNED_BYTE, new Uint8Array(4));
    for (const w of words) w.texture = empty;
    lights = [0, 1].map(() => target(...PARTS, false));
    return true;
  }
  function texture(wrap, small = gl.LINEAR) {
    const t = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, t);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, small);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, wrap);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, wrap);
    return t;
  }
  function target(w, h, small = true) {
    const t = texture(small ? gl.MIRRORED_REPEAT : gl.CLAMP_TO_EDGE, small ? gl.LINEAR_MIPMAP_LINEAR : gl.LINEAR), f = gl.createFramebuffer();
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA16F, w, h, 0, gl.RGBA, gl.HALF_FLOAT, null);
    if (small) gl.generateMipmap(gl.TEXTURE_2D);
    gl.bindFramebuffer(gl.FRAMEBUFFER, f);
    gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, t, 0);
    gl.clearColor(0, 0, 0, 1);
    gl.clear(gl.COLOR_BUFFER_BIT);
    return { t, f, w, h };
  }
  function resize() {
    canvas.width = Math.round(innerWidth * Math.min(1.5, devicePixelRatio));
    canvas.height = Math.round(innerHeight * Math.min(1.5, devicePixelRatio));
    const k = scale * Math.min(1, 1600 / canvas.width), w = Math.max(16, Math.round(canvas.width * k)), h = Math.max(16, Math.round(canvas.height * k));
    if (w === W && h === H) return;
    const old = pictures;
    [W, H] = [w, h];
    pictures = [0, 1].map(() => target(W, H));
    if (old) {                                       // the picture goes on in the new size
      gl.bindFramebuffer(gl.READ_FRAMEBUFFER, old[0].f);
      gl.bindFramebuffer(gl.DRAW_FRAMEBUFFER, pictures[0].f);
      gl.blitFramebuffer(0, 0, old[0].w, old[0].h, 0, 0, W, H, gl.COLOR_BUFFER_BIT, gl.LINEAR);
      for (const o of old) { gl.deleteTexture(o.t); gl.deleteFramebuffer(o.f); }
    }
  }

  // ---- Words: two at a time, so that one can melt while the next appears ---------------------------------------------
  const paper = document.createElement('canvas'), pen = paper.getContext('2d');
  paper.width = 1536;
  paper.height = 768;
  const words = [0, 1].map(() => ({ texture: null, from: 0, until: -99, x: 0, y: 0, dx: 0, dy: 0, size: 1, lean: 0, text: '' }));
  let turnOf = 0, lineShown = -1, count = 0, titleUntil = -1;
  function write(text, until, big = false) {
    const word = words[turnOf ^= 1], list = text.split(' ');
    let rows = [], font = 150;
    for (; font >= 60; font -= 15) {                 // the largest that fits
      pen.font = `600 ${font}px "Segoe UI Variable Display", "Segoe UI", system-ui, sans-serif`;
      rows = [''];
      for (const w of list) {
        const longer = rows.at(-1) ? `${rows.at(-1)} ${w}` : w;
        if (pen.measureText(longer).width > paper.width - 90 && rows.at(-1)) rows.push(w); else rows[rows.length - 1] = longer;
      }
      if (rows.length * font * 1.15 < paper.height - 60 && rows.every(r => pen.measureText(r).width < paper.width - 60) && rows.length <= (font > 110 ? 2 : 4)) break;
    }
    pen.clearRect(0, 0, paper.width, paper.height);
    pen.textAlign = 'center';
    pen.textBaseline = 'middle';
    pen.fillStyle = '#fff';
    rows.forEach((r, i) => pen.fillText(r, paper.width / 2, paper.height / 2 + (i - (rows.length - 1) / 2) * font * 1.15));
    if (word.texture !== empty) gl.deleteTexture(word.texture);
    word.texture = texture(gl.CLAMP_TO_EDGE, gl.LINEAR_MIPMAP_LINEAR);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, paper);
    gl.generateMipmap(gl.TEXTURE_2D);
    count++;
    const wide = innerWidth / innerHeight, angle = count * 2.39996, size = Math.min(big ? 1.15 : 0.95, wide * 0.85), room = Math.max(0, wide - size);
    Object.assign(word, { text, from: time, until: time + until, size, lean: big ? 0 : 0.05 * Math.sin(angle * 1.7),
                          x: big ? 0 : Math.cos(angle) * room * 0.55, y: big ? 0 : (count % 2 ? 1 : -1) * (0.20 + 0.28 * Math.abs(Math.sin(angle))), dx: Math.cos(angle * 0.7) * 0.022, dy: 0.018 });
    canvas.dataset.words = text;
  }
  function sing() {
    if (!ahead || audio.paused) return;
    const t = audio.currentTime + 0.12, i = ahead.words.findIndex(([from, until]) => t >= from && t < until);
    if (i === lineShown) return;
    for (const w of words) if (w.until > time + 0.1 && i >= 0) w.until = time + 0.1;
    lineShown = i;
    if (i >= 0) {
      write(ahead.words[i][2], ahead.words[i][1] - t);
      const said = ahead.words[i][2].toLowerCase().split(/[^\p{L}]+/u);
      if (CLIPS.some(c => c.words.some(w => said.includes(w)))) callCat();       // it heard its name
    }
  }
  const clear = w => smooth(0, 0.35, time - w.from) * (1 - smooth(0, 0.5, time - w.until));
  const melting = w => time < w.from || time > w.until + 0.9 ? 0 : time > w.until - 0.15 ? 0.30 : 0.035;

  // ---- Visitors: now and then somebody drifts by, without weight -----------------------------------------------------
  // Each is a transparent video (.webm) in the folder map/visitors beside the library, and also comes when a line of the
  // lyrics has a word of its name in it. Without any, nobody comes.
  const CLIPS = [];
  const kitty = { clip: null, since: 0, next: 30, calls: 0, mixed: 0, every: 0.08, seenAt: 0, pictures: [null, null] };
  let invited = '', calling = false, whose = 0;
  async function fetchCat() {                        // also at every C: a video put into the folder since then comes along
    const names = await fetch('visitors').then(r => r.json()).catch(() => null);
    if (!names || kitty.clip || names.join('/') === invited) return;
    invited = names.join('/');
    whose = 0;
    for (const old of CLIPS.splice(0)) old.video.removeAttribute('src');
    for (const [i, name] of names.entries()) {
      const video = Object.assign(document.createElement('video'), { muted: true, playsInline: true, preload: 'auto', src: `visitor/${i}` });
      const clip = { video, name, from: 0, get rate() { return Math.min(0.5, this.until / 10); }, get until() { return Math.min(8, video.duration || 1); },
                     words: name.toLowerCase().split(/[^\p{L}]+/u).filter(w => w.length > 2) };
      video.onerror = () => clip.missing = true;
      CLIPS.push(clip);
    }
  }
  async function askCat() {                          // C: each in turn, and a word if one can't come
    if (kitty.clip || calling) return;
    calling = true;
    await fetchCat();
    if (!CLIPS.length) {
      calling = false;
      return on && tell('No cats yet: in musiclib, Library > Your own cats opens the folder for them', 5);
    }
    const next = CLIPS[whose++ % CLIPS.length];
    for (let n = 0; n < 50 && next && !next.missing && next.video.readyState < 2; n++) await new Promise(r => setTimeout(r, 100));
    calling = false;
    if (!on) return;
    if (next?.missing) tell(`This browser can't play the video "${next.name}". It has to be a .webm in VP9 or VP8`, 6);
    else if (!callCat(next?.video.readyState > 1 ? next : null) && !kitty.clip) tell('The cat is not here yet', 2);
  }
  function callCat(chosen = null) {
    const ready = chosen ? [chosen] : CLIPS.filter(c => !c.missing && c.video?.readyState > 1);
    if (kitty.clip || !ready.length) return false;
    const clip = ready[kitty.calls++ % ready.length], v = clip.video, luck = Math.random;
    Object.assign(kitty, { clip, lasts: (clip.until - clip.from) / clip.rate, since: -1, way: luck() < 0.5 ? 1 : -1, high: luck() * 0.7 - 0.35, lean: luck() * 0.5 - 0.25,
                           spin: (luck() < 0.5 ? 1 : -1) * (0.1 + 0.8 * luck()), size: 0.62 + 0.28 * luck(), pictures: [empty, empty], own: [] });
    v.pause();
    v.currentTime = clip.from;
    v.playbackRate = clip.rate;
    v.addEventListener('seeked', () => {
      if (kitty.clip !== clip) return;
      kitty.since = time;
      v.play().catch(() => {});
      const take = now_ => {                         // each new picture of the video; the one before it fades into it
        if (kitty.clip !== clip) return;
        const t = kitty.own.length < 2 ? texture(gl.CLAMP_TO_EDGE) : kitty.pictures[0];
        if (kitty.own.length < 2) kitty.own.push(t);
        gl.bindTexture(gl.TEXTURE_2D, t);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, v);
        gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
        kitty.pictures = [kitty.pictures[1] === empty ? t : kitty.pictures[1], t];
        kitty.every = clamp((now_ - kitty.seenAt) / 1000, 0.016, 0.2);
        kitty.seenAt = now_;
        kitty.mixed = 0;
        v.requestVideoFrameCallback(take);
      };
      v.requestVideoFrameCallback(take);
    }, { once: true });
    canvas.dataset.visitor = clip.words.join(' ');
    return true;
  }
  function sendCatAway() {
    kitty.clip?.video.pause();
    for (const t of kitty.own ?? []) gl.deleteTexture(t);
    Object.assign(kitty, { clip: null, own: [], pictures: [empty, empty], next: time + 55 + 70 * Math.random() });
    delete canvas.dataset.visitor;
  }
  function drift(dt) {                               // where it is, for the shaders
    if (!kitty.clip) {
      if (time > kitty.next && !audio.paused) callCat() || (kitty.next = time + 5);
      return { placeCat: [0, 0, 1, 0], cat: [0, 1, 0, 0] };
    }
    if (kitty.since < 0) return { placeCat: [0, 0, 1, 0], cat: [0, 1, 0, 0] };
    const t = (time - kitty.since) / kitty.lasts, wide = canvas.width / canvas.height, { way, size } = kitty;
    if (t >= 1) { sendCatAway(); return { placeCat: [0, 0, 1, 0], cat: [0, 1, 0, 0] }; }
    kitty.mixed = Math.min(1, kitty.mixed + dt / kitty.every);
    const x = way * mix(-(wide + size * 0.25), wide + size * 0.25, t * 0.94 + 0.03 + 0.02 * Math.sin(t * 9));
    return { placeCat: [x, kitty.high * (1 - 2 * t * 0.6) + 0.10 * Math.sin(t * 7 + kitty.lean * 9) + 0.05 * ear.bass, size, kitty.lean + kitty.spin * TAU * (t - 0.5) * 0.9],
             cat: [smooth(0, 0.07, t) * (1 - smooth(0.93, 1, t)), -way, kitty.clip.video.videoWidth / kitty.clip.video.videoHeight || 1.78, kitty.mixed] };
  }

  // ---- Your hands: where they are comes from hands.js ----------------------------------------------------------------
  const palm = () => ({ name: null, there: 0, goal: 0, x: 0, y: 0, tx: 0, ty: 0, dx: 0, dy: 0, open: 1, topen: 1, tips: Array(5).fill([0, 0]), ttips: Array(5).fill([0, 0]), old: Array(5).fill([0, 0]), heard: 0 });
  const palms = [palm(), palm()], grip = { two: 0, both: 0, spread: 0.5, wide: 0.5, angle: null, twist: 0, held: 0, burst: -9 };
  const hands = createHands({ tell: (...what) => tell(...what), place: found => place(found), state: now_ => {
    canvas.dataset.hands = now_;
    if (now_ === 'off') for (const h of palms) h.goal = 0;
  } });
  function place(found) {
    const wide = innerWidth / innerHeight, spot = ([x, y]) => [x * wide * 1.15, y * 1.15], t = performance.now();
    for (const h of palms) if (!found[h.name]) h.goal = 0;
    for (const [name, hand] of Object.entries(found)) {
      const [x, y] = spot([hand.x, hand.y]);
      const h = palms.find(o => o.name === name && (o.there > 0.05 || o.goal)) ?? palms.find(o => !o.goal && o.there > 0.05 && Math.hypot(o.tx - x, o.ty - y) < 0.3) ?? palms.find(o => !o.goal);
      if (!h) continue;
      const tips = hand.tips.map(spot);
      if (h.there < 0.05) Object.assign(h, { x, y, open: hand.open, tips, old: tips, older: tips });       // it comes in where it is, not from where the last one left
      Object.assign(h, { name, tx: x, ty: y, topen: hand.open, ttips: tips, goal: 1, heard: t });
    }
  }
  function grasp(dt) {                               // follow the hands smoothly, and see what the two do together
    const k = 1 - Math.exp(-dt / 0.055), t = performance.now();
    for (const h of palms) {
      if (t - h.heard > 400) h.goal = 0;
      h.there = mix(h.there, h.goal, 1 - Math.exp(-dt / 0.15));
      const [x, y] = [h.x, h.y];
      h.x = mix(h.x, h.tx, k);
      h.y = mix(h.y, h.ty, k);
      [h.dx, h.dy] = [clamp(h.x - x, -0.12, 0.12), clamp(h.y - y, -0.12, 0.12)];
      h.open = mix(h.open, h.topen, 1 - Math.exp(-dt / 0.10));
      h.old = h.older ?? h.tips;                     // from two pictures ago, so that the strokes overlap into a line
      h.older = h.tips;
      h.tips = h.tips.map(([a, b], i) => [mix(a, h.ttips[i][0], k), mix(b, h.ttips[i][1], k)]);
    }
    const [a, b] = palms, both = a.goal && b.goal && a.there > 0.4 && b.there > 0.4;
    grip.two = mix(grip.two, both ? 1 : 0, 1 - Math.exp(-dt / 0.3));
    grip.both = mix(grip.both, both ? 1 : 0, 1 - Math.exp(-dt / 0.6));          // the view follows more slowly than the pull
    grip.wide = mix(grip.wide, grip.spread, 1 - Math.exp(-dt / 0.5));
    grip.twist *= Math.exp(-dt / 0.12);
    if (both) {
      const spread = smooth(0.25, 0.85 * innerWidth / innerHeight + 0.35, Math.hypot(a.x - b.x, a.y - b.y)), faster = (spread - (grip.last ?? spread)) / Math.max(dt, 0.008);
      grip.last = spread;
      grip.spread = mix(grip.spread, spread, 1 - Math.exp(-dt / 0.28));
      if (faster > 2.2 && time - grip.burst > 1.5) { grip.burst = time; open = 1; }    // thrown open
      const angle = Math.atan2(b.y - a.y, b.x - a.x);
      if (grip.angle !== null) grip.twist = mix(grip.twist, clamp(Math.atan2(Math.sin(angle - grip.angle), Math.cos(angle - grip.angle)), -0.08, 0.08), 0.5);
      grip.angle = angle;
    } else grip.angle = grip.last = null;
    const one = palms.find(h => h.goal && h.there > 0.4);
    if (one && !both && one.open < 0.3) grip.held = Math.min(1, grip.held + dt / 0.8);
    else {
      if (grip.held > 0.5 && one && one.open > 0.6 && time - grip.burst > 1.5) { grip.burst = time; open = 1; }        // let go
      grip.held = one && !both && one.open < 0.6 ? grip.held : Math.max(0, grip.held - dt / 0.4);
    }
    canvas.dataset.seen = palms.filter(h => h.goal).length;
    const weight = a.there + b.there;
    return weight > 0.02 ? [(a.x * a.there + b.x * b.there) / weight, (a.y * a.there + b.y * b.there) / weight, Math.min(1, weight)] : [0, 0, 0];
  }

  // ---- The music -----------------------------------------------------------------------------------------------------
  let samples;
  function listen(dt) {
    const node = meter();
    let bass = 0, treble = 0;
    if (node && !audio.paused) {
      samples ??= new Uint8Array(node.frequencyBinCount);
      node.getByteFrequencyData(samples);
      const mean = (a, b) => { let s = 0; for (let i = a; i < b; i++) s += samples[i]; return s / (b - a) / 255; };
      const top = Math.sqrt(audio.volume) || 1;      // the same at any volume
      bass = clamp(mean(1, 3) / Math.max(0.6, top * 0.5 + 0.5)) ** 2.2;
      treble = clamp(mean(40, 130) * 1.9) ** 1.4;
    }
    const ease = (key, goal, up, down) => ear[key] += (goal - ear[key]) * (1 - Math.exp(-dt / (goal > ear[key] ? up : down)));
    ease('bass', bass, 0.10, 0.35);
    ease('treble', treble, 0.08, 0.30);
    let energy = bass * 0.6 + 0.3, pulse = bass * 0.6, build = 0;
    if (ahead?.energy.length) {
      const t = audio.currentTime + 0.05;
      energy = ahead.energy[Math.min(ahead.energy.length - 1, Math.round(t * ahead.steps))] ?? energy;
      pulse = 0;
      while (ahead.beat < ahead.beats.length && ahead.beats[ahead.beat][0] <= t) ahead.beat++;
      while (ahead.beat > 0 && ahead.beats[ahead.beat - 1][0] > t) ahead.beat--;    // after seeking back
      for (let i = ahead.beat - 1; i >= 0 && t - ahead.beats[i][0] < 1; i--) pulse = Math.max(pulse, ahead.beats[i][1] * Math.exp(-(t - ahead.beats[i][0]) / 0.24));
      const coming = ahead.drops.find(d => d > t);
      build = coming === undefined ? 0 : smooth(8, 0, coming - t);
      const passed = ahead.drops.filter(d => d <= t).length;
      if (passed > drops && passed - drops === 1 && !audio.paused) dropped();
      drops = passed;
    }
    ease('pulse', audio.paused ? 0 : pulse, 0.05, 0.16);
    ease('energy', audio.paused ? 0.15 : energy, 0.8, 0.8);
    open *= Math.exp(-dt / 1.3);
    return audio.paused ? 0 : build;
  }
  function dropped() {
    open = 1;
    spinWay = -spinWay;
    seedTo = (seedTo + 0.382) % 1;
    if (chosen === null && time - changedAt > 25) go(to === own ? PARTNER[own] : own);
  }
  function go(world) {
    if (world === to) return;
    if (blend > 0.5) { at = to; blend = 0; }         // still on the way somewhere else
    to = world;
    if (to === at) blend = 0;
    changedAt = time;
    canvas.dataset.world = WORLDS[to].name;
  }
  function paint(s) {                                // a song's three colours: red for warm sounds, through magenta, to blue for bright ones
    const luck = k => { const x = Math.sin(s.id * 12.9898 + k * 78.233) * 43758.5453; return x - Math.floor(x); };
    const first = 12 - 160 * s.bright;
    seedTo = luck(1);
    const third = luck(4) < 0.5 ? first - 45 - 45 * luck(3) : first + 165 + 40 * luck(3);       // a neighbour, or the opposite
    inksTo = [[first, 0.56], [first + 38 + 45 * luck(2), 0.60], [third, 0.55]].map(([h, l]) => hsl(h, 0.95, l));
  }
  const hsl = (h, s, l) => [0, 8, 4].map(n => { const k = (((n + h / 30) % 12) + 12) % 12; return (l - s * Math.min(l, 1 - l) * Math.max(-1, Math.min(k - 3, 9 - k, 1))) ** 1.6; });
  async function load(s) {
    song = s;
    ahead = null;
    lineShown = -1;
    drops = 0;
    paint(s);
    own = worldOf(s);
    if (chosen === null) go(own);
    write(`${s.title} – ${s.artist || 'Unknown artist'}`, 5, true);
    titleUntil = time + 3.5;
    const mine = ++asked;
    try {
      const found = await fetch(`ahead/${s.id}`).then(r => r.ok ? r.json() : Promise.reject(r.status));
      if (mine === asked) ahead = { ...found, beat: 0 }, drops = found.drops.filter(d => d <= audio.currentTime).length;
    } catch { /* then it follows what it hears */ }
  }

  // ---- Every frame ---------------------------------------------------------------------------------------------------
  function corners() {                               // a cube in four dimensions, turning, as seen in two
    const a = time * 0.31, b = time * 0.23, c = time * 0.17, out = new Float32Array(48), big = 0.95 * (1 + 0.22 * ear.pulse);
    for (let i = 0; i < 16; i++) {
      let [x, y, z, w] = [1, 2, 4, 8].map(k => i & k ? 1 : -1);
      [x, w] = [x * Math.cos(a) - w * Math.sin(a), x * Math.sin(a) + w * Math.cos(a)];
      [y, z] = [y * Math.cos(b) - z * Math.sin(b), y * Math.sin(b) + z * Math.cos(b)];
      [z, w] = [z * Math.cos(c) - w * Math.sin(c), z * Math.sin(c) + w * Math.cos(c)];
      [x, z] = [x * Math.cos(c) - z * Math.sin(c), x * Math.sin(c) + z * Math.cos(c)];
      const near = 1 / (2.9 - w), nearer = 2.6 / (3.4 - z * near);
      out.set([x * near * nearer * big * 1.25, y * near * nearer * big * 1.25, clamp((z + w) / 4 + 0.5)], i * 3);
    }
    return out;
  }
  function run({ p, slots }, into, values, textures) {
    gl.useProgram(p);
    gl.bindFramebuffer(gl.FRAMEBUFFER, into ? into.f : null);
    gl.viewport(0, 0, into ? into.w : canvas.width, into ? into.h : canvas.height);
    for (const [name, value] of Object.entries(values)) slots[name]?.(value);
    Object.entries(textures).forEach(([name, t], i) => {
      gl.activeTexture(gl.TEXTURE0 + i);
      gl.bindTexture(gl.TEXTURE_2D, t);
      slots[name]?.(i);
    });
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }
  function frame(dt) {
    if (!on || !gl) return;
    // If it can't keep up, draw it smaller.
    slow = mix(slow, dt, 0.04);
    if (++frames > 90 && slow > 1 / 42 && scale > 0.45) { scale *= 0.8; frames = 0; }
    resize();
    time += dt;
    visible = clamp(visible + dt / 0.9);
    canvas.style.opacity = visible;
    const build = listen(dt), much = strength * (audio.paused ? 0.35 : 1), toward = 1 - Math.exp(-dt / 1.4);
    for (const key of MOVES) now[key] = mix(now[key], WORLDS[to][key], toward);
    for (let i = 0; i < 3; i++) for (let k = 0; k < 3; k++) inks[i][k] = mix(inks[i][k], inksTo[i][k], toward);
    seed = mix(seed, seedTo, toward * 0.6);
    if (to !== at) { blend += dt / 4; if (blend >= 1) { at = to; blend = 0; } }
    travel += dt * (0.10 + 0.25 * ear.energy + 0.25 * ear.bass) * much;
    turn += dt * 0.05 * spinWay * (0.4 + ear.energy) * much;
    if (time > titleUntil) sing();

    const shared = {
      time, bass: ear.bass, treble: ear.treble, pulse: ear.pulse, energy: ear.energy, open_: open, inks: inks.flat(), res: [W, H],
      ...Object.fromEntries(words.flatMap((w, i) => {
        const age = time - w.from, name = 'AB'[i];
        return [[`place${name}`, [w.x + w.dx * age, w.y + w.dy * age, w.size * (1 + 0.018 * age), w.lean]], [`show${name}`, [clear(w), melting(w)]]];
      })),
    };
    Object.assign(shared, drift(dt));
    const papers = { wordsA: words[0].texture, wordsB: words[1].texture, catA: kitty.pictures[0] ?? empty, catB: kitty.pictures[1] ?? empty };
    if (arriving > 0) {
      gl.bindTexture(gl.TEXTURE_2D, mapTexture);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, map);
    }
    const steps = Math.min(3, dt * 60), [hx, hy, held] = grasp(dt), wander = [0.16 * Math.sin(time * 0.13), 0.11 * Math.cos(time * 0.17)];
    // Before a drop the space holds its breath and pulls back; at the drop it opens. Two hands apart open it, together they close it.
    let pull = now.zoom * (0.55 + 1.5 * ear.bass + 0.5 * ear.energy) * (1 - 1.35 * build);
    pull = mix(pull, pull * (1 - grip.held) - 0.006 * grip.held, 1 - grip.two);
    pull = mix(pull, pull * 0.4 + mix(-0.012, 0.030, grip.spread), grip.two) + 0.022 * open;
    run(melt, pictures[1], { ...shared, frames: steps, zoom: clamp(pull * much, -0.014, 0.042), spin: now.spin * spinWay * (0.5 + ear.energy + 2 * build) * much - grip.twist / steps,
      palms: palms.flatMap(h => [h.x, h.y, h.there, h.open]), drags: palms.flatMap(h => [h.dx, h.dy, 0, 0]),
      tips: palms.flatMap(h => h.tips.flatMap((t, i) => [...t, ...h.old[i]])),
      swirl: now.swirl * (0.4 + 1.2 * ear.bass + 1.5 * build) * spinWay * much, flow: now.flow * (0.5 + ear.energy + ear.bass) * much, fall: now.fall * (0.5 + ear.energy) * much,
      keep: now.keep, hue: 0.010 * (0.5 + ear.energy), seed, arriving: smooth(0, 1, arriving), blend: smooth(0, 1, blend), travel, corners: corners(),
      middle: [mix(wander[0], hx * 0.75, held), mix(wander[1], hy * 0.75, held)], worldA: at, worldB: to }, { before: pictures[0].t, map_: mapTexture, ...papers });
    arriving = Math.max(0, arriving - dt / 1.8);
    pictures.reverse();
    gl.bindTexture(gl.TEXTURE_2D, pictures[0].t);
    gl.generateMipmap(gl.TEXTURE_2D);
    const lens = { ...shared, screen: [canvas.width, canvas.height], folds: WORLDS[to].folds, turn, guard: mix(0.6, 1, held),
      fold: clamp(now.fold * clamp(0.75 + 0.5 * build + 0.25 * open) * mix(1, mix(1.5, 0.15, grip.wide), grip.both)),
      closer: mix(1, mix(1.22, 0.74, grip.wide), grip.both) * (1 + 0.10 * grip.held) };
    run(steadyP, lights[1], { ...lens, soft: 4.5, parts: PARTS, follow: 1 - Math.exp(-dt / 0.7) }, { picture: pictures[0].t, steady: lights[0].t });
    lights.reverse();
    run(show, null, { ...lens, soft: 0 }, { picture: pictures[0].t, steady: lights[0].t, ...papers });
  }

  // ---- In and out ----------------------------------------------------------------------------------------------------
  let quiet;
  function tell(text, seconds = 5) {
    hint.textContent = text;
    hint.hidden = false;
    hint.classList.add('there');
    document.body.style.cursor = '';
    clearTimeout(quiet);
    quiet = setTimeout(() => { hint.classList.remove('there'); if (on) document.body.style.cursor = 'none'; }, seconds * 1000);
  }
  const api = {
    get on() { return on; },
    get deep() { return on && visible >= 1 && arriving === 0; },   // nothing of the map is to be seen any more
    frame,
    song: s => { if (on) load(s); },
    say: tell,
    get shape() { return ahead?.energy.length ? ahead.energy : null; },    // how full the song is, ten times a second
    enter(s) {
      if (on) return;
      if (!gl && !start()) { leaving("This browser can't draw this: it needs WebGL 2 with half-float pictures."); return; }
      on = true;
      visible = 0;
      arriving = 1;
      slow = 1 / 60;
      frames = 0;
      chosen = null;
      at = to = worldOf(s);
      blend = 0;
      Object.assign(now, WORLDS[to]);
      canvas.dataset.world = WORLDS[to].name;
      canvas.hidden = false;
      canvas.style.opacity = 0;
      document.body.classList.add('tripping');
      if (!small) document.documentElement.requestFullscreen?.().catch(() => {});       // it also works in the window
      fetchCat();
      kitty.next = time + 25 + 15 * Math.random();
      load(s);
      if (crawling) tell("This browser doesn't use your graphics card, so this will be very slow. Close it and open the map from musiclib, in a window of its own", 15);
      else tell(small ? 'Move the mouse for the controls' : `Esc: back to ${home}   ·   Move the mouse for the controls`, 5);
    },
    leave() {
      if (!on) return;
      on = false;
      clearTimeout(quiet);
      sendCatAway();
      hands.stop();                                  // and the camera goes off
      hint.hidden = true;
      hint.classList.remove('there');
      document.querySelector('#tripbar')?.classList.remove('there');
      document.body.style.cursor = '';
      document.body.classList.remove('tripping');
      canvas.style.opacity = 0;
      setTimeout(() => { if (!on) canvas.hidden = true; }, 600);
      if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
      leaving();
    },
    news: text => hands.news(text),
    key(code, shift) {                                      // true: it was for the trip
      if (/^(Digit|Numpad)[0-6]$/.test(code)) {
        const n = +code.at(-1);
        chosen = n ? n - 1 : null;
        go(n ? chosen : own);
        tell(n ? WORLDS[chosen].name : 'The song chooses', 2);
        return true;
      }
      if (code === 'ArrowUp' || code === 'ArrowDown') {
        strength = clamp(strength * (code === 'ArrowUp' ? 1.15 : 1 / 1.15), 0.2, 2);
        localStorage.setItem('tripStrength', strength.toFixed(3));
        tell(`Strength ${Math.round(strength * 100)} %`, 2);
        return true;
      }
      if (code === 'KeyC') {
        askCat();
        return true;
      }
      if (code === 'KeyH') {                         // never by itself: it turns on your camera
        hands.toggle(shift);
        return true;
      }
      return false;
    },
  };
  let resting;
  addEventListener('mousemove', e => {               // the pointer is only there while it moves
    if (!on || Math.abs(e.movementX) + Math.abs(e.movementY) <= 2) return;
    document.body.style.cursor = '';
    clearTimeout(resting);
    resting = setTimeout(() => { if (on) document.body.style.cursor = 'none'; }, 3000);
  });
  document.addEventListener('fullscreenchange', () => { if (!document.fullscreenElement && !hands.asking && !small) api.leave(); });
  canvas.addEventListener('dblclick', () => {
    if (small) document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen?.().catch(() => {});
  });
  return api;
}
