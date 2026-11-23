"""Diagnostic renders from actual mesh probe exports; no fabricated geometry."""
import argparse
import gzip
import hashlib
import json
from pathlib import Path
import time
import bpy
import numpy as np
from mathutils import Vector


def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();args.output.mkdir(mode=0o700)
    report=json.loads((args.run/'report.json').read_text())
    index_file=args.run/report['indexExport']['file']
    assert sha(index_file)==report['indexExport']['sha256']
    indices=np.frombuffer(gzip.decompress(index_file.read_bytes()),dtype='<u4').reshape(-1,3)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene=bpy.context.scene
    scene.render.engine='CYCLES';scene.cycles.device='CPU';scene.cycles.samples=24;scene.cycles.seed=0
    scene.render.threads_mode='FIXED';scene.render.threads=2
    scene.render.resolution_x=scene.render.resolution_y=640;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.view_settings.view_transform='Standard'
    world=bpy.data.worlds.new('DiagnosticWorld');world.use_nodes=True
    world.node_tree.nodes['Background'].inputs[0].default_value=(.15,.16,.19,1)
    world.node_tree.nodes['Background'].inputs[1].default_value=.6;scene.world=world
    material=bpy.data.materials.new('Clay');material.use_nodes=True
    material.node_tree.nodes['Principled BSDF'].inputs['Base Color'].default_value=(.55,.25,.17,1)
    material.node_tree.nodes['Principled BSDF'].inputs['Roughness'].default_value=.6
    data=bpy.data.cameras.new('FixedReviewCamera');camera=bpy.data.objects.new('FixedReviewCamera',data)
    scene.collection.objects.link(camera);camera.location=(.29,-.29,.23)
    camera.rotation_euler=(-camera.location).to_track_quat('-Z','Y').to_euler()
    data.type='ORTHO';data.ortho_scale=.22;data.clip_start=.001;scene.camera=camera
    light_data=bpy.data.lights.new('Key','AREA');light_data.energy=12;light_data.size=.3
    light=bpy.data.objects.new('Key',light_data);scene.collection.objects.link(light)
    light.location=(.3,-.2,.35);light.rotation_euler=(-light.location).to_track_quat('-Z','Y').to_euler()
    selected=['ideal-bilateral-loss','ideal-press','ideal-smooth','ideal-pinch','ideal-pull','ideal-squeeze']
    manifest=dict(schema='vrsculpt2cam.mesh-review/v1',run_sha256=sha(args.run/'report.json'),
                  code_sha256=sha(Path(__file__)),blender=bpy.app.version_string,
                  source='Actual exported final local-mm meshes; bilateral-loss equals the restored source baseline',
                  transform='Source local millimetres times object scale2 times0.001 => Blender world metres',
                  camera_world_matrix=None,images=[],limits='Diagnostic images; not physical clay or visual acceptance')
    for name in selected:
        case=next(c for c in report['cases'] if c['name']==name);file=args.run/case['export']['file']
        assert sha(file)==case['export']['sha256']
        raw=gzip.decompress(file.read_bytes())
        assert hashlib.sha256(raw).hexdigest()==case['finalHash']
        vertices=np.frombuffer(raw,dtype='<f4').reshape(-1,3).astype(np.float64)*.002
        data=bpy.data.meshes.new(name);data.from_pydata(vertices.tolist(),[],indices.tolist());data.update()
        obj=bpy.data.objects.new(name,data);scene.collection.objects.link(obj);obj.data.materials.append(material)
        for polygon in data.polygons:polygon.use_smooth=True
        scene.render.filepath=str((args.output/(name+'.png')).resolve())
        before=time.perf_counter();bpy.ops.render.render(write_still=True)
        image_path=Path(scene.render.filepath)
        manifest['images'].append(dict(case=name,file=image_path.name,sha256=sha(image_path),
                                       render_wall_ms=(time.perf_counter()-before)*1000))
        bpy.data.objects.remove(obj,do_unlink=True);bpy.data.meshes.remove(data)
    manifest['camera_world_matrix']=list(map(list,camera.matrix_world))
    (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
    print(json.dumps(dict(images=len(manifest['images']),input_hash=manifest['run_sha256'])))


if __name__=='__main__':main()
