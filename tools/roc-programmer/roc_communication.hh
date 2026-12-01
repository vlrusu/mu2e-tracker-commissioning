#ifndef ROC_PROGRAMMER_ROC_COMMUNICATION_HH
#define ROC_PROGRAMMER_ROC_COMMUNICATION_HH

#include <array>
#include <ostream>
#include <sstream>
#include <stdexcept>
#include <string>

struct RocRouting {
  int loopback = 0;
  std::array<bool, 3> emulation{}; // internal, fiber-loopback, external
  bool dcsReception = false;
  bool realRoc() const {
    return loopback == 0 && !emulation[0] && !emulation[1] && !emulation[2] && dcsReception;
  }
};

struct RocReadiness {
  bool pll = false, txResetDone = false, rxResetDone = false, cdr = false;
  bool ready() const { return pll && txResetDone && rxResetDone && cdr; }
  std::string describe() const {
    std::ostringstream s;
    s << "PLL=" << pll << " TX-reset-done=" << txResetDone
      << " RX-reset-done=" << rxResetDone << " CDR=" << cdr;
    return s.str();
  }
};

// Access is bound to one link. DCS reception is the one parent-DTC-wide bit.
template <typename Access>
void prepareRealRocRoute(Access& access, std::ostream& output) {
  const auto before = access.readRouting();
  output << "Before setup: loopback=" << before.loopback
         << " emulation(internal/fiber/external)=" << before.emulation[0] << '/'
         << before.emulation[1] << '/' << before.emulation[2]
         << " DCS-reception=" << before.dcsReception << '\n';
  if (before.realRoc()) return;
  for (int type = 0; type < 3; ++type) {
    if (!before.emulation[type]) continue;
    output << "Disabling selected-link ROC emulation type " << type << '\n';
    access.disableEmulation(type);
  }
  if (before.loopback != 0) {
    output << "Disabling selected-link SERDES loopback\n";
    access.disableLoopback();
  }
  if (!before.dcsReception) {
    output << "Enabling parent-DTC DCS reception\n";
    access.enableDcsReception();
  }
  if (!access.readRouting().realRoc())
    throw std::runtime_error("Real-ROC routing readback failed; no ROC command sent");
}

// A plain ROC status-register read separates DCS reachability from READDEVICE.
template <typename ReadStatus>
void probeRocDcs(ReadStatus readStatus, std::ostream& output) {
  try {
    const auto status = readStatus();
    std::ostringstream message;
    message << "ROC DCS probe succeeded: R128=0x" << std::hex << status << '\n';
    output << message.str();
  } catch (const std::exception& error) {
    throw std::runtime_error(std::string("Basic ROC DCS probe R128 failed; requested operation not sent: ") + error.what());
  }
}

// The deployed DTC library caches changed DCS error bits before throwing.
// A CDR-only history report can therefore be followed by one fresh status read
// in the same DTC instance. No reset or firmware command is sent here.
inline bool isDtcCdrHistoryReport(const std::string& message) {
  if (message.find("There was one or more errors identified in DCS handling of its ROC") == std::string::npos ||
      message.find("bit-1 is set: SERDES clock-data-recovery associated with the ROC has lost lock.") == std::string::npos)
    return false;
  // Reject mixed or unknown error-bit reports rather than suppressing them.
  for (size_t pos = message.find("bit-"); pos != std::string::npos;
       pos = message.find("bit-", pos + 4))
    if (message.compare(pos, 13, "bit-1 is set:") != 0) return false;
  return true;
}

template <typename ReadStatus, typename ReadReady>
void probeRocDcsWithCdrHistoryRetry(ReadStatus readStatus, ReadReady readReady, std::ostream& output) {
  try {
    probeRocDcs(readStatus, output);
    return;
  } catch (const std::exception& error) {
    const std::string firstError = error.what();
    if (!isDtcCdrHistoryReport(firstError)) throw;
    const auto before = readReady();
    if (!before.ready())
      throw std::runtime_error(firstError + "; CDR-history probe retry withheld: " + before.describe());
    output << "WARNING: DTC reported CDR-loss history while the selected link is ready; "
              "retrying read-only R128 probe once in the same DTC instance.\n";
    try {
      const auto status = readStatus();
      const auto after = readReady();
      if (!after.ready())
        throw std::runtime_error("Selected link lost readiness during probe retry: " + after.describe());
      std::ostringstream message;
      message << "ROC DCS probe retry succeeded: R128=0x" << std::hex << status
              << "; no DTC reset performed; hardware error history was not cleared.\n";
      output << message.str();
    } catch (const std::exception& retryError) {
      throw std::runtime_error(firstError + "; single R128 probe retry failed: " + retryError.what());
    }
  }
}

#endif
