#ifndef ROC_PROGRAMMER_PREPARE_LINK_HH
#define ROC_PROGRAMMER_PREPARE_LINK_HH

#include <ostream>
#include <stdexcept>
#include "roc_communication.hh"

// Callbacks operate on exactly one selected link. The caller supplies a 100 ms
// sleep; 101 readiness reads and 100 sleeps bound the wait (~10 s plus register I/O).
// No reset, retraining, disabling, or programming retry is performed here.
template <typename ReadEnable, typename Enable, typename ReadReady, typename Wait>
void prepareLink(int link, ReadEnable readEnable, Enable enable,
                 ReadReady readReady, Wait wait, std::ostream& output) {
  if (link < 0 || link > 5) throw std::runtime_error("Invalid ROC link");
  auto state = readEnable(); // pair: transmit enabled, receive enabled
  if (!state.first || !state.second) {
    output << "Enabling TX/RX for ROC link " << link
           << "; link will remain enabled after this command.\n" << std::flush;
    enable();
    state = readEnable();
    if (!state.first || !state.second)
      throw std::runtime_error("Selected link TX/RX enable readback failed; no ROC command sent");
  }
  RocReadiness last;
  for (int attempt = 0; attempt <= 100; ++attempt) {
    last = readReady();
    if (last.ready()) {
      output << "ROC link " << link << " TX/RX enabled; " << last.describe() << '\n';
      return;
    }
    if (attempt == 0) output << "Waiting for ROC link " << link << ": " << last.describe() << '\n' << std::flush;
    if (attempt < 100) wait();
  }
  throw std::runtime_error("Selected link not ready after 100 waits: " + last.describe() +
                           "; setup changes remain applied, no ROC command sent");
}

#endif
