# SH occupancy and rates

## Existing commands

From the analysis workspace:

```bash
./sh_occupancy INPUT.root 0.0005 event_rate=10 prescale=100
root -l -b -q 'plot_sh_rates_over_time.C+("INPUT.root","OUTPUT_DIR",10,100,10)'
```

The last macro argument is the time-bin width in seconds. The example rate is
10 kHz and prescale 100, the user's corrected value (not the earlier 500).
Confirm those assumptions for other acquisition settings.

`sh_occupancy.cpp` defines `OCCUPANCY_USE_SH` and includes `ch_occupancy.cpp`.
Build with:

```bash
c++ -std=c++17 sh_occupancy.cpp $(root-config --cflags --libs) -O2 -o sh_occupancy
```

`sh_panel_occupancy.cpp` is now a compatibility source including the CH
implementation without the SH define. Do not use its historical name as proof
it reads SH. Inspect `sh_panel_occupancy_run.cpp` and other old wrappers before
reusing them for SH; prefer the verified `sh_occupancy` path.

The SH cut is strict `sh.edep > threshold` when active. Threshold zero disables
the cut, including zero/negative energy values. The program accepts further
ROOT inputs for overlays and options such as `mark_hot`, `channel_threshold=N`,
`top_channels=N`; check current usage for exact argument order.

Keep the full all-panel PNG and per-station plots with hits. Report every mapped
station, including empty ones. Missing-panel labels should include station,
host, slot, MNID and rcXY; use rc-unknown when unavailable. Current known-bad
tags and mapping sources are in [hardware mapping](workbook-derived-maps.md).
Local HV-off colors are not evidence of the HV state at acquisition.

## Input selection and reconstruction

For the recent debug workflow, raw input is
`mu2e-dl-01:/data/mu2e/DAQ/debug/*.RUN_*.art`. The older ntuple dataset location is
`/data/mu2e/mu2etrk/datasets/vst00s000r000n001/`. Follow the user-specified source
and inspect what exists; neither location should silently override a request.

`run_deltaT.py RUN` creates a full SH ntuple usable by occupancy. It keeps all
SH by setting `MakeDigiNtuple.minStrawHitDt: -1` and disabling CH/ART TC outputs.
Its energy cut applies when clustering, not when storing the full SH ntuple.
For existing run-specific occupancy reconstructions, see `run124753_collect.py`,
`run124849_collect.py`, and their saved FHiCL/manifests. These are examples with
hardcoded runs, not general latest-run drivers. The `submit_run_occupancy.py`
family may select first/last files; inspect its scope before a request for all files.

## Rate normalization

`event_rate=N` is in kHz. The occupancy implementation uses:

    exposure_seconds = (last_evn - first_evn) / (1000 * event_rate)
    rate_Hz = stored_hit_count * prescale / exposure_seconds

This is event-counter exposure, not automatically wall-clock exposure.
Check counter monotonicity, resets, gaps, and the actual counter frequency.
Include zero-hit events/periods in the denominator. Keep raw counts alongside
normalized histograms. For rates over time, use the actual final partial-bin
width, and label event-counter time explicitly when timestamps are unavailable.

Run124753 illustrates the pitfall: the requested 10 kHz implied 7008.92 s,
while file-time spacing suggested an order-of-magnitude discrepancy. All SH
hits were in the first two of 141 files; do not discard the other files from
exposure or assert a detector cause without evidence. Details and decoder
warning provenance are in `run124753/README.md`.

Cluster-count and deltaT histograms need no rate/prescale scaling.

## Comparing to live occupancy

Normalize both samples to a common exposure (e.g. hits/1000 monitored events),
match panels by StrawId/MNID, and compare the same hit reconstruction and cuts.
Read [reconstruction and DQM](reconstruction-and-dqm.md) before attributing a
shape difference to an inactive threshold.
