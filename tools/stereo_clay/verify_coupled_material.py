"""Reopen coupled native-mesh traces/positions and audit loss/material invariants."""
from argparse import ArgumentParser
from collections import Counter
import gzip
import hashlib
import json
import math
from pathlib import Path
import struct
from score_stereo import stats


def sha(b):return hashlib.sha256(b).hexdigest()


def audit_trace(trace):
    tx=None;active=set();paused=False;snapshot=None;last_source=-1;checks=Counter()
    for f in trace:
        if f['source_us']<last_source:raise ValueError('Source clock regressed')
        last_source=f['source_us'];phases=[e['phase'] for e in f['events']]
        for e in f['events']:
            phase=e['phase']
            if phase=='begin':
                if tx is not None:raise ValueError('Overlapping transaction')
                tx=e['transaction'];snapshot=f['beforeHash'];checks['begin']+=1
            elif e['transaction']!=tx:raise ValueError('Wrong object owner')
            if phase=='start':active.add(e['contact'])
            if phase=='update' and (e['contact'] not in active or paused):raise ValueError('Unowned/paused update')
            if phase=='end':active.remove(e['contact'])
            if phase=='pause':
                if set(e['contacts'])!=active:raise ValueError('Partial bilateral pause')
                paused=True;checks['pause']+=1
            if phase=='resume':
                if not paused or set(e['contacts'])!=active:raise ValueError('Unexpected resume')
                paused=False;checks['resume']+=1
            if phase=='cancel':
                if f['afterHash']!=snapshot:raise ValueError('Cancel failed snapshot restoration')
                tx=None;active=set();paused=False;checks['cancel']+=1
            if phase=='commit':
                if active or paused:raise ValueError('Premature commit')
                tx=None;checks['commit']+=1
        frozen=(paused or any(p in ['pause','resume'] for p in phases)) and 'cancel' not in phases
        if frozen:
            if f['beforeHash']!=f['afterHash'] or any(p in ['start','update'] for p in phases):raise ValueError('Edit during pause/resume')
            checks['frozen_frames']+=1
        if f['diagnostics']['mode']=='ui' and any(p in ['start','update'] for p in phases):raise ValueError('UI/material overlap')
        if phases and all(p=='update' for p in phases) and all(e['gap_m']>=0 for e in f['events']):
            if f['beforeHash']!=f['afterHash']:raise ValueError('Air update deformed object')
            checks['air_no_edit_frames']+=1
    if tx is not None or active:raise ValueError('No terminal release/cancel')
    return dict(checks)


def main():
    p=ArgumentParser(description=__doc__);p.add_argument('run',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
    rb=(a.run/'report.json').read_bytes();report=json.loads(rb)
    indices=gzip.decompress((a.run/report['indexExport']['file']).read_bytes())
    if sha(indices)!=report['indexHash']:raise ValueError('Index readback mismatch')
    if sha((a.run/report['indexExport']['file']).read_bytes())!=report['indexExport']['sha256']:raise ValueError('Index archive mismatch')
    ix=struct.unpack('<'+'I'*(len(indices)//4),indices)
    edges=Counter()
    for j in range(0,len(ix),3):
        face=ix[j:j+3]
        for k in range(3):edges[tuple(sorted((face[k],face[(k+1)%3])))]+=1
    if any(x!=2 for x in edges.values()):raise ValueError('Nonmanifold fixed topology')
    summaries=[];byname={};total=Counter()
    for case in report['cases']:
        cb=(a.run/case['export']['file']).read_bytes();raw=gzip.decompress(cb)
        if sha(cb)!=case['export']['sha256'] or sha(raw)!=case['finalHash']:raise ValueError('Final positions mismatch')
        floats=struct.unpack('<'+'f'*(len(raw)//4),raw)
        if not all(math.isfinite(x) for x in floats) or max(ix)>=len(floats)//3:raise ValueError('Invalid decoded geometry')
        tb=(a.run/case['trace']['file']).read_bytes()
        if sha(tb)!=case['trace']['sha256']:raise ValueError('Trace mismatch')
        trace=json.loads(tb);checks=audit_trace(trace);total.update(checks)
        if not case['undoExact'] or not case['redoExact'] or any(not c['byteExact'] for c in case['cancelChecks']):raise ValueError('History failure')
        gaps=[abs(g['current']['gap_m']-g['frozen_gap_m'])*1000 for f in trace for g in f['diagnostics']['gaps']]
        item=dict(name=case['name'],checks=checks,commits=case['commits'],max_world_displacement_mm=case['maxWorldDisplacementMm'],
            current_vs_frozen_gap_change_mm=stats(gaps),material_ms=stats([f['materialMs'] for f in trace]),
            collision_queries_ms=stats([f['diagnostics']['queryMs'] for f in trace if 'queryMs' in f['diagnostics']]),
            bridge_roundtrip_ms=stats([f['diagnostics']['bridgeRoundtripMs'] for f in trace if 'bridgeRoundtripMs' in f['diagnostics']]),
            combined_loop_ms=stats([f['combinedLoopMs'] for f in trace if f['combinedLoopMs'] is not None]),
            decoded_position_sha256=sha(raw),trace_sha256=sha(tb))
        summaries.append(item);byname[case['name']]=case
    for tool in ['press','smooth','pinch','pull','squeeze']:
        if byname[f'coupled-{tool}-cancel']['finalHash']!=byname[f'coupled-{tool}-pause']['finalHash']:raise ValueError('No-loss policy changed material')
    if byname['coupled-squeeze-pause']['finalHash']!=byname['coupled-squeeze-reversed']['finalHash']:raise ValueError('Bilateral order dependence')
    if byname['coupled-short-loss-pause']['commits']!=1 or byname['coupled-short-loss-cancel']['finalHash']!=byname['coupled-short-loss-cancel']['initialHash']:
        raise ValueError('Pause/cancel comparison failed')
    for name in ['long-loss','owner-change','owner-change-direct','large-jump','ui','unknown-onset']:
        for policy in ['pause','cancel']:
            case=byname[f'coupled-{name}-{policy}']
            if case['finalHash']!=case['initialHash']:raise ValueError('Unsafe or unarmed path committed')
    if total['air_no_edit_frames']!=14:raise ValueError('Expected both7-frame air-hold controls')
    negative=json.loads((a.run/byname['coupled-short-loss-pause']['trace']['file']).read_text())
    next(f for f in negative if any(e['phase']=='resume' for e in f['events']))['afterHash']='changed'
    rejected=False
    try:audit_trace(negative)
    except ValueError:rejected=True
    if not rejected:raise ValueError('Resume mutation accepted')
    result=dict(terminal=True,report_sha256=sha(rb),verifier_sha256=sha(Path(__file__).read_bytes()),cases=len(summaries),
        shared_triangles=len(ix)//3,shared_two_face_edges=len(edges),totals=dict(total),summaries=summaries,
        independent_resume_mutation_rejected=True,
        scope='Final decoded mesh/topology and per-frame lifecycle/hash invariants; native exact undo/redo exercised in producer',
        limits=['Controlled owner tokens and metric trajectories bypass detector uncertainty',
            'Local nearest outward face is not a global signed distance/CCD certificate',
            'Offline CPU/component timing excludes capture, model inference and actual display'])
    with a.output.open('x') as f:f.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k!='summaries'}))


if __name__=='__main__':main()
