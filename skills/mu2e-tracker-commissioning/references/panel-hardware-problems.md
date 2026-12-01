# Tracker panel hardware problems

**Current maintained register (PostgreSQL since 2026-11-09):** use the bundled
control-center's Panel Register tab or its PanelDatabase adapter in
`mu2e-tracker-lvhv-control-center/panel_database.py` at the workspace root.
It reads/writes run_info.panel_register on mu2e-dcs-01:5434 through the authorized
dl-01 SSH route. Read the current revision before a requested update, preserve
history/instructions, and verify saves. Credentials stay on dl-01; see root AGENTS.md.

The former hosted website/plugin and laptop JSON were earlier migration stages,
not the maintained register. They and their original workstation paths are not
runtime inputs in this package. Do not fall back to them for current panel status.
The dated table below preserves the original user-reported conditions and disable
instructions; it is neither current SQL status nor a live OTS verification.

Source: user's hardware-problem list supplied on 2026-10-09 in the tracker DAQ conversation. These are user-reported conditions and disable instructions, not independently verified live hardware or OTS table status. Preserve unknown causes and incomplete mappings. No configuration or hardware change was requested by recording this list.

| Panel | Location supplied by user | Reported status | Problem / instruction |
|---|---|---|---|
| MN026 | trk-15 / DTC1 / link5 | OFF | Bad; user does not remember why. |
| MN030 | Not supplied | Not specified | Cannot communicate with HV AMB. |
| MN064 | trk-07 / DTC0 / link2 | OFF | Needs AMB replacement. |
| MN086 | trk-04 / DTC0 / link4 | OFF | Timeouts; historical error excerpt below. |
| MN138 | trk-18 / DTC1 / link0 | OFF | Link not locked. |
| MN185 | Not supplied | Not specified | Cannot communicate with HV AMB. |
| MN256 | Slot 2; host/DTC/link not supplied in this report | OFF | Fiber does not link. |
| MN272 | trk-18 / DTC0 / link5 | OFF | Cannot read; keep disabled. |

Before proposing ROC enabling, consult this list. Keep panels explicitly marked OFF disabled unless the user explicitly overrides that instruction. For MN030 and MN185, report the HV AMB problem without inventing an OFF status. Do not infer an electrical cause, repair completion, or a missing DTC/link assignment. Report known-bad panels in missing-panel/occupancy reports rather than treating their absence as an unexplained software failure.

## MN086 historical log supplied by user

```text
%MSG-e TrackerBRDR:  Early 01-Jul-2026 22:20:26 CDT pre-events TrackerBRDR_generator.cc:440
br07: event:130 DTC:0 link:4 ERROR CODE:0x08 NBYTES:16 NPACKETS:0
```

This is a historical excerpt, not a current run observation. Preserve `br07` as the log's reader identifier; it does not override the user's trk-04 mapping or establish a trk-07 host assignment. The error code's firmware-specific meaning has not been established here.

## Earlier annotations

The hardware-mapping reference separately records occupancy-source tags MN026, MN063, MN064, MN086 and MN138 as of 2026-09-30. MN063 was not included in the user's 2026-10-09 list; that omission does not establish that it was repaired or authorize enabling it. Retain the earlier annotation with its own provenance.
