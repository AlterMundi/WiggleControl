"""Hash/clock/geometry readback for actual coupled browser model/editor runs."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
from score_stereo import stats


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()


def audit_editor(editor,timeline):
    totals=dict(begins=0,starts=0,updates=0,pauses=0,resumes=0,commits=0,changed_frames=0,frozen_frames=0)
    gpu=[];wall=[];submit=[];fence=[];material=[];perception=[]
    byframe={r['frame']:r for r in timeline['trace']};deadline=None;deadline_evidence=[]
    for r in editor['records']:
        if 'ignored' in r:
            if r.get('changed'):raise ValueError('Ignored result changed material')
            continue
        phases=[e['phase'] for e in r['events']]
        for phase,key in [('begin','begins'),('start','starts'),('update','updates'),('pause','pauses'),('resume','resumes'),('commit','commits')]:
            totals[key]+=phases.count(phase)
        totals['changed_frames']+=r['changed']
        if r['paused'] or any(x in phases for x in ['pause','resume']):
            if r['changed'] or any(x in phases for x in ['start','update']):raise ValueError('Paused/resume browser edit')
            totals['frozen_frames']+=1
        if r['changed'] and not any(x in phases for x in ['start','update','cancel']):raise ValueError('Change without material/restore event')
        if not r['draw']['triangles'] or r['draw']['gpuFenceWaitMs']<0:raise ValueError('No actual render/fence')
        model_age=byframe[r['frame']]['oldestVirtualSourceAgeMs']
        if r['sourceToGpuCompleteMs']+1<model_age+r['editorWallMs']:raise ValueError('Impossible source-to-GPU clock')
        for event in r['events']:
            if event['phase']=='pause':deadline=event['deadline_us']
        gpu.append(r['sourceToGpuCompleteMs']);wall.append(r['editorWallMs']);submit.append(r['draw']['renderSubmitMs'])
        fence.append(r['draw']['gpuFenceWaitMs']);material.append(r['materialMs']);perception.append(r['perceptionMs'])
    for r in editor['watchdog']:
        for event in r.get('events',[]):
            if event['reason']=='pause-deadline-expired':
                if deadline is None or r['requestUs']<deadline or r['materialAppliedUs']<r['requestUs']:raise ValueError('Impossible watchdog deadline')
                deadline_evidence.append(dict(deadline_us=deadline,tick_lateness_ms=(r['requestUs']-deadline)/1000,
                    restored_after_deadline_ms=(r['materialAppliedUs']-deadline)/1000,
                    gpu_complete_after_deadline_ms=(r['gpuCompleteUs']-deadline)/1000))
    if any(not c['byteExact'] for c in editor['cancelChecks']) or not editor['undoExact'] or not editor['redoExact']:raise ValueError('History/cancel failed')
    return dict(**totals,source_to_gpu_complete_ms=stats(gpu),editor_wall_ms=stats(wall),render_submission_ms=stats(submit),
        gpu_fence_wait_ms=stats(fence),native_material_ms=stats(material),perception_rpc_ms=stats(perception),
        page_watchdog_interval_ms=stats([r['intervalMs'] for r in editor['watchdog']]),
        watchdog_skipped_while_action_busy=editor['timerSkipped'],actual_deadline_evidence=deadline_evidence)


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('predictions',type=Path);p.add_argument('output',type=Path);a=p.parse_args()
    complete=json.loads((a.predictions/'complete.json').read_text());run=json.loads((a.predictions/'run.json').read_text());t=json.loads((a.predictions/'timeline.json').read_text())
    if not complete['terminal'] or complete['run_sha256']!=sha(a.predictions/'run.json') or run['pairedTimelineSha256']!=sha(a.predictions/'timeline.json'):raise ValueError('Changed run')
    if run['pipeline']['sha256']!=sha(a.predictions/'browser_pipeline.mjs'):raise ValueError('Changed browser bundle')
    rows=[]
    for v in [0,1]:
        f=a.predictions/f'view-{v}.json'
        if sha(f)!=complete['views'][v]['sha256']:raise ValueError('Changed model rows')
        rows.append(json.loads(f.read_text())['rows'])
    if len(rows[0])!=len(rows[1]):raise ValueError('Missing source inventory')
    disabled=run['pipeline'].get('modelsDisabled',False);processed=sum(bool(r['processed']) for view in rows for r in view)
    if disabled and (processed or run['closedModels']!=0):raise ValueError('No-model comparison used a model')
    if not disabled and (not processed or run['closedModels']!=2):raise ValueError('Model comparison did not infer/close')
    if run['contactChildTerminal']['code']!=0 or run['contactChildTerminal']['active'] or run['contactChildTerminal']['transaction'] is not None:raise ValueError('Child still owns contact')
    editor=t['editorSummary'];summary=audit_editor(editor,t)
    positions=a.predictions/'editor-final.positions.f32le';indices=a.predictions/'editor-source.indices.u32le';png=a.predictions/'editor-final.png'
    if sha(positions)!=editor['finalHash'] or sha(positions)!=editor['exports']['positions_sha256'] or sha(indices)!=editor['exports']['indices_sha256'] or sha(png)!=editor['exports']['png_sha256']:raise ValueError('Editor export hash changed')
    vals=struct.unpack('<'+'f'*(positions.stat().st_size//4),positions.read_bytes());ix=struct.unpack('<'+'I'*(indices.stat().st_size//4),indices.read_bytes())
    if not all(math.isfinite(x) for x in vals) or max(ix)>=len(vals)//3 or len(ix)//3!=editor['triangles']:raise ValueError('Bad final geometry')
    if not png.read_bytes().startswith(b'\x89PNG\r\n\x1a\n'):raise ValueError('Bad preview export')
    negative=json.loads(json.dumps(editor));candidate=next((r for r in negative['records'] if any(e['phase']=='resume' for e in r.get('events',[]))),None)
    control='resume-edit' if candidate else 'source-GPU-clock'
    if candidate:candidate['changed']=True
    else:next(r for r in negative['records'] if 'sourceToGpuCompleteMs'in r)['sourceToGpuCompleteMs']=-1000
    rejected=False
    try:audit_editor(negative,t)
    except ValueError:rejected=True
    if not rejected:raise ValueError('Negative editor control accepted')
    result=dict(terminal=True,complete_sha256=sha(a.predictions/'complete.json'),verifier_sha256=sha(Path(__file__)),
        input=editor['input'],models_disabled=disabled,model_disabled_metadata_present='modelsDisabled'in run['pipeline'],source_frames=len(rows[0]),admitted_pairs=len(t['trace']),model_calls=processed,
        backend=editor['backend'],triangles=editor['triangles'],rss_sampled_peak_kib=run['sampledBrowserSumRssPeakKiB'],
        initial_hash=editor['initialHash'],final_hash=editor['finalHash'],cancel_checks=editor['cancelChecks'],
        independent_negative_control=control,independent_negative_rejected=True,summary=summary,
        limits=['Synthetic source and controlled/real-model estimates, not physical accuracy or intent',
            'Software WebGL fence proves GPU command completion here, not physical scanout/Mac/Pi timing',
            'Summed browser RSS double-counts shared pages/excludes Python child and Node; transient peaks may be missed'])
    with a.output.open('x') as f:f.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps({k:v for k,v in result.items() if k not in ['limits','summary']}));print(json.dumps(summary))


if __name__=='__main__':main()
