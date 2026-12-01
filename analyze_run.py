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

def find_scenario_config(run_dir):
    candidates = glob.glob(os.path.join(run_dir, "**", "*.json"), recursive=True)
    for c in candidates:
        if "CapacityPlanning" in c or "topology_ncc" in c:
            continue
        try:
            with open(c, "r", encoding="utf-8") as f:
                data = json.load(f)
            if "scenario" in data and "constellations" in data["scenario"]:
                return data["scenario"]
        except Exception:
            continue

    run_name = os.path.basename(run_dir)
    for sc_file in glob.glob(os.path.join("config", "files", "scenarios", "*.json")):
        base = os.path.splitext(os.path.basename(sc_file))[0]
        if run_name.startswith(base):
            try:
                with open(sc_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return data.get("scenario", data)
            except Exception:
                pass
    return None

def print_scenario_header(run_dir):
    print("=" * 88)
    print(f" HYDRON SIMULATION ANALYSIS: {os.path.basename(run_dir)}")
    print("=" * 88)

    sc = find_scenario_config(run_dir)
    if not sc:
        print("[Scenario Config] Could not locate scenario JSON metadata.")
        return ["Amsterdam", "Oberpfaffenhofen"]

    print("[1. SCENARIO & ORBIT PARAMETERS]")
    print(f"  Scenario Name   : {sc.get('name', 'N/A')}")
    print(f"  Time Window     : {sc.get('start', 'N/A')}  -->  {sc.get('end', 'N/A')} (Step: {sc.get('time_stepping', 'N/A')}s)")

    for c in sc.get("constellations", []):
        print(f"  Constellation   : {c.get('name')} ({c.get('variant')})")
        print(f"    - Orbit       : Alt = {c.get('altitude')} km | Inc = {c.get('inclination')}° | RAAN = {c.get('raanFirstPlane')}° | LTAN = {c.get('ltanHours')}h")
        print(f"    - Structure   : {c.get('totalSatellites')} Sats across {c.get('geometryPlanes')} Plane(s) | Phasing = {c.get('phasing')}")
        terms = c.get("sat", {}).get("payload", {}).get("terminal_list", [])
        if terms:
            t0 = terms[0]
            orient = t0.get("orientation", {})
            print(f"    - Terminals   : {len(terms)}x {t0.get('type')} | Dir: {orient.get('direction')} | MinCone: {orient.get('minElevationCone')}°")

    gs_list = sc.get("access_ground_stations", ["Amsterdam", "Oberpfaffenhofen"])
    print(f"  Ground Stations : {', '.join(gs_list)}")

    demands = sc.get("demands", {}).get("demands", [])
    for idx, d in enumerate(demands, 1):
        print(f"  Demand #{idx}       : {d.get('source')} --> {d.get('destination')} @ {d.get('capacity')} Gbps")

    return gs_list

def parse_p2p_folder(folder_path, ground_stations, has_budget=False):
    files = sorted(glob.glob(os.path.join(folder_path, "p2p_*.txt")))
    gs_contacts = defaultdict(list)
    isl_steps = 0
    total_isl_pairs = 0

    for fpath in files:
        ts = os.path.basename(fpath).replace("p2p_", "").replace(".txt", "")
        seen_pairs = set()
        step_has_isl = False

        with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                if "," not in line or line.strip().startswith("Id"):
                    continue
                parts = [p.strip() for p in line.split(",")]
                if len(parts) < 10:
                    continue

                port_a, port_b = parts[1], parts[2]
                node_a = port_a.rsplit("_d", 1)[0]
                node_b = port_b.rsplit("_d", 1)[0]

                is_gs_a = any(gs in node_a for gs in ground_stations)
                is_gs_b = any(gs in node_b for gs in ground_stations)

                if is_gs_a or is_gs_b:
                    gs_name = node_a if is_gs_a else node_b
                    sat_name = node_b if is_gs_a else node_a
                    pair_key = (gs_name, sat_name)

                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        dura = float(parts[3])
                        dist_km = float(parts[4]) / 1000.0
                        el_a, el_b = parts[5], parts[7]
                        margin = parts[14] if (has_budget and len(parts) > 14) else "-"
                        mode = parts[15] if (has_budget and len(parts) > 15) else "-"

                        gs_contacts[gs_name].append({
                            "ts": ts,
                            "ts_fmt": format_ts(ts),
                            "sat": sat_name,
                            "dura": dura,
                            "dist_km": dist_km,
                            "el_gs": el_b if not is_gs_a else el_a,
                            "el_sat": el_a if not is_gs_a else el_b,
                            "margin": margin,
                            "mode": mode
                        })
                else:
                    pair_key = tuple(sorted((node_a, node_b)))
                    if pair_key not in seen_pairs:
                        seen_pairs.add(pair_key)
                        total_isl_pairs += 1
                        step_has_isl = True

        if step_has_isl:
            isl_steps += 1

    return len(files), isl_steps, total_isl_pairs, gs_contacts

def parse_tncc_folder(folder_path, ground_stations):
    files = sorted(glob.glob(os.path.join(folder_path, "CapacityPlanning_*.json")))
    active_gs_links = []
    provided_steps = []
    blocked_count = 0
    isl_counts = []

    for fpath in files:
        ts = os.path.basename(fpath).replace("CapacityPlanning_", "").replace(".json", "")
        with open(fpath, "r", encoding="utf-8") as f:
            data = json.load(f)

        isl_counts.append(data.get("inter_satellite_edges", 0))
        gs_edges = data.get("ground_satellite_edges", 0)

        if gs_edges > 0:
            step_gs_pairs = []
            for link in data.get("links", []):
                src = link.get("source_name", "")
                dst = link.get("destination_name", "")
                if any(gs in src or gs in dst for gs in ground_stations):
                    step_gs_pairs.append(f"{src} <-> {dst}")
            active_gs_links.append((format_ts(ts), gs_edges, step_gs_pairs))

        prov = data.get("demands_provided", [])
        if prov:
            provided_steps.append((format_ts(ts), prov))
        if data.get("demands_blocked"):
            blocked_count += 1

    avg_isl = (sum(isl_counts) / len(isl_counts)) if isl_counts else 0.0
    return len(files), avg_isl, active_gs_links, provided_steps, blocked_count

def main():
    run_dir = sys.argv[1] if len(sys.argv) > 1 else get_latest_run()
    if not os.path.exists(run_dir):
        print(f"Error: Directory '{run_dir}' does not exist.")
        sys.exit(1)

    gs_list = print_scenario_header(run_dir)

    # 2. ONUDRON
    onu_dir = os.path.join(run_dir, "onudron")
    if os.path.exists(onu_dir):
        tot, isl_steps, tot_isl, gs_onu = parse_p2p_folder(onu_dir, gs_list, has_budget=False)
        print("\n" + "-" * 88)
        print(f"[2. ONUDRON - GEOMETRIC LINE-OF-SIGHT] ({tot} Timesteps)")
        print("-" * 88)
        print(f"  Inter-Satellite Links (ISLs) : Active in {isl_steps}/{tot} steps (Avg: {tot_isl/max(tot,1):.1f} pairs/step)")
        for gs in gs_list:
            contacts = gs_onu.get(gs, [])
            print(f"\n  Ground Station: {gs} ({len(contacts)} geometric contact steps)")
            if contacts:
                print("    Timestamp           | Satellite                 | Dist [km] | El_GS | Dura [s]")
                for c in contacts:
                    print(f"    {c['ts_fmt']} | {c['sat']:<25} | {c['dist_km']:>9.1f} | {c['el_gs']:>4}° | {c['dura']:>7.0f}s")

    # 3. LINK ASSESSMENT
    la_dir = os.path.join(run_dir, "link_assessment")
    if os.path.exists(la_dir):
        tot, isl_steps, tot_isl, gs_la = parse_p2p_folder(la_dir, gs_list, has_budget=True)
        print("\n" + "-" * 88)
        print(f"[3. LINK ASSESSMENT - VALID OPTICAL LINKS] ({tot} Timesteps)")
        print("-" * 88)
        print(f"  Valid Inter-Satellite Links  : Active in {isl_steps}/{tot} steps (Avg: {tot_isl/max(tot,1):.1f} pairs/step)")
        for gs in gs_list:
            contacts = gs_la.get(gs, [])
            print(f"\n  Ground Station: {gs} ({len(contacts)} valid optical link steps)")
            if contacts:
                print("    Timestamp           | Satellite                 | Dist [km] | Margin [dB] | Mode")
                for c in contacts:
                    print(f"    {c['ts_fmt']} | {c['sat']:<25} | {c['dist_km']:>9.1f} | {c['margin']:>11} | {c['mode']}")

        if len(gs_list) >= 2:
            ts_sets = [{c["ts_fmt"] for c in gs_la.get(gs, [])} for gs in gs_list]
            overlap = sorted(set.intersection(*ts_sets))
            print(f"\n  >> SIMULTANEOUS S/C-to-Ground Visibility ({' & '.join(gs_list)}): {len(overlap)} timesteps")
            if overlap:
                print(f"     Overlap Timestamps: {', '.join(overlap)}")
            else:
                print("     Result: Ground stations NEVER have valid optical links at the same timestep.")

    # 4. TNCC
    tncc_dir = os.path.join(run_dir, "topology_ncc", "results")
    if os.path.exists(tncc_dir):
        tot, avg_isl, active_gs, prov, blocked = parse_tncc_folder(tncc_dir, gs_list)
        print("\n" + "-" * 88)
        
        print(f"[4. TNCC - ACTIVE NETWORK TOPOLOGY & ROUTING] ({tot} Timesteps)")
        print("-" * 88)
        print(f"  Avg Scheduled ISL Edges      : {avg_isl:.1f} edges/step")
        print(f"  Steps with Active S/C-Ground : {len(active_gs)} / {tot}")
        print(f"  Steps with PROVIDED Demand   : {len(prov)} / {tot} ({(len(prov)/max(tot,1))*100:.1f}% availability)")
        print(f"  Steps with BLOCKED Demand    : {blocked} / {tot}")

        if active_gs:
            print("\n  Scheduled S/C-to-Ground Links in TNCC:")
            for ts_fmt, count, pairs in active_gs:
                print(f"    {ts_fmt} | Edges: {count} | {', '.join(pairs)}")

        if prov:
            print("\n  Successful End-to-End Routed Demands:")
            for ts_fmt, p_list in prov[:10]:
                print(f"    {ts_fmt} | {p_list}")
            if len(prov) > 10:
                print(f"    ... (+ {len(prov)-10} more routed timesteps)")

    print("\n" + "=" * 88)

if __name__ == "__main__":
    main()

