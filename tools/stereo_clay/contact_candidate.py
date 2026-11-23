"""Offline application-local contact transactions, explicit loss and clear rearm.

Inputs are declared metric collider gaps, not inferred physical force. The
caller owns perception quality and geometry; no UI click stream is emitted.
"""
from dataclasses import dataclass
import math
from stereo import add,sub,mul,dot,norm


def capsule_sphere(a,b,radius,center,sphere_radius):
    direction=sub(b,a);length2=dot(direction,direction)
    fraction=max(0.,min(1.,dot(sub(center,a),direction)/length2)) if length2 else 0.
    closest=add(a,mul(direction,fraction));distance=norm(sub(closest,center))
    return dict(gap_m=distance-radius-sphere_radius,segment_fraction=fraction,axis_point_m=closest)


def swept_sphere(start,end,radius,center,sphere_radius):
    """Exact linear moving sphere vs fixed sphere; not rotating capsule CCD."""
    relative=sub(start,center);direction=sub(end,start);total=radius+sphere_radius
    a=dot(direction,direction);b=2*dot(relative,direction);c=dot(relative,relative)-total*total
    minimum=capsule_sphere(start,end,radius,center,sphere_radius)
    if a<1e-20:
        return dict(hit=c<=0,entry_fraction=0. if c<=0 else None,**minimum)
    discriminant=b*b-4*a*c
    if discriminant<0:
        return dict(hit=False,entry_fraction=None,**minimum)
    root=math.sqrt(max(0.,discriminant))
    entry,exit_=(-b-root)/(2*a),(-b+root)/(2*a)
    hit=exit_>=0 and entry<=1
    return dict(hit=hit,entry_fraction=max(0.,entry) if hit else None,**minimum)


@dataclass(frozen=True)
class ContactPolicy:
    stale_us:int=150000
    clear_dwell_us:int=80000
    onset_dwell_us:int=40000
    clear_gap_m:float=.004
    onset_gap_m:float=-.001
    max_material_gap_us:int=100000


class ContactMachine:
    """One bilateral object transaction, individual contacts and exact cancel seam."""
    def __init__(self,policy=ContactPolicy()):
        self.policy=policy;self.states={};self.active=set();self.owners={}
        self.transaction=None;self.next_transaction=1
        self.last_now=None;self.watermark=None;self.last_source=None

    def cancel(self,reason):
        events=[]
        if self.transaction is not None:
            events.append(dict(phase='cancel',transaction=self.transaction,reason=reason,
                               contacts=sorted(self.active)))
        self.transaction=None;self.states={};self.active=set();self.owners={}
        return events

    def tick(self,now_us):
        if type(now_us) is not int or now_us<0:
            return self.cancel('malformed-watchdog-clock')
        if self.last_now is not None and now_us<self.last_now:
            return self.cancel('clock-regressed')
        self.last_now=now_us
        if self.last_source is not None and now_us-self.last_source>=self.policy.stale_us:
            return self.cancel('watchdog-source-stale')
        return []

    def continuity(self,now_us,source_us,valid):
        if any(self.owners.get(k) is not None and valid[k].get('owner_token')!=self.owners[k] for k in self.active&set(valid)):
            return self.cancel('active-contact-owner-changed'),True
        if self.active-set(valid):
            return self.cancel('active-contact-observation-lost'),True
        return [],False

    def observe(self,now_us,source_us,samples,mode='material'):
        if type(now_us) is not int or type(source_us) is not int or min(now_us,source_us)<0:
            return self.cancel('malformed-clock')
        previous_now=self.last_now
        events=self.tick(now_us)
        if (previous_now is not None and now_us<previous_now or source_us>now_us or
                now_us-source_us>=self.policy.stale_us or
                self.watermark is not None and source_us<=self.watermark):
            return events+self.cancel('source-clock-order-age')
        previous_source=self.watermark
        self.watermark=source_us;self.last_source=source_us
        if previous_source is not None and source_us-previous_source>self.policy.max_material_gap_us:
            return events+self.cancel('material-source-gap')
        if mode!='material':
            return events+self.cancel('ui-mode-exclusive')
        try:
            ids=[s['id'] for s in samples]
            if len(ids)!=len(set(ids)) or len(samples)>10:
                return events+self.cancel('malformed-duplicate-colliders')
            valid={s['id']:s for s in samples if s['quality'] and math.isfinite(s['gap_m'])
                   and len(s['position_m'])==3 and all(math.isfinite(v) for v in s['position_m'])}
        except (KeyError,TypeError,ValueError):
            return events+self.cancel('malformed-collider')
        continuity,freeze=self.continuity(now_us,source_us,valid)
        events+=continuity
        if freeze:return events
        for key in list(self.states):
            if key not in valid:del self.states[key]
        for key,sample in valid.items():
            state=self.states.setdefault(key,dict(armed=False,clear_since=None,clear_samples=0,pending_since=None))
            gap=sample['gap_m']
            if key in self.active:
                if gap>self.policy.clear_gap_m:
                    self.active.remove(key)
                    self.owners.pop(key,None)
                    events.append(dict(phase='end',transaction=self.transaction,contact=key))
                    state.update(armed=False,clear_since=source_us,clear_samples=1,pending_since=None)
                else:
                    events.append(dict(phase='update',transaction=self.transaction,contact=key,
                                       position_m=sample['position_m'],gap_m=gap))
            elif not state['armed']:
                if gap>self.policy.clear_gap_m:
                    if state['clear_since'] is None:state['clear_since']=source_us
                    state['clear_samples']+=1
                    state['armed']=state['clear_samples']>=3 and source_us-state['clear_since']>=self.policy.clear_dwell_us
                else:state.update(clear_since=None,clear_samples=0,pending_since=None)
            elif gap<=self.policy.onset_gap_m:
                if state['pending_since'] is None:state['pending_since']=source_us
                if source_us-state['pending_since']>=self.policy.onset_dwell_us:
                    if self.transaction is None:
                        self.transaction=self.next_transaction;self.next_transaction+=1
                        events.append(dict(phase='begin',transaction=self.transaction))
                    self.active.add(key)
                    self.owners[key]=sample.get('owner_token')
                    events.append(dict(phase='start',transaction=self.transaction,contact=key,
                                       position_m=sample['position_m'],gap_m=gap))
            else:state['pending_since']=None
        if self.transaction is not None and not self.active:
            events.append(dict(phase='commit',transaction=self.transaction))
            self.transaction=None
        return events


class PausableContactMachine(ContactMachine):
    """Optional whole-transaction freeze; no prediction or missing-path edits.

    Owner tokens must be supplied by the caller's qualified association epoch.
    Fixtures can exercise this contract, not establish real owner correctness.
    """
    def __init__(self,policy=ContactPolicy(),grace_us=80000,max_reacquire_jump_m=.015):
        super().__init__(policy)
        if type(grace_us) is not int or not 0<grace_us<=100000:raise ValueError('Grace bound')
        if not 0<max_reacquire_jump_m<=.03:raise ValueError('Reacquisition bound')
        self.grace_us=grace_us;self.max_reacquire_jump_m=max_reacquire_jump_m
        self.paused_since=None;self.last_good={}

    def cancel(self,reason):
        events=super().cancel(reason);self.paused_since=None;self.last_good={}
        return events

    def tick(self,now_us):
        events=super().tick(now_us)
        if self.paused_since is not None and now_us-self.paused_since>=self.grace_us:
            events+=self.cancel('pause-deadline-expired')
        return events

    def continuity(self,now_us,source_us,valid):
        for key in self.active&set(valid):
            if valid[key]['owner_token']!=self.last_good[key]['owner_token']:
                return self.cancel('active-contact-owner-changed'),True
        if self.active-set(valid):
            if self.paused_since is None:
                self.paused_since=now_us
                return [dict(phase='pause',transaction=self.transaction,contacts=sorted(self.active),
                    reason='active-contact-observation-lost',deadline_us=now_us+self.grace_us)],True
            return [],True
        if self.paused_since is not None:
            if any(math.dist(valid[k]['position_m'],self.last_good[k]['position_m'])>self.max_reacquire_jump_m for k in self.active):
                return self.cancel('reacquisition-position-jump'),True
            self.paused_since=None
            return [dict(phase='resume',transaction=self.transaction,contacts=sorted(self.active),
                samples=[valid[k] for k in sorted(self.active)],source_us=source_us,
                meaning='Rebase positions/grips; this observation performs no material update')],True
        return [],False

    def observe(self,now_us,source_us,samples,mode='material'):
        try:
            if any(s.get('quality') and (not isinstance(s.get('owner_token'),str) or not 0<len(s['owner_token'])<=128) for s in samples):
                return self.cancel('unverified-contact-owner')
        except (TypeError,AttributeError):return self.cancel('malformed-collider')
        events=super().observe(now_us,source_us,samples,mode)
        if self.paused_since is None:
            available={s['id']:s for s in samples if s.get('quality')} if self.active else {}
            self.last_good={k:dict(owner_token=available[k]['owner_token'],position_m=list(available[k]['position_m']))
                for k in self.active if k in available}
        return events
