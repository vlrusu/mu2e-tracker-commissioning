#pragma once

#include <algorithm>
#include <cstdint>
#include <limits>
#include <vector>

namespace roc_programmer {

// ROC list_flash_dir_fiber fills only complete 128-byte blocks. Keep each
// request below the existing 127-word transport limit by requesting 64 words.
// A short tail still reads one full block; only requested words reach output.
// readBlock(address, words) issues exactly one 128-byte request and returns rc.
template <class ReadBlock>
int readSpiWords(uint32_t address, int count, uint16_t* output,
                 ReadBlock&& readBlock) {
  constexpr int blockWords = 64;
  if (count <= 0) return -1;
  const uint64_t paddedBytes = ((uint64_t(count) + blockWords - 1) / blockWords) * 128;
  // Preserve the backend's signed-address range, including the padded tail.
  if (uint64_t(address) + paddedBytes > uint64_t(std::numeric_limits<int>::max()))
    return -1;
  for (int offset = 0; offset < count; offset += blockWords) {
    std::vector<uint16_t> words;
    const int rc = readBlock(address + 2 * uint32_t(offset), words);
    if (rc != 0) return rc;
    if (words.size() != blockWords) return -4;
    if (output)
      std::copy_n(words.begin(), std::min(blockWords, count - offset), output + offset);
  }
  return 0;
}

} // namespace roc_programmer
