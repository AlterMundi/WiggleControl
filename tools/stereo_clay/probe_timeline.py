"""Replay measured paired service, independent watchdog ticks and elapsed coverage.

The source is a declared finite synthetic timeline, not physical camera capture.
Latest exposed ground truth is held between retained exposure instants; no new
anatomy or exact continuous rig trajectory is invented by interpolation.
"""
import argparse
from bisect import bisect_right
from dataclasses import asdict
import hashlib
import json
import math
from pathlib import Path

from stereo import Camera,triangulate
from score_stereo import pixels,stats
from perception_candidate import Tracker,Policy
from contact_candidate import ContactMachine,ContactPolicy,capsule_sphere

TIPS=[4,8,12,16,20]


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def weighted_stats(samples):
    if not samples:return dict(intervals=0,weight_us=0,p50=None,p95=None,max=None)
    ordered=sorted(samples);total=sum(w for _,w in ordered)
    def quantile(fraction):
        accumulated=0
        for value,weight in ordered:
            accumulated+=weight
            if accumulated>=fraction*total:return value
    return dict(intervals=len(samples),weight_us=total,p50=quantile(.5),p95=quantile(.95),max=ordered[-1][0])


def probe(dataset,predictions,scored_path,output):
    output.mkdir(mode=0o700)
    manifest=json.loads((dataset/'manifest.json').read_text());render=json.loads((dataset/'complete.json').read_text())
    run=json.loads((predictions/'run.json').read_text());timeline=json.loads((predictions/'timeline.json').read_text())
    complete=json.loads((predictions/'complete.json').read_text());scored=json.loads(scored_path.read_text())
    if complete['run_sha256']!=digest(predictions/'run.json') or run['pairedTimelineSha256']!=digest(predictions/'timeline.json'):
        raise ValueError('Measured pipeline hashes changed')
    if scored['input_hashes']['predictions']!=digest(predictions/'complete.json') or scored['input_hashes']['dataset']!=digest(dataset/'complete.json'):
        raise ValueError('Score lineage changed')
    rows=[]
    for view in [0,1]:
        path=predictions/f'view-{view}.json'
        if digest(path)!=complete['views'][view]['sha256']:raise ValueError('Raw view changed')
        rows.append(json.loads(path.read_text())['rows'])
    labels=[]
    for f in render['frames']:
        if digest(dataset/f['labels'])!=f['sha256']:raise ValueError('Reference changed')
        labels.append(json.loads((dataset/f['labels']).read_text()))
    cameras=[Camera(**{k:v for k,v in c.items() if k in Camera.__dataclass_fields__}) for c in manifest['cameras']]
    center=triangulate(cameras[0],(cameras[0].cx,cameras[0].cy),cameras[1],(cameras[1].cx,cameras[1].cy))['point_m']
    origin=timeline['sourceOriginUs'];end=origin+round(timeline['sourceEndVirtualMs']*1000)
    source_times=[f['source_us'] for f in labels]
    config=dict(schema='vrsculpt2cam.timeline-probe/v1',code_sha256=digest(Path(__file__)),
        dependencies={n:digest(Path(__file__).with_name(n)) for n in ['perception_candidate.py','contact_candidate.py','stereo.py']},
        measured_timeline_sha256=digest(predictions/'timeline.json'),score_sha256=digest(scored_path),
        schedule=run['schedule'],watchdog_tick_us=8000,object_center_m=center,object_radius_m=.08,
        policies=[dict(age_ms=age,point_gate=True) for age in [100,150,250]]+[dict(age_ms=150,point_gate=False)],
        clock='Source origin plus actual measured paired completion elapsed time; synthetic source, no physical capture',
        truth='Most recent retained exposed rig/skin-anchor frame at each result/interval, not continuous human truth')
    (output/'manifest.json').write_text(json.dumps(config,indent=2)+'\n')
    summaries=[]
    for case in config['policies']:
        age_us=case['age_ms']*1000
        policy=Policy(stale_us=age_us,residual_640px=2 if case['point_gate'] else 1e6,
                      noise_radius_mm=10 if case['point_gate'] else 1e6)
        contact_policy=ContactPolicy(stale_us=age_us)
        tracker=Tracker(policy);contacts=ContactMachine(contact_policy)
        events=[(origin,0,'boundary',None),(end,3,'stop',None)]
        events += [(t,0,'boundary',None) for t in source_times]
        events += [(t,1,'tick',None) for t in range(origin,end+8000,8000) if t<=end]
        for result in timeline['trace']:
            at=origin+round(result['serviceEndElapsedMs']*1000)
            events.append((at,2,'result',result))
            deadline=min(result['exposureUs'])+age_us
            if origin<deadline<end:events.append((deadline,0,'boundary',None))
        events.sort(key=lambda x:(x[0],x[1]))
        held=[];held_contact_reference={};trace=[];weighted_errors=[]
        useful={str(b):0 for b in [2,5,10,20]};coverage_us=0;pair_both_us=0
        true_contact_us=useful_contact_us=false_contact_us=unknown_contact_us=old_contact_us=0
        onsets=false_onsets=unknown_onsets=ignored_after_stop=0;cancellation_reasons={}
        previous=origin;stopped=False;rejected_reasons={};admitted=0
        for at,_,kind,result in events:
            left=max(origin,previous);right=min(end,at)
            if right>left:
                duration=right-left;reference_index=bisect_right(source_times,left)-1
                current={h['id']:h for h in labels[reference_index]['hands']}
                truth_gaps={}
                for hand in current.values():
                    for joint in TIPS:
                        bone=manifest['landmark_names'][joint]
                        truth_gaps[(hand['id'],joint)]=math.dist(hand['anchors'][bone]['world_m'],center)-.08
                true_contact_us+=sum(g<-.005 for g in truth_gaps.values())*duration
                all_hand_ok=set();point_count=0
                for hand in held:
                    reference=hand['evaluation_reference']
                    if reference is None or left-hand['source_us']>=age_us:continue
                    good=0
                    for joint,point in enumerate(hand['points']):
                        if point['position_m'] is None:continue
                        error=math.dist(point['position_m'],current[reference]['world_m'][joint])*1000
                        weighted_errors.append((error,duration));coverage_us+=duration;point_count+=1
                        for band in useful:useful[band]+=duration*(error<=int(band))
                        good+=error<=10
                    if good==21:all_hand_ok.add(reference)
                if len(all_hand_ok)==2:pair_both_us+=duration
                contact_refs=set()
                for key in contacts.active:
                    if contacts.last_source is not None and left-contacts.last_source>=age_us:old_contact_us+=duration
                    reference=held_contact_reference.get(key)
                    if reference is None:unknown_contact_us+=duration
                    else:
                        gap=truth_gaps[reference]
                        false_contact_us+=duration*(gap>.005)
                        if gap<-.005:contact_refs.add(reference)
                useful_contact_us+=len(contact_refs)*duration
            previous=at
            emitted=[];observation=None
            if kind=='tick' and not stopped:
                emitted=contacts.tick(at)
                if tracker.last_source is not None and at-tracker.last_source>=age_us:tracker.tracks={}
            elif kind=='stop':
                emitted=contacts.cancel('producer-ended');stopped=True;held=[]
            elif kind=='result':
                if stopped or at>=end:ignored_after_stop+=1
                else:
                    index=result['frame'];frame=labels[index]
                    observation=tracker.observe(cameras,[pixels(rows[v][index],*manifest['image_size']) for v in [0,1]],frame['exposure_us'],at)
                    if observation['unknown_reason']:
                        r=observation['unknown_reason'];rejected_reasons[r]=rejected_reasons.get(r,0)+1
                    else:admitted+=1
                    evaluation=scored['trace'][index]['evaluation_reference_assignment'];samples=[];known={}
                    for hand in observation['tracks']:
                        a,b=hand['detection_indices'];first=evaluation[0].get(str(a));second=evaluation[1].get(str(b))
                        hand['evaluation_reference']=first if first is not None and first==second else None
                        for joint in TIPS:
                            point=hand['points'][joint]['position_m'];key=f"{hand['id']}:{joint}"
                            samples.append(dict(id=key,position_m=point,quality=point is not None,
                                gap_m=capsule_sphere(point,point,.006,center,.08)['gap_m'] if point is not None else None))
                            known[key]=(first,joint) if hand['evaluation_reference'] is not None else None
                    held=observation['tracks'];held_contact_reference=known
                    emitted=contacts.observe(at,min(frame['exposure_us']),samples)
                    current={h['id']:h for h in labels[bisect_right(source_times,at)-1]['hands']}
                    for event in emitted:
                        if event['phase']=='start':
                            onsets+=1;ref=known.get(event['contact'])
                            if ref is None:unknown_onsets+=1
                            else:
                                bone=manifest['landmark_names'][ref[1]]
                                false_onsets+=math.dist(current[ref[0]]['anchors'][bone]['world_m'],center)-.08>.005
            for event in emitted:
                if event['phase']=='cancel':
                    r=event['reason'];cancellation_reasons[r]=cancellation_reasons.get(r,0)+1
            if kind in ['result','stop'] or emitted:
                trace.append(dict(now_us=at,source_us=contacts.watermark or origin,kind=kind,
                                  frame=result['frame'] if result else None,observation=observation,
                                  events=emitted,active_contacts=sorted(contacts.active),ignored=kind=='result' and (stopped or at>=end)))
        if contacts.active or contacts.transaction is not None:raise ValueError('Producer stop failed to cancel')
        duration=end-origin;name=f"age{case['age_ms']}-{'point-gate' if case['point_gate'] else 'unbounded-points'}"
        summary=dict(name=name,admitted_result_frames=admitted,rejected_result_reasons=rejected_reasons,
            ignored_after_source_stop=ignored_after_stop,time_weighted_rig_error_latest_exposure_mm=weighted_stats(weighted_errors),
            elapsed_marker_coverage_fraction=coverage_us/(duration*42),
            elapsed_marker_useful_fraction={b:t/(duration*42) for b,t in useful.items()},
            elapsed_both_hands_all21_under10mm=pair_both_us/duration,
            proxy_true_contact_time_us=true_contact_us,proxy_useful_contact_time_fraction=useful_contact_us/true_contact_us if true_contact_us else None,
            proxy_false_contact_time_us=false_contact_us,proxy_reference_unknown_contact_time_us=unknown_contact_us,
            proxy_active_contact_beyond_age_time_us=old_contact_us,proxy_onsets=onsets,proxy_false_onsets_clear5mm=false_onsets,
            proxy_unknown_onsets=unknown_onsets,cancellation_reasons=cancellation_reasons,contact_policy=asdict(contact_policy),
            source_duration_us=duration,physical_latency_measured=False,editor_edits=None,
            limits=['Synthetic exposure timeline and retained exposure truth; actual source-to-display latency unmeasured',
                    'Independent8ms watchdog event replay does not prove real UI-thread scheduling',
                    'Contact is the earlier invisible-sphere/fixed-skin-anchor proxy, not full hand skin',
                    'Uncertainty/ownership remain provisional; unknown references never become correct observations'])
        file=output/(name+'.json');file.write_text(json.dumps(dict(summary=summary,trace=trace),indent=2)+'\n')
        summaries.append(dict(**summary,sha256=digest(file)))
    (output/'complete.json').write_text(json.dumps(dict(manifest_sha256=digest(output/'manifest.json'),summaries=summaries),indent=2)+'\n')
    print(json.dumps([{k:s[k] for k in ['name','admitted_result_frames','elapsed_marker_coverage_fraction','proxy_onsets','proxy_useful_contact_time_fraction']} for s in summaries]))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['dataset','predictions','score','output']:parser.add_argument(name,type=Path)
    args=parser.parse_args();probe(args.dataset,args.predictions,args.score,args.output)


if __name__=='__main__':main()
