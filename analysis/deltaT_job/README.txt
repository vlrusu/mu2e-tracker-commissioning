PLANE-TO-PLANE DELTA-T DRIVER

Keep run_deltaT.py beside the deltaT_job directory. Requirements on your machine:
Python 3.11+, ROOT in PATH, ssh/scp, and working SSH access to mu2e-dl-01.

Run from the analysis directory:
  python3 run_deltaT.py 124903

Replace 124903 with the desired run number. The default input directory on dl-01
is /data/mu2e/DAQ/debug. A job snapshots the eligible files present at launch;
later files are not added. It excludes open files and files younger than 30 s,
checks size/mtime stability, and rechecks the selected inputs after processing.

Quick end-to-end test:
  python3 run_deltaT.py 124903 --max-files 1 --max-events 100

Defaults:
  Two remote reconstruction workers (one when --max-events is supplied).
  /home/mu2etrk/daquser_002/setup_daq.sh v001
  daqana/fcl/make_n004.fcl, with SH FitType 1 and all SH retained in the ntuple.
  Cluster hit selection: SH energy strictly greater than 0.0005 MeV.
  Non-overlapping 1000 ns windows anchored at the earliest remaining hit.
  At least 4 hits per cluster.
  Plane time = arithmetic mean of CAL-end SH times in that cluster.
  Delta-T = time of first plane minus time of second plane.
  Plane path 0,1,...,13,16,17,...,35 (planes 14 and 15 skipped).
  200 bins over [-1000,1000] ns; Gaussian fit within 25 ns of the peak bin.
  Fewer than 20 entries: plot without a Gaussian fit.

Optional settings:
  --jobs 2
  --edep 0.0005
  --window 1000
  --min-hits 4
  --input-dir /data/mu2e/DAQ/debug
  --output-dir /path/to/a/new/output/directory
  --max-files N       First N eligible files in filename order.
  --max-events N      Total event limit; automatically uses one worker.
  --help

Output defaults to run<RUN>/deltaT_<timestamp>/ beside the driver:
  run<RUN>_ntuple.root                 Full SH ntuple, made remotely and copied.
  run<RUN>_time_clusters.root          Cluster tree, made remotely and copied.
  plane_to_plane_deltaT_fits_labeled.png
  plane_to_plane_deltaT_fits_labeled.csv
  job.json, source_inventory.json, sources.txt, logs, FHiCL, calibration inputs,
  the plotting macro, and the generated offline_plane_trk_dtc.h/.csv mapping.

Channel timing calibrations are included by the reconstruction. The driver
copies the calibration text tables into the isolated job and explicitly uses
those copies. It does not apply a new plane/DTC timing correction, change
hardware, or scale counts by prescale. The energy cut is applied to clustering;
the full SH ntuple retains hits below that cut too.

Labels use the run-valid Offline TrkPanelMap on dl-01, joined by MNID to the
included panel_hardware.csv (tracker OTS ROCInterfaceTable v197, retrieved
2026-09-29). All six panels must agree on a single trk/DTC for every plane.
Update panel_hardware.csv if the hardware assignments change. Unknown MNIDs
or inconsistent assignments fail the job instead of guessing labels.

Remote processing is detached, so losing the terminal does not kill the job.
The driver prints a resume command, for example:
  python3 run_deltaT.py 124903 --resume run124903/deltaT_20260929_210000
Resume uses the saved job settings, waits for that same job, downloads its
outputs and remakes the plot. It does not launch a second reconstruction.
An interrupted file download is restarted; successfully copied files are
currently downloaded again on resume. Failed remote jobs retain their logs;
after correcting the cause, launch a new job in a new output directory.

Remote intermediates remain in the printed /scratch/mu2e/vrusu/deltaT_<RUN>.<unique> directory.
They are not deleted automatically. Full ntuples can be large.

Validation: the full remote reconstruction -> clustering -> download -> local
plotting workflow passed on 100 events from one run-124903 raw file, producing
91 clusters. This validates the workflow, not the statistical quality of a
100-event timing fit.
