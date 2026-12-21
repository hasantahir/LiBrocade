PYTHON        ?= python3
FFMPEG        ?= ffmpeg
PATTERN       ?= patterns/hainan_deer_caustic.tex
STEM          := $(basename $(notdir $(PATTERN)))

# Exact Meyron-Merigot-Thibert solver & mesh parameters
LATTICE       ?= auto
BRICK_ASPECT  ?= 0
TARGET_RES    ?= 0
MESH_RES      ?= 640
NEWTON_ITERS  ?= 12
TINT_STRENGTH ?= 1.0
BEAM_WAIST_MM ?= 0.0

# Mitsuba 3 GPU rendering & animation parameters
# BACKEND=auto selects NVIDIA CUDA/OptiX -> Apple Silicon Metal -> LLVM CPU -> Scalar
BACKEND       ?= auto
RES           ?= 1024
SPP           ?= 256
ANIM_SPP      ?= 128
FPS           ?= 30
STEP          ?= 1
DISPERSION    ?= 0.0044
SPD           ?= phosphor-white
FINISH        ?= diamond-turned
EMITTER_SHAPE ?= disk
AMBIENT       ?= 0.002
PINHOLE_MM    ?= 0.8
LED_OFFSET    ?= 1.5
SPOKE_MARGIN  ?= 0.5
RGB_MISALIGN  ?= 0.0
RGB_TILT_DEG  ?= 0.0
CRF           ?= 17
EXTRA_FLAGS   ?=
RENDER_FLAGS  ?=
ENCODE_FLAGS  ?=
GAIN          ?= 1.2
EXPOSURE      ?= 0.0

BUILD_DIR     := $(CURDIR)/build
FRAMES_DIR    := $(BUILD_DIR)/$(STEM)_frames
VIDEO_FILE    := $(BUILD_DIR)/$(STEM)_kinetic.mp4
LIBROCADE_DIR ?= ..
FORGE_FLAGS   ?=
FRAMES        ?= 120
RES_X         ?= $(RES)
RES_Y         ?= $(RES)

.PHONY: lens stl verify trace chromatic-check mfg-pack rgb-mfg-pack mold-pack rgb-mold-pack \
	white-render white-hq-still white-video \
	color-render color-video \
	rgb-lasers rgb-trace rgb-render rgb-video \
	rgb-sectors rgb-sectors-trace rgb-sectors-render rgb-sectors-video \
	rgb-crosstalk \
	render artistic-still dispersion-still relight frames encode video preview \
	mono-360-preview mono-360-hd hq-still uhd-still hq-video clean-frames clean

# Forge exact Cartesian-oval lens (watertight OBJ with exact split normals + STL + surface NPZ + STS report + verify)
lens:
	$(PYTHON) caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--lattice $(LATTICE) --brick-aspect $(BRICK_ASPECT) \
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

# Supplier-ready manufacturing package: 2-sheet A3 ISO-10110 drawing PDF + STEP AP214 + IGES 5.3 + STS Polar/Cartesian CSV + STL + ZIP
NURBS_GRID     ?= 161
SHRINKAGE_PCT  ?= 0.6
MOLD_DRAFT_DEG ?= 3.0
MAX_ACCEL_G    ?= 3.0
MFG_FLAGS      ?=
mfg-pack: lens
	$(PYTHON) export_mfg_pack.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--nurbs-grid $(NURBS_GRID) --max-accel-g $(MAX_ACCEL_G) $(MFG_FLAGS)

rgb-mfg-pack: rgb-lasers
	$(PYTHON) export_mfg_pack.py "$(BUILD_DIR)/$(STEM)_rgb_scene.json" \
		--nurbs-grid $(NURBS_GRID) --max-accel-g $(MAX_ACCEL_G) $(MFG_FLAGS)

# Zero-fillet convex-ridge Negative NiP Master Mold Insert package (handedness-flipped + shrinkage-compensated)
mold-pack: lens
	$(PYTHON) export_mfg_pack.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--mold-negative --shrinkage-pct $(SHRINKAGE_PCT) --mold-draft-deg $(MOLD_DRAFT_DEG) \
		--nurbs-grid $(NURBS_GRID) --max-accel-g $(MAX_ACCEL_G) $(MFG_FLAGS)

rgb-mold-pack: rgb-lasers
	$(PYTHON) export_mfg_pack.py "$(BUILD_DIR)/$(STEM)_rgb_scene.json" \
		--mold-negative --shrinkage-pct $(SHRINKAGE_PCT) --mold-draft-deg $(MOLD_DRAFT_DEG) \
		--nurbs-grid $(NURBS_GRID) --max-accel-g $(MAX_ACCEL_G) $(MFG_FLAGS)

# =============================================================================
# TRACK 1: Single Bright White LED + Colorless Cast PMMA (Realistic Physics)
# =============================================================================
white-render: lens
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --res $(RES) --spp $(SPP) \
		--dispersion $(DISPERSION) --spd $(SPD) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) $(RENDER_FLAGS)

white-hq-still:
	$(MAKE) lens TARGET_RES=280 MESH_RES=640
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --res 1440 --spp 512 \
		--dispersion $(DISPERSION) --spd $(SPD) --spectral-samples 15 \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) --pinhole-samples 32 \
		--gain $(GAIN) --exposure $(EXPOSURE) $(RENDER_FLAGS)

white-video: lens
	$(MAKE) clean-frames
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) $(ANIM_MODE_FLAG) --res-x $(RES_X) --res-y $(RES_Y) \
		--frames $(FRAMES) --step $(STEP) --spp $(ANIM_SPP) \
		--dispersion $(DISPERSION) --spd $(SPD) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--frames-dir "$(FRAMES_DIR)" --no-overwrite $(RENDER_FLAGS) \
		--video "$(BUILD_DIR)/$(STEM)_white_kinetic.mp4" --fps $(FPS) --crf $(CRF) --ffmpeg "$(FFMPEG)"

# =============================================================================
# TRACK 2 — Model D: White LED + Patterned OTM Architectural Colour Filter
# =============================================================================
color-render: lens
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --color --res $(RES) --spp $(SPP) \
		--dispersion $(DISPERSION) --spd $(SPD) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) \
		--gain $(GAIN) --exposure $(EXPOSURE) $(RENDER_FLAGS)

color-video: lens
	$(MAKE) clean-frames
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --color $(ANIM_MODE_FLAG) --res-x $(RES_X) --res-y $(RES_Y) \
		--frames $(FRAMES) --step $(STEP) --spp $(ANIM_SPP) \
		--dispersion $(DISPERSION) --spd $(SPD) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--frames-dir "$(FRAMES_DIR)" --no-overwrite $(RENDER_FLAGS) \
		--video "$(BUILD_DIR)/$(STEM)_color_kinetic.mp4" --fps $(FPS) --crf $(CRF) --ffmpeg "$(FFMPEG)"

# =============================================================================
# TRACK 2 — Model A: 3-Lens Dichroic-Combined RGB Lasers (638 / 520 / 450 nm)
# =============================================================================
rgb-lasers:
	$(PYTHON) caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--lattice $(LATTICE) --brick-aspect $(BRICK_ASPECT) \
		--rgb-lasers --target-res $(TARGET_RES) --mesh-res $(MESH_RES) \
		--beam-waist-mm $(BEAM_WAIST_MM) $(FORGE_FLAGS)

rgb-trace: rgb-lasers
	$(PYTHON) trace_check.py "$(BUILD_DIR)/$(STEM)_rgb_scene.json" --pinhole-mm 0.5

rgb-render: rgb-lasers
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_rgb_scene.json" \
		--backend $(BACKEND) --res $(RES) --spp $(SPP) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--rgb-misalign-mm $(RGB_MISALIGN) --rgb-tilt-deg $(RGB_TILT_DEG) \
		--gain $(GAIN) --exposure $(EXPOSURE) $(RENDER_FLAGS)

rgb-video: rgb-lasers
	$(MAKE) clean-frames
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_rgb_scene.json" \
		--backend $(BACKEND) $(ANIM_MODE_FLAG) --res-x $(RES_X) --res-y $(RES_Y) \
		--frames $(FRAMES) --step $(STEP) --spp $(ANIM_SPP) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--rgb-misalign-mm $(RGB_MISALIGN) --rgb-tilt-deg $(RGB_TILT_DEG) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--frames-dir "$(FRAMES_DIR)" --no-overwrite $(RENDER_FLAGS) \
		--video "$(BUILD_DIR)/$(STEM)_rgb_kinetic.mp4" --fps $(FPS) --crf $(CRF) --ffmpeg "$(FFMPEG)"

# =============================================================================
# TRACK 2 — Model B: Unified Single-Disk 3-Sector Partitioned RGB (Baffled 120-deg)
# =============================================================================
rgb-sectors:
	$(PYTHON) caustic_forge.py "$(PATTERN)" --outdir "$(BUILD_DIR)" \
		--librocade-dir "$(LIBROCADE_DIR)" \
		--lattice $(LATTICE) --brick-aspect $(BRICK_ASPECT) \
		--rgb-sectors --spoke-margin-mm $(SPOKE_MARGIN) \
		--target-res $(TARGET_RES) --mesh-res $(MESH_RES) \
		--beam-waist-mm $(BEAM_WAIST_MM) $(FORGE_FLAGS)

rgb-sectors-trace: rgb-sectors
	$(PYTHON) trace_check.py "$(BUILD_DIR)/$(STEM)_rgb_sectors_scene.json" --pinhole-mm 0.5

rgb-sectors-render: rgb-sectors
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_rgb_sectors_scene.json" \
		--backend $(BACKEND) --res $(RES) --spp $(SPP) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--rgb-misalign-mm $(RGB_MISALIGN) \
		--gain $(GAIN) --exposure $(EXPOSURE) $(RENDER_FLAGS)

rgb-sectors-video: rgb-sectors
	$(MAKE) clean-frames
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_rgb_sectors_scene.json" \
		--backend $(BACKEND) $(ANIM_MODE_FLAG) --res-x $(RES_X) --res-y $(RES_Y) \
		--frames $(FRAMES) --step $(STEP) --spp $(ANIM_SPP) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--rgb-misalign-mm $(RGB_MISALIGN) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--frames-dir "$(FRAMES_DIR)" --no-overwrite $(RENDER_FLAGS) \
		--video "$(BUILD_DIR)/$(STEM)_rgb_sectors_kinetic.mp4" --fps $(FPS) --crf $(CRF) --ffmpeg "$(FFMPEG)"

# =============================================================================
# TRACK 2 — Model C: Single Unmasked PMMA Disk + 3 Offset RGB LEDs (Cross-Talk)
# =============================================================================
rgb-crosstalk: lens
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --rgb-crosstalk --res $(RES) --spp $(SPP) \
		--led-offset-mm $(LED_OFFSET) --pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--gain $(GAIN) --exposure $(EXPOSURE) $(RENDER_FLAGS)

# Default `render` invokes realistic colorless White LED physics (use `color-render` for OTM filter)
render: white-render

# Separate artistic mode (tri-LED + optical HDR bloom + AgX Medium High Contrast look)
artistic-still: lens
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --artistic --res $(RES) --spp $(SPP) \
		--pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) $(RENDER_FLAGS)

# Physical cast-PMMA Cauchy spectral dispersion preview (nd=1.492659, vd=57.98, 15 bands)
dispersion-still: lens
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --dispersion 0.0044 --spd $(SPD) --spectral-samples 15 \
		--finish $(FINISH) --ambient $(AMBIENT) \
		--res $(RES) --spp $(SPP) --pinhole-mm $(PINHOLE_MM) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--out "$(BUILD_DIR)/$(STEM)_dispersion_mitsuba_render.png" $(RENDER_FLAGS)

# Render animation frames directly on GPU (default: -50..+50 deg --kinetic; pass ANIM_MODE_FLAG="--spin-360" for 360 loop)
ANIM_MODE_FLAG ?= --kinetic

frames: lens
	mkdir -p "$(FRAMES_DIR)"
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) $(ANIM_MODE_FLAG) \
		--res-x $(RES_X) --res-y $(RES_Y) \
		--frames $(FRAMES) --step $(STEP) --spp $(ANIM_SPP) \
		--dispersion $(DISPERSION) --spd $(SPD) --finish $(FINISH) --ambient $(AMBIENT) \
		--pinhole-mm $(PINHOLE_MM) --emitter-shape $(EMITTER_SHAPE) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--frames-dir "$(FRAMES_DIR)" --no-overwrite $(EXTRA_FLAGS) $(RENDER_FLAGS)

# Encode frames to MP4 (auto-uses system ffmpeg or bundled imageio-ffmpeg)
encode:
	$(PYTHON) render_mitsuba.py --encode-only \
		--frames-dir "$(FRAMES_DIR)" --video "$(VIDEO_FILE)" \
		--fps $(FPS) --crf $(CRF) --ffmpeg "$(FFMPEG)" $(ENCODE_FLAGS)

video: frames encode

preview:
	$(MAKE) clean-frames
	$(MAKE) video RES=512 ANIM_SPP=64 STEP=4 FPS=10 \
		EXTRA_FLAGS="--color" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_preview.mp4"

mono-360-preview:
	$(MAKE) clean-frames
	$(MAKE) video RES_X=1280 RES_Y=720 FRAMES=240 STEP=4 FPS=15 ANIM_SPP=64 \
		DISPERSION=0.0 CRF=18 \
		ANIM_MODE_FLAG="--spin-360" EXTRA_FLAGS="--grayscale" ENCODE_FLAGS="--grayscale" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_mono360_720p_preview.mp4"

mono-360-hd:
	$(MAKE) clean-frames
	$(MAKE) video MESH_RES=640 \
		RES_X=1920 RES_Y=1080 FRAMES=240 STEP=1 FPS=30 ANIM_SPP=128 \
		DISPERSION=0.0 CRF=15 \
		ANIM_MODE_FLAG="--spin-360" EXTRA_FLAGS="--grayscale" ENCODE_FLAGS="--grayscale" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_mono360_1080p.mp4"

HQ_FLAGS ?= --color

hq-still:
	$(MAKE) lens TARGET_RES=280 MESH_RES=640
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --pinhole-mm $(PINHOLE_MM) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--res 1440 --spp 512 $(HQ_FLAGS) $(RENDER_FLAGS)

uhd-still:
	$(MAKE) lens TARGET_RES=280 MESH_RES=640
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --pinhole-mm $(PINHOLE_MM) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		--res 7680 --spp 256 $(HQ_FLAGS) $(RENDER_FLAGS)

hq-video:
	$(MAKE) clean-frames
	$(MAKE) video TARGET_RES=220 MESH_RES=640 \
		RES=1440 ANIM_SPP=192 STEP=1 FPS=30 CRF=15 \
		EXTRA_FLAGS="--color" \
		VIDEO_FILE="$(BUILD_DIR)/$(STEM)_hq_kinetic.mp4"

# Re-render existing forged lens with different lighting/backend/exposure without re-solving
relight:
	$(PYTHON) render_mitsuba.py "$(BUILD_DIR)/$(STEM)_scene.json" \
		--backend $(BACKEND) --res-x $(RES_X) --res-y $(RES_Y) --spp $(SPP) \
		--dispersion $(DISPERSION) --pinhole-mm $(PINHOLE_MM) --led-offset-mm $(LED_OFFSET) \
		--gain $(GAIN) --exposure $(EXPOSURE) \
		$(EXTRA_FLAGS) $(RENDER_FLAGS)

clean-frames:
	rm -rf "$(FRAMES_DIR)"

clean:
	rm -rf "$(BUILD_DIR)"/*
