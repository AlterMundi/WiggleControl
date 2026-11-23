"""Apply the frozen development capsule selection to a genuinely new pose scene.

Reuse unchanged original development checkpoints; do not recompute or fit to the
new pose/scale data. The exact original collider kernel is required.
"""
import argparse
import hashlib
import json
from pathlib import Path
import resource
import time
import probe_colliders as kernel


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['original_run','development','development_score','validation','validation_score','output']:
        parser.add_argument(name,type=Path)
    args=parser.parse_args();args.output.mkdir(mode=0o700)
    original=json.loads((args.original_run/'manifest.json').read_text())
    frozen=json.loads((args.original_run/'report.json').read_text());receipt=json.loads((args.original_run/'complete.json').read_text())
    if receipt['report_sha256']!=kernel.sha(args.original_run/'report.json'):raise ValueError('Frozen selection changed')
    if original['code_sha256']!=kernel.sha(Path(kernel.__file__)) or original['collider_code_sha256']!=kernel.sha(Path(kernel.__file__).with_name('hand_colliders.py')):
        raise ValueError('Exact unchanged collider kernel required')
    if original['datasets']['development']!={'complete_sha256':kernel.sha(args.development/'complete.json'),'score_sha256':kernel.sha(args.development_score)}:
        raise ValueError('Original development source changed')
    config=dict(schema='vrsculpt2cam.collider-validation/v1',code_sha256=kernel.sha(Path(__file__)),
        frozen_report_sha256=kernel.sha(args.original_run/'report.json'),original_manifest_sha256=kernel.sha(args.original_run/'manifest.json'),
        validation_complete_sha256=kernel.sha(args.validation/'complete.json'),validation_score_sha256=kernel.sha(args.validation_score),
        frozen_model=frozen['development_selected_model'],models=kernel.MODELS,
        reused_development='Original closed collider checkpoints, exact unchanged kernel and source; no duplicated raw arrays')
    kernel.save(args.output/'manifest.json',config)
    cases=[];source_cases=[];started=time.perf_counter()
    development=json.loads((args.development/'complete.json').read_text())
    for item in development['frames']:
        if kernel.sha(args.development/item['labels'])!=item['sha256']:raise ValueError('Development labels changed')
        frame=json.loads((args.development/item['labels']).read_text())
        for hand in frame['hands']:
            name=f"development-{frame['frame']:03d}-{hand['id']}"
            expected=hashlib.sha256(kernel.encoded(dict(config=original,labels=item['sha256'],surface=hand['surface']['sha256'],hand=hand['id']))).hexdigest()
            cases.append((dict(input_sha256=expected),args.original_run/name))
    validation=json.loads((args.validation/'complete.json').read_text());score=json.loads(args.validation_score.read_text())
    if score['input_hashes']['dataset']!=kernel.sha(args.validation/'complete.json'):raise ValueError('New reference/score mismatch')
    for item in validation['frames']:
        if kernel.sha(args.validation/item['labels'])!=item['sha256']:raise ValueError('Validation labels changed')
        frame=json.loads((args.validation/item['labels']).read_text())
        for hand in frame['hands']:
            case=dict(role='validation',dataset=args.validation,frame=frame,hand=hand)
            case['input_sha256']=hashlib.sha256(kernel.encoded(dict(config=config,labels=item['sha256'],surface=hand['surface']['sha256'],hand=hand['id']))).hexdigest()
            path=args.output/f"validation-{frame['frame']:03d}-{hand['id']}"
            kernel.run_case(case,frame,hand,score,path);cases.append((case,path));source_cases.append(case)
        print(json.dumps(dict(frame=frame['frame'],validation_hands=len(source_cases))),flush=True)
        if sum(p.stat().st_size for p in args.output.rglob('*') if p.is_file())>64*1024**2:raise ValueError('64MiB validation bound')
    result,data=kernel.aggregate(args.output,cases,config)
    if result['development_selected_model']!=frozen['development_selected_model']:raise ValueError('Frozen candidate was not retained')
    kernel.sweeps(args.output,data,result['development_selected_model'],source_cases)
    kernel.save(args.output/'complete.json',dict(report_sha256=kernel.sha(args.output/'report.json'),sweeps_sha256=kernel.sha(args.output/'sweeps.json'),
        reused_development_cases=len(cases)-len(source_cases),new_validation_cases=len(source_cases),
        wall_seconds=time.perf_counter()-started,process_peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss))


if __name__=='__main__':main()
