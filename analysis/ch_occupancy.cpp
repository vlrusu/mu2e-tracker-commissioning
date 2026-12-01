#include <TCanvas.h>
#include <TChain.h>
#include <TFile.h>
#include <TH1F.h>
#include <TLegend.h>
#include <TLine.h>
#include <TLatex.h>
#include <TMarker.h>
#include <TROOT.h>
#include <TStyle.h>
#include <TTree.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <limits>
#include <map>
#include <regex>
#include <set>
#include <sstream>
#include <string>
#include <vector>

namespace {

constexpr int kMaxHits = 65536;
constexpr int kMaxSd = 16384;
constexpr int kStrawsPerPanel = 128;
#ifdef OCCUPANCY_USE_SH
constexpr const char* kHitCollection = "sh";
#else
constexpr const char* kHitCollection = "ch";
#endif
constexpr const char* kStationMapPath = "mnid_station_map_from_excel.csv";
constexpr const char* kStationInfoPath = "station_slot_host_from_excel.csv";
constexpr const char* kMnidRcMapPath = "mnid_rc_map_from_excel.csv";
constexpr const char* kMnidHvChannelMapPath = "mnid_hv_channel_map_from_excel.csv";
constexpr const char* kHvOffDefaultsPath = "../mu2e-tracker-lvhv-control-center/hv-off-defaults.json";
constexpr std::array<int, 5> kKnownBadPanels = {26, 63, 64, 86, 138};
constexpr double kEventNs = 100000.0;
constexpr double kTdc0ToNs = 5.0 / 256.0;
constexpr double kNsToS = 1.0e-9;
constexpr double kWarnFractionalChange = 0.5;
constexpr double kMinWarnRateHz = 10.0;

struct HistogramResult {
  std::map<int, TH1F*> hists;
  long long total_selected_hits = 0;
  int first_event = std::numeric_limits<int>::max();
  int last_event = std::numeric_limits<int>::min();
  double first_hit_time = std::numeric_limits<double>::infinity();
  double last_hit_time = -std::numeric_limits<double>::infinity();
};

struct FileData {
  std::string input;
  std::string prefix;
  Color_t color = kBlack;
  HistogramResult result;
};

struct ChannelWarning {
  std::string label;
  int panel = -1;
  int straw = -1;
  double reference_rate_hz = 0.0;
  double other_rate_hz = 0.0;
  double fractional_change = 0.0;
};

struct HotChannel {
  int panel = -1;
  int straw = -1;
  double entries = 0.0;
};

struct StationInfo {
  int slot = -1;
  std::string host;
  std::string psu;
};

struct RcInfo {
  int dtc = -1;
  int roc = -1;
  std::string rc_name;
};

struct HvOffDefaults {
  std::set<int> off;
  std::map<std::string, std::set<int>> hosts;
  std::map<std::string, std::set<int>> stations;
  std::map<std::string, std::set<int>> slots;
};

struct HotBin {
  size_t file_index = 0;
  int bin = -1;
  double x = 0.0;
  double value = 0.0;
};

bool is_known_bad_panel(int panel) {
  return std::find(kKnownBadPanels.begin(), kKnownBadPanels.end(), panel) != kKnownBadPanels.end();
}

bool is_reported_slot(int slot) {
  return slot >= 0;
}

std::string prefix_from_input_path(const std::string& input) {
  const std::string path = !input.empty() && input[0] == '@' ? input.substr(1) : input;
  const size_t slash = path.find_last_of("/\\");
  const std::string base = (slash == std::string::npos) ? path : path.substr(slash + 1);
  const std::string needle = ".120";
  const size_t pos = base.find(needle);
  if (pos != std::string::npos && pos + 7 <= base.size()) return base.substr(pos + 1, 6);
  for (const std::string& suffix : {std::string(".root"), std::string(".txt")}) {
    if (base.size() >= suffix.size() && base.substr(base.size() - suffix.size()) == suffix) {
      return base.substr(0, base.size() - suffix.size());
    }
  }
  return base;
}

bool looks_like_number(const std::string& s) {
  if (s.empty()) return false;
  char* end = nullptr;
  std::strtod(s.c_str(), &end);
  return end && *end == '\0';
}

bool parse_channel_threshold_arg(const std::string& arg, double& threshold) {
  const std::string prefix = "channel_threshold=";
  if (arg.rfind(prefix, 0) != 0) return false;
  const std::string value = arg.substr(prefix.size());
  if (!looks_like_number(value)) return false;
  threshold = std::stod(value);
  return true;
}

bool parse_top_channels_arg(const std::string& arg, int& top_channels) {
  const std::string prefix = "top_channels=";
  if (arg.rfind(prefix, 0) != 0) return false;
  const std::string value = arg.substr(prefix.size());
  if (!looks_like_number(value)) return false;
  top_channels = std::stoi(value);
  return true;
}

bool parse_event_rate_arg(const std::string& arg, double& event_rate) {
  const std::string prefix = "event_rate=";
  if (arg.rfind(prefix, 0) != 0) return false;
  const std::string value = arg.substr(prefix.size());
  if (!looks_like_number(value)) return false;
  event_rate = std::stod(value);
  return true;
}

bool parse_prescale_arg(const std::string& arg, double& prescale) {
  const std::string prefix = "prescale=";
  if (arg.rfind(prefix, 0) != 0) return false;
  const std::string value = arg.substr(prefix.size());
  if (!looks_like_number(value)) return false;
  prescale = std::stod(value);
  return true;
}

std::string trim_copy(const std::string& s) {
  const std::string whitespace = " \t\r\n";
  const size_t first = s.find_first_not_of(whitespace);
  if (first == std::string::npos) return "";
  const size_t last = s.find_last_not_of(whitespace);
  return s.substr(first, last - first + 1);
}

std::string strip_line_comments(const std::string& text) {
  std::istringstream input(text);
  std::ostringstream output;
  std::string line;
  while (std::getline(input, line)) {
    const size_t comment = line.find("//");
    output << line.substr(0, comment) << '\n';
  }
  return output.str();
}

std::set<int> parse_integer_list(const std::string& text) {
  std::set<int> values;
  static const std::regex integer_re(R"(-?\d+)");
  for (std::sregex_iterator it(text.begin(), text.end(), integer_re), end; it != end; ++it) {
    values.insert(std::stoi(it->str()));
  }
  return values;
}

std::string object_body(const std::string& text, const std::string& key) {
  const std::string quoted_key = "\"" + key + "\"";
  const size_t key_pos = text.find(quoted_key);
  if (key_pos == std::string::npos) return "";
  const size_t begin = text.find('{', key_pos + quoted_key.size());
  if (begin == std::string::npos) return "";

  int depth = 0;
  for (size_t pos = begin; pos < text.size(); ++pos) {
    if (text[pos] == '{') {
      ++depth;
    } else if (text[pos] == '}' && --depth == 0) {
      return text.substr(begin + 1, pos - begin - 1);
    }
  }
  return "";
}

std::map<std::string, std::set<int>> parse_channel_groups(const std::string& text,
                                                           const std::string& section) {
  std::map<std::string, std::set<int>> groups;
  const std::string body = object_body(text, section);
  static const std::regex entry_re(R"json("([^"\n]+)"\s*:\s*\[([^\]]*)\])json");
  for (std::sregex_iterator it(body.begin(), body.end(), entry_re), end; it != end; ++it) {
    const auto values = parse_integer_list((*it)[2].str());
    groups[(*it)[1].str()].insert(values.begin(), values.end());
  }
  return groups;
}

HvOffDefaults load_hv_off_defaults(const std::string& path) {
  std::ifstream in(path);
  HvOffDefaults defaults;
  if (!in) return defaults;

  const std::string text = strip_line_comments(
      std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>()));
  static const std::regex off_re(R"json("off"\s*:\s*\[([^\]]*)\])json");
  std::smatch match;
  if (std::regex_search(text, match, off_re)) defaults.off = parse_integer_list(match[1].str());
  defaults.hosts = parse_channel_groups(text, "hosts");
  defaults.stations = parse_channel_groups(text, "stations");
  defaults.slots = parse_channel_groups(text, "slots");
  return defaults;
}

bool contains_channel(const std::map<std::string, std::set<int>>& groups,
                      const std::string& key,
                      int channel) {
  const auto group = groups.find(key);
  return group != groups.end() && group->second.count(channel);
}

std::map<int, int> load_station_map(const std::string& path) {
  std::ifstream in(path);
  std::map<int, int> mnid_to_station;
  if (!in) return mnid_to_station;

  std::string line;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::stringstream ss(line);
    std::string mnid_text;
    std::string station_text;
    if (!std::getline(ss, mnid_text, ',')) continue;
    if (!std::getline(ss, station_text)) continue;
    mnid_to_station[std::stoi(trim_copy(mnid_text))] = std::stoi(trim_copy(station_text));
  }
  return mnid_to_station;
}

std::map<int, std::vector<int>> invert_station_map(const std::map<int, int>& mnid_to_station) {
  std::map<int, std::vector<int>> station_to_panels;
  for (const auto& kv : mnid_to_station) {
    station_to_panels[kv.second].push_back(kv.first);
  }
  for (auto& kv : station_to_panels) {
    std::sort(kv.second.begin(), kv.second.end());
  }
  return station_to_panels;
}

std::map<int, StationInfo> load_station_info(const std::string& path) {
  std::ifstream in(path);
  std::map<int, StationInfo> station_info;
  if (!in) return station_info;

  std::string line;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::stringstream ss(line);
    std::string station_text;
    std::string slot_text;
    std::string host_text;
    std::string psu_text;
    if (!std::getline(ss, station_text, ',')) continue;
    if (!std::getline(ss, slot_text, ',')) continue;
    if (!std::getline(ss, host_text, ',')) continue;
    if (!std::getline(ss, psu_text)) psu_text.clear();
    station_info[std::stoi(trim_copy(station_text))] = {
        std::stoi(trim_copy(slot_text)),
        trim_copy(host_text),
        trim_copy(psu_text),
    };
  }
  return station_info;
}

std::map<int, RcInfo> load_mnid_rc_info(const std::string& path) {
  std::ifstream in(path);
  std::map<int, RcInfo> mnid_rc_info;
  if (!in) return mnid_rc_info;

  std::string line;
  while (std::getline(in, line)) {
    if (line.empty() || line[0] == '#') continue;
    std::stringstream ss(line);
    std::string mnid_text;
    std::string dtc_text;
    std::string roc_text;
    std::string rc_text;
    if (!std::getline(ss, mnid_text, ',')) continue;
    if (!std::getline(ss, dtc_text, ',')) continue;
    if (!std::getline(ss, roc_text, ',')) continue;
    if (!std::getline(ss, rc_text)) continue;
    mnid_rc_info[std::stoi(trim_copy(mnid_text))] = {
        std::stoi(trim_copy(dtc_text)),
        std::stoi(trim_copy(roc_text)),
        trim_copy(rc_text),
    };
  }
  return mnid_rc_info;
}

std::string station_tag(int station) {
  if (station < 0) return "unmapped";
  return Form("station_%02d", station);
}

std::string station_output_name(const std::string& prefix, bool have_overlays, int station) {
  const std::string stem = prefix + "_" + kHitCollection + "_straw_occupancy_per_panel";
  if (have_overlays) {
    return stem + "_overlay_" + station_tag(station) + ".png";
  }
  return stem + "_" + station_tag(station) + ".png";
}

std::string root_safe_name(const std::string& text) {
  std::string out = text;
  for (char& ch : out) {
    if (!std::isalnum(static_cast<unsigned char>(ch))) ch = '_';
  }
  return out;
}

std::string tracker_number_from_host(const std::string& host) {
  const std::string prefix = "mu2e-trk-";
  if (host.rfind(prefix, 0) == 0) return host.substr(prefix.size());
  return host;
}

std::string psu_number_from_host(const std::string& host) {
  const std::string prefix = "mu2e-trk-psu";
  if (host.rfind(prefix, 0) == 0) return host.substr(prefix.size());
  const std::string legacy_prefix = "trackerpi";
  if (host.rfind(legacy_prefix, 0) == 0) return host.substr(legacy_prefix.size());
  return host;
}

std::set<int> find_hv_off_panels(const HvOffDefaults& defaults,
                                 const std::map<int, int>& mnid_to_station,
                                 const std::map<int, StationInfo>& station_info,
                                 const std::map<int, int>& mnid_hv_channel) {
  std::set<int> panels;
  for (const auto& panel_channel : mnid_hv_channel) {
    const int panel = panel_channel.first;
    const int channel = panel_channel.second;
    bool is_off = defaults.off.count(channel);

    const auto station_it = mnid_to_station.find(panel);
    if (station_it != mnid_to_station.end()) {
      const int station = station_it->second;
      is_off = is_off || contains_channel(defaults.stations, std::to_string(station), channel);

      const auto info_it = station_info.find(station);
      if (info_it != station_info.end()) {
        is_off = is_off || contains_channel(defaults.slots,
                                             std::to_string(info_it->second.slot), channel);
        if (!info_it->second.psu.empty()) {
          const std::string host = "psu" + psu_number_from_host(info_it->second.psu);
          is_off = is_off || contains_channel(defaults.hosts, host, channel);
        }
      }
    }
    if (is_off) panels.insert(panel);
  }
  return panels;
}

std::string panel_label(int panel,
                        const std::map<int, int>& mnid_to_station,
                        const std::map<int, StationInfo>& station_info,
                        const std::map<int, RcInfo>& mnid_rc_info,
                        const std::map<int, int>& mnid_hv_channel) {
  std::ostringstream label;
  label << "mnid " << panel;

  auto station_it = mnid_to_station.find(panel);
  if (station_it != mnid_to_station.end()) {
    const int station = station_it->second;
    label << " station " << station;
    auto info_it = station_info.find(station);
    if (info_it != station_info.end()) {
      if (info_it->second.slot >= 0) label << " slot " << info_it->second.slot;
      if (!info_it->second.host.empty()) {
        label << " trk " << tracker_number_from_host(info_it->second.host);
      }
      if (!info_it->second.psu.empty()) {
        label << " psu " << psu_number_from_host(info_it->second.psu);
      }
    }
  }

  auto rc_it = mnid_rc_info.find(panel);
  if (rc_it != mnid_rc_info.end()) {
    label << " DTC" << rc_it->second.dtc << " Link" << rc_it->second.roc;
  }

  auto hv_it = mnid_hv_channel.find(panel);
  if (hv_it != mnid_hv_channel.end()) {
    label << " HV channel " << hv_it->second;
  }

  return label.str();
}

void draw_panel_set(const std::vector<FileData>& files,
                    const std::vector<int>& panels,
                    bool have_overlays,
                    bool log_y,
                    bool mark_hot_channel,
                    const std::string& output) {
  if (panels.empty()) return;

  const int npanels = static_cast<int>(panels.size());
  const int ncols = std::max(1, static_cast<int>(std::ceil(std::sqrt(npanels))));
  const int nrows = std::max(1, static_cast<int>(std::ceil(static_cast<double>(npanels) / ncols)));
  const int canvas_width = std::max(1200, 600 * ncols);
  const int canvas_height = std::max(900, 450 * nrows);

  const std::string canvas_name = "c_" + root_safe_name(output);
  const std::string canvas_title = std::string(kHitCollection) + " straw occupancy per panel";
  TCanvas c(canvas_name.c_str(), canvas_title.c_str(), canvas_width, canvas_height);
  c.Divide(ncols, nrows, 0.001, 0.001);

  int ipad = 1;
  for (int panel : panels) {
    c.cd(ipad);
    gPad->SetLeftMargin(0.12);
    gPad->SetRightMargin(0.03);
    gPad->SetTopMargin(0.08);
    gPad->SetBottomMargin(0.12);
    gPad->SetLogy(log_y);

    std::vector<TH1F*> panel_hists;
    for (const auto& file : files) {
      auto it = file.result.hists.find(panel);
      panel_hists.push_back(it != file.result.hists.end() ? it->second : nullptr);
    }

    TH1F* href = nullptr;
    for (TH1F* h : panel_hists) {
      if (h) {
        href = h;
        break;
      }
    }
    if (!href) {
      ++ipad;
      continue;
    }

    href->GetXaxis()->SetTitleSize(0.05);
    href->GetYaxis()->SetTitleSize(0.05);
    href->GetXaxis()->SetLabelSize(0.04);
    href->GetYaxis()->SetLabelSize(0.04);
    href->GetXaxis()->SetNdivisions(505);

    double ymax = 0.0;
    double ymin_positive = std::numeric_limits<double>::infinity();
    for (TH1F* h : panel_hists) {
      if (!h) continue;
      ymax = std::max(ymax, static_cast<double>(h->GetMaximum()));
      for (int bin = 1; bin <= h->GetNbinsX(); ++bin) {
        const double content = h->GetBinContent(bin);
        if (content > 0.0) ymin_positive = std::min(ymin_positive, content);
      }
    }
    if (log_y) {
      const double ymin = std::isfinite(ymin_positive) ? ymin_positive * 0.5 : 0.1;
      href->SetMinimum(ymin);
      href->SetMaximum(ymax > ymin ? ymax * 3.0 : ymin * 10.0);
      href->GetYaxis()->SetMoreLogLabels(kTRUE);
    } else {
      href->SetMinimum(0.0);
      href->SetMaximum(ymax > 0.0 ? ymax * 1.1 : 1.0);
    }
    href->DrawCopy("hist");
    for (size_t i = 0; i < panel_hists.size(); ++i) {
      TH1F* h = panel_hists[i];
      if (!h || h == href) continue;
      h->DrawCopy("hist same");
    }

    HotBin hot;
    if (mark_hot_channel) {
      for (size_t i = 0; i < panel_hists.size(); ++i) {
        TH1F* h = panel_hists[i];
        if (!h) continue;
        for (int bin = 1; bin <= h->GetNbinsX(); ++bin) {
          const double value = h->GetBinContent(bin);
          if (value > hot.value) {
            hot.file_index = i;
            hot.bin = bin;
            hot.x = h->GetBinCenter(bin);
            hot.value = value;
          }
        }
      }
      if (hot.bin > 0) {
        const double ylow = href->GetMinimum();
        const double yhigh = href->GetMaximum() * (log_y ? 0.7 : 0.92);
        TLine line(hot.x, ylow, hot.x, yhigh);
        line.SetLineColor(kMagenta + 2);
        line.SetLineStyle(2);
        line.SetLineWidth(2);
        line.Draw();

        TMarker marker(hot.x, hot.value, 29);
        marker.SetMarkerColor(kMagenta + 2);
        marker.SetMarkerSize(1.3);
        marker.Draw();

        TLatex label;
        label.SetNDC(kTRUE);
        label.SetTextSize(0.038);
        label.SetTextColor(kMagenta + 2);
        const char* quantity = std::string(href->GetYaxis()->GetTitle()).find("Rate") != std::string::npos
                                   ? "rate"
                                   : "hits";
        if (have_overlays && hot.file_index < files.size()) {
          label.DrawLatex(0.16, 0.86,
                          Form("hot straw %d: %.3g %s (%s)",
                               static_cast<int>(std::lround(hot.x)), hot.value, quantity,
                               files[hot.file_index].prefix.c_str()));
        } else {
          label.DrawLatex(0.16, 0.86,
                          Form("hot straw %d: %.3g %s",
                               static_cast<int>(std::lround(hot.x)), hot.value, quantity));
        }
      }
    }

    if (have_overlays) {
      TLegend leg(0.55, 0.72, 0.97, 0.95);
      leg.SetBorderSize(0);
      leg.SetFillStyle(0);
      leg.SetTextSize(0.03);
      if (panel_hists[0]) leg.AddEntry(panel_hists[0], files[0].prefix.c_str(), "l");
      for (size_t i = 1; i < files.size(); ++i) {
        if (panel_hists[i]) leg.AddEntry(panel_hists[i], files[i].prefix.c_str(), "l");
      }
      leg.Draw();
    }
    ++ipad;
  }

  while (ipad <= ncols * nrows) {
    c.cd(ipad);
    gPad->Clear();
    ++ipad;
  }

  c.SaveAs(output.c_str());
}

HistogramResult collect_histograms(TTree* t,
                                   double edep_threshold,
                                   Color_t color,
                                   int line_width,
                                   bool collect_livetime,
                                   const std::string& input) {
  Int_t evn = 0;
  Int_t nhits = 0;
  Int_t hit_sid[kMaxHits];
  Int_t hit_mnid[kMaxHits];
  Float_t hit_edep[kMaxHits];
  Int_t nsd = 0;
  Int_t sd_tdc0[kMaxSd];

  t->ResetBranchAddresses();
  t->SetMakeClass(1);
  t->SetBranchStatus("*", 0);
  t->SetBranchStatus("evn", 1);
  const std::string sid_branch = std::string(kHitCollection) + ".sid";
  const std::string mnid_branch = std::string(kHitCollection) + ".mnid";
  const std::string edep_branch = std::string(kHitCollection) + ".edep";
  t->SetBranchStatus(kHitCollection, 1);
  t->SetBranchStatus(sid_branch.c_str(), 1);
  t->SetBranchStatus(mnid_branch.c_str(), 1);
  t->SetBranchStatus(edep_branch.c_str(), 1);
  t->SetBranchAddress("evn", &evn);
  t->SetBranchAddress(kHitCollection, &nhits);
  t->SetBranchAddress(sid_branch.c_str(), hit_sid);
  t->SetBranchAddress(mnid_branch.c_str(), hit_mnid);
  t->SetBranchAddress(edep_branch.c_str(), hit_edep);
  if (collect_livetime) {
    t->SetBranchStatus("sd", 1);
    t->SetBranchStatus("sd.tdc0", 1);
    t->SetBranchAddress("sd", &nsd);
    t->SetBranchAddress("sd.tdc0", sd_tdc0);
  }

  HistogramResult result;
  const Long64_t nentries = t->GetEntries();
  const Long64_t progress_step = std::max<Long64_t>(1, nentries / 10);
  for (Long64_t entry = 0; entry < nentries; ++entry) {
    t->GetEntry(entry);
    result.first_event = std::min(result.first_event, static_cast<int>(evn));
    result.last_event = std::max(result.last_event, static_cast<int>(evn));
    if (collect_livetime && nsd >= 0 && nsd <= kMaxSd) {
      for (int i = 0; i < nsd; ++i) {
        const double time_ns =
            static_cast<double>(evn) * kEventNs + sd_tdc0[i] * kTdc0ToNs;
        result.first_hit_time = std::min(result.first_hit_time, time_ns);
        result.last_hit_time = std::max(result.last_hit_time, time_ns);
      }
    }
    if (nhits < 0 || nhits > kMaxHits) continue;
    for (int i = 0; i < nhits; ++i) {
      if (edep_threshold > 0.0 && hit_edep[i] <= edep_threshold) continue;
      ++result.total_selected_hits;
      const int panel = hit_mnid[i];
      const int straw_in_panel = (hit_sid[i] & 0x7f);
      auto hist_it = result.hists.find(panel);
      if (hist_it == result.hists.end()) {
        auto* h = new TH1F(Form("h_panel_%d_%d", panel, color),
                           Form("mnid %d;straw in panel (sid&0x7f);Hits", panel),
                           kStrawsPerPanel, -0.5, kStrawsPerPanel - 0.5);
        h->SetDirectory(nullptr);
        h->SetLineColor(color);
        h->SetLineWidth(line_width);
        h->SetFillStyle(0);
        hist_it = result.hists.emplace(panel, h).first;
      }
      hist_it->second->Fill(straw_in_panel);
    }
    if ((entry + 1) % progress_step == 0 || entry + 1 == nentries) {
      const int percent = nentries > 0 ? static_cast<int>(100 * (entry + 1) / nentries) : 100;
      std::cout << "\rReading " << input << ": " << percent << "%" << std::flush;
    }
  }
  if (nentries > 0) std::cout << "\n";
  return result;
}

bool scale_histograms_by_event_rate(FileData& file, double event_rate, double prescale) {
  const auto& result = file.result;
  const int event_span = result.last_event - result.first_event;
  if (event_span <= 0) {
    std::cerr << "Could not determine positive event span for " << file.input
              << " (first_evn=" << result.first_event
              << ", last_evn=" << result.last_event << ")\n";
    return false;
  }
  const double denominator = static_cast<double>(event_span) / (event_rate * 1000.0);
  const double scale = prescale / denominator;
  for (auto& kv : file.result.hists) {
    kv.second->Scale(scale);
  }
  return true;
}

bool fill_file_data(FileData& data,
                    double edep_threshold,
                    int line_width,
                    bool collect_livetime) {
  if (!data.input.empty() && data.input[0] == '@') {
    const std::string list_path = data.input.substr(1);
    std::ifstream list(list_path);
    if (!list) {
      std::cerr << "Could not open input list: " << list_path << "\n";
      return false;
    }

    TChain chain("MakeDigiNtuple/digis");
    std::string path;
    int files_added = 0;
    while (std::getline(list, path)) {
      path = trim_copy(path);
      if (path.empty() || path[0] == '#') continue;
      if (chain.Add(path.c_str()) == 0) {
        std::cerr << "Could not add ROOT file from " << list_path << ": " << path << "\n";
        return false;
      }
      ++files_added;
    }
    if (files_added == 0) {
      std::cerr << "Input list contains no ROOT files: " << list_path << "\n";
      return false;
    }
    std::cout << "Reading group " << list_path << " (" << files_added << " files)\n";
    data.result = collect_histograms(
        &chain, edep_threshold, data.color, line_width, collect_livetime, list_path);
    return true;
  }

  TFile f(data.input.c_str(), "READ");
  if (f.IsZombie()) {
    std::cerr << "Could not open input file: " << data.input << "\n";
    return false;
  }
  auto* t = dynamic_cast<TTree*>(f.Get("MakeDigiNtuple/digis"));
  if (!t) {
    std::cerr << "Could not find tree MakeDigiNtuple/digis in " << data.input << "\n";
    return false;
  }
  data.result = collect_histograms(
      t, edep_threshold, data.color, line_width, collect_livetime, data.input);
  return true;
}

std::vector<ChannelWarning> find_large_rate_changes(const std::string& label,
                                                    const std::map<int, TH1F*>& reference_hists,
                                                    const std::map<int, TH1F*>& other_hists) {
  std::vector<ChannelWarning> warnings;
  for (const auto& kv : reference_hists) {
    const int panel = kv.first;
    auto it2 = other_hists.find(panel);
    if (it2 == other_hists.end()) continue;
    TH1F* h1 = kv.second;
    TH1F* h2 = it2->second;
    const int nbins = std::min(h1->GetNbinsX(), h2->GetNbinsX());
    for (int bin = 1; bin <= nbins; ++bin) {
      const double rate1 = h1->GetBinContent(bin);
      const double rate2 = h2->GetBinContent(bin);
      if (rate1 <= 0.0 && rate2 <= 0.0) continue;
      if (std::max(rate1, rate2) < kMinWarnRateHz) continue;
      double frac = 0.0;
      if (rate1 > 0.0) {
        frac = std::abs(rate2 - rate1) / rate1;
      } else {
        frac = std::numeric_limits<double>::infinity();
      }
      if (frac > kWarnFractionalChange) {
        warnings.push_back({label, panel, bin - 1, rate1, rate2, frac});
      }
    }
  }
  std::sort(warnings.begin(), warnings.end(), [](const ChannelWarning& a, const ChannelWarning& b) {
    if (a.fractional_change != b.fractional_change) return a.fractional_change > b.fractional_change;
    if (a.label != b.label) return a.label < b.label;
    if (a.panel != b.panel) return a.panel < b.panel;
    return a.straw < b.straw;
  });
  return warnings;
}

std::vector<HotChannel> find_hot_channels(const std::map<int, TH1F*>& hists, double threshold) {
  std::vector<HotChannel> channels;
  for (const auto& kv : hists) {
    const int panel = kv.first;
    TH1F* hist = kv.second;
    for (int bin = 1; bin <= hist->GetNbinsX(); ++bin) {
      const double entries = hist->GetBinContent(bin);
      if (entries > threshold) channels.push_back({panel, bin - 1, entries});
    }
  }
  std::sort(channels.begin(), channels.end(), [](const HotChannel& a, const HotChannel& b) {
    if (a.entries != b.entries) return a.entries > b.entries;
    if (a.panel != b.panel) return a.panel < b.panel;
    return a.straw < b.straw;
  });
  return channels;
}

std::string hot_channel_label(const HotChannel& channel,
                              const std::map<int, int>& mnid_to_station,
                              const std::map<int, StationInfo>& station_info,
                              const std::map<int, RcInfo>& mnid_rc_info) {
  std::ostringstream line;
  line << "mnid " << channel.panel;
  auto station_it = mnid_to_station.find(channel.panel);
  if (station_it != mnid_to_station.end()) {
    auto info_it = station_info.find(station_it->second);
    if (info_it != station_info.end() && !info_it->second.host.empty()) {
      line << " trk " << tracker_number_from_host(info_it->second.host);
    }
  }
  auto rc_it = mnid_rc_info.find(channel.panel);
  if (rc_it != mnid_rc_info.end()) {
    line << " DTC" << rc_it->second.dtc << " link " << rc_it->second.roc;
  }
  line << " straw " << channel.straw << " entries=" << channel.entries;
  return line.str();
}

void print_hot_channels_grouped(const std::vector<HotChannel>& channels,
                                const std::map<int, int>& mnid_to_station,
                                const std::map<int, StationInfo>& station_info,
                                const std::map<int, RcInfo>& mnid_rc_info) {
  std::map<std::string, std::vector<HotChannel>> grouped;
  for (const auto& channel : channels) {
    std::ostringstream key;
    auto station_it = mnid_to_station.find(channel.panel);
    std::string trk = "unknown";
    if (station_it != mnid_to_station.end()) {
      auto info_it = station_info.find(station_it->second);
      if (info_it != station_info.end() && !info_it->second.host.empty()) {
        trk = tracker_number_from_host(info_it->second.host);
      }
    }
    key << "trk " << trk;
    auto rc_it = mnid_rc_info.find(channel.panel);
    if (rc_it != mnid_rc_info.end()) {
      key << " DTC" << rc_it->second.dtc;
    } else {
      key << " DTC?";
    }
    grouped[key.str()].push_back(channel);
  }

  for (const auto& kv : grouped) {
    std::cout << "  " << kv.first << ":\n";
    for (const auto& channel : kv.second) {
      std::cout << "    "
                << hot_channel_label(channel, mnid_to_station, station_info, mnid_rc_info)
                << "\n";
    }
  }
}

void print_top_hot_channels(const std::vector<HotChannel>& channels,
                            int max_channels,
                            const std::map<int, int>& mnid_to_station,
                            const std::map<int, StationInfo>& station_info,
                            const std::map<int, RcInfo>& mnid_rc_info) {
  const int nprint = std::min(max_channels, static_cast<int>(channels.size()));
  for (int i = 0; i < nprint; ++i) {
    std::cout << "  " << (i + 1) << ". "
              << hot_channel_label(channels[i], mnid_to_station, station_info, mnid_rc_info)
              << "\n";
  }
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 2 || argc > 10) {
    std::cerr << "Usage: " << argv[0]
              << " <input.root> [edep_threshold] [input2.root] [input3.root] [log]"
              << " [mark_hot] [channel_threshold=N] [top_channels=N] [event_rate=N] [prescale=N]\n";
    return 1;
  }

  const std::string input = argv[1];
  const std::string prefix = prefix_from_input_path(input);
  double edep_threshold = 0.001;
  bool log_y = false;
  bool mark_hot_channel = false;
  double channel_threshold = -1.0;
  int top_channels = 0;
  double event_rate = -1.0;
  double prescale = 1.0;
  std::vector<std::string> extra_inputs;
  for (int i = 2; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg == "log") {
      log_y = true;
    } else if (arg == "mark_hot" || arg == "mark_highest_rate_channel") {
      mark_hot_channel = true;
    } else if (parse_channel_threshold_arg(arg, channel_threshold)) {
    } else if (parse_top_channels_arg(arg, top_channels)) {
    } else if (parse_event_rate_arg(arg, event_rate)) {
    } else if (parse_prescale_arg(arg, prescale)) {
    } else if (extra_inputs.empty() && looks_like_number(arg)) {
      edep_threshold = std::stod(arg);
    } else {
      extra_inputs.push_back(arg);
    }
  }
  if (event_rate <= 0.0 && event_rate != -1.0) {
    std::cerr << "event_rate must be positive when provided\n";
    return 1;
  }
  if (prescale <= 0.0) {
    std::cerr << "prescale must be positive when provided\n";
    return 1;
  }
  if (top_channels < 0) {
    std::cerr << "top_channels must be non-negative when provided\n";
    return 1;
  }
  if (extra_inputs.size() > 2) {
    std::cerr << "At most three input files are supported\n";
    return 1;
  }

  const bool have_overlays = !extra_inputs.empty();
  const bool event_rate_mode = event_rate > 0.0;
  const bool need_livetime = have_overlays && !event_rate_mode;
  const std::string output_stem =
      prefix + "_" + kHitCollection + "_straw_occupancy_per_panel";
  const std::string output = have_overlays ? output_stem + "_overlay.png"
                                           : output_stem + ".png";

  gROOT->SetBatch(kTRUE);
  gStyle->SetOptStat(0);

  std::vector<FileData> files = {
      {input, prefix, kBlue + 1, {}},
  };
  const Color_t overlay_colors[2] = {kGreen + 2, kMagenta + 1};
  for (size_t i = 0; i < extra_inputs.size(); ++i) {
    files.push_back({extra_inputs[i], prefix_from_input_path(extra_inputs[i]), overlay_colors[i], {}});
  }
  for (auto& file : files) {
    if (!fill_file_data(file, edep_threshold, 2, need_livetime)) return 1;
  }
  for (size_t i = 1; i < files.size(); ++i) {
    for (auto& kv : files[i].result.hists) {
      kv.second->SetLineColor(files[i].color);
      kv.second->SetLineWidth(2);
      kv.second->SetMarkerSize(0.0);
    }
  }

  bool any_hists = false;
  for (const auto& file : files) {
    if (!file.result.hists.empty()) {
      any_hists = true;
      break;
    }
  }
  if (!any_hists) {
    std::cerr << "No " << kHitCollection << " hits found above edep threshold "
              << edep_threshold << "\n";
    return 1;
  }

  std::vector<double> livetimes_ns(files.size(), 0.0);
  std::vector<std::vector<HotChannel>> hot_channels_by_file(files.size());
  for (size_t i = 0; i < files.size(); ++i) {
    const auto& result = files[i].result;
    const bool have_livetime =
        std::isfinite(result.first_hit_time) && std::isfinite(result.last_hit_time) &&
        result.last_hit_time > result.first_hit_time;
    livetimes_ns[i] = have_livetime ? (result.last_hit_time - result.first_hit_time) : 0.0;
    if (need_livetime && !have_livetime) {
      std::cerr << "Could not determine positive livetime for " << files[i].input << "\n";
      return 1;
    }
  }

  if (event_rate_mode) {
    for (auto& file : files) {
      if (!scale_histograms_by_event_rate(file, event_rate, prescale)) return 1;
    }
  } else if (have_overlays) {
    for (size_t i = 0; i < files.size(); ++i) {
      const double livetime_s = livetimes_ns[i] * kNsToS;
      for (auto& kv : files[i].result.hists) {
        kv.second->Scale(1.0 / livetime_s);
        kv.second->SetTitle(Form("mnid %d;straw in panel (sid&0x7f);Rate [Hz]", kv.first));
      }
    }
  }

  std::map<int, TH1F*> all_hists = files[0].result.hists;
  for (size_t i = 1; i < files.size(); ++i) {
    for (const auto& kv : files[i].result.hists) {
      if (!all_hists.count(kv.first)) all_hists[kv.first] = kv.second;
    }
  }

  const auto mnid_to_station = load_station_map(kStationMapPath);
  if (mnid_to_station.empty()) {
    std::cerr << "Could not load station map from " << kStationMapPath << "\n";
    return 1;
  }
  const auto station_to_expected_panels = invert_station_map(mnid_to_station);
  const auto station_info = load_station_info(kStationInfoPath);
  const auto mnid_rc_info = load_mnid_rc_info(kMnidRcMapPath);
  const auto mnid_hv_channel = load_station_map(kMnidHvChannelMapPath);
  std::ifstream hv_defaults_file(kHvOffDefaultsPath);
  if (!hv_defaults_file) {
    std::cerr << "Could not load HV-off defaults from " << kHvOffDefaultsPath << "\n";
  }
  const auto hv_off_defaults = load_hv_off_defaults(kHvOffDefaultsPath);
  const auto hv_off_panels = find_hv_off_panels(hv_off_defaults, mnid_to_station,
                                                station_info, mnid_hv_channel);

  for (size_t i = 0; i < files.size(); ++i) {
    const bool rate_mode = have_overlays && !event_rate_mode;
    const char* y_title = event_rate_mode ? "Rate [Hz]"
                                          : (rate_mode ? "Rate [Hz]" : "Hits");
    for (auto& kv : files[i].result.hists) {
      const std::string label = panel_label(kv.first, mnid_to_station, station_info,
                                            mnid_rc_info, mnid_hv_channel);
      kv.second->SetTitle(Form("%s;straw in panel (sid&0x7f);%s",
                               label.c_str(), y_title));
      if (hv_off_panels.count(kv.first)) {
        kv.second->SetLineColor(kRed + 1);
        kv.second->SetMarkerColor(kRed + 1);
      }
    }
  }

  if (channel_threshold >= 0.0 || top_channels > 0) {
    for (size_t i = 0; i < files.size(); ++i) {
      const double threshold = channel_threshold >= 0.0 ? channel_threshold : 0.0;
      hot_channels_by_file[i] = find_hot_channels(files[i].result.hists, threshold);
    }
  }

  std::vector<int> all_panels;
  for (const auto& kv : all_hists) all_panels.push_back(kv.first);
  const size_t hv_off_panels_drawn = std::count_if(
      all_panels.begin(), all_panels.end(),
      [&hv_off_panels](int panel) { return hv_off_panels.count(panel); });
  // The all-panels overlay is an extremely large canvas and dominates runtime.
  // Overlay mode is intended for the readable per-station comparisons below.
  if (!have_overlays) {
    draw_panel_set(files, all_panels, false, log_y, mark_hot_channel, output);
  }

  std::map<int, std::vector<int>> station_panels;
  for (int panel : all_panels) {
    auto it = mnid_to_station.find(panel);
    const int station = it != mnid_to_station.end() ? it->second : -1;
    station_panels[station].push_back(panel);
  }

  std::vector<std::string> station_outputs;
  for (const auto& kv : station_panels) {
    const std::string station_output = station_output_name(prefix, have_overlays, kv.first);
    draw_panel_set(files, kv.second, have_overlays, log_y, mark_hot_channel, station_output);
    station_outputs.push_back(station_output);
  }

  std::cout << "edep threshold: " << edep_threshold << "\n";
  std::cout << "log y-axis: " << (log_y ? "yes" : "no") << "\n";
  std::cout << "HV-off panels with hits drawn in red: " << hv_off_panels_drawn << "\n";
  if (channel_threshold >= 0.0) {
    std::cout << "channel threshold: " << channel_threshold << "\n";
  }
  if (event_rate_mode) {
    std::cout << "event rate normalization argument: " << event_rate << "\n";
    std::cout << "prescale factor: " << prescale << "\n";
    std::cout << "normalization: prescale * bin / ((last_evn - first_evn) / (event_rate * 1000))\n";
  }
  for (size_t i = 0; i < files.size(); ++i) {
    const auto& result = files[i].result;
    std::cout << "Input" << (i + 1) << ": " << files[i].input << "\n";
    std::cout << "first evn file" << (i + 1) << ": " << result.first_event << "\n";
    std::cout << "last evn file" << (i + 1) << ": " << result.last_event << "\n";
    std::cout << "event span file" << (i + 1) << ": " << (result.last_event - result.first_event) << "\n";
    std::cout << "first hit time file" << (i + 1) << ": " << result.first_hit_time << "\n";
    std::cout << "last hit time file" << (i + 1) << ": " << result.last_hit_time << "\n";
    std::cout << "livetime file" << (i + 1) << ": " << livetimes_ns[i] * kNsToS << " s\n";
    std::cout << "selected hits file" << (i + 1) << ": " << result.total_selected_hits << "\n";
    if (channel_threshold >= 0.0) {
      if (hot_channels_by_file[i].empty()) {
        std::cout << "channels above threshold file" << (i + 1) << ": none\n";
      } else {
        std::cout << "channels above threshold file" << (i + 1) << ":\n";
        print_hot_channels_grouped(hot_channels_by_file[i], mnid_to_station, station_info, mnid_rc_info);
      }
    }
    if (top_channels > 0) {
      if (hot_channels_by_file[i].empty()) {
        std::cout << "top " << top_channels << " channels file" << (i + 1) << ": none\n";
      } else {
        std::cout << "top " << top_channels << " channels file" << (i + 1) << ":\n";
        print_top_hot_channels(hot_channels_by_file[i], top_channels,
                               mnid_to_station, station_info, mnid_rc_info);
      }
    }
  }

  if (have_overlays) {
    for (size_t i = 1; i < files.size(); ++i) {
      const auto warnings = find_large_rate_changes(files[0].prefix + " vs " + files[i].prefix,
                                                    files[0].result.hists,
                                                    files[i].result.hists);
      if (warnings.empty()) {
        std::cout << "No straws changed by more than 50% for "
                  << files[0].prefix << " vs " << files[i].prefix << "\n";
      } else {
        std::cout << "Warning: " << warnings.size() << " straws changed by more than 50% for "
                  << files[0].prefix << " vs " << files[i].prefix << "\n";
        for (const auto& w : warnings) {
          std::cout << "  [" << w.label << "]"
                    << " mnid " << w.panel
                    << " straw " << w.straw
                    << " rate_ref=" << w.reference_rate_hz << " Hz"
                    << " rate_other=" << w.other_rate_hz << " Hz";
          if (std::isfinite(w.fractional_change)) {
            std::cout << " change=" << (100.0 * w.fractional_change) << "%";
          } else {
            std::cout << " change=inf%";
          }
          std::cout << "\n";
        }
      }
    }
  }

  std::cout << "panels with hits: " << all_hists.size() << "\n";
  if (!have_overlays) std::cout << "Wrote " << output << "\n";
  for (const auto& station_output : station_outputs) {
    std::cout << "Wrote " << station_output << "\n";
  }
  for (const auto& kv : station_to_expected_panels) {
    const int station = kv.first;
    const auto& expected_panels = kv.second;
    auto info_it = station_info.find(station);
    if (info_it == station_info.end()) continue;
    if (!is_reported_slot(info_it->second.slot)) continue;
    std::vector<int> missing_panels;
    for (int panel : expected_panels) {
      if (!all_hists.count(panel)) missing_panels.push_back(panel);
    }
    std::ostringstream line;
    line << "Station " << station
         << " (" << info_it->second.host << ", slot " << info_it->second.slot << ")"
         << ": "
         << (expected_panels.size() - missing_panels.size()) << "/" << expected_panels.size()
         << " panels with hits";
    if (missing_panels.empty()) {
      line << "; missing: none";
    } else {
      line << "; missing:";
      for (int panel : missing_panels) {
        line << " " << panel;
        auto rc_it = mnid_rc_info.find(panel);
        if (rc_it != mnid_rc_info.end()) {
          line << "(" << rc_it->second.rc_name << ")";
        } else {
          line << "(rc-unknown)";
        }
        if (is_known_bad_panel(panel)) {
          line << "[known-bad]";
        }
      }
    }
    std::cout << line.str() << "\n";
  }
  return 0;
}
