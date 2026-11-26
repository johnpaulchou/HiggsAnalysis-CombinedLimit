#!/bin/bash
set -e

# Set an override to "min,max"; an empty value uses the default.
# Each range applies to all three cards for that signal type and mass.
default_r_range="-0.005,0.2"
declare -A r_ranges=(
  [eta_506]="-0.3,0.3"
  [eta_1014]="-3.0,3.0"
  [etaprime_514]="-2.0,2.0"
  [etaprime_1007]="-3.0,3.0"
)

# GoF toy count and random seed (used for each signal/mass/card combination).
gof_toys=500
gof_seed=123456

region=signal
for combination in eta:506 eta:1014 etaprime:514 etaprime:1007; do
  sigtype=${combination%:*}
  mass=${combination#*:}
  r_range=${r_ranges[${sigtype}_${mass}]:-$default_r_range}

./makebkgworkspace.py --region $region --sigtype $sigtype
./makesigworkspace.py --region $region --sigtype $sigtype --imass $mass
for card in combine1.txt combine2.txt combine3.txt; do
  name="${sigtype}_${mass}_${card%.txt}"

./makenewcard.py --region $region --sigtype $sigtype --cardname "$card"
text2workspace.py newcard.txt

combineTool.py -M Impacts -n "$name" -d newcard.root -m 125 --robustFit 1 --stepSize 0.01 --cminDefaultMinimizerStrategy 1 --X-rtd MINIMIZER_freezeDisassociatedParams --setParameters r=0.0 --setParameterRanges "r=$r_range" --doInitialFit --saveFitResult
combineTool.py -M Impacts -n "$name" -d newcard.root -m 125 --robustFit 1 --stepSize 0.01 --cminDefaultMinimizerStrategy 1 --X-rtd MINIMIZER_freezeDisassociatedParams --setParameters r=-0.0 --setParameterRanges "r=$r_range" --doFits
combineTool.py -M Impacts -n "$name" -d newcard.root -m 125 --robustFit 1 --cminDefaultMinimizerStrategy 1 --setParameterRanges "r=$r_range" -o "impacts_${name}.json"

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
