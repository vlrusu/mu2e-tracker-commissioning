#ifndef ROC_PROGRAMMER_FIRMWARE_REPORT_HH
#define ROC_PROGRAMMER_FIRMWARE_REPORT_HH

#include <array>
#include <iomanip>
#include <ostream>
#include <string>

using FirmwareFields = std::array<std::string, 6>;
inline const FirmwareFields firmwareFieldNames{
    "DeviceSerial", "DesignVer", "DesignInfo", "BackLevelVer", "git_commit", "UserCode"};

inline std::string shortFirmwareValue(std::string value) {
  if (value.size() >= 2 && value.front() == '\'' && value.back() == '\'')
    value = value.substr(1, value.size() - 2);
  return value.substr(0, 8);
}

inline void printFirmwareFields(const FirmwareFields& fields, std::ostream& out) {
  for (size_t i = 0; i < fields.size(); ++i)
    out << firmwareFieldNames[i] << ": " << fields[i] << '\n';
}

inline void printFirmwareTableHeader(std::ostream& out) {
  out << std::left << std::setw(6) << "PCIe" << std::setw(6) << "Link";
  for (const auto& name : firmwareFieldNames) out << std::setw(int(name.size()) + 2) << name;
  out << "Status\n";
}

inline void printFirmwareTableRow(int pcie, int link, const FirmwareFields& fields,
                                  bool success, std::ostream& out) {
  out << std::left << std::setw(6) << pcie << std::setw(6) << link;
  for (size_t i = 0; i < fields.size(); ++i)
    out << std::setw(int(firmwareFieldNames[i].size()) + 2)
        << (success ? shortFirmwareValue(fields[i]) : "-");
  out << (success ? "OK" : "ERROR") << '\n';
}

#endif
