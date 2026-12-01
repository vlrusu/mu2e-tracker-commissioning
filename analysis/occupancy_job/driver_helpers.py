from pathlib import Path
import csv,re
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


