# Mu2e Tracker Commissioning context

This is an independent source workspace. The control center, reusable analysis
drivers and tracker tools are bundled. Bootstrap downloads the minimal LVHV client
from the GitHub commit pinned in releases.lock.json into LVHVBox/ and verifies
upstream file hashes. No source patches are applied. Matching
cached files are reused; local changes are preserved and reported. Launches never
download dependencies. These are local directories, not links to another installation. Configured source/interpreter
paths are relative to this root. The environment is root .venv; the embedded
Codex project assistant starts here and discovers root shared skills/guidance.

The control center provides LV/HV displays, native PostgreSQL Panel Register,
and the assistant's GUI/OTS/archive SQL/history/analysis tools. The LVHV client
retains its original framing, bounds, calibration handling and MN115 guard.
Live ramp/trip-reset execution still uses native preview/operator Execute.
Read-only SSH/helpers use automatic review; live changes require specific scope.
Workstation setup never deploys/restarts services or operates detector hardware.

Use OTS unless MIDAS is explicitly requested. Persisted active configuration,
editor-loaded settings and hardware-applied settings are distinct. Current panel
notes/history/images use only run_info.panel_register on mu2e-dcs-01:5434 through
the authorized dl-01 route and the local PanelDatabase adapter. Old cloud/laptop
records are not current notes. Database credentials stay on dl-01. Model keys
and SSH identities remain outside the source tree, under each user's control.

Root station_mapping.json is the authoritative packaged assignment snapshot,
including explicit PSU identities and retained source/verification provenance.
tracker_mapping.py validates all 18 slots and 216 panel channels. The GUI derives
station/slot labels from it; psu-connections.json holds explicit PSU hostnames,
SSH users/gateway/authentication options and transport/calibration
settings and selects trip-reset-guards.json. The latter retains the MN115 rule,
is passed to every live connection, and is rechecked before resets; missing or
invalid policy blocks resets. Python helpers and assistant/archive tools use the same reader.
Bootstrap generates the analysis mapping CSV compatibility views (HV now 216
entries); doctor/launcher reject stale views. Do not edit those CSVs independently.
Dated run/plane mappings remain historical artifacts, not current routing sources.
The adopted sheet revision 9142 Geography corrections remain: MN274 is D plane U
key 12, MN225 is D plane D key 4. Their DTC/ROC/HV/StrawId fields are unchanged.
Historical run mappings retain their acquisition provenance. No snapshot is
fresh hardware verification.

tools/ contains the ROC programmer, OTS rate viewer and run-time helper sources;
LVHVBox contains only the required client/protocol/header
and nominal calibration. Full DAQ frameworks, server/FPGA/Pico firmware payloads,
logs, run data, development tests and old websites are not application inputs and
are not bundled. ROOT/art/C++ toolchains for their optional workflows remain
external prerequisites, as do the deployed site services.

The old setup was left intact. New sessions/state/results are local to this
workspace. Synthetic mode has fake channels/data and no detector connections;
its chat still uses the selected API. Sources can be distributed without old
component working trees. LVHVBox/ can be omitted from distribution and recreated
by bootstrap with GitHub access; the dependency loader, source lock, shared mapping
reader and GUI configuration files must be included. Python dependencies are installed from the bundled lock. A relocated source checkout
can recreate .venv; copying a virtualenv is not the distribution mechanism.

PSU tunnels, HV advisory locks, PSU7 archive reads and the reusable PSU0 HV reader
share psu_ssh.py. Both SSH hops use -F /dev/null with explicit DNS hosts/users,
so they never depend on a user's SSH config aliases. Credentials remain in SSH
agent/default keys, optional external identity files and Kerberos tickets; host-key
checking remains enabled. Logical PSU labels stay independent of network endpoints
so mappings, calibrated DAC inputs and reset guards retain their identities.
An optional gateway.control_path selects an existing user-owned gateway SSH
master by its resolved socket path. Missing/null leaves sharing disabled; an
unavailable socket falls back to fresh SSH. The app never owns or terminates
that master. This applies to GUI tunnels, HV locks and PSU archive readers;
configured endpoint identities and operational guards stay unchanged.
OTS/Panel Register/run-time routes retain their separate setup.
