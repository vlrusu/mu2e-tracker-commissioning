# Time clusters, deltaT and delay diagnosis

## Existing products and definitions

Use `run_deltaT.py RUN` for new raw-data processing; see [execution](execution.md).
For the original example see `run124903/time_clusters/README.md`; later jobs
have `job.json`, `result.json`, plotting CSV and logs in their output directory.

Default selection: strict SH edep > 0.0005 MeV, sort selected hits by SH time,
start a non-overlapping 1000 ns window at the earliest remaining hit, accept
clusters with >=4 hits. These are custom SH clusters, not the ART TimeCluster
collection. The window and hit threshold can be overridden; read job.json.

Cluster tree `clusters`: event identifiers, nhits, nhp[36], timep[36], tmin/tmax.
`timep[p]` is the unweighted mean of selected hit times in plane p, within that
cluster. Fill a pair only if both planes have hits. Sign is always
`timep[first] - timep[second]`.

The legacy plot follows 0->1->...->13->16->17->...->35, skipping 14,15 and
including 13->16. Do not confuse it with the separate all-adjacent unfitted pages.
Use 200 bins over [-1000,+1000] ns, fit a Gaussian within +/-25 ns of the maximum
bin, and leave fits unavailable for fewer than 20 entries or failed fits.
Preserve NaN; never turn a missing fit into zero.

## Replot or label without reconstruction

In a result directory containing the macro and `offline_plane_trk_dtc.h`:

```bash
root -l -b -q 'plot_cluster_timep_consecutive_plane_fits.C("run124909_time_clusters.root","plane_to_plane_deltaT_fits_labeled",0,35,200,-1000,1000,25)'
```

Use the appropriate run filename. Current reusable macro:
`deltaT_job/plot_cluster_timep_consecutive_plane_fits.C`; the old root-level
macro lacks the newer guards/labels. All labels must come from the run mapping.
A labels-only change should reproduce the fit CSV exactly.

`plot_time_cluster_summary.C` makes the summary and three unfitted adjacent-plane
pages. The saved version has hardcoded 1000 ns / 0.0005 / >=4 validation and
captions: adapt those if analyzing different selections rather than mislabeling.

## Compare runs and find latest

`scripts/compare_deltat.py RUN ...` prints the saved Gaussian means for matching
pairs and source paths. It selects the most recently modified completed labeled
fit table in each run, excluding directories containing driver_smoke. Inspect
job.json and manifests for event/file limits and differing reconstruction.

For latest plotted run, scan current `run*/**/plane_to_plane_deltaT_fits*.csv`
and companion PNG/job metadata; choose the latest completed analysis, state its
run, and avoid driver smoke directories. Do not assume latest run number equals
latest analysis or confuse a 100-event smoke test with a full-run result.
Compare Gaussian means, not MPV bins or cumulative_mpv_from_plane0; the latter
sums discretized peak-bin centers. Width sigma is not uncertainty on the mean.

## Multiple peaks

Inspect the PNG before interpreting a fitted mean. Split each affected plane
by MNID/ROC, retaining exactly the same hit cut and cluster boundaries. Compare
panel means to a stable neighboring plane and also plot residual versus event
order. Stable different panel offsets indicate a spatial split; changes with
event order indicate different timing periods. A plane mean mixing two panel
timing populations creates intermediate peaks depending on hit multiplicities.

Example implementation: `run124904/trk14_diagnosis/diagnose.C`, with its panel
CSV and plots. It is hardcoded to that run; adapt input/output paths before reuse.
This diagnosis rebuilt 16,655 clusters, matching the original job. A partial
register update is an inference until register readbacks establish the cause.

## Recommending ROC-delay adjustments

In this verified setup, adding delay d ns shifts measured hit time by -d ns.
For pair (i,j):

    mu_new(i,j) = mu_old(i,j) - d_i + d_j
    register increment = d / 5 ns

Positive d means increase register 4. Infer isolated DTC errors using both
neighboring pairs; a late plane produces a negative left difference and positive
right difference. If adjusting several adjacent DTCs, evaluate all affected pairs
with the formula, not each pair independently. Round suggested coarse corrections
to 5 ns and show expected residuals. Pair differences determine relative times
only: choose and state an anchor or unchanged neighboring reference group.

Summing fitted means can diagnose cumulative offsets but mixes cluster samples
and has statistical/systematic uncertainty; do not mechanically force all pairs
to zero. Small residuals can include calibration, propagation and geometry.
For quantitative fine calibration obtain fit errors/covariance and appropriate
physics corrections rather than interpreting Gaussian widths as mean errors.

Quote increments relative to the settings used during the analyzed run. Check
current register values before giving absolute target settings. Apply a requested
DTC-level change consistently to all intended enabled/locked ROCs, and verify
readbacks per link; copying configuration does not prove hardware programming.
Analysis and suggested changes do not authorize hardware mutation.
