#pragma once
#include <ostream>
#include <stdexcept>

// Whole-card reset, once per invocation. Call while owning the DTC.
// The caller supplies a 10-ms pause; completion polling is bounded to 1 s + I/O.
template <class Reset, class IsResetting, class Pause, class CheckStop>
void resetDtcOnce(int pcie, Reset reset, IsResetting isResetting,
                  Pause pause, CheckStop checkStop, std::ostream& out) {
  checkStop();
  out << "Soft Reset requested for PCIe " << pcie
      << "; affects all six ROC links on this DTC.\n" << std::flush;
  reset();
  for (int attempt = 0; attempt <= 100; ++attempt) {
    checkStop();
    if (!isResetting()) {
      out << "PCIe " << pcie << " Soft Reset released; continuing requested operation.\n";
      return;
    }
    if (attempt < 100) pause();
  }
  throw std::runtime_error("DTC Soft Reset did not release within 100 waits; no ROC operation sent");
}
