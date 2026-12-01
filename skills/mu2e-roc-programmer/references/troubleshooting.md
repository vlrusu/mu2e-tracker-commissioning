# Troubleshooting and source findings

Start with the user's exact hostname, PCIe, link, command, timestamps and final
exit/status. Firmware register behavior below is based on controller source
`c2d8bf5ac7bb190b3fb37b2e48c7e8eb289e7919` inspected on 2026-09-18. Recheck source
when diagnosing another version; these findings are not live measurements.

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


## Locked link but no DCS response

Distinguish physical readiness from command success. Preparation checks PLL,
TX/RX reset-done, CDR, real-ROC routing and DCS reception, then probes R128.
If that probe fails, the requested higher-level operation has not been sent.
Use existing logs/status first. Do not reset, reflash, or repeat a hardware
operation just because link-lock is true.

## Verification mismatch at byte 128

Older backend reads requested 127 words / 254 bytes. Firmware
`list_flash_dir_fiber` fills only whole 128-byte blocks, so that returned stale
data starting at byte 128. The corrected backend requests 64 words / 128 bytes,
pads short reads and compares only requested file bytes. Old dumps showing the
first 128 bytes could look identical while excluding the mismatch itself.
This pattern does not establish flash-write corruption. Check that the corrected
tool was rebuilt; an upload aborted early is incomplete, not successfully verified.

## Slow uploads

Identify whether each image's host readback is enabled in the current catalog.
It is independent of the firmware-local readback that still runs while writing.
For every full 64-KiB segment, inspected firmware performs 512 cycles of
128-byte program, delay1(5000), flash read and memcmp. delay1 counts iterations,
not microseconds. Program/erase drivers poll flash readiness.

Known source costs and defects, not all repaired:

- Host sleeps 200 ms after completed erase and 1 ms after each 1-KiB write.
- Inspected DTC ReadROCBlock sleeps 2.5 ms per host verification read. At 128
  bytes/read, this is substantial. Extra R128/R129 busy polls add 5-ms sleeps.
- Firmware erase count `1 + size/65536` erases two sectors for the host's exact
  64-KiB request, overlapping the next segment and erasing past the final one.
  Correct block counting for aligned starts needs ceiling division, not always +1.
- Host verification requests repeat firmware FLASH_init, global unprotect and
  device-ID read. Unprotect writes flash status and polls readiness.
- FLASH_program supports 256-byte page boundaries but callers use 128 bytes.
- The ready-poll opcode is initialized once, but the inspected SPI transfer
  overwrites its command buffer. Subsequent polls can send the wrong opcode;
  the loop also lacks a timeout. Runtime impact is unmeasured. Review this
  before removing firmware timing workarounds.

For a 9,482,832-byte ROCV20 SPI file, counts are 145 erase requests, 9,261 writes,
and 74,085 host verification reads. Explicit software sleeps alone total 38.261 s
without FPGA host verification or 223.474 s with it. These are **not estimates
of total upload duration**: flash, SPI/DCS transport, polling, scheduling and
retries add time. Prefer consecutive timestamped segment-END lines to estimate
the observed pace. Their interval can include verification of the prior segment
and erasing the next segment, not just programming bytes.

## Address arithmetic

`0x1000 = 4 KiB`, `0x10000 = 64 KiB`, `0x400 = 1 KiB`.
For start S and actual file size N:

- Last file byte: `S + N - 1`.
- Last 1-KiB request start: `S + floor((N-1)/1024)*1024`.
- Last segment start: `S + floor((N-1)/65536)*65536`.

Example only: N=9,482,832 and S=0x01010000 gives last request 0x0191B000,
last file byte 0x0191B24F and last segment 0x01910000. Inspected firmware
programs a full 1-KiB final record, extending zero padding to 0x0191B3FF.
At segment start 0x016D0000, about 75% of that image is reached. Use actual
elapsed time; "more than 20 minutes" does not justify an exact 11-second rate.

## Link error after activation

FPGA reload can interrupt the serial link. A DTC DCS error reporting historical
CDR lock loss on the first post-reload query is not by itself proof that
programming failed. Inspect the final tool result and subsequent identity.
The inspected DTC library caches changed error bits and throws on a new nonzero
value; the unchanged CDR bit alone need not make every later read fail. CRC
errors have separate persistent handling. The activation helper already retries
read exceptions and sends the programming request only once.

On 2026-09-18, the user reported this error on mu2e-trk-16 PCIe 0/link 0 after
ROCV20 activation, followed by normal operation and the expected firmware after
ots configure. This is historical evidence, not a universal recovery guarantee.

Automatic DTC recovery/readout restoration is **not implemented** in this tool
version. Parent SoftReset affects all six ROC links, not only the selected ROC.
Clearing an unlock counter is not proven to clear the DCS packet error latch.
Also, inspected ROCInterfaceSoftReset sets bit 12 while its documentation/read
accessor identify bit 11; do not rely on that helper without resolving the mismatch.
Reinitializing communication alone does not restore ROC lane/timing/format/DTC-ID
settings lost on reload. Do not claim the tool can resume data taking without
ots configure or invent a recovery option. Any recovery change needs explicit
scope and source review; do not reset or reissue IAP as an unsolicited diagnostic.

## R129 reply backlog and the hardened reader (2026-09-20)

On mu2e-trk-15 DTC0/link5, directory reads eventually timed out at R129=0x0088,
0x00cc and0x0154. R129 bits10:0 count queued ROC TX words. One128-byte SPI reply
is64 payload words plus4 framing words:68 total. Those counts are2,3 and5 replies.
Older host code always sent another request, waited for exactly68, and returned
without consuming anything when the count was greater, allowing retry accumulation.
The first stale reply's cause remains unknown. User also reported InitReadout
failed on both cards; DTC soft reset alone failed; OTS Configure restored operation.

New source rejects pending replies before sending, verifies FIFO empty after SPI
and DIGI-ID/info reads, cleans up owned DCS locks on exceptions and blocks
same-user overlapping updated programmer processes per DTC. SPI transport errors
throw with target/address/phase and last observed R128/R129/count. Do not loosen
reply-size equality to accept stale data or increase polling to cure a backlog.
No automatic draining/reset/reconfiguration is implemented. Stop competing access;
if the interface remains stuck, the observed recovery was the OTS Configure
transition, not soft reset alone. Only the user compiles/runs the new code unless
they explicitly authorize otherwise. Header fake-I/O tests are provided, not run.

## R128 timeout during a 1-KiB SPI write (2026-09-20)

User log: DTC0/ROC1 write at0x014a1800, segment73, returned-2 after the older
1000-poll loop. Saved batch log20260920-111339-j06l6n6e confirms successful segments
through0x01490000. This is the write-completion path, not the R129 directory backlog.
The old message omitted the actual R128 and treated completed-with-error states
as busy; it could also reject completion on an extra final read after the budget.

Updated source uses checked polling: preserves1000 reads/2-ms cadence, accepts
last-allowed-read success, stops on terminal R128 error and logs last state plus
elapsed time. Failure diagnostics sample128/129/130/132/255 without consuming
FIFO data or resending the write. R128 decode/execution bits and error bits are
in ROC/main.c; R132 is set0xffff on entry to SPI write and overwritten by the
8-bit verification mask after eight128-byte writes. Register255 holds decoded
payload count. Later observations can differ from the last timed-out poll; fields
can be stale if the command was not accepted. Read failures stop the snapshot.

The supplied log cannot distinguish slow completion, rejected command, or stuck
firmware. The source's unbounded SPI-ready polling/opcode mutation remains a
candidate, not a proven cause for this incident. Do not simply increase timeout
or reissue writes. Rebuild before collecting the new diagnostic output; never
activate an incomplete image. This diagnostic/poll fix is not an established cure
for the observed frequent upload failures. C++ polling tests supplied, not run.

## Malformed command at R128=0x200d (trk-02, 2026-09-20)

Batch20260920-165503-iunuozre on mu2e-trk-02, DTC1/link0 failed uploading
ROCV21 at0x01068c00 after five completed64KiB segments. Status:
R128=0x200d,R129=R130=0x1000(empty),R132=0,R255=0x03fc(1020).
The inspected controller source interprets this as decoding finished with bad
header, oversized length and bad command tag. Its length clamp is1024-4=1020;
expected SPI write payload was517words. This supports malformed command framing,
not slow flash; transport/firmware/concurrent-access origin remains unknown.
The log does not identify the running controller revision. R132 may be stale;
empty FIFOs after the event do not disprove earlier misalignment. All six DTC1
directory reads passed; only link0 had an upload log. FPGA upload verification
was disabled; BIN upload was not reached. Never activate the incomplete image.

The new command_diagnostics.hh helper makes decoded/executing R128 error flags
fail immediately (rc-3 in wait_register), including0x200d, and names the flags.
Decode-in-progress states are still polled; completed errors remain failures.
It is shared by SPI polling, reply waits and checked standalone activation.
Write failure diagnostics print the exact host payload count, first/last8words,
expected FPGA-generated framing and subsequent register observations, including
R255 count mismatch/clamp annotation. Expected frame is NOT a received FIFO dump.
No extra FIFO reads, resends, resets or timeout extension. A transport exception
gets request context without more diagnostic hardware reads. Rebuild required;
source/test cases supplied, not compiled or executed. These changes diagnose the
failure; they are not an established cure. Sources: ROC/main.c decoder,
ROC_FW/hdl/DCSWriteCMDProcessor.vhd framing, tools/roc-programmer backend.

## Upload retries restored at user request (2026-09-20)

The upload layer uses five total attempts per 64-KiB segment: the initial
attempt plus four retries. Returned SPI erase/write errors (-2 timeout,
-3 decoding error or other nonzero return), returned readback errors and byte
mismatches trigger re-erase and rewrite from that segment's image offset. Earlier
segments remain completed. FPGA/BIN verification flags still apply individually.
No activation or independent record retry; no reset or FIFO drain. Erase failures
consume the same five-attempt budget and skip writing until erase succeeds.
Exceptions that propagate out of the routines abort immediately. Warnings
show target/address/attempt/rc; recovery reports verification passed or skipped.
Batch upload stops further scheduling only if the backend ultimately fails.
This supersedes earlier statements that only byte mismatches permit segment
rewrites. It may recover intermittent failures but is not a proven framing fix.
User rebuild required; source inspection only, no compilation or hardware test.

Retry erase alone waits for exactR128=0x8000 through the previous erase/write error,
with the existing5000poll/5ms bound plusI/O. Persistent error/busy remains failure;
normal write polls still reject decoder errors immediately. This does not solve
the shared absence of per-command completion identity. Offline poll regression
cases supplied for old-error->busy->success and persistent-error exhaustion;
not compiled/run by the assistant.

Upload diagnostics use WARNING while another segment attempt remains, INFO for
recovery, and ERROR on the final failed attempt or abort. DTC-library messages
keep their own severity. Warning does not mean the segment is verified: check
the recovery line and its host-readback status, then final backend status.

## Info probe reports CDR loss while the link is locked (2026-09-22)

User trk-10 PCIe0/link1 output shows all readiness bits1, then R128 read fails
with DTC DCS reply bit1 (CDR lost lock). This is distinct from a timeout or CPU
command decode error. Inspected DTC.cpp caches changed DCS error bits before
throwing, and accepts unchanged CDR-only history on a later reply. All executed ROC commands, including batch directory preflight and upload,
now retry only that read-only R128 preparation probe once in the same instance, checking all
four readiness bits before and after. No soft reset, FIFO consumption, command
replay or hardware error-history clear is added. CRC/mixed/unknown errors and
unready links remain failures. Existing idle/empty checks remain in force.
Verbose mode shows initial library error plus recovery; quiet mode prints normal
results on recovery. Runtime validation remains for the user after rebuilding.
Batch 20260922-165739-bj6ba073 confirms both trk-10 PCIe0/link1 and PCIe1/link0
failed read-directory on this CDR-only history report with all readiness bits1.
Common preparation now includes the same probe recovery proven by the user
for info. No actual erase/write/activation request is replayed by this change.
