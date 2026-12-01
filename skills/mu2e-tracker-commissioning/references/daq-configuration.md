# OTS, MIDAS and timing chains

## Read configuration efficiently

Existing read-only helpers in the workspace:
- `timing_chain_map/fetch_configuration.py`: reads active OTS tables for all six
  subsystems from MongoDB using installed TLS client credentials.
- `timing_chain_map/fetch_midas.py`: reads explicit MIDAS timing-chain and DTC keys.

Run remote Python with `ssh mu2e-dl-01 ... python3 - < LOCAL_SCRIPT`; initialize
`setup_daq.sh v001` for MIDAS imports. Never print or copy certificate contents.
The OTS helper uses the mu2eots_db replica set on mu2e-dcs-01/-02 port 28058 and
existing `.mongodb` CA/client files in the remote login home. No password is
required in the script. It queries only; database access does not authorize writes.

Active deployment: `/home/mu2eshift/ots_ops/Data_<subsystem>/ServiceData/ActiveTableGroups.cfg`.
Its context and config name/version pairs were at lines 0/1 and 6/7 (zero-based).
Group collections are `GroupCache_<group>`; version values are STRINGS.
Group `document.data` gives table versions; table records are under
`document.data.DATA_SET`. Verify schema/active pointers if software changes.
Saved configuration is not inherently the state actually applied at acquisition.

MIDAS experiment `tracker`, host `mu2e-dl-01`. Read:
`/Mu2e/ActiveRunConfiguration/DAQ/Nodes/mu2e-calo-13/CFO1/TimingChains`
and each `/Nodes/mu2e-trk-NN/DTC0` or DTC1 `ewm_delay_5ns`, Enabled, LinkMask.
Avoid recursively reading all DAQ/Nodes: an unrelated broken link under
DAQ/FclTemplates/br_template_cfo caused failure. Specific scalar/subtree reads work.
The Python client's destructor can append text after JSON; verify clean JSON
rather than blindly accepting mixed output. A previous fetch was cleaned with
JSONDecoder.raw_decode after independently checking the trailing log.

## Delay meaning and hardware implementation

MIDAS `ewm_delay_5ns` equals OTS ROC `EVENT_WINDOW_DELAY_OFFSET` in 5 ns units.
Current remote sources, verified Sept 29:
- `v001/frontends/node_frontend/TEqTrkDtc_Commands.cc`: readout initialization
  and SetRocDelays use the DTC-level value; per-link offsets are explicitly ignored.
- `v001/otsdaq-mu2e-tracker/otsdaq-mu2e-tracker/Ui/DtcInterface.cc`:
  SetRocDelay writes ROC register 4 (`LOOPBACK_COARSE_DELAY`) for enabled, locked links.
Use these under `/home/mu2etrk/daquser_002/`. Local source copies can be stale.
Stored delays on disabled/unlocked links need not have been written.

All 36 DTC values / 216 stored tracker ROC entries agreed between OTS
ROCInterfaceTable v197 and the MIDAS snapshot. OTS DTCInterfaceTable v110 chain
and position fields had duplicates/impossible values; they did not establish
physical cabling. MIDAS had the explicit chain-order arrays, also with one typo.

## Dated MIDAS chain snapshot (2026-09-29, not live state)

Entries below are `trkNN/DTC:delay-in-ns`, from CFO outward:

- chain0: 15/0:1255, 15/1:1080, 16/0:915, 16/1:735, 17/0:565,
  17/1:415, 18/1:270, 18/0:90.
- chain1: 05/0:1270, 05/1:1270, 06/0:1015, 06/1:840, 07/0:695,
  07/1:540, 08/0:190, 08/1:0.
- chain2: 09/0:1270, 09/1:1180, 10/0:1000, 10/1:850.
- chain3: 01/0:1215, 01/1:1040, 02/0:940, 02/1:760, 03/0:590,
  03/1:440, 04/1:235, **01/0:1215 repeated**.
- chain4: 11/0:1185, 11/1:1010, 12/1:900, 12/0:755, 13/0:575,
  13/1:410, 14/0:235, 14/1:80.
- chains5–7: empty. timing_chain_mask was 0x88888; it is not a host identity map.

The duplicate in chain3 omits trk04/DTC0 (stored delay 60 ns). Do not silently
repair the map; a likely intended entry is still an inference. trk18 and trk12
have reversed DTC order in their listed chains. Full evidence:
`timing_chain_map/midas_live_snapshot.json`, `midas_timing_chain_map.txt`,
`configuration_snapshot.json`, `roc_delays.csv`. Later trk14 settings changed;
never recommend these old absolute delays as current values.

## Reading register 4

ROC register 4 is readable using the frontend `read_roc_register` command.
Verified implementation: TEqTrkDtc::ReadRocRegister in the Commands source above,
dispatched by TEqTrkDtc_ProcessCommand.cc. It reads one ROC link (0..5), calls
`DTC::ReadROCRegister(link, reg, 150)`, stores UInt16 `value` in the parameter
record and logs hexadecimal `reg` and `val`. Do not pass link=-1 to this method.

Expected MIDAS command record:
`/Mu2e/Commands/DAQ/Nodes/mu2e-trk-14/DTC1`.
The exact live parameter record must be inspected before use. Shared command
fields include Name, link, logfile, ParameterPath, Finished, ReturnCode, Run;
parameters include `register` (UInt16) and `value`. Existing helper
`/home/mu2etrk/daquser_002/read_mnid_trk.sh` demonstrates command handshake:
fill command and parameter fields, reset Finished, toggle Run, wait for Finished.
This updates command-control ODB keys even when the hardware operation is a read.
Do not overwrite an in-flight command or describe it as a pure ODB read.

The inspected ReadRocRegister catch block logs an error but can leave rc=0;
Finished/ReturnCode alone is not enough. Inspect fresh log output and returned
value to reject a stale/error read. No end-to-end register-read helper was tested
in this conversation; do not invent a ready-to-run script name. For comparison,
47 = 0x2f = 235 ns and 16 = 0x10 = 80 ns.
