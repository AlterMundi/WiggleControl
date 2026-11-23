"""Offline image-only stereo/temporal candidates, never calibrated confidence.

This is a research adapter for application-local 3D observations, not a replacement
for WiggleControl's Rust OS-input tracker. Reference geometry is not an input.
"""
from dataclasses import dataclass
import itertools
import math
from stereo import triangulate, sub, norm, dot
from score_stereo import image_only_pairs

PALM=(0,5,9,13,17)


@dataclass(frozen=True)
class Policy:
    residual_640px:float=2.
    noise_radius_mm:float=10.
    assumed_sigma_640px:float=.5
    stale_us:int=150000
    max_skew_us:int=20000
    temporal_margin_m:float=.02
    max_palm_speed_m_s:float=2.
    temporal_slack_m:float=.03


def point_candidate(cameras,pixels,policy):
    if (len(pixels)!=2 or any(p is None or len(p)!=2 or
            any(not math.isfinite(v) for v in p) for p in pixels)):
        return dict(position_m=None,reason='missing-nonfinite-image-point',raw=dict(valid=False),noise_radius_mm=None)
    raw=triangulate(cameras[0],pixels[0],cameras[1],pixels[1])
    if not raw['valid']:
        return dict(position_m=None,reason=raw['reason'],raw=raw,noise_radius_mm=None)
    normalized_residual=raw['reprojection_px']*640/cameras[0].width
    # Finite-difference propagation of an explicitly assumed independent pixel
    # noise model. Model bias, calibration and unseen anatomy are not included.
    trace_variance=0.
    for view in [0,1]:
        step=policy.assumed_sigma_640px*cameras[view].width/640
        for axis in [0,1]:
            extremes=[]
            for sign in [-1,1]:
                perturbed=[list(p) for p in pixels]
                perturbed[view][axis]+=step*sign
                estimate=triangulate(cameras[0],perturbed[0],cameras[1],perturbed[1])
                if not estimate['valid']:
                    return dict(position_m=None,reason='noise-model-degenerate',raw=raw,noise_radius_mm=None)
                extremes.append(estimate['point_m'])
            difference=sub(extremes[1],extremes[0])
            trace_variance+=dot(difference,difference)/4
    radius=2.8*math.sqrt(trace_variance)*1000
    reason=('point-reprojection' if normalized_residual>policy.residual_640px else
            'linearized-noise-radius' if radius>policy.noise_radius_mm else None)
    return dict(position_m=raw['point_m'] if reason is None else None,reason=reason,raw=raw,
                normalized_reprojection_640px=normalized_residual,noise_radius_mm=radius,
                interpretation='Geometric candidate only; not measured visibility or calibrated probability')


class Tracker:
    """At most two provisional 3D palm owners; no hidden-point prediction."""
    def __init__(self,policy=Policy()):
        self.policy=policy
        self.tracks={}
        self.next_id=1
        self.last_source=None
        self.last_now=None

    def unknown(self,reason,source_us):
        self.tracks={}
        return dict(source_us=source_us,tracks=[],unknown_reason=reason)

    def observe(self,cameras,pixels,exposure_us,now_us):
        if (len(exposure_us)!=2 or any(type(t) is not int or t<0 for t in exposure_us)
                or type(now_us) is not int or now_us<0):
            return self.unknown('malformed-clock',None)
        source_us=max(exposure_us)
        if len(pixels)!=2 or any(len(view)>2 or any(len(h)!=21 for h in view) for view in pixels):
            return self.unknown('malformed-image-observation',source_us)
        if (self.last_now is not None and now_us<self.last_now or
                self.last_source is not None and source_us<=self.last_source or
                max(exposure_us)>now_us or now_us-min(exposure_us)>=self.policy.stale_us or
                max(exposure_us)-min(exposure_us)>self.policy.max_skew_us):
            return self.unknown('clock-age-skew-order',source_us)
        if self.last_source is not None and source_us-self.last_source>=self.policy.stale_us:
            self.tracks={}
        self.last_now=now_us;self.last_source=source_us
        association=image_only_pairs(cameras,pixels,True)
        if not association['pairs']:
            return self.unknown('stereo-'+str(association['reason']),source_us)
        new=[]
        for a,b in association['pairs']:
            points=[point_candidate(cameras,[pixels[0][a][j],pixels[1][b][j]],self.policy) for j in range(21)]
            if any(points[j]['position_m'] is None for j in PALM):
                continue
            center=tuple(sum(points[j]['position_m'][axis] for j in PALM)/len(PALM) for axis in range(3))
            new.append(dict(detection_indices=[a,b],palm_center_m=center,points=points))
        if not new:
            return self.unknown('no-usable-palm-candidate',source_us)
        old=list(self.tracks.values())
        choices=[None]+list(range(len(old)))
        assignments=[]
        for selected in itertools.product(choices,repeat=len(new)):
            used=[x for x in selected if x is not None]
            if len(set(used))!=len(used):continue
            cost=0.;valid=True
            for hand,previous in zip(new,selected):
                if previous is None:continue
                previous=old[previous]
                dt=(source_us-previous['source_us'])/1e6
                distance=norm(sub(hand['palm_center_m'],previous['palm_center_m']))
                if distance>self.policy.temporal_slack_m+self.policy.max_palm_speed_m_s*dt:
                    valid=False;break
                cost+=distance
            if valid:assignments.append((-len(used),cost,selected))
        assignments.sort(key=lambda v:(v[0],v[1]))
        best=assignments[0]
        if (best[0]<0 and len(assignments)>1 and assignments[1][0]==best[0]
                and assignments[1][1]-best[1]<=self.policy.temporal_margin_m):
            return self.unknown('temporal-assignment-ambiguous',source_us)
        for hand,previous in zip(new,best[2]):
            if previous is None:
                hand['id']=self.next_id;self.next_id+=1
            else:hand['id']=old[previous]['id']
            hand['source_us']=source_us
        self.tracks={h['id']:h for h in new}
        return dict(source_us=source_us,tracks=new,unknown_reason=None,
                    stereo_cost=association['best_cost'],stereo_margin=association['margin'])
