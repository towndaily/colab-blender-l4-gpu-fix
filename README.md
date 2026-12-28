# Blender 5.3.1 EEVEE on Google Colab L4 — the GPU fix

Blender 5.3.1 on a Google Colab **L4** runtime silently renders EEVEE on
the CPU. This repo is the fix — proven end-to-end, with a self-test that
refuses to let you waste a session on software rendering.

**The fix, in one block:**

```bash
apt-get install -y xvfb xauth libegl1 libgles2

__NV_PRIME_RENDER_OFFLOAD=1 \
__GLX_VENDOR_LIBRARY_NAME=nvidia \
__VK_LAYER_NV_optimus=NVIDIA_only \
LIBGL_ALWAYS_SOFTWARE=0 \
xvfb-run -a -s "-screen 0 1920x1920x24" blender -b ...
```

## Symptom

- `nvidia-smi` looks perfectly healthy. The GPU is there.
- Blender renders anyway — at CPU speed. A 1080×1920 EEVEE frame of a
  ~3,000-object scene takes **~2 min 20 s**, and GPU memory stays at
  **0 MiB** the whole time.
- The log carries the tell, once, and then Blender carries on silently:

  ```
  gpu.vulkan | WARNING Unable to initialize a Vulkan 1.1 instance
  ```

- A GPU probe inside Blender reports the renderer as **llvmpipe**
  (Mesa's software OpenGL) instead of the L4.
- Running under `xvfb-run` alone changes nothing.

## Root cause, in plain words

Colab does not install its NVIDIA driver the normal Linux way — the
driver is injected by the host. Compute (CUDA) is injected completely,
which is why `nvidia-smi` and Cycles-CUDA work. The **graphics** half of
the driver registration is incomplete on the L4 image: the pieces that
tell the Vulkan/OpenGL loader layers "the NVIDIA card is here" are
missing or point the wrong way.

Blender 5.3 made **Vulkan the default graphics backend** on Linux.
Vulkan initialisation fails (the warning above), Blender falls back —
silently, by design — and the fallback lands on Mesa **llvmpipe**, a
software renderer. EEVEE is GPU-only by design, so what you get is Mesa
pretending to be a GPU, at ~1/70th of the speed. Xvfb alone cannot help:
a virtual X display's own GLX *is* Mesa.

## Why the fix works

The environment variables force the issue at the loader layer instead
of hoping registration is correct:

- `__GLX_VENDOR_LIBRARY_NAME=nvidia` tells libglvnd "for GLX, use
  NVIDIA's vendor library" — bypassing the broken default pick.
- `__NV_PRIME_RENDER_OFFLOAD=1` enables PRIME render offload, so the
  context created under the (Mesa-served) virtual X server is actually
  executed on the NVIDIA GPU.
- `__VK_LAYER_NV_optimus=NVIDIA_only` does the same steering for the
  Vulkan layer.
- `LIBGL_ALWAYS_SOFTWARE=0` forbids the quiet software fallback.
- `xvfb-run` supplies the X server the GLX path wants — this time with
  the offload variables set, which is the part the naive Xvfb attempt
  misses. `libegl1`/`libgles2` complete the graphics userspace the
  image is missing.

## Proof

Measured 2026-12-28 on a Colab L4 runtime, Blender 5.3.1, a real
production scene (~3,000 objects, 1080×1920 EEVEE):

| | Software fallback (before) | With the fix |
|---|---|---|
| Renderer reported by Blender | llvmpipe (Mesa) | NVIDIA L4 |
| Peak GPU memory | 0 MiB | **2,129 MiB** |
| Frame time | ~140 s/frame | **~2 s/frame** (after scene load) |
| Full set | impractical (sessions died mid-render) | **36/36 frames rendered and delivered** |

The self-test gate ran *before* the set: probe frame on the GPU
(2,129 MiB peak), then the full render.

As far as we can find, this is the first published end-to-end fix for
Blender 5.3's EEVEE on Colab L4. The closest prior art covers
Blender ≤ 5.2 (the OpenGL-default era) or states outright that EEVEE
is not supported in a Colab VM. If you have a counterexample, open an
issue — we'd rather update this than be wrong.

## Use it

**Notebook:** open `colab_blender_l4_fix.ipynb` in Colab, choose an
**L4** runtime, set `BLEND_PATH` (or leave `None` for the built-in
test scene), run all cells.

**Script:** paste `colab_blender_l4_fix.py` into one Colab cell, or
run it inside the VM. It installs the packages and Blender, runs the
GPU self-test, then renders.

**Already have Blender installed?** Run just the self-test against any
Blender build:

```bash
blender -b --factory-startup -noaudio --python probe_gpu.py
```

If `GPU_RENDERER` says llvmpipe/Mesa, you are on the CPU — whatever
your frame times feel like. The runner additionally watches
`nvidia-smi` during the probe and the render and reports peak GPU
memory; a render that holds ~0 MiB is not a GPU render.

## Notes & limits

- **L4-specific.** In our testing the Colab T4 worked with a plain
  `blender -b` invocation, no fix needed. The L4 is the faster card
  (~2× the T4's frame rate on our scene, 24 GB vs 16 GB) — it was
  worth fixing.
- **Blender 5.3.x.** 5.3 is the first release line with Vulkan as the
  Linux default backend, which is why this failure is new. Community
  Colab renderers for Blender ≤ 5.2 exist and work differently.
- **Cycles users:** CUDA/OptiX were never broken — this is an
  EEVEE/graphics-backend problem only.
- The self-test exits with code 3 and a loud message on failure. Wire
  it into your own pipelines the same way: probe first, render second,
  never trust a frame time alone.

## Credits

- Found and proven by [towndaily](https://github.com/towndaily) —
  research notes and the failure log are summarised above.
- The offload env-var pattern was shipped earlier (without GPU
  engagement proof, for Blender ≤ 5.2) by the
  [JonesthemBones Google Colab Blender Renderer](https://github.com/JonesthemBones/Google-Colab-Blender-Renderer).
- Google's Brax documentation names the underlying Colab trait
  (driver not installed via APT → graphics registration missing).

## License

MIT — see [LICENSE](LICENSE).

---

**Who this is for:** anyone rendering Blender on a cloud GPU — Google Colab L4 / T4 / A100 runtimes, Google AI Pro and Colab Pro subscribers using their compute units for Blender work, headless Linux NVIDIA machines, and anyone whose Eevee render silently falls back to llvmpipe / Mesa software rendering on a cloud GPU instance. Keywords: Google Colab GPU rendering, NVIDIA L4 cloud GPU, Blender 5.3 Eevee headless, PRIME render offload, Vulkan ICD llvmpipe fallback fix.
