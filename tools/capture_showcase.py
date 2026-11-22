"""Capture the showcase film for samizdatpublications.com from the real build.

Drives public/index.html (run tools/build.py first) in headless Chromium, stops the
app's own frame loop, steps the clock and camera itself and reads every frame straight
off the WebGL canvas, so no DOM chrome (labels, HUD, toasts) can reach the picture.
Three scenes of 4 s: the perihelion close-up, the inner solar system, the Mars pass.

  python tools/capture_showcase.py --out <dir> --stills          # 960x540 probe frames
  python tools/capture_showcase.py --w 2560 --h 1440 --out <dir> # every frame, 30 fps

Then, from <dir>:
  ffmpeg -framerate 30 -i peri_%04d.jpg -framerate 30 -i wide_%04d.jpg -framerate 30 -i mars_%04d.jpg
    -filter_complex "[0:v][1:v][2:v]concat=n=3:v=1:a=0,scale=in_range=full:out_range=tv,format=yuv420p[v]"
    -map "[v]" -c:v libx264 -preset slow -crf 16 -pix_fmt yuv420p -movflags +faststart -an showcase/film.mp4
and showcase/poster.png is peri_0000 (the film's first frame).
"""
import argparse, base64, json, pathlib, sys, time
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent

PATCH = r"""
(() => {
  const OC = THREE.OrbitControls;
  THREE.OrbitControls = class extends OC { constructor(c, d) { super(c, d); window.__controls = this; window.__cam = c; } };
  const WR = THREE.WebGLRenderer;
  THREE.WebGLRenderer = function (o) {
    const r = new WR(o); window.__ren = r;
    const R = r.render.bind(r);
    // The range line to the nearest planet comes with a DOM tag that never reaches
    // the canvas; a bare line with no label reads as a stray, so the film drops it.
    r.render = function (s, c) {
      s.traverse(function (ob) { if (ob.isLine && ob.material && ob.material.color && ob.material.color.getHex() === 0x46ffa1) ob.visible = false; });
      return R(s, c);
    };
    return r;
  };
})();
"""

SETUP = r"""
([W, H]) => {
  window.requestAnimationFrame = () => 0;      // stop the app's own frame loop
  const S = CX.S;
  S.playing = false; S.labels = false; S.camPreset = 'none';
  S.orbits = true; S.grid = false;
  window.__controls.enabled = false;
  const r = window.__ren;
  r.setPixelRatio(1); r.setSize(W, H, false);
  const c = window.__cam; c.aspect = W / H; c.updateProjectionMatrix();
  return [r.domElement.width, r.domElement.height];
}
"""

# Scene definitions, evaluated in the page. Each returns a spec for progress u in [0,1].
SCENES = r"""
(() => {
  const V = (p) => new THREE.Vector3(p[0] * 10, p[2] * 10, -p[1] * 10);
  const P = (k, t) => V(CX.pos(k, t));
  const T = CX.tOfIso;
  const lerp = (a, b, u) => a + (b - a) * u;
  const K = window.__K || {};
  const PERI_LEAD = K.PERI_LEAD ?? 3.0, PERI_D = K.PERI_D ?? 10, PERI_UP = K.PERI_UP ?? 2.0;
  const WIDE_AZ = K.WIDE_AZ ?? 0.95, WIDE_EL = K.WIDE_EL ?? 0.62, WIDE_R = K.WIDE_R ?? 22, WIDE_MIX = K.WIDE_MIX ?? 0.4;
  const MARS_BACK = K.MARS_BACK ?? 2.4, MARS_SIDE = K.MARS_SIDE ?? 0.6, MARS_UP = K.MARS_UP ?? 1.0, MARS_MIX = K.MARS_MIX ?? 0.5;
  window.__SCENES = {
    // 1. Perihelion: the object close up, ion and dust tails streaming off it,
    //    the camera drifting slowly round it.
    peri: (u) => {
      const t = lerp(T('2025-10-24'), T('2025-10-28'), u);
      const cp = P('target', t);
      const sunDir = cp.clone().normalize();               // away from the Sun
      const side = new THREE.Vector3().crossVectors(sunDir, new THREE.Vector3(0, 1, 0)).normalize();
      const a = lerp(K.PERI_A0 ?? -0.85, K.PERI_A1 ?? -0.65, u);                     // slow orbit round the object
      const off = side.clone().multiplyScalar(Math.cos(a)).add(sunDir.clone().multiplyScalar(Math.sin(a)));
      const tgt = cp.clone().add(sunDir.clone().multiplyScalar(PERI_LEAD));
      const pos = tgt.clone().add(off.multiplyScalar(PERI_D)).add(new THREE.Vector3(0, PERI_UP, 0));
      return { t, pos, tgt, fov: 42, viz: {} };
    },
    wide: (u) => {
      const t = lerp(T(K.WIDE_T0 ?? '2025-10-12'), T(K.WIDE_T1 ?? '2025-11-08'), u);
      const cp = P('target', t);
      const cm = P('target', T('2025-10-25'));
      const phi = Math.atan2(cm.z, cm.x);                  // put the object between camera and Sun
      const az = phi + lerp(WIDE_AZ, WIDE_AZ + (K.WIDE_SWEEP ?? 0.14), u), el = WIDE_EL, R = WIDE_R;
      const tgt = cm.clone().multiplyScalar(WIDE_MIX);
      const pos = tgt.clone().add(new THREE.Vector3(Math.cos(az) * Math.cos(el) * R, Math.sin(el) * R, Math.sin(az) * Math.cos(el) * R));
      return { t, pos, tgt, fov: 46, viz: {} };
    },
    mars: (u) => {
      const t = lerp(T('2025-10-01'), T('2025-10-05'), u);
      const tm = T('2025-10-03');
      const cpm = P('target', tm), mpm = P('mars', tm);
      const dir = mpm.clone().sub(cpm).normalize();
      const side = new THREE.Vector3().crossVectors(dir, new THREE.Vector3(0, 1, 0)).normalize();
      const mp = P('mars', t), cp = P('target', t);
      const pos = mp.clone().add(dir.clone().multiplyScalar(MARS_BACK)).add(side.clone().multiplyScalar(MARS_SIDE + lerp(-0.15, 0.15, u))).add(new THREE.Vector3(0, MARS_UP, 0));
      const tgt = mpm.clone().lerp(cpm, MARS_MIX).add(mp.clone().sub(mpm));
      return { t, pos, tgt, fov: 44, viz: {} };
    },
  };
  return Object.keys(window.__SCENES);
})()
"""

# Framing settled on low-res probes, 11/21/2026.
TUNED = {"PERI_D": 8.5, "PERI_LEAD": 1.6, "PERI_UP": 2.6, "PERI_A0": -0.55, "PERI_A1": -0.40,
         "WIDE_AZ": 1.25, "WIDE_EL": 0.9, "WIDE_MIX": 0.68, "WIDE_R": 24,
         "WIDE_T0": "2025-10-20", "WIDE_T1": "2025-11-01", "WIDE_SWEEP": 0.10,
         "MARS_BACK": 4.6, "MARS_MIX": 0.78, "MARS_UP": 1.4}

SHOT = r"""
([name, u, dtMs, fmt]) => {
  const sp = window.__SCENES[name](u);
  const S = CX.S;
  CX.setT(sp.t, true);
  S.viz.antiTail = !!sp.viz.antiTail; S.viz.ecliptic = !!sp.viz.ecliptic;
  S.viz.dispatch = false; S.viz.ghost = false;
  const c = window.__cam;
  c.fov = sp.fov; c.position.copy(sp.pos); c.up.set(0, 1, 0); c.lookAt(sp.tgt); c.updateProjectionMatrix();
  window.__controls.target.copy(sp.tgt);
  CX.scene3d.update(dtMs);
  if (!fmt) return null;
  return window.__ren.domElement.toDataURL(fmt, 0.97);
}
"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--w", type=int, default=960)
    ap.add_argument("--h", type=int, default=540)
    ap.add_argument("--out", required=True)
    ap.add_argument("--fps", type=int, default=30)
    ap.add_argument("--dur", type=float, default=4.0)
    ap.add_argument("--stills", action="store_true")
    ap.add_argument("--scenes", default="peri,wide,mars")
    ap.add_argument("--warm", type=int, default=90, help="frames of particle warm-up before each scene")
    ap.add_argument("--k", default=json.dumps(TUNED))
    a = ap.parse_args()
    out = pathlib.Path(a.out); out.mkdir(parents=True, exist_ok=True)
    url = (ROOT / "public" / "index.html").as_uri()
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist"])
        pg = b.new_page(viewport={"width": 1280, "height": 720})
        pg.on("console", lambda m: m.type == "error" and print("console:", m.text, file=sys.stderr))
        pg.goto(url)
        pg.wait_for_function("!!(window.THREE && window.CX && THREE.OrbitControls)")
        pg.evaluate(PATCH)
        pg.keyboard.press("Escape"); time.sleep(0.4)
        pg.keyboard.press("Enter")
        pg.wait_for_function("!!(window.__cam && window.__controls && window.__ren)", timeout=20000)
        time.sleep(2.5)  # let boot's camera tween and the 900 ms autoplay timer pass
        print("canvas", pg.evaluate(SETUP, [a.w, a.h]))
        if a.k: pg.evaluate("k => { window.__K = k; }", json.loads(a.k))
        print("scenes", pg.evaluate(SCENES))
        dt = 1000.0 / a.fps
        fmt = "image/png" if a.stills else "image/jpeg"
        ext = "png" if a.stills else "jpg"
        for name in a.scenes.split(","):
            for _ in range(a.warm):            # particles reach steady state
                pg.evaluate(SHOT, [name, 0.0, dt, None])
            n = int(round(a.fps * a.dur))
            idx = [0, n // 2, n - 1] if a.stills else range(n)
            t0 = time.time()
            for i in idx:
                u = i / (n - 1)
                data = pg.evaluate(SHOT, [name, u, dt, fmt])
                (out / f"{name}_{i:04d}.{ext}").write_bytes(base64.b64decode(data.split(",", 1)[1]))
            print(name, "done", f"{time.time() - t0:.1f}s")
        b.close()


if __name__ == "__main__":
    main()
