#ifndef ROC_PROGRAMMER_DIGI_REPORT_HH
#define ROC_PROGRAMMER_DIGI_REPORT_HH

#include <array>
#include <cstdint>
#include <iomanip>
#include <ostream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

using DigiInfoFields = std::array<std::string, 7>;
inline const DigiInfoFields digiFieldNames{
    "silicon signature", "design_name", "design_ver", "back_level",
    "checksum", "security lock", "serial number"};

// Preserve the byte order and full values used by the existing DIGI report.
inline DigiInfoFields decodeDigiInfo(const std::vector<uint16_t>& data) {
  if (data.size() != 153) throw std::runtime_error("DIGI info requires 153 words");
  const auto hexBytes = [&](int first, int last) {
    std::ostringstream out;
    out << "0x" << std::hex << std::setfill('0');
    for (int i = last; i >= first; --i) out << std::setw(2) << (data[i] & 0xffu);
    return out.str();
  };
  std::ostringstream checksum;
  checksum << "0x" << std::hex << std::setfill('0') << std::setw(8)
           << (uint32_t(data[37]) | (uint32_t(data[38]) << 16));
  return {hexBytes(3, 6), hexBytes(7, 36), std::to_string(data[39]),
          std::to_string(data[40]), checksum.str(), hexBytes(121, 136), hexBytes(137, 152)};
}

inline void printDigiFields(const DigiInfoFields& fields, std::ostream& out) {
  for (size_t i = 0; i < fields.size(); ++i) out << digiFieldNames[i] << ": " << fields[i] << '\n';
}

inline void printDigiTableHeader(std::ostream& out) {
  out << std::left << std::setw(6) << "PCIe" << std::setw(6) << "Link" << std::setw(6) << "Side";
  for (const char* name : {"Signature", "DesignName", "DesignVer", "BackLevel", "Checksum", "Security", "Serial"})
    out << std::setw(12) << name;
  out << "Status\n";
}

inline void printDigiTableRow(int pcie, int link, int side, const DigiInfoFields& fields,
                              bool success, std::ostream& out) {
  out << std::left << std::setw(6) << pcie << std::setw(6) << link
      << std::setw(6) << (side == 0 ? "cal" : "hv");
  for (auto value : fields) {
    // The table omits the hexadecimal prefix so eight value digits fit.
    if (value.starts_with("0x")) value.erase(0, 2);
    out << std::setw(12) << (success ? value.substr(0, 8) : "-");
  }
  out << (success ? "OK" : "ERROR") << '\n';
}

#endif
