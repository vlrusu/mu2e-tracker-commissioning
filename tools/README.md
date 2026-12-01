# Tracker operator tools

- `roc-programmer/`: production C++/Python sources, dependency fetch metadata,
  catalog examples and build/usage notes. Shared workflow guidance lives in
  `skills/mu2e-roc-programmer/` at the workspace root.
- `rate-viewer/`: laptop viewer of existing OTS rate logs, with adjacent reader,
  mapping and HTML assets. It does not operate hardware or configuration.
- `ots_run_times.py`: run-info lookup helper; protected database setup stays at
  the authorized remote site, not in this source package.

ROC programmer builds need the configured Tracker/DTC/ROOT/nlohmann_json C++
environment. Bootstrap does not build, deploy or run these tools. Follow the
shared programmer skill's target, DAQ-state and authorization requirements for
hardware operations. No firmware images, deployed binaries or credentials are
bundled here.
