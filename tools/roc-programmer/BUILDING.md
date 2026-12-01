# Build prerequisites

Use the compiler/toolchain matching otsdaq-mu2e-tracker::Ui, the Tracker/DTC
libraries, ROOT and nlohmann_json. Sources/dependency revisions are described in
dependencies/sources.json. The optional scripts/fetch-dependencies.py helper
fetches only when explicitly requested. Provide the installed package locations
through the normal CMake environment, then configure/build in a fresh build/.

Keep build/roc-programmer and build/roc-programmer-core together. Do not reuse
binaries across incompatible operating systems or DAQ library builds. Rebuilding
source is separate from deploying or operating hardware. See the shared ROC
programmer skill and its references for exact operational commands and safeguards.
