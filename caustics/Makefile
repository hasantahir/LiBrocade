BLENDER       ?= /Applications/Blender.app/Contents/MacOS/Blender
PYTHON        ?= python3
FFMPEG        ?= ffmpeg
PATTERN       ?= patterns/hainan_deer_caustic.tex
STEM          := $(basename $(notdir $(PATTERN)))

# Exact Meyron-Merigot-Thibert solver & mesh parameters
TARGET_RES    ?= 0
MESH_RES      ?= 640
NEWTON_ITERS  ?= 12
TINT_STRENGTH ?= 1.0
BEAM_WAIST_MM ?= 0.0

# Render & animation parameters (physically realistic single-LED default)
RES           ?= 1024
HALT_TIME     ?= 15
FPS           ?= 30
STEP          ?= 1
DEVICE        ?= CPU
DISPERSION    ?= 0.0
PINHOLE_MM    ?= 0.8
LED_OFFSET    ?= 1.5
CRF           ?= 17
EXTRA_FLAGS   ?= --color --denoise
GAIN          ?= 1.2
EXPOSURE      ?= 0.0


BUILD_DIR     := $(CURDIR)/build
FRAMES_DIR    := $(BUILD_DIR)/$(STEM)_frames
BLEND_FILE    := $(BUILD_DIR)/$(STEM)_scene.blend
VIDEO_FILE    := $(BUILD_DIR)/$(STEM)_kinetic.mp4
LIBROCADE_DIR ?= ..
FORGE_FLAGS   ?=
FRAMES        ?= 120
RES_X         ?= $(RES)
RES_Y         ?= $(RES)
FFMPEG_VF     ?= pad=ceil(iw/2)*2:ceil(ih/2)*2

.PHONY: lens stl verify trace chromatic-check rgb-lasers rgb-trace rgb-render \
	blend render artistic-still relight frames encode video preview \
	mono-360-preview mono-360-hd hq-still uhd-still hq-video clean-frames clean

# Forge exact Cartesian-oval lens (watertight OBJ with exact split normals + STL + surface NPZ + STS report + verify)
lens:
	$(PYTHON) caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--target-res $(TARGET_RES) --mesh-res $(MESH_RES) \
		--newton-iters $(NEWTON_ITERS) --beam-waist-mm $(BEAM_WAIST_MM) \
		--tint-strength $(TINT_STRENGTH) $(FORGE_FLAGS)

stl: lens

# Automated 3-gate pass/fail ray-trace verification (exits non-zero on failure)
verify: lens
	$(PYTHON) trace_check.py "$(BUILD_DIR)/$(STEM)_scene.json" --check --color

# Forward ray-trace preview (realistic 0.8 mm pinhole by default)
trace: lens
	$(PYTHON) trace_check.py "$(BUILD_DIR)/$(STEM)_scene.json" --pinhole-mm $(PINHOLE_MM) --color

# Quantify single-lens PMMA chromatic fringing at 450 / 520 / 638 nm
chromatic-check: lens
	$(PYTHON) trace_check.py "$(BUILD_DIR)/$(STEM)_scene.json" --chromatic-check

# Design 3 independent wavelength-matched PMMA lenses for R(638nm), G(520nm), B(450nm) lasers
rgb-lasers:
	$(PYTHON) caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--rgb-lasers --target-res $(TARGET_RES) --mesh-res $(MESH_RES) \
		--beam-waist-mm $(BEAM_WAIST_MM) $(FORGE_FLAGS)

rgb-trace: rgb-lasers
	$(PYTHON) trace_check.py "$(BUILD_DIR)/$(STEM)_rgb_scene.json" --pinhole-mm 0.5

rgb-render: rgb-lasers
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_rgb_scene.json" \
		--res $(RES) --halt-time $(HALT_TIME) --device $(DEVICE) \
		--gain $(GAIN) --exposure $(EXPOSURE) --denoise --render

# Scene for animation: -50..+50 deg sweep (--kinetic), or 360 deg loop with --spin-360
blend: lens
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--kinetic --res-x $(RES_X) --res-y $(RES_Y) --frames $(FRAMES) \
		--halt-time $(HALT_TIME) --device $(DEVICE) --dispersion $(DISPERSION) \
		--pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--no-overwrite $(EXTRA_FLAGS)

# Physically realistic single-LED still render (default)
render: lens
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--res $(RES) --halt-time 30 --device $(DEVICE) \
		--dispersion $(DISPERSION) --pinhole-mm $(PINHOLE_MM) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) --render

# Separate artistic mode (tri-LED + bloom + AgX contrast look)
artistic-still: lens
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--artistic --res $(RES) --halt-time 30 --device $(DEVICE) \
		--pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) --denoise --render

frames: blend
	mkdir -p "$(FRAMES_DIR)"
	"$(BLENDER)" --background "$(BLEND_FILE)" \
		--python-expr "import bpy, addon_utils; any('luxcore' in k.lower() for k in bpy.context.preferences.addons.keys()) or addon_utils.enable('bl_ext.user_default.blendluxcore', default_set=True, persistent=True)" \
		--render-output "$(FRAMES_DIR)/frame_" \
		--render-format PNG \
		--use-extension 1 \
		--frame-start 1 --frame-end $(FRAMES) --frame-jump $(STEP) \
		--render-anim

encode:
	"$(FFMPEG)" -y -framerate $(FPS) -pattern_type glob -i "$(FRAMES_DIR)/frame_*.png" \
		-c:v libx264 -pix_fmt yuv420p -crf $(CRF) -preset slow \
		-vf "$(FFMPEG_VF)" -movflags +faststart \
		"$(VIDEO_FILE)"
	@echo "Encoded video: $(VIDEO_FILE)"

mono-360-preview:
	$(MAKE) clean-frames
	$(MAKE) video RES_X=1280 RES_Y=720 FRAMES=240 STEP=4 FPS=15 HALT_TIME=4 \
		DISPERSION=0.0 CRF=18 \
		EXTRA_FLAGS="--spin-360 --denoise" \
		FFMPEG_VF="format=gray,pad=ceil(iw/2)*2:ceil(ih/2)*2" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_mono360_720p_preview.mp4"

mono-360-hd:
	$(MAKE) clean-frames
	$(MAKE) video MESH_RES=640 \
		RES_X=1920 RES_Y=1080 FRAMES=240 STEP=1 FPS=30 HALT_TIME=12 \
		DISPERSION=0.0 CRF=15 \
		EXTRA_FLAGS="--spin-360 --denoise" \
		FFMPEG_VF="format=gray,pad=ceil(iw/2)*2:ceil(ih/2)*2" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_mono360_1080p.mp4"

video: frames encode

preview:
	$(MAKE) clean-frames
	$(MAKE) video RES=512 HALT_TIME=3 STEP=4 FPS=10 \
		EXTRA_FLAGS="--color --denoise" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_preview.mp4"

HQ_FLAGS ?= --color --denoise

hq-still:
	$(MAKE) lens TARGET_RES=280 MESH_RES=640
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--pinhole-mm $(PINHOLE_MM) --gain $(GAIN) --exposure $(EXPOSURE) \
		--res 1440 --halt-time 60 --device $(DEVICE) $(HQ_FLAGS) --render

uhd-still:
	$(MAKE) lens TARGET_RES=280 MESH_RES=640
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--pinhole-mm $(PINHOLE_MM) --gain $(GAIN) --exposure $(EXPOSURE) \
		--res 7680 --halt-time 60 --device $(DEVICE) $(HQ_FLAGS) --render

hq-video:
	$(MAKE) clean-frames
	$(MAKE) video TARGET_RES=220 MESH_RES=640 \
		RES=1440 HALT_TIME=25 STEP=1 FPS=30 CRF=15 \
		EXTRA_FLAGS="--color --denoise" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_hq_kinetic.mp4"

relight:
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--res-x $(RES_X) --res-y $(RES_Y) \
		--halt-time $(HALT_TIME) --device $(DEVICE) \
		--dispersion $(DISPERSION) --pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) --render

clean-frames:
	rm -rf "$(FRAMES_DIR)"

clean:
	rm -rf "$(BUILD_DIR)"/*
