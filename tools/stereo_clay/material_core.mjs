// Exact response functions extracted from replay_clay at8437f21.
// Native brush/BVH modules are supplied by the owning app; no Node/browser globals.
export function createMaterialResponse(THREE,geometry){
  const {applyBrush,candidates,refreshGeometry}=geometry;
function volume(mesh){
  const p=mesh.geometry.attributes.position.array,ix=mesh.geometry.index.array;let sum=0;
  for(let f=0;f<ix.length;f+=3){const a=ix[f]*3,b=ix[f+1]*3,c=ix[f+2]*3;
    sum+=p[a]*(p[b+1]*p[c+2]-p[b+2]*p[c+1])+p[a+1]*(p[b+2]*p[c]-p[b]*p[c+2])+p[a+2]*(p[b]*p[c+1]-p[b+1]*p[c]);}
  return sum/6*mesh.scale.x**3;
}


function applyFrame(mesh,operations,tool,grips,targetVolume,preserveVolume,seconds){
  const p=mesh.geometry.attributes.position.array,proposals=new Map(),scale=mesh.scale.x;
  if(seconds===0&&tool!=='pull')return 0;
  // Every owner proposes from the same pre-frame surface; deterministic IDs only
  // set summation order. Opposing proposals share one clamped displacement.
  for(const op of [...operations].sort((a,b)=>a.contact.localeCompare(b.contact))){
    const gain=op.gain??1;if(gain<=0)continue;
    const position=new THREE.Vector3(...op.localMm);
    const hit=mesh.geometry.boundsTree.closestPointToPoint(position,{});
    if(!hit)continue;
    const center=hit.point.clone(),normal=center.clone().normalize(),radius=(op.radiusWorldMm??14)/scale;
    const before=new Map();
    if(tool==='pull'){
      let grip=grips.get(op.contact);
      if(!grip){grip={position:position.clone(),weights:candidates(mesh,center,radius,false)};grips.set(op.contact,grip);}
      const delta=position.clone().sub(grip.position);grip.position.copy(position);if(gain!==1)delta.multiplyScalar(gain);
      if(seconds===0||delta.lengthSq()===0)continue;
      for(const [index,{weight}] of grip.weights){
        const at=index*3;before.set(index,[p[at],p[at+1],p[at+2]]);
        p[at]+=delta.x*weight;p[at+1]+=delta.y*weight;p[at+2]+=delta.z*weight;
      }
    }else{
      const kind=tool==='smooth'?'smooth':tool==='pinch'?'pinch':'clay';
      applyBrush(mesh,center,normal,{kind,radius,strength:.35*seconds/.05*gain,invert:['press','squeeze'].includes(tool),symmetry:false},before);
    }
    for(const [index,original] of before){
      const at=index*3,d=proposals.get(index)||[0,0,0];
      for(let axis=0;axis<3;axis++){d[axis]+=p[at+axis]-original[axis];p[at+axis]=original[axis];}
      proposals.set(index,d);
    }
    if(before.size)refreshGeometry(mesh,before.keys());
  }
  for(const [index,delta] of proposals){
    const magnitude=Math.hypot(...delta),cap=.25*seconds/.05,factor=magnitude>cap?cap/magnitude:1;
    for(let axis=0;axis<3;axis++)p[index*3+axis]+=delta[axis]*factor;
  }
  if(proposals.size)refreshGeometry(mesh,proposals.keys());
  if(preserveVolume&&proposals.size){
    const current=volume(mesh);if(!(current>0))throw Error('Nonpositive volume');
    const correction=Math.cbrt(targetVolume/current);
    if(Math.abs(correction-1)>.02)throw Error('Volume correction exceeds per-frame2% bound');
    for(let i=0;i<p.length;i++)p[i]*=correction;
    refreshGeometry(mesh);
  }
  return proposals.size;
}

  return {volume,applyFrame};
}
