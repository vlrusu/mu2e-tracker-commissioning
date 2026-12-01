# Reconstruction, calibration and live DQM

## Cosmic tracks validated on run 124988 (2026-10-01)

Use `run124988/cosmic_tracks_20261001/base.fcl` and its README for the installed
v001 straight-line cosmic workflow. Offline source revision:
`de917357d030e7797261c3788fc217d2e404ccb0`; source snapshots/hashes are preserved.
Raw decoding and makeSH are followed by SimpleTimeCluster and
CosmicTrackFinderTimeFit, with existing extracted geometry and no-field config.

In this installation, **UseLineFinder=true reuses `lfcol[0]` for every time
cluster** (CosmicTrackFinder_module.cc:232). The initial 1,000-event pilot
yielded 7,606 rows but only 484 distinct event/fit-parameter tuples. The
supported **UseLineFinder=false, UseChiFit=true** per-cluster seed path yielded
2,111 distinct candidates and passed product read-back with identical counts.
Full reconstruction completed on all five closed raw files: 128,598 events
verified independently in the raw inputs, merged diagnostics and four derived
art files. It saved 278,207 distinct candidates; 4,309 in 4,244 events passed
the illustrative >=8 on-track hits/max residual <40 ns check. All workers
exited zero; calibration/config hashes match and input size/mtime stayed stable.
See the final summary and manifests for exact coverage. Pilot hit-level QA
found close fitted hits in >=2 offline planes for 11/32 quality candidates;
the full-run quality-cut count is not automatically a multi-plane track count.

CosmicTrackDiag/trackT.ntrack is 0 for candidate rows and -1 for sentinels, not
multiplicity. Group by run/subrun/event and check fit-parameter duplication.
Skip sentinel-row fit fields. Convergence does not establish clean muons. An
illustrative `ontrackhits>=8 && maxtresid<40 ns` check retained 32/2,111 pilot
candidates; it is not a validated selection or efficiency measurement. The
straight-line no-field fit does not provide momentum.

## The two energy FitTypes

Source enum: `Offline/TrkHitReco/inc/PeakFit.hh` in the installed v001 source.
- FitType 1 = peakminuspedavg, used by the studied offline `makeSH` jobs.
- FitType 5 = firmwarepmp, used by main live DQM `TrigComMakeSH` in the verified snapshot.

The active main DQM deployment was `/home/mu2eshift/ots_ops`, not the obsolete
`ots_trk` deployment. Check active services/generated configuration rather than
assuming the first similarly named directory is live.

Run124849 saved evidence in `run124849/comparison/`:
- `ops_live_generated.fcl`: `physics.analyzers.occupancy.minEDep: 5e-4` and
  `physics.producers.TrigComMakeSH.FitType: 5`.
- `tracker_hit_producers.fcl`: extracted producer settings.
- `offline_flattened.fcl`: effective offline settings; locate the scheduled
  producer, not an unused template with a matching parameter name.
- `README.md`, `compare_live.C`, `Mu2eHistos_Run124849.root` describe the comparison.

The user identified artdaq parameter table v360's occupancy threshold. The
saved effective live configuration independently confirmed 0.0005. `FilterHits:
false` in the SH producer does not disable a separate occupancy-analyzer cut.
The live analyzer used >=; the offline selection uses strict >. The offline
cut was independently audited (83,051 selected of 88,768,487 SH). Different
FitTypes were confirmed, but not proved to explain every live/offline difference.
The live sample had 20,200 monitored events versus 101,517 offline events.

## What time the deltaT plot actually uses

`daqana/mod/MakeDigiNtuple_module.cc` assigns `sh.time` from
`StrawHit::time(StrawEnd::cal)`. `cal` means the CAL end, not an assertion that
all timing effects have been calibrated away. The plot averages these SH
values, not ComboHit::correctedTime and not raw TDC counts.

Read code under `/home/mu2etrk/daquser_002/v001/`:
- `Offline/TrkHitReco/src/StrawHitRecoUtils.cc`: calls calibrateTimes, subtracts
  proton-bunch offset, then stores those times in the legacy StrawHit.
- `Offline/TrackerConditions/src/StrawResponse.cc`: CAL time is
  `TDC_CAL * tdcLSB - electronicsTimeDelay + panelOffset + strawCalOffset`.
- `StrawResponseMaker.cc` in the same directory: absent explicit response
  offsets inherit StrawElectronics offsets, even with strawResponse.useDb=false.
- `StrawElectronicsMaker.cc`: combines TrkDelayRStraw and TrkPreampStraw offsets.

The verified `daqana/fcl/calibration_set_v0.fcl` loads:
`TrkPreampStraw_v2.txt`, `TrkDelayRStraw.txt`, run-valid `TrkPanelMap.txt`, and
`TrkDelayPanel.txt`. strawElectronics.useDb=true. The preamp table contains
nonzero timing corrections spanning about -4.107 to +5.999 ns; panel and
RStraw offsets were all zero in the retrieved snapshot. electronicsTimeDelay
was 0; TDC LSB was 0.01953125 ns. Check the copies/logs for the run being discussed.

Thus these plots include channel timing calibration, but no extra plane/DTC
alignment correction, drift correction, along-wire propagation correction, or
particle time-of-flight correction. The common event/proton-bunch time cancels
in same-event differences. Acquisition ROC delays already affect recorded
TDCs; the plotting macro does not subtract the configured delays again.

## Run 124988 cosmic track extrapolation to CRV (2026-10-01/02 snapshot)

Completed offline residual analysis in
`run124988/crv_extrapolation_20261001/README.md`, macros and ROOT outputs alongside it.
Joined the saved cosmic track diagnostics and existing CRV cluster ntuple over
all 128,598 identical event IDs from the same five inputs. Installed Offline
revision `de917357d030e7797261c3788fc217d2e404ccb0` extracted v04 geometry:
track line `(A0,0,B0)+lambda*(A1,-1,B1)`, detector-to-Mu2e origin
`(-3904,0,22935)` mm; every CRV layer normal is along y. Project to cluster y;
plot track minus cluster Delta x and Delta z; Delta y is zero by construction.

Earlier quality sample (Minuit converged, >=8 ontrackhits, maxtresid<40ns):
4,309 candidates, 3,220 same-event CRV pairs. Flight-corrected track minus CRV
time shows a peak near -560ns. Exploratory mutual-nearest timing association
per sector type with +/-100ns about this observed offset (no spatial cut)
yields 372 pairs from 240 tracks. This offset is an observed association choice,
not an established hardware/calibration cause. Direct saved seed extraction
found 1,448 quality candidates with non-outlier seed hits in >=2 tracker planes;
the matched subset has 318 pairs from 208 such tracks. Exact event/float-parameter
fingerprint joins were checked for all selected candidates.

CRV `GetAvgHitPos` is in Mu2e coordinates and can fall back to PE-weighted bar
centers without longitudinal reconstruction; the ntuple omits
`HitPosAndTimeCalculated`. Broad Delta x cannot be interpreted as tracker
resolution alone. EX/T2 have both-side readout, T1 one-sided; this does not
establish longitudinal reconstruction for each cluster. All pairs and tails
are retained in ROOT; focused plots annotate spatial overflow counts.
