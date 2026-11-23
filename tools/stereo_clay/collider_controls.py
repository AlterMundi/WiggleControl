"""Independent controls for the pinned geometry/FCL collider experiment."""
import unittest
import numpy as np
import fcl
from hand_colliders import skin_geometry,exterior_parity,capsule_queries


class ColliderControls(unittest.TestCase):
    def test_capped_open_cube_classifies_known_inside_outside(self):
        vertices=np.asarray([[-1,-1,-1],[1,-1,-1],[1,1,-1],[-1,1,-1],[-1,-1,1],[1,-1,1],[1,1,1],[-1,1,1]],dtype=float)*.01
        faces=np.asarray([[0,2,1],[0,3,2],[0,1,5],[0,5,4],[1,2,6],[1,6,5],[2,3,7],[2,7,6],[3,0,4],[3,4,7]])
        geometry=skin_geometry(vertices,faces)
        self.assertEqual(geometry['cap']['boundary_vertices'],4)
        self.assertFalse(exterior_parity(geometry,(0,0,0)))
        self.assertTrue(exterior_parity(geometry,(.03,.02,.02)))
        self.assertTrue(exterior_parity(geometry,(0,0,.03)))
        self.assertAlmostEqual(geometry['cap']['closed_volume_m3'],.02**3,places=12)

    def test_single_capsule_gap_matches_independent_axis_distance(self):
        points=np.zeros((21,3));points[:,0]=np.linspace(-.01,.01,21)
        centers=np.asarray([[0,.03,0],[0,.01,0]])
        result=capsule_queries(centers,np.asarray([.01,.01]),points,.005,None)
        np.testing.assert_allclose(result,[.015,-.005],atol=1e-12,rtol=0)

    def test_fcl_sphere_transform_and_overlap_have_known_geometry(self):
        first=fcl.CollisionObject(fcl.Sphere(.01),fcl.Transform(np.eye(3),np.asarray([0.,0,0])))
        for distance,expected in [(.03,False),(.015,True)]:
            second=fcl.CollisionObject(fcl.Sphere(.01),fcl.Transform(np.eye(3),np.asarray([distance,0,0])))
            result=fcl.CollisionResult();fcl.collide(first,second,fcl.CollisionRequest(),result)
            self.assertEqual(result.is_collision,expected)


if __name__=='__main__':unittest.main()
