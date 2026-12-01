#pragma once
#include <cstdint>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>
#include "command_diagnostics.hh"

namespace roc_programmer {

// R129: bits 10:0 = queued words, bit 12 = empty, bit 14 = full.
inline bool replyEmpty(uint16_t value) {
  return (value & 0x57ff) == 0x1000;
}

struct ReplyState {
  uint16_t command = 0, fifo = 0;
  bool haveCommand = false, haveFifo = false;
  std::string describe() const {
    std::ostringstream out;
    out << std::hex << std::setfill('0');
    if (haveCommand) out << " R128=0x" << std::setw(4) << command
                         << " (" << describeCommandStatus(command) << ')';
    if (haveFifo) out << " R129=0x" << std::setw(4) << fifo << std::dec
                      << " queued_words=" << (fifo & 0x7ff)
                      << " empty=" << bool(fifo & 0x1000)
                      << " full=" << bool(fifo & 0x4000);
    return out.str();
  }
};

// Access is bound to one ROC. It provides read(reg), write(data), readBlock(n),
// and pause(). The caller owns DTC access across the complete exchange.
// Only an exact executing state with an empty reply FIFO can be waited out.
// The real access pauses 5 ms: at most 400 waits (2 s of sleeps plus register I/O).
// Return the number of waits for recovery diagnostics. Never send/drain/reset here.
template <class Access>
int requireIdleReply(Access& access, ReplyState& state, int maxBusyWaits = 400) {
  if (maxBusyWaits < 0) throw std::invalid_argument("Negative ROC idle-wait budget");
  for (int waited = 0; ; ++waited) {
    state.command = access.read(128); state.haveCommand = true;
    state.fifo = access.read(129); state.haveFifo = true;
    if (!replyEmpty(state.fifo))
      throw std::runtime_error("Pending/inconsistent ROC reply FIFO; new command NOT sent." + state.describe());
    if (state.command == 0 || state.command == 0x8000) return waited;
    if (state.command != 0x4000)
      throw std::runtime_error("ROC command interface reports an error or unexpected state; new command NOT sent." + state.describe());
    if (waited == maxBusyWaits)
      throw std::runtime_error("ROC command interface remained executing after " + std::to_string(waited) +
                               " idle waits; new command NOT sent." + state.describe());
    access.pause();
  }
}

template <class Access>
void requireReplyDrained(Access& access, ReplyState& state, int attempts = 20) {
  for (int attempt = 0; attempt < attempts; ++attempt) {
    state.fifo = access.read(129); state.haveFifo = true;
    if (replyEmpty(state.fifo)) return;
    if (attempt + 1 < attempts) access.pause();
  }
  throw std::runtime_error("ROC reply FIFO did not empty after read; response discarded." + state.describe());
}

// Never replay a request or consume an unexpected-size reply. An empty FIFO
// before send and after receive prevents treating a queued old reply as fresh.
template <class Access>
std::vector<uint16_t> exchangeReply(Access& access, const std::vector<uint16_t>& request,
                                  unsigned words, const std::string& context,
                                  int attempts = 5000) {
  ReplyState state;
  std::string phase = "pre-send check";
  try {
    const int idleWaits = requireIdleReply(access, state);
    if (idleWaits)
      std::clog << "INFO: " << context << ": ROC became idle after " << idleWaits
                << " pre-send waits; sending request once.\n";
    phase = "sending request (outcome may be uncertain)";
    access.write(request);
    phase = "waiting for fresh reply";
    bool ready = false;
    for (int attempt = 0; attempt < attempts; ++attempt) {
      state.command = access.read(128); state.haveCommand = true;
      state.fifo = access.read(129); state.haveFifo = true;
      if (commandFailed(state.command))
        throw std::runtime_error("ROC reports command error");
      if ((state.fifo & 0x4000) || (state.fifo & 0x7ff) > words + 4)
        throw std::runtime_error("Unexpected queued reply size; refusing stale/ambiguous data");
      if (state.command == 0x8000 && state.fifo == words + 4) {
        ready = true;
        break;
      }
      if (attempt + 1 < attempts) access.pause();
    }
    if (!ready) throw std::runtime_error("Timed out waiting for exact reply size " + std::to_string(words + 4));
    phase = "receiving reply";
    auto result = access.readBlock(words);
    if (result.size() != words) throw std::runtime_error("Incorrect block-read payload size");
    phase = "post-read empty check";
    requireReplyDrained(access, state);
    return result;
  } catch (const std::exception& error) {
    throw std::runtime_error(context + ": " + phase + ": " + error.what() + " Last observed:" + state.describe() +
      ". Command not replayed. Stop competing DTC clients; if state remains stuck, use the established "
      "OTS Configure recovery with DAQ stopped. DTC soft reset alone did not recover the reported incident.");
  }
}
} // namespace roc_programmer
