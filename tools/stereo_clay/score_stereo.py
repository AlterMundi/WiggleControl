"""Score real detector outputs against independent rendered truth.

Reference palm association is evaluation-only, reusing the owning scorer. The
separate image-only epipolar baselines never see reference positions/identities.
Unknown reference identity stays unscored, including overlapped palm centers.
"""
import argparse
import hashlib
import itertools
import json
import math
from pathlib import Path
import statistics
import sys
import time

from stereo import Camera, triangulate, fixed_depth_plane
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'synthetic'))
from summarize_pair_closure import associate


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def stats(values):
    if not values:
        return dict(n=0, p50=None, p95=None, max=None)
    ordered = sorted(values)
    return dict(n=len(values), p50=statistics.median(ordered),
                p95=ordered[math.ceil(.95*len(ordered))-1], max=ordered[-1])


def pixels(row, width, height):
    return [[(p['x']*width, p['y']*height) for p in hand] for hand in row['landmarks']]


def reference_matches(points, references):
    refs = []
    for hand in references:
        p = hand['image_px']
        refs.append(dict(id=hand['id'], center=[(p[5][i]+p[17][i])/2 for i in [0, 1]],
                         width=math.dist(p[5], p[17])))
    centers = [[(p[5][i]+p[17][i])/2 for i in [0, 1]] for p in points]
    return associate(centers, refs)


def image_only_pairs(cameras, points, conservative):
    """Declared epipolar baseline; not a qualified temporal ownership tracker."""
    if not all(points):
        return dict(pairs=[], reason='missing-view', best_cost=None, margin=None)
    options = []
    count = min(map(len, points))
    for left in itertools.combinations(range(len(points[0])), count):
        for right in itertools.permutations(range(len(points[1])), count):
            pairs = list(zip(left, right))
            residuals = []
            valid = True
            for a, b in pairs:
                for p, q in zip(points[0][a], points[1][b]):
                    value = triangulate(cameras[0], p, cameras[1], q)
                    if not value['valid']:
                        valid = False
                        break
                    residuals.append(value['reprojection_px'])
            if valid:
                options.append((statistics.mean(residuals), pairs))
    options.sort()
    if not options:
        return dict(pairs=[], reason='unqualified-geometry', best_cost=None, margin=None)
    best, pairs = options[0]
    margin = options[1][0]-best if len(options)>1 else None
    reason = None
    if conservative and best > 4:
        reason = 'mean-reprojection-over4px'
    elif conservative and margin is not None and margin <= 2:
        reason = 'association-cost-margin-at-most2px'
    return dict(pairs=[] if reason else pairs, reason=reason, best_cost=best, margin=margin)


def score(dataset, predictions):
    manifest = json.loads((dataset/'manifest.json').read_text())
    complete = json.loads((dataset/'complete.json').read_text())
    inferred = json.loads((predictions/'complete.json').read_text())
    if not complete['terminal'] or not inferred['terminal']:
        raise ValueError('Expected completed render and model runs')
    if complete['manifest_sha256'] != digest(dataset/'manifest.json'):
        raise ValueError('Render manifest changed')
    run = json.loads((predictions/'run.json').read_text())
    if inferred['run_sha256'] != digest(predictions/'run.json') or run['dataset_manifest_sha256'] != complete['manifest_sha256']:
        raise ValueError('Prediction run mismatch')
    rows = []
    for view in [0, 1]:
        path = predictions/f'view-{view}.json'
        if inferred['views'][view]['sha256'] != digest(path):
            raise ValueError('Prediction bytes changed')
        rows.append(json.loads(path.read_text())['rows'])
    if any(len(r)!=len(complete['frames']) for r in rows):
        raise ValueError('Missing source intervals, including missed detections')
    cameras = [Camera(**{key:value for key, value in c.items() if key in Camera.__dataclass_fields__})
               for c in manifest['cameras']]
    center_control=triangulate(cameras[0],(cameras[0].cx,cameras[0].cy),
                               cameras[1],(cameras[1].cx,cameras[1].cy))
    prior_z=manifest.get('monocular_fixed_plane_prior_z_m')
    if prior_z is None:
        if not center_control['valid']:
            raise ValueError('Fixed-plane baseline needs declared plane or intersecting optical axes')
        prior_z=center_control['point_m'][2]
    width, height = manifest['image_size']
    branches = {name: dict(errors=[], tip_errors=[], axis_errors=[[],[],[]], reprojection=[],
                          anchor_errors=[], mono_errors=[], gap_errors=[], proxy_skin_gap_errors=[],
                          accepted_pairs=0, known_correct_pairs=0, wrong_pairs=0, unknown_pairs=0,
                          whole_frames_with_both_hands_under5mm=0, rejected_frames=0)
                for name in ['oracle-evaluation-pairing', 'image-only-epipolar', 'image-only-conservative']}
    trace = []
    input_detections = [[],[]]
    algorithm_ms = []
    for index, item in enumerate(complete['frames']):
        if digest(dataset/item['labels']) != item['sha256']:
            raise ValueError('Reference labels changed')
        frame = json.loads((dataset/item['labels']).read_text())
        points = [pixels(rows[v][index], width, height) for v in [0,1]]
        for v in [0,1]:
            row = rows[v][index]
            if (row['frame'] != index or row['sourceUs'] != frame['exposure_us'][v]
                    or row['sha256'] != frame['views'][v]['image_sha256']):
                raise ValueError('Frame/time/image lineage mismatch')
            input_detections[v].append(len(points[v]))
        matches = [reference_matches(points[v], frame['views'][v]['hands']) for v in [0,1]]
        labels = {h['id']: h for h in frame['hands']}
        oracle = [(a,b) for a,ha in matches[0].items() for b,hb in matches[1].items() if ha==hb]
        before = time.perf_counter()
        pairs = {'oracle-evaluation-pairing': dict(pairs=oracle, reason='reference-geometry-for-scoring-only'),
                 'image-only-epipolar': image_only_pairs(cameras, points, False),
                 'image-only-conservative': image_only_pairs(cameras, points, True)}
        algorithm_ms.append((time.perf_counter()-before)*1000)
        record = dict(frame=index, source_us=frame['source_us'], detections=[len(p) for p in points],
                      evaluation_reference_assignment=matches, branches={})
        for name, association in pairs.items():
            acc = branches[name]
            acc['rejected_frames'] += not bool(association['pairs'])
            pair_records=[];frame_errors=[];correct_count=0
            for a,b in association['pairs']:
                acc['accepted_pairs'] += 1
                first, second = matches[0].get(a), matches[1].get(b)
                state = 'unknown-reference' if first is None or second is None else 'correct' if first==second else 'wrong'
                acc[{'unknown-reference':'unknown_pairs','correct':'known_correct_pairs','wrong':'wrong_pairs'}[state]] += 1
                estimates = [triangulate(cameras[0], p, cameras[1], q)
                             for p,q in zip(points[0][a],points[1][b])]
                pair_record = dict(detection_indices=[a,b], evaluation_identity=state, reference=first if state=='correct' else None,
                                   triangulated=estimates)
                if state == 'correct':
                    correct_count += 1
                    hand = labels[first]
                    errors=[]
                    for joint,(estimate,truth) in enumerate(zip(estimates,hand['world_m'])):
                        if not estimate['valid']:
                            continue
                        position=estimate['point_m']
                        error=math.dist(position,truth)*1000
                        errors.append(error);frame_errors.append(error)
                        acc['errors'].append(error)
                        acc['reprojection'].append(estimate['reprojection_px'])
                        for axis in range(3):
                            acc['axis_errors'][axis].append(abs(position[axis]-truth[axis])*1000)
                        if joint in [4,8]:
                            acc['tip_errors'].append(error)
                        mono=fixed_depth_plane(cameras[0],points[0][a][joint],prior_z)
                        if mono is not None:
                            acc['mono_errors'].append(math.dist(mono,truth)*1000)
                        if joint in [4,8,12,16,20]:
                            bone=manifest['landmark_names'][joint]
                            visible=all(next(h for h in view['hands'] if h['id']==first)['skin_anchors'][bone]['visible']
                                        for view in frame['views'])
                            if visible:
                                acc['anchor_errors'].append(math.dist(position,hand['anchors'][bone]['world_m'])*1000)
                    if estimates[4]['valid'] and estimates[8]['valid']:
                        gap=math.dist(estimates[4]['point_m'],estimates[8]['point_m'])
                        acc['gap_errors'].append(abs(gap-hand['rig_tip_gap_m'])*1000)
                        acc['proxy_skin_gap_errors'].append(abs(gap-hand['distal_skin']['surface_gap_m'])*1000)
                        pair_record['raw_estimated_tip_gap_m']=gap
                    pair_record['rig_marker_error_mm']=stats(errors)
                pair_records.append(pair_record)
            if correct_count==2 and len(frame_errors)==42 and max(frame_errors)<=5:
                acc['whole_frames_with_both_hands_under5mm'] += 1
            record['branches'][name] = dict(**association, scored_pairs=pair_records)
        trace.append(record)
    summaries={}
    for name,acc in branches.items():
        summary={key:value for key,value in acc.items() if not isinstance(value,list)}
        for key in ['errors','tip_errors','reprojection','anchor_errors','mono_errors','gap_errors','proxy_skin_gap_errors']:
            summary[key]=stats(acc[key])
        summary['absolute_axis_error_mm']=[stats(a) for a in acc['axis_errors']]
        summary['known_correct_pair_coverage']=acc['known_correct_pairs']/(2*len(trace))
        summary['whole_elapsed_time_fraction_both_hands_all_joints_under5mm']=acc['whole_frames_with_both_hands_under5mm']/len(trace)
        summaries[name]=summary
    all_rows=[row for view in rows for row in view if row.get('processed',True)]
    processed_pairs=[i for i in range(len(trace)) if all(rows[v][i].get('processed',True) for v in [0,1])]
    return dict(schema='vrsculpt2cam.detector-score/v1', input_hashes=dict(dataset=digest(dataset/'complete.json'),
                predictions=digest(predictions/'complete.json'),scorer=digest(Path(__file__)),
                association_scorer=digest(Path(__file__).resolve().parents[1]/'synthetic/summarize_pair_closure.py')),
                layout=manifest['layout'],frames=len(trace),mode=run['mode'],summaries=summaries,
                monocular_fixed_plane_prior_z_m=prior_z,
                detection_counts=input_detections, inference_ms=stats([r['inferenceMs'] for r in all_rows]),
                decode_draw_ms=stats([r['decodeDrawMs'] for r in all_rows]),
                processed_pair_count=len(processed_pairs),source_pair_count=len(trace),
                virtual_source_age_ms=stats([r['virtualSourceAgeMs'] for r in all_rows if 'virtualSourceAgeMs' in r]),
                sequential_two_view_work_ms=stats([sum(rows[v][i]['inferenceMs']+rows[v][i]['decodeDrawMs'] for v in [0,1])
                                                  for i in processed_pairs]), association_algorithm_ms=stats(algorithm_ms),
                source_duration_ms=len(trace)*1000/manifest['source_fps'],trace=trace,
                limits=['Rig-marker error includes unqualified detector-to-rig anatomical convention difference',
                        'Visible retained skin vertex is not a certified anatomical contact landmark',
                        'Reference palm matching is evaluation-only and overlap remains unknown',
                        'Image-only epipolar baselines have no temporal identity/visibility/contact qualification',
                        'Raw tip distance versus skin gap is a proxy diagnostic, not measured physical contact',
                        'All source intervals are retained; final interval uses declared nominal source period',
                        'Inference/work duration is offline VM processing, not live camera/result/render latency',
                        'No clay editor means false edits, missed editor releases and material behavior remain unmeasured'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset',type=Path)
    parser.add_argument('predictions',type=Path)
    parser.add_argument('output',type=Path)
    args=parser.parse_args()
    result=score(args.dataset,args.predictions)
    with args.output.open('x') as file:
        file.write(json.dumps(result,indent=2,allow_nan=False)+'\n')
    print(json.dumps({key:value for key,value in result.items() if key not in ['trace','limits']},indent=2))


if __name__=='__main__':
    main()
