#!/bin/env python3

import os
import json
import tempfile
import numpy as np
import ROOT
import files
import argparse
import common.common as common

# All three PDFs are exponential families, log f = theta . features(x).
# Fit their moment equations first, then use local Fisher coordinates in RooFit.
# The matrices are fixed during RooFit/Combine fits and saved in the workspace.
REFERENCE_SEEDS = {1: (-40., -6., -0.6),
                   2: (2., -55., -10.),
                   3: (20., -6., -0.7)}


def background_features(kind, mass, energy):
    x = np.asarray(mass, dtype=float) / energy
    if np.any((x <= 0.) | (x >= 1.)):
        raise ValueError("Background fit requires 0 < mass/sqrts < 1")
    logx = np.log(x)
    if kind == 1:
        return np.column_stack((np.log1p(x), logx, logx**2))
    if kind == 2:
        return np.column_stack((np.log(x / 0.1),
                                np.sqrt(x) - np.sqrt(0.1), x - 0.1))
    if kind == 3:
        return np.column_stack((np.log1p(-np.sqrt(x)), logx, logx**2))
    raise ValueError("Unknown background function")


def fisher_directions(features, probabilities, nevents):
    centered = features - probabilities @ features
    design = np.sqrt(nevents * probabilities)[:, None] * centered
    _, singular, vt = np.linalg.svd(design, full_matrices=False)
    if singular[-1] <= 1.e-12 * singular[0]:
        raise RuntimeError("Numerically singular background curvature")
    return vt.T / singular[None, :]


def fit_reference(kind, histogram, observable, energy):
    """Solve the continuous-normalizer, bin-center RooDataHist shape NLL.

    Quadrature supplies analytic gradient/curvature. No covariance from a
    potentially failed raw-coefficient RooFit fit enters this calculation.
    """
    axis = histogram.GetXaxis()
    edges = np.array([axis.GetBinLowEdge(1)] +
                     [axis.GetBinUpEdge(i) for i in range(1, histogram.GetNbinsX()+1)])
    counts = np.array([histogram.GetBinContent(i)
                       for i in range(1, histogram.GetNbinsX()+1)])
    if np.any(counts < 0.) or counts.sum() <= 0.:
        raise ValueError("Background reference needs nonnegative, nonempty data")
    if not np.allclose([edges[0], edges[-1]],
                       [observable.getMin(), observable.getMax()], atol=1.e-6):
        raise ValueError("Histogram and observable fit ranges disagree")
    nevents = counts.sum()
    midpoint, halfwidth = (edges[:-1]+edges[1:])/2., np.diff(edges)/2.
    nodes, weights = np.polynomial.legendre.leggauss(24)
    masses = (midpoint[:, None] + halfwidth[:, None]*nodes).ravel()
    integration_weights = (halfwidth[:, None]*weights).ravel()
    quadphi = background_features(kind, masses, energy)
    datphi = background_features(kind, midpoint, energy)
    theta_seed = np.array(REFERENCE_SEEDS[kind])
    offset = quadphi @ theta_seed + np.log(integration_weights)

    def probability(logweights):
        largest = logweights.max()
        shifted = np.exp(logweights-largest)
        total = shifted.sum()
        return largest+np.log(total), shifted/total

    _, initial_probabilities = probability(offset)
    directions = fisher_directions(quadphi, initial_probabilities, nevents)
    # Centering the features removes irrelevant constant pieces of log f.
    mean = initial_probabilities @ quadphi
    quadbasis = (quadphi-mean) @ directions
    databasis = (datphi-mean) @ directions
    target = counts @ databasis
    q = np.zeros(3)

    def evaluate(coordinates):
        logz, probabilities = probability(offset + quadbasis @ coordinates)
        avg = probabilities @ quadbasis
        centered = quadbasis-avg
        curvature = nevents * centered.T @ (probabilities[:, None]*centered)
        gradient = nevents*avg-target
        return nevents*logz-target@coordinates, gradient, curvature, probabilities

    for iteration in range(100):
        objective, gradient, curvature, probabilities = evaluate(q)
        step = np.linalg.solve(curvature, gradient)
        edm = float(gradient @ step / 2.)
        if edm < 0. or not np.isfinite(edm):
            raise RuntimeError("Invalid reference-fit curvature")
        if edm < 1.e-9:
            break
        alpha = 1.
        for _ in range(40):
            trial = q-alpha*step
            if evaluate(trial)[0] <= objective-1.e-4*alpha*(gradient@step)+1.e-9:
                q = trial
                break
            alpha *= 0.5
        else:
            raise RuntimeError("Background reference line search failed")
    else:
        raise RuntimeError("Background reference fit did not converge")

    theta = theta_seed + directions @ q
    L = fisher_directions(quadphi, probabilities, nevents)
    return theta, L, {"reference_edm": edm, "reference_iterations": iteration+1}


def make_conditioned_background(kind, label, histogram, data, observable, energy):
    name = "model_bkg_f%d_%s" % (kind, label)
    theta, L, metadata = fit_reference(kind, histogram, observable, energy.getVal())
    q = [ROOT.RooRealVar(name+"_q%d" % (j+1), "Fisher coordinate", 0., -15., 15.)
         for j in range(3)]
    for parameter in q:
        parameter.setError(1.)
    arguments = ROOT.RooArgList(*q)
    coefficients = []
    for i in range(3):
        expression = "(%.17g)" % theta[i] + "".join(
            "+(%.17g)*@%d" % (L[i, j], j) for j in range(3))
        coefficients.append(ROOT.RooFormulaVar(
            name+"_coefficient%d" % (i+1), expression, arguments))
    pdf_class = getattr(ROOT, "Roo3Dijet%dPdf" % kind)
    pdf = pdf_class(name, name, observable, *coefficients, energy)
    cfg = ROOT.RooNumIntConfig(ROOT.RooAbsReal.defaultIntegratorConfig())
    # Raw exponential normalizers can be far smaller than 1e-12.
    # Keep the absolute tolerance from overriding relative precision.
    cfg.setEpsAbs(1.e-300)
    cfg.setEpsRel(1.e-11)
    pdf.setIntegratorConfig(cfg)
    result = pdf.fitTo(data, ROOT.RooFit.Save(True),
                       ROOT.RooFit.Minimizer("Minuit2", "minimize"),
                       ROOT.RooFit.Strategy(2), ROOT.RooFit.SumW2Error(True),
                       ROOT.RooFit.PrintLevel(-1))
    history = [(result.statusLabelHistory(i), result.statusCodeHistory(i))
               for i in range(result.numStatusHistory())]
    healthy = (result.status() == 0 and result.covQual() == 3 and
               np.isfinite(result.edm()) and result.edm() < 1.e-3 and
               all(code == 0 for _, code in history) and
               all(abs(parameter.getVal()) < 14.5 for parameter in q))
    metadata.update(reference_coefficients=theta.tolist(), directions=L.tolist(),
                    status=int(result.status()), covQual=int(result.covQual()),
                    edm=float(result.edm()), history=history,
                    q=[parameter.getVal() for parameter in q],
                    q_errors=[parameter.getError() for parameter in q])
    print("BACKGROUND_REFERENCE", name, json.dumps(metadata), flush=True)
    if not healthy:
        raise RuntimeError("Unhealthy background fit: %s; see BACKGROUND_REFERENCE" % name)
    return {"pdf": pdf, "result": result, "q": q,
            "coefficients": coefficients, "arguments": arguments,
            "config": cfg, "metadata": metadata}


###############################################################
# start of the "main" function
###############################################################

if __name__ == "__main__":
    # setup and use the parser
    parser = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument('--region',help='region to run over',choices=files.regions,default=files.regions[0])
    parser.add_argument("--sigtype",help="signal type that we're using",choices=files.sigtypes, default=files.sigtypes[0])
    args=parser.parse_args()
    
    # open the file and create the workspace
    reference_metadata = {}
    w = ROOT.RooWorkspace(files.workspacename,files.workspacename)

    # loop over eta bins
    for etabin in files.etabins:

        # get the 2d data histogram
        if args.sigtype==files.sigtypes[0]:   tempname="plots/recomass"
        elif args.sigtype==files.sigtypes[1]: tempname="plots/recomassprime_bare"
        boundaries=files.get_m2pbin_boundaries(args.region, args.sigtype, etabin)
        nboundaries=files.get_num_m2pbins(args.region, args.sigtype, etabin)

        if args.region==files.regions[0]: datahist2d=common.get_TH1_from_file(files.datafilename, tempname+"_sideband_"+etabin)
        elif args.region==files.regions[1]: datahist2d=common.get_TH1_from_file(files.datafilename, tempname+"_"+etabin)
        
        # loop over the 2-prong mass slices
        for binindex in range(nboundaries):
            label = "bin"+str(binindex)+etabin
            datahist1d = datahist2d.ProjectionY("_py"+label,boundaries[binindex],boundaries[binindex+1]-1)

            # crop bins to get to the 520 starting point
            first_fit_bin = datahist1d.GetXaxis().FindFixBin(520.0)
            datahist1d_crop = files.crop_first_bins_variable(datahist1d, first_fit_bin - 1)
            
            datanorm=datahist1d_crop.Integral(1,datahist1d_crop.GetNbinsX())

            # convert histogram into a RooDataHist
            dataHist = ROOT.RooDataHist("dataHist_"+label, "dataHist", files.m2pg, datahist1d_crop)

            sqrts = ROOT.RooRealVar("sqrts", "sqrts", 13000.)
            sqrts.setConstant(True)
            conditioned = {
                kind: make_conditioned_background(
                    kind, label, datahist1d_crop, dataHist, files.m2pg, sqrts)
                for kind in (1, 2, 3)
            }
            f1, f2, f3 = [conditioned[kind]["pdf"] for kind in (1, 2, 3)]
            r1, r2, r3 = [conditioned[kind]["result"] for kind in (1, 2, 3)]
            for kind in (1, 2, 3):
                reference_metadata[conditioned[kind]["pdf"].GetName()] = conditioned[kind]["metadata"]

            # create multiPDF
            cat = ROOT.RooCategory("pdfindex_"+label,
                                   "Index of Pdf which is active"
                                   )
            models = ROOT.RooArgList()
            models.add(f1)
            models.add(f2)
            models.add(f3)
            multipdf = ROOT.RooMultiPdf("multipdf_"+label, "MultiPdf", cat, models)

            # naming convention of the normalization is specific to Combine and needs to be used this way for an extended likelihood. Bleh.
            normlo=0.
            normhi=2.
            normf1 = ROOT.RooRealVar("model_bkg_f1_"+label+"_norm", "Number of background events", datanorm, datanorm*normlo, datanorm*normhi)
            normf2 = ROOT.RooRealVar("model_bkg_f2_"+label+"_norm", "Number of background events", datanorm, datanorm*normlo, datanorm*normhi)
            normf3 = ROOT.RooRealVar("model_bkg_f3_"+label+"_norm", "Number of background events", datanorm, datanorm*normlo, datanorm*normhi)
            normmulti = ROOT.RooRealVar("multipdf_"+label+"_norm", "Number of background events", datanorm, datanorm*normlo, datanorm*normhi)

            # write to workspace
            getattr(w, "import")(dataHist)
            getattr(w, "import")(cat)
            getattr(w, "import")(normmulti)
            getattr(w, "import")(multipdf)
            getattr(w, "import")(normf1)
            getattr(w, "import")(normf2)
            getattr(w, "import")(normf3)
            getattr(w, "import")(r1)
            getattr(w, "import")(r2)
            getattr(w, "import")(r3)

    # Publish only after every category/function has passed validation.
    output = os.path.abspath(files.bkgworkspacefn)
    fd, temporary = tempfile.mkstemp(prefix=".bkgworkspace_", suffix=".root",
                                     dir=os.path.dirname(output))
    os.close(fd)
    try:
        fileout = ROOT.TFile(temporary, "RECREATE")
        if fileout.IsZombie():
            raise RuntimeError("Cannot create background workspace")
        fileout.cd()
        w.Write()
        ROOT.TNamed("region", args.region).Write()
        ROOT.TNamed("sigtype", args.sigtype).Write()
        ROOT.TNamed("background_parameterization", json.dumps(reference_metadata)).Write()
        fileout.Close()
        os.replace(temporary, output)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
