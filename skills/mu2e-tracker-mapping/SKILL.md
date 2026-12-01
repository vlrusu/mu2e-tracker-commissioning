---
name: mu2e-tracker-mapping
description: Answer Mu2e tracker host, slot, and PSU mapping lookups in either direction using the included verified snapshot. Use for questions such as which PSU serves trk-02 or which tracker host occupies slot 4.
---

# Tracker host, slot and PSU lookup

For an ordinary host/slot/PSU question, read the commissioning workspace's
`station_mapping.json` through `tracker_mapping.py`, or use:

```sh
python3 skills/mu2e-tracker-commissioning/scripts/lookup_hardware.py --trk 2
```

Resolve paths from the workspace root (two parents above this skill directory).
This shared mapping explicitly records each slot, production station, tracker host
and PSU. Never infer the PSU or production station from a slot/host number.
Normalize `trk02`, `trk-02` and `mu2e-trk-02`; keep the answer concise.
No SSH, ODB query or firmware search is needed for an ordinary snapshot lookup.
Panel/MN/DTC/ROC/plane questions use the commissioning skill's hardware reference.

The PSU assignments were verified on 2026-09-10; full source and time are retained
in the JSON's `psu_mapping_provenance`. Geography corrections have separate sheet
revision provenance. These are dated snapshots, not fresh hardware checks.
There is no independently maintained table or mapping.json in this skill.

## When to verify live

Verify when explicitly requested, when evidence contradicts this snapshot, for
an unknown entry, or before an authorized hardware/power operation. Use current OTS configuration, deployed processes and approved source evidence
through the established SSH route. Verify the relevant host/PSU/channel identities
without operating hardware. Historical MIDAS provenance above does not authorize
an ODB query; use MIDAS only when the user explicitly requests it.

If access is unavailable, say that the answer uses the dated snapshot. Do not
invent a live result. Update the shared station_mapping.json with verification time and source when
a live check establishes a mapping change; regenerate CSV views with bootstrap.

A mapping lookup authorizes no power switching, reset, DAQ configuration, firmware
operation, or message to another person. Apply the user's authorization and local
operating rules when a separate request actually asks for such an action.
