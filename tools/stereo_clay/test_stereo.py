import math,random,statistics,unittest
from stereo import Camera,triangulate,fixed_depth_plane,norm,sub,rotated


class GeometricControls(unittest.TestCase):
    def pair(self,b=.5,d=.6):return (Camera.look_at((-b/2,0.,0.),(0.,0.,d)),Camera.look_at((b/2,0.,0.),(0.,0.,d)))

    def test_exact_two_view_reprojection_in_metres_and_independent_second_camera(self):
        for diagonal in [0.,.28]:
            a=Camera.look_at((-.25,-diagonal/2,0.),(0.,0.,.6));b=Camera.look_at((.25,diagonal/2,0.),(0.,0.,.6))
            for point in [(.1,.03,.45),(-.15,-.08,.85),(0.,0.,.6)]:
                result=triangulate(a,a.project(point),b,b.project(point));self.assertTrue(result['valid']);self.assertLess(norm(sub(result['point_m'],point)),1e-12)
                wrong=rotated(b,translation_m=(.005,0.,0.));bad=triangulate(a,a.project(point),wrong,b.project(point));self.assertGreater(norm(sub(bad['point_m'],point)),.001)

    def test_parallel_disparity_control_is_independent_of_ray_solution(self):
        r=((1.,0.,0.),(0.,1.,0.),(0.,0.,1.));a=Camera((-.2,0.,0.),r);b=Camera((.2,0.,0.),r);point=(.08,-.03,.7)
        u,v=a.project(point),b.project(point);independent=a.fx*.4/(u[0]-v[0]);self.assertAlmostEqual(independent,.7,places=12)
        self.assertAlmostEqual(triangulate(a,u,b,v)['point_m'][2],independent,places=12)

    def test_radial_forward_inverse_and_uncorrected_negative_control(self):
        from dataclasses import replace
        a,b=self.pair();a=replace(a,k1=-.12);b=replace(b,k1=-.12);point=(.15,.08,.45)
        correct=triangulate(a,a.project(point),b,b.project(point));self.assertLess(norm(sub(correct['point_m'],point)),1e-10)
        incorrect=triangulate(replace(a,k1=0.),a.project(point),replace(b,k1=0.),b.project(point));self.assertGreater(norm(sub(incorrect['point_m'],point)),.001)

    def test_missing_or_identical_view_never_claims_metric_depth(self):
        a,b=self.pair();pixel=a.project((0.,0.,.6));self.assertFalse(triangulate(a,pixel,b,None)['valid']);self.assertFalse(triangulate(a,pixel,a,pixel)['valid'])

    def test_wrong_correspondence_can_have_zero_reprojection_error(self):
        a,b=self.pair();p=(-.05,0.,.6);q=(.05,0.,.6);wrong=triangulate(a,a.project(p),b,b.project(q))
        self.assertTrue(wrong['valid']);self.assertLess(wrong['reprojection_px'],1e-9);self.assertGreater(norm(sub(wrong['point_m'],p)),.05)

    def test_temporal_skew_biases_moving_point_even_with_perfect_pixels(self):
        a,b=self.pair();old=(0.,0.,.6);latest=(.01,0.,.6);estimate=triangulate(a,a.project(old),b,b.project(latest))
        self.assertGreater(norm(sub(estimate['point_m'],latest)),.005)

    def test_monocular_plane_prior_does_not_recover_unknown_depth(self):
        a,_=self.pair();truth=(.02,.03,.8);estimate=fixed_depth_plane(a,a.project(truth),.6);self.assertGreater(norm(sub(estimate,truth)),.19)

    def test_noise_depth_scale_matches_parallel_first_order_control(self):
        r=((1.,0.,0.),(0.,1.,0.),(0.,0.,1.));a=Camera((-.25,0.,0.),r);b=Camera((.25,0.,0.),r);p=(0.,0.,.8);rng=random.Random(313);errors=[]
        for _ in range(2500):
            pa=a.project(p);pb=b.project(p);pa=(pa[0]+rng.gauss(0,1),pa[1]);pb=(pb[0]+rng.gauss(0,1),pb[1]);errors.append(triangulate(a,pa,b,pb)['point_m'][2]-.8)
        predicted=.8**2/(a.fx*.5)*math.sqrt(2);self.assertLess(abs(statistics.stdev(errors)/predicted-1),.06)


if __name__=='__main__':unittest.main()
