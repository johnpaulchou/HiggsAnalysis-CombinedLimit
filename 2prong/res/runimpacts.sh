#!/bin/bash
# Launch from the host shell (outside an existing interactive container):
# nohup ./runimpacts.sh > runimpacts.log 2>&1 < /dev/null &
# ./runimpacts.sh --check validates the container/environment without fitting.
set -e -o pipefail
trap '' HUP
export PYTHONUNBUFFERED=1

case "${1:-}" in
  '') mode=run; inside=0 ;;
  --check) mode=check; inside=0 ;;
  --inside-run) mode=run; inside=1 ;;
  --inside-check) mode=check; inside=1 ;;
  *) echo "Usage: $0 [--check]" >&2; exit 2 ;;
esac

source /cvmfs/cms.cern.ch/cmsset_default.sh
if [ "$inside" = 0 ]; then
  if [ -n "${APPTAINER_CONTAINER:-}${SINGULARITY_CONTAINER:-}" ]; then
    echo "Launch runimpacts.sh from the host shell, outside your interactive container." >&2
    exit 2
  fi
  script_dir=$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")
  release=${script_dir%/src/*}
  echo "Starting runimpacts on $(hostname) at $(date -Is); launcher PID $$"
  # Preserve original CMSSW paths as well as the /work mapping.
  # Start from a directory that exists in the container.
  cd /tmp
  exec bash -e "$(command -v cmssw-el7)" -B "$release:/work" -B "$release:$release" --command-to-run \
    "exec bash /work/src/HiggsAnalysis/CombinedLimit/2prong/res/runimpacts.sh --inside-$mode"
fi

cd /work/src
eval "$(scram runtime -sh)"
export PYTHONPATH="/work/python:${PYTHONPATH:-}"
export LD_LIBRARY_PATH="/work/lib/slc7_amd64_gcc12:${LD_LIBRARY_PATH:-}"
cd /work/src/HiggsAnalysis/CombinedLimit/2prong/res
if [ "$mode" = check ]; then
  for command in combine combineTool.py text2workspace.py plotImpacts.py plotGof.py; do
    command -v "$command"
  done
  python3 -u - <<'CHECK_PY'
import ROOT
assert ROOT.gSystem.Load('libHiggsAnalysisCombinedLimit') >= 0
print('Container and CMSSW environment check passed; no fits launched.', flush=True)
CHECK_PY
  exit 0
fi

echo "Running fits in $PWD on $(hostname) at $(date -Is)"


# Set an override to "min,max"; an empty value uses the default.
# Each range applies to all three cards for that signal type and mass.
default_r_range="-0.005,0.2"
declare -A r_ranges=(
  [eta_506]="-2.0,2.0"
  [eta_1014]="-3.0,3.0"
  [etaprime_514]="-2.0,2.0"
  [etaprime_1007]="-3.0,3.0"
)

# GoF toy count and random seed (used for each signal/mass/card combination).
gof_toys=100
gof_seed=123456

region=signal
for combination in eta:506 eta:1014 etaprime:514 etaprime:1007; do
  sigtype=${combination%:*}
  mass=${combination#*:}
  r_range=${r_ranges[${sigtype}_${mass}]:-$default_r_range}

./makebkgworkspace.py --region $region --sigtype $sigtype
./makesigworkspace.py --region $region --sigtype $sigtype --imass $mass
#for card in combine1.txt combine2.txt combine3.txt; do
for card in combine1.txt; do
  name="${sigtype}_${mass}_${card%.txt}"

./makenewcard.py --region $region --sigtype $sigtype --cardname "$card"
text2workspace.py newcard.txt

combineTool.py -M Impacts -n "$name" -d newcard.root -m 125 --robustFit 1 --stepSize 0.01 --cminDefaultMinimizerStrategy 1 --cminDefaultMinimizerPrecision 1e-8 --X-rtd MINIMIZER_freezeDisassociatedParams --X-rtd FITTER_DYN_STEP --setParameters r=0.0 --setParameterRanges "r=$r_range" --doInitialFit --saveFitResult
combineTool.py -M Impacts -n "$name" -d newcard.root -m 125 --robustFit 1 --stepSize 0.01 --cminDefaultMinimizerStrategy 1 --cminDefaultMinimizerPrecision 1e-8 --X-rtd MINIMIZER_freezeDisassociatedParams --X-rtd FITTER_DYN_STEP --setParameters r=-0.0 --setParameterRanges "r=$r_range" --doFits
combineTool.py -M Impacts -n "$name" -d newcard.root -m 125 --robustFit 1 --cminDefaultMinimizerStrategy 1 --cminDefaultMinimizerPrecision 1e-8 --setParameterRanges "r=$r_range" -o "impacts_${name}.json"
plotImpacts.py -i "impacts_${name}.json" -o "impacts_${name}" --POI r

# Saturated goodness of fit: observed data, frequentist toys, and p-value plot.
# Keep r floating, with the same range and minimizer settings as the impacts.
gof_options=(
  --algo saturated -m 125
  --cminDefaultMinimizerStrategy 1
  --X-rtd MINIMIZER_freezeDisassociatedParams
  --setParameters r=0.0 --setParameterRanges "r=$r_range"
)
combine -M GoodnessOfFit newcard.root "${gof_options[@]}" -n "_gof_${name}_data"
combine -M GoodnessOfFit newcard.root "${gof_options[@]}" -n "_gof_${name}_toys" --toysFreq -t "$gof_toys" -s "$gof_seed"
combineTool.py -M CollectGoodnessOfFit --input \
  "higgsCombine_gof_${name}_data.GoodnessOfFit.mH125.root" \
  "higgsCombine_gof_${name}_toys.GoodnessOfFit.mH125.${gof_seed}.root" \
  -o "gof_${name}.json"
plotGof.py "gof_${name}.json" --statistic saturated --mass 125.0 -o "gof_${name}"

# Global background-only and signal+background fits, with per-channel plots.
# Combine omits shape uncertainties if the fitted covariance is unreliable.
postfit_dir="postfit_${name}"
mkdir -p "$postfit_dir"
combine -M FitDiagnostics newcard.root -m 125 -n "_postfit_${name}" \
  --out "$postfit_dir" --plots \
  --saveShapes --saveWithUncertainties --saveNormalizations \
  --robustFit 1 --stepSize 0.01 --cminDefaultMinimizerStrategy 1 \
  --X-rtd MINIMIZER_freezeDisassociatedParams \
  --setParameters r=0.0 --setParameterRanges "r=$r_range" \
  > "$postfit_dir/fit.log" 2>&1
done
done

echo "runimpacts completed at $(date -Is)"
