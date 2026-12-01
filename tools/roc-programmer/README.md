# Standalone ROC programmer source

Production sources and dependency metadata are bundled here. Use the shared
mu2e-roc-programmer skill under the workspace root for command semantics,
preview/execute requirements, targets, directory/catalog handling and guards.

Build only when requested, using the configured Tracker/DTC/ROOT C++ environment:
`cmake -S . -B build` followed by `cmake --build build`. The build produces the
core and its launcher together. scripts/fetch-dependencies.py describes optional
pinned source dependencies; fetching them does not deploy services or hardware.
Firmware payloads and site toolchains are not bundled. No build or hardware
operation is performed by commissioning bootstrap.
