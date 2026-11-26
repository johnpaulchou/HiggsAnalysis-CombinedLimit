#!/bin/bash

region=signal
sigtype=eta
mass=10

./makebkgworkspace.py --region $region --sigtype $sigtype
./makesigworkspace.py --region $region --sigtype $sigtype --imass $mass
./makenewcard.py --region $region --sigtype $sigtype --cardname combine.txt
text2workspace.py newcard.txt

combineTool.py -M Impacts -d newcard.root -m 125 --robustFit 1 --cminDefaultMinimizerStrategy 1 --X-rtd MINIMIZER_freezeDisassociatedParams --setParameterRanges r=-1.,1. --doInitialFit
combineTool.py -M Impacts -d newcard.root -m 125 --robustFit 1 --cminDefaultMinimizerStrategy 1 --X-rtd MINIMIZER_freezeDisassociatedParams --setParameterRanges r=-1.,1. --doFits
combineTool.py -M Impacts -d newcard.root -m 125 --robustFit 1 --cminDefaultMinimizerStrategy 1 --setParameterRanges r=-1.,1. -o impacts.json

plotImpacts.py -i impacts.json -o impacts --POI r
