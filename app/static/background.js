// Animated page background: the turning earth with a few aircraft, drawn with plain WebGL 2.
// View space: x to the right, y up, z towards the viewer; the earth has radius 1 and sits in the origin.

const DISTANCE = 5;              // of the camera from the centre of the earth
const EARTH_HEIGHT = 0.86;       // diameter of the earth relative to the height of the window
const ATMOSPHERE = 1.03;         // radius at which the glow ends
const TAN = Math.tan(Math.asin(ATMOSPHERE / DISTANCE)) / EARTH_HEIGHT;  // half the field of view
const TILT = 0.38, ROLL = -0.2;  // north pole towards the viewer and to the side
const START_LON = 0.3;           // Europe and Africa
const EARTH_TURN = 2 * Math.PI / 240;  // per second
const PLANE_SIZE = 0.085;        // half the length of the largest aircraft, in earth radii
const SKY_TILES = 8;             // of the ring of stars, as in app/background.py
const SKY_START = 0.66;          // part of the ring that is in the middle first: the Milky Way is on the right
const SKY_TURN = 1 / (90 * 60);  // rounds per second
const SKY_LIGHT = 0.65;          // brightness, 1 = as in the videos
const SKY_FADE = 1.5;            // seconds, when the stars are loaded
// One per aircraft in app/background.py: inclination of the orbit, height, seconds per orbit. The rest is random.
const ORBITS = [[0.35, 1.10, 150], [-0.6, 1.07, 130], [1.1, 1.08, 120], [-0.15, 1.13, 110], [0.8, 1.06, 140]];

// Lights as on real aircraft: red (left), green (right) and white (tail) shine all the time, white strobes
// at the wing tips and red beacons above and below the fuselage flash 40 to 100 times per minute.
const RED = [1, 0.08, 0.05], GREEN = [0.05, 1, 0.25], WHITE = [1, 1, 1];
const LIGHT_SIZE = 0.012, STROBE_SIZE = 0.022;  // including the glow, relative to the height of the window
const STROBE_EVERY = 1.3, BEACON_EVERY = 1.1, FLASH = 0.09, FLASH_GAP = 0.22;  // seconds

const COMMON = `#version 300 es
precision highp float;
const vec3 SUN = normalize(vec3(-0.45, 0.45, 0.8));
vec3 encode(vec3 c) { return mix(12.92 * c, 1.055 * pow(max(c, 1e-5), vec3(1.0 / 2.4)) - 0.055, step(0.0031308, c)); }
`;

const FULL_VERTEX = `#version 300 es
out vec2 corner;
void main() {
  corner = vec2(gl_VertexID & 1, gl_VertexID >> 1) * 4.0 - 1.0;  // one triangle that covers everything
  gl_Position = vec4(corner, 0, 1);
}`;

// The sky is a ring without beginning or end, in tiles that overlap by one column on each side.
const SKY_FRAGMENT = `#version 300 es
precision highp float;
precision highp sampler2DArray;
uniform sampler2DArray map;
uniform float left, scale, strength;  // left edge and size of a pixel, in columns of the map
out vec4 color;

vec3 stars(vec2 at) {
  vec2 size = vec2(textureSize(map, 0));
  float width = size.x - 2.0;
  float x = mod(at.x, width * ${SKY_TILES.toFixed(1)}), tile = floor(x / width);
  return texture(map, vec3((x - tile * width + 1.0) / size.x, 1.0 - at.y / size.y, tile)).rgb;
}

void main() {
  vec2 at = vec2(left, 0) + gl_FragCoord.xy * scale;
  float d = 0.25 * scale;  // four samples, otherwise small stars flicker while they move
  vec3 sum = stars(at + vec2(-d, -d)) + stars(at + vec2(d, -d)) + stars(at + vec2(-d, d)) + stars(at + vec2(d, d));
  color = vec4(sum / 4.0 * strength, 1);
}`;

const EARTH_FRAGMENT = COMMON + `
uniform sampler2D map;
uniform vec2 halfView;  // of the picture at distance 1
uniform mat3 turn;
in vec2 corner;
out vec4 color;
const float PI = 3.14159265;

void main() {
  vec3 ray = normalize(vec3(corner * halfView, -1));
  float closest = -ray.z * ${DISTANCE.toFixed(1)};
  float miss = sqrt(max(${(DISTANCE ** 2).toFixed(1)} - closest * closest, 0.0));  // distance of the ray from the centre
  float pixel = fwidth(miss);

  vec3 normal = vec3(0, 0, ${DISTANCE.toFixed(1)}) + ray * (closest - sqrt(max(1.0 - miss * miss, 0.0)));
  vec3 ground = normal * turn;  // transposed, so from view to earth
  vec2 uv = vec2(0.5 + atan(ground.x, ground.z) / (2.0 * PI), 0.5 - asin(clamp(ground.y, -1.0, 1.0)) / PI);
  vec2 dx = dFdx(uv), dy = dFdy(uv);
  dx.x = fract(dx.x + 0.5) - 0.5;  // no seam at the date line
  dy.x = fract(dy.x + 0.5) - 0.5;
  vec3 light = textureGrad(map, uv, dx, dy).rgb * (0.12 + 0.95 * max(dot(normal, SUN), 0.0));

  // Atmosphere: clear in the middle, strongest at the limb and fading out above it.
  float facing = 1.0 - sqrt(max(1.0 - miss * miss / 1.03, 0.0));  // the shell at 1.015 in the videos
  float above = clamp((miss - 1.0) / ${(ATMOSPHERE - 1).toFixed(3)}, 0.0, 1.0);
  float haze = 0.45 * smoothstep(0.2, 0.83, facing) * (1.0 - above) * (1.0 - above);
  float solid = 1.0 - smoothstep(1.0 - pixel, 1.0 + pixel, miss);
  vec3 blue = vec3(0.2, 0.5, 1.0) * (0.35 + 0.65 * max(dot(normal, SUN), 0.0));
  color = vec4(mix(encode(blue * haze), encode(mix(light, blue, haze)), solid), max(solid, haze));
}`;

const PLANE_VERTEX = `#version 300 es
layout(location = 0) in vec3 position;
layout(location = 1) in vec3 paint;
uniform mat4 place;
uniform vec2 halfView;
out vec3 world, albedo;
void main() {
  world = (place * vec4(position * 1.1, 1)).xyz;
  albedo = pow(paint, vec3(2.2));
  float depth = ${DISTANCE.toFixed(1)} - world.z;
  gl_Position = vec4(world.xy / halfView, (depth - 5.0) / 2.0 * depth, depth);
}`;

const PLANE_FRAGMENT = COMMON + `
in vec3 world, albedo;
out vec4 color;
void main() {
  vec3 ray = normalize(world - vec3(0, 0, ${DISTANCE.toFixed(1)}));
  float closest = -ray.z * ${DISTANCE.toFixed(1)};
  if (world.z < 0.2 && ${(DISTANCE ** 2).toFixed(1)} - closest * closest < 1.0) discard;  // behind the earth
  vec3 normal = normalize(cross(dFdx(world), dFdy(world)));
  color = vec4(encode(albedo * (0.25 + 0.85 * max(dot(normal, SUN), 0.0))), 1);
}`;

const LIGHT_VERTEX = `#version 300 es
uniform mat4 place;
uniform vec2 halfView;
uniform vec3 light;
uniform float size;
void main() {
  vec3 world = (place * vec4(light, 1)).xyz;
  vec3 ray = normalize(world - vec3(0, 0, ${DISTANCE.toFixed(1)}));
  float closest = -ray.z * ${DISTANCE.toFixed(1)};
  bool hidden = world.z < 0.2 && ${(DISTANCE ** 2).toFixed(1)} - closest * closest < 1.0;  // behind the earth
  gl_Position = hidden ? vec4(2, 2, 2, 1) : vec4(world.xy / halfView, 0, ${DISTANCE.toFixed(1)} - world.z);
  gl_PointSize = size;
}`;

const LIGHT_FRAGMENT = `#version 300 es
precision highp float;
uniform vec3 tint;
uniform float strength;
out vec4 color;
void main() {
  float r = length(gl_PointCoord * 2.0 - 1.0);
  float core = 1.0 - smoothstep(0.2, 0.36, r);
  float glow = 0.7 * pow(max(1.0 - r, 0.0), 2.5);
  color = vec4(mix(tint * glow, mix(tint, vec3(1), 0.2), core), core) * strength;  // the glow only adds light
}`;

function program(gl, vertex, fragment) {
  const result = gl.createProgram();
  for (const [type, source] of [[gl.VERTEX_SHADER, vertex], [gl.FRAGMENT_SHADER, fragment]]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(result, shader);
  }
  gl.linkProgram(result);
  if (!gl.getProgramParameter(result, gl.LINK_STATUS) && !gl.isContextLost())
    throw new Error(gl.getProgramInfoLog(result) || "shader error");
  const uniforms = {};
  for (let i = 0; i < gl.getProgramParameter(result, gl.ACTIVE_UNIFORMS); i++) {
    const {name} = gl.getActiveUniform(result, i);
    uniforms[name] = gl.getUniformLocation(result, name);
  }
  return {program: result, ...uniforms};
}

const bytes = text => Uint8Array.from(atob(text), c => c.charCodeAt(0));

function mesh(gl, plane) {
  const array = gl.createVertexArray();
  gl.bindVertexArray(array);
  [[plane.positions, gl.SHORT], [plane.colors, gl.UNSIGNED_BYTE]].forEach(([data, type], index) => {
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(gl.ARRAY_BUFFER, bytes(data), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(index);
    gl.vertexAttribPointer(index, 3, type, true, 0, 0);
  });
  const triangles = bytes(plane.triangles);
  gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer());
  gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, triangles, gl.STATIC_DRAW);
  return {array, count: triangles.length / 2};
}

function skyTexture(gl, tiles) {
  const result = gl.createTexture(), target = gl.TEXTURE_2D_ARRAY;
  gl.bindTexture(target, result);
  gl.texStorage3D(target, 1, gl.RGBA8, tiles[0].width, tiles[0].height, tiles.length);
  tiles.forEach((tile, index) =>
    gl.texSubImage3D(target, 0, 0, 0, index, tile.width, tile.height, 1, gl.RGBA, gl.UNSIGNED_BYTE, tile));
  gl.texParameteri(target, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
  gl.texParameteri(target, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
  gl.texParameteri(target, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
}

function earthTexture(gl, image) {
  gl.bindTexture(gl.TEXTURE_2D, gl.createTexture());
  gl.texImage2D(gl.TEXTURE_2D, 0, gl.SRGB8_ALPHA8, gl.RGBA, gl.UNSIGNED_BYTE, image);
  gl.generateMipmap(gl.TEXTURE_2D);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR);
  gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
  const sharper = gl.getExtension("EXT_texture_filter_anisotropic");
  if (sharper) gl.texParameteri(gl.TEXTURE_2D, sharper.TEXTURE_MAX_ANISOTROPY_EXT, 8);
}

// Columns of the rotation from the earth (y = north pole, z = lon 0) to the view.
function earthTurn(seconds) {
  const lon = EARTH_TURN * seconds - START_LON;
  const [s, c, st, ct, sr, cr] = [lon, TILT, ROLL].flatMap(angle => [Math.sin(angle), Math.cos(angle)]);
  return [[c, 0, -s], [0, 1, 0], [s, 0, c]].flatMap(([x, y, z]) => {
    [y, z] = [ct * y - st * z, st * y + ct * z];
    return [cr * x - sr * y, sr * x + cr * y, z];
  });
}

// Every visit begins differently, but always with some aircraft in front of the earth.
function randomOrbits() {
  for (;;) {
    const orbits = ORBITS.map(orbit => [...orbit, 2 * Math.PI * Math.random(), Math.random()]);
    if (orbits.filter(orbit => planePlace(orbit, 0)[14] > 0.3).length >= 2) return orbits;
  }
}

/** Brightness of a light that flashes once or several times in a row, then pauses. */
function flash(seconds, every, count = 1) {
  const time = seconds % every;
  for (let i = 0; i < count; i++) {
    const age = time - i * FLASH_GAP;
    if (age >= 0 && age < 2 * FLASH) return Math.min(1, 2 - age / FLASH);  // full, then fading out
  }
  return 0;
}

function planePlace([inclination, radius, period, direction, start], seconds, size = 1) {
  const angle = 2 * Math.PI * (seconds / period + start), [si, ci] = [Math.sin(inclination), Math.cos(inclination)];
  const a = [Math.cos(direction), 0, Math.sin(direction)], b = [-a[2] * ci, si, a[0] * ci];
  const up = a.map((v, i) => v * Math.cos(angle) + b[i] * Math.sin(angle));
  const nose = a.map((v, i) => b[i] * Math.cos(angle) - v * Math.sin(angle));
  const right = [0, 1, 2].map(i => nose[(i + 1) % 3] * up[(i + 2) % 3] - nose[(i + 2) % 3] * up[(i + 1) % 3]);
  return [right, nose, up].flatMap(axis => [...axis.map(v => v * PLANE_SIZE * size), 0]).concat(up.map(v => v * radius), 1);
}

async function load(url) {
  const response = await fetch(url, {cache: "no-cache"});  // ask the server whether the copy is still current
  if (!response.ok) throw new Error(`${url}: ${response.status}`);
  return response;
}

const picture = url => load(url).then(response => response.blob()).then(createImageBitmap);

/** Load everything and return a function that switches the animation on or off. */
export async function create(canvas) {
  const gl = canvas.getContext("webgl2", {antialias: true, powerPreference: "low-power"});
  if (!gl) throw new Error("WebGL 2 is not available");
  const [image, planes] = await Promise.all([
    picture("/background/earth.jpg"),
    load("/background/planes").then(r => r.json()),
  ]);

  const orbits = randomOrbits(), delays = orbits.map(() => 10 * Math.random());  // not all flash together
  let sky, earth, plane, light, fleet, tiles, fadeStart;
  function setup() {
    sky = program(gl, FULL_VERTEX, SKY_FRAGMENT);
    earth = program(gl, FULL_VERTEX, EARTH_FRAGMENT);
    plane = program(gl, PLANE_VERTEX, PLANE_FRAGMENT);
    light = program(gl, LIGHT_VERTEX, LIGHT_FRAGMENT);
    fleet = planes.map(data => mesh(gl, data));
    earthTexture(gl, image);
    if (tiles) skyTexture(gl, tiles);
  }
  setup();

  function drawSky(width, height, seconds, still) {
    const rows = tiles[0].height, scale = rows / height, columns = SKY_TILES * (tiles[0].width - 2);
    fadeStart ??= seconds;
    gl.useProgram(sky.program);
    gl.uniform1f(sky.scale, scale);
    gl.uniform1f(sky.left, ((SKY_START + SKY_TURN * seconds) % 1) * columns - width / 2 * scale);
    gl.uniform1f(sky.strength, SKY_LIGHT * (still ? 1 : Math.min(1, (seconds - fadeStart) / SKY_FADE)));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  }

  function drawLights(index, place, windowHeight, seconds, still) {
    const {lights: [left, right, tail, top, bottom], flashes, size: planeSize} = planes[index];
    const time = seconds + delays[index], height = windowHeight * (0.5 + 0.5 * planeSize);
    const strobe = still ? 0 : flash(time, STROBE_EVERY, flashes), beacon = still ? 0 : flash(time, BEACON_EVERY);
    // The fuselage covers one of the two beacons.
    const above = [0, 1, 2].reduce((sum, i) => sum + place[8 + i] * ((i === 2 ? DISTANCE : 0) - place[12 + i]), 0);
    gl.uniformMatrix4fv(light.place, false, place);
    for (const [at, tint, size, strength] of [
      [left, RED, LIGHT_SIZE, 1], [right, GREEN, LIGHT_SIZE, 1], [tail, WHITE, 0.8 * LIGHT_SIZE, 0.8],
      [above > 0 ? top : bottom, RED, 1.4 * LIGHT_SIZE, beacon],
      [left, WHITE, STROBE_SIZE, strobe], [right, WHITE, STROBE_SIZE, strobe]]) {
      if (!strength) continue;
      gl.uniform3fv(light.light, at);
      gl.uniform3fv(light.tint, tint);
      gl.uniform1f(light.size, size * height);
      gl.uniform1f(light.strength, strength);
      gl.drawArrays(gl.POINTS, 0, 1);
    }
  }

  function draw(seconds, still) {
    const scale = Math.min(devicePixelRatio, 2);
    const [width, height] = [canvas.clientWidth, canvas.clientHeight].map(side => Math.max(1, Math.round(side * scale)));
    if (canvas.width !== width || canvas.height !== height) [canvas.width, canvas.height] = [width, height];
    gl.viewport(0, 0, width, height);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    const halfView = [TAN * width / height, TAN];

    gl.disable(gl.DEPTH_TEST);
    if (tiles) drawSky(width, height, seconds, still);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    gl.useProgram(earth.program);
    gl.uniform2fv(earth.halfView, halfView);
    gl.uniformMatrix3fv(earth.turn, false, earthTurn(seconds));
    gl.drawArrays(gl.TRIANGLES, 0, 3);

    gl.disable(gl.BLEND);
    gl.enable(gl.DEPTH_TEST);
    gl.useProgram(plane.program);
    gl.uniform2fv(plane.halfView, halfView);
    const places = orbits.map((orbit, index) => planePlace(orbit, seconds, planes[index].size));
    fleet.forEach(({array, count}, index) => {
      gl.uniformMatrix4fv(plane.place, false, places[index]);
      gl.bindVertexArray(array);
      gl.drawElements(gl.TRIANGLES, count, gl.UNSIGNED_SHORT, 0);
    });
    gl.bindVertexArray(null);

    gl.disable(gl.DEPTH_TEST);
    gl.enable(gl.BLEND);
    gl.useProgram(light.program);
    gl.uniform2fv(light.halfView, halfView);
    places.forEach((place, index) => drawLights(index, place, height, seconds, still));
    gl.disable(gl.BLEND);
  }

  const calm = matchMedia("(prefers-reduced-motion: reduce)");  // then it is a still picture
  let request = 0, on = false;
  function next(time) {
    draw(calm.matches ? 0 : time / 1000, calm.matches);
    request = calm.matches ? 0 : requestAnimationFrame(next);
  }
  function show(wanted = on) {
    on = wanted;
    cancelAnimationFrame(request);
    if (on && !gl.isContextLost()) request = requestAnimationFrame(next);
  }
  canvas.addEventListener("webglcontextlost", event => { event.preventDefault(); cancelAnimationFrame(request); });
  canvas.addEventListener("webglcontextrestored", () => { setup(); show(); });
  calm.addEventListener("change", () => show());
  addEventListener("resize", () => show());

  // The stars are by far the largest part, so the earth does not wait for them.
  Promise.all(Array.from({length: SKY_TILES}, (_, index) => picture(`/background/sky/${index}.jpg`))).then(loaded => {
    tiles = loaded;
    if (!gl.isContextLost()) skyTexture(gl, tiles);
    show();
  }).catch(error => console.warn("No stars:", error));
  return show;
}
