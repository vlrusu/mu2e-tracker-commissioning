#ifndef ROC_PROGRAMMER_DTC_COMMUNICATION_HH
#define ROC_PROGRAMMER_DTC_COMMUNICATION_HH

#include "roc_communication.hh"
#include "dtcInterfaceLib/DTC.h"

struct DtcCommunication {
  DTCLib::DTC& dtc;
  DTCLib::DTC_Link_ID link;
  RocRouting readRouting() {
    RocRouting result;
    result.loopback = static_cast<int>(dtc.ReadSERDESLoopback(link));
    for (int type = 0; type < 3; ++type)
      result.emulation[type] = dtc.ReadROCEmulator(link, DTCLib::DTC_ROC_Emulation_Type(type));
    result.dcsReception = dtc.ReadDCSReception();
    return result;
  }
  void disableEmulation(int type) { dtc.DisableROCEmulator(link, DTCLib::DTC_ROC_Emulation_Type(type)); }
  void disableLoopback() { dtc.SetSERDESLoopbackMode(link, DTCLib::DTC_SERDESLoopbackMode_Disabled); }
  void enableDcsReception() { dtc.EnableDCSReception(); }
  RocReadiness readReadiness() {
    // Read all fields, without short-circuiting, to report every failed condition.
    return {dtc.ReadSERDESPLLLocked(link), dtc.ReadResetTXSERDESDone(link),
            dtc.ReadResetRXSERDESDone(link), dtc.ReadSERDESRXCDRLock(link)};
  }
};

#endif
