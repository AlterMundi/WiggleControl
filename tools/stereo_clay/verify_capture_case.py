"""Check each derived camera's own geometry/time and latest-exposure truth."""
import argparse
import copy
import hashlib
import json
import math
from pathlib import Path
from stereo import Camera


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def projection_error(frame,cameras):
    maximum=0.
    for view,camera in enumerate(cameras):
        for source in frame['camera_source_reference_hands'][view]:
            image=next(h for h in frame['views'][view]['hands'] if h['id']==source['id'])
            for point,pixel in zip(source['world_m'],image['image_px']):
                maximum=max(maximum,math.dist(camera.project(point),pixel))
    if maximum>.005:raise ValueError('Per-view exposure geometry/projection mismatch')
    return maximum


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('parent',type=Path)
    parser.add_argument('derived',type=Path);parser.add_argument('output',type=Path);args=parser.parse_args()
    parent_manifest=json.loads((args.parent/'manifest.json').read_text());manifest=json.loads((args.derived/'manifest.json').read_text())
    parent_complete=json.loads((args.parent/'complete.json').read_text());complete=json.loads((args.derived/'complete.json').read_text())
    if (manifest['parent_manifest_sha256']!=sha(args.parent/'manifest.json') or
        manifest['parent_complete_sha256']!=sha(args.parent/'complete.json') or
        complete['manifest_sha256']!=sha(args.derived/'manifest.json')):raise ValueError('Source chain changed')
    cameras=[Camera(**{k:v for k,v in c.items() if k in Camera.__dataclass_fields__}) for c in parent_manifest['cameras']]
    maximum=0.;drop_counts=[0,0];images=surfaces=0;negative_rejected=False
    for index,item in enumerate(complete['frames']):
        if sha(args.derived/item['labels'])!=item['sha256']:raise ValueError('Derived labels changed')
        frame=json.loads((args.derived/item['labels']).read_text());maximum=max(maximum,projection_error(frame,cameras))
        for view,source_index in enumerate(frame['parent_frame_indices']):
            source_item=parent_complete['frames'][source_index]
            if sha(args.parent/source_item['labels'])!=source_item['sha256']:raise ValueError('Parent labels changed')
            source=json.loads((args.parent/source_item['labels']).read_text())
            if (source['source_us']!=frame['exposure_us'][view] or source['hands']!=frame['camera_source_reference_hands'][view]):
                raise ValueError('Camera pose/time is not its original source')
            original=source['views'][view];derived=frame['views'][view]
            if original['image_sha256']!=derived['image_sha256'] or sha(args.derived/derived['image'])!=derived['image_sha256']:
                raise ValueError('Input pixels changed')
            if type(derived['available']) is not bool:raise ValueError('Availability is not explicit')
            drop_counts[view]+=not derived['available'];images+=1
            for hand in frame['camera_source_reference_hands'][view]:
                if sha(args.derived/hand['surface']['file'])!=hand['surface']['sha256']:raise ValueError('Exposure surface missing or changed')
                surfaces+=1
        latest=max(range(2),key=lambda v:frame['exposure_us'][v])
        if frame['hands']!=frame['camera_source_reference_hands'][latest] or frame['source_us']!=max(frame['exposure_us']):
            raise ValueError('Global truth is not the declared latest exposure')
        if index==0:
            changed=copy.deepcopy(frame)
            changed['camera_source_reference_hands'][1][0]['world_m'][4][0]+=.001
            try:projection_error(changed,cameras)
            except ValueError:negative_rejected=True
    if not negative_rejected:raise ValueError('Second-view-only mutation was not rejected')
    result=dict(schema='vrsculpt2cam.capture-readback/v1',manifest_sha256=sha(args.derived/'manifest.json'),
        verifier_sha256=sha(Path(__file__)),frames=len(complete['frames']),per_view_images=images,
        exposure_surface_references=surfaces,missing_view_observations=drop_counts,
        max_per_view_projection_error_px=maximum,second_view_only_mutation_rejected=True,
        limits='Synthetic reference transport verification, not detector accuracy or physical exposure qualification')
    with args.output.open('x') as file:file.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))


if __name__=='__main__':main()
