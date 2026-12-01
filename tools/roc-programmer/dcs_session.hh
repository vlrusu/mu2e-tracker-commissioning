#pragma once
#include <iostream>
#include <stdexcept>

namespace roc_programmer {
// Outermost ownership only. Some library exception paths leave nested lock
// counts behind. Unwind only locks owned by this thread; never force unlock.
template <class Device>
class DcsSession {
  Device& device_;
  void releaseOwned() noexcept {
    try {
      // Normal case: one release. Retry loops may have leaked nested levels.
      for (int level = 0; level < 256 && device_.thread_owns_dcs_lock(); ++level)
        device_.end_dcs_transaction();
      if (device_.thread_owns_dcs_lock())
        std::cerr << "ERROR: DCS lock cleanup exhausted; stop using this process\n";
    } catch (...) {
      std::cerr << "ERROR: DCS lock cleanup failed; inspect device ownership before continuing\n";
    }
  }
public:
  explicit DcsSession(Device& device) : device_(device) {
    if (device_.thread_owns_dcs_lock())
      throw std::runtime_error("DCS session requires clean outermost ownership");
    try { device_.begin_dcs_transaction(); }
    catch (...) { releaseOwned(); throw; }
  }
  DcsSession(const DcsSession&) = delete;
  DcsSession& operator=(const DcsSession&) = delete;
  ~DcsSession() noexcept { releaseOwned(); }
};
} // namespace roc_programmer
