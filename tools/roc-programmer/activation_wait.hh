#ifndef ROC_PROGRAMMER_ACTIVATION_WAIT_HH
#define ROC_PROGRAMMER_ACTIVATION_WAIT_HH

#include <cstdint>
#include <sstream>
#include <stdexcept>
#include <string>
#include "command_diagnostics.hh"

// Poll only link readiness and R128. The IAP request is issued once by the caller.
// 60 attempts, with at most 59 sleeps of 500 ms, plus bounded register I/O.
template <typename ReadReady, typename ReadStatus, typename Wait>
void waitForRocActivation(ReadReady readReady, ReadStatus readStatus, Wait wait) {
  std::string last = "no status read";
  for (int attempt = 0; attempt < 60; ++attempt) {
    bool received = false;
    uint16_t status = 0;
    try {
      const auto ready = readReady();
      last = ready.describe();
      if (ready.ready()) {
        status = readStatus();
        received = true;
      }
    } catch (const std::exception& error) {
      last = error.what(); // Transient link/DCS errors during FPGA reload.
    }
    if (received) {
      if (status == 0x8000) return;
      std::ostringstream description;
      description << "R128=0x" << std::hex << status << " ("
                  << roc_programmer::describeCommandStatus(status) << ')';
      last = description.str();
      if (roc_programmer::commandFailed(status))
        throw std::runtime_error("ROC activation command error: " + last);
    }
    if (attempt < 59) wait();
  }
  throw std::runtime_error("ROC activation completion not confirmed after 60 polls: " + last +
                           "; programming was not retried");
}

#endif
