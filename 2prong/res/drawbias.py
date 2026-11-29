#!/usr/bin/env python3
"""Pool runbias2 Condor toys and draw pull distributions and bias summaries.

Examples (ROOT is needed only for plotting):
  ./drawbias.py
  ./drawbias.py /home/johnpaul/condor/2prong_bias/LATEST --statistic mean
  ./drawbias.py --no-plots

The default summary uses Gaussian-fitted pull means, as in ../ttw/drawbias.py.
The saved runbias2 pull uses the asymmetric error towards the injected strength:
  (r_hat - mu) / (rLoErr if r_hat >= mu else rHiErr).
No average of batch means/widths and no Gaussian assumption enter the raw moments.
"""
import argparse
import csv
import io
import json
import math
import pathlib
import statistics
import tarfile

DEFAULT_CAMPAIGN = pathlib.Path('/home/johnpaul/condor/2prong_bias/LATEST')


def boolean(value):
    if value not in ('True', 'False'):
        raise ValueError('Invalid boolean in toys.csv: ' + repr(value))
    return value == 'True'


def read_archive(path):
    """Read only metadata and the small CSV; never extract ROOT files or symlinks."""
    status, manifest, tables = None, None, []
    with tarfile.open(str(path), 'r|gz') as archive:
        for member in archive:
            if member.name == 'job_status.json':
                status = json.load(archive.extractfile(member))
            elif member.name == 'results/manifest.json':
                manifest = json.load(archive.extractfile(member))
            elif (member.name.startswith('results/gen_f') and
                  member.name.endswith('/fit_discrete/toys.csv')):
                content = archive.extractfile(member).read().decode('utf-8')
                tables.append(list(csv.DictReader(io.StringIO(content))))
    if status is None:
        raise ValueError('Archive has no job_status.json: ' + str(path))
    return status, manifest, tables


def group_key(job):
    return job['sigtype'], int(job['imass']), float(job['injection']), int(job['generator'])


def aggregate(campaign, latest=False):
    config = json.loads((campaign / 'campaign.json').read_text())
    expected = {job['id']: job for job in config['jobs']}
    if len(expected) != len(config['jobs']):
        raise ValueError('Duplicate logical job IDs in campaign')
    seeds = [job['seed'] for job in expected.values()]
    if len(seeds) != len(set(seeds)):
        raise ValueError('Repeated seeds in campaign; batches are not independent')
    chosen, ignored, unreadable = {}, [], []
    for path in sorted((campaign / 'results').glob('bias_*.tar.gz')):
        try:
            status, manifest, tables = read_archive(path)
        except (OSError, EOFError, tarfile.TarError) as error:
            unreadable.append(dict(archive=str(path), error=str(error)))
            continue
        if status['mode'] != 'run':
            ignored.append(str(path))
            continue
        job = status['job']
        ident = job['id']
        if (status['campaign_id'] != config['campaign_id'] or
                ident not in expected or job != expected[ident]):
            raise ValueError('Campaign/job/seed metadata mismatch: ' + str(path))
        if ident in chosen and not latest:
            raise ValueError('Duplicate attempts for job %d; use --latest to choose '
                             'by completion time, never fit quality.' % ident)
        attempt = (status['finished'], str(path))
        if ident not in chosen or attempt > chosen[ident]['attempt']:
            chosen[ident] = dict(attempt=attempt, status=status, manifest=manifest,
                                 tables=tables, archive=str(path))

    groups, all_rows, masses, failed, missing = {}, [], {}, [], []
    for ident, job in sorted(expected.items()):
        group = groups.setdefault(group_key(job), dict(jobs=[], rows=[],
                                                     returned=[], received=[]))
        group['jobs'].append(job)
        if ident not in chosen:
            missing.append(ident)
            continue
        record = chosen[ident]
        group['returned'].append(ident)
        manifest = record['manifest']
        if manifest and manifest.get('physical_masses'):
            pair = {key: float(manifest['physical_masses'][key])
                    for key in ('wmass', 'pmass')}
            if not all(math.isfinite(value) and value > 0 for value in pair.values()):
                raise ValueError('Invalid physical masses: ' + record['archive'])
            mass_key = job['sigtype'], int(job['imass'])
            if mass_key in masses and any(not math.isclose(masses[mass_key][k], pair[k])
                                         for k in pair):
                raise ValueError('Inconsistent physical masses: ' + record['archive'])
            masses[mass_key] = pair
        reason = None
        if record['status']['runner_exit'] not in (0, 1):
            reason = 'Worker failed (exit %s)' % record['status']['runner_exit']
        elif len(record['tables']) != 1 or not manifest:
            reason = 'Missing or ambiguous toy table/manifest'
        else:
            ensembles = manifest.get('ensembles', [])
            if (len(ensembles) != 1 or ensembles[0]['seed'] != job['seed'] or
                    ensembles[0]['generator'] != job['generator'] or
                    ensembles[0]['injected'] != float(job['injection'])):
                raise ValueError('Generated ensemble metadata mismatch: ' + record['archive'])
            rows = record['tables'][0]
            if (len(rows) != job['toys'] or
                    {int(row['toy_entry']) for row in rows} != set(range(1, job['toys'] + 1))):
                reason = 'Wrong number of toy rows or toy IDs'
        if reason:
            failed.append(dict(job_id=ident, archive=record['archive'], reason=reason))
            continue
        group['received'].append(ident)
        for raw in rows:
            row = dict(sigtype=job['sigtype'], imass=int(job['imass']),
                       injected=float(job['injection']), generator=int(job['generator']),
                       repeat=job['repeat'], seed=job['seed'], job_id=ident,
                       toy_entry=int(raw['toy_entry']), archive=record['archive'])
            row.update({name: boolean(raw[name]) for name in
                        ('scan_complete', 'boundary', 'truncated_interval', 'usable')})
            row.update({name: float(raw[name]) for name in ('r', 'rLoErr', 'rHiErr')})
            row['pull'] = float(raw['pull']) if raw['pull'] else None
            if row['usable']:
                if (not row['scan_complete'] or row['boundary'] or row['truncated_interval'] or
                        not all(math.isfinite(row[k]) for k in ('r', 'rLoErr', 'rHiErr', 'pull')) or
                        row['rLoErr'] <= 0 or row['rHiErr'] <= 0):
                    raise ValueError('Invalid toy marked usable: ' + record['archive'])
                error = row['rLoErr'] if row['r'] >= row['injected'] else row['rHiErr']
                if not math.isclose(row['pull'], (row['r'] - row['injected']) / error,
                                    rel_tol=1e-7, abs_tol=1e-9):
                    raise ValueError('Unexpected pull definition: ' + record['archive'])
            group['rows'].append(row)
            all_rows.append(row)

    summaries = []
    for key, group in sorted(groups.items()):
        sigtype, imass, injected, generator = key
        usable = [row for row in group['rows'] if row['usable']]
        pulls = [row['pull'] for row in usable]
        biases = [row['r'] - injected for row in usable]
        requested = sum(job['toys'] for job in group['jobs'])
        entries = len(group['rows'])
        bad = entries - len(usable)
        width = statistics.stdev(pulls) if len(pulls) > 1 else None
        complete = entries == requested and len(group['received']) == len(group['jobs'])
        summary = dict(sigtype=sigtype, imass=imass, injected=injected,
                       generator=generator, fitter='discrete',
                       expected_batches=len(group['jobs']), returned_batches=len(group['returned']),
                       received_batches=len(group['received']), requested=requested, entries=entries,
                       usable=len(usable), unusable=bad, missing_toys=requested - entries,
                       unusable_fraction=bad / entries if entries else None,
                       missing_or_unusable_fraction=(requested - len(usable)) / requested,
                       incomplete_scan_count=sum(not row['scan_complete'] for row in group['rows']),
                       boundary_count=sum(row['boundary'] for row in group['rows']),
                       truncated_interval_count=sum(row['truncated_interval'] for row in group['rows']),
                       complete=complete,
                       quality_flag=(not complete or bad > .05 * entries),
                       mean_bias=statistics.mean(biases) if biases else None,
                       mean_pull=statistics.mean(pulls) if pulls else None,
                       pull_width=width,
                       mean_pull_error=width / math.sqrt(len(pulls)) if width is not None else None,
                       coverage68=(sum(row['r'] - row['rLoErr'] <= injected <=
                                       row['r'] + row['rHiErr'] for row in usable) / len(usable)
                                   if usable else None))
        summary.update(masses.get((sigtype, imass), dict(wmass=None, pmass=None)))
        summaries.append(summary)
    report = dict(campaign_id=config['campaign_id'], campaign=str(campaign),
                  expected_jobs=len(expected), returned_jobs=len(chosen),
                  missing_job_ids=missing, failed_jobs=failed, ignored_archives=ignored,
                  unreadable_archives=unreadable,
                  pull_definition='(r_hat-mu)/(rLoErr if r_hat>=mu else rHiErr)',
                  groups=summaries)
    return report, groups, all_rows


def write_tables(output, report, rows):
    (output / 'bias_summary.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    for name, records in [('bias_summary.csv', report['groups']), ('bias_toys.csv', rows)]:
        if not records:
            continue
        with open(str(output / name), 'w') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]))
            writer.writeheader()
            # Empty cells rather than nonstandard JSON NaNs for unusable estimates.
            writer.writerows({key: (None if isinstance(value, float) and not math.isfinite(value)
                                    else value) for key, value in row.items()} for row in records)


def print_quality_warnings(report):
    for group in report['groups']:
        reasons = []
        if not group['complete']:
            reasons.append('incomplete: %d/%d toys received, %d/%d batches' %
                           (group['entries'], group['requested'], group['received_batches'],
                            group['expected_batches']))
        if group['entries'] and group['unusable'] > .05 * group['entries']:
            reasons.append('%d/%d returned toys unusable (%.1f%%, above 5%%)' %
                           (group['unusable'], group['entries'], 100 * group['unusable_fraction']))
        if reasons:
            print('WARNING: %s imass=%d, generator=f%d, mu=%g: %s.' %
                  (group['sigtype'], group['imass'], group['generator'], group['injected'],
                   '; '.join(reasons)), flush=True)


def make_plots(output, report, groups, args):
    try:
        import ROOT
    except ImportError as error:
        raise RuntimeError('ROOT is needed for plots; use the drawbias.sh launcher in '
                           '~/condor/2prong_bias, or --no-plots for tables only.') from error
    ROOT.PyConfig.IgnoreCommandLineOptions = True
    ROOT.gROOT.SetBatch(True)
    ROOT.gStyle.SetOptStat(0)
    ROOT.gStyle.SetOptFit(0)
    ROOT.gStyle.SetTextFont(42)
    ROOT.gStyle.SetLabelFont(42, 'XYZ')
    ROOT.gStyle.SetTitleFont(42, 'XYZ')
    pdf = str(output / 'biasfits.pdf')
    book = ROOT.TCanvas('bias_book', '', 700, 550)
    book.Print(pdf + '[')
    colors = [ROOT.kBlack, ROOT.kBlue + 1, ROOT.kRed + 1, ROOT.kGreen + 2,
              ROOT.kMagenta + 1, ROOT.kOrange + 7]
    markers = [20, 21, 22, 23, 29, 33]
    lo, hi = args.pull_range
    summary_canvases = []

    def text(x, y, label, size=.035):
        item = ROOT.TLatex()
        item.SetNDC()
        item.SetTextFont(42)
        item.SetTextSize(size)
        item.DrawLatex(x, y, label)
        return item

    try:
        for number, summary in enumerate(report['groups']):
            key = summary['sigtype'], summary['imass'], summary['injected'], summary['generator']
            pulls = [row['pull'] for row in groups[key]['rows'] if row['usable']]
            h = ROOT.TH1D('pull_%d' % number, '', args.bins, lo, hi)
            h.SetDirectory(0)
            for value in pulls:
                h.Fill(value)
            summary.update(histogram_underflow=int(h.GetBinContent(0)),
                           histogram_overflow=int(h.GetBinContent(args.bins + 1)),
                           gaussian_status='insufficient entries', gaussian_mean=None,
                           gaussian_mean_error=None, gaussian_width=None,
                           gaussian_width_error=None, gaussian_covariance_quality=None)
            fit = None
            if h.Integral() >= 8 and summary['pull_width'] and len(set(pulls)) > 1:
                fit = ROOT.TF1('gaussian_%d' % number, 'gaus', lo, hi)
                width = max((hi - lo) / args.bins, min(summary['pull_width'], (hi - lo) / 2))
                fit.SetParameters(max(h.GetMaximum(), 1.),
                                  max(lo + .01, min(hi - .01, summary['mean_pull'])), width)
                fit.SetParLimits(0, 1e-8, max(100., len(pulls) * 10.))
                fit.SetParLimits(1, lo, hi)
                fit.SetParLimits(2, (hi - lo) / args.bins / 20., 2 * (hi - lo))
                # Binned Poisson likelihood, including empty bins; integrate within bins.
                fitted = h.Fit(fit, 'LQISN0')
                status = int(fitted)
                covariance = int(fitted.CovMatrixStatus())
                valid = (status == 0 and covariance >= 2 and
                         all(math.isfinite(fit.GetParameter(i)) for i in (1, 2)) and
                         fit.GetParameter(2) > 0 and math.isfinite(fit.GetParError(1)) and
                         fit.GetParError(1) > 0)
                summary.update(gaussian_status='ok' if valid else 'fit failed (%d)' % status,
                               gaussian_covariance_quality=covariance)
                if valid:
                    summary.update(gaussian_mean=fit.GetParameter(1),
                                   gaussian_mean_error=fit.GetParError(1),
                                   gaussian_width=fit.GetParameter(2),
                                   gaussian_width_error=fit.GetParError(2))
            book.cd()
            book.Clear()
            book.SetLeftMargin(.13)
            book.SetBottomMargin(.14)
            book.SetTopMargin(.23)
            h.SetTitle('')
            h.GetXaxis().SetTitle('Pull (#hat{r}-#mu)/#sigma_{towards #mu}')
            h.GetYaxis().SetTitle('Toys / %.2g' % ((hi - lo) / args.bins))
            h.SetMarkerStyle(20)
            h.SetMarkerSize(.7)
            h.SetMaximum(max(3., h.GetMaximum() * 1.9))
            h.Draw('E1')
            if summary['gaussian_status'] == 'ok':
                fit.SetLineColor(ROOT.kRed + 1)
                fit.Draw('SAME')
            reco = '#eta' if summary['sigtype'] == 'eta' else "#eta'"
            text(.13, .95, '%s, grid index %d; gen f%d #rightarrow discrete profile; #mu=%g' %
                 (reco, summary['imass'], summary['generator'], summary['injected']))
            if summary['pmass'] is not None:
                text(.13, .90, 'M_{#phi}=%.1f GeV, M_{#omega}=%.3f GeV' %
                     (summary['pmass'], summary['wmass']))
            text(.13, .85, 'Usable %d/%d received (%d requested); batches %d/%d' %
                 (summary['usable'], summary['entries'], summary['requested'],
                  summary['received_batches'], summary['expected_batches']), .031)
            if summary['mean_pull'] is not None:
                text(.18, .71, 'Raw mean %.3f #pm %.3f; sample width %.3f' %
                     (summary['mean_pull'], summary['mean_pull_error'] or 0.,
                      summary['pull_width'] or 0.), .03)
            if summary['gaussian_mean'] is not None:
                text(.18, .66, 'Gaussian mean %.3f #pm %.3f; width %.3f' %
                     (summary['gaussian_mean'], summary['gaussian_mean_error'],
                      summary['gaussian_width']), .03)
            else:
                text(.18, .66, 'Gaussian: ' + summary['gaussian_status'], .03)
            text(.18, .61, 'Outside displayed range: %d below, %d above' %
                 (summary['histogram_underflow'], summary['histogram_overflow']), .03)
            book.Print(pdf)

        # One template-style summary per reconstruction, with separate generating families.
        for sigtype in sorted({row['sigtype'] for row in report['groups']}):
            selected = [row for row in report['groups'] if row['sigtype'] == sigtype]
            generators = sorted({row['generator'] for row in selected})
            points = sorted({row['imass'] for row in selected}, key=lambda index:
                            next((r['pmass'] if r['pmass'] is not None else float(index),
                                  r['wmass'] or 0., index) for r in selected if r['imass'] == index))
            injections = sorted({row['injected'] for row in selected})
            canvas = ROOT.TCanvas('summary_' + sigtype, '', 450 * len(generators), 570)
            canvas.Divide(len(generators), 1, .001, .001)
            keep = []
            for column, generator in enumerate(generators, 1):
                pad = canvas.cd(column)
                pad.SetLeftMargin(.16)
                pad.SetRightMargin(.04)
                pad.SetBottomMargin(.25)
                pad.SetTopMargin(.15)
                pad.SetTicks(1, 1)
                subset = [row for row in selected if row['generator'] == generator]
                value_key = 'gaussian_mean' if args.statistic == 'gaussian' else 'mean_pull'
                error_key = 'gaussian_mean_error' if args.statistic == 'gaussian' else 'mean_pull_error'
                plotted = [r for r in subset if r.get(value_key) is not None and r.get(error_key) is not None]
                span = max([2.] + [1.15 * (abs(r[value_key]) + r[error_key]) for r in plotted])
                frame = ROOT.TH1D('frame_%s_%d' % (sigtype, generator), '', len(points), -.5, len(points) - .5)
                frame.SetDirectory(0)
                frame.SetMinimum(-span)
                frame.SetMaximum(span)
                for i, index in enumerate(points, 1):
                    row = next(r for r in subset if r['imass'] == index)
                    pair = '%.1f, %.3f' % (row['pmass'], row['wmass']) if row['pmass'] else 'masses unavailable'
                    frame.GetXaxis().SetBinLabel(i, '#splitline{i=%d}{%s}' % (index, pair))
                frame.GetXaxis().SetLabelSize(.043)
                frame.GetXaxis().SetTitle('(M_{#phi}, M_{#omega}) [GeV]')
                frame.GetXaxis().SetTitleOffset(1.7)
                frame.GetYaxis().SetTitle('Gaussian pull mean' if args.statistic == 'gaussian' else 'Mean pull')
                frame.GetYaxis().SetTitleOffset(1.4)
                frame.GetYaxis().SetNdivisions(505)
                frame.Draw('AXIS')
                box = ROOT.TBox(-.5, -args.band, len(points) - .5, args.band)
                box.SetFillColorAlpha(ROOT.kGray + 1, .2)
                box.SetLineColor(0)
                box.Draw()
                line = ROOT.TLine(-.5, 0., len(points) - .5, 0.)
                line.SetLineStyle(2)
                line.Draw()
                legend = ROOT.TLegend(.18, .70, .94, .84)
                legend.SetBorderSize(0)
                legend.SetFillStyle(0)
                legend.SetNColumns(2)
                legend.SetTextSize(.039)
                keep.extend([frame, box, line, legend])
                for mu_index, injected in enumerate(injections):
                    rows = [r for r in plotted if r['injected'] == injected]
                    graph = ROOT.TGraphErrors(len(rows))
                    for point_index, row in enumerate(rows):
                        x = (points.index(row['imass']) +
                             (mu_index - (len(injections) - 1) / 2.) * .09)
                        graph.SetPoint(point_index, x, row[value_key])
                        graph.SetPointError(point_index, 0., row[error_key])
                    graph.SetMarkerStyle(markers[mu_index % len(markers)])
                    graph.SetMarkerColor(colors[mu_index % len(colors)])
                    graph.SetLineColor(colors[mu_index % len(colors)])
                    graph.SetMarkerSize(1.15)
                    graph.SetLineWidth(2)
                    if rows:
                        graph.Draw('P SAME')
                    legend.AddEntry(graph, '#mu=%g' % injected, 'p')
                    keep.append(graph)
                legend.Draw()
                reco = '#eta' if sigtype == 'eta' else "#eta'"
                text(.16, .93, '%s reconstruction; generator f%d' % (reco, generator), .044)
                text(.16, .88, 'Fit: discrete profile (combine.txt)', .034)
                bad_fits = sum(r.get(value_key) is None for r in subset)
                if bad_fits:
                    text(.18, .20, '%d points unavailable for this statistic' % bad_fits, .029)
                text(.16, .035, 'Shaded band: #pm%g' % args.band, .027)
                pad.RedrawAxis()
            canvas.Print(pdf)
            summary_canvases.append((sigtype, canvas, keep))
    finally:
        book.Print(pdf + ']')
        book.Close()
    # ROOT has one active PDF device: close the multipage book BEFORE saving
    # standalone PDFs, and retain their drawn objects until those saves finish.
    for sigtype, canvas, references in summary_canvases:
        for extension in ('pdf', 'png'):
            canvas.SaveAs(str(output / ('bias_summary_' + sigtype + '.' + extension)))
        canvas.Close()


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('campaign', nargs='?', type=pathlib.Path, default=DEFAULT_CAMPAIGN)
    parser.add_argument('--out', type=pathlib.Path, help='Default: CAMPAIGN/plots')
    parser.add_argument('--latest', action='store_true', help='Choose latest retry by completion time')
    parser.add_argument('--statistic', choices=['gaussian', 'mean'], default='gaussian')
    parser.add_argument('--no-plots', action='store_true', help='Aggregate tables only; ROOT not required')
    parser.add_argument('--bins', type=int, default=50)
    parser.add_argument('--pull-range', nargs=2, type=float, default=[-5., 5.], metavar=('LOW', 'HIGH'))
    parser.add_argument('--band', type=float, default=.5, help='Shaded visual reference, not an acceptance test')
    args = parser.parse_args()
    if args.bins < 5 or not args.pull_range[0] < args.pull_range[1] or args.band <= 0:
        parser.error('Invalid binning, range, or reference band')
    campaign = args.campaign.expanduser().resolve()
    if not (campaign / 'campaign.json').exists() and (campaign / 'LATEST').exists():
        campaign = (campaign / 'LATEST').resolve()
    output = args.out.expanduser().resolve() if args.out else campaign / 'plots'
    report, groups, rows = aggregate(campaign, args.latest)
    print_quality_warnings(report)
    output.mkdir(parents=True, exist_ok=True)
    report['summary_statistic'] = args.statistic
    report['gaussian_fit_method'] = 'Binned Poisson likelihood with bin integrals, within displayed pull range'
    report['plots_created'] = False
    write_tables(output, report, rows)
    if not args.no_plots:
        make_plots(output, report, groups, args)
        report['plots_created'] = True
        write_tables(output, report, rows)
    print('Returned %d/%d jobs; %d missing; %d failed batches; %d unreadable archives.' %
          (report['returned_jobs'], report['expected_jobs'], len(report['missing_job_ids']),
           len(report['failed_jobs']), len(report['unreadable_archives'])))
    print('Pooled %d toy rows; %d groups; %d with warnings (incomplete or >5%% unusable).' %
          (len(rows), len(report['groups']), sum(r['quality_flag'] for r in report['groups'])))
    if not args.no_plots:
        print('Gaussian fits: %d/%d valid.' %
              (sum(r['gaussian_status'] == 'ok' for r in report['groups']), len(report['groups'])))
    print('OUTPUT ' + str(output))


if __name__ == '__main__':
    main()
