#!/bin/bash

region=signal
sigtype=etaprime

for mass in {50..50}
do
    echo "Processing mass $mass"
    ./makebkgworkspace.py --region $region --sigtype $sigtype
    ./makesigworkspace.py --region $region --sigtype $sigtype --imass $mass
    ./makenewcard.py --cardname combine2.txt --region $region --sigtype $sigtype
    text2workspace.py newcard.txt

 #   combine -M FitDiagnostics newcard.root -m $mass --X-rtd MINIMIZER_freezeDisassociatedParams --cminDefaultMinimizerStrategy 0 -v 2 --rMin 0 --rMax 200 --freezeParameters lumi

#    combine -M AsymptoticLimits newcard.txt -m $mass --X-rtd MINIMIZER_freezeDisassociatedParams --cminDefaultMinimizerStrategy 0
#    combine -M HybridNew --LHCmode LHC-significance --X-rtd MINIMIZER_freezeDisassociatedParams --cminDefaultMinimizerStrategy 0 newcard.txt
#    combine -M HybridNew newcard.txt --LHCmode LHC-significance --saveToys --fullBToys --saveHybridResult -T 500 -s -1
#    combine -M HybridNew newcard.txt --LHCmode LHC-significance --X-rtd MINIMIZER_freezeDisassociatedParams --cminDefaultMinimizerStrategy 0 --readHybridResult --toysFile=higgsCombineTest.HybridNew.mH120.1477526016.root
    combine -M Significance newcard.txt --cminDefaultMinimizerStrategy 0
    combine -M Significance newcard.txt -t 1000 --toysFrequentist --expectSignal 0 --saveToys --cminDefaultMinimizerStrategy 0 -s 12345 -n "_toys_massIndex${mass}"
done
