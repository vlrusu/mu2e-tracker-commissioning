#include <TError.h>
#include <TFile.h>
#include <TTree.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <iostream>
#include <vector>

namespace custom_sh_time_clusters {

constexpr int kMaxSh = 100000;
constexpr int kNPlanes = 36;

struct Hit {
  int sid = -1;
  int plane = -1;
  float time = 0.0;
  float edep = 0.0;
};

int plane_from_sid(int sid) {
  return (sid >> 10) & 0x3f;
}

}  // namespace custom_sh_time_clusters

void make_custom_sh_time_clusters(
    const char* input = "/Users/vrusu/mu2edata/nts.mu2e.trk.vst00s000r000n002.123082_000001.root",
    const char* output = "custom_sh_time_clusters.root",
    double cluster_window_ns = 1000.0,
    double min_edep = 0.0004,
    int min_cluster_hits = 4) {
  using namespace custom_sh_time_clusters;

  if (cluster_window_ns <= 0.0) {
    Error("make_custom_sh_time_clusters", "cluster_window_ns must be positive");
    return;
  }
  if (min_cluster_hits < 1) {
    Error("make_custom_sh_time_clusters", "min_cluster_hits must be at least 1");
    return;
  }

  TFile in(input, "READ");
  if (in.IsZombie()) {
    Error("make_custom_sh_time_clusters", "Could not open input file: %s", input);
    return;
  }

  auto* tin = dynamic_cast<TTree*>(in.Get("MakeDigiNtuple/digis"));
  if (!tin) {
    Error("make_custom_sh_time_clusters", "Could not find tree MakeDigiNtuple/digis");
    return;
  }

  Int_t run = 0;
  Int_t srn = 0;
  Int_t evn = 0;
  Int_t nshtot = 0;
  Int_t sh_count = 0;
  Int_t sh_sid[kMaxSh];
  Float_t sh_time[kMaxSh];
  Float_t sh_edep[kMaxSh];

  tin->SetMakeClass(1);
  tin->SetBranchStatus("*", 0);
  tin->SetBranchStatus("run", 1);
  tin->SetBranchStatus("srn", 1);
  tin->SetBranchStatus("evn", 1);
  tin->SetBranchStatus("nshtot", 1);
  tin->SetBranchStatus("sh", 1);
  tin->SetBranchStatus("sh.sid", 1);
  tin->SetBranchStatus("sh.time", 1);
  tin->SetBranchStatus("sh.edep", 1);
  tin->SetBranchAddress("run", &run);
  tin->SetBranchAddress("srn", &srn);
  tin->SetBranchAddress("evn", &evn);
  tin->SetBranchAddress("nshtot", &nshtot);
  tin->SetBranchAddress("sh", &sh_count);
  tin->SetBranchAddress("sh.sid", sh_sid);
  tin->SetBranchAddress("sh.time", sh_time);
  tin->SetBranchAddress("sh.edep", sh_edep);

  TFile out(output, "RECREATE");
  if (out.IsZombie()) {
    Error("make_custom_sh_time_clusters", "Could not create output file: %s", output);
    return;
  }

  TTree tout("clusters", "custom fixed-window sh time clusters");

  Int_t out_run = 0;
  Int_t out_srn = 0;
  Int_t out_evn = 0;
  Int_t cluster_index = 0;
  Int_t nhits = 0;
  Float_t tmin = 0.0;
  Float_t tmax = 0.0;
  Float_t window_start = 0.0;
  Float_t window_end = 0.0;
  Int_t nhp[kNPlanes];
  Float_t timep[kNPlanes];

  tout.Branch("run", &out_run, "run/I");
  tout.Branch("srn", &out_srn, "srn/I");
  tout.Branch("evn", &out_evn, "evn/I");
  tout.Branch("cluster_index", &cluster_index, "cluster_index/I");
  tout.Branch("nhits", &nhits, "nhits/I");
  tout.Branch("tmin", &tmin, "tmin/F");
  tout.Branch("tmax", &tmax, "tmax/F");
  tout.Branch("window_start", &window_start, "window_start/F");
  tout.Branch("window_end", &window_end, "window_end/F");
  tout.Branch("nhp", nhp, "nhp[36]/I");
  tout.Branch("timep", timep, "timep[36]/F");

  Long64_t events_seen = 0;
  Long64_t events_with_selected_hits = 0;
  Long64_t raw_hits_seen = 0;
  Long64_t selected_hits = 0;
  Long64_t clusters_written = 0;
  Long64_t clusters_rejected_min_hits = 0;

  const Long64_t nentries = tin->GetEntries();
  for (Long64_t entry = 0; entry < nentries; ++entry) {
    tin->GetEntry(entry);
    ++events_seen;
    if (sh_count < 0 || sh_count > kMaxSh) {
      Warning("make_custom_sh_time_clusters", "Skipping entry %lld with sh=%d", entry, sh_count);
      continue;
    }

    std::vector<Hit> hits;
    hits.reserve(sh_count);
    for (int i = 0; i < sh_count; ++i) {
      ++raw_hits_seen;
      if (!std::isfinite(sh_time[i])) continue;
      if (sh_edep[i] <= min_edep) continue;
      const int plane = plane_from_sid(sh_sid[i]);
      if (plane < 0 || plane >= kNPlanes) continue;
      hits.push_back({sh_sid[i], plane, sh_time[i], sh_edep[i]});
      ++selected_hits;
    }
    if (!hits.empty()) ++events_with_selected_hits;

    std::sort(hits.begin(), hits.end(), [](const Hit& a, const Hit& b) {
      if (a.time != b.time) return a.time < b.time;
      return a.sid < b.sid;
    });

    out_run = run;
    out_srn = srn;
    out_evn = evn;
    cluster_index = 0;

    size_t ihit = 0;
    while (ihit < hits.size()) {
      std::array<int, kNPlanes> counts{};
      std::array<double, kNPlanes> sums{};

      window_start = hits[ihit].time;
      window_end = window_start + cluster_window_ns;
      tmin = hits[ihit].time;
      tmax = hits[ihit].time;
      nhits = 0;

      while (ihit < hits.size() && hits[ihit].time < window_end) {
        const Hit& hit = hits[ihit];
        counts[hit.plane] += 1;
        sums[hit.plane] += hit.time;
        ++nhits;
        tmax = hit.time;
        ++ihit;
      }

      if (nhits < min_cluster_hits) {
        ++clusters_rejected_min_hits;
        continue;
      }

      for (int plane = 0; plane < kNPlanes; ++plane) {
        nhp[plane] = counts[plane];
        timep[plane] = counts[plane] > 0 ? static_cast<float>(sums[plane] / counts[plane]) : -9999.0f;
      }

      tout.Fill();
      ++cluster_index;
      ++clusters_written;
    }
  }

  out.cd();
  tout.Write();
  out.Close();

  std::cout << "Wrote " << clusters_written << " clusters to " << output << "\n"
            << "input: " << input << "\n"
            << "tree: clusters\n"
            << "cluster window: " << cluster_window_ns << " ns\n"
            << "hit cut: sh.edep > " << min_edep << "\n"
            << "min cluster hits: " << min_cluster_hits << "\n"
            << "events seen: " << events_seen << "\n"
            << "events with selected hits: " << events_with_selected_hits << "\n"
            << "raw sh hits: " << raw_hits_seen << "\n"
            << "selected sh hits: " << selected_hits << "\n"
            << "clusters rejected by min hits: " << clusters_rejected_min_hits << "\n";
}
