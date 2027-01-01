// Pictures shown on parts (the Photos plugin): a thin see-through copy of the part's mesh that only draws the picture.
// The engine says where a picture lies (part.pictures, plugins/photos/engine/builder.py Map.for_window): straight along a
// direction, or rolled around a cylinder or cone. The graphics card works out the picture's pixel for every point, so a
// picture can be moved live by changing a few numbers.
import * as THREE from 'three';

const textures = new Map();
const KINDS = { plane: 0, cylinder: 1, cone: 2 };
const V = (a) => new THREE.Vector3(...(a || [0, 0, 0]));

export const pictureUrl = (file) => `/api/p/photos/image?file=${encodeURIComponent(file)}`;
function texture(file, redraw) {
  let t = textures.get(file);
  if (t) return t;
  t = new THREE.TextureLoader().load(pictureUrl(file), () => { t.userData.ready = true; redraw?.(); });
  t.colorSpace = THREE.SRGBColorSpace;
  t.anisotropy = 8;
  textures.set(file, t);
  if (textures.size > 24) { const [k, old] = textures.entries().next().value; textures.delete(k); old.dispose(); }
  return t;
}

const PARS = `
uniform sampler2D picMap; uniform int picKind; uniform vec3 picO, picX, picY, picN, picAxis, picR0, picTip;
uniform vec2 picC, picTurn, picSize, picSpan; uniform float picR, picOut, picHalf, picOpacity; uniform bool picMirror, picOval; uniform float picShade;
varying vec3 vPicP, vPicN;
`;
const MAP = `
{
  vec3 q = vPicP - picO; vec2 f; float lift, facing; vec3 right = picX, up = picY; bool round = picKind != 0;
  if (picKind == 0) { f = vec2(dot(q, picX), dot(q, picY)); lift = dot(q, picN); facing = dot(vPicN, picN); }
  else {
    vec3 S = cross(picAxis, picR0), p = vPicP - picTip, rad = p - picAxis * dot(p, picAxis);
    float r = length(rad), t = atan(dot(rad, S), dot(rad, picR0)), along; vec2 d; vec3 g;
    if (picKind == 1) { d = vec2(t * picR, dot(q, picAxis)); lift = picOut * (r - picR); facing = picOut * dot(vPicN, rad / r); g = picAxis; up = picAxis; }
    else {
      float c = cos(picHalf), s = sin(picHalf), h = dot(p, picAxis), rho = h * c + r * s;
      vec3 gen = picAxis * c + picR0 * s;
      d = vec2(rho * sin(t * s), rho * cos(t * s) - dot(picO - picTip, gen)); g = gen;
      lift = picOut * (r * c - h * s); facing = picOut * dot(vPicN, (rad / r) * c - picAxis * s); up = picAxis * c + rad / r * s;
    }
    lift += 0.035 * r;             // the flat triangles of a round face lie a little under it
    vec3 T = cross(picAxis, rad / r), G = up;
    right = T * dot(S, picX) + G * dot(g, picX); up = T * dot(S, picY) + G * dot(g, picY);
    f = vec2(d.x * dot(S, picX) + d.y * dot(g, picX), d.x * dot(S, picY) + d.y * dot(g, picY));
  }
  f -= picC;
  f = vec2(f.x * picTurn.x + f.y * picTurn.y, f.y * picTurn.x - f.x * picTurn.y) / picSize;
  if (facing < 0.04 || lift < picSpan.x || lift > picSpan.y + (round ? 0.035 * picR + 0.5 : 0.0) || abs(f.x) > 0.5 || abs(f.y) > 0.5 || (picOval && dot(f, f) > 0.25)) discard;
  if (picShade > 0.0) {                  // light from the upper left
    float s = dot(normalize(vPicN), normalize(up - right));
    diffuseColor = vec4(vec3(step(0.0, s)), min(0.6, abs(s) * 1.3) * picShade);
  } else {
  if (picMirror) f.x = -f.x;
  vec4 c = texture2D(picMap, f + 0.5);
  diffuseColor = vec4(c.rgb, c.a * picOpacity);
  }
  if (diffuseColor.a < 0.02) discard;
}
`;

function fill(u, p) {
  u.picKind.value = KINDS[p.map] ?? 0;
  for (const [k, v] of [['picO', p.o], ['picX', p.x], ['picY', p.y], ['picN', p.n], ['picAxis', p.axis], ['picR0', p.r0], ['picTip', p.tip]]) u[k].value.copy(V(v));
  const a = (p.angle || 0) * Math.PI / 180;
  u.picC.value.set(p.dx || 0, p.dy || 0); u.picTurn.value.set(Math.cos(a), Math.sin(a));
  u.picSize.value.set(p.w, p.h); u.picSpan.value.set(p.lo, p.hi);
  u.picR.value = p.R || 0; u.picOut.value = p.out || 1; u.picHalf.value = p.half || 0;
  u.picOpacity.value = p.opacity ?? 1; u.picMirror.value = !!p.mirror; u.picOval.value = !!p.oval; u.picShade.value = p.shade || 0;
}

/** The picture p on the mesh geo (a part's whole geometry), as an object to put beside the part's faces. */
export function pictureMesh(geo, p, redraw) {
  const u = {};
  for (const k of ['picO', 'picX', 'picY', 'picN', 'picAxis', 'picR0', 'picTip']) u[k] = { value: new THREE.Vector3() };
  for (const k of ['picC', 'picTurn', 'picSize', 'picSpan']) u[k] = { value: new THREE.Vector2() };
  for (const k of ['picKind', 'picR', 'picOut', 'picHalf', 'picOpacity', 'picMirror', 'picOval', 'picShade']) u[k] = { value: 0 };
  u.picMap = { value: p.shade ? null : texture(p.file, redraw) };
  fill(u, p);
  const mat = new THREE.MeshPhongMaterial({ color: 0xffffff, shininess: 8, specular: 0x0a0a0a, side: THREE.DoubleSide, transparent: true, depthWrite: false });
  mat.onBeforeCompile = (s) => {
    Object.assign(s.uniforms, u);
    s.vertexShader = s.vertexShader.replace('#include <common>', '#include <common>\nvarying vec3 vPicP, vPicN;')
      .replace('#include <begin_vertex>', '#include <begin_vertex>\nvPicP = position; vPicN = normal;');
    s.fragmentShader = s.fragmentShader.replace('#include <common>', `#include <common>\n${PARS}`).replace('#include <map_fragment>', MAP);
  };
  mat.customProgramCacheKey = () => 'groma-picture';
  const m = new THREE.Mesh(geo, mat);
  m.renderOrder = 1;
  m.raycast = () => {};
  m.userData = { picture: p.id, set: (q) => { if (q.file !== p.file) u.picMap.value = texture(q.file, redraw); p = q; fill(u, q); } };
  return m;
}

/** A point on the part -> [X, Y] in the picture's plane, from the middle of the face (before it is moved and turned). */
export function toPicturePlane(p, point) {
  const P = V(point), O = V(p.o), X = V(p.x), Y = V(p.y), q = P.clone().sub(O);
  if (p.map === 'plane') return [q.dot(X), q.dot(Y)];
  const A = V(p.axis), R0 = V(p.r0), S = A.clone().cross(R0), T = P.clone().sub(V(p.tip)), rad = T.clone().addScaledVector(A, -T.dot(A));
  const t = Math.atan2(rad.dot(S), rad.dot(R0));
  let d0, d1, g = A;
  if (p.map === 'cylinder') { d0 = t * p.R; d1 = q.dot(A); } else {
    const c = Math.cos(p.half), s = Math.sin(p.half), rho = T.dot(A) * c + rad.length() * s;
    g = A.clone().multiplyScalar(c).addScaledVector(R0, s);
    d0 = rho * Math.sin(t * s); d1 = rho * Math.cos(t * s) - O.sub(V(p.tip)).dot(g);
  }
  return [d0 * S.dot(X) + d1 * g.dot(X), d0 * S.dot(Y) + d1 * g.dot(Y)];
}

/** The other way: [X, Y] in the picture's plane -> a point on (or `lift` mm above) a flat, round or conical face. */
export function fromPicturePlane(p, [x, y], lift = 0) {
  const O = V(p.o), q = V(p.x).multiplyScalar(x).addScaledVector(V(p.y), y);
  if (p.map === 'plane') return O.add(q).addScaledVector(V(p.n), lift);
  const A = V(p.axis), R0 = V(p.r0), S = A.clone().cross(R0), tip = V(p.tip), d0 = q.dot(S);
  const turn = (t) => R0.clone().multiplyScalar(Math.cos(t)).addScaledVector(S, Math.sin(t));
  if (p.map === 'cylinder') {
    return tip.addScaledVector(A, O.sub(tip).dot(A) + q.dot(A)).addScaledVector(turn(d0 / p.R), p.R + p.out * lift);
  }
  const c = Math.cos(p.half), s = Math.sin(p.half), g = A.clone().multiplyScalar(c).addScaledVector(R0, s), d1 = O.sub(tip).dot(g) + q.dot(g);
  const rho = Math.hypot(d0, d1), r = turn(Math.atan2(d0, d1) / s);
  return tip.addScaledVector(A, rho * c - p.out * lift * s).addScaledVector(r, rho * s + p.out * lift * c);
}
