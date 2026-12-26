const VERT = `
attribute vec2 a_position;
void main() {
  gl_Position = vec4(a_position, 0.0, 1.0);
}
`;

const FRAG = `
precision highp float;

uniform vec2 u_resolution;
uniform vec2 u_look;
uniform float u_blink;
uniform vec3 u_body;
uniform vec3 u_eye;

vec3 orient(vec3 p, vec2 look) {
  float yaw = look.x * 0.92;
  float pitch = -look.y * 0.78;
  float cy = cos(yaw);
  float sy = sin(yaw);
  float cp = cos(pitch);
  float sp = sin(pitch);
  vec3 q = vec3(p.x, p.y * cp - p.z * sp, p.y * sp + p.z * cp);
  return vec3(q.x * cy + q.z * sy, q.y, -q.x * sy + q.z * cy);
}

float eyeMask(vec3 n, vec3 e, vec3 right, vec3 up, float halfH, float rad) {
  float facing = dot(n, e);
  float x = dot(n, right) - dot(e, right);
  float y = dot(n, up) - dot(e, up);
  y -= clamp(y, -halfH, halfH);
  float d = length(vec2(x, y)) - rad;
  float fill = 1.0 - smoothstep(-0.01, 0.01, d);
  return fill * smoothstep(0.12, 0.32, facing);
}

void main() {
  vec2 uv = (gl_FragCoord.xy / u_resolution.xy) * 2.0 - 1.0;
  float aspect = u_resolution.x / max(u_resolution.y, 1.0);
  uv.x *= aspect;

  float radius = 0.94;
  vec2 p = uv / radius;
  float r2 = dot(p, p);
  float edge = 1.0 - smoothstep(0.985, 1.012, sqrt(max(r2, 0.0)));
  if (edge <= 0.001) {
    gl_FragColor = vec4(0.0);
    return;
  }

  float z = sqrt(max(1.0 - r2, 0.0));
  vec3 n = normalize(vec3(p, z));

  vec2 look = u_look;
  float lm = length(look);
  if (lm > 1.0) look /= lm;

  vec3 right = orient(vec3(1.0, 0.0, 0.0), look);
  vec3 up = orient(vec3(0.0, 1.0, 0.0), look);
  vec3 eL = orient(normalize(vec3(-0.32, 0.08, 1.0)), look);
  vec3 eR = orient(normalize(vec3(0.32, 0.08, 1.0)), look);

  float halfH = mix(0.128, 0.012, u_blink);
  float rad = mix(0.054, 0.062, u_blink);
  float eyes = max(
    eyeMask(n, eL, right, up, halfH, rad),
    eyeMask(n, eR, right, up, halfH, rad)
  );

  vec3 body = u_body;
  vec3 col = mix(body, u_eye, clamp(eyes, 0.0, 1.0));

  gl_FragColor = vec4(clamp(col, 0.0, 1.0), edge);
}
`;

const STRIDE = 5;
const TAU = Math.PI * 2;
const GOLDEN = Math.PI * (3 - Math.sqrt(5));

const clamp = (value, low = 0, high = 1) => Math.min(high, Math.max(low, value));
const smooth = (value) => {
  const x = clamp(value);
  return x * x * (3 - 2 * x);
};
const hash = (index) => {
  const x = Math.sin(index * 127.1 + 11.7) * 43758.5453;
  return x - Math.floor(x);
};
function put(out, index, x, y, z, ink, size = 1) {
  const at = index * STRIDE;
  out[at] = x;
  out[at + 1] = y;
  out[at + 2] = z;
  out[at + 3] = ink;
  out[at + 4] = size;
}

function putTurned(out, index, x, y, z, turn, tip, ink, size = 1) {
  const cosT = Math.cos(turn);
  const sinT = Math.sin(turn);
  const x1 = x * cosT + z * sinT;
  const z1 = -x * sinT + z * cosT;
  const cosP = Math.cos(tip);
  const sinP = Math.sin(tip);
  put(out, index, x1, y * cosP - z1 * sinP, y * sinP + z1 * cosP, ink, size);
}

function spherePoint(index, count) {
  const y = 1 - (2 * (index + 0.5)) / count;
  const r = Math.sqrt(Math.max(0, 1 - y * y));
  const a = index * GOLDEN;
  return { x: Math.cos(a) * r, y, z: Math.sin(a) * r };
}

const idle = (out, index, count, { time }) => {
  const r = Math.sqrt((index + 0.5) / count) * 0.96;
  const a = index * GOLDEN + time * 0.16;
  const swell = Math.sin(r * 5.2 - time * 1.5);
  putTurned(
    out,
    index,
    Math.cos(a) * r,
    swell * 0.1,
    Math.sin(a) * r,
    0,
    -1.02,
    0.42 + swell * 0.26,
    0.95 + swell * 0.2,
  );
};

const thinking = (out, index, count, { time }) => {
  const p = spherePoint(index, count);
  const lift =
    Math.sin(p.x * 2.7 + time * 1.7) * 0.5 +
    Math.sin(p.y * 3.1 - time * 1.35 + 1.2) * 0.5 +
    Math.sin(p.z * 2.3 + time * 1.1 + p.x * 1.6) * 0.5;
  const r = 0.8 + lift * 0.13;
  putTurned(
    out,
    index,
    p.x * r,
    p.y * r,
    p.z * r,
    time * 0.55,
    0.32,
    0.5 + lift * 0.32,
    1 + lift * 0.3,
  );
};

const searching = (out, index, count, { time }) => {
  const p = spherePoint(index, count);
  const turn = time * 0.3;
  const lon = Math.atan2(p.x, p.z) + turn;
  const beam = time * 2.1;
  // How far behind the beam this point is, going round. It lights at once and fades behind.
  const behind = (((beam - lon) % TAU) + TAU) % TAU;
  const ahead = TAU - behind;
  const lit = ahead < 0.25 ? smooth(1 - ahead / 0.25) : smooth(1 - behind / 1.5) ** 1.5;
  // At the poles every meridian meets, so a point there would be lit all the way round.
  const glow = lit * Math.min(1, Math.hypot(p.x, p.z) * 1.6);
  const r = 0.84 + glow * 0.1;
  putTurned(
    out,
    index,
    p.x * r,
    p.y * r,
    p.z * r,
    turn,
    0.36,
    0.16 + glow * 0.84,
    0.82 + glow * 0.73,
  );
};

const READING_LINES = 7;

const reading = (out, index, count, { time }) => {
  const perLine = Math.max(6, Math.floor(count / READING_LINES));
  const line = Math.min(READING_LINES - 1, Math.floor(index / perLine));
  const along = (index - line * perLine + 0.5) / perLine;
  const a = along * TAU;
  const y = 0.74 - (line / (READING_LINES - 1)) * 1.48;
  // Words and the gaps between them, a different set on each line.
  const gap = Math.sin(a * 5 + line * 2.4) + Math.sin(a * 3 - line * 1.7) < -0.95;
  const head = (time * 1.25) % READING_LINES;
  const reading = Math.floor(head) === line;
  const reached = head - line;
  const lit = reading ? (along < reached ? 1 : 0.3) : 0.3;
  const trailing = !reading && reached > 0 && reached < 2 ? (1 - reached / 2) * 0.4 : 0;
  const r = 0.74;
  // Each line slides a little, every other one the other way.
  const turn = time * 0.32 * (line % 2 ? 1 : -1) * 0.5 + time * 0.18;
  putTurned(
    out,
    index,
    Math.sin(a) * r,
    y,
    Math.cos(a) * r,
    turn,
    0.2,
    gap ? 0 : clamp(lit + trailing),
    reading && along < reached ? 1.25 : 0.95,
  );
};

const writing = (out, index, count, { time }) => {
  const head = (time * 0.5) % 1.3;
  const fade = head > 1 ? 1 - (head - 1) / 0.3 : 1;
  // Three dots in five climb the strands and the rest lie along the rungs.
  const onStrand = index % 5 < 3;
  let u;
  let across;
  if (onStrand) {
    const order = Math.floor(index / 5) * 3 + (index % 5);
    const total = Math.ceil((count * 3) / 5);
    u = Math.floor(order / 2) / Math.max(1, Math.ceil(total / 2) - 1);
    across = order % 2 ? 1 : -1;
  } else {
    const order = Math.floor(index / 5) * 2 + (index % 5) - 3;
    const total = Math.ceil((count * 2) / 5);
    const rungs = Math.max(5, Math.min(11, Math.round(total / 5)));
    const each = Math.max(1, Math.ceil(total / rungs));
    const rung = Math.floor(order / each);
    u = (rung + 0.5) / rungs;
    across = (((order % each) + 1) / (each + 1)) * 2 - 1;
  }
  const drawn = head - u;
  const a = u * Math.PI * 2.5 + time * 1.15;
  const near = drawn >= 0 ? Math.max(0, 1 - drawn / 0.16) : 0;
  const r = (0.52 + near * 0.08) * across;
  const rest = onStrand ? 0.46 : 0.24;
  const ink = drawn < 0 ? 0.07 : 0.07 + (rest + near * (0.9 - rest)) * Math.max(0.1, fade);
  put(
    out,
    index,
    Math.sin(a) * r,
    0.88 - u * 1.76,
    Math.cos(a) * r,
    ink,
    (onStrand ? 1 : 0.8) + near * 0.6,
  );
};

const TICK = [
  [-0.42, 0.02],
  [-0.13, 0.31],
  [0.44, -0.3],
];

function onTick(u, off) {
  const [a, b, c] = TICK;
  const normal = (p, q) => {
    const length = Math.hypot(q[0] - p[0], q[1] - p[1]);
    return [(q[1] - p[1]) / length, -(q[0] - p[0]) / length];
  };
  const n1 = normal(a, b);
  const n2 = normal(b, c);
  // Half way between the normals, lengthened so that it reaches both moved lines.
  const mx = n1[0] + n2[0];
  const my = n1[1] + n2[1];
  const reach = (2 * off) / (mx * mx + my * my);
  const start = [a[0] + n1[0] * off, a[1] + n1[1] * off];
  const foot = [b[0] + mx * reach, b[1] + my * reach];
  const tip = [c[0] + n2[0] * off, c[1] + n2[1] * off];
  const first = Math.hypot(foot[0] - start[0], foot[1] - start[1]);
  const second = Math.hypot(tip[0] - foot[0], tip[1] - foot[1]);
  const at = u * (first + second);
  if (at <= first) {
    const t = at / first;
    return [start[0] + (foot[0] - start[0]) * t, start[1] + (foot[1] - start[1]) * t];
  }
  const t = (at - first) / second;
  return [foot[0] + (tip[0] - foot[0]) * t, foot[1] + (tip[1] - foot[1]) * t];
}

const done = (out, index, count, { time }) => {
  if (index % 4 === 0) {
    const total = Math.ceil(count / 4);
    const order = index / 4;
    // Few enough to a row that they stay dots: more of them make it thicker, not denser.
    const rows = Math.max(1, Math.min(4, Math.round(total / 18)));
    const perRow = Math.floor(total / rows);
    const row = Math.min(rows - 1, Math.floor(order / Math.max(1, perRow)));
    const inRow = row === rows - 1 ? total - perRow * (rows - 1) : perRow;
    const u = (order - row * perRow) / Math.max(1, inRow - 1);
    const [x, y] = onTick(Math.min(1, u), (row - (rows - 1) / 2) * 0.078);
    const reached = smooth((time - 0.35 - u * 0.4) / 0.2);
    // Flat to the reader, so nothing about it is foreshortened.
    put(
      out,
      index,
      x * (1 - 0.06),
      y * (1 - 0.06),
      0.4,
      0.3 + reached * 0.7,
      1.05 + (1 - reached) * 0.25,
    );
    return;
  }
  const order = index - Math.ceil(index / 4);
  const total = Math.max(1, count - Math.ceil(count / 4));
  // Three rings, the dots of each set in the gaps of the last, the outer one turning against the others.
  const ring = order % 3;
  const a = (order / total) * TAU - Math.PI / 2 + time * (ring === 2 ? -0.1 : 0.12);
  const pulse = Math.max(0, 1 - Math.abs(time - 0.8) / 0.35) * 0.06;
  const r = 0.76 + ring * 0.095 + pulse * (ring + 1) * 0.5;
  put(out, index, Math.cos(a) * r, Math.sin(a) * r, 0, [0.5, 0.32, 0.18][ring], 0.82);
};

const error = (out, index, count, { time }) => {
  const shake = Math.sin(time * 26) * 0.09 * Math.exp(-time * 3.2);
  if (index % 4 === 0) {
    const total = Math.ceil(count / 4);
    const order = index / 4;
    const wide = count > 200 ? 3 : 2;
    const rows = Math.ceil(total / wide);
    const row = Math.floor(order / wide);
    const u = row / Math.max(1, rows - 1);
    const across = ((order % wide) - (wide - 1) / 2) / (wide / 2);
    // The last fifth of the rows make the point under the bar.
    const bar = u < 0.8;
    const x = across * (bar ? 0.15 - (u / 0.8) * 0.045 : 0.12);
    const y = bar ? -0.56 + (u / 0.8) * 0.74 : 0.36 + ((u - 0.8) / 0.2) * 0.16;
    put(out, index, x + shake, y, 0.4, 1, 1.05);
    return;
  }
  const p = spherePoint(index, count);
  const drift = 0.84 + Math.sin(time * 1.3 + hash(index) * TAU) * 0.1;
  putTurned(
    out,
    index,
    p.x * drift + shake * 0.5,
    p.y * drift,
    p.z * drift,
    time * 0.18,
    0.3,
    0.28,
    0.85,
  );
};

const reduced = matchMedia("(prefers-reduced-motion: reduce)");
function animate(canvas, draw) {
  let frame,
    visible = false;
  function render(t) {
    cancelAnimationFrame(frame);
    if (!visible || document.hidden) return;
    draw(t, reduced.matches);
    if (!reduced.matches) frame = requestAnimationFrame(render);
  }
  const refresh = () => render(performance.now());
  const observer = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting;
    refresh();
  });
  observer.observe(canvas);
  document.addEventListener("visibilitychange", refresh);
  reduced.addEventListener("change", refresh);
  return () => {
    visible = false;
    observer.disconnect();
    cancelAnimationFrame(frame);
    reduced.removeEventListener("change", refresh);
    document.removeEventListener("visibilitychange", refresh);
  };
}

export function createLiveOrb(host) {
  const canvas = document.createElement("canvas");
  canvas.width = canvas.height = 400;
  const gl = canvas.getContext("webgl", { premultipliedAlpha: false });
  if (!gl) return;
  const program = gl.createProgram();
  for (const [type, source] of [
    [gl.VERTEX_SHADER, VERT],
    [gl.FRAGMENT_SHADER, FRAG],
  ]) {
    const shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    gl.attachShader(program, shader);
    gl.deleteShader(shader);
  }
  gl.linkProgram(program);
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return;
  gl.useProgram(program);
  const buffer = gl.createBuffer();
  gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
  gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
  const pos = gl.getAttribLocation(program, "a_position");
  gl.enableVertexAttribArray(pos);
  gl.vertexAttribPointer(pos, 2, gl.FLOAT, false, 0, 0);
  const uniform = (name) => gl.getUniformLocation(program, "u_" + name);
  gl.uniform2f(uniform("resolution"), 400, 400);
  const dark = document.body.dataset.theme === "dark";
  gl.uniform3fv(uniform("body"), Array(3).fill(dark ? 0.96 : 0.07));
  gl.uniform3fv(uniform("eye"), Array(3).fill(dark ? 0.04 : 0.96));
  const gaze = uniform("look"),
    blink = uniform("blink");
  let x = 0,
    y = 0.08,
    tx = 0,
    ty = 0.08,
    last = performance.now(),
    next = last + 2900;
  function move(e) {
    const r = canvas.getBoundingClientRect();
    tx = clamp((2 * (e.clientX - r.left)) / r.width - 1, -1, 1);
    ty = clamp(1 - (2 * (e.clientY - r.top)) / r.height, -1, 1);
    last = performance.now();
  }
  window.addEventListener("pointermove", move);
  host.append(canvas);
  const stop = animate(canvas, (now, still) => {
    if (now - last > 2500) {
      tx = Math.random() - 0.5;
      ty = (Math.random() - 0.5) * 0.6;
      last = now;
    }
    x += (tx - x) * 0.16;
    y += (ty - y) * 0.16;
    const t = now - next;
    if (t > 180) next = now + 2200 + Math.random() * 3800;
    gl.uniform2f(gaze, still ? 0 : x, still ? 0.08 : y);
    gl.uniform1f(blink, still ? 0 : clamp(Math.min(t / 55, (180 - t) / 80)));
    gl.drawArrays(gl.TRIANGLES, 0, 3);
  });
  return () => {
    stop();
    canvas.remove();
    window.removeEventListener("pointermove", move);
    gl.deleteBuffer(buffer);
    gl.deleteProgram(program);
    gl.getExtension("WEBGL_lose_context")?.loseContext();
  };
}

const bodies = { idle, thinking, searching, reading, writing, done, error };
export function dots(canvas, state) {
  const ctx = canvas.getContext("2d");
  canvas.width = canvas.height = 84;
  const count = 126,
    points = new Float32Array(count * STRIDE);
  function draw(t, still) {
    ctx.clearRect(0, 0, 84, 84);
    ctx.fillStyle = getComputedStyle(canvas).color;
    for (let i = 0; i < count; i++) {
      bodies[state](points, i, count, { time: still ? 2 : t / 1000 });
      const j = i * STRIDE;
      ctx.globalAlpha = clamp(points[j + 3] * (0.8 + 0.25 * points[j + 2]));
      ctx.beginPath();
      ctx.arc(42 + 38 * points[j], 42 + 38 * points[j + 1], 2.5 * points[j + 4], 0, TAU);
      ctx.fill();
    }
  }
  if (["done", "idle", "error"].includes(state)) draw(0, true);
  else return animate(canvas, draw);
}
