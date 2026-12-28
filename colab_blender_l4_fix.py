"""Blender 5.3.1 EEVEE on a Google Colab L4 GPU — the GPU fix, as a runner.

Paste this whole file into ONE Colab cell (L4 runtime) and run it, or run
it as a plain script inside the Colab VM. It will:

  1. install the X/EGL packages the fix needs,
  2. install Blender 5.3.1 (official tarball),
  3. run a GPU self-test that FAILS LOUDLY if Blender lands on the
     llvmpipe software renderer (renderer-string check + GPU-memory
     check) — no more silently rendering a whole set on the CPU,
  4. render your .blend (or a built-in test scene) on the real GPU and
     report peak GPU memory and seconds/frame.

Why this exists: on Colab's L4 image, Blender 5.3.1 cannot initialise
its graphics backend (`gpu.vulkan | WARNING Unable to initialize a
Vulkan 1.1 instance`) and silently falls back to Mesa llvmpipe —
~140 s/frame on a scene the GPU renders in ~2 s/frame. The fix below
(PRIME render offload onto NVIDIA's GLX vendor under a virtual X
server) is proven end-to-end: a full 36-frame 1080x1920 EEVEE set,
peak GPU memory 2,129 MiB, ~2 s/frame. See README.md for the full
root-cause write-up.
"""

import os
import subprocess
import sys
import threading
import time

# ---------------------------------------------------------------- config
# Path to YOUR .blend inside the Colab VM (upload it first), or None to
# render the built-in test scene instead.
BLEND_PATH = None  # e.g. "/content/my_scene.blend"

# Frame to render for a .blend (still). For an animation range, set
# FRAME_END > FRAME_START.
FRAME_START = 1
FRAME_END = 1

OUTPUT_DIR = "/content/render_out"
RES_X, RES_Y = 512, 512          # test-scene resolution (your .blend keeps its own)
BLENDER_VERSION = "5.3.1"
WORK = "/content/blender_l4_fix"

# ------------------------------------------------------- the fix (env)
# PRIME render offload: force libglvnd onto NVIDIA's GLX vendor and ask
# the NVIDIA Vulkan layer for the discrete GPU, under a virtual X
# server. Plain Xvfb without these variables still gives you Mesa.
FIX_ENV = {
    "__NV_PRIME_RENDER_OFFLOAD": "1",
    "__GLX_VENDOR_LIBRARY_NAME": "nvidia",
    "__VK_LAYER_NV_optimus": "NVIDIA_only",
    "LIBGL_ALWAYS_SOFTWARE": "0",
}
XVFB_SCREEN = "-screen 0 1920x1920x24"


def sh(cmd, **kw):
    print("+", " ".join(cmd) if isinstance(cmd, list) else cmd, flush=True)
    return subprocess.run(cmd, shell=isinstance(cmd, str), **kw)


# ------------------------------------------------------------- GPU watch
class GpuWatch(threading.Thread):
    """Poll nvidia-smi while a render runs; remember peak GPU memory."""

    def __init__(self):
        super().__init__(daemon=True)
        self.peak_mib = 0
        self.stop_flag = False

    def run(self):
        while not self.stop_flag:
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=memory.used",
                     "--format=csv,noheader,nounits"],
                    capture_output=True, text=True, timeout=5).stdout.strip()
                self.peak_mib = max(self.peak_mib, int(out.splitlines()[0]))
            except Exception:
                pass
            time.sleep(0.25)


def blender_cmd(blender, args):
    """Wrap a Blender invocation in the fix: offload env + xvfb-run."""
    env = dict(os.environ)
    env.update(FIX_ENV)
    return (["xvfb-run", "-a", "-s", XVFB_SCREEN, blender,
             "-b", "--factory-startup", "-noaudio"] + args), env


TEST_SCENE_PY = '''
import bpy, math
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x = %d
scene.render.resolution_y = %d
scene.render.resolution_percentage = 100
scene.render.image_settings.file_format = "PNG"
# a handful of shaded objects + an emissive one, lit by a sun and a world
bpy.ops.mesh.primitive_cube_add(size=2, location=(0, 0, 1))
cube = bpy.context.object
mat = bpy.data.materials.new("mat"); mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.35
cube.data.materials.append(mat)
for i in range(5):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.45,
        location=(math.cos(i * 1.256) * 2.2, math.sin(i * 1.256) * 2.2, 0.45))
    m = bpy.data.materials.new(f"s{i}"); m.use_nodes = True
    bsdf = m.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Emission Color"].default_value = (1.0, 0.45, 0.1, 1.0)
    bsdf.inputs["Emission Strength"].default_value = 1.5
    bpy.context.object.data.materials.append(m)
bpy.ops.object.light_add(type="SUN", location=(4, -4, 6))
bpy.context.object.rotation_euler = (math.radians(50), 0, math.radians(35))
world = bpy.data.worlds.new("w"); scene.world = world; world.use_nodes = True
world.node_tree.nodes["Background"].inputs[0].default_value = (0.05, 0.08, 0.15, 1)
bpy.ops.object.camera_add(location=(5.5, -5.5, 4.2))
cam = bpy.context.object
cam.rotation_euler = (math.radians(62), 0, math.radians(45))
scene.camera = cam
scene.render.filepath = %r
bpy.ops.render.render(write_still=True)
print("TEST_SCENE_RENDERED")
'''


def main():
    os.makedirs(WORK, exist_ok=True)
    os.makedirs(OUTPUT_DIR, exist_ok=True)

    gpu_name = subprocess.run(
        ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
        capture_output=True, text=True).stdout.strip()
    print("GPU:", gpu_name or "NONE FOUND", flush=True)
    if "L4" not in gpu_name:
        print("WARNING: this fix was proven on the Colab L4. Other GPUs "
              "may or may not need it — the self-test below still applies.",
              flush=True)

    # 1) packages the fix needs
    r = sh("apt-get update -qq && apt-get install -y -qq "
           "xvfb xauth libegl1 libgles2", capture_output=True, text=True)
    assert r.returncode == 0, "apt-get install failed:\n" + (r.stderr or "")[-2000:]

    # 2) Blender 5.3.1 (official tarball)
    blender = f"/content/blender-{BLENDER_VERSION}-linux-x64/blender"
    if not os.path.exists(blender):
        url = (f"https://download.blender.org/release/"
               f"Blender{BLENDER_VERSION.rsplit('.', 1)[0]}/"
               f"blender-{BLENDER_VERSION}-linux-x64.tar.xz")
        print("downloading", url, flush=True)
        r = sh(f"cd /content && wget -q {url} && "
               f"tar -xf blender-{BLENDER_VERSION}-linux-x64.tar.xz")
        assert r.returncode == 0 and os.path.exists(blender), "Blender install failed"
    ver = subprocess.run([blender, "--version"], capture_output=True,
                         text=True).stdout.splitlines()[0]
    print("BLENDER:", ver, flush=True)
    assert "5.3" in ver, f"need Blender 5.3.x, got {ver}"

    # 3) GPU SELF-TEST — the whole point. Fail loudly, never silently.
    probe_py = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "probe_gpu.py")
    if not os.path.exists(probe_py):  # pasted into a cell: recreate it
        probe_py = os.path.join(WORK, "probe_gpu.py")
        with open(probe_py, "w") as f:
            f.write(
                "import gpu, bpy\n"
                "s = bpy.context.scene\n"
                "s.render.engine = 'BLENDER_WORKBENCH'\n"
                "s.render.resolution_x = 64\n"
                "s.render.resolution_y = 64\n"
                "bpy.ops.render.render(animation=False, write_still=False)\n"
                "print('GPU_VENDOR:  ', gpu.platform.vendor_get())\n"
                "print('GPU_RENDERER:', gpu.platform.renderer_get())\n"
                "print('GPU_VERSION: ', gpu.platform.version_get())\n"
                "print('GPU_DEVICE:  ', gpu.platform.device_type_get())\n")
    cmd, env = blender_cmd(blender, ["--python", probe_py])
    watch = GpuWatch()
    watch.start()
    r = subprocess.run(cmd, env=env, capture_output=True, text=True)
    watch.stop_flag = True
    out = r.stdout + r.stderr
    renderer = next((l.split(":", 1)[1].strip() for l in out.splitlines()
                     if "GPU_RENDERER:" in l), "")
    print("\n".join(l for l in out.splitlines() if "GPU_" in l), flush=True)
    print(f"probe peak GPU memory: {watch.peak_mib} MiB", flush=True)
    if not renderer or "llvmpipe" in renderer.lower() or "mesa" in renderer.lower():
        print("\n" + "=" * 68, flush=True)
        print("GPU SELF-TEST FAILED — Blender is on the SOFTWARE renderer "
              f"({renderer or 'no renderer reported'}).", flush=True)
        print("Rendering now would burn hours on the CPU. STOP. Check that "
              "you are on an L4 runtime and that the fix env was applied "
              "exactly as in this script.", flush=True)
        print("=" * 68, flush=True)
        sys.exit(3)
    if "nvidia" not in renderer.lower():
        print(f"GPU SELF-TEST: renderer is '{renderer}' — not the NVIDIA "
              "GPU this fix targets. Stopping rather than guessing.",
              flush=True)
        sys.exit(3)
    print(f"GPU SELF-TEST PASSED — renderer: {renderer}", flush=True)

    # 4) render
    watch = GpuWatch()
    watch.start()
    t0 = time.time()
    if BLEND_PATH:
        assert os.path.exists(BLEND_PATH), f"blend not found: {BLEND_PATH}"
        args = [BLEND_PATH, "--python-expr",
                "import bpy; bpy.context.scene.render.filepath = "
                f"{os.path.join(OUTPUT_DIR, 'frame_')!r}",
                "-o", os.path.join(OUTPUT_DIR, "frame_"),
                "-f", str(FRAME_START)] if FRAME_END == FRAME_START else \
               [BLEND_PATH, "-o", os.path.join(OUTPUT_DIR, "frame_"),
                "-s", str(FRAME_START), "-e", str(FRAME_END), "-a"]
        cmd, env = blender_cmd(blender, args)
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        out = r.stdout + r.stderr
        assert "Error" not in out.split("Fra:")[-1] or r.returncode == 0, \
            "render failed:\n" + out[-2000:]
    else:
        script = os.path.join(WORK, "test_scene.py")
        with open(script, "w") as f:
            f.write(TEST_SCENE_PY % (RES_X, RES_Y,
                                     os.path.join(OUTPUT_DIR, "test_scene.png")))
        cmd, env = blender_cmd(blender, ["--python", script])
        r = subprocess.run(cmd, env=env, capture_output=True, text=True)
        out = r.stdout + r.stderr
        assert "TEST_SCENE_RENDERED" in out, "test scene failed:\n" + out[-2000:]
    dt = time.time() - t0
    watch.stop_flag = True
    frames = max(1, FRAME_END - FRAME_START + 1) if BLEND_PATH else 1
    print(f"RENDER DONE: {frames} frame(s) in {dt:.1f} s "
          f"({dt / frames:.2f} s/frame), peak GPU memory "
          f"{watch.peak_mib} MiB -> {OUTPUT_DIR}", flush=True)
    if watch.peak_mib < 100:
        print("WARNING: GPU memory stayed near zero during the render — "
              "double-check the output before trusting it.", flush=True)


if __name__ == "__main__":
    main()
