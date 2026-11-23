"""Identical-pixel static model controls; not human tremor or camera noise."""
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
    parser.add_argument('source',type=Path);parser.add_argument('frame',type=int);parser.add_argument('output',type=Path)
    args=parser.parse_args();args.output.mkdir(mode=0o700)
    manifest=json.loads((args.source/'manifest.json').read_text());complete=json.loads((args.source/'complete.json').read_text())
    if complete['manifest_sha256']!=sha(args.source/'manifest.json') or not complete['terminal']:
        raise ValueError('Completed parent manifest required')
    item=complete['frames'][args.frame]
    if sha(args.source/item['labels'])!=item['sha256']:raise ValueError('Selected source changed')
    original=json.loads((args.source/item['labels']).read_text())
    manifest=copy.deepcopy(manifest);manifest.update(frames=61,source_fps=20,split='static-identical-pixel-control',
        hold_source_frame=args.frame,hold_source_complete_sha256=sha(args.source/'complete.json'),
        builder_sha256=sha(Path(__file__)),limits=manifest['limits']+[
            'Same exact pixels at every declared exposure; isolates model/crop feedback, no physical sensor noise or human stillness'])
    write(args.output/'manifest.json',manifest)
    for name,expected in [(v['image'],v['image_sha256']) for v in original['views']]+[(h['surface']['file'],h['surface']['sha256']) for h in original['hands']]:
        if sha(args.source/name)!=expected:raise ValueError('Original artifact changed')
        shutil.copyfile(args.source/name,args.output/name)
        if sha(args.output/name)!=expected:raise ValueError('Hold artifact copy changed')
    frames=[]
    for index in range(61):
        frame=copy.deepcopy(original);frame.update(frame=index,source_us=1+index*50000,exposure_us=[1+index*50000]*2)
        path=args.output/f'{index:03d}-labels.json';write(path,frame)
        frames.append(dict(frame=index,labels=path.name,sha256=sha(path)))
    write(args.output/'complete.json',dict(terminal=True,manifest_sha256=sha(args.output/'manifest.json'),frames=frames,
        camera_opened=False,unique_input_images=2))


if __name__=='__main__':main()
