#!/usr/bin/env python3
"""Read start/stop times from the same PostgreSQL records as the OTS Run Log.

Python >= 3.9 and psycopg2 are required (already available on mu2e-dl-01).
Uses db_setup_ots.sh beside this file, if present, otherwise the existing
OTSDAQ_RUNINFO_DATABASE* environment. No database or hardware writes.
Start = first type_id 5; Stop = first type_id 1, matching DBRunInfo's Run Log.
"""

import argparse
from datetime import timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo


def database_environment(setup):
    if setup is None:
        return os.environ
    if not setup.is_file():
        raise ValueError("Database setup file does not exist: {}".format(setup))
    # Capture only Run Info settings in memory; never print credentials.
    export = (
        "import json,os; print(json.dumps({k:v for k,v in os.environ.items() "
        "if k.startswith('OTSDAQ_RUNINFO_DATABASE')}))"
    )
    try:
        result = subprocess.run(
            ["bash", "-c", 'set +x; source "$1" >/dev/null || exit; '
             'exec "$2" -c "$3"', "ots-run-times", str(setup.resolve()),
             sys.executable, export],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, timeout=15, check=True,
        )
        return json.loads(result.stdout)
    except (subprocess.SubprocessError, json.JSONDecodeError) as exc:
        raise ValueError("Could not load database settings from {}".format(setup)) from exc


def read_times(run, env):
    try:
        import psycopg2
        from psycopg2 import sql
    except ImportError as exc:
        raise ValueError("psycopg2 is required; use the ots-trk Python environment") from exc

    required = ("OTSDAQ_RUNINFO_DATABASE_HOST", "OTSDAQ_RUNINFO_DATABASE_USER",
                "OTSDAQ_RUNINFO_DATABASE_SCHEMA")
    if any(not env.get(key) for key in required):
        raise ValueError("Missing OTS Run Info settings. Source db_setup_ots.sh "
                         "first or use --setup /path/to/db_setup_ots.sh")
    params = {key: env["OTSDAQ_RUNINFO_DATABASE" + suffix]
              for key, suffix in (("dbname", ""), ("host", "_HOST"),
                                  ("port", "_PORT"), ("user", "_USER"),
                                  ("password", "_PWD"))
              if env.get("OTSDAQ_RUNINFO_DATABASE" + suffix)}
    params.setdefault("dbname", "run_info")
    try:
        conn = psycopg2.connect(
            **params, connect_timeout=10,
            options="-c default_transaction_read_only=on "
                    "-c statement_timeout=10000 -c timezone=UTC",
        )
    except psycopg2.Error as exc:
        raise ValueError("Cannot connect to the OTS Run Info database; "
                         "check database access and setup settings") from exc
    try:
        conn.set_session(readonly=True)
        with conn.cursor() as cursor:
            cursor.execute(sql.SQL("""
                SELECT min(t.transition_time) FILTER (WHERE t.type_id = 5),
                       min(t.transition_time) FILTER (WHERE t.type_id = 1)
                FROM {schema}.run r
                LEFT JOIN {schema}.run_transition t USING (run_number)
                WHERE r.run_number = %s
                GROUP BY r.run_number
            """).format(schema=sql.Identifier(env["OTSDAQ_RUNINFO_DATABASE_SCHEMA"])),
                (run,))
            row = cursor.fetchone()
        if row is None:
            raise ValueError("Run {} was not found in the OTS Run Info database".format(run))
        return row
    except psycopg2.Error as exc:
        raise ValueError("OTS Run Info query failed; check database schema and permissions") from exc
    finally:
        conn.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=int, help="OTS run number")
    parser.add_argument("--utc", action="store_true", help="print UTC instead of Central time")
    parser.add_argument("--json", action="store_true", help="output JSON with ISO8601 times")
    adjacent_setup = Path(__file__).resolve().with_name("db_setup_ots.sh")
    parser.add_argument("--setup", type=Path,
                        default=adjacent_setup if adjacent_setup.is_file() else None,
                        help="database setup script (default: db_setup_ots.sh beside this file)")
    args = parser.parse_args()
    if args.run <= 0:
        parser.error("run must be a positive integer")
    try:
        start, stop = read_times(args.run, database_environment(args.setup))
        zone = timezone.utc if args.utc else ZoneInfo("America/Chicago")
        if args.json:
            print(json.dumps({"run": args.run,
                              "start": start.astimezone(zone).isoformat() if start else None,
                              "stop": stop.astimezone(zone).isoformat() if stop else None}))
        else:
            print("Run:   {}".format(args.run))
            for label, stamp in (("Start", start), ("Stop", stop)):
                value = (stamp.astimezone(zone).strftime("%Y-%m-%d %H:%M:%S %Z (%z)")
                         if stamp else "not recorded")
                print("{:<7}{}".format(label + ":", value))
        return 0
    except (ValueError, OSError) as exc:
        print("Error: {}".format(exc), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
