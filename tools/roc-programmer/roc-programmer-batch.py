#!/usr/bin/env python3
"""Sequential ROC upload, quick verification or activation per DTC; concurrent across DTCs."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time


def parse_exclusions(value):
    targets = set()
    for entry in value.split(","):
        entry = entry.strip()
        if not re.fullmatch(r"[01][0-5]", entry):
            raise argparse.ArgumentTypeError(
                "--exclude expects comma-separated DTC/link pairs: 00..05 or 10..15 (example: 00,10)")
        target = (int(entry[0]), int(entry[1]))
        if target in targets:
            raise argparse.ArgumentTypeError("Duplicate --exclude entry: " + entry)
        targets.add(target)
    return frozenset(targets)


def parse_status(output):
    """Accept exactly one complete six-link status table; ignore library logs."""
    lines = output.splitlines()
    headers = [i for i, line in enumerate(lines)
               if line.split() == ["Link", "Enabled", "Locked"]]
    if len(headers) != 1:
        raise ValueError("Missing or ambiguous link-status table")
    rows = {}
    for line in lines[headers[0] + 1:headers[0] + 7]:
        match = re.fullmatch(r"\s*([0-5])\s+(yes|no)\s+(yes|no)\s*", line)
        if not match or int(match[1]) in rows:
            raise ValueError("Malformed or duplicate link-status row")
        rows[int(match[1])] = (match[2] == "yes", match[3] == "yes")
    if set(rows) != set(range(6)):
        raise ValueError("Incomplete link-status table")
    return rows


def parse_directory(output):
    """Extract every directory address; never accept a partial or ambiguous table."""
    lines = output.splitlines()
    headers = [i for i, line in enumerate(lines)
               if line.split() == ["Index", "Flash", "address", "State"]]
    if len(headers) != 1:
        raise ValueError("Missing or ambiguous SPI directory table")
    addresses = []
    for index, line in enumerate(lines[headers[0] + 1:headers[0] + 17]):
        match = re.fullmatch(r"\s*(\d+)\s+0x([0-9a-fA-F]{8})\s+(erased|stored address)\s*", line)
        if not match or int(match[1]) != index:
            raise ValueError("Malformed or out-of-order SPI directory slot {}".format(index))
        address = int(match[2], 16)
        if (address == 0xffffffff) != (match[3] == "erased"):
            raise ValueError("Inconsistent SPI directory state at slot {}".format(index))
        addresses.append(address)
    if len(addresses) != 16:
        raise ValueError("Incomplete SPI directory: expected 16 slots")
    return tuple(addresses)


def compare_directories(directories):
    """Compare the complete 16-slot directory across the entire selected batch."""
    if not directories:
        return []
    reference = min(directories)
    errors = []
    for target in sorted(directories):
        for slot, (expected, actual) in enumerate(zip(directories[reference], directories[target])):
            if actual != expected:
                errors.append("SPI directory mismatch: DTC {} link {} slot {} = 0x{:08x}; "
                              "DTC {} link {} = 0x{:08x}".format(
                                  *target, slot, actual, *reference, expected))
    return errors


class ChildCommandError(RuntimeError):
    def __init__(self, returncode, action, path):
        self.returncode = returncode
        super().__init__("Exit {} from {}; log: {}".format(returncode, action, path))


class Runner:
    def __init__(self, args, log_dir):
        self.args = args
        self.log_dir = log_dir
        self.stop = threading.Event()
        self.abort = threading.Event()
        self.guard = threading.Lock()
        self.states = {}
        self.warnings = []
        self.skipped = {}

    def update(self, card, **values):
        with self.guard:
            self.states.setdefault(card, {}).update(values)

    def command(self, card, link, execute=False):
        return [str(self.args.programmer), self.args.command, "--pcie", str(card),
                "--link", str(link), "--catalog", str(self.args.catalog),
                "--version", self.args.version, "--no-reset-dtc", "--execute" if execute else "--dry-run"
                ] + (["--no-wait"] if self.args.command == "activate" else [])

    def run_logged(self, command, filename, timeout=None):
        path = self.log_dir / filename
        # A separate session keeps terminal Ctrl-C from interrupting a flash write.
        # The wrapper instead stops scheduling and waits for active children.
        with path.open("w") as stream:
            stream.write("$ " + shlex.join(command) + "\n")
            stream.flush()
            try:
                result = subprocess.run(command, stdout=stream, stderr=subprocess.STDOUT,
                                        start_new_session=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                raise RuntimeError("Preflight command timed out; log: " + str(path))
        if result.returncode:
            raise ChildCommandError(result.returncode, command[1], path)
        return path

    def preflight(self, card):
        path = self.run_logged([str(self.args.programmer), "status", "--pcie", str(card),
                                "--execute"] + (["--reset-dtc"] if self.args.reset_dtc else []),
                               "dtc{}-status.log".format(card))
        rows = parse_status(path.read_text(errors="replace"))
        enabled = sum(on for on, locked in rows.values())
        selected = [link for link in range(6) if (card, link) not in self.args.exclude]
        locked = sum(locked for on, locked in rows.values())
        self.update(card, total=len(selected), done=0, message="ready", started=time.monotonic())
        # Backend validates catalog/version/files without opening the DTC.
        if selected:
            self.run_logged(self.command(card, selected[0]),
                            "dtc{}-preview.log".format(card), timeout=60)
        return selected, locked, enabled

    def read_directories(self, card, links):
        directories = {}
        for link in links:
            if self.stop.is_set():
                break
            print("Preflight: reading SPI directory DTC {} link {}".format(card, link), flush=True)
            try:
                path = self.run_logged([str(self.args.programmer), "read-directory", "--pcie", str(card),
                                        "--link", str(link), "--no-reset-dtc", "--execute"],
                                       "dtc{}-link{}-directory.log".format(card, link))
            except ChildCommandError as exc:
                # Only a completed, unsuccessful read disqualifies an individual ROC.
                # Launch errors, signals and invalid successful output remain fatal.
                if exc.returncode <= 0 or exc.returncode in (2, 126, 127) or exc.returncode >= 128:
                    raise
                with self.guard:
                    self.skipped[card, link] = str(exc)
                print("WARNING: DTC {} link {} skipped: directory unreadable; {}".format(
                    card, link, exc), flush=True)
                continue
            try:
                directories[card, link] = parse_directory(path.read_text(errors="replace"))
            except ValueError as exc:
                raise ValueError("{}; log: {}".format(exc, path)) from exc
        return directories

    def worker(self, card, links):
        if self.args.command == "activate":
            return self.activate_worker(card, links)
        try:
            for link in links:
                if self.stop.is_set() or self.abort.is_set():
                    self.update(card, message="STOPPED before next ROC")
                    return False
                self.update(card, message="{} link {}".format(self.args.command, link))
                self.run_logged(self.command(card, link, execute=True),
                                "dtc{}-link{}-{}.log".format(card, link, self.args.command))
                with self.guard:
                    self.states[card]["done"] += 1
            self.update(card, message="complete" if links else "skipped: no readable non-excluded links")
            return True
        except Exception as exc:
            self.abort.set()
            self.update(card, message="FAILED: " + str(exc))
            return False

    def activate_worker(self, card, links):
        failures = 0
        for link in links:
            if self.stop.is_set():
                self.update(card, message="STOPPED before next ROC; activation unverified")
                return False
            self.update(card, message="activate link {} (no wait)".format(link))
            try:
                self.run_logged(self.command(card, link, execute=True),
                                "dtc{}-link{}-activate.log".format(card, link))
            except Exception as exc:
                # A failed child may have failed before sending or during transmission.
                # Do not retry this ROC or prevent other selected ROCs being attempted.
                failures += 1
                warning = "DTC {} link {}: activation request not confirmed; {}; not retried".format(
                    card, link, exc)
            else:
                warning = "DTC {} link {}: request sent; activation completion unverified".format(card, link)
            with self.guard:
                self.warnings.append(warning)
                self.states[card]["done"] += 1
            self.update(card, message="{} request error(s); completion unverified".format(failures))
        self.update(card, message=("all requests attempted; {} error(s); activation unverified".format(failures)
                                   if links else "skipped: no readable non-excluded links"))
        return failures == 0

    def display(self):
        with self.guard:
            states = {card: dict(state) for card, state in self.states.items()}
        parts = []
        for card, state in sorted(states.items()):
            done, total = state["done"], state["total"]
            filled = int(20 * done / total) if total else 0
            elapsed = int(time.monotonic() - state["started"])
            parts.append("DTC {} [{}{}] {}/{} ROCs{} | {} | {}m{:02d}s".format(
                card, "#" * filled, "-" * (20 - filled), done, total,
                " attempted" if self.args.command == "activate" else "",
                state["message"], elapsed // 60, elapsed % 60))
        return "\n".join(parts)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("upload", "quickverify", "activate"))
    parser.add_argument("--pcie", "--dtc", type=int, choices=(0, 1),
                        help="local DTC index; omitted means both cards in parallel")
    parser.add_argument("--exclude", type=parse_exclusions, default=frozenset(),
                        help="skip DTC/link pairs, e.g. 00,10, during discovery and operations")
    parser.add_argument("--catalog", type=Path, required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--programmer", type=Path,
                        default=Path(__file__).resolve().parent / "build" / "roc-programmer")
    parser.add_argument("--log-dir", type=Path, default=Path("batch-logs"))
    reset = parser.add_mutually_exclusive_group()
    reset.add_argument("--reset-dtc", dest="reset_dtc", action="store_true",
                       help="reset each selected DTC once before preflight (default for upload/activate)")
    reset.add_argument("--no-reset-dtc", dest="reset_dtc", action="store_false",
                       help="skip initial DTC resets")
    parser.set_defaults(reset_dtc=None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--execute", action="store_true")
    mode.add_argument("--check-only", action="store_true",
                      help="check links, SPI directories and previews; default upload/activate reset still applies")
    mode.add_argument("--dry-run", action="store_true", help="default: no hardware access")
    args = parser.parse_args(argv)
    if args.reset_dtc is None:
        args.reset_dtc = args.command in ("upload", "activate")
    args.catalog = args.catalog.resolve()
    args.programmer = args.programmer.resolve()
    cards = [args.pcie] if args.pcie is not None else [0, 1]
    print("host={} DTCs={} command={} version={}".format(
        socket.gethostname(), ",".join(map(str, cards)), args.command, args.version), flush=True)
    print("Initial DTC Soft Reset: " + ("once per selected card before preflight (all six links affected)"
          if args.reset_dtc else "skipped"), flush=True)
    if args.exclude:
        print("Excluded ROC targets: " + ", ".join(
            "DTC {} link {}{}".format(card, link, " (outside selected DTCs)" if card not in cards else "")
            for card, link in sorted(args.exclude)), flush=True)
    if not args.execute and not args.check_only:
        print("PREVIEW ONLY: no hardware access. For each DTC, read status for diagnostics, then "
              "try read-directory on every non-excluded link 0-5 regardless of enabled/locked flags. "
              "Preparation may enable links. Select successful reads and report unreadable links as skipped. "
              "Compare all 16 SPI directory slots across readable ROCs before processing in ascending order.")
        print("Both DTCs must pass preflight before any programming; one worker per DTC.")
        for card in cards:
            print(shlex.join([str(args.programmer), "status", "--pcie", str(card), "--execute"]
                             + (["--reset-dtc"] if args.reset_dtc else [])))
            print(shlex.join([str(args.programmer), "read-directory", "--pcie", str(card),
                              "--link", "<nonexcluded-link-0..5>", "--no-reset-dtc", "--execute"]))
            print(shlex.join([str(args.programmer), args.command, "--pcie", str(card),
                              "--link", "<readable-nonexcluded-link>", "--catalog", str(args.catalog),
                              "--version", args.version, "--no-reset-dtc", "--execute"]
                             + (["--no-wait"] if args.command == "activate" else [])))
        if args.command == "activate":
            print("Send one request per ROC without waiting for recovery; warn and continue after request errors. "
                  "Activation completion remains unverified. Request errors produce a nonzero exit at the end.")
        if args.command == "quickverify":
            print("Compare first and last 128 KiB per enabled image; files <=256 KiB are compared fully once. "
                  "Larger images have an unchecked middle. No image writes.")
        print("Use --check-only for live preflight (reset policy, link setup/flash-unprotect side effects); --execute to run.")
        return 0
    if not args.programmer.is_file() or not os.access(args.programmer, os.X_OK):
        parser.error("Programmer is missing or not executable: " + str(args.programmer))
    if not args.catalog.is_file():
        parser.error("Catalog is missing: " + str(args.catalog))
    if args.reset_dtc:
        print("[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]\n"
              "Resetting each selected DTC once before status/preflight, including with --check-only. "
              "All six links are affected, including excluded links; reset runs even if no ROCs are selected. "
              "DAQ must be stopped and DTC access exclusive. State/counters may be cleared; "
              "readout configuration is not restored automatically.")
    else:
        print("[READ-ONLY] Checking DTC link status; DAQ must be stopped and DTC access exclusive.")
    print("[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]\n"
          "Directory discovery probes every non-excluded link 0-5, may enable TX/RX and unprotect flash; "
          "changes persist. It does not erase or program images.")
    if args.execute:
        print("[FLASHES FIRMWARE / CHANGES REGISTERS] [AFFECTS DAQ OR DATA TAKING]\n"
              "Readable, non-excluded ROCs will be processed; setup changes persist. No automatic rollback.")
        if args.command == "activate":
            print("WARNING: activation sends once per ROC without waiting for recovery/status. "
                  "Request errors will not stop remaining links; completion is unverified. "
                  "Configure through ots/MIDAS and inspect firmware afterward.")
        if args.command == "quickverify":
            print("Quick verification compares first and last 128 KiB per enabled image "
                  "(whole file if <=256 KiB); the middle of larger files is unchecked. No image writes.")
    args.log_dir.mkdir(parents=True, exist_ok=True)
    log_dir = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=args.log_dir)).resolve()
    print("Logs: " + str(log_dir), flush=True)
    runner = Runner(args, log_dir)
    old_handler = signal.getsignal(signal.SIGINT)
    old_term_handler = signal.getsignal(signal.SIGTERM)

    def stop_after_current(signum, frame):
        runner.stop.set()
        print("\nStop requested: waiting for active operations; no further ROCs will start.", flush=True)

    signal.signal(signal.SIGINT, stop_after_current)
    signal.signal(signal.SIGTERM, stop_after_current)
    try:
        targets, errors = {}, []
        with ThreadPoolExecutor(max_workers=len(cards)) as pool:
            checks = {card: pool.submit(runner.preflight, card) for card in cards}
            for card, future in checks.items():
                try:
                    links, locked, enabled_count = future.result()
                    targets[card] = links
                    print("DTC {}: enabled={} locked={} probing={} (status flags are diagnostic only)".format(
                        card, enabled_count, locked, ",".join(map(str, links)) or "none"), flush=True)
                except Exception as exc:
                    errors.append("DTC {}: {}".format(card, exc))
            if errors:
                for error in errors:
                    print("ERROR: " + error, file=sys.stderr)
                print("Preflight failed: no upload, quick verification or activation was started.")
                return 1
            if runner.stop.is_set():
                return 130
            directories = {}
            reads = {card: pool.submit(runner.read_directories, card, targets[card]) for card in cards}
            for card, future in reads.items():
                try:
                    directories.update(future.result())
                except Exception as exc:
                    errors.append("DTC {} directory check: {}".format(card, exc))
            if runner.stop.is_set():
                return 130
            candidate_count = sum(len(links) for links in targets.values())
            for card in cards:
                targets[card] = sorted(link for c, link in directories if c == card)
                runner.update(card, total=len(targets[card]), done=0, message="ready")
                skipped = sorted(link for c, link in runner.skipped if c == card)
                print("DTC {}: readable={} selected={} skipped={}".format(
                    card, len(targets[card]), ",".join(map(str, targets[card])) or "none",
                    ",".join(map(str, skipped)) or "none"), flush=True)
            if candidate_count and not directories:
                errors.append("No readable ROCs found on the selected DTC(s)")
            errors.extend(compare_directories(directories))
            if errors:
                for error in errors:
                    print("ERROR: " + error, file=sys.stderr)
                print("Preflight failed: no upload, quick verification or activation was started.")
                return 1
            print("SPI directories: {} ROC(s) checked, all 16 slots identical{}.".format(
                len(directories), " (no ROCs selected)" if not directories else
                " (one ROC; no peer to compare)" if len(directories) == 1 else ""), flush=True)
            if args.check_only:
                print("Preflight passed; no upload, quick verification or activation was started.")
                return 0
            futures = [pool.submit(runner.worker, card, targets[card]) for card in cards]
            tty = sys.stdout.isatty()
            previous_lines, last_print = 0, 0.0
            while True:
                finished = all(future.done() for future in futures)
                now = time.monotonic()
                if tty or finished or now - last_print >= 10:
                    if tty and previous_lines:
                        print("\033[{}A\033[J".format(previous_lines), end="")
                    output = runner.display()
                    print(output, flush=True)
                    previous_lines = len(output.splitlines())
                    last_print = now
                if finished:
                    break
                time.sleep(0.25)
            success = all(future.result() for future in futures)
            for warning in sorted(runner.warnings):
                print("WARNING: " + warning)
            if args.command == "activate" and runner.warnings:
                print("Activation results are unverified. Allow ROCs to reload, configure through ots/MIDAS, "
                      "then check firmware with info before data taking.")
            print("Logs: " + str(log_dir))
            return 130 if runner.stop.is_set() else (0 if success else 1)
    finally:
        if runner.skipped:
            print("Skipped unreadable ROCs (not processed):")
            for (card, link), reason in sorted(runner.skipped.items()):
                print("  DTC {} link {}: {}".format(card, link, reason))
        signal.signal(signal.SIGINT, old_handler)
        signal.signal(signal.SIGTERM, old_term_handler)


if __name__ == "__main__":
    sys.exit(main())
