#include <TCanvas.h>
#include <TFile.h>
#include <TF1.h>
#include <TH1F.h>
#include <TLatex.h>
#include <TLine.h>
#include <TROOT.h>
#include <TStyle.h>
#include <TTree.h>
#include "offline_plane_trk_dtc.h"

#include <algorithm>
#include <cmath>
#include <iomanip>
#include <limits>
#include <iostream>
#include <string>
#include <vector>

struct ClusterPlaneFitResult {
  int plane_x = -1;
  int plane_y = -1;
  int entries = 0;
  double hist_min = 0.0;
  double hist_max = 0.0;
  double mpv = std::numeric_limits<double>::quiet_NaN();
  double fit_mean = std::numeric_limits<double>::quiet_NaN();
  double fit_sigma = std::numeric_limits<double>::quiet_NaN();
  double fit_chi2_ndf = std::numeric_limits<double>::quiet_NaN();
  double cumulative_mpv_from_plane0 = 0.0;
};

std::vector<int> consecutive_plane_path(int first_plane = 0, int last_plane = 35) {
  std::vector<int> planes;
  for (int plane = std::max(0, first_plane); plane <= std::min(35, last_plane); ++plane) {
    if (plane == 14 || plane == 15) continue;
    planes.push_back(plane);
  }
  return planes;
}

ClusterPlaneFitResult fit_cluster_plane_pair(TTree* clusters,
                                             int plane_x,
                                             int plane_y,
                                             int nbins,
                                             double xmin,
                                             double xmax,
                                             double fit_half_width_ns,
                                             bool draw_labels = true) {
  ClusterPlaneFitResult result;
  result.plane_x = plane_x;
  result.plane_y = plane_y;

  TString hname = Form("h_cluster_timep_%d_%d", plane_x, plane_y);
  auto* old = dynamic_cast<TH1F*>(gROOT->FindObject(hname));
  if (old) delete old;

  Int_t nhp[36];
  Float_t timep[36];
  clusters->SetBranchStatus("*", 0);
  clusters->SetBranchStatus("nhp", 1);
  clusters->SetBranchStatus("timep", 1);
  clusters->SetBranchAddress("nhp", nhp);
  clusters->SetBranchAddress("timep", timep);

  std::vector<double> values;
  const Long64_t nentries = clusters->GetEntries();
  for (Long64_t entry = 0; entry < nentries; ++entry) {
    clusters->GetEntry(entry);
    if (nhp[plane_x] <= 0 || nhp[plane_y] <= 0) continue;
    const double dt = timep[plane_x] - timep[plane_y];
    if (!std::isfinite(dt)) continue;
    values.push_back(dt);
  }

  double hist_min = xmin;
  double hist_max = xmax;
  if (!(xmax > xmin) && !values.empty()) {
    const auto [min_it, max_it] = std::minmax_element(values.begin(), values.end());
    hist_min = *min_it;
    hist_max = *max_it;
    if (hist_max <= hist_min) {
      hist_min -= 0.5;
      hist_max += 0.5;
    } else {
      const double pad = 0.08 * (hist_max - hist_min);
      hist_min -= pad;
      hist_max += pad;
    }
  }
  if (!(hist_max > hist_min)) {
    hist_min = 0.0;
    hist_max = 1.0;
  }
  result.hist_min = hist_min;
  result.hist_max = hist_max;

  auto* h = new TH1F(hname,
                     Form("clusters: plane %d - plane %d;timep[%d] - timep[%d] [ns];clusters",
                          plane_x, plane_y, plane_x, plane_y),
                     nbins, hist_min, hist_max);
  h->SetDirectory(nullptr);
  h->SetLineColor(kBlue + 1);
  h->SetLineWidth(2);
  for (double dt : values) h->Fill(dt);

  result.entries = static_cast<int>(h->GetEntries());
  h->Draw("hist");
  TLatex heading;
  heading.SetNDC(kTRUE);
  heading.SetTextAlign(22);
  heading.SetTextSize(0.043);
  heading.DrawLatex(0.5, 0.965, Form("plane %d - plane %d", plane_x, plane_y));
  heading.SetTextSize(0.042);
  heading.DrawLatex(0.5, 0.91, Form("%s - %s", plane_hardware_labels[plane_x],
                                 plane_hardware_labels[plane_y]));

  if (result.entries <= 0) {
    TLatex label;
    label.SetNDC(kTRUE);
    label.SetTextSize(0.04);
    label.DrawLatex(0.18, 0.82, "no clusters passing plane cut");
    return result;
  }

  const int max_bin = h->GetMaximumBin();
  result.mpv = h->GetBinCenter(max_bin);

  if (result.entries < 20) {
    TLatex label;
    label.SetNDC(kTRUE);
    label.SetTextSize(0.04);
    label.DrawLatex(0.18, 0.82, Form("%d entries: insufficient for fit", result.entries));
    return result;
  }

  double lo = result.mpv - fit_half_width_ns;
  double hi = result.mpv + fit_half_width_ns;
  lo = std::max(lo, h->GetXaxis()->GetXmin());
  hi = std::min(hi, h->GetXaxis()->GetXmax());

  TString fname = Form("g_cluster_timep_%d_%d", plane_x, plane_y);
  auto* old_fit = dynamic_cast<TF1*>(gROOT->FindObject(fname));
  if (old_fit) delete old_fit;
  auto* fit = new TF1(fname, "gaus", lo, hi);
  fit->SetLineColor(kRed + 1);
  fit->SetLineWidth(3);
  fit->SetNpx(1000);
  const int fit_status = h->Fit(fit, "RQ+");
  if (fit_status != 0) {
    TLatex label;
    label.SetNDC(kTRUE);
    label.SetTextSize(0.04);
    label.DrawLatex(0.18, 0.82, Form("Fit failed (status %d)", fit_status));
    return result;
  }
  fit->Draw("same");

  result.fit_mean = fit->GetParameter(1);
  result.fit_sigma = std::abs(fit->GetParameter(2));
  result.fit_chi2_ndf = fit->GetNDF() > 0 ? fit->GetChisquare() / fit->GetNDF() : 0.0;

  auto* mean_line = new TLine(result.fit_mean, 0.0, result.fit_mean, h->GetMaximum() * 0.92);
  mean_line->SetLineColor(kRed + 1);
  mean_line->SetLineStyle(2);
  mean_line->SetLineWidth(2);
  mean_line->Draw("same");

  TLatex label;
  label.SetNDC(kTRUE);
  label.SetTextSize(draw_labels ? 0.035 : 0.045);
  label.DrawLatex(0.16, 0.79, Form("entries = %d", result.entries));
  label.DrawLatex(0.16, 0.74, Form("MPV bin = %.2f ns", result.mpv));
  label.DrawLatex(0.16, 0.69, Form("gaus mean = %.2f ns", result.fit_mean));
  label.DrawLatex(0.16, 0.64, Form("gaus sigma = %.2f ns", result.fit_sigma));

  return result;
}

void plot_cluster_timep_plane_fit(
    const char* input = "custom_sh_time_clusters_123082.root",
    int plane_x = 12,
    int plane_y = 13,
    const char* output = "cluster_timep_plane_fit.png",
    int nbins = 200,
    double xmin = 1.0,
    double xmax = -1.0,
    double fit_half_width_ns = 25.0) {
  gROOT->SetBatch(kTRUE);
  gStyle->SetOptStat(1110);
  gStyle->SetOptTitle(0);
  gStyle->SetStatY(0.85);

  if (plane_x < 0 || plane_x >= 36 || plane_y < 0 || plane_y >= 36) {
    Error("plot_cluster_timep_plane_fit", "plane_x and plane_y must be in [0,35]");
    return;
  }

  TFile f(input, "READ");
  if (f.IsZombie()) {
    Error("plot_cluster_timep_plane_fit", "Could not open input file: %s", input);
    return;
  }

  auto* clusters = dynamic_cast<TTree*>(f.Get("clusters"));
  if (!clusters) {
    Error("plot_cluster_timep_plane_fit", "Could not find tree 'clusters'");
    return;
  }

  TCanvas c("c_cluster_timep_plane_fit", "cluster plane time fit", 1200, 800);
  c.SetLeftMargin(0.12);
  c.SetBottomMargin(0.12);
  c.SetTopMargin(0.15);
  auto result = fit_cluster_plane_pair(clusters, plane_x, plane_y, nbins, xmin, xmax,
                                       fit_half_width_ns);
  c.SaveAs(output);

  std::cout << "Wrote " << output << "\n"
            << "plane_x,plane_y,entries,hist_min,hist_max,mpv,fit_mean,fit_sigma,chi2_ndf\n"
            << result.plane_x << "," << result.plane_y << "," << result.entries << ","
            << result.hist_min << "," << result.hist_max << ","
            << result.mpv << "," << result.fit_mean << "," << result.fit_sigma << ","
            << result.fit_chi2_ndf << "\n";
}

void plot_cluster_timep_consecutive_plane_fits(
    const char* input = "custom_sh_time_clusters_123082.root",
    const char* output_prefix = "cluster_timep_consecutive_plane_fits",
    int first_plane = 0,
    int last_plane = 35,
    int nbins = 200,
    double xmin = 1.0,
    double xmax = -1.0,
    double fit_half_width_ns = 25.0) {
  gROOT->SetBatch(kTRUE);
  gStyle->SetOptStat(1110);
  gStyle->SetOptTitle(0);
  gStyle->SetStatY(0.85);

  auto planes = consecutive_plane_path(first_plane, last_plane);
  if (planes.size() < 2) {
    Error("plot_cluster_timep_consecutive_plane_fits", "empty plane range");
    return;
  }

  TFile f(input, "READ");
  if (f.IsZombie()) {
    Error("plot_cluster_timep_consecutive_plane_fits", "Could not open input file: %s", input);
    return;
  }

  auto* clusters = dynamic_cast<TTree*>(f.Get("clusters"));
  if (!clusters) {
    Error("plot_cluster_timep_consecutive_plane_fits", "Could not find tree 'clusters'");
    return;
  }

  const int npairs = static_cast<int>(planes.size()) - 1;
  const int ncols = 5;
  const int nrows = static_cast<int>(std::ceil(npairs / static_cast<double>(ncols)));
  TCanvas c("c_cluster_timep_consecutive_plane_fits",
            "cluster consecutive plane time fits",
            500 * ncols, 400 * nrows);
  c.Divide(ncols, nrows, 0.001, 0.001);

  std::vector<ClusterPlaneFitResult> results;
  int ipad = 1;
  double cumulative_mpv = 0.0;
  for (int i = 0; i < npairs; ++i) {
    const int plane_x = planes[i];
    const int plane_y = planes[i + 1];
    c.cd(ipad++);
    gPad->SetLeftMargin(0.12);
    gPad->SetBottomMargin(0.12);
    gPad->SetTopMargin(0.15);
    auto result = fit_cluster_plane_pair(clusters, plane_x, plane_y,
                                         nbins, xmin, xmax, fit_half_width_ns,
                                         false);
    cumulative_mpv += result.mpv;
    result.cumulative_mpv_from_plane0 = cumulative_mpv;
    results.push_back(result);
  }

  const TString png = Form("%s.png", output_prefix);
  c.SaveAs(png);

  const TString csv = Form("%s.csv", output_prefix);
  FILE* fp = fopen(csv, "w");
  if (fp) {
    fprintf(fp, "plane_x,plane_y,entries,hist_min,hist_max,mpv,cumulative_mpv_from_plane0,fit_mean,fit_sigma,chi2_ndf\n");
    for (const auto& r : results) {
      fprintf(fp, "%d,%d,%d,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g,%.9g\n",
              r.plane_x, r.plane_y, r.entries, r.hist_min, r.hist_max, r.mpv,
              r.cumulative_mpv_from_plane0, r.fit_mean, r.fit_sigma, r.fit_chi2_ndf);
    }
    fclose(fp);
  }

  std::cout << "Wrote " << png << "\n";
  std::cout << "Wrote " << csv << "\n";
  std::cout << "Consecutive path:";
  for (int plane : planes) std::cout << " " << plane;
  std::cout << "\n\n";
  std::cout << "Cumulative MPV is the sum of pair MPVs along the listed path.\n";
  std::cout << "Pairs with very low entries should not be used for alignment decisions.\n\n";
  std::cout << std::fixed << std::setprecision(2);
  std::cout << std::setw(9) << "pair"
            << std::setw(9) << "entries"
            << std::setw(12) << "MPV(ns)"
            << std::setw(16) << "cumMPV(ns)"
            << std::setw(14) << "fitMean(ns)"
            << std::setw(13) << "sigma(ns)"
            << std::setw(11) << "chi2/ndf"
            << std::setw(18) << "hist range"
            << "\n";
  std::cout << std::string(102, '-') << "\n";
  for (const auto& r : results) {
    const std::string pair = std::to_string(r.plane_x) + "-" + std::to_string(r.plane_y);
    const std::string range = "[" + std::to_string(static_cast<int>(std::lround(r.hist_min))) +
                              "," + std::to_string(static_cast<int>(std::lround(r.hist_max))) + "]";
    std::cout << std::setw(9) << pair
              << std::setw(9) << r.entries
              << std::setw(12) << r.mpv
              << std::setw(16) << r.cumulative_mpv_from_plane0
              << std::setw(14) << r.fit_mean
              << std::setw(13) << r.fit_sigma
              << std::setw(11) << r.fit_chi2_ndf
              << std::setw(18) << range;
    if (r.entries < 20) std::cout << "  low stats";
    std::cout << "\n";
  }
}
