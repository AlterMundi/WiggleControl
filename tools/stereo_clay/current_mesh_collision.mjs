// Narrow local contact query; not a signed-distance volume or general CCD.
export function currentMeshSphere(mesh,positionM,radiusM,THREE){
  if(!positionM.every(Number.isFinite)||!(radiusM>0))throw Error('Invalid collider');
  const scale=mesh.scale.x;if(scale!==mesh.scale.y||scale!==mesh.scale.z)throw Error('Uniform mesh scale required');
  const local=new THREE.Vector3(...positionM).multiplyScalar(1000/scale);
  const hit=mesh.geometry.boundsTree.closestPointToPoint(local,{});
  if(!hit)throw Error('No surface');
  const p=mesh.geometry.attributes.position,ix=mesh.geometry.index.array,f=hit.faceIndex*3;
  const a=new THREE.Vector3().fromBufferAttribute(p,ix[f]),b=new THREE.Vector3().fromBufferAttribute(p,ix[f+1]),c=new THREE.Vector3().fromBufferAttribute(p,ix[f+2]);
  const normal=b.sub(a).cross(c.sub(a)).normalize(),direction=local.clone().sub(hit.point);
  const signed=direction.dot(normal)>=0?hit.distance:-hit.distance;
  return {gap_m:signed*scale/1000-radiusM,nearest_m:hit.point.toArray().map(v=>v*scale/1000),
    outward_normal:normal.toArray(),face:hit.faceIndex,scope:'Local nearest outward triangle; no global inside/self-intersection certification'};
}
