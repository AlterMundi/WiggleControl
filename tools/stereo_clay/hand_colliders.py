"""Oracle-skin and deliberately approximate capsule controls, in metres.

The wrist cap is used ONLY for exterior classification/normal orientation. The
distance reference retains the original unmodified open skin triangles. Neither
watertightness nor parity certifies human anatomy or absence of self-intersection.
"""
import math
import numpy as np
import bpy  # Supplies the pinned mathutils implementation; opens no scene/sensor.
from mathutils import Vector
from mathutils.bvhtree import BVHTree

FINGER_SEGMENTS=[(base+i,base+i+1) for base in [1,5,9,13,17] for i in [0,1,2]]
PALM_SEGMENTS=[(0,1),(0,5),(0,9),(0,13),(0,17),(5,9),(9,13),(13,17),(5,17)]


def skin_geometry(vertices,triangles):
    vertices=np.asarray(vertices,dtype=float);triangles=np.asarray(triangles,dtype=np.int32)
    if not np.isfinite(vertices).all() or triangles.min()<0 or triangles.max()>=len(vertices):
        raise ValueError('Invalid skin arrays')
    edges={}
    for triangle in triangles:
        for a,b in zip(triangle,np.roll(triangle,-1)):
            key=tuple(sorted((int(a),int(b))))
            edges.setdefault(key,[]).append((int(a),int(b)))
    if any(len(e)>2 for e in edges.values()):raise ValueError('Nonmanifold skin edge')
    boundary=[e[0] for e in edges.values() if len(e)==1]
    if not boundary:raise ValueError('This control expects the original open wrist')
    adjacency={}
    for a,b in boundary:
        adjacency.setdefault(a,set()).add(b);adjacency.setdefault(b,set()).add(a)
    if any(len(v)!=2 for v in adjacency.values()):raise ValueError('Wrist boundary is not a simple loop')
    seen=set();pending=[next(iter(adjacency))]
    while pending:
        a=pending.pop()
        if a in seen:continue
        seen.add(a);pending.extend(adjacency[a]-seen)
    if len(seen)!=len(adjacency):raise ValueError('Multiple wrist holes cannot use one fan')
    boundary_ids=np.asarray(sorted(seen));cap_center=vertices[boundary_ids].mean(axis=0)
    cap_index=len(vertices)
    complete_vertices=np.concatenate([vertices,cap_center[None,:]])
    complete_triangles=np.concatenate([triangles,np.asarray([(b,a,cap_index) for a,b in boundary],dtype=np.int32)])
    pts=complete_vertices[complete_triangles]
    volume=np.einsum('ij,ij->i',pts[:,0],np.cross(pts[:,1],pts[:,2])).sum()/6
    if abs(volume)<1e-9:raise ValueError('Degenerate closed-hand control')
    if volume<0:
        complete_triangles=complete_triangles[:,[0,2,1]]
        triangles=triangles[:,[0,2,1]]
    pts=vertices[triangles];face_normals=np.cross(pts[:,1]-pts[:,0],pts[:,2]-pts[:,0])
    if np.any(np.linalg.norm(face_normals,axis=1)<1e-14):raise ValueError('Degenerate reference skin face')
    normals=np.zeros_like(vertices)
    for i in range(3):np.add.at(normals,triangles[:,i],face_normals)
    lengths=np.linalg.norm(normals,axis=1)
    if np.any(lengths<1e-12):raise ValueError('Undefined reference vertex normal')
    normals/=lengths[:,None]
    return dict(vertices=vertices,triangles=triangles,vertex_normals=normals,boundary_ids=boundary_ids,
        skin_bvh=BVHTree.FromPolygons(vertices.tolist(),triangles.tolist(),all_triangles=True),
        closed_bvh=BVHTree.FromPolygons(complete_vertices.tolist(),complete_triangles.tolist(),all_triangles=True),
        cap=dict(boundary_vertices=len(boundary_ids),cap_triangles=len(boundary),closed_volume_m3=abs(float(volume)),
                 purpose='Exterior parity/normal orientation only; never substituted for retained skin distance truth'))


def exterior_parity(geometry,point):
    results=[]
    for direction in [(1,.123,.217),(-.231,1,.143),(.177,-.327,1)]:
        direction=Vector(direction).normalized();origin=Vector(point);hits=0
        for _ in range(128):
            location,_,_,_=geometry['closed_bvh'].ray_cast(origin,direction,10)
            if location is None:break
            hits+=1;origin=location+direction*1e-6
        else:return None
        results.append(hits%2==0)
    return results[0] if all(r==results[0] for r in results) else None


def capsule_queries(centers,radii,points,finger_radius_m,palm_radius_m=None):
    centers=np.asarray(centers,dtype=float);radii=np.asarray(radii,dtype=float)
    points=np.asarray(points,dtype=float)
    if points.shape!=(21,3) or not np.isfinite(points).all():raise ValueError('All21 finite metric points required')
    result=np.full(len(centers),np.inf)
    segments=[(a,b,finger_radius_m) for a,b in FINGER_SEGMENTS]
    if palm_radius_m is not None:segments += [(a,b,palm_radius_m) for a,b in PALM_SEGMENTS]
    for a,b,radius in segments:
        direction=points[b]-points[a];length2=float(direction@direction)
        fraction=np.clip((centers-points[a])@direction/length2,0,1) if length2>1e-20 else np.zeros(len(centers))
        axis=points[a]+fraction[:,None]*direction
        result=np.minimum(result,np.linalg.norm(centers-axis,axis=1)-radius-radii)
    return result


def query_probes(geometry,hand):
    vertices=geometry['vertices'];low=vertices.min(axis=0);high=vertices.max(axis=0)
    centers=[];radii=[];groups=[]
    offsets=[-.005,-.003,-.001,0,.001,.003,.005]
    # Exterior AABB-face controls cannot have their centers inside this hand.
    for axis in range(3):
        others=[i for i in range(3) if i!=axis]
        for sign in [-1,1]:
            for u in [.2,.5,.8]:
                for v in [.2,.5,.8]:
                    for radius in [.01,.025,.06]:
                        for gap in offsets:
                            center=(low+high)/2
                            center[others[0]]=low[others[0]]+u*(high[others[0]]-low[others[0]])
                            center[others[1]]=low[others[1]]+v*(high[others[1]]-low[others[1]])
                            center[axis]=(low[axis] if sign<0 else high[axis])+sign*(radius+gap)
                            centers.append(center);radii.append(radius);groups.append('exterior-box-face')
    # These include curled fingertips and palm neighborhoods missed by a box face.
    anchors=[int(a['vertex']) for a in hand['anchors'].values()]
    points=np.asarray(hand['world_m'])
    for joint in [0,9]:
        anchors.append(int(np.argmin(np.linalg.norm(vertices-points[joint],axis=1))))
    palm=np.mean(points[[5,9,13,17]],axis=0)
    anchors.append(int(np.argmin(np.linalg.norm(vertices-palm,axis=1))))
    unknown=inside=0
    for vertex in anchors:
        for radius in [.01,.025,.06]:
            for gap in offsets:
                center=vertices[vertex]+geometry['vertex_normals'][vertex]*(radius+gap)
                exterior=exterior_parity(geometry,center)
                if exterior is None:unknown+=1;continue
                if not exterior:inside+=1;continue
                centers.append(center);radii.append(radius);groups.append('skin-normal-finger-palm')
    return np.asarray(centers),np.asarray(radii),groups,dict(unknown_exterior_parity=unknown,inside_centers_excluded=inside)
