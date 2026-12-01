# Running analysis jobs

## NoiseRun log location

User-confirmed 2026-10-30: tracker noise measurements are in
`/home/mu2eshift/ots_trk/Data_tracker/Logs/otsdaq_quiet_run-mu2e-trk-XX-data.fnal.gov-*.txt`,
on the corresponding `mu2e-trk-XX-data.fnal.gov` frontend (XX = 01..18),
accessed as `mu2eshift`. These are per-channel rate tables in OTS logs;
start here for latest noise-run retrieval, rather than the raw ARTDAQ directory
on dl-01. The same path on dl-01 does not expose the frontend-local log files.

Inspect current files on all requested hosts. Empty startup/rotation files do
not establish the latest measurement; select by actual logged rate timestamps
and include rollover segments needed for the requested acquisition interval.
Preserve original filenames, host/path, size/mtime and checksums with local
copies. For growing files, record a bounded snapshot and its cutoff rather than
claiming a completed run. A missing host/panel is unknown, not a zero rate.

## Environment

Local workspace: `/Users/vrusu/Desktop/mu2e/analysis`.
SSH alias `mu2e-dl-01` connected as `mu2eshift` in the verified workflow; do not
silently substitute the login name `mu2etrk`. DAQ installation:

```bash
cd /home/mu2etrk/daquser_002
source setup_daq.sh v001
```

The explicit `v001` matters. Remote `rg` was unavailable; use grep/find there
when necessary. Local ROOT is available via PATH (`/opt/homebrew/bin/root`
on this Mac). Python scientific modules are not guaranteed installed; ROOT
already covers these analyses. SSH needs the environment's network permissions;
use the supported escalation mechanism when required, without treating that
as authority for unrelated hardware changes.

## Complete deltaT workflow

```bash
cd /Users/vrusu/Desktop/mu2e/analysis
python3 run_deltaT.py RUN
```

Read `deltaT_job/README.txt` for options. Requires Python 3.9+, ROOT, ssh/scp,
and adjacent `deltaT_job/` macros and `panel_hardware.csv`. Portable bundle:
`run_deltaT_bundle.zip`; rebuild it if its source files change.

The driver snapshots eligible raw files, launches two detached remote workers,
reconstructs ntuples, builds custom SH clusters, merges both types, copies the
full ntuple plus cluster tree/calibrations/logs, and plots locally. Unique
remote output is `/tmp/deltaT_RUN.<suffix>`, local output `runRUN/deltaT_<timestamp>/`.
It copies calibration tables into the job and explicitly uses those copies.

```bash
# Small workflow validation, not a statistically useful timing measurement:
python3 run_deltaT.py RUN --max-files 1 --max-events 100
# Resume the same job rather than launch another reconstruction:
python3 run_deltaT.py RUN --resume runRUN/deltaT_TIMESTAMP
```

`--max-events` forces one worker and limits total events. Other options include
`--jobs`, `--edep`, `--window`, `--min-hits`, `--input-dir`, `--output-dir`.
Do not overwrite older result directories. Resume recopies completed artifacts;
partial file downloads restart. Failed jobs retain their logs and require a
new launch after fixing the cause. Remote intermediates are retained, not
cleaned automatically. Creating a script does not require rerunning a full
production dataset; the driver was tested end-to-end on 100 events (91 clusters)
and its resume path.

## Validation and pitfalls

- Preserve `job.json`, `sources.txt`, source size/mtime inventory, FHiCL,
  calibration inputs, log files and ROOT outputs.
- Select positive-size files stable across two observations and older than the
  settle interval; exclude files reported open by lsof. Recheck size/mtime after
  processing. A running run can produce additional files after the snapshot.
- `lsof -w` avoids unrelated inaccessible container-mount warnings on dl-01.
- Check reconstruction exits, expected input-file close records (except an
  intentional event cap), cluster event/hit counts, skipped entries and ROOT
  errors. ROOT sometimes returns success despite a macro error; verify outputs.
- Load `libdaqana_obj.so` before remote ROOT clustering. The old autoload name
  `libdaqana_obj_dict.so` failed; explicitly loading the actual library resolved
  this and reproduced the counts. Do not dismiss all ROOT errors as harmless.
- The current clustering macro uses fixed arrays for up to 100000 SH. If extending
  it to much higher occupancy, validate branch storage before reading; a check
  after GetEntry cannot itself prevent an array overrun.
- For label generation, select the run-valid panel table and ensure all six
  MNIDs map to one DTC. Do not carry a header blindly between changing mappings.

No need to reconstruct again just to relabel/replot an existing cluster tree.
