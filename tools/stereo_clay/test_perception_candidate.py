import math
import unittest
from perception_candidate import Policy,Tracker,point_candidate
from stereo import Camera


def cameras():
    return [Camera.look_at((x,0,0),(0,0,.6),640,360) for x in [-.25,.25]]


def hands():
    return [[(x+(i%5-2)*.006,y+(i//5)*-.012,.6) for i in range(21)] for x,y in [(-.12,0),(.12,.06)]]


class PerceptionControls(unittest.TestCase):
    def test_individual_bad_point_is_unknown_beside_correct_palm(self):
        c=cameras();p=(.04,-.05,.6);pixels=[cam.project(p) for cam in c]
        good=point_candidate(c,pixels,Policy())
        self.assertLess(math.dist(good['position_m'],p),1e-10)
        pixels[1]=(pixels[1][0],pixels[1][1]+20)
        bad=point_candidate(c,pixels,Policy())
        self.assertIsNone(bad['position_m']);self.assertEqual(bad['reason'],'point-reprojection')

    def test_low_reprojection_is_not_an_accuracy_certificate(self):
        c=cameras();p=(.04,-.05,.6);wrong=(.04,-.05,.65)
        pixels=[cam.project(wrong) for cam in c]
        candidate=point_candidate(c,pixels,Policy())
        self.assertIsNone(candidate['reason'])
        self.assertGreater(math.dist(candidate['position_m'],p)*1000,49)

    def test_nonfinite_image_point_never_gets_metric_depth(self):
        self.assertIsNone(point_candidate(cameras(),[(float('nan'),2),(3,4)],Policy())['position_m'])

    def test_palm_identity_survives_detection_array_reordering(self):
        c=cameras();truth=hands();points=[[[cam.project(p) for p in hand] for hand in truth] for cam in c]
        t=Tracker();a=t.observe(c,points,[1,1],1)
        self.assertEqual(len(a['tracks']),2)
        b=t.observe(c,[list(reversed(points[0])),list(reversed(points[1]))],[50001,50001],50001)
        self.assertEqual({round(h['palm_center_m'][0],4):h['id'] for h in a['tracks']},
                         {round(h['palm_center_m'][0],4):h['id'] for h in b['tracks']})

    def test_missing_and_future_views_never_keep_owners(self):
        c=cameras();truth=hands();points=[[[cam.project(p) for p in hand] for hand in truth] for cam in c]
        t=Tracker();self.assertEqual(len(t.observe(c,points,[1,1],1)['tracks']),2)
        self.assertFalse(t.observe(c,[points[0],[]],[50001,50001],50001)['tracks'])
        self.assertFalse(t.observe(c,points,[100001,110001],105001)['tracks'])


if __name__=='__main__':unittest.main()
