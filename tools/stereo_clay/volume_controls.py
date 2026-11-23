"""Independent numerical controls; run in the pinned NumPy renderer environment."""
import tempfile
from pathlib import Path
import unittest
import numpy as np
from volume_candidate import sample,radii,directions,volume,project_volume,evolve


def workspace(n):
    ticks=np.linspace(-.12,.12,n)
    return np.stack(np.meshgrid(ticks,ticks,ticks,indexing='ij'),axis=-1),ticks[1]-ticks[0]


class VolumeControls(unittest.TestCase):
    def test_affine_transport_matches_exact_sign_and_rejects_opposite_shift(self):
        grid,_=workspace(17);field=grid[...,0]-.01
        points=grid[1:-1,1:-1,1:-1];shift=np.asarray([.001,0,0])
        exact=points[...,0]-.011
        np.testing.assert_allclose(sample(field,points-shift),exact,atol=1e-12,rtol=0)
        self.assertGreater(np.abs(sample(field,points+shift)-exact).max(),.00199)

    def test_sphere_surface_radius_converges_with_refined_grid(self):
        errors=[]
        for n in [16,32,64]:
            grid,_=workspace(n);field=np.linalg.norm(grid,axis=-1)-.08
            errors.append(float(np.quantile(np.abs(radii(field,directions())-.08),.95)))
        self.assertLess(errors[1],errors[0]/2);self.assertLess(errors[2],errors[1]/2)

    def test_constant_empty_field_does_not_create_material(self):
        grid,_=workspace(12);field=np.full(grid.shape[:-1],.1)
        np.testing.assert_allclose(sample(field,grid-np.asarray([.01,.02,.03])),.1,atol=1e-14,rtol=0)

    def test_projection_preserves_its_declared_grid_quadrature(self):
        grid,spacing=workspace(24);field=np.asarray(np.linalg.norm(grid,axis=-1)-.08,dtype=np.float32)
        target=volume(field,spacing);changed=field+.0007
        restored,_=project_volume(changed,target,spacing)
        self.assertLess(abs(volume(restored,spacing)-target)/target,1e-6)

    def test_saved_field_and_parameters_resume_exact_same_evolution(self):
        grid,spacing=workspace(24);initial=np.asarray(np.linalg.norm(grid,axis=-1)-.08,dtype=np.float32)
        target=volume(initial,spacing);continuous=initial.copy();checkpoint=None
        for step in range(18):
            continuous,_=evolve(continuous,grid,spacing,'press',step*.05,.05,target,False)
            if step==8:checkpoint=continuous.copy()
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'checkpoint.npz'
            np.savez_compressed(path,field=checkpoint,step=9,spacing_m=spacing,target_volume=target)
            with np.load(path,allow_pickle=False) as state:
                resumed=state['field'].copy();next_step=int(state['step'])
                restored_spacing=float(state['spacing_m']);restored_target=float(state['target_volume'])
            for step in range(next_step,18):
                resumed,_=evolve(resumed,grid,restored_spacing,'press',step*.05,.05,restored_target,False)
            self.assertEqual(continuous.tobytes(),resumed.tobytes())


if __name__=='__main__':unittest.main()
