#!/bin/env python3

import ROOT
import files
import argparse
import common.tdrstyle as tdrstyle
import common.common as common
import makesigworkspace as ws
import shlex
import math


def _weighted_median(values_and_weights):
    """Return a weighted median, ignoring non-positive weights."""
    ordered = sorted(
        (value, weight)
        for value, weight in values_and_weights
        if weight > 0.0 and math.isfinite(value) and math.isfinite(weight)
    )
    total = sum(weight for _, weight in ordered)
    if total <= 0.0:
        raise ValueError("cannot compute moments of an empty histogram")

    cumulative = 0.0
    for value, weight in ordered:
        cumulative += weight
        if cumulative >= 0.5 * total:
            return value
    return ordered[-1][0]


def _regularize_covariance(var_x, cov_xy, var_y, min_var_x, min_var_y):
    """Make a 2x2 covariance finite and safely positive definite."""
    var_x = max(var_x if math.isfinite(var_x) else 0.0, min_var_x)
    var_y = max(var_y if math.isfinite(var_y) else 0.0, min_var_y)
    cov_xy = cov_xy if math.isfinite(cov_xy) else 0.0
    max_cov = 0.999 * math.sqrt(var_x * var_y)
    cov_xy = max(-max_cov, min(max_cov, cov_xy))
    return var_x, cov_xy, var_y


def _robust_th2_moments(hist, fit_radius=3.0, iterations=6):
    """Estimate the core location/covariance using clipped, iterated moments."""
    nx = hist.GetNbinsX()
    ny = hist.GetNbinsY()
    points = []
    x_values = []
    y_values = []

    for ix in range(1, nx + 1):
        x = hist.GetXaxis().GetBinCenter(ix)
        for iy in range(1, ny + 1):
            weight = hist.GetBinContent(ix, iy)
            if weight > 0.0 and math.isfinite(weight):
                y = hist.GetYaxis().GetBinCenter(iy)
                points.append((x, y, weight))
                x_values.append((x, weight))
                y_values.append((y, weight))

    if not points:
        raise ValueError("histogram has no positive, finite in-range bin contents")

    mean_x = _weighted_median(x_values)
    mean_y = _weighted_median(y_values)
    mad_x = _weighted_median((abs(x - mean_x), weight) for x, _, weight in points)
    mad_y = _weighted_median((abs(y - mean_y), weight) for _, y, weight in points)

    xbin = hist.GetXaxis().FindBin(mean_x)
    ybin = hist.GetYaxis().FindBin(mean_y)
    xbin = max(1, min(nx, xbin))
    ybin = max(1, min(ny, ybin))
    min_var_x = (hist.GetXaxis().GetBinWidth(xbin) / math.sqrt(12.0)) ** 2
    min_var_y = (hist.GetYaxis().GetBinWidth(ybin) / math.sqrt(12.0)) ** 2

    # 1.4826 * MAD is the Gaussian standard-deviation estimate.  The bin-width
    # floor also handles a core concentrated in only one or two bins.
    var_x = max((1.4826 * mad_x) ** 2, min_var_x)
    var_y = max((1.4826 * mad_y) ** 2, min_var_y)
    cov_xy = 0.0

    for _ in range(max(0, int(iterations))):
        var_x, cov_xy, var_y = _regularize_covariance(
            var_x, cov_xy, var_y, min_var_x, min_var_y
        )
        determinant = var_x * var_y - cov_xy * cov_xy

        selected = []
        total_weight = 0.0
        for x, y, weight in points:
            dx = x - mean_x
            dy = y - mean_y
            radius2 = (
                var_y * dx * dx
                - 2.0 * cov_xy * dx * dy
                + var_x * dy * dy
            ) / determinant
            if radius2 <= fit_radius * fit_radius:
                selected.append((x, y, weight))
                total_weight += weight

        if total_weight <= 0.0:
            break

        new_mean_x = sum(x * weight for x, _, weight in selected) / total_weight
        new_mean_y = sum(y * weight for _, y, weight in selected) / total_weight
        new_var_x = sum(
            weight * (x - new_mean_x) ** 2 for x, _, weight in selected
        ) / total_weight
        new_var_y = sum(
            weight * (y - new_mean_y) ** 2 for _, y, weight in selected
        ) / total_weight
        new_cov_xy = sum(
            weight * (x - new_mean_x) * (y - new_mean_y)
            for x, y, weight in selected
        ) / total_weight

        mean_x, mean_y = new_mean_x, new_mean_y
        var_x, cov_xy, var_y = _regularize_covariance(
            new_var_x, new_cov_xy, new_var_y, min_var_x, min_var_y
        )

    return mean_x, mean_y, var_x, cov_xy, var_y


def gaussian_smooth_th2(
    hist,
    sigma_x=2.0,
    sigma_y=2.0,
    truncate=4.0,
    name=None,
    core_radius=2.5,
    tail_radius=4.0,
    robust_fit_radius=3.0,
    fit_iterations=6,
    preserve_integral=True,
):
    """
    Preserve a robustly estimated Gaussian core and smooth only its tails.

    Parameters
    ----------
    hist : ROOT.TH2
        Input histogram.
    sigma_x, sigma_y : float
        Tail Gaussian standard deviations measured in histogram bins.
    truncate : float
        Kernel radius in standard deviations.
    name : str or None
        Name of the returned histogram.
    core_radius, tail_radius : float
        Mahalanobis radii at which smoothing starts and becomes complete.
    robust_fit_radius : float
        Mahalanobis clipping radius used while estimating the core moments.
    fit_iterations : int
        Number of clipped-moment updates after the median/MAD initialization.
    preserve_integral : bool
        Rescale only bins outside the preserved core to retain the in-range
        integral.  Underflow and overflow bins are always copied unchanged.

    Returns
    -------
    ROOT.TH2
        A smoothed clone of the input histogram.
    """
    if sigma_x <= 0.0 or sigma_y <= 0.0:
        raise ValueError("sigma_x and sigma_y must be positive")
    if truncate <= 0.0:
        raise ValueError("truncate must be positive")
    if core_radius < 0.0 or tail_radius <= core_radius:
        raise ValueError("tail_radius must be greater than core_radius >= 0")
    if robust_fit_radius <= 0.0:
        raise ValueError("robust_fit_radius must be positive")

    if name is None:
        name = f"{hist.GetName()}_gaussian"

    output = hist.Clone(name)
    output.SetDirectory(0)

    nx = hist.GetNbinsX()
    ny = hist.GetNbinsY()
    try:
        mean_x, mean_y, var_x, cov_xy, var_y = _robust_th2_moments(
            hist, robust_fit_radius, fit_iterations
        )
    except ValueError:
        # Empty/non-positive templates have no estimable core; a detached clone
        # is the least surprising and backward-compatible result.
        return output

    determinant = var_x * var_y - cov_xy * cov_xy

    radius_x = max(1, math.ceil(truncate * sigma_x))
    radius_y = max(1, math.ceil(truncate * sigma_y))
    modified_bins = []
    fixed_integral = 0.0

    for ix in range(1, nx + 1):
        x = hist.GetXaxis().GetBinCenter(ix)
        for iy in range(1, ny + 1):
            y = hist.GetYaxis().GetBinCenter(iy)
            dx_core = x - mean_x
            dy_core = y - mean_y
            radius2 = (
                var_y * dx_core * dx_core
                - 2.0 * cov_xy * dx_core * dy_core
                + var_x * dy_core * dy_core
            ) / determinant
            radius = math.sqrt(max(0.0, radius2))

            if radius <= core_radius:
                tail_weight = 0.0
            elif radius >= tail_radius:
                tail_weight = 1.0
            else:
                transition = (radius - core_radius) / (tail_radius - core_radius)
                tail_weight = transition * transition * (3.0 - 2.0 * transition)

            original = hist.GetBinContent(ix, iy)
            original_error = hist.GetBinError(ix, iy)
            if tail_weight == 0.0:
                fixed_integral += original
                continue

            weighted_sum = 0.0
            weight_sum = 0.0
            variance_sum = 0.0
            center_weight = 0.0

            xmin = max(1, ix - radius_x)
            xmax = min(nx, ix + radius_x)
            ymin = max(1, iy - radius_y)
            ymax = min(ny, iy + radius_y)

            for jx in range(xmin, xmax + 1):
                dx = (jx - ix) / sigma_x

                for jy in range(ymin, ymax + 1):
                    dy = (jy - iy) / sigma_y
                    weight = math.exp(-0.5 * (dx * dx + dy * dy))

                    content = hist.GetBinContent(jx, jy)
                    error = hist.GetBinError(jx, jy)

                    weighted_sum += weight * content
                    weight_sum += weight
                    variance_sum += (weight * error) ** 2
                    if jx == ix and jy == iy:
                        center_weight = weight

            if weight_sum > 0.0:
                filtered = weighted_sum / weight_sum
                value = (1.0 - tail_weight) * original + tail_weight * filtered

                # The original bin is also part of the convolution.  Combining
                # its coefficients avoids treating those two terms as independent.
                center_fraction = center_weight / weight_sum
                center_coefficient = (
                    1.0 - tail_weight + tail_weight * center_fraction
                )
                other_variance = max(
                    0.0,
                    variance_sum / (weight_sum * weight_sum)
                    - (center_fraction * original_error) ** 2,
                )
                error = math.sqrt(
                    (center_coefficient * original_error) ** 2
                    + tail_weight * tail_weight * other_variance
                )

                output.SetBinContent(ix, iy, value)
                output.SetBinError(ix, iy, error)
                modified_bins.append((ix, iy))

    if preserve_integral and modified_bins:
        original_integral = hist.Integral(1, nx, 1, ny)
        modified_integral = sum(
            output.GetBinContent(ix, iy) for ix, iy in modified_bins
        )
        target_modified_integral = original_integral - fixed_integral
        if modified_integral != 0.0 and target_modified_integral / modified_integral > 0.0:
            scale = target_modified_integral / modified_integral
            for ix, iy in modified_bins:
                output.SetBinContent(ix, iy, scale * output.GetBinContent(ix, iy))
                output.SetBinError(ix, iy, abs(scale) * output.GetBinError(ix, iy))

    return output


def getExtrema(hists, projx=True):

    if projx:
        hmax=hists[0].ProjectionX().Clone("hmax")
        hmin=hists[0].ProjectionX().Clone("hmin")
        hextre=hists[0].ProjectionX().Clone("hextre")
    else:
        hmax=hists[0].ProjectionY().Clone("hmax")
        hmin=hists[0].ProjectionY().Clone("hmin")
        hextre=hists[0].ProjectionY().Clone("hextre")

    for bin in range(hmax.GetNbinsX()+1):
        hmax.SetBinContent(bin, -999.)
        hmin.SetBinContent(bin, 999.)

    for hist in hists:
        if projx: h=hist.ProjectionX()
        else:     h=hist.ProjectionY()

        h.Scale(1.0 / h.Integral())

        for bin in range(h.GetNbinsX()+1):
            val=h.GetBinContent(bin)
            if val>hmax.GetBinContent(bin):
                hmax.SetBinContent(bin, val)
            if val<hmin.GetBinContent(bin):
                hmin.SetBinContent(bin, val)

    for bin in range(hmin.GetNbinsX()+1):
        minval=hmin.GetBinContent(bin)
        maxval=hmax.GetBinContent(bin)
        hextre.SetBinContent(bin, 0.5*(minval+maxval))
        hextre.SetBinError(bin, 0.5*(maxval-minval))

    return hextre


###### main function ######
if __name__ == "__main__":
    parser = argparse.ArgumentParser(formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument('--doBarrel', help="whether or not to run over the barrel or endcap", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--projectX', help="do the x-axis projection (or do the y-axis projection)", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument('--tail-sigma-x', type=float, default=2.0, help="tail Gaussian width along x, in bins")
    parser.add_argument('--tail-sigma-y', type=float, default=2.0, help="tail Gaussian width along y, in bins")
    parser.add_argument('--core-radius', type=float, default=2.5, help="Mahalanobis radius preserved exactly")
    parser.add_argument('--tail-radius', type=float, default=4.0, help="Mahalanobis radius with full tail smoothing")
    parser.add_argument('--robust-fit-radius', type=float, default=3.0, help="clipping radius for robust core moments")
    parser.add_argument('--fit-iterations', type=int, default=6, help="iterations for robust core moments")
    parser.add_argument('--preserve-smoothing-integral', action=argparse.BooleanOptionalAction, default=True, help="preserve each smoothed histogram's in-range integral")
    args=parser.parse_args()

    # run the makesigworkspace script for to compare against the other file
    ws.main(shlex.split('--fixmasses 0.85 1500. --sigtype eta --region signal --suppress-grid-points 2 3'))

    if args.doBarrel: region="barrel"
    else:             region="endcap"
    
    sigws = common.get_workspace_from_file(files.sigworkspacefn, files.workspacename)
    sigtype = common.get_tnamed_title_from_file(files.sigworkspacefn, "sigtype")

    ROOT.gStyle.SetTitleFont(42)
    ROOT.gStyle.SetTitleFont(42, "XYZ")
    ROOT.gStyle.SetHistLineWidth(2)
    
    h2dOrig=common.get_TH1_from_file("input/signal_1500_0p850.root", "plots/recomass_"+region)

    h2dMorph=[]

    for syst in files.systs:
        th1=common.get_TH1_from_file(files.sigworkspacefn, "recomass_"+region+syst+"m")
        smoothed = gaussian_smooth_th2(
            th1,
            sigma_x=args.tail_sigma_x,
            sigma_y=args.tail_sigma_y,
            core_radius=args.core_radius,
            tail_radius=args.tail_radius,
            robust_fit_radius=args.robust_fit_radius,
            fit_iterations=args.fit_iterations,
            preserve_integral=args.preserve_smoothing_integral,
        )
        h2dMorph.append(smoothed)

    if args.projectX:
        bcan=ROOT.TCanvas("sig_m2p_"+region+"_"+sigtype,"signal",300,300)
    else:
        bcan=ROOT.TCanvas("sig_m2pg_"+region+"_"+sigtype,"signal",300,300)
    bcan.cd()

    if args.projectX:
        h1d=h2dOrig.ProjectionX('h1d')
        h1d.GetXaxis().SetTitle("M(2p) GeV")
    else:
        h1d=h2dOrig.ProjectionY('h1d')
        h1d.GetXaxis().SetTitle("M(2p#gamma) GeV")
    h1d.SetLineColor(ROOT.kBlack)
    h1d.SetLineWidth(2)
    h1d.SetTitle('')
    h1d.SetStats(0)
    h1d.DrawNormalized('E0')

    if args.projectX: hinter=h2dMorph[0].ProjectionX('hinter')
    else:             hinter=h2dMorph[0].ProjectionY('hinter')
    hinter.SetLineColor(ROOT.kBlue)
    hinter.SetLineWidth(2)
    hinter.Scale(1.0 / hinter.Integral())
    hinter.Draw('HIST same')

    hextre=getExtrema(h2dMorph, args.projectX)
    hextre.SetLineColor(ROOT.kBlue)
    hextre.SetLineWidth(2)
    hextre.SetFillColorAlpha(ROOT.kBlue, 0.3)  # transparent gray shading
    hextre.SetStats(0)
    hextre.Draw("E2 same")

    leg = ROOT.TLegend(0.65, 0.75, 0.88, 0.88)
    leg.SetBorderSize(0)
    leg.SetFillColor(0)
    leg.SetTextFont(42)
    leg.SetTextSize(0.04)
    leg.AddEntry(h1d, "Generated", "l")
    leg.AddEntry(hextre, "Interpolated", "lf")
    leg.Draw()

    bcan.Update()
    bcan.SaveAs("./plots/"+bcan.GetName()+".pdf")
