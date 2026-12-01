---
name: mu2e-tracker-commissioning
description: Calculate Mu2e straw gain versus high voltage; analyze tracker occupancy, rates, time clusters and plane-to-plane deltaT; map planes, panels, trk hosts, DTCs, ROCs and PSUs; compare OTS/live DQM and MIDAS timing settings. Use the established local analysis and dl-01 workflows.
---

# Mu2e tracker commissioning

Use the existing analysis tools and evidence before rediscovering the DAQ setup.
This shared skill lives under `skills/mu2e-tracker-commissioning/`. Current
station/panel/PSU/channel lookups use the workspace's `station_mapping.json`
through `tracker_mapping.py`; the lookup script resolves the workspace locally.
Analysis CSV maps are generated compatibility views, not independent sources.
Run-specific plane maps and panel_hardware.csv files are dated historical inputs;
do not replace them with current assignments. `MU2E_ANALYSIS_DIR` can select run
results for historical lookups, but does not override the shared current mapping.
Current panel notes use the PostgreSQL adapter described in root AGENTS.md.

Operating scope (user instruction, 2026-10-09): OTS only unless the user explicitly requests MIDAS. Do not query MIDAS/ODB or use it for preflight checks by default; historical mapping provenance remains usable.

## Choose the relevant reference

- Host, PSU, slot, MNID, ROC, or offline-plane lookup: [hardware mapping](references/workbook-derived-maps.md).
- Known panel failures, disabled ROCs, or proposed ROC enabling: [panel hardware problems](references/panel-hardware-problems.md). Consult this list before recommending or changing ROC status; preserve explicit keep-disabled instructions unless the user overrides them.
- SH/CH occupancy, thresholds, exposure, rates over time: [occupancy and rates](references/occupancy-and-rates.md).
- Latest NoiseRun logs and local copies; raw reconstruction on dl-01, local ROOT, job manifests, resume: [execution](references/execution.md).
- Time clusters, labeled deltaT plots, comparing runs, multiple peaks or delay recommendations: [timing analysis](references/timing-analysis.md).
- Live occupancy disagreements, FitType, hit-time calibration: [reconstruction and DQM](references/reconstruction-and-dqm.md).
- Timing-chain topology, OTS versus MIDAS, ROC register 4 and readback: [DAQ configuration](references/daq-configuration.md).
- Prior runs and what was actually established: [dated findings](references/dated-findings.md).

Read only the references needed for the request. These cover workflows learned
through 2026-09-30; dated configuration values and old run recommendations are
examples, not current hardware state.

## Straw gain versus high voltage

User-provided Mu2e straw gain function (2026-11-09):

`G(V) = exp(-5.589 + 0.0115 * V)`, with straw high voltage `V` in volts
and dimensionless gain `G`.

For comparisons to a reference voltage `V0`, use
`G(V) / G(V0) = exp(0.0115 * (V - V0))` and
`increase (%) = 100 * (exp(0.0115 * (V - V0)) - 1)`.
Keep the ratio direction explicit. For reference, `G(1400) = 36717.18`;
relative to 1400 V, 1430 V gives a factor of `1.4120` (+41.20%) and
1450 V gives a factor of `1.7771` (+77.71%). This records the user's supplied
function; gas conditions and its calibrated voltage range were not specified.

## OTS coordination choices

User preference (2026-10-10): for recurring tracker DAQ operations such as
NoiseRun, inspect existing OTS coordination mechanisms early and proactively
consider the Gateway Iterator before implementing a browser loop, separate daemon,
new supervisor, or CFO coordination. Prefer existing Iterator plans and commands
when they meet the task; verify the deployed capabilities before choosing an
extension. Reusing a configured Iterator plan and modifying core Iterator C++
are different implementation scopes—explain required framework changes, restart
impact, and shared-library consumers before implementing them.

When a run must survive browser closure or tunnel loss, keep execution and
ownership on the server; the page should control and display its state. Define
concurrency, cadence, completion/error handling, and Stop behavior as part of the
coordination design. Follow the user's chosen approach and existing authorization;
this preference does not authorize deployment, restarts, or hardware operations.

## Fast entry points

```bash
# From the commissioning workspace root, after bootstrap:
python3 analysis/run_deltaT.py RUN
analysis/sh_occupancy INPUT.root 0.0005 event_rate=10 prescale=100
python3 skills/mu2e-tracker-commissioning/scripts/lookup_hardware.py --trk 15
python3 skills/mu2e-tracker-commissioning/scripts/lookup_hardware.py --plane 7 --run 124909
python3 skills/mu2e-tracker-commissioning/scripts/compare_deltat.py 124903 124904 124905
```

`RUN` and `INPUT.root` are placeholders. The rate/prescale values above were
requested for this commissioning session; verify their applicability to a new
run instead of treating them as universal defaults. `run_deltaT.py` needs its
adjacent `deltaT_job/` assets; see `deltaT_job/README.txt`.

## Decision rules that prevent previous mistakes

- A ROOT plot's offline StrawId plane is not the workbook's physical plane.
  Resolve offline plane -> run-valid MNIDs -> host/DTC/ROC. Do not use plane/2
  or raw DtcID parity as a hardware mapping.
- Use `sh_occupancy` for SH. The historical `sh_panel_occupancy.cpp` currently
  includes the CH implementation; the old name is misleading.
- Include all mapped stations/slots unless the user requests a subset. Remove
  the obsolete slots-9-through-17 restriction from any reused workflow.
- For a new/latest run, inspect files and completed plot outputs now. Never
  call an old run latest because it appears in this skill. Exclude driver smoke
  tests from normal run comparisons; report partial-file or event-limited jobs.
- Distinguish saved configuration, configuration active at acquisition, and
  hardware readback. Agreement between OTS and MIDAS does not prove registers
  were programmed, and a current configuration is not necessarily run history.
- A dominant-peak Gaussian mean does not summarize a multi-peak distribution.
  Split timing by panel and event order before assigning a DTC correction.
- More ROC reference delay makes measured SH time earlier in the verified
  commissioning setup. Units are 5 ns per register-4 count. State changes
  relative to the acquisition settings; do not infer absolute new values from
  an old snapshot.
- Requests for analysis or recommendations do not themselves authorize changing
  DAQ settings. Follow the user's actual requested scope and prior authorization;
  preserve exact manifests, configurations, and logs for any reconstruction.
- For channel masking requested by rate, consult the separately installed
  `mu2e-mask-channels-by-rate` skill. Its default is configuration save only,
  not activation or hardware writes; this skill does not replace its workflow.

Keep user-facing replies concise and concrete. For simple mapping questions,
answer from the lookup files first. Show the requested plot, run number, units,
selection and material caveats; do not narrate routine searches.
