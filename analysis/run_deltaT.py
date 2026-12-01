#!/usr/bin/env python3
"""Reconstruct a run on dl-01, download the ntuple/clusters, and plot plane ΔT.

Examples:
  python3 run_deltaT.py 124903
  python3 run_deltaT.py 124903 --max-files 1 --max-events 100
  python3 run_deltaT.py 124903 --resume run124903/deltaT_YYYYMMDD_HHMMSS

Requires local Python 3.9+, ROOT, ssh/scp, SSH access to mu2e-dl-01,
and the adjacent deltaT_job/ directory. Does not change DAQ configuration.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import csv
import datetime
import json
import math
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import time


HERE = Path(__file__).resolve().parent
ASSETS = HERE / "deltaT_job"
FILES = ("make_custom_sh_time_clusters.C",
         "plot_cluster_timep_consecutive_plane_fits.C", "panel_hardware.csv")


def save_json(path, value):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=2) + "\n")
    tmp.replace(path)


def run_logged(command, logfile, **kwargs):
    with Path(logfile).open("w") as log:
        subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                       check=True, **kwargs)


def root_literal(value):
    return json.dumps(str(value))


def make_labels(run):
    """Join the run's offline panel map to the saved MNID -> hardware map."""
    hardware = {}
    with open("panel_hardware.csv") as f:
        for row in csv.DictReader(f):
            mnid = int(row["mnid"])
            label = f'{row["trk"]}/DTC{row["dtc"]}'
            if mnid in hardware:
                raise RuntimeError(f"Duplicate MNID {mnid} in panel_hardware.csv")
            hardware[mnid] = label
    groups = {}
    selected = False
    matches = 0
    for line in Path("TrkPanelMap.txt").read_text().splitlines():
        line = line.split("#")[0].strip()
        if line.startswith("TABLE"):
            match = re.fullmatch(r"TABLE\s+TrkPanelMap\s+(\d+)-(\d+)", line)
            selected = bool(match and int(match[1]) <= run <= int(match[2]))
            matches += int(selected)
        elif selected and line:
            fields = [int(v.strip()) for v in line.split(",")]
            groups.setdefault(fields[3], []).append(fields[0])
    if matches != 1 or set(groups) != set(range(36)):
        raise RuntimeError("Expected one run-valid TrkPanelMap table with all 36 planes")
    labels = []
    with open("offline_plane_trk_dtc.csv", "w") as f:
        writer = csv.writer(f)
        writer.writerow(["offline_plane", "hardware", "mnids"])
        for plane in range(36):
            mnids = groups[plane]
            assignments = {hardware[m] for m in mnids}
            if len(set(mnids)) != 6 or len(assignments) != 1:
                raise RuntimeError(f"Ambiguous hardware mapping for plane {plane}")
            label = assignments.pop()
            labels.append(label)
            writer.writerow([plane, label, " ".join(map(str, mnids))])
    Path("offline_plane_trk_dtc.h").write_text(
        "// Generated from this run's TrkPanelMap and panel_hardware.csv.\n"
        "static const char* plane_hardware_labels[36] = {\n" +
        "".join(f'  "{label}", // plane {i}\n' for i, label in enumerate(labels)) + "};\n")


def remote_job():
    cfg = json.loads(Path("job.json").read_text())
    def status(stage, **extra):
        save_json("status.json", {"stage": stage, **extra})
    try:
        if not str(Path.cwd()).startswith('/scratch/'):
            raise RuntimeError("Remote reconstruction must use /scratch")
        if shutil.disk_usage(Path.cwd()).free < 20*1024**3:
            raise RuntimeError("At least 20 GiB free scratch space required")
        status("Selecting stable input files")
        paths = sorted(Path(cfg["input_dir"]).glob(f'*.{cfg["run"]}_*.art'))
        before = {p: (p.stat().st_size, p.stat().st_mtime_ns) for p in paths}
        time.sleep(2)
        opened = set()
        if shutil.which("lsof"):
            for offset in range(0, len(paths), 100):
                # -w suppresses unrelated inaccessible container-mount warnings.
                check = subprocess.run(["lsof", "-w", "-n", "-F", "n", "--",
                                        *map(str, paths[offset:offset + 100])],
                                       capture_output=True, text=True)
                if check.returncode not in (0, 1) or check.stderr.strip():
                    raise RuntimeError("Cannot reliably inspect open inputs: " + check.stderr)
                opened.update(line[1:] for line in check.stdout.splitlines()
                              if line.startswith("n"))
        else:
            raise RuntimeError("lsof is required to exclude files still open for writing")
        now = time.time()
        inventory = []
        for path in paths:
            st = path.stat()
            if (str(path) not in opened and st.st_size > 0 and
                    now - st.st_mtime >= cfg["settle_seconds"] and
                    before[path] == (st.st_size, st.st_mtime_ns)):
                inventory.append({"path": str(path), "size": st.st_size,
                                  "mtime_ns": st.st_mtime_ns})
        if cfg["max_files"]:
            inventory = inventory[:cfg["max_files"]]
        if not inventory:
            raise RuntimeError("No stable, closed input files found for this run")
        save_json("source_inventory.json", inventory)
        Path("sources.txt").write_text("".join(r["path"] + "\n" for r in inventory))

        # Preserve the calibration inputs used by the included FHiCL configuration.
        source = Path(cfg["daq_dir"]) / cfg["environment"]
        for name in ("TrkPreampStraw_v2.txt", "TrkDelayRStraw.txt", "TrkDelayPanel.txt"):
            shutil.copy2(source / "daqana/calibrations" / name, name)
        shutil.copy2(source / "Offline/TrackerConditions/data/TrkPanelMap.txt", "TrkPanelMap.txt")
        shutil.copy2(source / "daqana/fcl/calibration_set_v0.fcl", "calibration_set_v0.fcl")
        make_labels(cfg["run"])
        base = '''#include "daqana/fcl/make_n004.fcl"
physics.p2: [ EWMProducer, makeSD, makeSH ]
physics.producers.makeSH.FitType: 1
physics.analyzers.MakeDigiNtuple.minStrawHitDt: -1
physics.analyzers.MakeDigiNtuple.makeCH: 0
physics.analyzers.MakeDigiNtuple.makeTC: 0
physics.analyzers.MakeDigiNtuple.makeCrvD: 0
physics.analyzers.MakeDigiNtuple.makeCrvP: 0
physics.analyzers.MakeDigiNtuple.makeCrvC: 0
physics.analyzers.MakeDigiNtuple.debugMode: 0
services.message.destinations.log.categories.ArtReport.reportEvery: 10000
services.DbService.textFile: [ "TrkPreampStraw_v2.txt", "TrkDelayRStraw.txt", "TrkPanelMap.txt", "TrkDelayPanel.txt" ]
'''
        Path("base.fcl").write_text(base)
        jobs = min(cfg["jobs"], len(inventory))
        batches = [inventory[i::jobs] for i in range(jobs)]
        def process(i):
            Path(f"sources{i}.txt").write_text("".join(r["path"] + "\n" for r in batches[i]))
            Path(f"part{i}.fcl").write_text(base + f'services.TFileService.fileName: "part{i}.root"\n')
            command = ["mu2e", "-c", f"part{i}.fcl", "-S", f"sources{i}.txt"]
            if cfg["max_events"]:
                command += ["-n", str(cfg["max_events"])]
            run_logged(command, f"processing{i}.log")
            log = Path(f"processing{i}.log").read_text(errors="replace")
            closed = re.findall(r'Closed input file "([^"]+)"', log)
            if not cfg["max_events"] and sorted(closed) != sorted(r["path"] for r in batches[i]):
                raise RuntimeError(f"Worker {i}: not all input files closed successfully")
            expression = (f'make_custom_sh_time_clusters.C("part{i}.root","clusters{i}.root",'
                          f'{cfg["window"]},{cfg["edep"]},{cfg["min_hits"]})')
            run_logged(["root", "-l", "-b", "-q", "-e",
                        'if (gSystem->Load("libdaqana_obj.so") < 0) gSystem->Exit(1);',
                        expression], f"clustering{i}.log")
            text = Path(f"clustering{i}.log").read_text()
            events = re.search(r"^events seen: (\d+)$", text, re.M)
            if not events or "Error in" in text or "Skipping entry" in text:
                raise RuntimeError(f"Worker {i}: clustering failed; see clustering{i}.log")
            if not Path(f"clusters{i}.root").is_file():
                raise RuntimeError(f"Worker {i}: cluster output missing")
            return int(events[1])
        status("Reconstructing and clustering", files=len(inventory), workers=jobs)
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            events = sum(pool.map(process, range(jobs)))
        for record in inventory:
            st = Path(record["path"]).stat()
            if (st.st_size, st.st_mtime_ns) != (record["size"], record["mtime_ns"]):
                raise RuntimeError("Input changed during processing: " + record["path"])
        status("Merging ntuples and clusters", files=len(inventory), events=events)
        for target, stem in ((f'run{cfg["run"]}_ntuple.root', "part"),
                             (f'run{cfg["run"]}_time_clusters.root', "clusters")):
            if jobs == 1:
                shutil.copy2(f"{stem}0.root", target)
            else:
                run_logged(["hadd", "-f", target, *[f"{stem}{i}.root" for i in range(jobs)]],
                           f"merge_{stem}.log")
        artifacts = [p.name for p in Path('.').iterdir()
                     if p.suffix in (".txt", ".json", ".fcl", ".log", ".csv", ".h", ".C")]
        artifacts += [f'run{cfg["run"]}_ntuple.root', f'run{cfg["run"]}_time_clusters.root']
        save_json("result.json", {"events": events, "files": len(inventory),
                                  "artifacts": sorted(artifacts)})
        status("Complete", files=len(inventory), events=events)
    except Exception as error:
        status("Failed", error=str(error))
        raise


def positive(value):
    number = int(value)
    if number <= 0:
        raise argparse.ArgumentTypeError("must be positive")
    return number


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("run", type=positive)
    parser.add_argument("--host", default="mu2e-dl-01")
    parser.add_argument("--input-dir", default="/data/mu2e/DAQ/debug")
    parser.add_argument("--daq-dir", default="/home/mu2etrk/daquser_002")
    parser.add_argument("--environment", default="v001")
    parser.add_argument("--jobs", type=positive, default=2, help="parallel reconstruction jobs (default: 2)")
    parser.add_argument("--output-dir", type=Path)
    parser.add_argument("--resume", type=Path, help="resume waiting/copying/plotting an existing output directory")
    parser.add_argument("--edep", type=float, default=0.0005, help="strict SH energy cut in MeV")
    parser.add_argument("--window", type=float, default=1000., help="cluster window in ns")
    parser.add_argument("--min-hits", type=positive, default=4)
    parser.add_argument("--max-files", type=positive, help="process only the first N eligible files")
    parser.add_argument("--max-events", type=positive, help="total event limit for a quick test; uses one worker")
    parser.add_argument("--settle-seconds", type=positive, default=30)
    args = parser.parse_args()
    if args.host.startswith('-'):
        parser.error("invalid host")
    if not math.isfinite(args.edep) or args.edep < 0 or not math.isfinite(args.window) or args.window <= 0:
        parser.error("edep must be finite and >= 0; window must be finite and > 0")
    if args.jobs > 8:
        parser.error("at most 8 workers are supported")
    for executable in ("ssh", "scp", "root"):
        if not shutil.which(executable):
            parser.error(f"{executable} is not in PATH")
    if args.resume:
        out = args.resume.expanduser().resolve()
        cfg = json.loads((out / "job.json").read_text())
        if cfg["run"] != args.run:
            parser.error("resume directory belongs to a different run")
    else:
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        out = (args.output_dir or HERE / f"run{args.run}" / f"deltaT_{timestamp}").expanduser().resolve()
        out.mkdir(parents=True, exist_ok=False)
        cfg = {key: value for key, value in vars(args).items()
               if key not in ("output_dir", "resume")}
        if cfg["max_events"]:
            cfg["jobs"] = 1
        for name in FILES:
            shutil.copy2(ASSETS / name, out / name)
        shutil.copy2(__file__, out / "run_deltaT.py")
        remote = subprocess.check_output(["ssh", args.host,
                  f"mkdir -p /scratch/mu2e/vrusu && mktemp -d /scratch/mu2e/vrusu/deltaT_{args.run}.XXXXXX"], text=True).strip()
        if not re.fullmatch(r"/scratch/mu2e/vrusu/deltaT_\d+\.[A-Za-z0-9]+", remote):
            raise RuntimeError("Unexpected remote directory response: " + remote)
        cfg["remote"] = remote
        save_json(out / "job.json", cfg)
        subprocess.run(["scp", "-q", *[str(out / n) for n in (*FILES, "job.json", "run_deltaT.py")],
                        f"{args.host}:{remote}/"], check=True)
        # The detached wrapper records failure even if environment setup fails.
        launch = ("#!/bin/bash\nset -e\n"
                  f"job_dir={shlex.quote(remote)}\n"
                  "trap 'rc=$?; echo $rc > \"$job_dir/exit_status.txt\"' EXIT\n"
                  f"cd {shlex.quote(cfg['daq_dir'])}\n"
                  f"source setup_daq.sh {shlex.quote(cfg['environment'])} > \"$job_dir/setup.log\" 2>&1\n"
                  "cd \"$job_dir\"\n"
                  'export FHICL_FILE_PATH="$job_dir:$FHICL_FILE_PATH"\n'
                  'export MU2E_SEARCH_PATH="$job_dir:${MU2E_SEARCH_PATH:-}"\n'
                  "python3 -u run_deltaT.py --remote-worker\n")
        (out / "launch.sh").write_text(launch)
        subprocess.run(["scp", "-q", str(out / "launch.sh"), f"{args.host}:{remote}/"], check=True)
        subprocess.run(["ssh", args.host,
                        f"cd {shlex.quote(remote)} && nohup bash launch.sh > launcher.log 2>&1 < /dev/null &"], check=True)
    host, remote = cfg["host"], cfg["remote"]
    print(f"Output: {out}\nRemote job: {host}:{remote}", flush=True)
    print(f"Resume: python3 {shlex.quote(str(HERE / 'run_deltaT.py'))} {args.run} --resume {shlex.quote(str(out))}", flush=True)
    last = None
    while True:
        status = subprocess.check_output(["ssh", host,
            f"cd {shlex.quote(remote)} && if test -f exit_status.txt; then cat exit_status.txt; "
            "elif test -f status.json; then cat status.json; else echo starting; fi"], text=True).strip()
        if status != last:
            print(status, flush=True)
            last = status
        if re.fullmatch(r"\d+", status):
            if int(status) != 0:
                diagnostic = subprocess.check_output(["ssh", host,
                    f"cd {shlex.quote(remote)} && tail -n 30 launcher.log setup.log"], text=True)
                raise RuntimeError(f"Remote job failed ({status}). Logs remain at {host}:{remote}\n{diagnostic}")
            break
        time.sleep(15)
    result = json.loads(subprocess.check_output(["ssh", host,
                        f"cat {shlex.quote(remote + '/result.json')}"], text=True))
    print(f"Copying ntuple, clusters and logs ({result['events']} events).", flush=True)
    for name in result["artifacts"] + ["result.json", "exit_status.txt"]:
        if Path(name).name != name or not re.fullmatch(r"[A-Za-z0-9_.-]+", name):
            raise RuntimeError("Invalid artifact name")
        partial = out / (name + ".partial")
        subprocess.run(["scp", "-q", f"{host}:{remote}/{name}", str(partial)], check=True)
        partial.replace(out / name)
    prefix = "plane_to_plane_deltaT_fits_labeled"
    expression = ('plot_cluster_timep_consecutive_plane_fits.C('
                  f'{root_literal(f"run{args.run}_time_clusters.root")},'
                  f'{root_literal(prefix)},0,35,200,-1000,1000,25)')
    print("Making labeled plane-to-plane ΔT plots.", flush=True)
    for suffix in (".png", ".csv"):
        (out / (prefix + suffix)).unlink(missing_ok=True)
    run_logged(["root", "-l", "-b", "-q", expression], out / "plotting.log", cwd=out)
    if not (out / f"{prefix}.png").is_file() or not (out / f"{prefix}.csv").is_file():
        raise RuntimeError(f"Plot output missing; see {out / 'plotting.log'}")
    print(f"Done: {out / (prefix + '.png')}\nFit values: {out / (prefix + '.csv')}", flush=True)


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--remote-worker"]:
            remote_job()
        else:
            main()
    except KeyboardInterrupt:
        print("\nRemote work is retained. Use the printed --resume command to continue.", file=sys.stderr)
        sys.exit(130)
    except Exception as error:
        print(f"ERROR: {error}", file=sys.stderr)
        sys.exit(1)
