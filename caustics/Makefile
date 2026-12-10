BLENDER       ?= /Applications/Blender.app/Contents/MacOS/Blender
FFMPEG        ?= ffmpeg
PATTERN       ?= patterns/li_diamond.tex
STEM          := $(basename $(notdir $(PATTERN)))

# Mesh & solver parameters
LATTICE       ?= auto
BRICK_ASPECT  ?= 0
TARGET_RES    ?= 0
MESH_RES      ?= 384
OT_ITERS      ?= 180
POLAR_R       ?= 220
POLAR_TH      ?= 540
TINT_STRENGTH ?= 1.0

# Render & animation parameters
RES           ?= 1024
HALT_TIME     ?= 8
FPS           ?= 30
STEP          ?= 1
DEVICE        ?= CPU
DISPERSION    ?= 0.0
PINHOLE_MM    ?= 0.8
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
FRAMES        ?= 120
RES_X         ?= $(RES)
RES_Y         ?= $(RES)
FFMPEG_VF     ?= pad=ceil(iw/2)*2:ceil(ih/2)*2

.PHONY: stl blend render relight trace frames encode video preview \
	mono-360-preview mono-360-hd hq-still uhd-still hq-video clean-frames clean

stl:
	python3 caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--lattice $(LATTICE) --brick-aspect $(BRICK_ASPECT) \
		--target-res $(TARGET_RES) \
		--mesh-res $(MESH_RES) --ot-iters $(OT_ITERS) \
		--polar-r $(POLAR_R) --polar-th $(POLAR_TH) \
		--tint-strength $(TINT_STRENGTH) $(FORGE_FLAGS)

# Scene for animation: the -50..+50 deg sweep (--kinetic), or the 360 deg
# loop when EXTRA_FLAGS contains --spin-360 (which takes precedence).
blend: stl
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--kinetic --res-x $(RES_X) --res-y $(RES_Y) --frames $(FRAMES) \
		--halt-time $(HALT_TIME) --device $(DEVICE) --dispersion $(DISPERSION) \
		--pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--no-overwrite $(EXTRA_FLAGS)

render: stl
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--res $(RES) --halt-time 45 --device $(DEVICE) \
		--dispersion $(DISPERSION) --pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) --render

# Render frames 1..$(FRAMES) of the saved scene
frames: blend
	mkdir -p "$(FRAMES_DIR)"
	"$(BLENDER)" --background "$(BLEND_FILE)" \
		--python-expr "import bpy, addon_utils; any('luxcore' in k.lower() for k in bpy.context.preferences.addons.keys()) or addon_utils.enable('bl_ext.user_default.blendluxcore', default_set=True, persistent=True)" \
		--render-output "$(FRAMES_DIR)/frame_" \
		--render-format PNG \
		--use-extension 1 \
		--frame-start 1 --frame-end $(FRAMES) --frame-jump $(STEP) \
		--render-anim

# Encode the frames; FFMPEG_VF sets the video filter (e.g. greyscale)
encode:
	"$(FFMPEG)" -y -framerate $(FPS) -pattern_type glob -i "$(FRAMES_DIR)/frame_*.png" \
		-c:v libx264 -pix_fmt yuv420p -crf $(CRF) -preset slow \
		-vf "$(FFMPEG_VF)" -movflags +faststart \
		"$(VIDEO_FILE)"
	@echo "Encoded video: $(VIDEO_FILE)"

# Fast 720p monochrome 360-deg preview (60 frames, ~3 min on CPU)
mono-360-preview:
	$(MAKE) clean-frames
	$(MAKE) video RES_X=1280 RES_Y=720 FRAMES=240 STEP=4 FPS=15 HALT_TIME=4 \
		DISPERSION=0.0 CRF=18 \
		EXTRA_FLAGS="--spin-360 --denoise" \
		FFMPEG_VF="format=gray,pad=ceil(iw/2)*2:ceil(ih/2)*2" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_mono360_720p_preview.mp4"

# Full HD 1080p seamless monochrome 360-deg loop (240 frames = 8s at 30fps)
mono-360-hd:
	$(MAKE) clean-frames
	$(MAKE) video MESH_RES=384 OT_ITERS=240 POLAR_R=256 POLAR_TH=720 \
		RES_X=1920 RES_Y=1080 FRAMES=240 STEP=1 FPS=30 HALT_TIME=12 \
		DISPERSION=0.0 CRF=15 \
		EXTRA_FLAGS="--spin-360 --denoise" \
		FFMPEG_VF="format=gray,pad=ceil(iw/2)*2:ceil(ih/2)*2" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_mono360_1080p.mp4"

video: frames encode

preview:
	$(MAKE) clean-frames
	$(MAKE) video RES=512 HALT_TIME=3 STEP=4 FPS=10 \
		EXTRA_FLAGS="--tri-led --bloom --denoise" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_preview.mp4"


HQ_POLAR_R   ?= 256
HQ_POLAR_TH  ?= 720
HQ_FLAGS     ?= --tri-led

hq-still:
	$(MAKE) stl MESH_RES=384 OT_ITERS=240 POLAR_R=$(HQ_POLAR_R) POLAR_TH=$(HQ_POLAR_TH)
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) --gain $(GAIN) --exposure $(EXPOSURE) \
		--res 1440 --halt-time 60 --device $(DEVICE) $(HQ_FLAGS) --render


uhd-still:
	$(MAKE) stl MESH_RES=384 OT_ITERS=240 POLAR_R=256 POLAR_TH=720
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--tri-led --pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) --gain $(GAIN) --exposure $(EXPOSURE) \
		--bloom \
		--res 7680 --halt-time 60 --device $(DEVICE) --render

hq-video:
	$(MAKE) clean-frames
	$(MAKE) video MESH_RES=384 OT_ITERS=240 POLAR_R=256 POLAR_TH=720 \
		RES=1440 HALT_TIME=25 STEP=1 FPS=30 CRF=15 \
		EXTRA_FLAGS="--tri-led --bloom" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_hq_kinetic.mp4"

relight:
	"$(BLENDER)" --background --python-exit-code 1 --python setup_blender_scene.py -- \
		"$(BUILD_DIR)/$(STEM)_scene.json" \
		--res-x $(RES_X) --res-y $(RES_Y) \
		--halt-time $(HALT_TIME) --device $(DEVICE) \
		--dispersion $(DISPERSION) --pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) --render

# Preview the caustic without Blender: forward ray trace of the solved lens
# (geometric optics, point source), tinted by the colour mask.
trace: stl
	python3 trace_check.py "$(BUILD_DIR)/$(STEM)_scene.json" --color

clean-frames:
	rm -rf "$(FRAMES_DIR)"

clean:
	rm -rf "$(BUILD_DIR)"/*
