"""Derive30Hz stereo source pairs from retained60Hz rendered geometry.

Pixels are copied unchanged. View times may differ; no hand-centered model depth
is manufactured. Dropped images remain in provenance but must not enter inference.
"""
import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def write(path,value):path.write_text(json.dumps(value,sort_keys=True,indent=2)+'\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('output',type=Path)
    parser.add_argument('--skew-ticks',type=int,choices=[0,1,2],default=0)
    parser.add_argument('--drop',choices=['none','every5-view1','middle-view1'],default='none')
    args=parser.parse_args();args.output.mkdir(mode=0o700)
    manifest=json.loads((args.source/'manifest.json').read_text());complete=json.loads((args.source/'complete.json').read_text())
    if not complete['terminal'] or complete['manifest_sha256']!=sha(args.source/'manifest.json') or manifest['source_fps']!=60:
        raise ValueError('Expected completed exact60Hz source')
    labels=[]
    for item in complete['frames']:
        if sha(args.source/item['labels'])!=item['sha256']:raise ValueError('Source labels changed')
        labels.append(json.loads((args.source/item['labels']).read_text()))
    manifest=copy.deepcopy(manifest)
    manifest.update(schema='vrsculpt2cam.capture-case/v1',source_fps=30,frames=30,
        split='controlled-capture-sensitivity',parent_manifest_sha256=complete['manifest_sha256'],
        parent_complete_sha256=sha(args.source/'complete.json'),capture_builder_sha256=sha(Path(__file__)),
        skew_ticks_at60hz=args.skew_ticks,drop=args.drop,
        truth_definition='Each camera has its original exposure geometry; global world/surface truth is the latest exposure',
        pixel_transform='None; byte-identical source PNGs, no virtual object or overlay',
        camera_model='Synthetic30Hz cameras from a60Hz geometry reference; not measured C920 sync/exposure')
    write(args.output/'manifest.json',manifest);entries=[]
    def copy_verified(name,expected):
        source=args.source/name;target=args.output/name
        if sha(source)!=expected:raise ValueError('Source image/surface changed')
        if not target.exists():shutil.copyfile(source,target)
        if sha(target)!=expected:raise ValueError('Derived artifact readback changed')
    for index in range(30):
        first=labels[index*2];second=labels[index*2+args.skew_ticks]
        frame=copy.deepcopy(second);frame['frame']=index
        frame['source_us']=second['source_us'];frame['exposure_us']=[first['source_us'],second['source_us']]
        frame['views']=[copy.deepcopy(first['views'][0]),copy.deepcopy(second['views'][1])]
        frame['camera_source_reference_hands']=[copy.deepcopy(first['hands']),copy.deepcopy(second['hands'])]
        frame['parent_frame_indices']=[index*2,index*2+args.skew_ticks]
        for view,data in enumerate(frame['views']):
            dropped=view==1 and (args.drop=='every5-view1' and index%5==4 or args.drop=='middle-view1' and 10<=index<=16)
            data['available']=not dropped;data['unavailable_reason']='declared-camera-drop' if dropped else None
            copy_verified(data['image'],data['image_sha256'])
        for references in frame['camera_source_reference_hands']:
            for hand in references:copy_verified(hand['surface']['file'],hand['surface']['sha256'])
        path=args.output/f'{index:03d}-labels.json';write(path,frame)
        entries.append(dict(frame=index,labels=path.name,sha256=sha(path)))
        if sum(p.stat().st_size for p in args.output.iterdir())>64*1024**2:raise ValueError('64MiB derived source bound')
    write(args.output/'complete.json',dict(terminal=True,frames=entries,manifest_sha256=sha(args.output/'manifest.json'),
         camera_opened=False,all_source_png_bytes_verified=True))
    print(json.dumps(dict(frames=30,skew_ms=args.skew_ticks*1000/60,drop=args.drop)))


if __name__=='__main__':main()
