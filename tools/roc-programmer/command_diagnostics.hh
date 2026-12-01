#pragma once
#include <cstdint>
#include <cstddef>
#include <iomanip>
#include <sstream>
#include <string>
#include <vector>

namespace roc_programmer {
// Layout from ROC/main.c. Decode-in-progress (0x1000) is not terminal:
// the controller updates that state while it consumes the command FIFO.
inline bool commandDecodeFailed(uint16_t status) {
  return (status & 0x6000) && (status & 0x003f);
}
inline bool commandFailed(uint16_t status) {
  return commandDecodeFailed(status) || ((status & 0x8000) && (status & 0x7fff));
}
inline std::string describeCommandStatus(uint16_t status) {
  std::ostringstream out;
  out << "phase=";
  switch (status & 0xf000) {
    case 0x0000: out << "idle/unspecified"; break;
    case 0x1000: out << "decoding"; break;
    case 0x2000: out << "decoded"; break;
    case 0x4000: out << "executing"; break;
    case 0x8000: out << "completed"; break;
    default: out << "unknown"; break;
  }
  const char* names[] = {"bad_header", "zero_length", "length_at_least_1024",
                         "bad_command_tag", "bad_trailer", "payload_overflow"};
  out << " decode_flags=";
  bool any = false;
  for (unsigned bit = 0; bit < 6; ++bit) {
    if (!(status & (1u << bit))) continue;
    if (any) out << '|';
    out << names[bit]; any = true;
  }
  if (!any) out << "none";
  if (status & 0x0fc0) out << " unmapped_bits=0x" << std::hex << (status & 0x0fc0);
  return out.str();
}

// Expected FPGA-generated frame, not a readback of the received FIFO.
// The supplied words are the exact host payload passed to WriteROCBlock.
inline std::string describeWriteFrame(uint16_t address, const std::vector<uint16_t>& words) {
  std::ostringstream out;
  out << "expected_payload_words=" << words.size()
      << " expected_ROC_frame(header,length,tag,trailer)=[0xaabb,0x"
      << std::hex << std::setfill('0') << std::setw(4) << words.size()
      << ",0x" << std::setw(4) << (0xc000 | (address & 0x0fff)) << ",0xffee]"
      << " DTC_write_address=0x" << std::setw(4) << address;
  out << " host_payload_first8=[";
  for (std::size_t i = 0; i < words.size() && i < 8; ++i) {
    if (i) out << ',';
    out << "0x" << std::setw(4) << words[i];
  }
  out << "] host_payload_last8=[";
  const std::size_t start = words.size() > 8 ? words.size() - 8 : 0;
  for (std::size_t i = start; i < words.size(); ++i) {
    if (i != start) out << ',';
    out << "0x" << std::setw(4) << words[i];
  }
  out << "] (expected framing/host data, not received-word capture)";
  return out.str();
}

inline std::string describePayloadCount(uint16_t observed, std::size_t expected) {
  std::ostringstream out;
  out << "decoded_payload_words=" << observed << " expected=" << expected
      << (observed == expected ? " count_matches" : " COUNT_MISMATCH");
  if (observed == 1020) out << " matches_invalid_length_clamp(1024-4)";
  out << " (may be stale; not proof of acceptance)";
  return out.str();
}
} // namespace roc_programmer
