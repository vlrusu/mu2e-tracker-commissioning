# Dated findings and provenance

These are evidence-backed examples through 2026-09-30, not current settings or
a record of hardware actions. Discover newer run directories when asked for latest.

## Runs and artifacts

- 124753: 141 raw files, 700893 stored events, 51345542 SH; 10 kHz and prescale
  100 requested. SH only in first two files; other events remain in exposure.
  See `run124753/README.md`; one malformed ROC packet was reported and skipped.
- 124849: offline >0.0005 cut independently verified. Live >=0.0005 also active;
  offline FitType1 versus live FitType5 and different exposure confirmed.
  See `run124849/comparison/README.md`. An initial obsolete ots_trk diagnosis
  was corrected using the actual ots_ops deployment.
- 124903 original result: 38 completed raw files, 703604 events, 624257 custom
  clusters, FitType1, >0.0005 MeV, 1000 ns windows, >=4 hits. Data in
  `run124903/time_clusters/`; do not use `deltaT_driver_smoke*` for run comparison.
- 124904: `run124904/deltaT_20260929_211605/`; 18853 events, 16655 clusters.
  Panel diagnosis in `run124904/trk14_diagnosis/`.
- 124905: `run124905/deltaT_20260929_215344/`; 19442 events.
- 124909: `run124909/deltaT_20260929_230902/`; 98927 events, two raw files;
  newly populated later planes allowed more DTC timing comparisons.
- Output directories for 124910 and 124911 existed at skill-update time; their
  results were not analyzed in this conversation. Do not assume old recommendations
  still apply after those runs.

## trk14 timing diagnosis

| Pair | 124903 mean ns | 124904 mean ns | 124905 mean ns |
|---|---:|---:|---:|
| 7−8 | +150.12 | −5.43 | −5.15 |
| 8−9 | −305.82 | −150.47 | +4.14 |
| 9−10 | +174.17 | +175.28 | +19.18 |

Plane8=trk14/DTC0, plane9=trk14/DTC1. Swapping 235/80 ns delay assignments predicts
changes -155,+310,-155 ns; the 124905 shifts were -155.27,+309.96,-154.99 ns.
This strongly supports the delay-assignment diagnosis; it is not proof of a
physical cable swap.

Run124904 had mixed timing within DTC1. Relative to plane10, panel means were
MN194/ROC0 +177.69 ns, MN183/ROC1 +178.18 ns, MN184/ROC4 +169.66 ns,
MN227/ROC5 +20.14 ns. The split persisted throughout event order. Mixing panel
hits in the plane average explains the intermediate peaks. A change reaching
only ROC5 was a plausible interpretation, not a hardware-readback confirmation.
The register-read discussion was interrupted before an actual readback was made.

## Suggested coarse corrections for run124909 only

Relative to that run's acquisition settings:

| DTC | Offline plane | Suggested added delay | Register increment |
|---|---:|---:|---:|
| trk09/DTC0 | 20 | +85 ns | +17 |
| trk08/DTC1 | 22 | +225 ns | +45 |
| trk08/DTC0 | 23 | +175 ns | +35 |
| trk02/DTC0 | 29 | +55 ns | +11 |

Predicted neighboring means: around plane20 +0.63/−1.48 ns; across planes21–24
−1.51/+2.69/+0.27 ns; around plane29 +4.83/+2.51 ns. These were recommendations,
not changes performed by this assistant. Smaller 20–30 ns residuals remained.
Do not apply this table to later runs without checking what the user changed.
