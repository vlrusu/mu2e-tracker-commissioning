#pragma once
#include <cstdint>
#include "command_diagnostics.hh"

namespace roc_programmer {
struct RegisterPollResult {
  int rc = -2; // 0 success, -2 budget exhausted, -3 terminal/ambiguous state
  int polls = 0;
  uint16_t last = 0;
};

template <class Read, class Pause>
RegisterPollResult pollRegister(uint16_t address, uint16_t mask, uint16_t expected,
                                int attempts, Read read, Pause pause,
                                bool rejectCommandErrors = true) {
  RegisterPollResult result;
  for (int i = 0; i < attempts; ++i) {
    result.last = read();
    ++result.polls;
    if ((address == 128 && rejectCommandErrors && commandFailed(result.last)) ||
        (address == 129 && mask == 0xffff &&
         ((result.last & 0x4000) || (result.last & 0x7ff) > expected))) {
      result.rc = -3;
      return result;
    }
    if ((result.last & mask) == expected) { result.rc = 0; return result; }
    if (i + 1 < attempts) pause();
  }
  return result;
}
} // namespace roc_programmer
