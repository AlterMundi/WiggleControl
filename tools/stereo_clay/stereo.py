"""Dependency-free calibrated ray controls, not hand perception or force sensing.

World/camera coordinates are right-handed x right, y down, z forward, in metres.
The nominal monitor plane is z=0. Pixels are unmirrored, origin top left.
Python is used for offline numerical experiments alongside the owning renderer;
this does not replace WiggleControl's preferred Rust interaction runtime.
"""
from dataclasses import dataclass, asdict
import math


def add(a,b):return tuple(x+y for x,y in zip(a,b))
def sub(a,b):return tuple(x-y for x,y in zip(a,b))
def mul(a,s):return tuple(x*s for x in a)
def dot(a,b):return sum(x*y for x,y in zip(a,b))
def cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def norm(a):return math.sqrt(dot(a,a))
def unit(a):
    n=norm(a)
    if not math.isfinite(n) or n<1e-12:raise ValueError('Degenerate/nonfinite direction')
    return mul(a,1/n)


@dataclass(frozen=True)
class Camera:
    center_m:tuple
    rotation:tuple  # World -> camera, row-major.
    width:int=1920
    height:int=1080
    fx:float=1359.
    fy:float=1359.
    cx:float=960.
    cy:float=540.
    k1:float=0.

    @classmethod
    def look_at(cls,center,target,width=1920,height=1080,diagonal_fov_degrees=78.,k1=0.):
        forward=unit(sub(target,center));right=unit(cross((0.,1.,0.),forward));down=cross(forward,right)
        focal=.5*math.hypot(width,height)/math.tan(math.radians(diagonal_fov_degrees/2))
        return cls(tuple(center),(right,down,forward),width,height,focal,focal,width/2,height/2,k1)

    def project(self,point):
        local=tuple(dot(row,sub(point,self.center_m)) for row in self.rotation)
        if local[2]<=0:return None
        x,y=local[0]/local[2],local[1]/local[2];radial=1+self.k1*(x*x+y*y)
        return (self.fx*x*radial+self.cx,self.fy*y*radial+self.cy)

    def in_frame(self,pixel):
        return pixel is not None and 0<=pixel[0]<self.width and 0<=pixel[1]<self.height

    def ray(self,pixel):
        xd,yd=(pixel[0]-self.cx)/self.fx,(pixel[1]-self.cy)/self.fy;x,y=xd,yd
        for _ in range(20):
            factor=1+self.k1*(x*x+y*y)
            if factor<=0:raise ValueError('Noninvertible declared radial model')
            x,y=xd/factor,yd/factor
        direction=unit(tuple(sum(self.rotation[j][i]*v for j,v in enumerate((x,y,1.))) for i in range(3)))
        return self.center_m,direction

    def matrix_record(self):
        k=((self.fx,0.,self.cx),(0.,self.fy,self.cy),(0.,0.,1.))
        rt=tuple(tuple(row)+(-dot(row,self.center_m),) for row in self.rotation)
        projection=[[sum(k[i][j]*rt[j][col] for j in range(3)) for col in range(4)] for i in range(3)]
        return {**asdict(self),'units':'metres/pixels','K':k,'world_to_camera_Rt':rt,'P':projection,'distortion_model':'radial k1 only'}


def triangulate(first,p1,second,p2,min_angle_degrees=.25):
    if p1 is None or p2 is None:return {'valid':False,'reason':'missing-view'}
    c1,d1=first.ray(p1);c2,d2=second.ray(p2);b=dot(d1,d2)
    angle=math.degrees(math.acos(max(-1.,min(1.,abs(b)))))
    denominator=1-b*b
    if denominator<1e-12 or angle<min_angle_degrees:return {'valid':False,'reason':'weak-triangulation-angle','angle_degrees':angle}
    offset=sub(c1,c2);d,e=dot(d1,offset),dot(d2,offset)
    t1,t2=(b*e-d)/denominator,(e-b*d)/denominator
    if t1<=0 or t2<=0:return {'valid':False,'reason':'behind-camera','angle_degrees':angle}
    a,z=add(c1,mul(d1,t1)),add(c2,mul(d2,t2));point=mul(add(a,z),.5)
    residual=max(norm(sub(first.project(point),p1)),norm(sub(second.project(point),p2)))
    return {'valid':True,'point_m':point,'ray_separation_m':norm(sub(a,z)),'angle_degrees':angle,'reprojection_px':residual}


def fixed_depth_plane(camera,pixel,z_m):
    if pixel is None:return None
    center,direction=camera.ray(pixel)
    if abs(direction[2])<1e-12:return None
    distance=(z_m-center[2])/direction[2]
    return add(center,mul(direction,distance)) if distance>0 else None


def rotated(camera,yaw_degrees=0.,translation_m=(0.,0.,0.),focal_relative_error=0.,k1=None):
    """A deliberately incorrect reconstruction calibration; true camera untouched."""
    from dataclasses import replace
    a=math.radians(yaw_degrees);turn=((math.cos(a),0.,math.sin(a)),(0.,1.,0.),(-math.sin(a),0.,math.cos(a)))
    rotation=tuple(tuple(sum(turn[i][k]*camera.rotation[k][j] for k in range(3)) for j in range(3)) for i in range(3))
    return replace(camera,center_m=add(camera.center_m,translation_m),rotation=rotation,fx=camera.fx*(1+focal_relative_error),fy=camera.fy*(1+focal_relative_error),k1=camera.k1 if k1 is None else k1)
