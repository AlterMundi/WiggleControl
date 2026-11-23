"""Controls for ambiguity, missing-time denominator and source lineage."""
import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest

from stereo import Camera
from score_stereo import image_only_pairs, reference_matches, score


def write(path, value):
    path.write_text(json.dumps(value))
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fixture(root):
    dataset, predictions = root/'dataset', root/'predictions'
    dataset.mkdir(); predictions.mkdir()
    cameras=[Camera(center_m=(x,0,0),rotation=((1,0,0),(0,1,0),(0,0,1)),width=640,height=360,
                    fx=400,fy=400,cx=320,cy=180) for x in [-.25,.25]]
    # Fictional mathematical labels, never a claimed anatomical hand.
    hands=[]
    for hi,x in enumerate([-.12,.12]):
        world=[(x+(i%5-2)*.006, (i//5)*-.012,.6) for i in range(21)]
        hands.append(dict(id=f'reference-{hi}',world_m=world,
                          rig_tip_gap_m=math.dist(world[4],world[8]),distal_skin=dict(surface_gap_m=.05),
                          anchors={}))
    manifest=dict(cameras=[c.matrix_record() for c in cameras],image_size=[640,360],source_fps=20,
                  layout='fictional-test',landmark_names=[f'joint{i}' for i in range(21)],
                  monocular_fixed_plane_prior_z_m=.6)
    mf_hash=write(dataset/'manifest.json',manifest)
    items=[];allrows=[[],[]]
    for index in range(2):
        views=[]
        for view,camera in enumerate(cameras):
            labels=[dict(id=h['id'], image_px=[camera.project(p) for p in h['world_m']],
                         skin_anchors={f'joint{i}':dict(visible=False) for i in [4,8,12,16,20]}) for h in hands]
            views.append(dict(hands=labels,image_sha256=f'fictional-image-{index}-{view}'))
            # The second full source interval is missing in the first view.
            seen=labels if index==0 or view==1 else []
            allrows[view].append(dict(frame=index,sourceUs=1+index*50000,sha256=views[-1]['image_sha256'],
                inferenceMs=10,decodeDrawMs=1,landmarks=[[dict(x=p[0]/640,y=p[1]/360,z=0) for p in h['image_px']] for h in seen]))
        frame=dict(frame=index,source_us=1+index*50000,exposure_us=[1+index*50000]*2,hands=hands,views=views)
        path=dataset/f'{index:03d}-labels.json'
        items.append(dict(labels=path.name,sha256=write(path,frame)))
    write(dataset/'complete.json',dict(terminal=True,frames=items,manifest_sha256=mf_hash))
    vh=[dict(view=v,sha256=write(predictions/f'view-{v}.json',dict(rows=rows))) for v,rows in enumerate(allrows)]
    rh=write(predictions/'run.json',dict(mode='VIDEO',dataset_manifest_sha256=mf_hash))
    write(predictions/'complete.json',dict(terminal=True,views=vh,run_sha256=rh))
    return dataset,predictions,cameras


class ScoreControls(unittest.TestCase):
    def test_skipped_model_frames_do_not_become_zero_cost_inference_or_vanish_from_coverage(self):
        with tempfile.TemporaryDirectory() as tmp:
            dataset,predictions,_=fixture(Path(tmp))
            receipt=json.loads((predictions/'complete.json').read_text())
            for view in [0,1]:
                path=predictions/f'view-{view}.json';data=json.loads(path.read_text())
                data['rows'][1].update(processed=False,inferenceMs=None,decodeDrawMs=None,landmarks=[])
                receipt['views'][view]['sha256']=write(path,data)
            write(predictions/'complete.json',receipt)
            result=score(dataset,predictions)
            self.assertEqual(result['processed_pair_count'],1)
            self.assertEqual(result['source_pair_count'],2)
            self.assertEqual(result['inference_ms']['n'],2)
            self.assertEqual(result['summaries']['oracle-evaluation-pairing']['known_correct_pair_coverage'],.5)

    def test_rectified_same_epipolar_rows_are_ambiguous(self):
        cameras=[Camera(center_m=(x,0,0),rotation=((1,0,0),(0,1,0),(0,0,1)),fx=400,fy=400,cx=320,cy=180)
                 for x in [-.25,.25]]
        hands=[[(x+i*.001, i*.002,.6) for i in range(21)] for x in [-.08,.08]]
        points=[[[camera.project(p) for p in hand] for hand in hands] for camera in cameras]
        raw=image_only_pairs(cameras,points,False)
        guarded=image_only_pairs(cameras,points,True)
        self.assertEqual(len(raw['pairs']),2)
        self.assertLess(abs(raw['margin']),1e-8)
        self.assertEqual(guarded['pairs'],[])
        self.assertEqual(guarded['reason'],'association-cost-margin-at-most2px')

    def test_overlap_is_unknown_not_correct_ownership(self):
        points=[[(100+i,100+i) for i in range(21)]]
        refs=[dict(id=name,image_px=points[0]) for name in ['a','b']]
        self.assertEqual(reference_matches(points,refs),{})

    def test_missing_interval_stays_in_coverage_denominator(self):
        with tempfile.TemporaryDirectory() as tmp:
            dataset,predictions,_=fixture(Path(tmp))
            result=score(dataset,predictions)
            oracle=result['summaries']['oracle-evaluation-pairing']
            self.assertEqual(result['frames'],2)
            self.assertEqual(result['source_duration_ms'],100)
            self.assertEqual(oracle['known_correct_pairs'],2)
            self.assertEqual(oracle['known_correct_pair_coverage'],.5)
            self.assertEqual(oracle['errors']['n'],42)
            self.assertLess(oracle['errors']['max'],1e-8)

    def test_second_view_mutation_is_not_silently_scored(self):
        with tempfile.TemporaryDirectory() as tmp:
            dataset,predictions,_=fixture(Path(tmp))
            path=predictions/'view-1.json'
            data=json.loads(path.read_text());data['rows'][0]['sourceUs']+=1
            changed=write(path,data)
            receipt=json.loads((predictions/'complete.json').read_text())
            receipt['views'][1]['sha256']=changed
            write(predictions/'complete.json',receipt)
            with self.assertRaisesRegex(ValueError,'Frame/time/image lineage mismatch'):
                score(dataset,predictions)


if __name__=='__main__':
    unittest.main()
