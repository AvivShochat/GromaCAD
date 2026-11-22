// View cube (top-right). Click faces, edges or corners to orient the view.
import * as THREE from 'three';
import { vp } from './viewport.js';

export function initViewCube() {
  const canvas = document.getElementById('cubeGl');
  const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true });
  renderer.setPixelRatio(window.devicePixelRatio || 1);
  renderer.setSize(110, 110, false);
  const scene = new THREE.Scene();
  const cam = new THREE.OrthographicCamera(-1.9, 1.9, 1.9, -1.9, 0.1, 100);
  scene.add(new THREE.AmbientLight(0xffffff, 2.2));

  const tex = (label, hover) => {
    const c = document.createElement('canvas');
    c.width = c.height = 128;
    const g = c.getContext('2d');
    g.fillStyle = hover ? '#cfe0fb' : '#f3f5f7';
    g.fillRect(0, 0, 128, 128);
    g.strokeStyle = '#9aa4ae'; g.lineWidth = 4; g.strokeRect(2, 2, 124, 124);
    g.fillStyle = '#3b4148'; g.font = '600 26px Segoe UI, Arial'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(label, 64, 66);
    const t = new THREE.CanvasTexture(c);
    t.colorSpace = THREE.SRGBColorSpace;
    return t;
  };
  // BoxGeometry face order: +X, -X, +Y, -Y, +Z, -Z
  const labels = ['Right', 'Left', 'Back', 'Front', 'Top', 'Bottom'];
  const mats = labels.map((l) => new THREE.MeshBasicMaterial({ map: tex(l) }));
  const hoverMats = labels.map((l) => new THREE.MeshBasicMaterial({ map: tex(l, true) }));
  const cube = new THREE.Mesh(new THREE.BoxGeometry(2, 2, 2), mats.slice());
  scene.add(cube);
  // text on Front/Back/etc must read upright for a Z-up world: rotate texture per face
  // (BoxGeometry UVs assume Y-up; fix the four side faces + top/bottom orientation)
  const fixUV = () => {
    const uv = cube.geometry.attributes.uv;
    // faces 0..3 (sides) : BoxGeometry maps v along +Y for ±X faces and along -Z/+Z for ±Y faces.
    const rot = (face, turns) => {
      for (let k = 0; k < turns; k++) {
        for (let i = face * 4; i < face * 4 + 4; i++) {
          const u = uv.getX(i), v = uv.getY(i);
          uv.setXY(i, 1 - v, u);
        }
      }
    };
    rot(0, 3); rot(1, 1); rot(2, 2); rot(3, 0);
    uv.needsUpdate = true;
  };
  fixUV();
  const edges = new THREE.LineSegments(new THREE.EdgesGeometry(cube.geometry), new THREE.LineBasicMaterial({ color: 0x8a949e }));
  cube.add(edges);
  // small triad
  const axes = new THREE.Group();
  const axis = (dir, color) => {
    const g = new THREE.BufferGeometry().setFromPoints([new THREE.Vector3(-1.25, -1.25, -1.25), new THREE.Vector3(-1.25, -1.25, -1.25).addScaledVector(dir, 1.1)]);
    axes.add(new THREE.Line(g, new THREE.LineBasicMaterial({ color })));
  };
  axis(new THREE.Vector3(1, 0, 0), 0xd4443b); axis(new THREE.Vector3(0, 1, 0), 0x3aa346); axis(new THREE.Vector3(0, 0, 1), 0x2f6fd6);
  scene.add(axes);

  const render = () => {
    cam.quaternion.copy(vp.camera.quaternion);
    cam.position.set(0, 0, 10).applyQuaternion(cam.quaternion);
    cam.updateMatrixWorld();
    renderer.render(scene, cam);
  };
  vp.onViewChange.push(render);
  render();

  const ray = new THREE.Raycaster();
  const hitAt = (e) => {
    const r = canvas.getBoundingClientRect();
    ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), cam);
    return ray.intersectObject(cube, false)[0];
  };
  let hovered = -1;
  canvas.addEventListener('pointermove', (e) => {
    const h = hitAt(e);
    const f = h ? h.face.materialIndex : -1;
    if (f !== hovered) {
      hovered = f;
      cube.material = mats.map((m, i) => (i === f ? hoverMats[i] : m));
      render();
    }
  });
  canvas.addEventListener('pointerleave', () => { hovered = -1; cube.material = mats.slice(); render(); });
  canvas.addEventListener('click', (e) => {
    const h = hitAt(e);
    if (!h) return;
    // snap the hit point: near an edge/corner -> diagonal views (like modern CAD)
    const p = h.point;
    const d = new THREE.Vector3(...['x', 'y', 'z'].map((k) => (Math.abs(p[k]) > 0.62 ? Math.sign(p[k]) : 0)));
    if (d.lengthSq() === 0) return;
    const dir = d.clone().negate().normalize();
    const up = Math.abs(dir.z) > 0.99 ? new THREE.Vector3(0, dir.z < 0 ? 1 : -1, 0) : new THREE.Vector3(0, 0, 1);
    vp.setView({ dir, up });
  });
}
