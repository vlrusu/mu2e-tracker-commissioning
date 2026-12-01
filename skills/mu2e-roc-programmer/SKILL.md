---
name: mu2e-roc-programmer
description: Use and troubleshoot the standalone Mu2e Tracker roc-programmer tool for ROC and CAL/HV DIGI firmware information, SPI image upload and verification, flash directory inspection, and activation. Explain or edit its per-image JSON catalog and build/deployment files.
---

# Standalone ROC and DIGI programmer

## Bounded wait before sending a command (2026-09-22)

The shared idle check now tolerates **R128 exactly `0x4000` (executing) with
R129 showing an empty reply FIFO**. It checks both registers again after a
5-ms pause, up to 400 pauses / 401 observations (2 seconds of sleeps plus
register I/O). An already idle interface adds no sleep. Only R128 `0x0000`
or `0x8000` together with an empty FIFO permits the next command.

This applies to SPI reads, including upload readback verification, directory
reads and explicit verification, DIGI reply exchanges, and the initial ROC
idle check. Recovery logs how many waits were needed. Pending/inconsistent
replies, error/unrecognized status, and register I/O exceptions still fail;
the wait does not drain FIFOs, reset hardware, resend a write or consume another
segment erase attempt. A persistent busy state still aborts without sending the
next command. Post-send/read exceptions still abort without replay.

This addresses the immediate pre-send abort seen on trk-01 DTC0/link0 before
BIN verification. It does not establish whether that incident was a transient
busy state; runtime recovery remains to be checked. Rebuild the core to use it.
Source and regression cases supplied; no compilation or hardware execution.


## Locate the tool and establish the target

The shift deployment is `/home/mu2eshift/ots_trk/roc-programmer`. Sources are
maintained/copied through `mu2e-cfo-01`; execute hardware commands on the actual
tracker host containing the DTC, such as `mu2e-trk-16`. The executable has no
remote-host option. The folder may be shared; do not assume that a path on cfo-01
means it addresses hardware on a tracker node.

`build/roc-programmer` is a Bash launcher for adjacent `roc-programmer-core`.
Keep both together. The backend is compiled from `backend/StandaloneProgrammingBackend.cc`
and links to the configured tracker/DTC/ROOT libraries. No running ots or MIDAS
frontend is required, but it is not dependency-free.

Use the current local README, source and actual `spi_directory.json` as evidence;
examples in this skill are not live hardware state. In this shared workspace, locate the programmer README and sources under the
workspace's `tools/roc-programmer/` or the
explicitly configured deployed tool directory; they are not relative parents
of this skill. Verify which maintained/deployed version applies. Preserve user-edited image paths, offsets, flags and
version names. Distinguish host, local PCIe index, ROC link and catalog index.

## Execution and output rules

- Commands default to preview; `--execute` requests hardware access. `--dry-run`
  explicitly selects preview. `list` and `--help` do not access hardware.
- Hardware access requires stopped DAQ and exclusive access to the selected DTCs.
  A request to explain commands or edit/copy source is not authorization to run
  hardware operations. Honor already-authorized scope without asking again.
- The user normally compiles this tool themselves. Provide build commands and
  do source/file checks; compile or execute it only when the user requests that.
- For proposed hardware operations, identify the exact host, PCIe, link, image
  and effect. Use `[READ-ONLY]`, `[FLASHES FIRMWARE / CHANGES REGISTERS]` and
  `[AFFECTS DAQ OR DATA TAKING]` as applicable. Preview before execution when
  practical. Do not broaden one ROC into all links or a fleet.
- `status --pcie P` only reads DTC status unless `--reset-dtc` is supplied. Other executed ROC commands prepare
  the selected link: enable TX/RX, clear its emulation/loopback, enable parent-DTC
  DCS reception, check PLL/TX-reset/RX-reset/CDR readiness, then probe R128.
  These changes persist, including on failure; queries are not necessarily
  register-state-preserving. Lock alone does not establish working DCS.
- `info` and `digi-info` have concise output by default; `--verbose` includes
  startup, preparation and diagnostic messages. With `--link`, values are full
  length. Without it, a table shows all six links and the first eight characters
  of values. Omitting `--pcie` selects both local cards (12 links when both
  selectors are absent). `--link` alone selects that link on both cards.
- Other ROC commands require explicit `--pcie 0|1 --link 0..5`; `status` requires
  PCIe only. The core programmer has no all-link programming default.
- `roc-programmer-batch.py upload|quickverify|activate` is the separate batch wrapper; read
  `BATCH.md` in the programmer folder for usage. `--pcie`/`--dtc` selects one card;
  omission selects both with one worker each. `--exclude 00,10` skips DTC0/link0
  and DTC1/link0 (two-digit DTC/link pairs, ranges 00–05 and 10–15) from directory
  reads/comparison and programming/progress. It does not select a card outside `--pcie`.
  Discovery reads all non-excluded links 0-5, ignoring initial Enabled/Locked flags;
  preparation checks actual readiness and may enable links. Successful complete
  directory reads select ROCs. Unsuccessful reads skip the ROC and appear in the
  final skipped summary; malformed successful output and directory mismatches
  block the batch. All readable directories must match across cards. No readable
  ROCs fails unless all candidates were excluded. `--check-only` performs this
  discovery, including normal reset policy; default preview accesses no hardware.
  Upload/quickverify failures after discovery stop scheduling on both cards; active
  ROC operations finish. Activation uses `--no-wait`, attempts every selected
  link despite request errors, and reports warnings without checking completion.
  Failed requests cause exit 1 at the end; exit 0 only means request calls returned.
  Bars count completed ROCs for upload/quickverify and attempted ROCs for activation. Ctrl-C drains active operations before exit.

## Answer ordinary usage questions directly

Use [commands and catalog](references/commands-and-catalog.md) for exact commands,
build instructions, per-image verification flags and the upload/activate sequence.
Give the relevant command rather than the whole reference. Read
[troubleshooting](references/troubleshooting.md) when diagnosing timeouts, slow
writes, verification mismatches or link errors following activation.

Do not execute example commands merely because a reference contains `--execute`.
Do not treat a preview as evidence of current link status, flash contents or identity.

## Communication robustness

Read the tool README's communication-protection section and
[troubleshooting](references/troubleshooting.md) for R129 FIFO failures.
The hardened C++ source checks idle/empty before ROC commands and empty after
SPI/DIGI-info replies, holds DCS ownership with exception cleanup, and excludes
same-user overlapping programmer processes per card before DTC initialization.
Upload now retries returned erase/write/readback errors or mismatches by erasing and
rewriting the containing 64-KiB segment, up to five total attempts (initial+four
retries), for FPGA and BIN independently. Erase failures consume the same budget
and skip writing until erase succeeds. Escaping exceptions still abort; unknown replies are not drained. Activation is never retried.
This supersedes the earlier mismatch-only retry policy. It requires a rebuild. It does not replace exclusive DAQ access or
OTS Configure. User reported DTC soft reset alone failed and OTS Configure
succeeded; no automatic recovery was established or added.

## Readable ROC selection (2026-09-22)

Batch discovery attempts `read-directory` on every non-excluded link 0–5 on each
selected DTC, regardless of its initial Enabled or Locked flags. Status counts
are diagnostic only. The core prepares each link (enabling TX/RX if needed) and
checks readiness/R128 before reading. A successful, complete 16-slot directory
read selects that ROC for the operation. An `info` response alone is not a
substitute for the SPI directory check.

Unsuccessful directory commands are skipped with a per-link warning and log
path, repeated in a final **Skipped unreadable ROCs (not processed)** summary.
Unreadable does not necessarily mean absent; it can also mean a communication
or SPI failure. Review this list to see which requested candidates were omitted.
Malformed successful output, process launch/signal errors, failed DTC status/reset,
invalid catalog and directory mismatches still fail the entire preflight.
All readable directories must match, including across DTCs. No readable ROCs
fails preflight unless every candidate was explicitly excluded (a no-op).
A card with no readable ROCs is skipped when another selected card has readable ROCs.

Progress totals and operations use only readable, non-excluded ROCs, in ascending
link order. `--exclude 00,10` still skips discovery and operations for those links.
`--check-only` uses exactly this discovery and comparison, without uploading.
Exit 0 means the readable selection passed/completed; unreadable skipped links
are not counted as successful operations. Upload/quickverify failures after
selection still stop scheduling; activation still attempts all selected links.

[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]
Discovery may enable previously disabled links and unprotect flash; changes
persist. Initial reset policy is unchanged. Keep DAQ stopped and DTC access
exclusive. This wrapper-only change needs no further C++ rebuild if the core
already supports the initial reset options.

## Initial DTC Soft Reset (2026-09-22)

| Command | Default initial reset |
|---|---|
| Standalone `upload`, `activate`, `directory`, `digi-program` | Once on the selected DTC |
| Standalone information, status, directory reads and verification | None; add `--reset-dtc --pcie 0|1` |
| Batch `upload`, `activate` | Once per selected DTC before preflight |
| Batch `quickverify` | None; add `--reset-dtc` to request it |

`--no-reset-dtc` skips the initial reset in either tool. It cannot be combined
with `--reset-dtc`. Standalone `list` rejects both flags. Previews never reset.
Batch `--check-only` follows the same reset policy as `--execute`: upload and
activate preflight reset by default. Exclusions apply to ROC operations, not
whole-card resets; even a card with no selected ROCs is reset before status.

[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]
Reset affects all six links on each selected DTC. DAQ must be stopped and DTC
access exclusive. Cleared state/counters cannot be restored by the programmer;
readout configuration is not restored automatically. This can recover stale
communication state but does not guarantee that every communication failure clears.

The core holds the process/DCS locks, resets once, waits up to 100 times 10 ms
plus I/O for reset release, then performs the requested operation. Reset failure
blocks that operation. Standalone ROC commands subsequently prepare the selected
link and check readiness/R128/idle state. Multi-link information queries with
explicit reset do it once before the link loop; `--verbose` shows diagnostics.

The wrapper uses `status --reset-dtc` once per card, before directory reads.
Status verifies the reset preserved link enables; a change fails preflight
instead of silently changing targets. Directory and operation children receive
`--no-reset-dtc`. There are no resets between ROC operations, between upload
retries, or after activation. Both cards must pass preflight before programming.
Keep exclusive DTC access throughout the batch, including between children.
A fresh batch invocation performs another initial reset unless disabled.
Rebuild the core before using the updated wrapper.

## Quick verification

Standalone `quickverify --pcie P --link L --catalog /absolute/catalog.json
--version NAME` compares the first and last131072 bytes per enabled image, at
its own SPI offset. Images <=262144 bytes are compared in full once; larger
images leave a middle gap unchecked. Tail starts at file_size-131072 without
rounding. Add --execute for hardware access. It ignores verify_after_write,
honors load_flag, and reports exact ranges/unchecked bytes. It cannot certify
unchecked data and requires a C++ rebuild. The batch wrapper now supports
`quickverify`, with the same selection, exclusions and directory preflight as upload.

## Programming invariants

- `upload` writes the enabled `.spi`/`.bin` images into external flash; `activate`
  is a separate request to program the ROC from a stored image by directory index.
- `verify_after_write` is a JSON boolean **inside each image object**. Each image
  defaults independently to true. The old version-level setting is rejected.
  It controls additional host-side readback only; firmware-local checks remain.
  Explicit `verify` always compares regardless of those upload flags.
- `read-directory` inspects the ROC's stored directory; `directory` erases and
  rewrites it. The JSON catalog is not automatically written to the ROC. Never
  substitute the writing command for inspection. Flash reads in the inspected
  firmware also call global unprotect.
- Before activation, the stored directory index must point to the intended
  uploaded FPGA image. Do not activate an incomplete upload or present an
  explicitly skipped comparison as passed verification.
- Default standalone activation sends IAP once, waits 35 seconds, retries readiness/R128 reads, then
  checks R132. Exhaustion does not resend IAP. Success is command/status success,
  not an expected-identity comparison; use `info` afterward. The optional
  `--no-wait` used by batch activation returns immediately after the request write,
  with no reload wait or completion/status check. Never call this verified activation.
- `expected_identity` is unused; `--readout` is rejected. Automatic parent-DTC
  recovery and restoration of ROC readout settings were discussed but **not
  implemented** in the inspected version. Configure through ots/MIDAS before
  resuming data taking. There is no automatic rollback.
- `digi-program` gets CAL/HV side and absolute `.dat` path from its selected
  catalog entry. It does not take `--side` or `--image`; `digi-info` and `digi-id`
  do require `--side cal|hv`. A successful DIGI transfer is not an identity check.

## Source edits and delivery

When modifying the tool, inspect its deployed revision and current files, make
the change locally, and preserve remote edits and build outputs on delivery.
Back up replaced files and verify transferred contents. Do not rebuild, reset,
flash or run hardware checks as a side effect of copying sources. Report what
was checked and whether compilation/hardware validation remains for the user.
