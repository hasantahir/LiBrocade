BLENDER       ?= /Applications/Blender.app/Contents/MacOS/Blender
FFMPEG        ?= ffmpeg
PATTERN       ?= patterns/li_diamond.tex
STEM          := $(basename $(notdir $(PATTERN)))

# Mesh & solver parameters
MESH_RES      ?= 256
OT_ITERS      ?= 160
POLAR_R       ?= 140
POLAR_TH      ?= 360
TINT_STRENGTH ?= 1.0

# Render & animation parameters
RES           ?= 1024
HALT_TIME     ?= 8
FPS           ?= 30
STEP          ?= 1
DEVICE        ?= CPU
DISPERSION    ?= 0.0
LED_OFFSET    ?= 1.5
CRF           ?= 17
EXTRA_FLAGS   ?= --color --denoise
GAIN          ?= 0.6
EXPOSURE      ?= 0.0


BUILD_DIR     := $(CURDIR)/build
FRAMES_DIR    := $(BUILD_DIR)/$(STEM)_frames
BLEND_FILE    := $(BUILD_DIR)/$(STEM)_scene.blend
VIDEO_FILE    := $(BUILD_DIR)/$(STEM)_kinetic.mp4
LIBROCADE_DIR ?= ..
FORGE_FLAGS   ?=

.PHONY: stl blend render relight trace frames encode video preview hq-still uhd-still hq-video clean-frames clean

stl:
	python3 caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--mesh-res $(MESH_RES) --ot-iters $(OT_ITERS) \
		--polar-r $(POLAR_R) --polar-th $(POLAR_TH) \
		--tint-strength $(TINT_STRENGTH) $(FORGE_FLAGS)

blend: stl
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--kinetic --res $(RES) --halt-time $(HALT_TIME) \
		--device $(DEVICE) --dispersion $(DISPERSION) \
		--led-offset-mm $(LED_OFFSET) --gain $(GAIN) --exposure $(EXPOSURE) \
		--no-overwrite $(EXTRA_FLAGS)

render: stl
	$(MAKE) relight

# Render a still from the lens already solved by `make stl` (no new solve):
# for changes of light, exposure or colour mode only.
relight:
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--res $(RES) --halt-time 45 --device $(DEVICE) \
		--dispersion $(DISPERSION) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) --render

# Preview the caustic without Blender: forward ray trace of the solved lens
# (geometric optics, point source), tinted by the colour mask.
trace: stl
	python3 trace_check.py "$(BUILD_DIR)/$(STEM)_scene.json" --color

frames: blend
	mkdir -p "$(FRAMES_DIR)"
	"$(BLENDER)" --background "$(BLEND_FILE)" \
		--python-expr "import bpy, addon_utils; any('luxcore' in k.lower() for k in bpy.context.preferences.addons.keys()) or addon_utils.enable('bl_ext.user_default.blendluxcore', default_set=True, persistent=True)" \
		--render-output "$(FRAMES_DIR)/frame_" \
		--render-format PNG \
		--use-extension 1 \
		--frame-start 1 --frame-end 120 --frame-jump $(STEP) \
		--render-anim

encode:
	"$(FFMPEG)" -y -framerate $(FPS) -pattern_type glob -i "$(FRAMES_DIR)/frame_*.png" \
		-c:v libx264 -pix_fmt yuv420p -crf $(CRF) -preset slow \
		-vf "pad=ceil(iw/2)*2:ceil(ih/2)*2" -movflags +faststart \
		"$(VIDEO_FILE)"
	@echo "Encoded kinetic sweep: $(VIDEO_FILE)"

video: frames encode

preview:
	$(MAKE) clean-frames
	$(MAKE) video RES=512 HALT_TIME=3 STEP=4 FPS=10 \
		EXTRA_FLAGS="--tri-led --bloom --denoise" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_preview.mp4"


HQ_POLAR_R   ?= 256
HQ_POLAR_TH  ?= 720
HQ_FLAGS     ?= --tri-led --split-angle 0.6

hq-still:
	$(MAKE) stl MESH_RES=384 OT_ITERS=240 POLAR_R=$(HQ_POLAR_R) POLAR_TH=$(HQ_POLAR_TH)
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--led-offset-mm $(LED_OFFSET) --gain $(GAIN) --exposure $(EXPOSURE) \
		--res 1440 --halt-time 60 --device $(DEVICE) $(HQ_FLAGS) --render


uhd-still:
	$(MAKE) stl MESH_RES=384 OT_ITERS=240 POLAR_R=220 POLAR_TH=540
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--tri-led --led-offset-mm $(LED_OFFSET) --gain $(GAIN) --exposure $(EXPOSURE) \
		--bloom --split-angle 2.8 \
		--res 7680 --halt-time 60 --device $(DEVICE) --render

hq-video:
	$(MAKE) clean-frames
	$(MAKE) video MESH_RES=384 OT_ITERS=240 POLAR_R=220 POLAR_TH=540 \
		RES=1440 HALT_TIME=25 STEP=1 FPS=30 CRF=15 \
		EXTRA_FLAGS="--tri-led --bloom --split-angle 2.8" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_hq_kinetic.mp4"

clean-frames:
	rm -rf "$(FRAMES_DIR)"

clean:
	rm -rf "$(BUILD_DIR)"/*
