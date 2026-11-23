"""Finite JSONL adapter to the actual Python contact candidate, not OS input."""
import json
import sys
import time
from contact_candidate import ContactMachine,PausableContactMachine
from perception_candidate import Tracker,Policy
from stereo import Camera,triangulate


def main():
    if len(sys.argv)!=2 or sys.argv[1] not in ['cancel','pause']:raise ValueError('Expected cancel/pause')
    m=PausableContactMachine() if sys.argv[1]=='pause' else ContactMachine()
    tracker=Tracker();cameras=None
    for index,line in enumerate(sys.stdin):
        if index>=1024 or len(line.encode())>16384:raise ValueError('Finite bridge bound')
        r=json.loads(line);kind=r['type'];extra={}
        if kind=='configure-perception':
            if cameras is not None or len(r['cameras'])!=2:raise ValueError('One two-camera configuration per child')
            cameras=[Camera(**{k:v for k,v in c.items() if k in Camera.__dataclass_fields__}) for c in r['cameras']]
            center=triangulate(cameras[0],(cameras[0].cx,cameras[0].cy),cameras[1],(cameras[1].cx,cameras[1].cy))
            if not center['valid']:raise ValueError('No configured principal-ray scene center')
            extra['scene_center_m']=center['point_m']
            events=[]
        elif kind=='perceive':
            if cameras is None:raise ValueError('Unconfigured cameras')
            begin=time.perf_counter();observation=tracker.observe(cameras,r['pixels'],r['exposure_us'],r['now_us'])
            print(json.dumps(dict(id=r['id'],observation=observation,compute_ms=(time.perf_counter()-begin)*1000),allow_nan=False),flush=True)
            continue
        elif kind=='observe':
            if any(s.get('quality') and (not isinstance(s.get('owner_token'),str) or not s['owner_token']) for s in r['samples']):
                events=m.cancel('unverified-contact-owner')
            else:events=m.observe(r['now_us'],r['source_us'],r['samples'],r.get('mode','material'))
        elif kind=='tick':
            events=m.tick(r['now_us'])
            if tracker.last_source is not None and r['now_us']-tracker.last_source>=tracker.policy.stale_us:tracker.tracks={}
        elif kind=='close':events=m.cancel('bridge-closed')
        else:raise ValueError('Unknown request')
        print(json.dumps(dict(id=r['id'],events=events,active=sorted(m.active),transaction=m.transaction,
            paused=getattr(m,'paused_since',None) is not None,**extra),allow_nan=False),flush=True)
        if kind=='close':return
    if m.transaction is not None:raise ValueError('EOF with open transaction')


if __name__=='__main__':main()
