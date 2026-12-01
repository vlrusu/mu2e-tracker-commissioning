//-----------------------------------------------------------------------------
// TLVL_DEBUG  : standard begin and end
// TLVL_DEBUG+1: spi_read_record end printouts (they come often)
// TLVL_DEBUG+2: spi_read_record start printouts (normally don't need both)
// bit 0x10000 : validate
// bit 0x00008 : spi_write_record: print failed to write record
//-----------------------------------------------------------------------------
#include "StandaloneProgrammingBackend.hh"
#include "../activation_wait.hh"
#include "../dtc_communication.hh"
#include "../spi_flash_read.hh"
#include "../roc_reply_access.hh"
#include "../register_poll.hh"
#include "../verification_ranges.hh"
#include <fstream>
#include <format>
#include <unistd.h>

#include <thread>
#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <limits>
#include <stdexcept>
#include <sstream>
#include "nlohmann/json.hpp"
#include "TRACE/tracemf.h"
#define  TRACE_NAME "StandaloneProgrammingBackend"

namespace {
trkdaq::DtcInterface* programming_target(trkdaq::DtcInterface* dtc, int link) {
  roc_programmer::checkStop();
  if (link < 0 || link >= 6) throw std::runtime_error("Programming requires one ROC link, 0-5");
  if (!dtc) dtc = trkdaq::DtcInterface::Instance(-1);
  if (!dtc || !dtc->fDtc || !dtc->LinkEnabled(link) || !dtc->LinkLocked(link))
    throw std::runtime_error("Programming requires an initialized DTC and an enabled, locked ROC link");
  return dtc;
}

// Every attempt has an I/O timeout; the attempt count bounds the whole poll.
// These are retry budgets, not strict wall-clock deadlines.
int wait_register(trkdaq::DtcInterface* dtc, int link, uint16_t address,
                  uint16_t mask, uint16_t expected, int attempts, int delayUs,
                  int ioTimeoutMs, uint16_t& last, bool rejectCommandErrors = true, bool retryable = false) {
  const auto start = std::chrono::steady_clock::now();
  const auto result = roc_programmer::pollRegister(address, mask, expected, attempts,
      [&]() { return dtc->fDtc->ReadROCRegister(DTCLib::DTC_Link_ID(link), address, ioTimeoutMs); },
      [&]() { std::this_thread::sleep_for(std::chrono::microseconds(delayUs)); }, rejectCommandErrors);
  last = result.last;
  if (result.rc != 0) {
    const auto elapsed = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::steady_clock::now() - start).count();
    const bool decodingError = address == 128 && roc_programmer::commandDecodeFailed(last);
    TLOG(retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("DTC:{} ROC:{} R{} {} after {} polls / {} ms; value:0x{:04x} mask:0x{:04x} expected:0x{:04x} {}",
        dtc->PcieAddr(),link,address,decodingError ? "command decoding error" :
          result.rc == -3 ? "terminal/ambiguous status" : "polling budget exhausted",
        result.polls,elapsed,last,mask,expected,
        address == 128 ? roc_programmer::describeCommandStatus(last) : "");
  }
  return result.rc;
}

// Ordinary register reads only. Never consume FIFO contents or resend a write.
// These are sequential observations after failure, not an atomic snapshot.
void report_write_failure(trkdaq::DtcInterface* dtc, int link, int offset, int words,
                          uint16_t last128, int rc, const std::vector<uint16_t>& request, bool retryable) {
  std::ostringstream details;
  details << std::format("DTC:{} ROC:{} SPI write failed address:0x{:08x} words:{} rc:{} last_polled_R128:0x{:04x}; ",
                         dtc->PcieAddr(),link,offset,words,rc,last128);
  details << roc_programmer::describeCommandStatus(last128) << "; "
          << roc_programmer::describeWriteFrame(StandaloneProgrammingBackend::RREG, request)
          << "; subsequent status:";
  for (uint16_t reg : {128,129,130,132,255}) {
    try {
      const auto value = dtc->fDtc->ReadROCRegister(DTCLib::DTC_Link_ID(link),reg,100);
      details << std::format(" R{}=0x{:04x}",reg,value);
      if (reg == 128) details << '(' << roc_programmer::describeCommandStatus(value) << ')';
      if (reg == 129 || reg == 130)
        details << std::format("(words:{},empty:{},full:{})",value & 0x7ff,bool(value & 0x1000),bool(value & 0x4000));
      if (reg == 255) details << '(' << roc_programmer::describePayloadCount(value, request.size()) << ')';
    } catch (const std::exception& error) {
      details << " R" << reg << " unavailable: " << error.what();
      break; // Do not keep probing a failing DCS transport.
    }
  }
  details << "; record not resent here; upload may erase/retry the containing segment. R132/R255 may refer to an earlier command if this command was not accepted.";
  TLOG(retryable ? TLVL_WARNING : TLVL_ERROR) << details.str();
}

void check_image(const std::string& filename, int offset) {
  const auto size = std::filesystem::file_size(filename);
  if (offset < 0 || size == 0 || size > uint64_t(std::numeric_limits<int>::max()) ||
      size + uint64_t(offset) > uint64_t(std::numeric_limits<int>::max()))
    throw std::runtime_error("Invalid programming image size or flash range: " + filename);
  std::ifstream file(filename, std::ios::binary);
  if (!file) throw std::runtime_error("Programming image is not readable: " + filename);
}

} // namespace


//-----------------------------------------------------------------------------
// GoldenVXX should always be the first image ( index 0, offset 0x10000)
// the rest versions could be overriding each other
// name = "": end of data
// assume that the image index is incremented monotonically
// 'FwVersion_t.index' is the image index in the directory catalog
//-----------------------------------------------------------------------------
// StandaloneProgrammingBackend::FwVersion_t drac_fw[] = {
//     { "GoldenV11",  0,
//       { 1,    0x10000, "/home/mu2etrk/test_stand/spi_files/GoldenV11.spi"          }, // 9530672 },
//       {-1,         -1, ""                                                          }, //     -1 }
//     },
//     { "ROCV14",     1,
//       { 1,  0x1010000, "/home/mu2etrk/test_stand/spi_files/ROCV14.spi"             }, // 9482832 },
//       { 1,  0x5000000, "/home/mu2etrk/test_stand/spi_files/ROCV14_stage3init.bin"  }, //  86384 }
//     },
//     { "ROCV15",     2,
//       { 1,  0x2010000, "/home/mu2etrk/test_stand/spi_files/ROCV15.spi"             }, // 9482832 },
//       { 1,  0x5040000, "/home/mu2etrk/test_stand/spi_files/ROCV15_stage3init.bin"  }, //  86384 }
//     },
//                                         // end of data marker
//     { "",          -1,
//       {-1,         -1, ""                                                          }, //     -1 },
//       {-1,         -1, ""                                                          }, //     -1 }
//     }
//   };

// StandaloneProgrammingBackend::FwVersion_t drac_fw[] = {
//     { "GoldenV17",  0,
//       { 1,    0x10000, "/home/mu2etrk/test_stand/spi_files/GoldenV17.spi"            }, // 9530672 },
//       {-1,         -1, ""                                                            }, //     -1 }
//     },
//     { "ROCV16",     1,
//       { 1,  0x1010000, "/home/mu2etrk/test_stand/spi_files/ROCV16.spi"               }, // 9482832 },
//       { 1,  0x5000000, "/home/mu2etrk/test_stand/spi_files/ROCV16_stage3init.bin"    }, //  86384 }
//     },
//                                         // end of data marker
//     { "ROCV16-1",   2,
//       { 1,  0x1010000, "/home/mu2etrk/test_stand/spi_files/ROCV16.spi"               }, // 9482832 },
//       { 1,  0x5000000, "/home/mu2etrk/test_stand/spi_files/ROCV16-1_stage3init.bin"  }, //  86384 }
//     },
//                                         // end of data marker
//     { "",          -1,
//       {-1,         -1, ""                                                          }, //     -1 },
//       {-1,         -1, ""                                                          }, //     -1 }
//     }
//  };

//-----------------------------------------------------------------------------
// Explicit catalog path; empty means no ROC entries for DIGI identification.
//-----------------------------------------------------------------------------
StandaloneProgrammingBackend::StandaloneProgrammingBackend(const char* ConfigFile, bool PrintConfig) {
  kSPI_CLEAR_SLEEP_US = 200000;       // 0.2 sec

  std::string fn = ConfigFile;
  if (fn.empty()) return; // ID/info queries do not require an image catalog.

  TLOG(TLVL_INFO) << std::format("using config file {}",fn);

  std::ifstream ifs(fn);
  if (ifs.is_open()) {
    nlohmann::json jf = nlohmann::json::parse(ifs);
    if (jf.is_object() && (jf.contains("rocs") || jf.contains("digis"))) {
      if (jf.contains("rocs") && !jf.at("rocs").is_array())
        throw std::runtime_error("Catalog rocs must be an array");
      jf = jf.value("rocs", nlohmann::json::array());
    }
    if (!jf.is_array() && !jf.is_object())
      throw std::runtime_error("ROC catalog must be an array or object");
    if (PrintConfig) std::cout << std::format("Available versions:\n--------------------\n");
    for (auto& e : jf.items()) {
      nlohmann::json o = e.value();

      FwVersion_t fv;

      fv.name               = o["version"];
      fv.index              = o["index"];
      if (o.contains("verify_after_write"))
        throw std::runtime_error("Move verify_after_write into fpga_image and bin_image for version " + fv.name);
      for (const auto* key : {"fpga_image", "bin_image"}) {
        const auto& image = o.at(key);
        if (image.contains("verify_after_write") && !image.at("verify_after_write").is_boolean())
          throw std::runtime_error(std::string(key) + ".verify_after_write must be a JSON boolean for version " + fv.name);
      }
      fv.spi_file.verify_after_write = o.at("fpga_image").value("verify_after_write", true);
      fv.bin_file.verify_after_write = o.at("bin_image").value("verify_after_write", true);
      fv.spi_file.load_flag = o["fpga_image"]["load_flag"];
      std::string s         = o["fpga_image"]["offset"];
      fv.spi_file.offset    = std::stoi(s,nullptr,0);
      fv.spi_file.fn        = o["fpga_image"]["filename"];

      fv.bin_file.load_flag = o["bin_image"]["load_flag"];
      s                     = o["bin_image"]["offset"];
      fv.bin_file.offset    = std::stoi(s,nullptr,0);
      fv.bin_file.fn        = o["bin_image"]["filename"];

      _drac_fw.push_back(fv);

      if (PrintConfig) {
        std::cout << std::format("version: {:10} index:{}\n",fv.name,fv.index);
        std::cout << "      verify_after_write: fpga_image=" << (fv.spi_file.verify_after_write ? "true" : "false")
                  << " bin_image=" << (fv.bin_file.verify_after_write ? "true" : "false") << '\n';
        std::cout << std::format("{:5} spi_file: load_flag:{:2} offset:0x{:08x} fn:{}\n",
                                 "",fv.spi_file.load_flag,fv.spi_file.offset,fv.spi_file.fn);
        std::cout << std::format("{:5} bin_file: load_flag:{:2} offset:0x{:08x} fn:{}\n",
                                 "",fv.bin_file.load_flag,fv.bin_file.offset,fv.bin_file.fn);
      }
      }
  }
  else {
    throw std::runtime_error("Cannot read catalog: " + fn);
  }
}

//-----------------------------------------------------------------------------
// if Spi=1, return SPI image, otherwise - bin
//----------------------------------------------------------------------------
const StandaloneProgrammingBackend::FwVersion_t* StandaloneProgrammingBackend::get_version(const std::string& Version) {

  FwVersion_t* fw(nullptr);

  int nv = _drac_fw.size();
  for (int i=0; i<nv; i++) {
    FwVersion_t* v = &_drac_fw[i];
    if (v->name == Version) {
      fw = v;
      break;
    }
  }

  if (fw == nullptr) TLOG(TLVL_ERROR) << "fw version:" << Version << " is not defined, return NULL pointer.";

  return fw;
}

//-----------------------------------------------------------------------------
// if Spi=1, return SPI image, otherwise - bin
//----------------------------------------------------------------------------
const StandaloneProgrammingBackend::ImageData_t* StandaloneProgrammingBackend::get_image_data(const std::string& Version, const std::string Spi) {

  const FwVersion_t* fw = get_version(Version);

  if (fw == nullptr) {
    TLOG(TLVL_ERROR) << std::format("fw version:{} is not defined, BAIL OUT.\n",Version);
    return (const ImageData_t*) nullptr;
  }

  if (Spi == "spi") return (const ImageData_t*) &fw->spi_file;
  else              return (const ImageData_t*) &fw->bin_file;
}

//-----------------------------------------------------------------------------
// clears SPI memory in 64k blocks
//-----------------------------------------------------------------------------
// void spi_clear(int Link, int Address, int NBytes) {
int StandaloneProgrammingBackend::spi_clear_memory(trkdaq::DtcInterface* Dtc_i, int Link, int Offset, int NBytes, int DebugMode, bool SegmentRetry, bool Retryable) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (Offset < 0 || NBytes <= 0 || uint64_t(Offset)+uint64_t(NBytes) > uint64_t(std::numeric_limits<int>::max())) return -1;
  int rc(0);

  if (Dtc_i == nullptr) Dtc_i = trkdaq::DtcInterface::Instance(-1);

  bool increment_address(false);
                                              // 5 words
  std::vector<uint16_t> input;

  TLOG(TLVL_DEBUG+1) << std::format("clearing nbytes:{} starting from address 0x:{:08x}\n",NBytes,Offset);

  input.push_back(SPI_CLEAR);                 // SPI clear
  input.push_back( Offset         & 0xFFFF);  //
  input.push_back((Offset  >> 16) & 0xFFFF);  //
  input.push_back( NBytes         & 0xFFFF);  //
  input.push_back((NBytes  >> 16) & 0xFFFF);  //

  auto roc  = DTCLib::DTC_Link_ID(Link);
  Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,false,increment_address,100);

  if (DebugMode & 0x1) {
    std::cout << __func__ << ": SPI_CLEAR input written " << std::endl;
  }

  uint16_t u;
  // A retry erase may initially see the failed erase/write's R128. Like ROOT, wait
  // for exact completion rather than rejecting that old error immediately.
  // The unchanged 5000-poll bound also covers errors from the new erase: they
  // cannot become success, but an unchanged old/new error is indistinguishable.
  rc = wait_register(Dtc_i, Link, 128, 0xffff, 0x8000, 5000, 5000, 100, u, !SegmentRetry, Retryable);
  if (rc != 0) return rc;

  if (u != 0x8000) {
    TLOG(TLVL_ERROR) << std::format("timeout reg:{:03d} val:0x{:04x}\n",128,u);
    rc = -1;
  }
                                        // sleep , by default , for 200 ms
  std::this_thread::sleep_for(std::chrono::microseconds( kSPI_CLEAR_SLEEP_US));

  TLOG(TLVL_DEBUG+1) << Form("reg:%03i val:0x%04x\n",128,u);
  return rc;
}

//-----------------------------------------------------------------------------
// program IAP
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_program_roc(trkdaq::DtcInterface* Dtc_i, int Link, const std::string& Version, bool WaitForCompletion) {
  Dtc_i = programming_target(Dtc_i, Link);
  const FwVersion_t* ver = get_version(Version);
  if (!ver || ver->index < 0 || ver->index >= 16 || ver->spi_file.load_flag <= 0) return -1;
  TLOG(TLVL_INFO) << std::format("Activating DTC:{} ROC:{} version:{} index:{}; wait_for_completion:{}",
                                 Dtc_i->PcieAddr(), Link, Version, ver->index, WaitForCompletion);
  std::vector<uint16_t> input{PROGRAM_IAP_W_INDEX, uint16_t(ver->index), 0, 0, 0};
  const auto roc = DTCLib::DTC_Link_ID(Link);
  // No ROC acknowledgement is requested: a successful write is not proof of activation.
  if (!Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,false,false,100))
    throw std::runtime_error("Activation request write failed; outcome unknown; not retried");
  if (!WaitForCompletion) {
    std::cout << "WARNING: activation request sent; ROC acceptance, completion and firmware identity "
                 "are unverified. No recovery wait or status check. Configure through ots/MIDAS "
                 "and inspect firmware afterward.\n" << std::flush;
    return 0;
  }
  sleep(35); // Existing recovery delay while the FPGA reloads.
  DtcCommunication communication{*Dtc_i->fDtc, roc};
  waitForRocActivation(
      [&]() { return communication.readReadiness(); },
      [&]() {
        auto* device = Dtc_i->fDtc->GetDevice();
        const bool alreadyOwned = device->thread_owns_dcs_lock();
        try {
          return Dtc_i->fDtc->ReadROCRegister(roc, 128, 1000);
        } catch (...) {
          // The inspected DTC library can throw before ending its transaction.
          // Release only a lock acquired by this read on the calling thread.
          if (!alreadyOwned && device->thread_owns_dcs_lock()) device->end_dcs_transaction();
          throw;
        }
      },
      []() { std::this_thread::sleep_for(std::chrono::milliseconds(500)); });
  const int programmingRC = Dtc_i->fDtc->ReadROCRegister(roc,REG_STATUS,1000);
  if (programmingRC != 0) return programmingRC;

  TLOG(TLVL_INFO) << std::format("DTC:{} ROC:{} activation completed; programming status:0",
                                 Dtc_i->PcieAddr(), Link);
  return 0;
}



//-----------------------------------------------------------------------------
void StandaloneProgrammingBackend::spi_program_iap_w_index(trkdaq::DtcInterface* Dtc_i, int Link, int Index) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (Index < 0 || Index >= 16) throw std::runtime_error("Invalid ROC IAP target");
  if (Dtc_i == nullptr) Dtc_i = trkdaq::DtcInterface::Instance(-1);

  bool increment_address(false);
                                              // 5 words
  std::vector<uint16_t> input;

  input.push_back(PROGRAM_IAP_W_INDEX);                 // SPI clear
  input.push_back( Index        & 0xFFFF);  //
  input.push_back((Index >> 16) & 0xFFFF);  //
  input.push_back(0);  //
  input.push_back(0);

  auto roc  = DTCLib::DTC_Link_ID(Link);
  Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,false,increment_address,100);

  sleep(40);
                                        // wait till the command is executed
  uint16_t u;
  if (wait_register(Dtc_i, Link, 128, 0xffff, 0x8000, 5000, 5000, 1000, u) != 0)
    throw std::runtime_error("ROC IAP did not complete successfully");

  uint16_t status;
  status = Dtc_i->fDtc->ReadROCRegister(roc,REG_STATUS,1000);
  if (status != 0) throw std::runtime_error("ROC IAP returned a programming error");
  std::cout << __func__ << ":END status:" << status << std::endl;
}

//-----------------------------------------------------------------------------
// restricted functionality tool
// assumes that the ROC has already been programmed and the directory catalog for
// indices 0 and 1 has correct image offsets
// explicitly use versions at indices 0 and 1 for 'GoldenVXX' and 'ROCVXX'
// 'LinkMask' is in a 'hex' format, so 'all links' = 0x111111
//-----------------------------------------------------------------------------
int  StandaloneProgrammingBackend::spi_reprogram_roc(trkdaq::DtcInterface* Dtc_i, int LinkMask) {
  int rc(0);
  if (LinkMask == 0) return 0;
  if ((LinkMask & ~0x111111) != 0 || _drac_fw.size() < 2) return -1;
  if (!Dtc_i) Dtc_i = trkdaq::DtcInterface::Instance(-1);
  if (!Dtc_i) return -1;
  for (int lnk=0; lnk<6; lnk++) {
    int requested = (LinkMask >> 4*lnk) & 0x1;
    if (requested == 0)                                     continue;
    if (Dtc_i->LinkEnabled(lnk) == 0) {
      TLOG(TLVL_WARNING) << std::format("link:{} not enabled, SKIP",lnk);
      continue;
    }
    if (Dtc_i->LinkLocked (lnk) == 0) {
      TLOG(TLVL_WARNING) << std::format("link:{} enabled but not locked, SKIP",lnk);
      continue;
    }
                                        // upload 'GoldenVXX'
    FwVersion_t* v0 = &_drac_fw[0];
    rc = spi_write_version(Dtc_i,lnk,v0->name);
    if (rc != 0)                                             return rc;
                                        // upload 'ROCVXX'
    FwVersion_t* v1 = &_drac_fw[1];
    rc = spi_write_version(Dtc_i,lnk,v1->name);
    if (rc != 0)                                             return rc;
                                        // program 'ROCVXX'
    rc = spi_program_roc  (Dtc_i,lnk,v1->name);
    if (rc != 0)                                             return rc;
  }
  return rc;
}

//-----------------------------------------------------------------------------
// program IAP by address - not really needed
//-----------------------------------------------------------------------------
void StandaloneProgrammingBackend::spi_program_iap_w_address(trkdaq::DtcInterface* Dtc_i, int Link, int ImageOffset) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (ImageOffset < 0) throw std::runtime_error("Invalid ROC IAP target");
  if (Dtc_i == nullptr) Dtc_i = trkdaq::DtcInterface::Instance(-1);

  TLOG(TLVL_DEBUG) << std::format("START PCIE:{} Link:{}",Dtc_i->PcieAddr(),Link);

  bool increment_address(false);
                                              // 5 words
  std::vector<uint16_t> input;

  input.push_back(PROGRAM_IAP_W_ADDRESS);                 // SPI clear
  input.push_back((ImageOffset      ) & 0xFFFF);  //
  input.push_back((ImageOffset >> 16) & 0xFFFF);  //
  input.push_back(0);  //
  input.push_back(0);

  auto roc  = DTCLib::DTC_Link_ID(Link);
  Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,false,increment_address,100);

                                        // wait till the command is executed
  uint16_t u;
  if (wait_register(Dtc_i, Link, 128, 0xffff, 0x8000, 5000, 5000, 1000, u) != 0)
    throw std::runtime_error("ROC IAP did not complete successfully");

  uint16_t status;
  status = Dtc_i->fDtc->ReadROCRegister(roc,REG_STATUS,1000);
  if (status != 0) throw std::runtime_error("ROC IAP returned a programming error");
  TLOG(TLVL_DEBUG) << std::format("END  PCIE:{} Link:{} status:{}",Dtc_i->PcieAddr(),Link,status);
}


//-----------------------------------------------------------------------------
// Read in 64-word (128-byte) requests: ROC firmware fills whole blocks only.
// This also stays below the transport's 127-word limit. Pad short tail reads.
// DebugMode: bit0: print one-liner
// NWords may span multiple requests; copy only the requested words to Res.
// upon success returns rc=0, otherwise rc<0
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_read_record(trkdaq::DtcInterface* Dtc_i, int Link, uint32_t SpiOffset, int NWords, uint16_t* Res, int DebugMode) {
  Dtc_i = programming_target(Dtc_i, Link);
  const auto roc = DTCLib::DTC_Link_ID(Link);
  return roc_programmer::readSpiWords(SpiOffset, NWords, Res,
      [&](uint32_t address, std::vector<uint16_t>& buf) -> int {
    constexpr int nw=64;
    std::vector<uint16_t> input{SPI_FLASH_READ,uint16_t(address),uint16_t(address>>16),uint16_t(nw*2),0};
    RocReplyAccess access{*Dtc_i->fDtc, roc, RREG};
    buf = roc_programmer::exchangeReply(access, input, nw,
        std::format("DTC {} link {} SPI read address 0x{:08x}", Dtc_i->PcieAddr(), Link, address));
    if (DebugMode & 0x8) Dtc_i->PrintBuffer(buf.data(),buf.size(),address);
    return 0;
  });
}

//-----------------------------------------------------------------------------
// read one segment (or less) starting from 'SpiOffset' in SPI memory
// NBytes is 0x10000 or less
// actual reads from SPI memory are done using records of 'record_size'
// exit in case of an error
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_read_segment(trkdaq::DtcInterface* Dtc_i, int Link, uint32_t SpiOffset, int NBytes, std::vector<char>& Res, int DebugMode) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (NBytes <= 0 || NBytes > 0x10000 ||
      uint64_t(SpiOffset) + uint64_t(NBytes) > uint64_t(std::numeric_limits<int>::max())) return -1;
  Res.clear();
  Res.resize(NBytes);
  for (int offset=0; offset<NBytes; offset+=128) {
    const int nb = std::min(128, NBytes-offset);
    std::vector<uint16_t> words((nb+1)/2);
    const int rc = spi_read_record(Dtc_i, Link, SpiOffset+offset, words.size(), words.data(), DebugMode);
    if (rc != 0) { Res.clear(); return rc; }
    for (int i=0; i<nb; ++i) Res[offset+i] = char((words[i/2] >> (8*(i%2))) & 0xff);
  }
  return 0;
}

//-----------------------------------------------------------------------------
// validate image already writen to SPI memory
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_validate_segment(trkdaq::DtcInterface* Dtc_i, int Link, const ImageData_t* Image, int Segment, int DebugMode) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (!Image) return -1;
  check_image(Image->fn, Image->offset);
  int rc = 0;
//-----------------------------------------------------------------------------
// open input file and determine its size
//-----------------------------------------------------------------------------
  std::ifstream file(Image->fn, std::ios::binary);
  if (not file.is_open()) {
    TLOG(TLVL_ERROR) << std::format("failed to open file:{} . BAIL OUT",Image->fn);
    return -1;
  }

  file.seekg(0, std::ios::end);
  const auto fileSize = file.tellg();
  if (fileSize <= 0 || fileSize > std::numeric_limits<int>::max()) return -1;
  int fsize = static_cast<int>(fileSize);
  file.seekg(0, std::ios::beg);
//-----------------------------------------------------------------------------
// clear the spi memory for image at index *** ###
//-----------------------------------------------------------------------------
  TLOG(TLVL_DEBUG) << std::format("fn:{} fsize:{}",Image->fn,fsize);
//-----------------------------------------------------------------------------
// read the input file and upload its content to the SPI memory
// have to do everything in 64K blocks - this is the unit in which the SPI memory
// is getting reset
//-----------------------------------------------------------------------------
  int const segment_size(0x10000); // the SPI memory is cleared in 64K segments

  std::vector<char> fileData(fsize);
  file.read(fileData.data(), fsize);
  if (!file) return -1;

  int nb_read_tot(0);
                                                 // offset in the image file
  if (Segment < 0 || uint64_t(Segment)*segment_size >= uint64_t(fsize)) return -1;
  int segment_offset  = Segment*segment_size;

  int nb_to_read     = segment_size;
                                                 // handle last, potentially shorter, block
  if (segment_offset+segment_size > fsize) {
    nb_to_read = fsize-segment_offset;
  }
                                                 // first address in SPI memory
  int spi_offset   = Image->offset+segment_offset;
//-----------------------------------------------------------------------------
// read one segment, 64K or less
//-----------------------------------------------------------------------------
  std::vector<char> readback;
  rc = spi_read_segment(Dtc_i,Link,spi_offset,nb_to_read,readback);
  if (rc == 0) {
    nb_read_tot += nb_to_read;
                                                 // compare to the original
    for (int i=0; i<nb_to_read; ++i) {
      if (readback[i] != fileData[segment_offset+i]) {
//-----------------------------------------------------------------------------
// if an inconsistency has been detected, print diagnostics and try to rewrite up to 3 times
//-----------------------------------------------------------------------------
        TLOG(TLVL_ERROR) << std::format("PCIE:{} Link:{} segment SPI offset:0x{:08x}\n",Dtc_i->PcieAddr(),Link,spi_offset)
                         << std::format(" segment number {:5d} byte at file offset:0x{:08x}",Segment,segment_offset+i)
                         << std::format(" is:0x{:2x}",(uint8_t)fileData[segment_offset+i])
                         << std::format(" readback byte offset:0x{:08x} value:0x{:x}",i, (uint8_t) readback[i]);
        rc = -2;
        break;
      }
    }
    if (rc == 0) {
      TLOG(TLVL_INFO) << std::format("PCIE:{} Link:{} segment:{} : validation succeeded",Dtc_i->PcieAddr(),Link,Segment);
    }
  }
//-----------------------------------------------------------------------------
// if rc = 0, the readback and the validation succeeded, nothing more to do
//-----------------------------------------------------------------------------
  if (rc != 0) {
    TLOG(TLVL_ERROR) << std::format("validation failed, rc:{} . BAIL OUT",rc);
    return rc;
  }

  TLOG(TLVL_DEBUG) << std::format("END rc:{} nb_read_tot:{}",rc,nb_read_tot);
  return rc;
}

//-----------------------------------------------------------------------------
// validate image already writen to SPI memory
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_validate_image(trkdaq::DtcInterface* Dtc_i, int Link, const std::string& Version, const std::string& Type, int DebugMode, int EdgeBytes) {
  Dtc_i = programming_target(Dtc_i, Link);
  int rc = 0;
//-----------------------------------------------------------------------------
// open input file and determine its size
//-----------------------------------------------------------------------------
  const ImageData_t* image = get_image_data(Version, Type);
  if (image == nullptr) {
    TLOG(TLVL_ERROR) << std::format("image {}:{} not found. BAIL OUT",Version,Type);
    return -1;
  }

  std::ifstream file(image->fn, std::ios::binary);
  if (not file.is_open()) {
    TLOG(TLVL_ERROR) << std::format("failed to open file:{} . BAIL OUT",image->fn);
    return -1;
  }

  file.seekg(0, std::ios::end);
  const auto fileSize = file.tellg();
  if (fileSize <= 0 || fileSize > std::numeric_limits<int>::max()) return -1;
  if (image->offset < 0 || uint64_t(image->offset) + uint64_t(fileSize) > uint64_t(std::numeric_limits<int>::max())) return -1;
  const auto ranges = roc_programmer::verificationRanges(static_cast<uint64_t>(fileSize), EdgeBytes);
  const auto compared = roc_programmer::comparedBytes(ranges);
  std::cout << std::format("{}: {} comparing {} of {} bytes at SPI offset 0x{:08x}{}\n",
      EdgeBytes > 0 ? "Quickverify" : "Verify", Type, compared, static_cast<int>(fileSize), image->offset,
      compared < uint64_t(fileSize) ? " (middle bytes NOT checked)" : " (entire image)");

  // Seek/read only selected ranges. An unaligned final range starts at exactly
  // file_size - EdgeBytes; the existing byte reader handles arbitrary SPI addresses.
  constexpr int chunkBytes = 0x10000;
  int total = 0;
  for (const auto& range : ranges) {
    std::cout << std::format("  file bytes [0x{:x},0x{:x}) SPI [0x{:08x},0x{:08x})\n",
                            range.offset, range.offset + range.bytes,
                            image->offset + range.offset, image->offset + range.offset + range.bytes);
    for (int pos = 0; pos < range.bytes;) {
      const int bytes = std::min(chunkBytes, range.bytes - pos);
      const int fileOffset = range.offset + pos;
      const int spiOffset = image->offset + fileOffset;
      std::vector<char> expected(bytes);
      file.seekg(fileOffset, std::ios::beg);
      if (!file.read(expected.data(), bytes)) return -1;
      std::vector<char> actual;
      rc = spi_read_segment(Dtc_i, Link, spiOffset, bytes, actual);
      if (rc != 0) return rc;
      if (actual.size() != expected.size()) return -4;
      for (int i = 0; i < bytes; ++i) {
        if (actual[i] != expected[i]) {
          TLOG(TLVL_ERROR) << std::format("DTC:{} ROC:{} {} verification mismatch file byte:0x{:x} SPI byte:0x{:08x} expected:0x{:02x} actual:0x{:02x}",
              Dtc_i->PcieAddr(), Link, Type, fileOffset+i, spiOffset+i, uint8_t(expected[i]), uint8_t(actual[i]));
          return -2;
        }
      }
      total += bytes;
      pos += bytes;
    }
  }
  TLOG(TLVL_INFO) << std::format("-- END rc:0 nb_read_tot:{}", total);
  return 0;
}

//-----------------------------------------------------------------------------
// mu2etrk@mu2edaq22:~/test_stand/daquser_001>cat ../monica_008/flash_nmap
// 0x10000
// 0x1010000
// 0x5000000
// works - can read back
// what's written is defined by the config file
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_write_directory(trkdaq::DtcInterface* Dtc_i, int Link) {
  Dtc_i = programming_target(Dtc_i, Link);
  int catalogIndex=0;
  for (const auto& version : _drac_fw) {
    if (version.spi_file.load_flag <= 0) continue;
    if (catalogIndex >= 16 || version.index != catalogIndex || version.spi_file.offset < 0)
      return -1;
    ++catalogIndex;
  }
  if (catalogIndex == 0) return -1;
  int rc(0);
  if (Dtc_i == nullptr) Dtc_i = trkdaq::DtcInterface::Instance(-1);

  bool increment_address(false);

  TLOG(TLVL_INFO) << std::format("-- START: DTC:{} Link:{} clear SPI memory segment at 0x0000\n",Dtc_i->PcieAddr(),Link);

  rc = spi_clear_memory(Dtc_i,Link,0x0,0x10000);
  if (rc != 0) return rc;

  int nimages = 0;
  for (auto fw: _drac_fw) {
    if (fw.spi_file.load_flag > 0) ++nimages;
  }

  TLOG(TLVL_INFO) << std::format("write catalog, nimages:{}\n",nimages);

  std::vector<uint16_t> input;
                                           // 5 words
  input.push_back(SPI_WRITE_DIRECTORY);    // SPI flash read
  input.push_back(nimages & 0xFFFF);       // nimages LSB
  input.push_back(0               );       // nimages MSB
  input.push_back(0               );       // 2nd command : 2 16-bit words - uunused
  input.push_back(0               );       // unused
//-----------------------------------------------------------------------------
// to form the record to be written, assume that the image index is incremented monotonically
// directory catalog only contains offsets of the SPI images
//-----------------------------------------------------------------------------
  for (auto fw: _drac_fw) {
    if (fw.spi_file.load_flag > 0) {
      int offset = fw.spi_file.offset;
      input.push_back( offset        & 0xFFFF);                             //
      input.push_back((offset >> 16) & 0xFFFF);                             //
    }
  }

  auto roc  = DTCLib::DTC_Link_ID(Link);
  Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,false,increment_address,100);
//-----------------------------------------------------------------------------
// hopefully, OK. lets see how it goes
//------------------------------------------------------------------------------
  int      wait_time_us(5000),  kMaxTries(5000);
  uint16_t u;

  int ntries = 0;
  while (((u = Dtc_i->fDtc->ReadROCRegister(roc,128,1000)) != 0x8000)  and (ntries < kMaxTries)) {
    std::this_thread::sleep_for(std::chrono::microseconds(wait_time_us));
    ntries++;
  };

  if (ntries > 0) {
    TLOG(TLVL_DEBUG+1) << std::format("DTC:{} ROC:{} polling R128 took {:4} extra attempts {} us each",
                                      Dtc_i->PcieAddr(),Link,ntries,wait_time_us);
    if (ntries == kMaxTries) {
      TLOG(TLVL_ERROR) << std::format("DTC:{} ROC:{} : R128 not ready after {:4} polls of {:4} us. BAIL OUT",
                                      Dtc_i->PcieAddr(),Link,ntries,wait_time_us);
      return -2;
    }
  }
                                        // read return code
  rc = Dtc_i->fDtc->ReadROCRegister(roc,132,1000);

  TLOG(TLVL_INFO) << std::format("-- END rc:{}\n",rc);

  return rc;
}

//-----------------------------------------------------------------------------
// returns 0 if OK and an error code otherwise
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_write_record(trkdaq::DtcInterface* Dtc_i, int Link, int FirstAddr, int NWords, uint16_t* Data, int DebugMode, bool Retryable) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (NWords <= 0 || NWords > 512 || !Data || FirstAddr < 0 || uint64_t(FirstAddr)+2*uint64_t(NWords) > uint64_t(std::numeric_limits<int>::max())) return -1;
  if (Dtc_i == nullptr) Dtc_i = trkdaq::DtcInterface::Instance(-1);

  bool increment_address(false);
  bool done             (false);
  int  ntries           (0);

  TLOG(TLVL_DEBUG+1) << std::format("-- START: DTC:{} ROC:{}",Dtc_i->PcieAddr(),Link);

  auto roc  = DTCLib::DTC_Link_ID(Link);

  std::vector<uint16_t> input; // Retain the exact sent payload for failure diagnostics.
  while (ntries < 3) {
    input.clear();

    input.push_back(SPI_WRITE_RECORD);            // SPI clear
    input.push_back( FirstAddr        & 0xFFFF);  //
    input.push_back((FirstAddr >> 16) & 0xFFFF);  //
    input.push_back( NWords           & 0xFFFF);  //
    input.push_back((NWords    >> 16) & 0xFFFF);  //

    for (int i=0; i<NWords; ++i) {
      input.push_back(Data[i  ]);
    }

    //    Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,true,increment_address,100);
    try {
      Dtc_i->fDtc->WriteROCBlock(roc,RREG,input,false,increment_address,100);
    } catch (const std::exception& error) {
      // Do not perform further DCS reads after a transport exception.
      throw std::runtime_error(std::format("DTC:{} ROC:{} SPI write address:0x{:08x} send failed; outcome uncertain, write NOT retried: {}; {}",
          Dtc_i->PcieAddr(),Link,FirstAddr,error.what(),roc_programmer::describeWriteFrame(RREG,input)));
    }
    ntries += 1;
//-----------------------------------------------------------------------------
// the suspicion is that sometimes the ROC doesn't recieve all data
// potential workaround: read ROC register 0 multiple times, till the read succeeds
// that provides "fake data" the ROC needs to complete reading of the missing part of
// the data
//-----------------------------------------------------------------------------
    bool     r01_ok(false);
    int      n_r01_reads(0);
    uint16_t r01(0);

    while ((not r01_ok) and (n_r01_reads < 1)) {
      try {
        n_r01_reads += 1;
        r01 = Dtc_i->fDtc->ReadROCRegister(roc,0,1000);
        if (r01 == 0x1234) {
                                        // success
          r01_ok = true;
          break;
        }
      }
      catch (...) {
//-----------------------------------------------------------------------------
// assume timeout and continue trying
//------------------------------------------------------------------------------
        TLOG(Retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("n_r01_reads:{}, couldn't read register 0 afer writing NWords:{} to 0x:{:08x}",
                                        n_r01_reads,NWords,FirstAddr);
        if (DebugMode & 0x8) {
          Dtc_i->PrintBuffer(Data,NWords,FirstAddr);
        }
      }
    }

    if (r01_ok) {
      if (n_r01_reads == 1) {
                                        // succeeded from the first time, everything looks OK
        done = true;
        break;
      }
      else {
//-----------------------------------------------------------------------------
// first read failed, need to retry writing
//-----------------------------------------------------------------------------
        TLOG(TLVL_WARNING) << std::format("success after n_r01_reads:{}, retrying write to offset:0x{:08x}",
                                          n_r01_reads,FirstAddr);
      }
    }
    else  {
//-----------------------------------------------------------------------------
// read not successful , don't know what to do, bail out
//-----------------------------------------------------------------------------
      TLOG(Retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("after nreads:{} r01:0x{:04x}; record attempt stopped",n_r01_reads,r01);
      TLOG(Retryable ? TLVL_WARNING : TLVL_ERROR) << "Write outcome uncertain; upload may erase/retry the containing segment; "
                       << roc_programmer::describeWriteFrame(RREG,input);
      return -2;
    }
//-----------------------------------------------------------------------------
// read of register 0 succeeded, try to write again
//-----------------------------------------------------------------------------
  }

  if (not done) {
                                        // tried to write record 5 times, didn't succeed, bail out
    TLOG(Retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("couldn't read register 0; record attempt stopped");
    return -2;
  }

  uint16_t u = 0;
  // Preserve the 1000-poll / 2-ms cadence, but recognize terminal errors and
  // accept success on the final allowed poll. Never issue an extra uncounted read.
  int completion;
  try {
    completion = wait_register(Dtc_i,Link,128,0xffff,0x8000,1000,2000,1000,u,true,Retryable);
  } catch (const std::exception& error) {
    throw std::runtime_error(std::format("DTC:{} ROC:{} SPI write address:0x{:08x} words:{} completion read failed; outcome uncertain, write NOT retried: {}; {}",
                                         Dtc_i->PcieAddr(),Link,FirstAddr,NWords,error.what(),roc_programmer::describeWriteFrame(RREG,input)));
  }
  if (completion != 0) {
    report_write_failure(Dtc_i,Link,FirstAddr,NWords,u,completion,input,Retryable);
    return completion;
  }

  int rc = Dtc_i->fDtc->ReadROCRegister(roc,132,1000);

  if (rc != 0) {
    TLOG(Retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("[{}:{}] Write failed NWords:{} to SPI address 0x{:08x}, rc=:{}\n",
                             __func__,__LINE__,NWords,FirstAddr,rc);
    if (DebugMode & 0x2) {
      Dtc_i->PrintBuffer(Data,NWords,FirstAddr);
    }
  }

  TLOG(TLVL_DEBUG+1) << std::format("-- END: rc:{}",rc);
  return rc;
}

//-----------------------------------------------------------------------------
// write a single 64K byte segment (or less) . Return in case of an error
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_write_segment(trkdaq::DtcInterface* Dtc_i, int Link, const char* Data, int NBytes, int SpiOffset, int DebugMode, bool Retryable) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (NBytes <= 0 || NBytes > 0x10000 || !Data || SpiOffset < 0 || uint64_t(SpiOffset)+uint64_t(NBytes) > uint64_t(std::numeric_limits<int>::max())) return -1;
  const int record_size (0x400);   // write 1Kbytes blocks
  int rc(0);

  TLOG(TLVL_DEBUG) << std::format("START: DTC:{} Link:{} writing NBytes:{} starting from offset 0x:{:08x} in SPI memory\n",
                                  Dtc_i->PcieAddr(),Link,NBytes,SpiOffset);
//-----------------------------------------------------------------------------
// can write only 1024 bytes (512 shorts) at a time
//-----------------------------------------------------------------------------
  int first_addr     = SpiOffset;
  int nb_written     = 0;

  bool done(false);
  while (not done) {
    int nb      = record_size;         // however, write in 2-byte words
    int nb_left = NBytes-nb_written;   // n bytes left to write within the segment
    if (nb_left < record_size) nb  = nb_left;

    if (nb > 0) {
//-----------------------------------------------------------------------------
// write next record
//-----------------------------------------------------------------------------
      TLOG(TLVL_DEBUG+1) << std::format(": nb:{:4d} first_addr:0x{:08x}",nb,first_addr)
                         << std::format(" nb_written:{:8d}\n",nb_written);

      // std::this_thread::sleep_for(std::chrono::microseconds(1000));
      int spi_offset = first_addr+nb_written;             // offset in bytes
      std::vector<uint16_t> words((nb+1)/2, 0xffff);
      for (int i=0; i<nb; ++i) {
        const uint16_t byte = static_cast<unsigned char>(Data[nb_written+i]);
        const int shift = 8*(i%2);
        words[i/2] = (words[i/2] & ~(0xffu << shift)) | (byte << shift);
      }
      rc = spi_write_record(Dtc_i,Link,spi_offset,words.size(),words.data(),DebugMode,Retryable);

      std::this_thread::sleep_for(std::chrono::microseconds(1000));
      if (rc != 0) {
        TLOG(Retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("Write failed at SPI offset:0x{:08x}; segment attempt stopped\n",spi_offset);
        return rc;
      }
//-----------------------------------------------------------------------------
// write succeeded
//-----------------------------------------------------------------------------
      nb_written += nb;
    }
    else {
      done = true;
    }
  }
  TLOG(TLVL_INFO) << std::format("END rc:{} written_bytes:0x{:05x} starting_offset:0x{:08x}\n",rc,nb_written,SpiOffset);
  return rc;
}

//-----------------------------------------------------------------------------
// attn: not compete yet!
//
//  /home/mu2etrk/test_stand/spi_files:
//  drwxr-x---  2 mu2etrk mu2e    4096 Aug 26 16:20 .
//  drwxr-xr-x 60 mu2etrk mu2e    4096 Aug 20 16:47 ..
//  -rw-r-----  1 mu2etrk mu2e 9524032 Aug 20 16:47 GoldenV10.spi
//  -rw-r-----  1 mu2etrk mu2e 9480352 Aug 20 16:47 ROC.spi
//  -rw-r-----  1 mu2etrk mu2e   82272 Aug 20 16:48 ROCV12-3_stage3init.bin
//  -rw-r-----  1 mu2etrk mu2e 9480352 Aug 20 16:47 ROCV12.spi
//  -rw-r-----  1 mu2etrk mu2e 9480352 Aug 20 16:47 ROCV13.spi
//
// Index       : index in the spi_data table of the image to load
// TestMode = 1: don't write to memory, just clear the memory and count
// NWrites     : number of records to write, -1: write all
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_write_image(trkdaq::DtcInterface* Dtc_i, int Link, const ImageData_t* Image, int DebugMode) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (!Image) return -1;
  // Apply this image's setting independently; retain unrelated debug flags.
  DebugMode = (DebugMode & ~0x10000) | (Image->verify_after_write ? 0x10000 : 0);
  check_image(Image->fn, Image->offset);
  int rc = 0;
//-----------------------------------------------------------------------------
// open input file and determine its size
//-----------------------------------------------------------------------------
  TLOG(TLVL_INFO) << std::format("-- START load image to DTC:{} link:{} from Image->fn:{} offset:0x{:08x}\n",
                                 Dtc_i->PcieAddr(),Link,Image->fn,Image->offset);

  std::ifstream file(Image->fn, std::ios::binary);
  if (not file.is_open()) {
    TLOG(TLVL_ERROR) << std::format("failed to open file:{} . BAIL OUT\n",Image->fn);
    return -1;
  }

  file.seekg(0, std::ios::end);
  const auto fileSize = file.tellg();
  if (fileSize <= 0 || fileSize > std::numeric_limits<int>::max()) return -1;
  int fsize = static_cast<int>(fileSize);
  file.seekg(0, std::ios::beg);
//-----------------------------------------------------------------------------
// read the input file and upload its content to the SPI memory
// have to do everything in 64K blocks - this is the unit in which the SPI memory
// is getting reset
//-----------------------------------------------------------------------------
  int const segment_size(0x10000); // the SPI memory is cleared in 64K segments

  std::vector<char> fileData(fsize);
  file.read(fileData.data(), fsize);
  if (!file) return -1;

  int n64k_segments = (fsize-1)/0x10000 + 1;

  int first_addr    = Image->offset;
  int nb_written    = 0;

  TLOG(TLVL_DEBUG) << std::format("[{}:{}]: n64k_segments:{} first_addr:0x{:08x}\n",__func__,__LINE__,n64k_segments,first_addr);

  for (int ib=0; ib<n64k_segments; ++ib) {
    int segment_offset = segment_size*ib;
    int nb_to_write    = segment_size;
                                        // handle last, potentially shorter, block
    if (segment_offset+segment_size > fsize) {
      nb_to_write = fsize-segment_offset;
    }

    int spi_offset   = first_addr+segment_offset;
    const char* data = fileData.data()+segment_offset;
//-----------------------------------------------------------------------------
// writing one segment, 64K or less
//-----------------------------------------------------------------------------
    constexpr int maxAttempts = 5; // Initial attempt plus at most four segment rewrites.
    int attempt(1);
    while (attempt <= maxAttempts) {
//-----------------------------------------------------------------------------
// Every attempt must complete its erase before any data is written.
// Erase, write and readback failures share this segment's five-attempt budget.
//-----------------------------------------------------------------------------
      if (DebugMode & 0x1) {
        std::cout << std::format("{}:{}: attempt {} to write segment {:d}\n",__func__,__LINE__,attempt, ib);
      }

      // Only failures with another segment attempt available are warnings.
      const bool retryable = attempt < maxAttempts;
      rc = spi_clear_memory(Dtc_i,Link,spi_offset,0x10000,DebugMode,attempt > 1,retryable);
      if (rc != 0) {
        TLOG(retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("DTC:{} ROC:{} segment:{} address:0x{:08x} attempt:{}/{} erase failed rc:{}; no data written this attempt",
            Dtc_i->PcieAddr(),Link,ib,spi_offset,attempt,maxAttempts,rc);
      }
      else {
        rc = spi_write_segment(Dtc_i,Link,data,nb_to_write,spi_offset,DebugMode,retryable);
        if (rc != 0) {
          TLOG(retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("{}:{}  attempt:{} failed writing segment number {:4d} rc:{}\n",
                                          __func__,__LINE__,attempt,ib,rc);
          // Retry returned write errors from the segment start.
          // Exceptions still propagate; do not add a separate per-record resend.
        }
      }
      if (rc == 0) {
//-----------------------------------------------------------------------------
// segment has been written w/o detected errors, validate if requested
//-----------------------------------------------------------------------------
        // compare to the original
        if (DebugMode & 0x10000) {
          TLOG(TLVL_DEBUG) << std::format("{}:{}: validation: read segment:{} back\n",__func__,__LINE__,ib);

          std::vector<char> readback;
          rc = spi_read_segment(Dtc_i,Link,spi_offset,nb_to_write,readback,DebugMode);
          if (rc == 0) {
            for (int i=0; i<nb_to_write; ++i) {
              if (readback[i] != fileData[segment_offset+i]) {
//-----------------------------------------------------------------------------
// if an inconsistency has been detected, print diagnostics and retry within the segment attempt budget
//-----------------------------------------------------------------------------
                int ic1 = readback[i] & 0xff;
                int ic2 = fileData[segment_offset+i] &0xff;

                TLOG(retryable ? TLVL_WARNING : TLVL_ERROR) << std::format("[{}:{}] Readback mismatch in written segment starting from SPI offset:0x{:x}\n",
                                         __func__,__LINE__,spi_offset)
                          << std::format("i:{} readback[i]:0x{:x} fileData[segment_offset+i]:0x{:x}\n",
                                         i,ic1,ic2);
                // Show the mismatch itself, including short/odd final segments.
                // The old fixed-size dumps showed only the first 128 bytes.
                const int begin = std::max(0, i-16);
                const int end = std::min(nb_to_write, i+17);
                std::cout << std::format("Flash byte address:0x{:08x}; context starts at segment byte:{}\n",
                                         uint32_t(spi_offset)+uint32_t(i), begin);
                std::cout << "readback:";
                for (int j=begin; j<end; ++j)
                  std::cout << std::format(" {:02x}", uint8_t(readback[j]));
                std::cout << "\nexpected:";
                for (int j=begin; j<end; ++j)
                  std::cout << std::format(" {:02x}", uint8_t(fileData[segment_offset+j]));
                std::cout << '\n';
                rc = -2;
                break;
              }
            }
          }
        }
        if (DebugMode & 0x1) {
          std::cout << std::format("{:s}:{:d}: end validation, rc:{}\n",__func__,__LINE__,rc);
        }
      }
//-----------------------------------------------------------------------------
// if rc = 0, the readback and the validation succeeded, nothing more to do
//-----------------------------------------------------------------------------
      if (rc == 0) {
        if (attempt > 1)
          TLOG(TLVL_INFO) << std::format("DTC:{} ROC:{} segment:{} address:0x{:08x} completed on attempt:{}/{}; host readback:{}",
              Dtc_i->PcieAddr(),Link,ib,spi_offset,attempt,maxAttempts,
              (DebugMode & 0x10000) ? "passed" : "skipped");
        break;
      }
      if (attempt < maxAttempts)
        TLOG(TLVL_WARNING) << std::format("DTC:{} ROC:{} segment:{} address:0x{:08x} attempt:{}/{} failed rc:{}; retry {}/{} will erase the 64-KiB segment and rewrite {} image bytes from its start",
            Dtc_i->PcieAddr(),Link,ib,spi_offset,attempt,maxAttempts,rc,attempt+1,maxAttempts,nb_to_write);
      attempt++;
    }
//-----------------------------------------------------------------------------
// The segment attempt budget has been exhausted
//-----------------------------------------------------------------------------
    if (rc != 0) {
      TLOG(TLVL_ERROR) << std::format("DTC:{} ROC:{} segment:{} address:0x{:08x} all {} attempts failed rc:{}; upload incomplete",
          Dtc_i->PcieAddr(),Link,ib,spi_offset,maxAttempts,rc);
      return rc;
    }
    nb_written += nb_to_write;
  }

  std::cout << std::format("[{}:{}]: END: rc:{} total nb_writen:{}\n",__func__,__LINE__,rc,nb_written);
  return rc;
}


//-----------------------------------------------------------------------------
// upload images into SPI memory, but do not program the FPGA
// keep the programming step - program_iap_w_index - separate, as it needs validation
// Version defines one or two images to uploas
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_write_version(trkdaq::DtcInterface* Dtc_i, int Link, const std::string& Version, int DebugMode) {
  Dtc_i = programming_target(Dtc_i, Link);
  int rc(0);
                                        // find firmware version
  const FwVersion_t* fw = get_version(Version);

  if (fw == nullptr) {
    TLOG(TLVL_ERROR) << std::format("fw version:{} is not defined, BAIL OUT.\n",Version);
    return -1;
  }

  TLOG(TLVL_INFO) << std::format("-- START programming DTC{} link:{} with the ROC fw version:{}\n",Dtc_i->PcieAddr(),Link,Version);
//-----------------------------------------------------------------------------
// firmware to be uploaded found, proceed with the upload.
// 1. initialize the DTC
//-----------------------------------------------------------------------------
  // int  link_mask = (1 << 4*Link);
  //  bool skip_init(false);

  trkdaq::DtcInterface* dtc_i = Dtc_i;
  if (dtc_i == nullptr) {
    dtc_i = trkdaq::DtcInterface::Instance(-1);
  }

  if (fw->spi_file.load_flag > 0) check_image(fw->spi_file.fn, fw->spi_file.offset);
  if (fw->bin_file.load_flag > 0) check_image(fw->bin_file.fn, fw->bin_file.offset);
  gSystem->Setenv("DTCLIB_DTC",Form("%i",dtc_i->PcieAddr()));
//-----------------------------------------------------------------------------
// 2. spi directory has always to be mapped in full ,
//    as the directory doesn't need to be rewritten every time, make it a separate step
//    this is why the next line is commented out
//-----------------------------------------------------------------------------
//  spi_write_directory(dtc_i,Link);
                                        // upload the .spi image

  if (fw->spi_file.load_flag > 0) {
    rc = spi_write_image(dtc_i,Link,&fw->spi_file,DebugMode);
    if (rc != 0) return rc;
  }

                                        // upload the .bin image, if needed
  if (fw->bin_file.load_flag > 0) {
    rc = spi_write_image(dtc_i,Link,&fw->bin_file,DebugMode);
    if (rc != 0) return rc;
  }
                                        // activate the image as a separate step after validating
                                        // the memory, thus the following is commented out
  // spi_program_iap_w_index(dtc_i,Link,fw->spi_file.index);

  TLOG(TLVL_INFO) << std::format("-- END rc:{}\n",rc);
  return rc;
}
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_validate_version(trkdaq::DtcInterface* Dtc_i, int Link, const std::string& Version, const std::string& Type, int DebugMode, int EdgeBytes) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (Type != "" && Type != "spi" && Type != "bin") return -1;
  // find firmware version
  int rc(0);

  const FwVersion_t* fw = get_version(Version);

  if (fw == nullptr) {
    TLOG(TLVL_ERROR) << std::format("fw version:{} is not defined, BAIL OUT.\n",Version);
    return -1;
  }
  TLOG(TLVL_INFO) << std::format("-- START validating version:{} type:{}\n",Version,Type);
//-----------------------------------------------------------------------------
// firmware to be uploaded found, proceed with the upload.
// 1. initialize the DTC
//-----------------------------------------------------------------------------
  trkdaq::DtcInterface* dtc_i = Dtc_i;
  if (dtc_i == nullptr) {
    dtc_i = trkdaq::DtcInterface::Instance(-1);
  }

  gSystem->Setenv("DTCLIB_DTC",Form("%i",dtc_i->PcieAddr()));

                                        // validate the .spi image
  if ((Type != "bin") && fw->spi_file.load_flag > 0) {
    rc = spi_validate_image(dtc_i,Link,Version,"spi",DebugMode,EdgeBytes);

                                        // don't proceed in case of any failure
    if (rc != 0) return rc;
  }
                                        // validate the .bin image, if needed
  if ((Type != "spi") and (fw->bin_file.load_flag > 0)) {
    rc = spi_validate_image(dtc_i,Link,Version,"bin",DebugMode,EdgeBytes);
    if (rc != 0) return rc;
  }

  TLOG(TLVL_INFO) << std::format("-- END rc:{}\n",rc);
  return rc;
}

//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_print_digi_id(const std::vector<uint16_t>& Dat) {
  int nw = Dat.size();
  if (nw != 22) {
    TLOG(TLVL_ERROR) << std::format("nw:{} not 22. BAIL OUT",nw);
    return -1;
  }

  uint32_t fpga_id = ((uint32_t) Dat[3]) | (((uint32_t) Dat[4]) << 16);

  std::ostringstream oss;
  for (int i=21; i>=6; --i) {
    oss << std::format("{:02x}",(uint8_t) (Dat[i] & 0xff));
  }

  TLOG(TLVL_INFO) << std::format("cal/hv:{} op:{} err_code:0x{:04x}",Dat[0],Dat[1],Dat[2]);
  TLOG(TLVL_INFO) << std::format("FPGA id:0x{:08x} revision:0x{:04x} serial number:0x{}",fpga_id,Dat[5],oss.str());

  return 0;
}

//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_print_digi_info(const std::vector<uint16_t>& Dat, std::ostream* Output) {
  int nw = Dat.size();
  if (nw != 153) {
    TLOG(TLVL_ERROR) << std::format("nw:{} not 153. BAIL OUT",nw);
    return -1;
  }
  const auto fields = decodeDigiInfo(Dat);
  if (Output) {
    printDigiFields(fields, *Output);
    return 0;
  }
  TLOG(TLVL_INFO) << std::format("cal/hv:{} op:{} err_code:0x{:04x}",Dat[0],Dat[1],Dat[2]);
  for (size_t i = 0; i < fields.size(); ++i) {
    TLOG(TLVL_INFO) << digiFieldNames[i] << ": " << fields[i];
  }

  return 0;
}

//-----------------------------------------------------------------------------
// CalHV: 0:CAL, 1:HV
// DebugMode: bit 2: print hex
//            bit 4: print formatted
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_read_digi_id(trkdaq::DtcInterface* Dtc_i, int Link, uint16_t CalHV, int DebugMode) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (CalHV > 1) return -1;
  auto roc = DTCLib::DTC_Link_ID(Link);
  std::vector<uint16_t> input{CalHV, READ_DIGI_ID};
  RocReplyAccess access{*Dtc_i->fDtc, roc, REG_DIGI};
  const auto res = roc_programmer::exchangeReply(access, input, 22,
      std::format("DTC {} link {} DIGI ID", Dtc_i->PcieAddr(), Link), 1000);
  if (res.size() != 22 || res[0] != CalHV || res[1] != READ_DIGI_ID || res[2] != 0) return -4;
  if (DebugMode & 0x2) Dtc_i->PrintBuffer(res.data(), res.size());
  if (DebugMode & 0x4) spi_print_digi_id(res);
  return 22;
}

//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_read_digi_info(trkdaq::DtcInterface* Dtc_i, int Link, uint16_t CalHV, int DelayUs, int DebugMode, std::ostream* Output, DigiInfoFields* Fields) {
  Dtc_i = programming_target(Dtc_i, Link);
  if (CalHV > 1) return -1;
  auto roc = DTCLib::DTC_Link_ID(Link);
  std::vector<uint16_t> input{CalHV, READ_DIGI_INFO};
  RocReplyAccess access{*Dtc_i->fDtc, roc, REG_DIGI};
  const auto res = roc_programmer::exchangeReply(access, input, 153,
      std::format("DTC {} link {} DIGI info", Dtc_i->PcieAddr(), Link), 1000);
  if (res.size() != 153 || res[0] != CalHV || res[1] != READ_DIGI_INFO || res[2] != 0) return -4;
  if (Fields) *Fields = decodeDigiInfo(res);
  if (DebugMode & 0x2) Dtc_i->PrintBuffer(res.data(), res.size());
  if ((DebugMode & 0x4) || Output) {
    if (spi_print_digi_info(res, Output) != 0) return -5;
  }
  return 153;
}

//-----------------------------------------------------------------------------
// Cal:0  HV:1
// Explicit CAL/HV selector and absolute .dat path supplied by the catalog.
//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::spi_program_digis(trkdaq::DtcInterface* Dtc_i, int Link,
    uint16_t calHV, const std::string& Filename, int DebugMode) {
  if (calHV > 1) throw std::runtime_error("DIGI target must be CAL=0 or HV=1");
  const std::filesystem::path path(Filename);
  if (!path.is_absolute() || path.extension() != ".dat")
    throw std::runtime_error("DIGI image must be an absolute .dat path");
  // Side comes from the catalog; filenames do not route hardware commands.
  check_image(path.string(),0);
  std::ifstream file(path,std::ios::binary | std::ios::ate);
  const auto size=file.tellg();
  if (size <= 0 || size > std::numeric_limits<int>::max()) return -1;
  std::vector<char> fileData(static_cast<size_t>(size));
  file.seekg(0);
  if (!file.read(fileData.data(),fileData.size())) return -1;
  Dtc_i = programming_target(Dtc_i, Link);
  const auto roc=DTCLib::DTC_Link_ID(Link);
  std::vector<uint16_t> input{calHV,PROGRAM_DIGI};
  TLOG(TLVL_INFO) << std::format("DTC:{} ROC:{} programming DIGI target:{} file:{} bytes:{}",
                                 Dtc_i->PcieAddr(),Link,calHV,path.string(),fileData.size());
  Dtc_i->fDtc->WriteROCBlock(roc,REG_DIGI,input,false,false,1000);
  // More than one request per file byte indicates a stalled/repeating transfer.
  for (size_t pass=0;pass<=fileData.size();++pass) {
    uint16_t status=0;
    if (wait_register(Dtc_i,Link,128,0xffff,0x8000,1000,5000,10000,status) != 0) return -2;
    if (wait_register(Dtc_i,Link,129,0x1000,0,1000,5000,10000,status) != 0) return -3;
    if (wait_register(Dtc_i,Link,129,0xffff,8,1000,5000,10000,status) != 0) return -4;
    std::vector<uint16_t> res;
    Dtc_i->fDtc->ReadROCBlock(res,roc,REG_DIGI,4,false,1000);
    if (res.size() != 4) return -5;
    RocReplyAccess access{*Dtc_i->fDtc, roc, REG_DIGI};
    roc_programmer::ReplyState replyState;
    roc_programmer::requireReplyDrained(access, replyState);
    const uint32_t offset=uint32_t(res[0]) | (uint32_t(res[1])<<16);
    const uint32_t count=uint32_t(res[2]) | (uint32_t(res[3])<<16);
    if (offset == 0 && count == 0) return 0;
    if (count == 0 || offset > fileData.size() || count > fileData.size()-offset) return -5;
    input.assign((size_t(count)+1)/2,0);
    for (size_t i=0;i<count;++i)
      input[i/2] |= uint16_t(static_cast<unsigned char>(fileData[size_t(offset)+i])) << (8*(i%2));
    TLOG(TLVL_DEBUG+1) << std::format("DTC:{} ROC:{} pass:{} offset:0x{:08x} bytes:{}",
                                     Dtc_i->PcieAddr(),Link,pass,offset,count);
    if (DebugMode & 0x8) Dtc_i->PrintBuffer(input.data(),input.size());
    Dtc_i->fDtc->WriteROCBlock(roc,REG_DIGI,input,false,false,1000);
  }
  TLOG(TLVL_ERROR) << "DIGI transfer exceeded request budget without completion";
  return -6;
}

//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::test_spi_write_record(trkdaq::DtcInterface* Dtc_i, int Link, int FirstAddr, int NWords, int DelayUs) {
  Dtc_i = programming_target(Dtc_i, Link);
  int rc(0);

  trkdaq::DtcInterface* dtc_i = Dtc_i;
  if (dtc_i == nullptr) {
    dtc_i = trkdaq::DtcInterface::Instance(-1);
    if (dtc_i == nullptr) {
      TLOG(TLVL_ERROR) << std::format("dtc_i not defined, EXIT\n");
      return -1;
    }
  }

  std::vector<uint16_t> dat;
  for (int i=0; i<NWords; i++) dat.push_back(i+3);

  // memory is organized in 4K (0x1000) sectors,
  // according to ChatGPT, a sector corresponding to the record being written needs to be erased
  // assume that the 'FirstAddr' starts on a 4K boundary and for testing purposes clear just one sector

  // spi_clear_memory(Dtc_i, Link, FirstAddr,0x1000);
  // rc = spi_clear_memory(Dtc_i, Link, FirstAddr,0x10000);

  if (rc != 0) {
                                        // the diagnostics printed in the function where the error was first detected
    return -1;
  }

  if (DelayUs != 0) {
    std::this_thread::sleep_for(std::chrono::microseconds(DelayUs));
  }

  rc = spi_write_record(Dtc_i, Link, FirstAddr, NWords, dat.data());

  TLOG(TLVL_INFO) << std::format("after spi_write_record rc:{}\n",rc);

  dat.clear();

  if (DelayUs != 0) {
    std::this_thread::sleep_for(std::chrono::microseconds(DelayUs));
  }

  // dat.reserve(NWords);
  // spi_read_record(Dtc_i,Link,FirstAddr,NWords,dat.data(),0x3);

  return 0;
}


//-----------------------------------------------------------------------------
int StandaloneProgrammingBackend::test_spi_read_record(trkdaq::DtcInterface* Dtc_i, int Link, int FirstAddr, int NWords) {
  Dtc_i = programming_target(Dtc_i, Link);

  trkdaq::DtcInterface* dtc_i = Dtc_i;
  if (dtc_i == nullptr) {
    dtc_i = trkdaq::DtcInterface::Instance(-1);
    if (dtc_i == nullptr) {
      TLOG(TLVL_ERROR) << std::format("dtc_i not defined, EXIT\n");
    }
  }

  std::vector<uint16_t> dat(NWords);

  spi_read_record(dtc_i,Link,FirstAddr,NWords,dat.data(),0x3);

  return 0;
}

//-----------------------------------------------------------------------------
void StandaloneProgrammingBackend::test_read_file(const char* Fn) {
//-----------------------------------------------------------------------------
// read the input file in memory  -- 10 MBytes is nothing
//-----------------------------------------------------------------------------
  std::ifstream file(Fn, std::ios::binary);

  file.seekg(0, std::ios::end);
  const auto fileSize = file.tellg();
  if (fileSize <= 0 || fileSize > std::numeric_limits<int>::max()) throw std::runtime_error("Invalid or incomplete image file");
  int fsize = static_cast<int>(fileSize);

  std::cout << "fsize:" << fsize << std::endl;
  file.seekg(0, std::ios::beg);

  std::vector<char> fileData(fsize);
  file.read(fileData.data(), fsize);
  if (!file) throw std::runtime_error("Invalid or incomplete image file");
  file.close();
}
