"""Bounded/resumable full-skin versus capsule geometry controls.

Oracle bone approximation is separated from actual detector error. Detector
pairing uses evaluation-only known reference assignments, not a runtime tracker.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import random
import resource
import sys
import time

import fcl
import numpy as np
from hand_colliders import skin_geometry,query_probes,capsule_queries
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'synthetic'))
from skin_clearance import collision_object


MODELS=[dict(name=f'finger{round(r*1000)}-palm{round(p*1000) if p is not None else "none"}',finger=r,palm=p)
        for r in [.004,.006,.008,.010] for p in [None,.008,.012]]


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def save(path,value):path.write_bytes(encoded(value)+b'\n')
def metric(values):
    values=np.asarray(values,dtype=float)
    if not len(values):return dict(n=0,p50=None,p95=None,max=None,mean=None)
    return dict(n=len(values),p50=float(np.median(values)),p95=float(np.partition(values,math.ceil(.95*len(values))-1)[math.ceil(.95*len(values))-1]),max=float(values.max()),mean=float(values.mean()))


def run_case(case,frame,hand,score,directory):
    directory.mkdir()
    input_surface=case['dataset']/hand['surface']['file']
    if sha(input_surface)!=hand['surface']['sha256']:raise ValueError('Surface hash mismatch')
    with np.load(input_surface,allow_pickle=False) as data:vertices=data['vertices_m'];triangles=data['triangles']
    started=time.perf_counter();geometry=skin_geometry(vertices,triangles);build_ms=(time.perf_counter()-started)*1000
    centers,radii,groups,excluded=query_probes(geometry,hand)
    started=time.perf_counter();nearest=[geometry['skin_bvh'].find_nearest(Vector(c)) for c in centers]
    query_ms=(time.perf_counter()-started)*1000
    closest=np.asarray([list(p[0]) for p in nearest]);truth=np.asarray([p[3] for p in nearest])-radii
    near_cut=np.min(np.linalg.norm(closest[:,None,:]-vertices[geometry['boundary_ids']][None,:,:],axis=-1),axis=1)<.015
    group=np.asarray([int(g=='skin-normal-finger-palm') for g in groups],dtype=np.int8)
    started=time.perf_counter()
    oracle=np.column_stack([capsule_queries(centers,radii,hand['world_m'],m['finger'],m['palm']) for m in MODELS])
    capsule_ms=(time.perf_counter()-started)*1000
    predicted=next((h for h in score['trace'][frame['frame']]['branches']['oracle-evaluation-pairing']['scored_pairs'] if h['reference']==hand['id']),None)
    has_prediction=predicted is not None and all(p['valid'] for p in predicted['triangulated'])
    detected=(np.column_stack([capsule_queries(centers,radii,[p['point_m'] for p in predicted['triangulated']],m['finger'],m['palm']) for m in MODELS])
              if has_prediction else np.empty((0,len(MODELS))))
    # Independent FCL sphere/retained-triangle overlap controls, separated from
    # signed clearance: FCL's mesh penetration sentinel is not measured depth.
    rng=random.Random(313 if case['role']=='validation' else 11)
    selected=[]
    for pool in [np.flatnonzero(truth<-.0001).tolist(),np.flatnonzero(truth>.0001).tolist()]:
        selected+=rng.sample(pool,min(3,len(pool)))
    selected+=rng.sample(list(range(len(truth))),3)
    mesh_object=collision_object(vertices,triangles);fcl_checks=[]
    for i in selected:
        sphere=fcl.CollisionObject(fcl.Sphere(float(radii[i])),fcl.Transform(np.eye(3),centers[i]))
        result=fcl.CollisionResult();fcl.collide(mesh_object,sphere,fcl.CollisionRequest(),result)
        expected=bool(truth[i]<0);qualified=bool(abs(truth[i])>.00001)
        if qualified and bool(result.is_collision)!=expected:raise ValueError('BVH/FCL surface-overlap disagreement')
        fcl_checks.append(dict(probe=int(i),skin_gap_m=float(truth[i]),intersection=bool(result.is_collision),qualified=qualified))
    data_path=directory/'samples.npz'
    np.savez_compressed(data_path,centers_m=centers,sphere_radii_m=radii,truth_gap_m=truth,
                        closest_skin_m=closest,nearest_face=np.asarray([p[2] for p in nearest],dtype=np.int32),
                        near_wrist_cut=near_cut,skin_normal_probe=group,oracle_capsule_gaps_m=oracle,detector_capsule_gaps_m=detected)
    metadata=dict(role=case['role'],frame=frame['frame'],source_us=frame['source_us'],hand=hand['id'],
                  closure=hand['closure'],source_surface_sha256=hand['surface']['sha256'],queries=len(centers),
                  oracle_mesh_vertices=len(vertices),oracle_mesh_triangles=len(triangles),auxiliary_cap=geometry['cap'],
                  excluded=excluded,detector_available=has_prediction,
                  detector_association='Reference-margin evaluation pairing only; not production identity',
                  fcl_checks=fcl_checks,build_bvh_ms=build_ms,skin_queries_ms=query_ms,
                  twelve_vectorized_capsule_models_ms=capsule_ms)
    save(directory/'metadata.json',metadata)
    save(directory/'complete.json',dict(input_sha256=case['input_sha256'],data_sha256=sha(data_path),metadata_sha256=sha(directory/'metadata.json')))


def aggregate(output,cases,config):
    all_data=[]
    for case,path in cases:
        receipt=json.loads((path/'complete.json').read_text())
        if (receipt['input_sha256']!=case['input_sha256'] or receipt['data_sha256']!=sha(path/'samples.npz') or
                receipt['metadata_sha256']!=sha(path/'metadata.json')):raise ValueError('Completed collider checkpoint changed')
        meta=json.loads((path/'metadata.json').read_text())
        with np.load(path/'samples.npz',allow_pickle=False) as data:all_data.append((meta,{k:data[k].copy() for k in data.files}))
    rows=[]
    for role in ['development','validation']:
        for source,field in [('oracle','oracle_capsule_gaps_m'),('detector-evaluation-correspondence','detector_capsule_gaps_m')]:
            for stratum in ['all','away-from-cut','skin-normal-near-contact']:
                values=[];truths=[];denominator=0
                for meta,data in all_data:
                    if meta['role']!=role:continue
                    mask=np.ones(len(data['truth_gap_m']),dtype=bool)
                    if stratum!='all':mask &= ~data['near_wrist_cut']
                    if stratum=='skin-normal-near-contact':mask &= (data['skin_normal_probe']>0)&(np.abs(data['truth_gap_m'])<=.01)
                    denominator+=int(mask.sum())
                    if len(data[field]):values.append(data[field][mask]);truths.append(data['truth_gap_m'][mask])
                if not values:continue
                values=np.concatenate(values);truth=np.concatenate(truths)
                for mi,model in enumerate(MODELS):
                    estimated=values[:,mi];error=estimated-truth;clear=truth>.002;inside=truth<-.002
                    false_clear=int(np.sum((estimated<=0)&clear));missed=int(np.sum((estimated>0)&inside))
                    rows.append(dict(role=role,source=source,stratum=stratum,model=model['name'],
                        scored_queries=len(estimated),total_reference_queries=denominator,coverage=len(estimated)/denominator,
                        absolute_gap_error_mm=metric(np.abs(error)*1000),signed_gap_bias_mm=metric(error*1000),
                        clear_reference_queries=int(clear.sum()),overlap_reference_queries=int(inside.sum()),
                        false_overlap_on_clear_queries=false_clear,missed_overlap_queries=missed,
                        false_overlap_fraction=false_clear/int(clear.sum()) if clear.any() else None,
                        missed_overlap_fraction=missed/int(inside.sum()) if inside.any() else None))
    choices=[r for r in rows if r['role']=='development' and r['source']=='oracle' and r['stratum']=='skin-normal-near-contact']
    selected=min(choices,key=lambda r:r['absolute_gap_error_mm']['mean'])['model']
    result=dict(schema='vrsculpt2cam.full-skin-capsules/v1',manifest_sha256=sha(output/'manifest.json'),
        models=MODELS,case_count=len(all_data),rows=rows,development_selected_model=selected,
        selection='Minimum oracle mean absolute gap error on development skin-normal near-contact probes away from wrist cut; not a device/user default',
        fcl_checks=sum(len(meta['fcl_checks']) for meta,_ in all_data),
        unknown_detector_hand_cases=sum(not meta['detector_available'] for meta,_ in all_data),
        auxiliary_cap_purpose='Exterior classification only; all clearance truth uses original retained skin',
        limits=['MHR research anatomy/marker convention, not physical human skin or force',
                'Oracle capsules isolate representation error; detector correspondence is evaluation-only',
                'Probe distribution and synthetic one-rig shape do not establish arbitrary hand contact accuracy',
                'Cut-adjacent and all raw failures retained; exterior parity does not certify whole-hand self-collision',
                'Batch query/build timings are not receiving application collision performance'])
    save(output/'report.json',result)
    return result,all_data


def sweeps(output,all_data,selected_model,source_cases):
    model=next(m for m in MODELS if m['name']==selected_model);records=[]
    for case in source_cases:
        if case['frame']['frame'] not in [0,15]:continue
        hand=case['hand'];path=case['dataset']/hand['surface']['file']
        with np.load(path,allow_pickle=False) as data:geometry=skin_geometry(data['vertices_m'],data['triangles'])
        vertex=hand['anchors']['r_index_null']['vertex'];radius=.01
        center=geometry['vertices'][vertex]+geometry['vertex_normals'][vertex]*(radius-.001)
        span=geometry['vertices'].max(axis=0)-geometry['vertices'].min(axis=0)
        for axis in range(3):
            direction=np.eye(3)[axis];length=float(span[axis]+2*radius+.04)
            samples=np.linspace(-.5,.5,513);centers=center[None,:]-samples[:,None]*direction[None,:]*length
            gaps=np.asarray([geometry['skin_bvh'].find_nearest(Vector(c))[3]-radius for c in centers])
            approximate=capsule_queries(centers,np.full(len(centers),radius),hand['world_m'],model['finger'],model['palm'])
            bound=length/(2*(len(samples)-1))
            records.append(dict(role=case['role'],frame=case['frame']['frame'],hand=hand['id'],axis=axis,
                rigid_translation_length_m=length,duration_s=.2,samples=len(samples),
                reference_endpoint_gaps_m=[float(gaps[0]),float(gaps[-1])],reference_sampled_min_gap_m=float(gaps.min()),
                reference_true_min_gap_bounds_m=[float(gaps.min()-bound),float(gaps.min())],
                endpoint_only_misses_skin_contact=bool(min(gaps[0],gaps[-1])>0 and gaps.min()<0),
                capsule_sampled_min_gap_m=float(approximate.min()),capsule_sweep_detects_overlap=bool(approximate.min()<0),
                reference_time_samples_gap_s=.2/(len(samples)-1),
                definition='Rigid fixed skin translated continuously; sampled nearest-distance Lipschitz bound, not arbitrary deforming-hand CCD'))
    save(output/'sweeps.json',dict(selected_model=selected_model,records=records,
        limits='Deliberately constructed crossing paths; no claim about natural incidence, exact grazing time or physical speed acceptance'))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('development',type=Path);parser.add_argument('development_score',type=Path)
    parser.add_argument('validation',type=Path);parser.add_argument('validation_score',type=Path)
    parser.add_argument('output',type=Path);parser.add_argument('--resume',action='store_true');args=parser.parse_args()
    config=dict(schema='vrsculpt2cam.collider-manifest/v1',code_sha256=sha(Path(__file__)),
                collider_code_sha256=sha(Path(__file__).with_name('hand_colliders.py')),numpy=np.__version__,models=MODELS,
                probe_definition='Exterior bbox faces plus fingertip/palm skin normals; three sphere sizes,seven offsets; explicit cut/exterior flags',
                units='metres; signed gap<0 means sphere overlaps retained skin',datasets={})
    source_cases=[];scores={}
    for role,dataset,score_path in [('development',args.development,args.development_score),('validation',args.validation,args.validation_score)]:
        complete=json.loads((dataset/'complete.json').read_text());score=json.loads(score_path.read_text());scores[role]=score
        if score['input_hashes']['dataset']!=sha(dataset/'complete.json'):raise ValueError('Reference/score mismatch')
        config['datasets'][role]=dict(complete_sha256=sha(dataset/'complete.json'),score_sha256=sha(score_path))
        for item in complete['frames']:
            if sha(dataset/item['labels'])!=item['sha256']:raise ValueError('Reference labels changed')
            frame=json.loads((dataset/item['labels']).read_text())
            for hand in frame['hands']:source_cases.append(dict(role=role,dataset=dataset,frame=frame,hand=hand,label_sha256=item['sha256']))
    if args.output.exists():
        if not args.resume or (args.output/'manifest.json').read_bytes()!=encoded(config)+b'\n':raise ValueError('Fresh output or exact compatible resume required')
    else:args.output.mkdir(mode=0o700);save(args.output/'manifest.json',config)
    started=time.perf_counter();cases=[]
    for case in source_cases:
        frame=case['frame'];hand=case['hand'];name=f"{case['role']}-{frame['frame']:03d}-{hand['id']}";directory=args.output/name
        case['input_sha256']=hashlib.sha256(encoded(dict(config=config,labels=case['label_sha256'],surface=hand['surface']['sha256'],hand=hand['id']))).hexdigest()
        if directory.exists():
            if not (directory/'complete.json').exists():raise ValueError('Unreconciled partial collider case:'+name)
        else:run_case(case,frame,hand,scores[case['role']],directory)
        cases.append((case,directory))
        if sum(p.stat().st_size for p in args.output.rglob('*') if p.is_file())>64*1024**2:raise ValueError('64MiB collider bound')
        print(json.dumps(dict(case=name,completed=len(cases),total=len(source_cases))),flush=True)
    result,data=aggregate(args.output,cases,config);sweeps(args.output,data,result['development_selected_model'],source_cases)
    save(args.output/'complete.json',dict(report_sha256=sha(args.output/'report.json'),sweeps_sha256=sha(args.output/'sweeps.json'),
         cases=len(cases),wall_seconds=time.perf_counter()-started,process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))


if __name__=='__main__':main()
