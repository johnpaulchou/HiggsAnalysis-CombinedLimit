#!/bin/env python3

import ROOT
import common.tdrstyle as tdrstyle
import common.common as common
import files
import math
import argparse
import json
from pathlib import Path

tdrstyle.setTDRStyle()


def read_campaign_limits(directory):
    """Adapt collected Condor rows to the existing plotting dictionary format."""
    directory = Path(directory).expanduser().resolve()
    if not (directory / "campaign.json").exists() and (directory / "LATEST").exists():
        directory = (directory / "LATEST").resolve()
    config = json.loads((directory / "campaign.json").read_text())
    if config.get("kind") != "limits" or config["npoints"] != files.npoints:
        raise ValueError("Expected a limits campaign with the current signal grid")
    if config["sigtype"] not in files.sigtypes:
        raise ValueError("Unsupported campaign signal type: %s" % config["sigtype"])
    # Version 3 collector output, with compatibility for the earlier collector.
    filename = directory / "limits_scan.json"
    if not filename.exists():
        filename = directory / "observed_scan.json"
    if not filename.exists():
        raise ValueError("Run /home/johnpaul/condor/2prong_limits/collect.py on this campaign first")
    scan = json.loads(filename.read_text())
    if (scan.get("kind") != "limits" or scan["campaign_id"] != config["campaign_id"] or
            scan["sigtype"] != config["sigtype"] or scan["physics_id"] != config["physics_id"]):
        raise ValueError("Collected results do not match the campaign metadata")
    mapping = {"obs": "observed", "exp-med": "expected_50",
               "exp-1": "expected_16", "exp+1": "expected_84"}
    results, seen = [], set()
    for point in scan["points"]:
        imass = int(point["mass_index"])
        if not 0 <= imass < files.npoints or imass in seen:
            raise ValueError("Invalid or duplicate mass index: %s" % point["mass_index"])
        seen.add(imass)
        if not point.get("limits_complete"):
            continue
        record = {"mass": imass}
        for name, column in mapping.items():
            value = point.get(column)
            if value is None or not math.isfinite(value) or value <= 0:
                raise ValueError("Invalid %s limit at mass index %d" % (column, imass))
            record[name] = value
        wi, pi = files.indexpair(imass)
        if (not math.isclose(point["wmass"], files.wmasspoints[wi], rel_tol=1e-8, abs_tol=1e-8) or
                not math.isclose(point["pmass"], files.pmasspoints[pi], rel_tol=1e-8, abs_tol=1e-8)):
            raise ValueError("Campaign masses disagree with files.py at index %d" % imass)
        results.append(record)
    return results, config["sigtype"]



def make_contour(hist, name):
    contour = hist.Clone(name)
    contour.SetDirectory(0)
    # ROOT 6.30 Smooth can read uninitialized neighbors outside an axis crop.
    # Smooth the full grid, then restore the requested display ranges.
    xrange = (contour.GetXaxis().GetFirst(), contour.GetXaxis().GetLast())
    yrange = (contour.GetYaxis().GetFirst(), contour.GetYaxis().GetLast())
    contour.GetXaxis().SetRange(0, 0)
    contour.GetYaxis().SetRange(0, 0)
    for _ in range(2):
        contour.Smooth(1, "k3a")
    contour.GetXaxis().SetRange(*xrange)
    contour.GetYaxis().SetRange(*yrange)
    contour.SetContour(1)
    contour.SetContourLevel(0, 0.)  # log10(r95) = 0 means r95 = 1
    return contour


def make_contour_graphs(hist, name, target_canvas):
    # Extract fixed x-y geometry on a linear-z pad. A log-z color map must not
    # reinterpret the log10(r95) histogram when the contours are repainted.
    scratch = ROOT.TCanvas(name + "_extract", "Contour extraction", 600, 600)
    scratch.SetBatch(True)
    scratch.SetLogz(False)
    scratch.cd()
    specials = ROOT.gROOT.GetListOfSpecials()
    previous = specials.FindObject("contours")
    if previous:
        specials.Remove(previous)
    hist.Draw("CONT LIST")
    scratch.Update()
    levels = specials.FindObject("contours")
    graphs = []
    if levels and levels.GetSize():
        for index, graph in enumerate(levels.At(0)):
            copy = graph.Clone(name + "_%d" % index)
            copy.SetLineColor(hist.GetLineColor())
            copy.SetLineStyle(hist.GetLineStyle())
            copy.SetLineWidth(hist.GetLineWidth())
            graphs.append(copy)
    scratch.Close()
    target_canvas.cd()
    return graphs


def draw_contour_graphs(graphs):
    for graph in graphs:
        graph.Draw("L SAME")


def draw_limit_map(canvas, hist, bounds, ztitle, zmin, zmax):
    # The frame fixes exact physical bounds independently of the histogram bins.
    frame = canvas.DrawFrame(*bounds)
    frame.GetXaxis().SetTitle("m_{#omega} [GeV]")
    frame.GetYaxis().SetTitle("m_{#phi} [GeV]")
    hist.GetZaxis().SetTitle(ztitle)
    hist.SetMinimum(zmin)
    hist.SetMaximum(zmax)
    hist.Draw("colz same")
    return frame


###############################################################
# start of the "main" function
###############################################################

if __name__ == "__main__":

    # setup parser
    parser = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument("--campaign", required=True, help="Condor limits campaign directory; run its collect.py first")
    parser.add_argument("--drawSmooth",help="Draw a smoothed version of the limit plot",action=argparse.BooleanOptionalAction,default=False)
    parser.add_argument("--suppressPoints", type=int, nargs="*", help="Observed points to suppress (set them to the expected)")
    args = parser.parse_args()

    try:   limit_records, sigtype = read_campaign_limits(args.campaign)
    except (OSError, ValueError, KeyError, TypeError) as error: parser.error(str(error))

    # create histograms
    xbinsn = len(files.wmasspoints)
    xbinsw = (files.wmasspoints[1]-files.wmasspoints[0])
    ybinsn = len(files.pmasspoints)
    ybinsw = (files.pmasspoints[1]-files.pmasspoints[0])
    xbinslo = files.wmasspoints[0]-xbinsw*0.5
    xbinshi = files.wmasspoints[-1]+xbinsw*0.5
    ybinslo = files.pmasspoints[0]-ybinsw*0.5
    ybinshi = files.pmasspoints[-1]+ybinsw*0.5

    hObs = ROOT.TH2D("hObs","Observed",xbinsn,xbinslo,xbinshi,ybinsn,ybinslo,ybinshi)
    hExp = ROOT.TH2D("hExp","Expected",xbinsn,xbinslo,xbinshi,ybinsn,ybinslo,ybinshi)
    hExpLo = ROOT.TH2D("hExpLo","Expected -1 sigma",xbinsn,xbinslo,xbinshi,ybinsn,ybinslo,ybinshi)
    hExpHi = ROOT.TH2D("hExpHi","Expected +1 sigma",xbinsn,xbinslo,xbinshi,ybinsn,ybinslo,ybinshi)
    hObsXs = ROOT.TH2D("hObsXs","Observed XS",xbinsn,xbinslo,xbinshi,ybinsn,ybinslo,ybinshi)
    
    # Both input formats feed the same plotting code.
    for dict in limit_records:
        imass=int(dict["mass"])
        windex,pindex=files.indexpair(imass)
        pmass=files.pmasspoints[pindex]
        obs=dict["obs"]
        exp=dict["exp-med"]
        if args.suppressPoints is not None:
            for skip in args.suppressPoints:
                if skip==imass:
                    obs=exp
#        print("windex="+str(windex)+" pindex="+str(pindex)+" obs="+str(dict["obs"]))
        hObs.SetBinContent(windex+1,pindex+1,math.log10(obs))
        hExp.SetBinContent(windex+1,pindex+1,math.log10(exp))
        hExpLo.SetBinContent(windex+1,pindex+1,math.log10(dict["exp-1"]))
        hExpHi.SetBinContent(windex+1,pindex+1,math.log10(dict["exp+1"]))
        hObsXs.SetBinContent(windex+1,pindex+1,obs*files.get_xsection(pmass))

    nbins=50
    if args.drawSmooth:
        hObs=common.interpolate_th2d(hObs, nbins, nbins)
        hExp=common.interpolate_th2d(hExp, nbins, nbins)
        hExpLo=common.interpolate_th2d(hExpLo, nbins, nbins)
        hExpHi=common.interpolate_th2d(hExpHi, nbins, nbins)
        hObsXs=common.interpolate_th2d(hObsXs, nbins, nbins)

    plot_bounds = (0.5 if sigtype == files.sigtypes[0] else 0.85, 600., 4.0, 3000.)

    for hist in (hObs, hExp, hExpLo, hExpHi, hObsXs):
        hist.GetYaxis().SetRangeUser(600., 3000.)
        if sigtype==files.sigtypes[0]:
            hist.GetXaxis().SetRangeUser(0.5, 4.0)
        else:
            hist.GetXaxis().SetRangeUser(0.85, 4.0)
        
    # Draw observed limits
    can1 = ROOT.TCanvas()
    can1.SetFillColor(0)
    can1.SetBorderMode(0)
    can1.SetFrameFillStyle(0)
    can1.SetFrameBorderMode(0)
    can1.SetTickx(1)
    can1.SetTicky(1)
    can1.SetMargin(0.15,0.20,0.15,0.15)
    can1.cd()
    obsFrame = draw_limit_map(can1, hObs, plot_bounds,
                              "Observed log_{10}r_{95}", -2.0, 2.5)

    obsCont=make_contour(hObs,   "obsCont")
    obsCont.SetLineWidth(3)
    obsCont.SetLineColorAlpha(ROOT.kBlack,0.7)
    obsCont.SetLineStyle(ROOT.kDotted)
    obsContourGraphs = make_contour_graphs(obsCont, "obsContourGraphs", can1)
    draw_contour_graphs(obsContourGraphs)
    ROOT.gPad.Update()
    
    cmstxt = ROOT.TLatex()
    cmstxt.SetTextFont(61)
    cmstxt.SetTextSize(0.07)
    cmstxt.DrawLatexNDC(0.15,0.87,"CMS")
    extratxt = ROOT.TLatex()
    extratxt.SetTextFont(52)
    extratxt.SetTextSize(0.05)
    extratxt.DrawLatexNDC(0.26,0.87,"Preliminary")
    lumitxt = ROOT.TLatex()
    lumitxt.SetTextFont(42)
    lumitxt.SetTextSize(0.05)
    lumitxt.DrawLatexNDC(0.63,0.87,"138 fb^{-1} (13 TeV)")
    sigtxt = ROOT.TLatex()
    sigtxt.SetTextFont(42)
    sigtxt.SetTextSize(0.03)
    if sigtype==files.sigtypes[0]:
        sigtxt.DrawLatexNDC(0.18,0.75,"#eta BR hypothesis")
    else:
        sigtxt.DrawLatexNDC(0.18,0.75,"#eta' BR hypothesis")
    
    # Paint the frame ticks above the color map and contour overlays.
    can1.RedrawAxis()
    can1.Update()
    can1.Draw()
    can1.SaveAs("resobs_"+sigtype+".pdf")


    # Draw Expected limits
    
    can2 = ROOT.TCanvas()
    can2.SetFillColor(0)
    can2.SetBorderMode(0)
    can2.SetFrameFillStyle(0)
    can2.SetFrameBorderMode(0)
    can2.SetTickx(1)
    can2.SetTicky(1)
    can2.SetMargin(0.15,0.20,0.15,0.15)
    can2.cd()
    expFrame = draw_limit_map(can2, hExp, plot_bounds,
                              "Expected log_{10}r_{95}", -2.0, 2.5)

    expCont=make_contour(hExp,   "expCont")
    expCont.SetLineWidth(3)
    expCont.SetLineColorAlpha(ROOT.kBlack,0.7)
    expCont.SetLineStyle(2)
    expContourGraphs = make_contour_graphs(expCont, "expContourGraphs", can2)
    draw_contour_graphs(expContourGraphs)
    ROOT.gPad.Update()

    hExpLoCont = make_contour(hExpLo, "expLoCont")
    hExpLoCont.SetLineWidth(2)
    hExpLoCont.SetLineColorAlpha(ROOT.kBlack,0.7)
    expLoContourGraphs = make_contour_graphs(hExpLoCont, "expLoContourGraphs", can2)
    draw_contour_graphs(expLoContourGraphs)

    hExpHiCont = make_contour(hExpHi, "expHiCont")
    hExpHiCont.SetLineWidth(2)
    hExpHiCont.SetLineColorAlpha(ROOT.kBlack,0.7)
    expHiContourGraphs = make_contour_graphs(hExpHiCont, "expHiContourGraphs", can2)
    draw_contour_graphs(expHiContourGraphs)


    cmstxt.DrawLatexNDC(0.15,0.87,"CMS")
    extratxt.DrawLatexNDC(0.26,0.87,"Preliminary")
    lumitxt.DrawLatexNDC(0.63,0.87,"138 fb^{-1} (13 TeV)")
    if sigtype==files.sigtypes[0]:
        sigtxt.DrawLatexNDC(0.18,0.75,"#eta BR hypothesis")
    else:
        sigtxt.DrawLatexNDC(0.18,0.75,"#eta' BR hypothesis")
    
    # Paint the frame ticks above the color map and contour overlays.
    can2.RedrawAxis()
    can2.Update()
    can2.Draw()
    can2.SaveAs("resexp_"+sigtype+".pdf")

    # Draw xs limits
    can3 = ROOT.TCanvas()
    can3.SetFillColor(0)
    can3.SetFrameBorderMode(0)
    can3.SetTickx(1)
    can3.SetTicky(1)
    can3.SetMargin(0.15,0.20,0.15,0.15)
    can3.cd()
    can3.SetLogz(True)
    xsFrame = draw_limit_map(can3, hObsXs, plot_bounds,
                              "95% CL Excluded #sigma#timesBR [pb]", 0.1, 300)


    draw_contour_graphs(expContourGraphs)
    draw_contour_graphs(obsContourGraphs)
    draw_contour_graphs(expLoContourGraphs)
    draw_contour_graphs(expHiContourGraphs)

    cmstxt.DrawLatexNDC(0.15,0.87,"CMS")
    extratxt.DrawLatexNDC(0.26,0.87,"Preliminary")
    lumitxt.DrawLatexNDC(0.63,0.87,"138 fb^{-1} (13 TeV)")
    if sigtype==files.sigtypes[0]:
        sigtxt.DrawLatexNDC(0.18,0.75,"#eta BR hypothesis")
    else:
        sigtxt.DrawLatexNDC(0.18,0.75,"#eta' BR hypothesis")
    
    # Paint the frame ticks above the color map and contour overlays.
    can3.RedrawAxis()
    can3.Update()
    can3.Draw()
    can3.SaveAs("resobsxs_"+sigtype+".pdf")

    
