#pragma once
#include <cerrno>
#include <csignal>
#include <cstring>
#include <fcntl.h>
#include <stdexcept>
#include <string>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

namespace roc_programmer {
inline volatile std::sig_atomic_t stopRequested = 0;
inline void requestStop(int) { stopRequested = 1; }
inline void installStopHandlers() {
  struct sigaction action{};
  action.sa_handler = requestStop;
  sigemptyset(&action.sa_mask);
  action.sa_flags = SA_RESTART;
  if (sigaction(SIGINT, &action, nullptr) || sigaction(SIGTERM, &action, nullptr))
    throw std::runtime_error("Cannot install graceful-stop signal handlers");
}
inline void checkStop() {
  if (stopRequested)
    throw std::runtime_error("Stop requested; no further ROC command sent. Completed changes remain applied.");
}

// Acquire BEFORE constructing a DTC: library initialization touches DMA/locks.
// This coordinates updated programmer processes for the same Unix user only.
class ProgrammerCardLock {
  int fd_ = -1;
public:
  explicit ProgrammerCardLock(int card) {
    const auto path = "/tmp/roc-programmer-" + std::to_string(geteuid()) + "-dtc" + std::to_string(card) + ".lock";
    fd_ = open(path.c_str(), O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
    if (fd_ < 0) throw std::runtime_error("Cannot open programmer lock: " + path);
    struct stat info{};
    if (fstat(fd_, &info) || !S_ISREG(info.st_mode) || info.st_uid != geteuid()) {
      close(fd_); fd_ = -1;
      throw std::runtime_error("Invalid programmer lock file: " + path);
    }
    if (flock(fd_, LOCK_EX | LOCK_NB)) {
      const int error = errno;
      close(fd_); fd_ = -1;
      throw std::runtime_error("DTC " + std::to_string(card) + " programmer lock unavailable: " +
                               std::strerror(error) + ". Another programmer may be active; do not overlap commands.");
    }
  }
  ProgrammerCardLock(const ProgrammerCardLock&) = delete;
  ProgrammerCardLock& operator=(const ProgrammerCardLock&) = delete;
  ~ProgrammerCardLock() { if (fd_ >= 0) close(fd_); } // Retain inode for future locks.
};
} // namespace roc_programmer
