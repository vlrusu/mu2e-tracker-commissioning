# Hardware mapping

## Sources and fast lookup

The commissioning root's `station_mapping.json` is the authoritative packaged
snapshot for station, slot, tracker, PSU, MNID, DTC/ROC and HV assignments.
`tracker_mapping.py` validates unique coverage of 18 slots and 216 panels.
PSU identities are explicit; PSU and slot numbers are different identifiers.
Original workbook, PSU-verification and Geography-correction provenance remain
in the JSON. The old workbook's absolute path is provenance, not a dependency.

Use this skill's `scripts/lookup_hardware.py --trk N` or `--mnid N` from the
workspace root. It prints the mapping source. CSV files in `analysis/` are generated
by bootstrap for C++ compatibility; do not edit or refresh them independently.
In particular, `mnid_hv_channel_map_from_excel.csv` now contains all 216 entries.
A channel number is local to its PSU; use the station/PSU mapping when resolving it.

MN274 remains station 5, slot 11, trk08, DTC0, ROC2. The adopted sheet revision
9142 changes its Geography only. Root AGENTS.md and the JSON record that correction.


Known-bad panel tags in the current occupancy sources are MN26, MN63, MN64,
MN86, MN138 (verified 2026-09-30). They are operational annotations, not inferred
from zero occupancy or a timeless status. Confirm against the source/workbook
when refreshing. Include known-bad panels in missing-panel reports.

For the user's newer 2026-10-09 hardware-problem list, locations and explicit OFF/keep-disabled instructions, read [panel hardware problems](panel-hardware-problems.md). That list adds MN030, MN185, MN256 and MN272; absence of MN063 from it does not establish a repair.

## Offline planes versus physical plane numbers

The deltaT plots use offline StrawId plane `(sid >> 10) & 0x3f`.
The workbook physical plane map `mnid_plane_map_from_excel.csv` is a different
numbering scheme. Do not label a ROOT plane using that CSV directly.

Use the run-valid table in:
`/home/mu2etrk/daquser_002/v001/Offline/TrackerConditions/data/TrkPanelMap.txt`
on dl-01. `v001/Offline` resolves into the Spack environment. The guessed
`.spack-env/view/data/Offline/...` path did not exist; resolve the actual source.
The table for the studied runs is `TABLE TrkPanelMap 121700-200000` and has columns
`mnid, dtcid, link, pln, ppid, pnl, zfc`.

Join the six MNIDs per offline plane to verified host/DTC assignments. A plane
label is valid only if all six panels agree. The driver generates
`offline_plane_trk_dtc.csv` and `.h` inside each result directory, using
`deltaT_job/panel_hardware.csv` (OTS ROCInterfaceTable v197 snapshot). Refresh
that hardware snapshot if cabling/assignments change; it is not a live read.

Examples verified for runs 124903–124909:
- plane 7 -> trk17/DTC0 -> PSU3; panels 131,181,179,176,79,135.
- plane 8 -> trk14/DTC0 -> PSU4; panels 196,152,216,159,245,100.
- plane 9 -> trk14/DTC1; panels 227,192,183,184,195,194.
- trk14/DTC1 ROC0=MN194, ROC1=MN183, ROC4=MN184, ROC5=MN227.

Run-saved mappings are preferable when discussing historical plots. Raw DtcID,
MIDAS logical IDs, OTS UIDs and PCIe indices are different identifiers. Never
infer DTC0/1 just from an odd/even logical ID.
