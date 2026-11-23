"""Reopen retained geometry/images and reject a changed second instance.

This is a separate output-readback control, not a second collision backend or
anatomy certification. Run in the original pinned FCL/numpy environment.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import numpy as np

from stereo import Camera, triangulate
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'synthetic'))
from skin_clearance import collision_object, surface_distance


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def anchors_match(vertices, anchors):
    return all(math.dist(vertices[a['vertex']],a['world_m'])<=1e-9 for a in anchors.values())


def verify(directory):
    manifest=json.loads((directory/'manifest.json').read_text())
    receipt=json.loads((directory/'complete.json').read_text())
    assert receipt['terminal'] and receipt['manifest_sha256']==digest(directory/'manifest.json')
    cameras=[Camera(**{k:v for k,v in c.items() if k in Camera.__dataclass_fields__}) for c in manifest['cameras']]
    segments=[(i+j,i+j+1) for i in [1,5,9,13,17] for j in [0,1,2]]
    rest={};max_marker_error=max_length_change=max_gap_change=0.;surfaces_count=images_count=0
    negative_control=False
    for index,item in enumerate(receipt['frames']):
        assert item['sha256']==digest(directory/item['labels'])
        frame=json.loads((directory/item['labels']).read_text())
        assert frame['frame']==index and frame['source_us']==1+round(index*1e6/manifest['source_fps'])
        assert frame['exposure_us']==[frame['source_us']]*2
        objects=[]
        for hand in frame['hands']:
            assert hand['surface']['sha256']==digest(directory/hand['surface']['file'])
            with np.load(directory/hand['surface']['file'],allow_pickle=False) as data:
                vertices,triangles=data['vertices_m'],data['triangles']
                assert vertices.shape==(hand['surface']['vertices'],3)
                assert triangles.shape==(hand['surface']['triangles'],3)
                assert np.isfinite(vertices).all() and np.abs(vertices).max()<5
                assert anchors_match(vertices,hand['anchors'])
                if hand['id']=='reference-1':
                    mutated=vertices+np.array([.01,0,0])
                    assert not anchors_match(mutated,hand['anchors'])
                    negative_control=True
                objects.append(collision_object(vertices,triangles))
            lengths=[math.dist(hand['world_m'][a],hand['world_m'][b]) for a,b in segments]
            assert all(.001<length<.1 for length in lengths)
            if index==0:rest[hand['id']]=lengths
            else:max_length_change=max(max_length_change,max(abs(a-b) for a,b in zip(lengths,rest[hand['id']])))
            for joint,truth in enumerate(hand['world_m']):
                pixels=[next(h for h in v['hands'] if h['id']==hand['id'])['image_px'][joint] for v in frame['views']]
                result=triangulate(cameras[0],pixels[0],cameras[1],pixels[1])
                assert result['valid']
                max_marker_error=max(max_marker_error,math.dist(result['point_m'],truth))
            surfaces_count+=1
        gap=surface_distance(*objects)
        assert not gap['surface_intersection']
        max_gap_change=max(max_gap_change,abs(gap['surface_gap_m']-frame['between_hand_surface']['surface_gap_m']))
        for view in frame['views']:
            assert view['image_sha256']==digest(directory/view['image'])
            images_count+=1
    assert negative_control and max_length_change<1e-6 and max_marker_error<1e-6 and max_gap_change<1e-6
    return dict(schema='vrsculpt2cam.render-readback/v1',dataset_manifest_sha256=receipt['manifest_sha256'],
                verifier_sha256=digest(Path(__file__)),frames=len(receipt['frames']),surfaces=surfaces_count,images=images_count,
                max_rigid_segment_length_change_m=max_length_change,max_ideal_marker_reconstruction_error_m=max_marker_error,
                max_reopened_FCL_gap_change_m=max_gap_change,second_instance_mutation_rejected=True,
                limits='Readback and reference invariants only; no detector, anatomical certification or physical device')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();result=verify(args.directory)
    with args.output.open('x') as file:file.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))


if __name__=='__main__':main()
