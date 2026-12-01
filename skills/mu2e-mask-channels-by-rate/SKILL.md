---
name: mu2e-mask-channels-by-rate
description: Disable Mu2e tracker channels above a requested rate threshold in SubsystemTrackerChannelsTable using an API CSV download/edit/upload. Use for requests such as turn off channels above 10 kHz in trk15 dtc0. Defaults to saving configuration only, without hardware writes or configuration activation.
---

# Tracker channel masks from measured rates

User preference established 2026-09-29: “turn off channels above X kHz in
trkN dtcY” means **save channel-enable changes in the OTS configuration table**.
Use the API CSV workflow. Do not interpret this shorthand as a hardware action.

## Scope and evidence

- Normalize the requested host and DTC, e.g. `trk15 dtc0` → `Trk15_DTC0`.
  Resolve current ROC-to-MN links from the selected configuration; never infer
  panel identity from host, PSU, station order, or a previous operation.
- Use the measured **Total (kHz)** for each logical channel and ROC, with strict
  `rate > threshold`. Exactly equal is not above. Convert Hz if necessary.
- Prefer the current relevant Read Rates result or a verified rates API/log
  export, recording source and timestamp. Do not substitute old run averages,
  occupancy, CAL-only/HV-only rates, or another DTC's results. If the available
  reading is stale or ambiguously associated, resolve that before saving.
- Existing rate results are sufficient; do not silently run Init Readout,
  Find Alignment, mask writes, or a disruptive measurement to get new rates.
  Missing ROCs/channels are unknown, not zero; report coverage gaps.
- Disable every measured channel above the threshold that is enabled in the
  selected table. A grey UI cell describes the hardware mask at measurement
  time, not necessarily the saved configuration. Compare with the table.

## Execution

1. Read relevant project context and use the `mu2eshift` SSH account. Discover
   the current tracker gateway and active/selected group. Download its actual
   `SubsystemTrackerChannelsTable` member version through the configuration
   API. **Do not use the highest version automatically**: it can belong to an
   unrelated variant such as InternalPulser. Preserve any known user edits;
   resolve a conflicting intended baseline before writing.
2. Follow `ROCInterfaceTable.ROCTypeLinkTable/ROCTypeLinkUID` into
   `SubsystemTrackerParametersTable`, then
   `LinkToTrackerROCChannelsTable/LinkToTrackerROCChannelsTableGroupID`.
   Match channel rows by verified GroupID and logical Channel. Check uniqueness.
   Read [references/ots-api.md](references/ots-api.md) for API and CSV details.
3. Save the original download and an uploadable values-only CSV locally.
   Edit only `Enabled: Yes → No` for selected channels. Preserve all existing
   disabled channels, thresholds, gains, identifiers, comments, row order, and
   unrelated detectors. No RAW DIGI bit-order conversion belongs in this table.
4. Preview the exact ROC/MN/channel changes under `[CHANGES OTS/CONFIG]`.
   The request authorizes the table save; do not ask for redundant confirmation.
   Explain that the original version is the rollback and hardware is untouched.
5. Upload the edited CSV through the supported API serialization and save a
   **new persistent table version**. Do not overwrite an old version. Skip the
   save if no cells need changing. Before writing, recheck that the chosen
   group/member has not changed during preparation.
6. Read back the complete saved table. Compare every non-audit cell with the
   intended CSV, verify unchanged row count/order/identity, and verify that the
   only differences from the baseline are the intended Enabled changes.
   If a write times out or returns an unexpected response, inspect saved state
   before retrying; do not repeatedly create versions or claim success.
7. Report the new table version, disabled channels grouped by ROC/MN, coverage
   gaps, and whether the active configuration still references the old version.
   Record provenance in the project operation log/knowledge base.

Do **not** activate a group, change an alias, Configure, initialize readout,
restart processes, change registers/hardware masks, or start/stop a run unless
separately requested. Saving a new table does not automatically adopt it in the
active configuration; state this clearly. Further adoption is a separate action.

## OTS lock handling

API reads may work while writes return plain-text `UserLockout`. This is not a
CSV parsing problem. Inspect that response without exposing credentials.
Prepare and validate the CSV first, then explain the blocker and ask the user
to release their **Trk Hardware operational lock** temporarily, as in the
successful workflow. Do not steal another user's lock, impersonate a username,
extract browser credentials, or weaken authentication. Retry after the user
confirms release. At completion remind them they can reclaim the lock.

## Reusable transformation

`scripts/prepare_csv.py` is an offline, standard-library transformer. It takes
the API table JSON plus an evidence JSON containing a verified ROC-to-MN map
and rates for this one DTC. It writes original/edited upload-format CSV and an
exact change report; it never contacts OTS. Run `--help` for the input contract.
Validate source timestamps, live links, and measurement coverage before using
its output. The script cannot prove that supplied measurements are current.
