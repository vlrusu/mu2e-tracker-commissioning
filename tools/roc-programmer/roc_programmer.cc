// Shell entry point for the patched ots tracker programming library.
// No DTC is constructed until argument/file checks and the preview are complete.
#include <filesystem>
#include <algorithm>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>
#include <chrono>
#include <thread>
#include <utility>
#include <unistd.h>
#include "nlohmann/json.hpp"
#include "backend/StandaloneProgrammingBackend.hh"
#include "flash_directory.hh"
#include "link_status.hh"
#include "prepare_link.hh"
#include "dtc_reset.hh"
#include "dtc_communication.hh"
#include "dcs_session.hh"
#include "programmer_guard.hh"
#include "roc_reply_access.hh"
#include "verification_ranges.hh"
#include "firmware_report.hh"

namespace {
using Json = nlohmann::json;
namespace fs = std::filesystem;

void require(bool ok, const std::string& message) {
  if (!ok) throw std::runtime_error(message);
}

void help() {
  std::cout << R"(roc-programmer COMMAND [OPTIONS]
Commands:
  list          Print a firmware catalog; no hardware access
  status        Read enabled/locked state of all six local DTC ROC links
  info          Read ROC device/design, controller Git revision and USERCODE
  upload        Upload catalog version to flash (readback enabled by default)
  verify        Compare flash contents with the catalog version's files
  quickverify   Compare first and last 128 KiB per image (whole file if <=256 KiB)
  activate      Program selected ROC from SPI, wait, check programming status
  directory     Erase/rewrite the flash image directory from the catalog
  read-directory Read the ROC flash directory (16 image-address slots; no catalog)
  digi-program  Program one CAL or HV DIGI selected from the catalog
  digi-id       Read one DIGI's ID
  digi-info     Read CAL or HV DIGI information on selected ROC links

Options:
  --pcie 0|1           LOCAL DTC card index; info/digi-info default to both
                      Required for other hardware commands
  --link 0..5          One ROC link; info/digi-info default to all six
                      Required for other ROC commands; inapplicable to list/status
  --catalog FILE      Required for list, upload, verify, quickverify, activate, directory, digi-program
  --version NAME      Required for upload, verify, quickverify, activate, digi-program
  --side cal|hv       Required for digi-id and digi-info (no catalog needed)
  --execute           Perform hardware access; otherwise only preview
  --dry-run           Explicit preview (mutually exclusive with --execute)
  --verbose           Include startup/setup/backend diagnostics for info/digi-info
  --no-wait           activate only: send once, return without recovery/status checks
  --reset-dtc         Reset named DTC once before setup/status; requires --pcie
                      Default for upload, activate, directory, digi-program
  --no-reset-dtc      Skip initial reset; mutually exclusive with --reset-dtc
  --help              Show help without opening a DTC

Hardware commands require stopped DAQ and exclusive access to each selected DTC.
Executed single-link commands automatically enable that link's TX/RX if needed,
clear selected-link emulator/loopback modes, enable parent-DTC DCS reception,
verify PLL/TX-reset/RX-reset/CDR readiness, and probe ROC register 128.
Setup changes remain applied, including on failure. Status makes no changes unless --reset-dtc is requested.
ROC commands require an idle interface with no pending replies. SPI/DIGI-info
reads verify the reply FIFO empties afterward; uncertain operations are not replayed.
Updated same-user programmer processes exclude overlapping use of the same DTC.
Info/digi-info without --link apply this preparation to links 0-5 and print
a table with values limited to their first eight characters. With --link,
both print full firmware values, one field per line.
Info/digi-info without --pcie query both local cards (0 and 1). With neither
selector they print all 12 links; --link alone selects that link on both cards
in full. Digi-info still requires --side cal|hv.
Activation programs the selected ROC and checks programming status after communication
returns. Configure readout afterward through ots/MIDAS; no automatic rollback.
No command opens a remote host, starts DAQ, or controls LV/HV.
)";
}

int number(const std::string& s, int low, int high) {
  require(!s.empty() && s.find_first_not_of("0123456789") == std::string::npos,
          "Expected a decimal integer: " + s);
  const auto n = std::stoll(s);
  require(n >= low && n <= high, "Integer outside allowed range: " + s);
  return static_cast<int>(n);
}

Json readJson(const std::string& filename) {
  require(fs::path(filename).is_absolute(), "Use an absolute path: " + filename);
  std::ifstream input(filename);
  require(bool(input), "Cannot read " + filename);
  return Json::parse(input);
}

void imageFile(const StandaloneProgrammingBackend::ImageData_t& im) {
  if (im.load_flag <= 0) return;
  require(fs::path(im.fn).is_absolute(), "Image filename must be absolute: " + im.fn);
  const auto size = fs::file_size(im.fn);
  require(im.offset >= 0 && size > 0 &&
          size <= uint64_t(std::numeric_limits<int>::max()) - uint64_t(im.offset),
          "Invalid image size or flash range: " + im.fn);
  require(bool(std::ifstream(im.fn, std::ios::binary)), "Unreadable image: " + im.fn);
  std::cout << "  image=" << im.fn << " bytes=" << size
            << " offset=0x" << std::hex << im.offset << std::dec << '\n';
}

struct DigiImage {
  std::string version;
  std::string side;
  std::string filename;
};

std::map<std::string, DigiImage> digiImages(const Json& catalog) {
  std::map<std::string, DigiImage> images;
  if (!catalog.is_object() || !catalog.contains("digis")) return images;
  require(catalog.at("digis").is_array(), "Catalog digis must be an array");
  for (const auto& item : catalog.at("digis")) {
    DigiImage im{item.at("version").get<std::string>(), item.at("side").get<std::string>(),
                 item.at("filename").get<std::string>()};
    require(!im.version.empty(), "Empty DIGI catalog version");
    require(im.side == "cal" || im.side == "hv", "DIGI catalog side must be cal or hv");
    const fs::path path(im.filename);
    require(path.is_absolute() && path.extension() == ".dat",
            "DIGI catalog filename must be an absolute .dat path");
    // Explicit side is authoritative. Reject familiar contradictory prefixes as a typo check.
    std::string name = path.filename().string();
    for (auto& c : name) if (c >= 'a' && c <= 'z') c += 'A'-'a';
    require(!(name.starts_with("CAL") && im.side != "cal") &&
            !(name.starts_with("HV") && im.side != "hv"), "DIGI filename prefix contradicts catalog side");
    require(images.emplace(im.version, im).second, "Duplicate DIGI catalog version: " + im.version);
  }
  return images;
}

FirmwareFields firmwareInfo(trkdaq::DtcInterface* dtc, int link) {
  trkdaq::ControlRoc_DeviceID_t info;
  int rc = dtc->ControlRoc_ReadDeviceID(link, info, 0, std::cout);
  require(rc == 0, "READDEVICE failed, backend_rc=" + std::to_string(rc));
  std::string git;
  rc = dtc->ControlRoc_ReadGitCommit(git, link, 0, std::cout);
  require(rc == 0, "READGITREV failed, backend_rc=" + std::to_string(rc));
  std::vector<uint16_t> user;
  rc = dtc->RocBlockRead(link, 280, user, 4);
  require(rc == 0, "READUSERCODE failed, backend_rc=" + std::to_string(rc));
  require(user.size() == 4, "READUSERCODE returned the wrong length");
  uint32_t code = 0;
  for (size_t i=0; i<4; ++i) {
    require(user[i] <= 255, "READUSERCODE returned a non-byte value");
    code |= uint32_t(user[i]) << (8*i);
  }
  std::ostringstream userCode;
  userCode << std::hex << std::setw(8) << std::setfill('0') << code;
  return {info.DeviceSerial, info.DesignVer, info.DesignInfo, info.BackLevelVer, git, userCode.str()};
}

void prepareRoc(trkdaq::DtcInterface* dtc, int link) {
  const auto rocLink = DTCLib::DTC_Link_ID(link);
  DtcCommunication communication{*dtc->fDtc, rocLink};
  prepareRealRocRoute(communication, std::cout);
  prepareLink(link,
    [&]() {
      const auto mode = dtc->fDtc->ReadLinkEnabled(rocLink);
      return std::make_pair(mode.TransmitEnable, mode.ReceiveEnable);
    },
    [&]() { dtc->fDtc->EnableLink(rocLink, DTCLib::DTC_LinkEnableMode(true, true)); },
    [&]() { return communication.readReadiness(); },
    []() { std::this_thread::sleep_for(std::chrono::milliseconds(100)); }, std::cout);
  dtc->fLinkMask |= 1u << (4*link);
  const auto readStatus = [&]() {
    roc_programmer::checkStop();
    return dtc->fDtc->ReadROCRegister(rocLink, 128, 1000);
  };
  probeRocDcsWithCdrHistoryRetry(readStatus,
      [&]() { return communication.readReadiness(); }, std::cout);
  requireRocCommandIdle(*dtc->fDtc, dtc->PcieAddr(), link);
}

void resetSelectedDtc(trkdaq::DtcInterface* dtc) {
  resetDtcOnce(dtc->PcieAddr(), [&]() { dtc->fDtc->SoftReset(); },
      [&]() { return dtc->fDtc->ReadSoftReset(); },
      []() { std::this_thread::sleep_for(std::chrono::milliseconds(10)); },
      []() { roc_programmer::checkStop(); }, std::cout);
}

int reportFirmware(int pcie, int link, bool verbose,
                   StandaloneProgrammingBackend* digiProgrammer = nullptr, int side = -1,
                   bool resetDtc = false) {
  const bool digi = digiProgrammer != nullptr;
  const bool allCards = pcie == -1;
  const bool allLinks = link == -1;
  std::ostringstream report;
  if (allLinks) {
    if (digi) printDigiTableHeader(report);
    else printFirmwareTableHeader(report);
  }
  bool failed = false;
  const int firstLink = allLinks ? 0 : link;
  const int lastLink = allLinks ? 5 : link;
  const auto label = [&](int card, int selected) {
    if (allCards && !allLinks) {
      report << "PCIe: " << card << "  Link: " << selected;
      if (digi) report << "  Side: " << (side == 0 ? "cal" : "hv");
      report << '\n';
    }
  };
  const auto failure = [&](int card, int selected, const std::string& message) {
    failed = true;
    if (allLinks) {
      if (digi) printDigiTableRow(card, selected, side, {}, false, report);
      else printFirmwareTableRow(card, selected, {}, false, report);
    }
    else { label(card, selected); report << "Status: ERROR\n\n"; }
    std::cerr << "ERROR: PCIe " << card << " link " << selected << ": " << message << '\n';
  };
  for (int card = allCards ? 0 : pcie; card <= (allCards ? 1 : pcie); ++card) {
    trkdaq::DtcInterface* dtc = nullptr;
    std::unique_ptr<roc_programmer::ProgrammerCardLock> cardLock;
    try {
      roc_programmer::checkStop();
      cardLock = std::make_unique<roc_programmer::ProgrammerCardLock>(card);
      std::cout << "Opening local PCIe " << card << " with SkipInit=true\n" << std::flush;
      const unsigned mask = allLinks ? 0x111111u : 1u << (4*link);
      dtc = trkdaq::DtcInterface::Instance(card, mask, true);
      require(dtc && dtc->fDtc, "DTC unavailable");
      if (resetDtc) {
        roc_programmer::DcsSession resetSession(*dtc->fDtc->GetDevice());
        resetSelectedDtc(dtc);
      }
    } catch (const std::exception& error) {
      if (!allCards && !allLinks) throw;
      for (int selected = firstLink; selected <= lastLink; ++selected)
        failure(card, selected, error.what());
      continue;
    } catch (...) {
      if (!allCards && !allLinks) throw;
      for (int selected = firstLink; selected <= lastLink; ++selected)
        failure(card, selected, "unknown exception opening DTC");
      continue;
    }
    for (int selected = firstLink; selected <= lastLink; ++selected) {
      try {
        roc_programmer::checkStop();
        roc_programmer::DcsSession session(*dtc->fDtc->GetDevice());
        std::cout << "Querying PCIe " << card << " ROC link " << selected << '\n';
        prepareRoc(dtc, selected);
        if (digi) {
          DigiInfoFields fields;
          const int rc = digiProgrammer->spi_read_digi_info(
              dtc, selected, side, 0, verbose ? 4 : 0, nullptr, &fields);
          if (verbose) std::cout << "backend_rc=" << rc << " expected_success=153\n";
          require(rc == 153, "DIGI info failed, backend_rc=" + std::to_string(rc));
          if (allLinks) printDigiTableRow(card, selected, side, fields, true, report);
          else {
            label(card, selected);
            printDigiFields(fields, report);
            if (allCards) report << '\n';
          }
        } else {
          const auto fields = firmwareInfo(dtc, selected);
          if (allLinks) printFirmwareTableRow(card, selected, fields, true, report);
          else {
            label(card, selected);
            printFirmwareFields(fields, report);
            if (allCards) report << '\n';
          }
        }
      } catch (const std::exception& error) {
        if (!allCards && !allLinks) throw;
        failure(card, selected, error.what());
      } catch (...) {
        if (!allCards && !allLinks) throw;
        failure(card, selected, "unknown exception");
      }
    }
  }
  // Delimit only the final report for the quiet launcher. Diagnostics may be
  // emitted by libraries before main(), during reads, and during destruction.
  if (!verbose) std::cout << "@@ROC_INFO_BEGIN@@\n";
  std::cout << report.str();
  if (!verbose) std::cout << "@@ROC_INFO_END@@\n";
  if (verbose) std::cout << "backend_rc=" << (failed ? 1 : 0) << " expected_success=0\n";
  return roc_programmer::stopRequested ? 130 : (failed ? 1 : 0);
}
} // namespace

int main(int argc, char** argv) {
  try {
    if (argc == 1) { help(); return 2; }
    for (int i=1; i<argc; ++i)
      if (std::string(argv[i]) == "--help") { help(); return 0; }
    const std::string command = argv[1];
    const std::set<std::string> commands = {"list", "status", "info", "upload", "verify", "quickverify", "activate",
                                          "directory", "read-directory", "digi-program", "digi-id", "digi-info"};
    require(commands.count(command), "Unknown command: " + command);
    const bool writes = command == "upload" || command == "activate" ||
                        command == "directory" || command == "digi-program";
    const bool infoCommand = command == "info" || command == "digi-info";
    std::set<std::string> allowed = {"--pcie", "--link"};
    const bool needsCatalog = command != "info" && command != "digi-id" &&
                              command != "digi-info" && command != "read-directory" && command != "status";
    if (needsCatalog) allowed.insert("--catalog");
    if (command == "list") allowed = {"--catalog"};
    if (command == "status") allowed = {"--pcie"};
    const bool versionCommand = command == "upload" || command == "verify" || command == "quickverify" || command == "activate";
    if (versionCommand || command == "digi-program") allowed.insert("--version");
    if (command == "digi-id" || command == "digi-info") allowed.insert("--side");
    bool execute = false, dry = false, verbose = false, noWait = false, forceReset = false, skipReset = false;
    std::map<std::string, std::string> options;
    for (int i=2; i<argc; ++i) {
      const std::string key = argv[i];
      if (key == "--execute") { require(!execute, "Repeated --execute"); execute = true; continue; }
      if (key == "--dry-run") { require(!dry, "Repeated --dry-run"); dry = true; continue; }
      if (key == "--verbose") { require(!verbose, "Repeated --verbose"); verbose = true; continue; }
      if (key == "--reset-dtc" || key == "--no-reset-dtc") {
        require(command != "list", "Reset options are inapplicable to list");
        bool& flag = key == "--reset-dtc" ? forceReset : skipReset;
        require(!flag, "Repeated " + key); flag = true; continue;
      }
      if (key == "--no-wait") {
        require(command == "activate", "--no-wait is applicable only to activate");
        require(!noWait, "Repeated --no-wait"); noWait = true; continue;
      }
      require(allowed.count(key), "Unknown or inapplicable option: " + key);
      require(!options.count(key) && i+1 < argc, "Repeated option or missing value: " + key);
      options.emplace(key, argv[++i]);
    }
    require(!(execute && dry), "Choose --execute or --dry-run");
    require(!(forceReset && skipReset), "Choose --reset-dtc or --no-reset-dtc");
    const bool resetDtc = forceReset || (writes && !skipReset);
    require(!forceReset || options.count("--pcie"), "--reset-dtc requires explicit --pcie 0|1");
    for (const auto& key : allowed) {
      if (infoCommand && (key == "--link" || key == "--pcie")) continue;
      require(options.count(key), "Missing " + key);
    }
    const auto value = [&](const std::string& key) { return options.at(key); };
    const bool bothCardsInfo = infoCommand && !options.count("--pcie");
    const int pcie = command == "list" || bothCardsInfo ? -1 : number(value("--pcie"), 0, 1);
    const bool allInfo = infoCommand && !options.count("--link");
    const int link = command == "list" || command == "status" || allInfo ? -1 : number(value("--link"), 0, 5);
    char hostname[256] = {};
    require(gethostname(hostname, sizeof(hostname)-1) == 0, "Cannot identify local host");
    std::cout << "host=" << hostname << " pcie="
              << (bothCardsInfo ? "both (0-1)" : std::to_string(pcie)) << " link="
              << (command == "status" || allInfo ? "all (0-5)" : std::to_string(link))
              << " command=" << command << '\n';

    std::unique_ptr<StandaloneProgrammingBackend> programmer;
    std::map<std::string, DigiImage> digis;
    if (needsCatalog) {
      const auto catalog = readJson(value("--catalog"));
      require(catalog.is_array() || catalog.is_object(), "Catalog must be an array or object");
      digis = digiImages(catalog);
      programmer = std::make_unique<StandaloneProgrammingBackend>(value("--catalog").c_str(), true);
      std::set<std::string> names;
      for (const auto& v : programmer->_drac_fw)
        require(!v.name.empty() && names.insert(v.name).second, "Empty or duplicate catalog version");
      for (const auto& [name, im] : digis)
        std::cout << "DIGI version=" << name << " side=" << im.side << " file=" << im.filename << '\n';
    }
    else if (command != "info" && command != "status") programmer = std::make_unique<StandaloneProgrammingBackend>();
    if (command == "list") return 0;
    std::string version;
    if (versionCommand) {
      version = value("--version");
      const auto* v = programmer->get_version(version);
      require(v != nullptr, "Version is absent from catalog");
      require(v->spi_file.load_flag > 0 || v->bin_file.load_flag > 0, "No enabled version images");
      std::cout << "  version=" << version << " index=" << v->index << '\n';
      if (command == "upload") {
        const auto state = [](const auto& image) {
          return image.load_flag <= 0 ? "not uploaded" : image.verify_after_write ? "enabled" : "skipped";
        };
        std::cout << "  Upload readback verification: fpga_image=" << state(v->spi_file)
                  << " bin_image=" << state(v->bin_file) << '\n';
      }
      if (command == "verify")
        std::cout << "  Explicit verify: comparing flash with files regardless of verify_after_write\n";
      if (command == "quickverify") {
        std::cout << "  Quickverify: first and last 128 KiB per enabled image, regardless of verify_after_write\n";
        for (const auto* image : {&v->spi_file, &v->bin_file}) {
          if (image->load_flag <= 0) continue;
          const auto size = fs::file_size(image->fn);
          const auto ranges = roc_programmer::verificationRanges(size, 128 * 1024);
          const auto compared = roc_programmer::comparedBytes(ranges);
          std::cout << "  Quickverify image=" << image->fn << " compare_bytes=" << compared
                    << " unchecked_bytes=" << size - compared << '\n';
          for (const auto& range : ranges)
            std::cout << "    file_offset=" << range.offset << " bytes=" << range.bytes << '\n';
        }
      }
      if (command == "activate") {
        require(v->index >= 0 && v->index < 16 && v->spi_file.load_flag > 0,
                "Activation requires an enabled FPGA image and index 0..15");
      } else { imageFile(v->spi_file); imageFile(v->bin_file); }
    }
    if (command == "directory") {
      int next = 0;
      for (const auto& v : programmer->_drac_fw) {
        if (v.spi_file.load_flag <= 0) continue;
        require(next < 16 && v.index == next++ && v.spi_file.offset >= 0,
                "Directory requires 1..16 contiguous indices starting at zero and nonnegative offsets");
      }
      require(next > 0, "Empty flash directory");
    }
    int side = -1;
    std::string digiFilename;
    if (command == "digi-id" || command == "digi-info") {
      require(value("--side") == "cal" || value("--side") == "hv", "Side must be cal or hv");
      side = value("--side") == "cal" ? 0 : 1;
      std::cout << "  DIGI=" << value("--side") << '\n';
    }
    if (command == "digi-program") {
      const auto found = digis.find(value("--version"));
      require(found != digis.end(), "DIGI version is absent from catalog: " + value("--version"));
      side = found->second.side == "cal" ? 0 : 1;
      digiFilename = found->second.filename;
      std::cout << "  selected DIGI=" << found->second.side << " version=" << found->second.version << '\n';
      StandaloneProgrammingBackend::ImageData_t im{1, 0, digiFilename};
      imageFile(im);
    }
    std::cout << (command == "status" && !resetDtc ? "[READ-ONLY] DTC link status registers; no ROC commands or resets.\n"
                  : (writes || resetDtc) ? "[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]\n"
                           : "[READ-ONLY] Hardware query/flash comparison uses DCS command transactions.\n");
    if (command == "activate")
      std::cout << (noWait
          ? "Activation sends one request and returns without waiting or checking completion. WARNING: activation remains unverified. Configure through ots/MIDAS and inspect firmware afterward; no automatic rollback.\n"
          : "Activation programs the selected ROC, waits for communication and checks programming status. Configure readout afterward through ots/MIDAS; no automatic rollback.\n");
    if (command == "read-directory")
      std::cout << "Reads 128 bytes at flash address 0; displays 16 directory slots. "
                   "ROC firmware also calls FLASH_global_unprotect during this read.\n";
    if (command != "status")
      std::cout << "[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING] "
                   "Preparation may enable selected link TX/RX, clear its emulator/loopback modes, "
                   "and enable parent-DTC DCS reception. Changes remain applied.\n";
    if (allInfo)
      std::cout << "Info will prepare and query all six ROC links (0-5), including disabled links.\n";
    if (bothCardsInfo)
      std::cout << "Info will query both local DTCs (PCIe 0 and 1); exclusive access required on both.\n";
    if (bothCardsInfo && allInfo)
      std::cout << "Info will list all 12 ROC links in one table.\n";
    if (resetDtc)
      std::cout << "[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING] "
                << "Will Soft Reset PCIe " << pcie << " once before setup/status; all six links are affected. "
                   "DAQ must be stopped and DTC access exclusive. Readout configuration is not restored automatically.\n";
    if (!resetDtc) std::cout << "Initial DTC Soft Reset: skipped\n";
    if (!execute) { std::cout << "PREVIEW ONLY: no DTC opened. Add --execute to perform this operation.\n"; return 0; }
    roc_programmer::installStopHandlers();
    if (command == "info") return reportFirmware(pcie, link, verbose, nullptr, -1, resetDtc);
    if (command == "digi-info") return reportFirmware(pcie, link, verbose, programmer.get(), side, resetDtc);
    std::cout << "Opening local DTC with SkipInit=true; DAQ must be stopped and DCS access exclusive.\n" << std::flush;
    // SkipInit reads the existing link-enable mask instead of initializing/resetting links.
    const unsigned requestedMask = command == "status" ? 0u : 1u << (4*link);
    roc_programmer::ProgrammerCardLock cardLock(pcie);
    auto* dtc = trkdaq::DtcInterface::Instance(pcie, requestedMask, true);
    require(dtc && dtc->fDtc, "DTC unavailable");
    if (command == "status") {
      // Optional card reset precedes the status snapshot; no ROC commands here.
      if (resetDtc) {
        roc_programmer::DcsSession resetSession(*dtc->fDtc->GetDevice());
        // Preserve the meaning of the enabled mask captured on attachment.
        // A reset that changes link enables must not silently change batch targets.
        std::vector<std::pair<bool, bool>> enabledBefore;
        for (int i = 0; i < 6; ++i) {
          const auto mode = dtc->fDtc->ReadLinkEnabled(DTCLib::DTC_Link_ID(i));
          enabledBefore.emplace_back(mode.TransmitEnable, mode.ReceiveEnable);
        }
        resetSelectedDtc(dtc);
        for (int i = 0; i < 6; ++i) {
          const auto mode = dtc->fDtc->ReadLinkEnabled(DTCLib::DTC_Link_ID(i));
          require(enabledBefore[i] == std::make_pair(bool(mode.TransmitEnable), bool(mode.ReceiveEnable)),
                  "DTC reset changed link enables; inspect configuration before retrying preflight");
        }
      }
      std::ostringstream details;
      printLinkStatus(*dtc, details);
      for (int i = 0; i < 6; ++i) {
        DtcCommunication access{*dtc->fDtc, DTCLib::DTC_Link_ID(i)};
        const auto routing = access.readRouting();
        const auto ready = access.readReadiness();
        const auto mode = dtc->fDtc->ReadLinkEnabled(DTCLib::DTC_Link_ID(i));
        details << "Link " << i << ": TX=" << mode.TransmitEnable << " RX=" << mode.ReceiveEnable
                << ' ' << ready.describe() << " loopback=" << routing.loopback
                << " emulation=" << routing.emulation[0] << '/' << routing.emulation[1]
                << '/' << routing.emulation[2] << " DCS-reception=" << routing.dcsReception << '\n';
      }
      std::cout << details.str();
      return roc_programmer::stopRequested ? 130 : 0;
    }
    roc_programmer::DcsSession session(*dtc->fDtc->GetDevice());
    roc_programmer::checkStop();
    if (resetDtc) resetSelectedDtc(dtc);
    prepareRoc(dtc, link);
    int rc = 0, successCode = 0;
    if (command == "read-directory") rc = readFlashDirectory(*programmer, dtc, link, std::cout);
    else if (command == "upload") rc = programmer->spi_write_version(dtc, link, version);
    else if (command == "verify") rc = programmer->spi_validate_version(dtc, link, version);
    else if (command == "quickverify") rc = programmer->spi_validate_version(dtc, link, version, "", 0, 128 * 1024);
    else if (command == "activate") rc = programmer->spi_program_roc(dtc, link, version, !noWait);
    else if (command == "directory") rc = programmer->spi_write_directory(dtc, link);
    else if (command == "digi-program") rc = programmer->spi_program_digis(dtc, link, side, digiFilename);
    else if (command == "digi-id") { rc = programmer->spi_read_digi_id(dtc, link, side, 4); successCode = 22; }
    std::cout << "backend_rc=" << rc << " expected_success=" << successCode << '\n';
    require(rc == successCode, "Operation failed; inspect diagnostics before further hardware actions");
    if (command == "upload") {
      const auto* v = programmer->get_version(version);
      const auto state = [](const auto& image) {
        return image.load_flag <= 0 ? "not uploaded" : image.verify_after_write ? "passed" : "skipped";
      };
      std::cout << "Upload completed; readback verification: fpga_image=" << state(v->spi_file)
                << " bin_image=" << state(v->bin_file) << '\n';
    }
    if (command == "digi-program")
      std::cout << "DIGI transfer completed; this is not a final identity comparison. Check DIGI ID/info and approved recovery procedure.\n";
    if (command == "quickverify")
      std::cout << "Quickverify passed: first and last 128 KiB compared per enabled image; files <=256 KiB compared in full. Any middle gap was NOT verified.\n";
    return roc_programmer::stopRequested ? 130 : 0;
  } catch (const std::exception& e) {
    std::cerr << "ERROR: " << e.what() << '\n';
    return roc_programmer::stopRequested ? 130 : 1;
  } catch (...) {
    std::cerr << "ERROR: unknown exception; inspect hardware state before another operation\n";
    return 1;
  }
}
