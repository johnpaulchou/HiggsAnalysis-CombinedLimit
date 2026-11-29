#!/bin/bash
# Host-shell examples (imass is the grid INDEX, not a mass in GeV):
# ./runbias2.sh --plan
# nohup ./runbias2.sh --sigtype eta --imass 506 --inject 0 1 --toys 100 > bias.log 2>&1 < /dev/null &
# ./runbias2.sh --generate 1 --inject 0.5 --toys 100
# Generate from each fixed function; fit combine.txt with floating discrete indices.
# Default: profile experimental nuisances; --nuisances freeze is a conditional diagnostic.
set -euo pipefail
trap '' HUP
export PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1
# Bounds are inherited by container startup, ROOT and every subprocess.
ulimit -u "${RUNBIAS_MAX_PROCESSES:-256}"
source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
if [[ ${1:-} != --inside ]]; then
  if [[ -n ${APPTAINER_CONTAINER:-}${SINGULARITY_CONTAINER:-} ]]; then
    echo 'Launch runbias2.sh from the host shell, outside an existing container.' >&2
    exit 2
  fi
  release=${source_dir%/src/*}
  [[ $release != "$source_dir" && -d $release/.SCRAM ]] || { echo 'Cannot locate CMSSW release.' >&2; exit 2; }
  source /cvmfs/cms.cern.ch/cmsset_default.sh
  script=/work${source_dir#"$release"}/$(basename "${BASH_SOURCE[0]}")
  printf -v invocation '%q ' bash "$script" --inside "$@"
  cd /tmp
  # Whole-job timeout also covers environment setup and Python/ROOT imports.
  exec timeout --signal=TERM --kill-after=10s "${RUNBIAS_WALLTIME:-86400}" \
    bash -e "$(command -v cmssw-el7)" -B "$release:/work" -B "$release:$release" \
    --command-to-run "exec $invocation"
fi
shift
source /cvmfs/cms.cern.ch/cmsset_default.sh
cd /work/src
eval "$(scram runtime -sh)"
export PYTHONPATH="/work/python:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="/work/lib/slc7_amd64_gcc12:${LD_LIBRARY_PATH:-}"
cd "$source_dir"
exec python3 - "$@" <<'PY'
import argparse, csv, datetime, json, math, os, pathlib, shlex, shutil
import signal, statistics, subprocess, tempfile, time
def interrupted(signum, frame):
    raise SystemExit(128+signum)
# Let timeout/termination unwind run() and kill its entire child process group.
signal.signal(signal.SIGTERM, interrupted)
p=argparse.ArgumentParser(description='Fixed-function toy generation and full discrete-profile refits with combine.txt.')
p.add_argument('--sigtype',choices=['eta','etaprime'],default='eta')
p.add_argument('--region',choices=['signal','sideband'],default='signal')
p.add_argument('--imass',type=int,default=506,help='Signal grid index, NOT mass in GeV')
p.add_argument('--inject',nargs='+',type=float,default=[1.0],help='Injected signal strengths r')
p.add_argument('--toys',type=int,default=100)
p.add_argument('--generate',nargs='+',type=int,choices=[1,2,3],default=[1,2,3])
p.add_argument('--nuisances',choices=['profile','freeze'],default='profile',help='Constrained nuisances in refits; generation always uses central values')
p.add_argument('--freeze-nuisances',nargs='+',default=[],help='Named constrained nuisances to freeze when using profile mode')
p.add_argument('--seed',type=int,default=123456)
p.add_argument('--r-min',type=float,default=-10.)
p.add_argument('--r-max',type=float,default=10.)
p.add_argument('--start-r',type=float,help='Refit starting r; default is injected r')
p.add_argument('--strategy',type=int,choices=[0,1,2],default=1)
p.add_argument('--step-size',type=float,default=0.01,help='Initial step for robust profile-crossing searches')
p.add_argument('--precision',type=float,default=1e-12)
p.add_argument('--timeout',type=int,default=21600,help='Seconds per builder/generation/refit command')
p.add_argument('--out',type=pathlib.Path,help='New output directory; default bias_runs/<unique timestamp>')
p.add_argument('--background-workspace',type=pathlib.Path,help='Reuse a matching background workspace instead of rebuilding it')
p.add_argument('--check',action='store_true',help='Check container and ROOT only')
p.add_argument('--plan',action='store_true',help='Print settings and pairings without building or fitting')
a=p.parse_args()
if not (a.toys>0 and a.timeout>0 and a.precision>0 and a.step_size>0 and 0<=a.imass<5000):p.error('Invalid toy count, timeout, precision or grid index')
if a.start_r is not None and not (a.r_min<a.start_r<a.r_max):p.error('start-r must be strictly inside the fit range')
if any(not math.isfinite(r) or r<0 or not a.r_min<r<a.r_max for r in a.inject):p.error('Injections must be finite, nonnegative and strictly inside the fit range')
if len(set(a.inject))!=len(a.inject):p.error('Duplicate injections')
a.generate=list(dict.fromkeys(a.generate))
pairs={g:['discrete'] for g in a.generate}
if not (0<a.seed and a.seed+len(a.generate)*len(a.inject)<2147483647):p.error('Seed outside supported range')
if a.plan:
 print(json.dumps(dict(settings={k:str(v) if isinstance(v,pathlib.Path) else v for k,v in vars(a).items()},pairs=pairs),indent=2));raise SystemExit
import ROOT
ROOT.gROOT.SetBatch(True)
assert ROOT.gSystem.Load('libHiggsAnalysisCombinedLimit')>=0
if a.check:
 print('Container, ROOT and Combine library OK. No toys or workspaces created.');raise SystemExit
source=pathlib.Path.cwd()
if a.out:
 out=a.out.expanduser().resolve();out.mkdir(parents=True,exist_ok=False)
else:
 parent=source/'bias_runs';parent.mkdir(exist_ok=True)
 out=pathlib.Path(tempfile.mkdtemp(prefix=datetime.datetime.now().strftime('%Y%m%d_%H%M%S_'),dir=str(parent)))
print('OUTPUT',out,flush=True)
for name in ('runbias2.sh','files.py','makebkgworkspace.py','makesigworkspace.py','makenewcard.py','combine.txt','combine1.txt','combine2.txt','combine3.txt'):
 shutil.copy2(str(source/name),str(out/name))
for name in ('common','input'):(out/name).symlink_to((source/name).resolve(),target_is_directory=True)
manifest=dict(settings={k:str(v) if isinstance(v,pathlib.Path) else v for k,v in vars(a).items()},pairs=pairs,commands=[],ensembles=[])
def save_manifest():(out/'manifest.json').write_text(json.dumps(manifest,indent=2))
def run(command,cwd,log):
 command=list(map(str,command));print('RUN',shlex.join(command),flush=True)
 manifest['commands'].append(dict(argv=command,cwd=str(cwd),log=str(log)));save_manifest()
 with open(log,'w') as stream:
  child=subprocess.Popen(command,cwd=str(cwd),stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
  try:
   code=child.wait(timeout=a.timeout)
  except subprocess.TimeoutExpired:
   raise RuntimeError('Command timed out; see '+str(log))
  finally:
   try:os.killpg(child.pid,signal.SIGTERM)
   except ProcessLookupError:pass
   else:
    time.sleep(0.2)
    try:os.killpg(child.pid,signal.SIGKILL)
    except ProcessLookupError:pass
   child.wait()
 if code:raise RuntimeError('Command failed (%d); see %s'%(code,log))
if a.background_workspace:
 f=ROOT.TFile.Open(str(a.background_workspace.expanduser().resolve()))
 if not f or f.IsZombie():raise RuntimeError('Cannot open supplied background workspace')
 for key,expected in [('sigtype',a.sigtype),('region',a.region)]:
  obj=f.Get(key)
  if not obj or obj.GetTitle()!=expected:raise RuntimeError('Background workspace '+key+' mismatch')
 f.Close();shutil.copy2(str(a.background_workspace.expanduser().resolve()),str(out/'bkgworkspace.root'))
else:run(['python3','makebkgworkspace.py','--sigtype',a.sigtype,'--region',a.region],out,out/'background.log')
run(['python3','makesigworkspace.py','--sigtype',a.sigtype,'--region',a.region,'--imass',a.imass],out,out/'signal.log')
# Fixed generation models; the refit model contains every family.
for f in a.generate:
 run(['python3','makenewcard.py','--sigtype',a.sigtype,'--region',a.region,'--cardname','combine%d.txt'%f],out,out/('card_f%d.log'%f))
 shutil.copy2(str(out/'newcard.txt'),str(out/('card_f%d.txt'%f)))
 run(['text2workspace.py','card_f%d.txt'%f,'-o','workspace_f%d.root'%f],out,out/('workspace_f%d.log'%f))
run(['python3','makenewcard.py','--sigtype',a.sigtype,'--region',a.region,'--cardname','combine.txt'],out,out/'card_discrete.log')
shutil.copy2(str(out/'newcard.txt'),str(out/'card_discrete.txt'))
run(['text2workspace.py','card_discrete.txt','-o','workspace_discrete.root'],out,out/'workspace_discrete.log')
# Indices remain free in refits; no hard-coded bin lists.

model=ROOT.TFile.Open(str(out/'workspace_discrete.root'))
w=model.Get('w');mc=w.obj('ModelConfig')
indices=sorted(v.GetName() for v in w.allCats() if v.GetName().startswith('pdfindex_'))
if not indices or any(w.cat(n).numTypes()!=3 for n in indices):raise RuntimeError('Expected three background choices per category')
manifest['discrete_indices']=indices
manifest['interval_method']='MultiDimFit singles, robustFit=1; discrete indices re-profiled at each crossing step; no MINOS/Hessian intervals'
constrained=[v.GetName() for v in mc.GetNuisanceParameters()
             if v.InheritsFrom('RooRealVar') and not v.GetName().startswith(('model_bkg_','shapeBkg_'))]
# Reject malformed ModelConfig instead of silently freezing the wrong set.
if not constrained:raise RuntimeError('Unexpected constrained-nuisance list: '+str(constrained))
model.Close()
if set(a.freeze_nuisances)-set(constrained):p.error('Unknown constrained nuisance in --freeze-nuisances')
central=','.join(n+'=0' for n in constrained)
manifest['constrained_nuisances']=constrained
sf=ROOT.TFile.Open(str(out/'sigworkspace.root'))
manifest['physical_masses']={k:sf.Get(k).GetTitle() for k in ('wmass','pmass')};sf.Close();save_manifest()
results=[];counter=0
for g,fit_functions in pairs.items():
 for injected in a.inject:
  seed=a.seed+counter;counter+=1
  ensemble=out/('gen_f%d_inj%d'%(g,counter));ensemble.mkdir()
  name='_bias_g%d_i%d'%(g,counter)
  run(['combine','-M','GenerateOnly',out/('workspace_f%d.root'%g),'-m','125','-n',name,
       '-t',a.toys,'-s',seed,'--expectSignal',injected,'--saveToys','--toysNoSystematics',
       '--setParameters',central+',r='+str(injected),'--rMin',a.r_min,'--rMax',a.r_max],ensemble,ensemble/'generate.log')
  toys=ensemble/('higgsCombine%s.GenerateOnly.mH125.%d.root'%(name,seed))
  tf=ROOT.TFile.Open(str(toys));td=tf.Get('toys') if tf and not tf.IsZombie() else None
  if not td or sum(k.GetName().startswith('toy_') for k in td.GetListOfKeys())!=a.toys:raise RuntimeError('Incomplete toy ensemble: '+str(toys))
  tf.Close();manifest['ensembles'].append(dict(generator=g,injected=injected,seed=seed,toys=str(toys)));save_manifest()
  for fitted in fit_functions:
   fitdir=ensemble/'fit_discrete';fitdir.mkdir();tag='_g%d_discrete_i%d'%(g,counter)
   command=['combine','-M','MultiDimFit',out/'workspace_discrete.root','-m','125','-n',tag,
            '--algo','singles','--robustFit','1','--stepSize',a.step_size,
            '--toysFile',toys,'-t',a.toys,'-s',seed,
            '--rMin',a.r_min,'--rMax',a.r_max,'--setParameters',central+',r='+str(injected if a.start_r is None else a.start_r),
            '--cminDefaultMinimizerStrategy',a.strategy,'--cminDefaultMinimizerPrecision',a.precision,
            '--saveNLL',
            '--X-rtd','MINIMIZER_freezeDisassociatedParams',
            '--X-rtd','MINIMIZER_multiMin_hideConstants',
            '--X-rtd','MINIMIZER_multiMin_maskConstraints']
   if a.nuisances=='freeze':command+=['--freezeParameters','allConstrainedNuisances']
   elif a.freeze_nuisances:command+=['--freezeParameters',','.join(a.freeze_nuisances)]
   run(command,fitdir,fitdir/'fit.log')
   rf=ROOT.TFile.Open(str(fitdir/('higgsCombine'+tag+'.MultiDimFit.mH125.%d.root'%seed)))
   tree=rf.Get('limit') if rf and not rf.IsZombie() else None
   if not tree or not tree.GetBranch('iToy'):raise RuntimeError('Missing MultiDimFit toy results: '+str(fitdir))
   grouped={}
   for t in tree:
    item=dict(r=float(t.r),quantile=float(t.quantileExpected))
    grouped.setdefault(int(t.iToy),[]).append(item)
   if any(i<1 or i>a.toys for i in grouped):raise RuntimeError('Unexpected toy indices in MultiDimFit output')
   rows=[];pulls=[];bias=[];covered=0
   for toy in range(1,a.toys+1):
    points=grouped.get(toy,[])
    best=[x for x in points if abs(x['quantile']+1)<1e-4]
    lower=[x for x in points if abs(x['quantile']+0.32)<1e-4]
    upper=[x for x in points if abs(x['quantile']-0.32)<1e-4]
    complete=len(best)==len(lower)==len(upper)==1
    estimate=best[0]['r'] if len(best)==1 else float('nan')
    lo=estimate-lower[0]['r'] if complete else float('nan')
    hi=upper[0]['r']-estimate if complete else float('nan')
    boundary=math.isfinite(estimate) and min(estimate-a.r_min,a.r_max-estimate)<=1e-4*(a.r_max-a.r_min)
    truncated=complete and (estimate-lo<=a.r_min+1e-4*(a.r_max-a.r_min) or estimate+hi>=a.r_max-1e-4*(a.r_max-a.r_min))
    good=(complete and not truncated and not boundary and
          all(math.isfinite(v) for v in (estimate,lo,hi)) and lo>0 and hi>0)
    error=lo if estimate>=injected else hi
    pull=(estimate-injected)/error if good else None
    if good:pulls.append(pull);bias.append(estimate-injected);covered+=estimate-lo<=injected<=estimate+hi
    rows.append(dict(toy_entry=toy,r=estimate,rLoErr=lo,rHiErr=hi,scan_complete=complete,
                     boundary=boundary,truncated_interval=truncated,pull=pull,usable=good))
   (fitdir/'profile_points.json').write_text(json.dumps(grouped,indent=2))
   with open(fitdir/'toys.csv','w') as stream:
    writer=csv.DictWriter(stream,fieldnames=list(rows[0]) if rows else ['toy_entry']);writer.writeheader();writer.writerows(rows)
   rf.Close();bad=a.toys-len(pulls)
   summary=dict(generator=g,fitter=fitted,injected=injected,seed=seed,requested=a.toys,entries=len(grouped),usable=len(pulls),
                incomplete_scan_count=sum(not r['scan_complete'] for r in rows),failure_or_boundary_fraction=bad/a.toys,boundary_count=sum(r['boundary'] for r in rows),truncated_interval_count=sum(r['truncated_interval'] for r in rows),
                mean_bias=statistics.mean(bias) if bias else None,mean_pull=statistics.mean(pulls) if pulls else None,
                pull_width=statistics.stdev(pulls) if len(pulls)>1 else None,
                mean_pull_error=statistics.stdev(pulls)/math.sqrt(len(pulls)) if len(pulls)>1 else None,
                coverage68=covered/len(pulls) if pulls else None,directory=str(fitdir))
   summary['warning']=('More than 5% failed, invalid or boundary fits; do not interpret the pull mean alone.' if bad/a.toys>0.05 else '')
   results.append(summary);(out/'summary.json').write_text(json.dumps(results,indent=2))
   print('RESULT',json.dumps(summary),flush=True)
print('DONE',out,flush=True)
if any(r['warning'] for r in results):
 raise SystemExit('One or more pairs exceeded the 5% unusable-fit threshold; inspect summary.json and fit logs.')
PY
