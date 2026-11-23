# Two-camera perception, contact and editor contract

This research draft joins calibrated observations, contact admission and one
editor transaction. The current detector candidate fails the useful-contact
comparisons in the harder synthetic scenes. The contact and history controls
are exercised with known observations.

## Capture and calibrated perception

One selected workspace revision binds unmirrored image dimensions, actual
capture mode, distortion model and per-camera intrinsics/extrinsics. Coordinates
are metres, right-handed x right/y down/z forward, with one declared world
origin in the calibrated workspace. Convert scene metres explicitly to editor
millimetres and account for object scale and transform. Hand-centred model
landmarks estimate pose and require independent calibration for scene position.

Include the following fields in each observation.

- Session/association epoch, sequence and selected calibration revision/hash.
- Per-view source/exposure interval and availability timestamps, clock domain,
  mapping, uncertainty, actual receipt and result time. Record observed cadence
  separately from the requested rate. The exposure end bounds availability.
- Source frame identity/hash for retained experiments, per-view drop reason,
  actual processed status and model/config revision. Record skipped input as
  missing rather than adding it to the latency sample.
- Hand track identity within its epoch, owner-association evidence/ambiguity and
  observation status. Array index or handedness alone cannot establish owner.
- Per-collider/joint position, source time and validity/uncertainty, with explicit
  measured-stereo, model-prior, predicted or unknown provenance. Unknown depth
  stays null and never qualifies for contact.

The detector sees raw physical camera pixels. Virtual clay/hand avatars, UI and
display occlusion are downstream. Measure physical positions and the common
visible workspace for each setup. Synthetic placements supply calibration
sensitivity controls. Recalibration or capture-size changes start a new epoch
and cancel in-progress material ownership.

Two independent CPU workers are a measured candidate. Select already available
latest pairs with bounded one-in-flight service per view and a pair assembler.
Pair observations only when association is supported. Report stale, dropped and
unknown intervals in the elapsed useful-coverage denominator. Qualify owner
association independently on the receiver.

## Contact observations

Contact consumes qualified metric colliders and the current object geometry and
transform revision. At each accepted update, query the updated surface before
computing penetration/control gain. Querying the original sphere after edits
has a demonstrated millimetre-scale discrepancy. The current prototype uses
a local signed sphere distance to an outward triangle. Its scope is the queried
local surface. Skin, capsule and rigid-sweep controls cover separate cases.

Each contact sample carries collider ID, association-epoch owner token, source
timestamp, qualified position/gap and quality. The token does not create owner
correctness. The perception layer must revoke quality when it cannot establish
the same owner. Object replacement/transform change, protocol/process failure,
stale source, clock reversal or Stop cancels the unfinished transaction.

The comparison uses a 150 ms maximum source age, a 100 ms maximum source gap,
80 ms and three observations for clear rearm, 4 mm of clear separation and 40 ms
of onset dwell with at least 1 mm of penetration. These are controlled settings
for the comparison. Reacquisition requires a qualified clear before a new
contact.

Pinch remains for menus, tools and colors. An explicit UI/material mode admits
only one action family. UI mode cancels the unfinished material transaction.
The material experiment calls its tangential brush `pinch`. Trigger that brush
only in material mode. Require explicit ownership when entering orbit and menus.

## One object transaction, two hands

Events are begin, start/update/end per collider, pause/resume, commit or cancel.
Both hands modify one object transaction. Every owner's proposal uses the same
pre-update surface. Deterministic summation and a shared displacement cap avoid
order dependence. A qualified release commits only when all contacts end.
Cancel restores the exact previous positions. Only a complete commit enters
undo/redo history.

The controls exercise two loss policies and the conditions for resume.

- Immediate cancellation restores the previous geometry on the first lost
  active observation.
- Pause freezes the entire bilateral transaction on first loss, including
  still-visible fingers. The 80 ms deadline is set once at first loss. Both
  hands stop editing until resume or cancellation.
- Resume requires the same qualified owner/collider set and at most 15 mm of position
  change from its last accepted observation. The resume observation performs no
  deformation. Rebase current finger and grip positions and source integration
  time while preserving the attachment. Resume from the newly observed position.
- Deadline, changed owner, excessive jump, UI, Stop, invalid clock or source
  staleness cancels exactly. A real independent watchdog must enforce the
  deadline even if no new frame arrives. The offline exact-deadline event is
  not proof of an 80 ms visible response. Verify actual watchdog dispatch,
  geometry restoration and display timing on the receiver.

The 80 ms and 15 mm limits are hypotheses. The controls cover short and sustained
loss as well as the exact deadline. Apply pause only after reliable association
and measure suitable limits on physical trials.

## Material response and display

Source time determines response gain and substeps. Exclude queue residence from
the simulated stroke duration. For press/smooth/tangential brush, nonnegative measured
gap gives zero deformation even when release hysteresis keeps the transaction
open. The experimental penetration gain `clamp(-gap / 6 mm, 0, 1)` controls the visual
response.
Pull uses a contact-acquired material attachment and bounded observed motion.
Resume excludes displacement over the missing interval. Squeeze combines
both proposals and an explicitly labeled visual volume correction. None
provides physical resistance or a validated constitutive clay model.

An editor adapter must report mutation/history completion, resulting geometry
revision, query/deformation/BVH costs and actual rendered-frame receipt. Match
each shown result to its source/geometry revision. Record source-to-result,
result-to-render, frame age, elapsed useful coverage and independent watchdog
delay. Current offline CPU and headless page callback results do not establish
physical motion-to-photon latency. The later combined browser fixture measures
actual native editing and WebGL fence completion on software SwiftShader. The
[findings](FINDINGS.md) describe the observed scope and limits.

Label predictive overlays as estimates and limit editing to qualified
observations. Show lost/paused/unknown status
clearly so users can withdraw/rearm without wondering why clay changed.
