"""Additional selected-skin checks for new research poses, not anatomy certification."""
import itertools
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'synthetic'))
from skin_clearance import collision_object,surface_distance


def selected_patch(mesh,graph,names):
    evaluated=mesh.evaluated_get(graph);data=evaluated.data;data.calc_loop_triangles()
    groups={g.index for g in mesh.vertex_groups if g.name in names}
    if len(groups)!=len(names):raise ValueError('Missing expected skin groups')
    selected={v.index for v in data.vertices if sum(g.weight for g in v.groups if g.group in groups)>=.5}
    faces=[tuple(t.vertices) for t in data.loop_triangles if all(i in selected for i in t.vertices)]
    indices=sorted({i for face in faces for i in face});lookup={v:i for i,v in enumerate(indices)}
    vertices=[list(evaluated.matrix_world@data.vertices[i].co) for i in indices]
    triangles=[[lookup[i] for i in face] for face in faces]
    return collision_object(vertices,triangles),dict(groups=names,vertices=len(vertices),triangles=len(triangles))


def selected_self_checks(mesh,graph):
    patches={};metadata={}
    for finger in ['thumb','index','middle','ring','pinky']:
        patches[finger],metadata[finger]=selected_patch(mesh,graph,[f'r_{finger}3',f'r_{finger}_null'])
    proximal,proximal_metadata=selected_patch(mesh,graph,['r_wrist'])
    checks=[]
    for a,b in itertools.combinations(patches,2):checks.append(dict(patches=[a,b],**surface_distance(patches[a],patches[b])))
    for name,patch in patches.items():checks.append(dict(patches=[name,'wrist-weighted-proximal'],**surface_distance(patch,proximal)))
    if any(c['surface_intersection'] for c in checks):raise ValueError('New pose has selected nonadjacent skin intersection')
    return dict(patches=metadata,proximal_patch=proximal_metadata,checks=checks,
                limits='Selected distal/proximal patches only; not whole-hand self-intersection, certified joint limits or human acceptance')
