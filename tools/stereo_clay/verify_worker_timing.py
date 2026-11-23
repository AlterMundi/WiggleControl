"""Read back measured clocks, concurrent overlap and headless page scheduling."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from score_stereo import stats


def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def check(run,timeline,views):
    if run['execution'] not in ['workers','sequential']:raise ValueError('Execution mode')
    processed={v:[i for i,r in enumerate(views[v]['rows']) if r.get('processed')] for v in [0,1]}
    if not all(v['modelClosed'] for v in views):raise ValueError('Unclosed model')
    ages=[];service=[];overlap=[];queue=[];ipc=[]
    previous=-1
    for t in timeline['trace']:
        i=t['frame']
        if i<=previous:raise ValueError('Nonascending admission')
        previous=i
        if t['serviceEndElapsedMs']<t['serviceStartElapsedMs']:raise ValueError('Clock reversal')
        if t['serviceStartElapsedMs']<(max(t['exposureUs'])-timeline['sourceOriginUs'])/1000-.1:
            raise ValueError('Inference admitted before exposure')
        actual=[]
        for v in [0,1]:
            r=views[v]['rows'][i]
            if r['sourceUs']!=t['exposureUs'][v]:raise ValueError('Wrong source time')
            if abs(r['pairedResultElapsedMs']-t['serviceEndElapsedMs'])>.1:raise ValueError('Pair clock mismatch')
            if not r['processed']:
                if r['available'] is not False:raise ValueError('Undeclared skipped view')
                continue
            age=t['serviceEndElapsedMs']-(r['sourceUs']-timeline['sourceOriginUs'])/1000
            if abs(age-r['virtualSourceAgeMs'])>.1:raise ValueError('Age mismatch')
            ages.append(age)
            if run['execution']=='workers':
                a,b,c,d,e=[r[k] for k in ['dispatchAbsoluteMs','workerReceivedAbsoluteMs',
                    'workerInferenceStartAbsoluteMs','workerInferenceEndAbsoluteMs','receiptAbsoluteMs']]
                if any(y<x-.5 for x,y in zip([a,b,c,d],[b,c,d,e])):raise ValueError('Cross-realm clock/transport mismatch')
                if abs((d-c)-r['inferenceMs'])>.5:raise ValueError('Inference clock mismatch')
                queue.append(b-a);ipc.append(e-d);actual.append((c,d))
        if len(actual)==2:overlap.append(max(0,min(b for _,b in actual)-max(a for a,_ in actual)))
        service.append(t['serviceEndElapsedMs']-t['serviceStartElapsedMs'])
    for v in [0,1]:
        expected=[t['frame'] for t in timeline['trace'] if views[v]['rows'][t['frame']]['available']]
        if expected!=processed[v]:raise ValueError('Missing/unrecorded actual inference')
    loop=timeline['eventloop']
    return dict(processed_pairs=len(timeline['trace']),source_frames=len(views[0]['rows']),
        oldest_pair_age_ms=stats([t['oldestVirtualSourceAgeMs'] for t in timeline['trace']]),
        per_view_age_ms=stats(ages),pair_service_ms=stats(service),
        measured_inference_overlap_ms=stats(overlap),pairs_with_positive_inference_overlap=sum(x>0 for x in overlap),
        worker_queue_ms=stats(queue),return_transport_ms=stats(ipc),
        page_timer_interval_ms=stats(loop['timerIntervalsMs']),page_raf_interval_ms=stats(loop['rafIntervalsMs']),
        rss_sampled_peak_kib=run['sampledBrowserSumRssPeakKiB'],
        after_source_end_pairs=sum(t['afterSourceEnd'] for t in timeline['trace']))


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('predictions',type=Path);p.add_argument('output',type=Path)
    a=p.parse_args();complete=json.loads((a.predictions/'complete.json').read_text())
    run=json.loads((a.predictions/'run.json').read_text());timeline=json.loads((a.predictions/'timeline.json').read_text())
    if not complete['terminal'] or complete['run_sha256']!=digest(a.predictions/'run.json') or run['pairedTimelineSha256']!=digest(a.predictions/'timeline.json'):
        raise ValueError('Incomplete/changed pipeline')
    views=[]
    for v in [0,1]:
        f=a.predictions/f'view-{v}.json'
        if digest(f)!=complete['views'][v]['sha256']:raise ValueError('Changed raw view')
        views.append(json.loads(f.read_text()))
    summary=check(run,timeline,views);negative=deepcopy(views)
    if run['execution']=='workers':
        first=next(r for r in negative[1]['rows'] if r['processed'])
        first['workerInferenceEndAbsoluteMs']+=10000
    else:negative[1]['rows'][timeline['trace'][0]['frame']]['pairedResultElapsedMs']+=10000
    rejected=False
    try:check(run,timeline,negative)
    except ValueError:rejected=True
    if not rejected:raise ValueError('Timing negative control accepted')
    result=dict(summary=summary,independent_second_view_clock_mutation_rejected=rejected,
        complete_sha256=digest(a.predictions/'complete.json'),verifier_sha256=digest(Path(__file__)),
        limits=['Synthetic source, predecoded input; neither real capture nor actual editor/display latency',
            'Cross-realm clocks are browser performance timeOrigin plus now, checked within0.5ms',
            'Summed sampled browser RSS double-counts shared pages and can miss transient peaks'])
    with a.output.open('x') as f:f.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps(summary))


if __name__=='__main__':main()
