# Stereo contact feasibility

The November 2026 offline study supports continuing with calibrated two-view
geometry, as long as each accepted point has reliably paired observations. Its
MediaPipe CPU detector and association candidate did not sustain qualified
bilateral contact across the harder synthetic scenes. Keep the perception and
material experiments separable while investigating missed or biased fingertips.

| Offline comparison | Observed result | Implication |
| --- | --- | --- |
| Known correspondences in the analytic sweep | A held-out seed with 0.5 px independent noise produced 0.893 mm p95 position error at 0.6 m range and a 0.5 m horizontal baseline. Adding 0.5° of yaw error or 10 mm of origin error raised p95 to 8.291 or 12.137 mm, respectively. | Calibrate the actual cameras and validate on held-out target locations. |
| Wrong correspondence control | The wrong pairing produced about 158 mm of 3D error at effectively zero reprojection residual. | Small reprojection residuals cannot establish hand or point identity. |
| Dropped views | Independent 30% drops left about 51% paired coverage. Error on the remaining samples stayed small under ideal calibration. | Report elapsed useful coverage including dropped and ambiguous observations. |
| Stationary generated pixels | VIDEO mode's near-hand index estimate had about 16 mm RMS jitter. IMAGE mode was stationary for the same image and still had about 97 mm p95 thumb/index error in that case. | Check accuracy and useful continuity alongside jitter on identical inputs. |
| Local surface probes | Skin and simple capsule probes were useful under known metric placement. Adding detector and pairing uncertainty missed overlaps on a held-out rendered pose. | Independent surface truth and detector suitability are separate checks. |
| Current-mesh material replay | Controlled press, smooth, pull and squeeze exercised the evolving mesh, cancellation and exact history. The combined browser run committed a controlled stroke. Detector runs in the harder scenes produced no commits. | Use controlled input to qualify material behavior, then earn the right to use live observations through receiver measurements. |
| Browser watchdog | A configured 80 ms loss deadline was followed by extra scheduling, geometry restoration and GPU completion delay on the software renderer. | Measure visible cancellation separately from a clock policy or WebGL fence. |

These are aggregate comparisons on analytic or generated articulated scenes,
including actual inference on the rendered images. They use no physical C920
observations and establish no Mac or Pi timing, accuracy or motion-to-photon
latency. Keep broad proportions and conditions with findings. Avoid comparing
percentiles from unrelated stages as if measured on one end-to-end clock.

Useful next qualifying evidence is a calibrated two-view receiver with held-out
metric targets, an independent relative exposure-time reference, and observed
source-to-render ages and valid coverage. Keep destructively editable material
behind explicit owner, freshness, rearm and cancellation checks until the
receiver can supply them. Begin with visible current-surface feedback and a
controlled edit to inspect the editor path on its own.
