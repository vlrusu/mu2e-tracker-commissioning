# Commands and catalog

Examples use local PCIe 0/link 0. Replace them with the user's actual target;
version names must exist in the actual catalog. Run from
`/home/mu2eshift/ots_trk/roc-programmer` on the tracker node for hardware access.

## Build, performed by the user in the configured DAQ environment

```bash
cmake -S . -B build
cmake --build build --target roc-programmer -j4
```

The configured environment must resolve matching tracker/DTC libraries, ROOT,
and the compiler. Do not invent a setup script. For optional offline CLI checks:
`python3 test_preview.py ./build/roc-programmer` (the supplied script never uses
`--execute`). These checks do not establish hardware functionality.

## Inspect

`[READ-ONLY]` Link status makes no preparation writes:

```bash
./build/roc-programmer status --pcie 0 --execute
```

Firmware queries use DCS and may change preparation registers:
`[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]`

```bash
./build/roc-programmer info --pcie 0 --link 0 --execute
./build/roc-programmer info --pcie 0 --execute
./build/roc-programmer info --execute
./build/roc-programmer digi-info --pcie 0 --link 0 --side cal --execute
./build/roc-programmer digi-info --side hv --execute
./build/roc-programmer digi-id --pcie 0 --link 0 --side cal --execute
```

The all-link examples require authorization for all selected links. Add
`--verbose` to info/digi-info for diagnostics. ROC info reports DeviceSerial,
DesignVer, DesignInfo, BackLevelVer, controller git_commit and UserCode.

## Catalog and image flags

The actual catalog is normally
`/home/mu2eshift/ots_trk/roc-programmer/spi_directory.json`.
List it without hardware access:

```bash
./build/roc-programmer list --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json
```

Illustrative combined catalog (paths and offsets require the actual image layout):

```json
{
  "rocs": [
    {
      "version": "ROCV20",
      "index": 1,
      "fpga_image": {
        "load_flag": 1,
        "offset": "0x1010000",
        "filename": "/absolute/path/ROCV20.spi",
        "verify_after_write": false
      },
      "bin_image": {
        "load_flag": 1,
        "offset": "0x5080000",
        "filename": "/absolute/path/ROCV20_stage3init.bin",
        "verify_after_write": true
      }
    }
  ],
  "digis": [
    {"version": "CalV6", "side": "cal", "filename": "/absolute/path/CalV6.dat"},
    {"version": "HVV6", "side": "hv", "filename": "/absolute/path/HVV6.dat"}
  ]
}
```

This example skips FPGA upload readback and verifies BIN. Each omitted flag
defaults to true; strings such as `"false"`, numbers and null are rejected.
`load_flag > 0` enables uploading the image; the example disabled BIN form is
`{"load_flag": -1, "offset": "-1", "filename": ""}`. Offsets are strings parsed
as integers, filenames are absolute paths on the execution host, and the chosen
files must be readable. Never replace the user's full catalog with this example:
it omits the golden index-0 entry and is not a directory-writing layout.

ROCV20 BIN offset `0x5080000` was observed on 2026-09-18; it is not a universal
BIN offset. Preserve the supplied image layout. Directory slots contain only
FPGA addresses, not BIN offsets or version names.

## Upload, verify and activate

`[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]`

These commands are previews. Append `--execute` only for an authorized operation
on the stated target with stopped DAQ and exclusive DTC access:

```bash
./build/roc-programmer upload --pcie 0 --link 0 \
  --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json --version ROCV20

./build/roc-programmer verify --pcie 0 --link 0 \
  --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json --version ROCV20

./build/roc-programmer activate --pcie 0 --link 0 \
  --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json --version ROCV20
```

Upload erases 64-KiB segments, writes 1-KiB records and optionally compares each
segment with the original file. It stops after up to five failed erase/write/compare
attempts for a segment. Explicit verify reads and compares; it does not rewrite
image data. Activation uses the ROC's stored directory at the catalog index;
editing JSON alone does not change that directory. Each image skipped during
verification must be reported as skipped, not as a successful comparison.

Activation checks readiness/R128 up to 60 times after its initial 35-second wait,
with at most 59 half-second sleeps plus bounded register I/O, then checks R132.
`backend_rc=0 expected_success=0` is command/status success. Read `info` to inspect
the running identity, and configure readout through ots/MIDAS before data taking.

## Read or write the directory

```bash
./build/roc-programmer read-directory --pcie 0 --link 0 --execute
```

This reads 128 bytes (64 16-bit words) at flash address zero and displays the
first 16 little-endian 32-bit addresses. No catalog is needed. `0xffffffff`
means erased; other values are stored addresses, not validated images.
It does not erase/program, but preparation and firmware flash-unprotect have
register/protection side effects.

Only for an intentional directory replacement, preview:

```bash
./build/roc-programmer directory --pcie 0 --link 0 \
  --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json
```

The writing command erases the directory area, requires enabled FPGA entries
with contiguous indices starting at 0 (at most 16), and has no automatic
directory comparison. Inspect with read-directory after an authorized write.

## Program a DIGI

`[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]`

Preview the selected catalog entry, then append `--execute` for authorized use:

```bash
./build/roc-programmer digi-program --pcie 0 --link 0 \
  --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json --version CalV6
```

Use the HV entry's version for HV. Side comes from JSON, not a command-line
`--side`. Program one side at a time; afterward query that same side with
`digi-info` or `digi-id`. No automatic final identity comparison is performed.

## Quick verification — standalone or batch

```bash
./build/roc-programmer quickverify --pcie 0 --link 1 \
  --catalog /home/mu2eshift/ots_trk/roc-programmer/spi_directory.json --version ROCV20
```

Preview by default. Append --execute to compare the first and last128KiB of each
enabled image at its own catalog offset. Images <=256KiB are compared in full
once; larger images compare256KiB total, with an unchecked middle gap. End range
starts exactly at file_size-131072, even for unaligned files. Disabled images
are skipped, regardless of verify_after_write. No image programming; communication
setup/flash-unprotect side effects require stopped DAQ/exclusive access. Output
shows ranges and unchecked bytes. Full verify is required for full coverage.
Batch preview (add `--execute` for hardware access):

```bash
python3 roc-programmer-batch.py quickverify --pcie 0 \
  --catalog spi_directory.json --version ROCV20
```

Omit `--pcie` for both DTCs; `--exclude 00,10` skips those DTC/link pairs.
All selected directories must match before comparison begins.

## Batch activation without waiting for recovery

```bash
python3 roc-programmer-batch.py activate --pcie 0 \
  --catalog spi_directory.json --version ROCV20
```

Append `--execute` to send requests. The wrapper passes `--no-wait`: send once
per selected ROC and return without the 35-second wait or status reads. It warns
and continues to all selected links after errors. Failed/uncertain requests are
not retried; any request error causes exit 1 after the other links are attempted.
Exit 0 confirms only that request calls returned, not activation or identity.
The progress bar counts attempted ROCs. Preflight failures still block the whole
batch, and Ctrl-C still stops scheduling. After allowing reloads to finish,
configure through ots/MIDAS and inspect firmware with `info` before data taking.
Standalone `activate` remains checked by default; `--no-wait` is optional there.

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

Example information-query preview with explicit reset:

```bash
./build/roc-programmer info --pcie 1 --link 2 --reset-dtc --verbose
```

Add `--execute` for an authorized operation on the actual tracker host.
