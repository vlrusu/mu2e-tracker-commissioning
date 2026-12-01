# Reusable tracker analysis source

run_occupancy.py, run_deltaT.py, check_hv_trips.py and lookup_panel.py locate their
inputs relative to this source directory. Occupancy/deltaT assets and dated CSV
maps are bundled; run data and generated plots are not. Shared commissioning
instructions/references live in ../skills/mu2e-tracker-commissioning/.

Use the root .venv for Python scientific analysis. ROOT/PyROOT, art/Offline and
C++ compilation for occupancy/timing remain separate prerequisites. setup.py
checks that optional environment and --build compiles sh_occupancy on request.
Remote hosts and experiment paths are site settings, not old local checkouts.
Never infer a live mapping or configuration from these cached inputs.
