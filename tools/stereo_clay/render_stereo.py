#!/usr/bin/env python3
"""Finite two-view MHR controls, derived from the MIT owning renderer at8ff1ae6.

No sensor access. Both views use the same evaluated scene and source time.
The original corrected articulation and independent FCL surface measurements
are retained; anatomical qualification remains explicitly limited.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import resource
import sys
import time

import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Quaternion, Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'synthetic'))
from pinch_pose import DEFAULT_ANGLES, LIMITS
from render_hand_reference import forward_flexion
from skin_clearance import collision_object, surface_distance, distal_skin_clearance
from stereo import Camera
from anatomy_checks import selected_self_checks


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic(path, value):
    temp = path.with_suffix(path.suffix + '.pending')
    temp.write_text(json.dumps(value, sort_keys=True, indent=2, allow_nan=False)+'\n')
    os.replace(temp, path)


def geometry(mesh, graph):
    evaluated = mesh.evaluated_get(graph)
    data = evaluated.data
    data.calc_loop_triangles()
    points = [evaluated.matrix_world @ v.co for v in data.vertices]
    triangles = [tuple(t.vertices) for t in data.loop_triangles]
    return points, triangles


def camera_object(scene, calibration):
    data = bpy.data.cameras.new('StereoCamera')
    obj = bpy.data.objects.new('StereoCamera', data)
    scene.collection.objects.link(obj)
    right, down, forward = [Vector(v) for v in calibration.rotation]
    rotation = Matrix((right, -down, -forward)).transposed().to_4x4()
    obj.matrix_world = Matrix.Translation(Vector(calibration.center_m)) @ rotation
    data.sensor_fit = 'HORIZONTAL'
    data.sensor_width = 36
    data.lens = 36 * calibration.fx / calibration.width
    data.clip_start, data.clip_end = .01, 10
    return obj


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source_scene', type=Path)
    parser.add_argument('source_labels', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--frames', type=int, default=9)
    parser.add_argument('--width', type=int, default=640)
    parser.add_argument('--layout', choices=['separated', 'crossing'], default='separated')
    parser.add_argument('--profile', choices=['development', 'validation-tilt', 'validation-entry-curl'], default='development',
                        help='Untuned held-out placement/orientation; same rig and flexion recipe')
    parser.add_argument('--fps',type=int,choices=[20,30,60],default=20,
                        help='Declared synthetic exposure cadence, not measured C920 output')
    args = parser.parse_args()
    if not 9 <= args.frames <= 61 or args.width not in [640, 1280, 1920]:
        parser.error('Use9..61 frames and matched16:9 widths640/1280/1920')
    height = args.width * 9 // 16
    if args.output.exists():
        parser.error('Use a fresh bounded output; interrupted frames remain evidence')
    args.output.mkdir(mode=0o700)
    original = json.loads(args.source_labels.read_text())
    if (original['reference_hand_count'] != 2 or original['pose_recipe'] != 'forward-flex-v2'
            or original['asset_sha256'] != 'd66fbca815bcde6532f728f1f63071003c5d43ff44f56e263a0807baec1ae055'):
        raise ValueError('Expected exact original corrected paired MHR scene')
    source_files = [Path(__file__), Path(__file__).with_name('stereo.py'),Path(__file__).with_name('anatomy_checks.py')]
    source_files += [Path(__file__).resolve().parents[1] / 'synthetic' / n for n in
                     ['render_hand_reference.py', 'pinch_pose.py', 'skin_clearance.py']]
    manifest = dict(schema='vrsculpt2cam.rendered-stereo/v1', layout=args.layout,
                    source_scene_sha256=sha(args.source_scene), source_labels_sha256=sha(args.source_labels),
                    code_sha256={p.name: sha(p) for p in source_files},
                    source_asset_sha256=original['asset_sha256'], blender=bpy.app.version_string,
                    python=sys.version, source_fps=args.fps, frames=args.frames,
                    image_size=[args.width, height], renderer='Cycles CPU,2threads,12samples,seed0',
                    split='validation-pose-entry' if args.profile=='validation-entry-curl' else 'validation-placement' if args.profile=='validation-tilt' else 'development-pilot',
                    profile=args.profile, cameras_opened=False, cameras=[],
                    limits=['Corrected research articulation bounds, not certified human joint limits',
                            'Rig joint markers and retained skin anchors have distinct definitions',
                            'Whole-hand self-collision is not certified by distal thumb/index clearance',
                            'Perfect shared exposure time; no physical camera timing or distortion',
                            'Rendered hand appearance is not real-camera detector validation'])
    new_pose=args.profile=='validation-entry-curl'
    parameters=dict(DEFAULT_ANGLES);limits=dict(LIMITS)
    if new_pose:
        for finger in ['middle','ring','pinky']:
            for joint,angle in enumerate([.24,.32,.16],1):
                parameters[f'r_{finger}{joint}']=angle
                limits[f'r_{finger}{joint}']=[0,[.45,.6,.4][joint-1]]
    started = time.perf_counter()
    bpy.ops.wm.open_mainfile(filepath=str(args.source_scene.resolve()))
    scene = bpy.context.scene
    rigs = [scene.objects['body_world'], scene.objects['ReferenceHandB']]
    meshes = [scene.objects['body_mesh'], scene.objects['ReferenceHandBMesh']]
    rig = rigs[0]
    for hand in rigs:
        for bone in hand.pose.bones:
            bone.rotation_mode = 'QUATERNION'
            bone.rotation_quaternion = Quaternion()
    bpy.context.view_layer.update()
    base = rig.matrix_world.copy()
    unit_scale = base.to_scale().x
    point = lambda name: rig.matrix_world @ rig.pose.bones[name].head
    wrist, middle = point('r_wrist'), point('r_middle1')
    center = wrist + (middle-wrist)*1.05
    up = (middle-wrist).normalized()
    side = (point('r_index1')-point('r_pinky1')).normalized()
    normal = side.cross(up).normalized()
    old_rotation = scene.camera.matrix_world.to_3x3()
    right = old_rotation @ Vector((1, 0, 0))
    camera_up = old_rotation @ Vector((0, 1, 0))
    forward = old_rotation @ Vector((0, 0, -1))
    to_workspace = Matrix((right, -camera_up, forward)).to_4x4() @ Matrix.Translation(-center)
    reflection = Matrix.Diagonal((-1, 1, 1, 1))
    rest = {n: rig.pose.bones[n].head.copy() for n in
            ['r_index2', 'r_index3', 'r_index_null']}
    normal_local = (base.to_3x3().inverted() @ normal).normalized()
    children = {f'r_{finger}{j}': f'r_{finger}{j+1}' if j < 3 else f'r_{finger}_null'
                for finger in ['index', 'middle', 'ring', 'pinky'] for j in [1, 2, 3]}
    children.update(r_thumb2='r_thumb3', r_thumb3='r_thumb_null')
    axes = {}
    for name in parameters:
        axis = ((point(children[name])-point(name)).cross(normal).normalized()
                if name in children else normal)
        axes[name] = (rig.data.bones[name].matrix_local.to_3x3().inverted() @
                      (base.to_3x3().inverted() @ axis)).normalized()
    names = original['landmark_names']
    all_rest={n:rig.pose.bones[n].head.copy() for n in names
              if any(n.startswith('r_'+finger) for finger in ['index','middle','ring','pinky']) and not n.endswith('1')}
    initial_points, _ = geometry(meshes[0], bpy.context.evaluated_depsgraph_get())
    # Fixed rest-skin vertices, not per-frame detector-dependent nearest points.
    anchor_indices = {n: min(range(len(initial_points)), key=lambda i:
                            (initial_points[i]-point(n)).length_squared)
                      for n in names if n.endswith('_null')}
    negative_control_rejected = False
    bad = rig.pose.bones['r_index1']
    bad.rotation_quaternion = Quaternion(axes['r_index1'], -.5)
    bpy.context.view_layer.update()
    try:
        forward_flexion(rest, {n: rig.pose.bones[n].head for n in rest}, normal_local, unit_scale)
    except ValueError:
        negative_control_rejected = True
    if not negative_control_rejected:
        raise ValueError('Historical backward-flexion negative control was not rejected')
    manifest['backward_flexion_negative_control_rejected'] = True
    scene.render.resolution_x, scene.render.resolution_y = args.width, height
    scene.render.resolution_percentage = 100
    scene.render.threads = 2
    scene.cycles.seed = 0
    validation = args.profile != 'development'
    target = Vector((0,.015,.7)) if new_pose else Vector((0, .025, .75)) if validation else Vector((0, 0, .6))
    camera_centers = [(-.24,-.135,0),(.24,.135,0)] if new_pose else [(-.21, -.12, 0), (.21, -.12, 0)] if validation else [(-.25, -.140625, 0), (.25, .140625, 0)]
    calibrations = [Camera.look_at(c, target, args.width, height) for c in camera_centers]
    cameras = [camera_object(scene, c) for c in calibrations]
    manifest['cameras'] = [c.matrix_record() for c in calibrations]
    manifest['coordinates'] = 'Right-handed xright,ydown,zforward;metres;unmirrored top-left pixels'
    manifest['landmark_names'] = names
    manifest['joint_bounds_rad'] = limits
    manifest['target_angles_rad']=parameters
    manifest['hand_uniform_scales']=[.92,.85] if new_pose else [1,1]
    manifest['detector_input']='Unmodified physical-scene RGB render; virtual clay/HUD never inserted into detector pixels'
    light = scene.objects['Key']
    light.location = (-.25, -.45, .15)
    light.rotation_euler = (target-light.location).to_track_quat('-Z', 'Y').to_euler()
    light.data.energy = 8
    atomic(args.output/'manifest.json', manifest)
    all_frames = []
    for index in range(args.frames):
        phase = index / (args.frames-1)
        closure = [max(0., min(1., (phase-.15)/.1, (.75-phase)/.1)),
                   max(0., min(1., (phase-.35)/.1, (.90-phase)/.1))]
        if validation:
            closure.reverse()
        half_spacing = .5 if new_pose else .14 if validation else .12
        x = -half_spacing if args.layout == 'separated' else -half_spacing+phase*2*half_spacing
        locations = [target+Vector((x, 0, 0)), target+Vector((-x, 0, .14 if args.layout == 'crossing' else 0))]
        frame = dict(frame=index, source_us=1+round(index*1e6/args.fps),
                     exposure_us=[1+round(index*1e6/args.fps)]*2, hands=[], views=[])
        for hi, (hand, mesh, amount, location) in enumerate(zip(rigs, meshes, closure, locations)):
            for name, angle in parameters.items():
                hand.pose.bones[name].rotation_quaternion = Quaternion(axes[name], angle*amount)
            tilt = (Matrix.Rotation(math.radians((28 if hi else -25) if new_pose else (12 if hi else -12)),4,'Y') @
                    Matrix.Rotation(math.radians((15 if hi else -12) if new_pose else (6 if hi else -8)),4,'X')) if validation else Matrix.Identity(4)
            scale=manifest['hand_uniform_scales'][hi]
            hand.matrix_world = Matrix.Translation(location) @ tilt @ (reflection if hi else Matrix.Identity(4)) @ Matrix.Scale(scale,4) @ to_workspace @ base
        bpy.context.view_layer.update()
        graph = bpy.context.evaluated_depsgraph_get()
        surfaces = [geometry(m, graph) for m in meshes]
        collision = surface_distance(*[collision_object(*g) for g in surfaces])
        if collision['surface_intersection']:
            raise ValueError('Reference hands intersect; preserve this failed output')
        frame['between_hand_surface'] = collision
        bvhs = [BVHTree.FromPolygons(v, t, all_triangles=True) for v, t in surfaces]
        for hi, (hand, mesh, amount, (vertices, triangles)) in enumerate(zip(rigs, meshes, closure, surfaces)):
            world = [hand.matrix_world @ hand.pose.bones[n].head for n in names]
            skin = distal_skin_clearance(mesh, graph)
            if skin['surface_intersection']:
                raise ValueError('Selected distal surfaces intersect')
            record = dict(id=f'reference-{hi}', closure=amount, world_m=[list(v) for v in world],
                          rig_world_matrix=list(map(list, hand.matrix_world)), distal_skin=skin,
                          rig_tip_gap_m=(world[4]-world[8]).length,
                          index_forward_displacement_m=forward_flexion(rest,
                              {n: hand.pose.bones[n].head for n in rest}, normal_local, unit_scale*manifest['hand_uniform_scales'][hi]),
                          anchors={n: dict(vertex=i, world_m=list(vertices[i])) for n, i in anchor_indices.items()})
            if new_pose:
                record['all_long_finger_forward_displacement_m']=forward_flexion(all_rest,
                    {n:hand.pose.bones[n].head for n in all_rest},normal_local,unit_scale*manifest['hand_uniform_scales'][hi])
                record['selected_nonadjacent_skin_checks']=selected_self_checks(mesh,graph)
            surface_file = args.output/f'{index:03d}-hand-{hi}.npz'
            np.savez_compressed(surface_file, vertices_m=np.asarray(vertices), triangles=np.asarray(triangles, dtype=np.int32))
            record['surface'] = dict(file=surface_file.name, sha256=sha(surface_file), vertices=len(vertices), triangles=len(triangles))
            frame['hands'].append(record)
        for vi, (camera, calibration) in enumerate(zip(cameras, calibrations)):
            scene.camera = camera
            bpy.context.view_layer.update()
            view = dict(camera=vi, image=f'{index:03d}-view-{vi}.png', hands=[])
            for hi, record in enumerate(frame['hands']):
                points = [Vector(v) for v in record['world_m']]
                native = [world_to_camera_view(scene, camera, p) for p in points]
                pixels = [[p.x*args.width, (1-p.y)*height] for p in native]
                residual = max(math.dist(pixel, calibration.project(p)) for pixel, p in zip(pixels, points))
                if residual > .005:
                    raise ValueError(f'Blender/pinhole projection disagreed:{residual}px')
                anchors = {}
                for name, anchor in record['anchors'].items():
                    p = Vector(anchor['world_m']); origin = Vector(calibration.center_m)
                    direction = p-origin; distance = direction.length; direction.normalize()
                    hits = [bvh.ray_cast(origin, direction, distance+.001) for bvh in bvhs]
                    hit_distances = [h[3] for h in hits if h[0] is not None]
                    visible = bool(hit_distances) and abs(min(hit_distances)-distance) <= .0002
                    anchors[name] = dict(image_px=calibration.project(p), visible=visible,
                                         ray_first_surface_distance_m=min(hit_distances) if hit_distances else None)
                view['hands'].append(dict(id=record['id'], image_px=pixels, skin_anchors=anchors,
                                          markers_in_frame=all(calibration.in_frame(p) for p in pixels),
                                          native_projection_residual_px=residual))
            scene.render.filepath = str((args.output/view['image']).resolve())
            before = time.perf_counter()
            bpy.ops.render.render(write_still=True)
            view['render_wall_ms'] = (time.perf_counter()-before)*1000
            view['image_sha256'] = sha(args.output/view['image'])
            frame['views'].append(view)
        atomic(args.output/f'{index:03d}-labels.json', frame)
        all_frames.append(dict(frame=index, labels=f'{index:03d}-labels.json', sha256=sha(args.output/f'{index:03d}-labels.json')))
        atomic(args.output/'progress.json', dict(completed=all_frames, terminal=False))
        size = sum(p.stat().st_size for p in args.output.iterdir() if p.is_file())
        if size > 256*1024**2:
            raise ValueError('256MiB output bound exceeded')
        print(json.dumps(dict(frame=index, complete_views=2, output_bytes=size)), flush=True)
    complete = dict(frames=all_frames, terminal=True, wall_seconds=time.perf_counter()-started,
                    process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                    manifest_sha256=sha(args.output/'manifest.json'))
    atomic(args.output/'complete.json', complete)
    atomic(args.output/'progress.json', complete)


if __name__ == '__main__':
    main()
