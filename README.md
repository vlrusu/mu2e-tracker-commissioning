# Mu2e Tracker Commissioning

Independent commissioning sources, shared skills and launcher. The GUI, tools
and analysis sources are bundled. Bootstrap downloads the required LVHVBox
files from a pinned GitHub commit; no component links to an old checkout.

## Install and run

Collaborators with read access to this private repository can clone it:

```sh
git clone https://github.com/vlrusu/mu2e-tracker-commissioning.git
cd mu2e-tracker-commissioning
```

See [INSTALL](INSTALL) for fresh-machine setup, configuration, credentials and FNAL access.

Use Python 3.12+ with Tk (3.14 tested), Git, SSH and Codex CLI (tested baseline 0.172.0).

```sh
python3 bootstrap.py --install-deps
./tracker doctor
./tracker --synthetic
```

Bootstrap fetches the needed LVHVBox files into this workspace's LVHVBox/ directory,
installs pinned scientific/Python dependencies only in this workspace's .venv,
and registers its shared skills. GitHub access is needed on the first installation
if the LVHVBox cache is absent. Re-running bootstrap verifies and reuses matching
files without downloading them, and refuses to overwrite local edits.
`python3 bootstrap.py --offline` checks/registers existing sources without network
access; it reports an error if the LVHVBox cache is incomplete or modified.
No bootstrap action contacts detector hardware or starts a GUI.

For the real configured PSU GUI:

```sh
./tracker --live --profile fnal
```

This connects the display to live sources and exposes hardware controls. HV ramps
and trip resets retain native preview and operator Execute requirements.
`--dry-run` previews a launch without executing it. `--profile openai` selects
direct OpenAI; `--model` overrides the selected model. Synthetic chat still needs
a model connection, while all synthetic channels/data are fake.

## Configuration and credentials

config/defaults.toml uses root-relative component paths and .venv/bin/python.
The ignored config/local.toml and external
~/.config/mu2e-tracker-commissioning/config.toml can override profile settings.
Component/interpreter paths outside this workspace are rejected.
Use `./tracker --config /path/to/config.toml doctor` for an explicit config.

Keys remain in external per-user env files. Personal config/local.toml overrides
and existing workstation key paths are excluded from this repository. Each
collaborator supplies their own credentials; no secrets are included.
A collaborator supplies their own key file, for example:

```sh
./tracker --synthetic --key-file ~/.config/mu2e-tracker-commissioning/.env.work
```

SSH/Kerberos access and SQL credentials retain their existing authorized site
mechanisms. SQL credentials stay on dl-01. Bootstrap/doctor do not read key values.

## Mapping and PSU connections

station_mapping.json is the authoritative packaged assignment snapshot. It
explicitly identifies all 18 slots/stations/hosts/PSUs and 216 panel channels;
tracker_mapping.py validates uniqueness before the GUI connects. Original source
and verification provenance are retained, including the adopted Geography corrections.

mu2e-tracker-lvhv-control-center/psu-connections.json contains only PSU-keyed
explicit PSU hostnames, server ports, SSH settings, relative calibration paths
and a trip-reset policy path. Station/slot labels are
resolved from the shared mapping. mc2.json is no longer used in this package.

Python lookups, assistant/archive tools and current rate-viewer routing share this
reader. Bootstrap generates the analysis mapping CSVs for existing C++ consumers;
doctor/launcher detect stale views. Their historical filenames, including
mnid_hv_channel_map_from_excel.csv, are retained for compatibility. The HV CSV now
covers 216 panels, replacing the older incomplete 204-entry export. Regenerate
views after an intentional mapping edit with `python3 bootstrap.py --offline`.
Run-specific panel_hardware.csv and offline-plane snapshots retain dated provenance
and are not rewritten from current assignments. None of these snapshots proves live cabling.

## Sources and skills

- mu2e-tracker-lvhv-control-center/: GUI and assistant runtime modules, policies,
  live connection/checkbox defaults and measured DAC calibration inputs.
- LVHVBox/: generated local cache of the required Python client/codec, protocol
  constants, commands.h and nominal calibration; not a server/firmware installation.
- analysis/: reusable occupancy/timing/HV-history drivers and their source assets.
- tools/: ROC programmer sources, OTS rate viewer and run-time lookup helper.
- skills/, .agents/skills/, AGENTS.md and MU2E_DAQ_CONTEXT.md: shared discovery,
  operational knowledge and dated mapping references. Root station_mapping.json
  includes the adopted Geography corrections.

The embedded project assistant starts at this root. Logs, personal state, run
data, development tests, old site code and full firmware/DAQ checkouts are omitted.
ROOT/art and the DTC/C++ toolchain for optional analysis/programmer builds are
separate prerequisites. Runtime calibration and hardware guards are retained.

Move/distribute this source tree without its .venv, workspace outputs or ignored
personal config/state. The ignored LVHVBox/ cache can also be omitted: bootstrap
recreates it from GitHub. Include lvhv_dependency.py, tracker_mapping.py, releases.lock.json and the GUI configuration files.
Recreate .venv with bootstrap at the destination. Original source notices remain;
this packaging does not grant a new license to copied source components.

## Pinned LVHVBox source

releases.lock.json pins https://github.com/vlrusu/LVHVBox.git at commit
f4488d7301917bd7b8d33a0f84377bd1264166bf. Bootstrap fetches that exact revision
into a temporary Git repository and extracts only eleven listed runtime files.
It verifies each file's SHA-256 hash and installs the upstream bytes directly.
There are no commissioning source patches. Trip-reset policy support, ramp-trip
reporting and the relative commands.h path are included in the pinned commit.

Temporary checkouts are removed, and no upstream build/install scripts run.

Launches and doctor never download sources or follow the latest branch. To update
LVHVBox, deliberately revise the pin and file hashes together, then validate
against the deployed PSU software before live use. Move a modified cache aside
before rebuilding it; bootstrap never discards edits or updates the old LVHVBox checkout.

## Trip-reset policy

The commissioning GUI selects mu2e-tracker-lvhv-control-center/trip-reset-guards.json
through the trip_reset_guards field in psu-connections.json. This editable application
configuration retains the MN115 / PSU2 channel 3 block and its reason. It is independent
of the fetched source hashes. The policy is passed to monitoring and operation
connections, checked before the GUI's DAC-zero step, and reread before raw reset dispatch.
Missing/invalid policy blocks resets; panel-labelled rules must agree with the shared mapping.

The LVHVBox cache also includes the upstream default policy for standalone clients
that do not pass an explicit path. The simulator uses an isolated empty policy in
its synthetic workspace; it never loads live guard settings or connects to hardware.
Changing a policy file does not execute a reset or otherwise change detector state.

Local operation evidence, dated personal HV profiles and Panel Register captures
are excluded by .gitignore and remain private to the workstation that created them.

## Explicit PSU SSH routing

The PSU tunnel, HV-operation lock and PSU archive readers use the same transport
from psu-connections.json: each PSU has a hostname, and the top-level ssh block
sets the remote user/port, gateway host/user/port, optional identity-file paths
and GSSAPI settings. The gateway user defaults to the workstation login when
set to null; set your FNAL username explicitly if it differs. A null gateway
selects direct SSH. tunnel=false selects direct TCP to the configured hostname.

These PSU commands use `ssh -F /dev/null` for both hops, so no ~/.ssh/config aliases
or routing rules are needed. SSH still uses your agent/default keys, configured
identity files, Kerberos tickets and normal known-host checking. Key contents
are never read by the app or stored in configuration. With BatchMode enabled,
passwords/encrypted-key prompts must be handled through site authentication first.

To reuse an existing gateway SSH connection, set the optional gateway.control_path
in your personal profile to its resolved ControlPath socket filename (see INSTALL).
The app keeps both endpoints explicit, leaves the shared master running on exit,
and attempts a fresh gateway connection if the socket is unavailable. A null or
missing control_path keeps sharing disabled.

For personal settings, copy the profile to psu-connections.local.json in the same
GUI directory and select it with [gui] config = "psu-connections.local.json" in
config/local.toml. Both files are ignored. Keep measured calibrations and the
trip-reset policy paths intact. The INSTALL file includes the fields and checks.
OTS, Panel Register and run-time SSH routes are separate from the PSU transport
and retain their existing setup; this change does not move those services.
