#pragma once
#include "roc_reply.hh"
#include "programmer_guard.hh"
#include "dtcInterfaceLib/DTC.h"
#include <chrono>
#include <thread>

struct RocReplyAccess {
  DTCLib::DTC& dtc;
  DTCLib::DTC_Link_ID link;
  uint16_t address;
  uint16_t read(uint16_t reg) { return dtc.ReadROCRegister(link, reg, 1000); }
  void write(const std::vector<uint16_t>& data) {
    roc_programmer::checkStop();
    if (!dtc.WriteROCBlock(link, address, data, false, false, 1000))
      throw std::runtime_error("DTC block write failed");
  }
  std::vector<uint16_t> readBlock(unsigned words) {
    std::vector<uint16_t> result;
    dtc.ReadROCBlock(result, link, address, words, false, 1000);
    return result;
  }
  void pause() { std::this_thread::sleep_for(std::chrono::milliseconds(5)); }
};

inline void requireRocCommandIdle(DTCLib::DTC& dtc, int pcie, int link) {
  RocReplyAccess access{dtc, DTCLib::DTC_Link_ID(link), 0};
  roc_programmer::ReplyState state;
  try {
    const int idleWaits = roc_programmer::requireIdleReply(access, state);
    if (idleWaits)
      std::clog << "INFO: DTC " << pcie << " link " << link << ": ROC became idle after "
                << idleWaits << " preparation waits.\n";
  } catch (const std::exception& error) {
    throw std::runtime_error("DTC " + std::to_string(pcie) + " link " + std::to_string(link) +
      ": " + error.what() + ". Requested operation not sent. Resolve competing access or use "
      "OTS Configure recovery with DAQ stopped; do not keep retrying into a nonempty FIFO.");
  }
}
