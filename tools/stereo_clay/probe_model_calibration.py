"""Reconstruct retained real-model pixels under declared incorrect calibrations.

No model rerun and no calibration fit: evaluation-only reference association is
held fixed. Oracle pixels independently separate calibration from model bias.
"""
import argparse
from dataclasses import replace
import hashlib
import json
import math
from pathlib import Path
import resource
import time
from stereo import Camera,rotated,triangulate
from score_stereo import pixels,stats


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def cases():
    yield 'nominal',{}
    for yaw in [-.5,-.1,.1,.5]:yield f'yaw{yaw}',dict(yaw_degrees=yaw)
    for dx in [-.01,-.002,.002,.01]:yield f'originX{dx}',dict(translation_m=(dx,0,0))
    for focal in [-.02,-.005,.005,.02]:yield f'focal{focal}',dict(focal_relative_error=focal)
    for cx in [-2,2]:yield f'principalX{cx}px',dict(cx_delta_px=cx)
    for k1 in [-.03,.03]:yield f'radialK1{k1}',dict(k1=k1)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for n in ['dataset','predictions','score','output']:parser.add_argument(n,type=Path)
    a=parser.parse_args();a.output.mkdir(mode=0o700);started=time.perf_counter()
    m=json.loads((a.dataset/'manifest.json').read_text());c=json.loads((a.dataset/'complete.json').read_text())
    pc=json.loads((a.predictions/'complete.json').read_text());run=json.loads((a.predictions/'run.json').read_text())
    scored=json.loads(a.score.read_text())
    if not c['terminal'] or not pc['terminal']:raise ValueError('Incomplete input')
    if c['manifest_sha256']!=digest(a.dataset/'manifest.json') or pc['run_sha256']!=digest(a.predictions/'run.json') or run['dataset_manifest_sha256']!=c['manifest_sha256']:
        raise ValueError('Changed input manifest')
    if scored['input_hashes']['dataset']!=digest(a.dataset/'complete.json') or scored['input_hashes']['predictions']!=digest(a.predictions/'complete.json'):
        raise ValueError('Changed score lineage')
    raw=[]
    for v in [0,1]:
        f=a.predictions/f'view-{v}.json'
        if digest(f)!=pc['views'][v]['sha256']:raise ValueError('Changed model output')
        raw.append(json.loads(f.read_text())['rows'])
    frames=[]
    for item in c['frames']:
        p=a.dataset/item['labels']
        if digest(p)!=item['sha256']:raise ValueError('Changed geometry')
        frames.append(json.loads(p.read_text()))
    if len(frames)>61 or any(len(r)!=len(frames) for r in raw):raise ValueError('Finite input bound/inventory mismatch')
    cameras=[Camera(**{k:v for k,v in x.items() if k in Camera.__dataclass_fields__}) for x in m['cameras']]
    manifest=dict(schema='vrsculpt2cam.model-calibration-probe/v1',code_sha256=digest(Path(__file__)),
        dependencies={n:digest(Path(__file__).with_name(n)) for n in ['stereo.py','score_stereo.py']},
        dataset_complete_sha256=digest(a.dataset/'complete.json'),prediction_complete_sha256=digest(a.predictions/'complete.json'),
        score_sha256=digest(a.score),cases=list(cases()),truth_cameras=[x.matrix_record() for x in cameras],
        changes='Only reconstruction camera1 changes. Pixels, detector histories and evaluation reference pairings are fixed.',
        physical_calibration=False,sensors_opened=False)
    (a.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    reports=[];nominal={}
    for name,change0 in cases():
        change=dict(change0);cx=change.pop('cx_delta_px',0)
        second=rotated(cameras[1],**change);second=replace(second,cx=second.cx+cx)
        camera_pair=[cameras[0],second];errors={k:[] for k in ['oracle','model','modelTips','reprojection','modelShiftFromNominal']}
        valid_model=valid_oracle=known_pair=unknown_pair=0;rows=[]
        for i,f in enumerate(frames):
            pred=[pixels(raw[v][i],*m['image_size']) for v in [0,1]]
            assignments=scored['trace'][i]['evaluation_reference_assignment']
            for h in f['hands']:
                per_view=[f['views'][v]['hands'] for v in [0,1]]
                oracle=[next(x['image_px'] for x in per_view[v] if x['id']==h['id']) for v in [0,1]]
                indices=[[int(k) for k,value in assignments[v].items() if value==h['id']] for v in [0,1]]
                known=all(len(x)==1 for x in indices)
                known_pair+=known;unknown_pair+=not known
                for j,truth in enumerate(h['world_m']):
                    o=triangulate(camera_pair[0],oracle[0][j],camera_pair[1],oracle[1][j])
                    r=dict(frame=f['frame'],reference=h['id'],joint=j,truth_m=truth,oracle=o,model=None)
                    if o['valid']:
                        r['oracle_error_mm']=math.dist(o['point_m'],truth)*1000;errors['oracle'].append(r['oracle_error_mm']);valid_oracle+=1
                    if known:
                        point=triangulate(camera_pair[0],pred[0][indices[0][0]][j],camera_pair[1],pred[1][indices[1][0]][j]);r['model']=point
                        if point['valid']:
                            valid_model+=1;r['model_error_mm']=math.dist(point['point_m'],truth)*1000
                            errors['model'].append(r['model_error_mm']);errors['reprojection'].append(point['reprojection_px'])
                            if j in [4,8]:errors['modelTips'].append(r['model_error_mm'])
                            key=(i,h['id'],j)
                            if name=='nominal':nominal[key]=point['point_m']
                            if key in nominal:
                                r['model_shift_from_nominal_mm']=math.dist(point['point_m'],nominal[key])*1000
                                errors['modelShiftFromNominal'].append(r['model_shift_from_nominal_mm'])
                    rows.append(r)
        file=a.output/(name+'.json');file.write_text(json.dumps(dict(rows=rows),separators=(',',':'))+'\n')
        if file.stat().st_size>16*1024**2:raise ValueError('Per-case16MiB bound')
        report=dict(name=name,change=change0,reconstruction_camera1=second.matrix_record(),
            oracle_error_mm=stats(errors['oracle']),model_error_mm=stats(errors['model']),
            model_thumb_index_error_mm=stats(errors['modelTips']),model_reprojection_px=stats(errors['reprojection']),
            model_shift_from_nominal_mm=stats(errors['modelShiftFromNominal']),
            valid_oracle=valid_oracle,valid_model=valid_model,reference_pair_known=known_pair,reference_pair_unknown=unknown_pair,
            total_marker_intervals=len(frames)*42,raw_file=file.name,raw_sha256=digest(file))
        reports.append(report)
    if reports[0]['oracle_error_mm']['max']>.001:raise ValueError('Ideal renderer/calibration control exceeds1micrometre')
    if reports[1]['oracle_error_mm']['p95']<1:raise ValueError('Perturbation did not reach reconstruction')
    result=dict(terminal=True,manifest_sha256=digest(a.output/'manifest.json'),reports=reports,
        wall_seconds=time.perf_counter()-started,process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        limits=['Real model outputs on synthetic scenes; no physical camera calibration measured',
            'Reference pairing is evaluation only, fixed across changes; unknown owners remain excluded',
            'Bias cancellation can lower absolute aggregate error; shift from nominal records calibration contribution',
            'Oracle markers are rig joints, not physical skin contacts; camera0 remains the chosen world anchor'])
    (a.output/'complete.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps([{k:r[k] for k in ['name','oracle_error_mm','model_error_mm','model_shift_from_nominal_mm']} for r in reports]))


if __name__=='__main__':main()
