#ifndef ROC_PROGRAMMER_LINK_STATUS_HH
#define ROC_PROGRAMMER_LINK_STATUS_HH

#include <array>
#include <ostream>
#include <sstream>

// LinkEnabled uses the hardware mask captured by the SkipInit connection.
// LinkLocked reads the DTC lock register. Neither sends a command to a ROC.
template <typename Dtc>
void printLinkStatus(Dtc& dtc, std::ostream& output) {
  std::array<bool, 6> enabled{}, locked{};
  for (int link = 0; link < 6; ++link) {
    enabled[link] = dtc.LinkEnabled(link) != 0;
    locked[link] = dtc.LinkLocked(link) != 0;
  }
  // Complete all reads first; exceptions must not produce a partial success table.
  std::ostringstream table;
  table << "Link  Enabled  Locked\n";
  for (int link = 0; link < 6; ++link)
    table << link << "     " << (enabled[link] ? "yes" : "no ")
          << "      " << (locked[link] ? "yes" : "no") << '\n';
  output << table.str();
}

#endif
