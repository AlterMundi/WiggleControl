"""Finite implicit-volume tool controls; no force solver or measured hand input.

Semi-Lagrangian transport of a level set, optional grid-volume projection and
diffusion. Values cease to be metric signed distance after deformation. The
existing native mesh and this grid have different tool discretizations; neither
is physical clay. NumPy comes from the already pinned renderer environment.
"""
import argparse
from collections import deque
import hashlib
import json
import math
from pathlib import Path
import resource
import time
import numpy as np


def sha(data):return hashlib.sha256(data).hexdigest()


def sample(field,points,extent=.12):
    n=field.shape[0]
    q=np.clip((points+extent)*(n-1)/(2*extent),0,n-1)
    low=np.floor(q).astype(np.int32);high=np.minimum(low+1,n-1);fraction=q-low
    answer=np.zeros(points.shape[:-1],dtype=np.float64)
    for a in [0,1]:
        for b in [0,1]:
            for c in [0,1]:
                ix=np.where(a,high[...,0],low[...,0]);iy=np.where(b,high[...,1],low[...,1]);iz=np.where(c,high[...,2],low[...,2])
                weight=np.where(a,fraction[...,0],1-fraction[...,0])*np.where(b,fraction[...,1],1-fraction[...,1])*np.where(c,fraction[...,2],1-fraction[...,2])
                answer+=field[ix,iy,iz]*weight
    return answer


def volume(field,spacing):
    # Declared smoothed indicator quadrature, not an exact physical volume.
    return float(np.clip(.5-field/spacing,0,1).sum(dtype=np.float64)*spacing**3)


def project_volume(field,target,spacing):
    low,high=-spacing,spacing
    if not volume(field-low,spacing)<=target<=volume(field-high,spacing):
        raise ValueError('One-cell isovalue correction cannot establish target volume')
    for _ in range(25):
        mid=(low+high)/2
        if volume(field-mid,spacing)<target:low=mid
        else:high=mid
    offset=(low+high)/2
    return np.asarray(field-offset,dtype=np.float32),offset


def directions():
    points=[]
    for i in range(128):
        z=1-2*(i+.5)/128;angle=i*math.pi*(3-math.sqrt(5));r=math.sqrt(1-z*z)
        points.append([r*math.cos(angle),r*math.sin(angle),z])
    return np.asarray(points,dtype=np.float64)


def radii(field,vectors):
    low=np.zeros(len(vectors));high=np.full(len(vectors),.115)
    if np.any(sample(field,vectors*high[:,None])<=0) or sample(field,np.zeros((1,3)))[0]>=0:
        raise ValueError('Radial diagnostic requires enclosed origin and outer empty bound')
    for _ in range(32):
        mid=(low+high)/2;outside=sample(field,vectors*mid[:,None])>0
        high=np.where(outside,mid,high);low=np.where(outside,low,mid)
    return (low+high)/2


def components(mask):
    visited=np.zeros(mask.shape,dtype=bool);count=0;n=mask.shape[0]
    for seed in np.argwhere(mask):
        seed=tuple(seed)
        if visited[seed]:continue
        count+=1;visited[seed]=True;queue=deque([seed])
        while queue:
            x,y,z=queue.popleft()
            for axis in range(3):
                for sign in [-1,1]:
                    p=[x,y,z];p[axis]+=sign
                    if 0<=p[axis]<n:
                        p=tuple(p)
                        if mask[p] and not visited[p]:visited[p]=True;queue.append(p)
    return count


def evolve(field,grid,spacing,tool,elapsed,seconds,target,preserve,reverse=False):
    if tool=='smooth':
        laplace=np.zeros_like(field)
        for axis in range(3):laplace+=np.roll(field,1,axis)+np.roll(field,-1,axis)-2*field
        alpha=1e-5*seconds/spacing**2
        if alpha>1/6:raise ValueError('Explicit diffusion stability bound')
        updated=np.asarray(field+alpha*laplace,dtype=np.float32)
        # Boundary remains the original known empty field, not periodic transport.
        for axis in range(3):
            for side in [0,-1]:
                index=[slice(None)]*3;index[axis]=side;index=tuple(index);updated[index]=field[index]
    else:
        centers=[np.asarray([.08,0,0])]
        if tool=='squeeze':centers.append(np.asarray([-.08,0,0]))
        if reverse:centers.reverse()
        displacement=np.zeros_like(grid)
        for center in centers:
            if tool=='pull':center=center+np.asarray([.01*elapsed,0,0])
            difference=grid-center;distance=np.linalg.norm(difference,axis=-1)
            weight=np.maximum(0,1-(distance/.014)**2)**2
            normal=center/np.linalg.norm(center)
            if tool=='pinch':
                tangential=difference-np.sum(difference*normal,axis=-1)[...,None]*normal
                delta=-tangential*1.6*seconds*weight[...,None]
            else:
                delta=normal*(.01*seconds*(1 if tool=='pull' else -1))*weight[...,None]
            displacement+=delta
        length=np.linalg.norm(displacement,axis=-1);factor=np.minimum(1,.01*seconds/np.maximum(length,1e-20))
        displacement*=factor[...,None]
        updated=np.asarray(sample(field,grid-displacement),dtype=np.float32)
    offset=0.
    if preserve:updated,offset=project_volume(updated,target,spacing)
    return updated,offset


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('output',type=Path)
    args=parser.parse_args();args.output.mkdir(mode=0o700)
    report=dict(schema='vrsculpt2cam.implicit-volume/v1',code_sha256=sha(Path(__file__).read_bytes()),
                numpy=np.__version__,units='metres/seconds',extent_m=.12,source_radius_m=.08,tool_radius_m=.014,
                representation='Advected implicit level set; not calibrated metric SDF after tool operations',
                volume_definition='Smoothed-indicator quadrature; fixed grid and approximate boundary fraction',cases=[],controls=[])
    started=time.perf_counter();rays=directions();axes=np.asarray([[1,0,0],[-1,0,0],[0,1,0],[0,-1,0],[0,0,1],[0,0,-1]],dtype=float)
    for n in [32,48,64]:
        ticks=np.linspace(-.12,.12,n);spacing=ticks[1]-ticks[0]
        grid=np.stack(np.meshgrid(ticks,ticks,ticks,indexing='ij'),axis=-1)
        sphere=np.asarray(np.linalg.norm(grid,axis=-1)-.08,dtype=np.float32)
        exact_volume=4*math.pi*.08**3/3;radius_errors=np.abs(radii(sphere,rays)-.08)*1000
        # An independently known translation checks transport sign/interpolation.
        translation=np.asarray([.001,0,0]);moved=np.asarray(sample(sphere,grid-translation),dtype=np.float32)
        exact=np.linalg.norm(grid-translation,axis=-1)-.08
        near=np.abs(exact)<2*spacing
        control=dict(grid=n,spacing_mm=spacing*1000,sphere_radius_error_mm=dict(p50=float(np.quantile(radius_errors,.5)),p95=float(np.quantile(radius_errors,.95)),max=float(radius_errors.max())),
                     sphere_volume_relative_error=(volume(sphere,spacing)-exact_volume)/exact_volume,
                     one_mm_translation_near_surface_max_field_error_mm=float(np.abs(moved[near]-exact[near]).max()*1000))
        if control['one_mm_translation_near_surface_max_field_error_mm']>spacing*1000:
            raise ValueError('Manufactured translation exceeds one-cell field error')
        report['controls'].append(control)
        bump=.006*np.exp(-np.sum((grid-np.asarray([.08,0,0]))**2,axis=-1)/.014**2)
        initial=np.asarray(sphere-bump,dtype=np.float32);initial_hash=sha(initial.tobytes());target=volume(initial,spacing)
        hashes={}
        for tool in ['press','smooth','pinch','pull','squeeze','squeeze-reversed','cancel-squeeze']:
            actual_tool='squeeze' if 'squeeze' in tool else tool
            preserve=actual_tool in ['squeeze','smooth']
            field=initial.copy();durations=[];offsets=[]
            for step in range(18):
                before=time.perf_counter();field,offset=evolve(field,grid,spacing,actual_tool,step*.05,.05,target,preserve,tool=='squeeze-reversed')
                durations.append((time.perf_counter()-before)*1000);offsets.append(offset)
            committed=field.copy();committed_hash=sha(committed.tobytes())
            # Complete numerical state is this field: no hidden velocity history.
            field=initial.copy();undo_exact=sha(field.tobytes())==initial_hash
            field=committed.copy();redo_exact=sha(field.tobytes())==committed_hash
            if tool=='cancel-squeeze':field=initial.copy()
            if not undo_exact or not redo_exact or not np.isfinite(field).all():raise ValueError('State/finite check failed')
            boundary=np.concatenate([field[0].ravel(),field[-1].ravel(),field[:,0].ravel(),field[:,-1].ravel(),field[:,:,0].ravel(),field[:,:,-1].ravel()])
            if boundary.min()<=0:raise ValueError('Material reached volume domain boundary')
            radii_initial=radii(initial,rays);radii_after=radii(field,rays)
            file=args.output/f'{n}-{tool}.npz';np.savez_compressed(file,field=field,extent_m=.12,spacing_m=spacing)
            result=dict(grid=n,tool=tool,preserve_grid_volume=preserve,cell_count=n**3,field_bytes=field.nbytes,
                initial_hash=initial_hash,committed_hash=committed_hash,final_hash=sha(field.tobytes()),undo_exact=undo_exact,redo_exact=redo_exact,
                cancel_exact=sha(field.tobytes())==initial_hash if tool=='cancel-squeeze' else None,
                grid_volume_relative_change=(volume(field,spacing)-target)/target,
                max_radial_surface_change_mm=float(np.abs(radii_after-radii_initial).max()*1000),
                axis_surface_radius_mm=(radii(field,axes)*1000).tolist(),
                occupied_voxel_components=components(field<0),empty_boundary_min_field_m=float(boundary.min()),
                cpu_step_ms=dict(p50=float(np.quantile(durations,.5)),p95=float(np.quantile(durations,.95)),max=max(durations)),
                maximum_isovalue_projection_m=max(abs(v) for v in offsets),
                output=dict(file=file.name,bytes=file.stat().st_size,sha256=sha(file.read_bytes())))
            if result['occupied_voxel_components']!=1:raise ValueError('Material fragmented in this control')
            hashes[tool]=result['final_hash'];report['cases'].append(result)
            if sum(p.stat().st_size for p in args.output.iterdir())>64*1024**2:raise ValueError('64MiB volume output bound')
            print(json.dumps({k:result[k] for k in ['grid','tool','grid_volume_relative_change','max_radial_surface_change_mm','cpu_step_ms']}),flush=True)
        if hashes['squeeze']!=hashes['squeeze-reversed']:raise ValueError('Two-owner volume order changed result')
    report['wall_seconds']=time.perf_counter()-started;report['process_peak_rss_kib']=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    report['limits']=['Different grid/native-mesh tool implementations; not an identical constitutive performance benchmark',
        'Grid projection preserves its quadrature, not proven physical volume; initial bump field is not exact distance',
        'Radial surface probes and voxel connectivity do not certify full topology or fabrication',
        'Full hand collider, coupled changing-object contact and physical force/acceptance are absent']
    (args.output/'report.json').write_text(json.dumps(report,indent=2)+'\n')


if __name__=='__main__':main()
