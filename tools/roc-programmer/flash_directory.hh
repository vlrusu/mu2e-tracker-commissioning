#ifndef ROC_PROGRAMMER_FLASH_DIRECTORY_HH
#define ROC_PROGRAMMER_FLASH_DIRECTORY_HH

#include <array>
#include <cstdint>
#include <iomanip>
#include <ostream>
#include <sstream>

// ROC/iaputils.c list_flash_dir_fiber reads length/128 complete blocks only.
// Request 128 bytes even though the 16 directory addresses occupy 64 bytes.
// Reading fewer bytes can return stale firmware-buffer contents.
template <typename Backend, typename Dtc>
int readFlashDirectory(Backend& backend, Dtc* dtc, int link, std::ostream& output) {
  std::array<uint16_t, 64> words{};
  const int rc = backend.spi_read_record(dtc, link, 0, words.size(), words.data(), 0);
  if (rc != 0) return rc; // Never print a partial/failed reply as a directory.

  std::ostringstream table;
  table << "ROC flash directory at 0x00000000 (16 slots; addresses only)\n"
        << "Index  Flash address  State\n";
  for (size_t index = 0; index < 16; ++index) {
    const uint32_t address = uint32_t(words[2*index]) | (uint32_t(words[2*index+1]) << 16);
    table << std::dec << std::setfill(' ') << std::setw(5) << index
          << "  0x" << std::hex << std::setfill('0') << std::setw(8) << address
          << (address == 0xffffffffu ? "  erased" : "  stored address") << '\n';
  }
  table << "Names, versions and image validity are not encoded in this directory.\n";
  output << table.str();
  return 0;
}

#endif
