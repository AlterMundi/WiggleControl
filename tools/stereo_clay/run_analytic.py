"""Finite stereo controls with oracle point correspondence; no image detector.

Outputs bind every case to matrices, timestamps, code, random seed and raw rows.
Only completed hash-verified cases are resumed. Partial cases are preserved and
require explicit reconciliation. This layer cannot qualify hand anatomy/contact.
"""
import argparse,csv,gzip,hashlib,json,math,os,random,resource,statistics,time
from pathlib import Path
from stereo import Camera,triangulate,fixed_depth_plane,rotated,norm,sub,add,mul,unit

ROOT=Path(__file__).resolve().parent
def digest(data):return hashlib.sha256(data).hexdigest()
def canonical(data):return json.dumps(data,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def atomic(file,value):
    temp=file.with_suffix(file.suffix+'.pending');temp.write_bytes(canonical(value)+b'\n');os.replace(temp,file)
def stats(values):
    if not values:return {'n':0,'p50':None,'p95':None,'max':None}
    v=sorted(values);return {'n':len(v),'p50':statistics.median(v),'p95':v[math.ceil(.95*len(v))-1],'max':v[-1]}

def point(t,hand,depth,speed,static):
    side=-1 if hand==0 else 1
    if static:gap=.015
    elif t<.5:gap=.02
    elif t<1.5:gap=.02-.04*(t-.5)
    elif t<2.5:gap=-.02
    elif t<3.5:gap=-.02+.04*(t-2.5)
    else:gap=.02
    direction=unit((side,.25*math.sin(speed*t*2*math.pi/3) if not static else .12,.45+.15*math.sin(speed*t*2*math.pi/4) if not static else .45))
    return add((0.,0.,depth),mul(direction,.08+gap)),gap

def camera_pair(cfg):
    vertical=cfg['horizontal_baseline_m']*9/16 if cfg['layout']=='diagonal' else 0.
    a=Camera.look_at((-cfg['horizontal_baseline_m']/2,-vertical/2,0.),(0.,0.,cfg['distance_m']),cfg['width'],cfg['height'],k1=cfg['true_k1'])
    b=Camera.look_at((cfg['horizontal_baseline_m']/2,vertical/2,0.),(0.,0.,cfg['distance_m']),cfg['width'],cfg['height'],k1=cfg['true_k1'])
    return a,b

def case(cfg,directory):
    rng=random.Random(cfg['seed']);true=camera_pair(cfg)
    assumed=(rotated(true[0],focal_relative_error=cfg['focal_relative_error'],k1=cfg['assumed_k1']),rotated(true[1],yaw_degrees=cfg['yaw_error_degrees'],translation_m=(cfg['translation_error_m'],0.,0.),focal_relative_error=cfg['focal_relative_error'],k1=cfg['assumed_k1']))
    errors=[];axes=[[],[],[]];reprojection=[];surface_errors=[];mono=[];algorithm_us=[];ray_gap=[];angles=[];static_residuals={0:[],1:[]}
    valid=missing=out_of_frame=false_contacts=missed_contacts=missed_open_samples=stable_open=stable_near=0
    useful={str(band):0 for band in [2,5,10]};whole=cfg['frames']*2;started=time.perf_counter();raw=directory/'samples.jsonl.gz';partial=directory/'samples.jsonl.gz.partial'
    if partial.exists():raise ValueError('Unreconciled partial case: '+str(partial))
    with partial.open('xb') as f:
      with gzip.GzipFile(fileobj=f,mode='wb',mtime=0,compresslevel=5) as stream:
       for frame in range(cfg['frames']):
        t=frame/cfg['fps'];skew=cfg['skew_ms']/1000
        for hand in [0,1]:
            exposures=[t,t+skew];truth,gap=point(exposures[1],hand,cfg['distance_m'],cfg['speed'],cfg['static'])
            pixels=[];visibility=[]
            for view,(camera,exposure) in enumerate(zip(true,exposures)):
                original,_=point(exposure,hand,cfg['distance_m'],cfg['speed'],cfg['static']);pixel=camera.project(original);in_frame=camera.in_frame(pixel)
                masked=(cfg['mask']=='view1-burst' and view==1 and 1.8<=t<=2.4) or (cfg['mask']=='both-burst' and 1.8<=t<=2.4)
                available=in_frame and not masked and rng.random()>=cfg['drop_probability']
                visibility.append({'in_frame':in_frame,'declared_mask':masked,'available':available})
                pixels.append((pixel[0]+rng.gauss(0,cfg['noise_px']),pixel[1]+rng.gauss(0,cfg['noise_px'])) if available else None)
            ts=time.perf_counter_ns();result=triangulate(assumed[0],pixels[0],assumed[1],pixels[1]);algorithm_us.append((time.perf_counter_ns()-ts)/1000)
            row={'frame':frame,'reference_hand':hand,'oracle_correspondence':True,'exposure_us':[round(v*1e6) for v in exposures],'latest_reference_us':round(exposures[1]*1e6),'modeled_result_us':round((exposures[1]+cfg['processing_ms']/1000)*1e6),'truth_surface_marker_m':truth,'truth_sphere_gap_m':gap,'pixel_observations':pixels,'visibility':visibility,'stereo':result}
            mono_point=fixed_depth_plane(assumed[0],pixels[0],cfg['distance_m'])
            if mono_point is not None:mono.append(norm(sub(mono_point,truth))*1000);row['monocular_fixed_plane_m']=mono_point
            if not all(v['in_frame'] for v in visibility):out_of_frame+=1
            if gap>.002:stable_open+=1
            if gap<-.002:stable_near+=1
            if result['valid']:
                valid+=1;delta=sub(result['point_m'],truth);error=norm(delta)*1000;errors.append(error)
                for i,value in enumerate(delta):axes[i].append(abs(value)*1000)
                predicted_gap=norm(sub(result['point_m'],(0.,0.,cfg['distance_m'])))-.08
                surface_errors.append(abs(predicted_gap-gap)*1000);reprojection.append(result['reprojection_px']);ray_gap.append(result['ray_separation_m']*1000);angles.append(result['angle_degrees'])
                false_contacts+=int(gap>.002 and predicted_gap<=0);missed_contacts+=int(gap<-.002 and predicted_gap>0);missed_open_samples+=int(gap>.005 and predicted_gap<=0)
                for band in useful:useful[band]+=int(error<=float(band) and cfg['processing_ms']+cfg['skew_ms']<=100)
                if cfg['static']:static_residuals[hand].append(delta)
                row.update(error_latest_mm=error,predicted_sphere_gap_m=predicted_gap)
            else:missing+=1
            stream.write(canonical(row)+b'\n')
        if frame%30==0 and partial.stat().st_size>8*1024**2:raise ValueError('Per-case8MiB raw bound exceeded')
    os.replace(partial,raw)
    jitter=None;drift=None;per_hand_static={}
    for hand,values in static_residuals.items():
      if values:
        center=tuple(statistics.mean(row[i] for row in values) for i in range(3));local_jitter=math.sqrt(statistics.mean(norm(sub(row,center))**2 for row in values))*1000
        window=min(30,len(values)//2)
        first=tuple(statistics.mean(row[i] for row in values[:window]) for i in range(3));last=tuple(statistics.mean(row[i] for row in values[-window:]) for i in range(3));local_drift=norm(sub(first,last))*1000
        per_hand_static[str(hand)]={'rms_jitter_mm':local_jitter,'first_last_mean_drift_mm':local_drift}
    if per_hand_static:
        jitter=max(h['rms_jitter_mm'] for h in per_hand_static.values());drift=max(h['first_last_mean_drift_mm'] for h in per_hand_static.values())
    summary={'case':cfg,'camera_truth':[c.matrix_record() for c in true],'camera_reconstruction':[c.matrix_record() for c in assumed],'total_marker_intervals':whole,'valid_stereo':valid,'unknown_stereo':missing,'out_of_frame':out_of_frame,'position_error_latest_mm':stats(errors),'absolute_axis_error_mm':[stats(a) for a in axes],'reprojection_px':stats(reprojection),'surface_gap_error_mm':stats(surface_errors),'monocular_fixed_center_plane_error_mm':stats(mono),'ray_separation_mm':stats(ray_gap),'triangulation_angle_degrees':stats(angles),'static_rms_jitter_mm':jitter,'static_first_last_mean_drift_mm':drift,'geometric_coverage_fraction':valid/whole,'comparison_useful_time_fraction':{band:count/whole for band,count in useful.items()},'comparison_band_definition':'Error <=2/5/10mm and modeled oldest source age<=100ms, all equal source intervals in denominator; research comparisons only','false_geometric_contacts':false_contacts,'missed_geometric_contacts':missed_contacts,'missed_open_samples':missed_open_samples,'stable_open_reference_samples':stable_open,'stable_near_reference_samples':stable_near,'algorithm_wall_us':stats(algorithm_us),'case_wall_seconds':time.perf_counter()-started,'raw_sha256':digest(raw.read_bytes()),'wrong_ownership':None,'false_editor_edits':None,'render_latency_ms':None,'limits':['Known oracle point correspondences; no hand detector or ownership result','Analytic surface markers, not articulated anatomy, estimated joints or physical force','Declared view masks are not rendered occlusion','Processing/source ages are a scheduling model, not measured camera/model latency','No mesh/volume editing at this stage']}
    atomic(directory/'summary.json',summary);atomic(directory/'complete.json',{'case_sha256':digest(canonical(cfg)),'summary_sha256':digest((directory/'summary.json').read_bytes()),'raw_sha256':summary['raw_sha256']})
    return summary

def configurations():
    base=dict(horizontal_baseline_m=.5,distance_m=.6,layout='diagonal',width=1920,height=1080,noise_px=.5,seed=11,frames=181,fps=30,skew_ms=0.,processing_ms=40.,true_k1=0.,assumed_k1=0.,yaw_error_degrees=0.,translation_error_m=0.,focal_relative_error=0.,drop_probability=0.,speed=1.,static=False,mask='none')
    cases=[]
    def emit(group,**values):
        for seed in [11,29,313]:cases.append({**base,**values,'group':group,'seed':seed,'split':'validation' if seed==313 else 'development'})
    for baseline in [.1,.3,.5,.7]:
     for distance in [.35,.6,.9,1.2]:
      for width,height in [(640,480),(1920,1080)]:
       for layout in ['top-edge','diagonal']:
        for noise in [.5,2.]:emit('placement-resolution-noise',horizontal_baseline_m=baseline,distance_m=distance,width=width,height=height,layout=layout,noise_px=noise)
    for yaw in [.05,.2,.5]:emit('yaw-calibration-error',yaw_error_degrees=yaw)
    for shift in [.001,.003,.01]:emit('translation-calibration-error',translation_error_m=shift)
    for focal in [.005,.01,.03]:emit('intrinsic-calibration-error',focal_relative_error=focal)
    for correction in [0.,-.1,-.12]:emit('radial-distortion-control',true_k1=-.12,assumed_k1=correction)
    for skew in [0.,8.333,16.667,33.333,66.667]:
     for speed in [0.,1.,3.]:emit('temporal-skew',skew_ms=skew,speed=speed)
    for probability in [0.,.1,.3,.5]:emit('independent-drops',drop_probability=probability)
    for mask in ['view1-burst','both-burst']:emit('declared-unobservability',mask=mask)
    for sigma in [0.,.5,2.]:emit('static-jitter',noise_px=sigma,static=True)
    return cases

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('output',type=Path);parser.add_argument('--resume',action='store_true');args=parser.parse_args()
    configs=configurations();sources={n:digest((ROOT/n).read_bytes()) for n in ['stereo.py','run_analytic.py']}
    contract={'schema':'vrsculpt2cam.analytic-sweep/v1','source_hashes':sources,'cases':configs,'units':'metres/pixels/microseconds','seed_policy':{'development':[11,29],'untouched_validation':[313]},'maximum_raw_bytes':64*1024**2,'scope':'No sensors, rendering, detector, real ownership, physical calibration, input, editor or force measurements'}
    if args.resume:
        if json.loads((args.output/'manifest.json').read_text())!=contract:raise ValueError('Resume would mix source or cases')
    else:args.output.mkdir(parents=False,exist_ok=False);atomic(args.output/'manifest.json',contract)
    summaries=[];started=time.perf_counter()
    for index,cfg in enumerate(configs):
        directory=args.output/f'case-{index:04d}';marker=directory/'complete.json'
        if marker.exists():
            retained=json.loads(marker.read_text());summary=json.loads((directory/'summary.json').read_text())
            assert retained['case_sha256']==digest(canonical(cfg)) and retained['summary_sha256']==digest((directory/'summary.json').read_bytes()) and retained['raw_sha256']==digest((directory/'samples.jsonl.gz').read_bytes())
        else:directory.mkdir(exist_ok=True);summary=case(cfg,directory)
        summaries.append(summary)
        atomic(args.output/'progress.json',{'state':'running','completed':len(summaries),'total':len(configs),'last_case':index})
        if index%30==0:
            size=sum(f.stat().st_size for f in args.output.rglob('*') if f.is_file())
            if size>contract['maximum_raw_bytes']:raise ValueError('Sweep64MiB output bound exceeded')
            print(json.dumps({'completed':index+1,'total':len(configs)}),flush=True)
    fields=['case','group','split','baseline_m','distance_m','width','layout','noise_px','skew_ms','coverage','p95_mm','p95_surface_mm','p95_reprojection_px','mono_p95_mm','false_contacts','missed_contacts','useful5mm_100ms']
    with (args.output/'summary.csv').open('w') as f:
        writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
        for i,s in enumerate(summaries):
            c=s['case'];writer.writerow(dict(case=i,group=c['group'],split=c['split'],baseline_m=c['horizontal_baseline_m'],distance_m=c['distance_m'],width=c['width'],layout=c['layout'],noise_px=c['noise_px'],skew_ms=c['skew_ms'],coverage=s['geometric_coverage_fraction'],p95_mm=s['position_error_latest_mm']['p95'],p95_surface_mm=s['surface_gap_error_mm']['p95'],p95_reprojection_px=s['reprojection_px']['p95'],mono_p95_mm=s['monocular_fixed_center_plane_error_mm']['p95'],false_contacts=s['false_geometric_contacts'],missed_contacts=s['missed_geometric_contacts'],useful5mm_100ms=s['comparison_useful_time_fraction']['5']))
    atomic(args.output/'summary.json',{'schema':contract['schema'],'cases':len(configs),'source_hashes':sources,'summary_csv_sha256':digest((args.output/'summary.csv').read_bytes()),'wall_seconds_this_execution':time.perf_counter()-started,'process_peak_rss_kib':resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,'limits':contract['scope']})
    atomic(args.output/'progress.json',{'state':'complete','completed':len(summaries),'total':len(configs)})
    print((args.output/'summary.json').read_text())

if __name__=='__main__':main()
