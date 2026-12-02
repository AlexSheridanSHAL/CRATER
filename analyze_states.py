#!/usr/bin/env python3
import os
import sys
import glob
import json
from collections import defaultdict


def get_latest_run(work_dir="work"):
    runs = [d for d in glob.glob(os.path.join(work_dir, "*")) if os.path.isdir(d)]
    if not runs:
        print(f"Error: No simulation runs found in '{work_dir}/'.")
        sys.exit(1)
    return max(runs, key=os.path.getmtime)


def format_ts(ts_str):
    if len(ts_str) == 15 and "_" in ts_str:
        d, t = ts_str.split("_")
        return f"{d[:4]}-{d[4:6]}-{d[6:8]} {t[:2]}:{t[2:4]}:{t[4:6]}"
    return ts_str


def find_ground_stations(run_dir):
    candidates = glob.glob(os.path.join(run_dir, "**", "*.json"), recursive=True)
    for c in candidates:
        if "CapacityPlanning" in c or "topology_ncc" in c:
            continue
        try:
            with open(c, "r", encoding="utf-8") as f:
                data = json.load(f)
            if "scenario" in data and "access_ground_stations" in data["scenario"]:
                return data["scenario"]["access_ground_stations"]
        except Exception:
            continue

    run_name = os.path.basename(run_dir)
    for sc_file in glob.glob(os.path.join("config", "files", "scenarios", "*.json")):
        base = os.path.splitext(os.path.basename(sc_file))[0]
        if run_name.startswith(base):
            try:
                with open(sc_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                sc = data.get("scenario", data)
                if "access_ground_stations" in sc:
                    return sc["access_ground_stations"]
            except Exception:
                pass

    return ["Amsterdam", "Oberpfaffenhofen"]


def get_first_nodepos_ts(onu_dir):
    """Find the earliest timestamp among all nodePos_* files in onudron/."""
    files = glob.glob(os.path.join(onu_dir, "nodePos_*"))
    timestamps = []
    for fpath in files:
        base = os.path.basename(fpath).replace("nodePos_", "")
        for ext in (".txt", ".csv"):
            if base.endswith(ext):
                base = base[: -len(ext)]
        if len(base) == 15 and "_" in base:
            timestamps.append(base)
    return min(timestamps) if timestamps else None


def get_gs_encounters(p2p_folder, ground_stations):
    """Find all discrete (timestamp, satellite) encounters per ground station from p2p_*.txt files."""
    files = sorted(glob.glob(os.path.join(p2p_folder, "p2p_*.txt")))
    gs_encounters = defaultdict(list)

    for fpath in files:
        ts = os.path.basename(fpath).replace("p2p_", "").replace(".txt", "")
        seen_pairs = set()

        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "," not in line or line.strip().startswith("Id"):
                    continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 3:
                    continue

                node_a = parts[1].rsplit("_d", 1)[0]
                node_b = parts[2].rsplit("_d", 1)[0]

                is_gs_a = any(gs in node_a for gs in ground_stations)
                is_gs_b = any(gs in node_b for gs in ground_stations)

                if is_gs_a or is_gs_b:
                    gs_name = node_a if is_gs_a else node_b
                    sat_name = node_b if is_gs_a else node_a
                    pair_key = (gs_name, sat_name)

                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        gs_encounters[gs_name].append((ts, sat_name))

    return gs_encounters


def parse_nodepos_file(onu_dir, ts):
    """Read nodePos_<ts>[.txt|.csv] and return {node_name: (x, y, z, vx, vy, vz)}."""
    candidates = [
        os.path.join(onu_dir, f"nodePos_{ts}.txt"),
        os.path.join(onu_dir, f"nodePos_{ts}"),
        os.path.join(onu_dir, f"nodePos_{ts}.csv"),
    ]
    fpath = next((p for p in candidates if os.path.exists(p)), None)
    if not fpath:
        return {}

    nodes = {}
    with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            if "," not in line or line.strip().startswith("Id"):
                continue
            parts = [p.strip() for p in line.split(",")]
            if len(parts) < 8:
                continue
            name = parts[1]
            try:
                x, y, z = float(parts[2]), float(parts[3]), float(parts[4])
                vx, vy, vz = float(parts[5]), float(parts[6]), float(parts[7])
                nodes[name] = (x, y, z, vx, vy, vz)
            except ValueError:
                continue
    return nodes


def print_state_table(rows):
    header = (
        f"  {'Time UTC':<19} | {'Node / Satellite Name':<25} | "
        f"{'X_m':>13} | {'Y_m':>13} | {'Z_m':>13} | "
        f"{'Vx [m/s]':>11} | {'Vy [m/s]':>11} | {'Vz [m/s]':>11}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))

    for ts, name, state in rows:
        if state:
            x, y, z, vx, vy, vz = state
            print(
                f"  {format_ts(ts):<19} | {name:<25} | "
                f"{x:>13.4e} | {y:>13.4e} | {z:>13.4e} | "
                f"{vx:>11.4e} | {vy:>11.4e} | {vz:>11.4e}"
            )
        else:
            print(
                f"  {format_ts(ts):<19} | {name:<25} | "
                f"{'N/A':>13} | {'N/A':>13} | {'N/A':>13} | "
                f"{'N/A':>11} | {'N/A':>11} | {'N/A':>11}"
            )


def main():
    run_dir = sys.argv[1] if len(sys.argv) > 1 else get_latest_run()
    if not os.path.exists(run_dir):
        print(f"Error: Directory '{run_dir}' does not exist.")
        sys.exit(1)

    onu_dir = os.path.join(run_dir, "onudron")
    if not os.path.exists(onu_dir):
        print(f"Error: '{onu_dir}' does not exist.")
        sys.exit(1)

    gs_list = find_ground_stations(run_dir)
    first_ts = get_first_nodepos_ts(onu_dir)
    gs_encounters = get_gs_encounters(onu_dir, gs_list)

    needed_ts = {ts for gs in gs_list for ts, _ in gs_encounters.get(gs, [])}
    if first_ts:
        needed_ts.add(first_ts)

    pos_cache = {ts: parse_nodepos_file(onu_dir, ts) for ts in sorted(needed_ts)}

    print("=" * 124)
    print(f" SATELLITE STATE VECTORS: {os.path.basename(run_dir)}")
    print("=" * 124)

    # 1. INITIAL SIMULATION POSITIONS (e.g., 08:00:00 UTC)
    if first_ts and first_ts in pos_cache:
        initial_nodes = pos_cache[first_ts]
        sat_names = [n for n in initial_nodes if not any(gs in n for gs in gs_list)]
        print(f"\n[INITIAL SIMULATION EPOCH: {format_ts(first_ts)} UTC] ({len(sat_names)} Satellites)")
        init_rows = [(first_ts, sat, initial_nodes[sat]) for sat in sat_names]
        print_state_table(init_rows)

    # 2. DISCRETE GROUND STATION ENCOUNTERS
    for gs in gs_list:
        encounters = sorted(set(gs_encounters.get(gs, [])), key=lambda x: (x[0], x[1]))
        print(f"\n[ENCOUNTERS — Ground Station: {gs}] ({len(encounters)} discrete encounter steps)")

        if not encounters:
            print("  No encounters found.")
            continue

        enc_rows = [(ts, sat, pos_cache.get(ts, {}).get(sat)) for ts, sat in encounters]
        print_state_table(enc_rows)

    print("\n" + "=" * 124)


if __name__ == "__main__":
    main()
