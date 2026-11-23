"""Measure model/crop jitter on byte-identical synthetic image holds."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import statistics
from score_stereo import stats


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset',type=Path);parser.add_argument('score',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();manifest=json.loads((args.dataset/'manifest.json').read_text())
    complete=json.loads((args.dataset/'complete.json').read_text());score=json.loads(args.score.read_text())
    if score['input_hashes']['dataset']!=sha(args.dataset/'complete.json') or manifest['split']!='static-identical-pixel-control':
        raise ValueError('Expected matching static control score')
    original=None;image_hashes=[set(),set()];values={}
    for index,item in enumerate(complete['frames']):
        if sha(args.dataset/item['labels'])!=item['sha256']:raise ValueError('Hold labels changed')
        frame=json.loads((args.dataset/item['labels']).read_text())
        truth={h['id']:h['world_m'] for h in frame['hands']}
        if original is None:original=truth
        if truth!=original:raise ValueError('Hold geometry moved')
        for view in [0,1]:image_hashes[view].add(frame['views'][view]['image_sha256'])
        for hand in score['trace'][index]['branches']['oracle-evaluation-pairing']['scored_pairs']:
            reference=hand['reference']
            for joint,estimate in enumerate(hand['triangulated']):
                if estimate['valid']:
                    residual=tuple(estimate['point_m'][axis]-truth[reference][joint][axis] for axis in range(3))
                    values.setdefault((reference,joint),[]).append((index,residual))
    if any(len(h)!=1 for h in image_hashes):raise ValueError('Hold pixels changed')
    rows=[]
    for (hand,joint),points in values.items():
        for period,predicate in [('whole-source',lambda frame:True),('after-first10-exposures',lambda frame:frame>=10)]:
            chosen=[(frame,p) for frame,p in points if predicate(frame)]
            if not chosen:continue
            residuals=[p for _,p in chosen]
            center=tuple(statistics.mean(p[a] for p in residuals) for a in range(3))
            jitter=[math.dist(p,center)*1000 for p in residuals]
            first=[p for frame,p in chosen if frame<(10 if period=='whole-source' else 20)]
            last=[p for frame,p in chosen if frame>=51]
            drift=None
            if first and last:
                a=tuple(statistics.mean(p[i] for p in first) for i in range(3));b=tuple(statistics.mean(p[i] for p in last) for i in range(3));drift=math.dist(a,b)*1000
            rows.append(dict(hand=hand,joint=joint,period=period,observed_frames=len(chosen),
                expected_source_frames=61 if period=='whole-source' else 51,
                rms_jitter_mm=math.sqrt(statistics.mean(v*v for v in jitter)),jitter_mm=stats(jitter),
                mean_rig_marker_bias_mm=[v*1000 for v in center],first_last_window_mean_drift_mm=drift))
    result=dict(schema='vrsculpt2cam.static-model-jitter/v1',dataset_sha256=sha(args.dataset/'complete.json'),
        score_sha256=sha(args.score),code_sha256=sha(Path(__file__)),unique_images_per_view=[len(h) for h in image_hashes],rows=rows,
        whole_source_known_pair_coverage=score['summaries']['oracle-evaluation-pairing']['known_correct_pair_coverage'],
        limits=['Identical synthetic pixels; model/crop dynamics only, not C920 noise, motion blur or human tremor',
                'Reference-margin evaluation pairing; missing detections remain missing and never become zero jitter',
                'Whole sequence retained; first10-exposure exclusion is a separately labeled diagnostic, not selected accuracy'])
    with args.output.open('x') as file:file.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps(dict(rows=len(rows),known_pair_coverage=result['whole_source_known_pair_coverage'])))


if __name__=='__main__':main()
