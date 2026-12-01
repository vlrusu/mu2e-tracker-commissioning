#pragma once
#include <cstdint>
#include <limits>
#include <stdexcept>
#include <vector>

namespace roc_programmer {
struct VerificationRange {
  int offset;
  int bytes;
};

// Offsets are relative to the image file, not the flash directory or card.
// EdgeBytes=0 means full verify. Merge touching/overlapping edge ranges so each
// file byte is compared once. The signed size bound matches the flash backend.
inline std::vector<VerificationRange> verificationRanges(uint64_t size, int edgeBytes) {
  if (size == 0 || size > uint64_t(std::numeric_limits<int>::max()) || edgeBytes < 0)
    throw std::runtime_error("Invalid verification file size or edge length");
  const int bytes = static_cast<int>(size);
  if (edgeBytes == 0 || uint64_t(edgeBytes) >= (size + 1) / 2)
    return {{0, bytes}};
  return {{0, edgeBytes}, {bytes - edgeBytes, edgeBytes}};
}

inline uint64_t comparedBytes(const std::vector<VerificationRange>& ranges) {
  uint64_t result = 0;
  for (const auto& range : ranges) result += range.bytes;
  return result;
}
} // namespace roc_programmer
