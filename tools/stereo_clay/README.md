# Offline stereo contact research

This research compares two-view hand observations and the resulting contact
behavior on synthetic inputs. It starts from WiggleControl `8ff1ae6` and uses
its existing synthetic-hand renderer, reference scorer and pinned browser
provider assets. The production gesture runtime remains in Rust. These tools
use Python for geometry and Blender bindings and JavaScript for browser and
editor experiments. They work from generated or saved fixtures and open no
physical sensor or system input device.

See the [perception-to-editor contract](INTEGRATION-CONTRACT-DRAFT.md) and
[research findings](FINDINGS.md) for conclusions and evidence limits.

## Analytic and lifecycle controls

From the repository root, with Python 3.11 or later and Node 20 or later:

```sh
python3 -B -m unittest discover -s tools/stereo_clay -p 'test_*.py'
node --test tools/stereo_clay/test_scheduling.mjs tools/stereo_clay/test_time_response.mjs
python3 -B tools/stereo_clay/run_analytic.py NEW_SWEEP_DIR
```

The analytic sweep produces 492 cases with 181 source frames apiece. It varies
placement, image noise, calibration, skew and missing observations under known
marker correspondence. `--resume` checks the source and case inventory before
reusing completed cases. Use a fresh output path outside the repository for each
new experiment.

`volume_controls.py` uses NumPy. `collider_controls.py` uses the existing
[contact requirements lock](../synthetic/contact-requirements.lock) for the
Blender API and python-fcl. Run these files directly with the optional isolated
research interpreter. Neither set needs input files or an editor checkout.

## Rendered hands and offline detector

Use the [synthetic hand setup](../synthetic/README.md#articulated-reference-geometry),
the pinned [MHR asset](../synthetic/mhr-asset.json) and the same contact requirements.
Generate the paired source and reproject its two hands into independent views:

```sh
RENDER_PYTHON tools/synthetic/render_hand_reference.py LOD1_FBX NEW_PAIRED_DIR \
  --hand-only --closing-steps 9 --closure 1 --pair-closing --skin-check
RENDER_PYTHON tools/stereo_clay/render_stereo.py NEW_PAIRED_DIR/source.blend \
  NEW_PAIRED_DIR/labels.json NEW_DATASET --frames 9 --width 640
RENDER_PYTHON tools/stereo_clay/verify_render.py NEW_DATASET NEW_READBACK_JSON
```

`RENDER_PYTHON` stands for the prepared interpreter. Retain the FBX license with the assets. The renderer records the scene, rig and
image hashes. The
stereo readback checks repaired articulation, image and surface bytes, rig
segment lengths and oracle reconstruction. Only fixtures created by the paired
renderer are needed.

For local Chromium inference, prepare the MediaPipe 1.1.1 assets using
[`fetch_provider_assets.py`](../fetch_provider_assets.py) with a fresh output
and a cache outside Git. Put the pinned `package/vision_bundle.mjs`, the files
from `package/wasm/` and `hand_landmarker.task` in one flat scratch directory.
The inference runner checks every required byte against the provider lock.
Set `BROWSER_PATH` if Chromium is installed outside `/usr/bin/chromium`.
`PLAYWRIGHT_INDEX_MJS` is the entry of an existing Playwright package. Use a
disposable browser environment with only the generated fixture dataset served
on loopback.

```sh
node tools/stereo_clay/infer_stereo.mjs NEW_DATASET NEW_PREDICTIONS \
  --assets FLAT_ASSET_DIR --lock packaging/provider-assets.lock.json \
  --playwright PLAYWRIGHT_INDEX_MJS
python3 -B tools/stereo_clay/score_stereo.py NEW_DATASET NEW_PREDICTIONS NEW_SCORE_JSON
```

Use the default sequential run to analyze each exposure. For worker scheduling
comparisons select `--execution workers --schedule latest-pair`, then use
`verify_worker_timing.py` and `probe_timeline.py`. The scorer distinguishes
reference-assisted evaluation from image-only pairing. The perturbation tools
build matched blur, skew, dropout and static-image controls from these same
generated assets. Their command-line usage declares the required manifests.

## Optional native material replay

The editor adapters call a separate compatible Atelier checkout supplied by the
local operator. They expect `src/geometry.js`, `src/history.js`, `src/project.js`
and installed Three.js. The optional combined browser runner also uses that
checkout's esbuild. The known interface was tested with an 81,920-triangle mesh.
WiggleControl contains the adapters and synthetic controls. Run them with an
editor checkout you are authorized to use.

```sh
node tools/stereo_clay/replay_clay.mjs SOURCE_APP NEW_MESH_RUN --coupled
python3 -B tools/stereo_clay/verify_coupled_material.py NEW_MESH_RUN NEW_MESH_READBACK_JSON
```

The combined browser runner adds `--execution workers --schedule latest-pair
--app SOURCE_APP --pipeline controlled` to inference. Select
`--pipeline-models off` for the editor-only comparison or `--pipeline detector`
for provisional detector-driven replay. The editor replay fixture is separate
from the production editor and device runtime. A controlled edit qualifies the
contact and history path under known inputs. Physical accuracy, synchronization,
GPU display latency and felt use require a separate receiver trial.
