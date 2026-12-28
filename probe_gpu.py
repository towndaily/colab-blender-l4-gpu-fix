"""GPU probe for Blender (run INSIDE Blender, background mode).

Renders one tiny Workbench frame — just enough to force Blender to
initialise its GPU backend — then prints the platform strings Blender
actually got. This is the pass/fail evidence for the Colab L4 fix:

  PASS  renderer names your NVIDIA GPU (e.g. "NVIDIA L4/PCIe/SSE2")
  FAIL  renderer contains "llvmpipe" or "Mesa"  -> you are rendering
        on the CPU in software, however fast your scene feels.

Usage:
  blender -b --factory-startup -noaudio --python probe_gpu.py
(Pattern adapted from Blender's own tests/python/gpu_info.py.)
"""
import gpu

import bpy

scene = bpy.context.scene
scene.render.engine = "BLENDER_WORKBENCH"
scene.render.resolution_x = 64
scene.render.resolution_y = 64
scene.render.resolution_percentage = 100

bpy.ops.render.render(animation=False, write_still=False)

print("GPU_VENDOR:  ", gpu.platform.vendor_get())
print("GPU_RENDERER:", gpu.platform.renderer_get())
print("GPU_VERSION: ", gpu.platform.version_get())
print("GPU_DEVICE:  ", gpu.platform.device_type_get())
