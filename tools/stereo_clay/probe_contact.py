"""Probe image-only point gates/owners and contact semantics on retained outputs.

An invisible analytical sphere is a declared interaction control; it was not in
the rendered images and supplies no occlusion. Fixed rest-skin anchor overlap is
evaluation-only. This is not a full hand-surface collider or an actual clay edit.
"""
import argparse
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path
import time

from stereo import Camera,triangulate
from score_stereo import pixels,stats
from perception_candidate import Policy,Tracker
from contact_candidate import ContactMachine,capsule_sphere,swept_sphere

TIPS=[4,8,12,16,20]
POLICIES={
    'unbounded-geometric-points':Policy(residual_640px=1e6,noise_radius_mm=1e6),
    'point-2px-radius10mm':Policy(residual_640px=2,noise_radius_mm=10),
    'point-1px-radius5mm':Policy(residual_640px=1,noise_radius_mm=5),
    'point-4px-radius20mm':Policy(residual_640px=4,noise_radius_mm=20),
}


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def probe(dataset,predictions,score_path,output):
    if output.exists():raise ValueError('Use a fresh output; retain failed probes')
    output.mkdir(mode=0o700)
    manifest=json.loads((dataset/'manifest.json').read_text())
    reference=json.loads((dataset/'complete.json').read_text())
    scored=json.loads(score_path.read_text())
    if (scored['input_hashes']['dataset']!=digest(dataset/'complete.json') or
            scored['input_hashes']['predictions']!=digest(predictions/'complete.json')):
        raise ValueError('Scored input lineage mismatch')
    prediction_receipt=json.loads((predictions/'complete.json').read_text())
    rows=[]
    for view in [0,1]:
        path=predictions/f'view-{view}.json'
        if digest(path)!=prediction_receipt['views'][view]['sha256']:raise ValueError('Prediction changed')
        rows.append(json.loads(path.read_text())['rows'])
    cameras=[Camera(**{k:v for k,v in c.items() if k in Camera.__dataclass_fields__}) for c in manifest['cameras']]
    center=triangulate(cameras[0],(cameras[0].cx,cameras[0].cy),cameras[1],(cameras[1].cx,cameras[1].cy))['point_m']
    width,height=manifest['image_size']
    labels=[]
    for item in reference['frames']:
        if digest(dataset/item['labels'])!=item['sha256']:raise ValueError('Reference changed')
        labels.append(json.loads((dataset/item['labels']).read_text()))
    config=dict(schema='vrsculpt2cam.contact-probe/v1',dataset_sha256=digest(dataset/'complete.json'),
                predictions_sha256=digest(predictions/'complete.json'),score_sha256=digest(score_path),
                source_sha256={name:digest(Path(__file__).with_name(name)) for name in
                               ['probe_contact.py','perception_candidate.py','contact_candidate.py','stereo.py']},
                policies={name:asdict(p) for name,p in POLICIES.items()},
                object=dict(center_m=center,radius_m=.08,estimated_fingertip_sphere_radius_m=.006,
                            visibility='Invisible mathematical control, not rendered clay'),
                clock='Ideal zero-delay source replay; measured scheduling and physical latency not included',
                split=manifest['split'],mode=scored['mode'])
    (output/'manifest.json').write_text(json.dumps(config,indent=2)+'\n')
    summaries=[]
    for name,policy in POLICIES.items():
        tracker=Tracker(policy);contacts=ContactMachine()
        errors=[];tip_errors=[];point_reasons={};algorithm_ms=[];trace=[];track_owners={};owner_changes=[]
        correct_pairs=unknown_pairs=wrong_pairs=accepted_points=bad_points=0
        onsets=false_onsets=unknown_onsets=active_samples=false_active=unknown_active=missed_releases=0
        true_overlap_intervals=useful_active=0;sweep_through_hits=0;previous_positions={};last_truth={}
        cancel_reasons={};contact_refs={};reference_starts={};reference_cancels=set()
        interrupted_restarts=0
        for index,frame in enumerate(labels):
            reference_hands={h['id']:h for h in frame['hands']}
            frame_truth={}
            for hand in frame['hands']:
                for joint in TIPS:
                    bone=manifest['landmark_names'][joint]
                    gap=math.dist(hand['anchors'][bone]['world_m'],center)-.08
                    frame_truth[(hand['id'],joint)]=gap
                    true_overlap_intervals+=gap<-.005
            before=time.perf_counter()
            estimated=tracker.observe(cameras,[pixels(rows[v][index],width,height) for v in [0,1]],
                                      frame['exposure_us'],frame['source_us'])
            algorithm_ms.append((time.perf_counter()-before)*1000)
            evaluation=scored['trace'][index]['evaluation_reference_assignment']
            samples=[];sample_truth={};sample_reference={};known_active_at_frame=set()
            for track in estimated['tracks']:
                a,b=track['detection_indices']
                first=evaluation[0].get(str(a));second=evaluation[1].get(str(b))
                identity='unknown' if first is None or second is None else 'correct' if first==second else 'wrong'
                if identity=='correct':correct_pairs+=1
                elif identity=='unknown':unknown_pairs+=1
                else:wrong_pairs+=1
                if identity=='correct':
                    if track['id'] in track_owners and track_owners[track['id']]!=first:
                        owner_changes.append(dict(frame=index,track=track['id'],before=track_owners[track['id']],after=first))
                    track_owners[track['id']]=first
                track['evaluation_identity']=identity;track['evaluation_reference']=first if identity=='correct' else None
                for joint,point in enumerate(track['points']):
                    if point['reason']:
                        point_reasons[point['reason']]=point_reasons.get(point['reason'],0)+1
                    if point['position_m'] is not None:
                        accepted_points+=1
                        if identity=='correct':
                            error=math.dist(point['position_m'],reference_hands[first]['world_m'][joint])*1000
                            errors.append(error);bad_points+=error>20
                            if joint in TIPS:tip_errors.append(error)
                    if joint not in TIPS:continue
                    key=f"{track['id']}:{joint}"
                    position=point['position_m']
                    gap=capsule_sphere(position,position,.006,center,.08)['gap_m'] if position is not None else None
                    samples.append(dict(id=key,quality=position is not None,gap_m=gap,position_m=position))
                    if identity=='correct':
                        sample_truth[key]=frame_truth[(first,joint)];sample_reference[key]=(first,joint)
                    if position is not None:
                        if key in previous_positions:
                            previous_frame,previous_position=previous_positions[key]
                            if previous_frame==index-1:
                                swept=swept_sphere(previous_position,position,.006,center,.08)
                                start_gap=capsule_sphere(previous_position,previous_position,.006,center,.08)['gap_m']
                                sweep_through_hits+=swept['hit'] and start_gap>0 and gap>0
                        previous_positions[key]=(index,position)
            events=contacts.observe(frame['source_us'],frame['source_us'],samples)
            for event in events:
                if event['phase']=='start':
                    onsets+=1;key=event['contact'];truth=sample_truth.get(key)
                    if truth is None:unknown_onsets+=1
                    else:
                        false_onsets+=truth>.005
                        ref=sample_reference[key];contact_refs[key]=ref
                        if ref in reference_cancels:interrupted_restarts+=1
                        reference_starts[ref]=index
                if event['phase']=='cancel':
                    reason=event['reason'];cancel_reasons[reason]=cancel_reasons.get(reason,0)+1
                    for key in event['contacts']:
                        if key in contact_refs:reference_cancels.add(contact_refs[key])
            for key in contacts.active:
                active_samples+=1;truth=sample_truth.get(key)
                if truth is None:unknown_active+=1
                else:
                    false_active+=truth>.005
                    if truth<-.005:
                        known_active_at_frame.add(sample_reference[key])
                    if key in last_truth and last_truth[key]<-.005 and truth>.005:missed_releases+=1
            useful_active+=len(known_active_at_frame)
            last_truth=sample_truth
            trace.append(dict(frame=index,source_us=frame['source_us'],observation=estimated,
                              samples=samples,events=events,active_contacts=sorted(contacts.active)))
        terminal=contacts.tick(labels[-1]['source_us']+policy.stale_us)
        if contacts.active or contacts.transaction is not None:raise ValueError('Terminal watchdog did not cancel')
        summary=dict(policy=name,frames=len(labels),known_correct_pairs=correct_pairs,unknown_pairs=unknown_pairs,
                     wrong_pairs=wrong_pairs,observed_owner_changes=owner_changes,
                     known_correct_pair_coverage=correct_pairs/(2*len(labels)),
                     accepted_points=accepted_points,accepted_scorable_rig_error_mm=stats(errors),tip_error_mm=stats(tip_errors),
                     accepted_scorable_points_over20mm=bad_points,point_rejections=point_reasons,
                     whole_time_fraction_scorable_points_under5mm=sum(e<=5 for e in errors)/(42*len(labels)),
                     algorithm_ms=stats(algorithm_ms),proxy_contact_onsets=onsets,proxy_false_onsets_clear5mm=false_onsets,
                     proxy_reference_unknown_onsets=unknown_onsets,proxy_active_intervals=active_samples,
                     proxy_false_active_clear5mm=false_active,proxy_unknown_active_intervals=unknown_active,
                     proxy_missed_release_crossings=missed_releases,proxy_true_overlap_intervals=true_overlap_intervals,
                     proxy_useful_contact_fraction=useful_active/true_overlap_intervals if true_overlap_intervals else None,
                     contact_cancellation_reasons=cancel_reasons,interrupted_restarts=interrupted_restarts,
                     swept_sphere_hits_with_both_endpoints_clear=sweep_through_hits,terminal_events=terminal,
                     editor_edits=None,rollback_bytes_verified=False,
                     limits=['Geometric noise radius excludes calibration/model bias and is not confidence',
                             'Known-correct identity is evaluation only; unknown associations remain unscored',
                             'Contact truth is one fixed skin vertex per fingertip versus invisible spherical envelope',
                             'Estimated6mm finger spheres are a proxy; not full hand skin/capsule reconstruction',
                             'Source intervals include missing frames; physical latency and live scheduling excluded',
                             'No editor mutation or pressure/force measurement'])
        path=output/(name+'.json');path.write_text(json.dumps(dict(summary=summary,trace=trace),indent=2)+'\n')
        summaries.append(dict(**summary,result_sha256=digest(path)))
        if sum(p.stat().st_size for p in output.iterdir())>64*1024**2:raise ValueError('64MiB probe output cap')
    result=dict(schema='vrsculpt2cam.contact-probe-summary/v1',manifest_sha256=digest(output/'manifest.json'),summaries=summaries)
    (output/'complete.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps([{k:s[k] for k in ['policy','known_correct_pair_coverage','unknown_pairs','accepted_scorable_rig_error_mm',
          'accepted_scorable_points_over20mm','proxy_contact_onsets','proxy_false_onsets_clear5mm','proxy_useful_contact_fraction']} for s in summaries]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['dataset','predictions','score','output']:parser.add_argument(name,type=Path)
    args=parser.parse_args();probe(args.dataset,args.predictions,args.score,args.output)


if __name__=='__main__':main()
