#!/usr/bin/env python3
import os
import sys
import glob
import json
from datetime import datetime, timedelta
from collections import defaultdict

import matplotlib.pyplot as plt
import matplotlib.dates as mdates
from matplotlib.patches import Patch


def get_latest_run(work_dir="work"):
    runs = [d for d in glob.glob(os.path.join(work_dir, "*")) if os.path.isdir(d)]
    if not runs:
        print(f"Error: No simulation runs found in '{work_dir}/'.")
        sys.exit(1)
    return max(runs, key=os.path.getmtime)


def is_valid_ts(ts_str):
    return len(ts_str) == 15 and "_" in ts_str and ts_str.replace("_", "").isdigit()


def format_ts(ts_str):
    if is_valid_ts(ts_str):
        d, t = ts_str.split("_")
        return f"{d[:4]}-{d[4:6]}-{d[6:8]} {t[:2]}:{t[2:4]}:{t[4:6]}"
    return ts_str


def parse_dt(ts_str):
    if is_valid_ts(ts_str):
        return datetime.strptime(ts_str, "%Y%m%d_%H%M%S")
    return datetime.strptime(ts_str, "%Y-%m-%d %H:%M:%S")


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


def find_min_ogs_elevation(run_dir):
    """Read the OGS minimum elevation cone (e.g. 25 deg) from config.json if available."""
    candidates = [
        os.path.join("config", "files", "config.json"),
        *glob.glob(os.path.join(run_dir, "**", "config.json"), recursive=True),
    ]
    for cfg_path in candidates:
        if not os.path.exists(cfg_path):
            continue
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            ogs_list = data.get("config", data).get("ogs", [])
            cones = []
            for ogs in ogs_list:
                for term in ogs.get("payload", {}).get("terminal_list", []):
                    cone = term.get("orientation", {}).get("minElevationCone")
                    if cone is not None and term.get("type", "").startswith("OGS"):
                        cones.append(float(cone))
            if cones:
                return min(cones)
        except Exception:
            continue
    return 25.0


def print_scenario_header(run_dir):
    print("=" * 88)
    print(f" HYDRON SIMULATION ANALYSIS: {os.path.basename(run_dir)}")
    print("=" * 88)

    sc = find_scenario_config(run_dir)
    if not sc:
        print("[Scenario Config] Could not locate scenario JSON metadata.")
        return ["Amsterdam", "Oberpfaffenhofen"], 30

    print("[1. SCENARIO & ORBIT PARAMETERS]")
    print(f"  Scenario Name   : {sc.get('name', 'N/A')}")
    step_s = sc.get("time_stepping", 30)
    print(f"  Time Window     : {sc.get('start', 'N/A')}  -->  {sc.get('end', 'N/A')} (Step: {step_s}s)")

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

    return gs_list, step_s


def parse_p2p_folder(folder_path, ground_stations, has_budget=False):
    files = sorted(glob.glob(os.path.join(folder_path, "p2p_*.txt")))
    all_timestamps = []
    gs_contacts = defaultdict(list)
    isl_steps = 0
    total_isl_pairs = 0

    for fpath in files:
        ts = os.path.basename(fpath).replace("p2p_", "").replace(".txt", "")
        if not is_valid_ts(ts):
            continue
        all_timestamps.append(ts)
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
                            "dt": parse_dt(ts),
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

    return all_timestamps, isl_steps, total_isl_pairs, gs_contacts


def parse_tncc_folder(folder_path, ground_stations):
    files = sorted(glob.glob(os.path.join(folder_path, "CapacityPlanning_*.json")))
    all_tncc_ts = []
    active_gs_links = []
    provided_steps = []
    blocked_count = 0
    isl_counts = []
    tncc_gs_active_ts = defaultdict(set)

    for fpath in files:
        ts = os.path.basename(fpath).replace("CapacityPlanning_", "").replace(".json", "")
        if not is_valid_ts(ts):
            continue
        all_tncc_ts.append(ts)

        with open(fpath, "r", encoding="utf-8") as f:
            data = json.load(f)

        isl_counts.append(data.get("inter_satellite_edges", 0))
        gs_edges = data.get("ground_satellite_edges", 0)

        if gs_edges > 0:
            step_gs_pairs = []
            for link in data.get("links", []):
                src = link.get("source_name", "")
                dst = link.get("destination_name", "")
                for gs in ground_stations:
                    if gs in src or gs in dst:
                        tncc_gs_active_ts[gs].add(ts)
                        step_gs_pairs.append(f"{src} <-> {dst}")
            active_gs_links.append((format_ts(ts), gs_edges, step_gs_pairs))

        prov = data.get("demands_provided", [])
        if prov:
            provided_steps.append((format_ts(ts), prov))
        if data.get("demands_blocked"):
            blocked_count += 1

    avg_isl = (sum(isl_counts) / len(isl_counts)) if isl_counts else 0.0
    return all_tncc_ts, avg_isl, active_gs_links, provided_steps, blocked_count, tncc_gs_active_ts

def cluster_contact_windows(all_contact_dts, pad_minutes=12, gap_minutes=45):
    """Group all contact timestamps into distinct pass windows (e.g., Morning & Night) with padding."""
    if not all_contact_dts:
        return []
    sorted_dts = sorted(set(all_contact_dts))
    windows = []
    win_start = sorted_dts[0]
    win_end = sorted_dts[0]

    for dt_val in sorted_dts[1:]:
        if (dt_val - win_end).total_seconds() > gap_minutes * 60:
            windows.append((
                win_start - timedelta(minutes=pad_minutes),
                win_end + timedelta(minutes=pad_minutes)
            ))
            win_start = dt_val
        win_end = dt_val

    windows.append((
        win_start - timedelta(minutes=pad_minutes),
        win_end + timedelta(minutes=pad_minutes)
    ))
    return windows


def parse_el(el_str):
    try:
        return float(str(el_str).replace("+", "").replace("°", ""))
    except (ValueError, TypeError):
        return -999.0


def plot_timeline_analysis(run_dir, gs_list, all_ts, gs_onu, gs_la, tncc_gs_active_ts, step_s=30):
    if not all_ts:
        print("[Plot] No timestamps available to plot.")
        return

    min_ogs_el = 30.0

    all_contact_dts = [
        c["dt"]
        for gs in gs_list
        for c in (gs_onu.get(gs, []) + gs_la.get(gs, []))
    ]
    windows = cluster_contact_windows(all_contact_dts, pad_minutes=12, gap_minutes=45)

    if not windows:
        print("[Plot] No contact windows found to zoom into.")
        return

    # Pre-classify Link Assessment contacts per GS using ONUDRON elevation & duration
    # valid_ts_status[gs][ts] -> "green" (dura > 30s) or "yellow" (dura <= 30s)
    valid_ts_status = defaultdict(dict)
    for gs in gs_list:
        onu_lookup = {
            (c["ts"], c["sat"]): (parse_el(c["el_gs"]), float(c.get("dura", 0)))
            for c in gs_onu.get(gs, [])
        }
        for c in gs_la.get(gs, []):
            ts = c["ts"]
            sat = c["sat"]
            # Prefer ONUDRON elevation/duration, fallback to LA values if missing
            if (ts, sat) in onu_lookup:
                el_val, dura_val = onu_lookup[(ts, sat)]
            else:
                el_val = parse_el(c.get("el_gs"))
                dura_val = float(c.get("dura", 0))

            # Only consider links strictly above 30 deg as valid/active
            if el_val > min_ogs_el:
                new_status = "yellow" if dura_val <= 30.0 else "green"
                # If multiple satellites are valid at the same timestamp, prioritize "green"
                if valid_ts_status[gs].get(ts) != "green":
                    valid_ts_status[gs][ts] = new_status

    all_sats = sorted({
        c["sat"]
        for gs in gs_list
        for c in (gs_onu.get(gs, []) + gs_la.get(gs, []))
    })
    cmap = plt.get_cmap("tab10" if len(all_sats) <= 10 else "tab20")
    sat_colors = {sat: cmap(i % 20) for i, sat in enumerate(all_sats)}
    gs_palette = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728"]
    step_delta = timedelta(seconds=step_s)

    num_win = len(windows)
    num_gs = len(gs_list)
    rows_per_win = 1 + num_gs

    fig, axes = plt.subplots(
        nrows=num_win * rows_per_win,
        ncols=1,
        figsize=(16, (3.2 + 2.6 * num_gs) * num_win),
        gridspec_kw={"height_ratios": ([1.0] + [1.5] * num_gs) * num_win}
    )
    if num_win * rows_per_win == 1:
        axes = [axes]

    for w_idx, (w_start, w_end) in enumerate(windows):
        base_row = w_idx * rows_per_win
        win_ts = [ts for ts in all_ts if w_start <= parse_dt(ts) <= w_end]
        win_dt = [parse_dt(ts) for ts in win_ts]

        hour = w_start.hour
        tod_label = (
            "Morning Pass Window" if 5 <= hour < 14
            else ("Night Pass Window" if hour >= 18 or hour < 5 else "Afternoon Pass Window")
        )

        # ---------------------------------------------------------------------
        # TOP SUB-PANEL FOR THIS WINDOW: Active LCT Link Status (1 / 0)
        # ---------------------------------------------------------------------
        ax_status = axes[base_row]
        for idx, gs in enumerate(gs_list):
            color = gs_palette[idx % len(gs_palette)]
            la_valid_set = set(valid_ts_status[gs].keys())

            offset = idx * 0.04
            y_la = [(1.0 + offset) if ts in la_valid_set else (0.0 + offset) for ts in win_ts]
            ax_status.step(
                win_dt, y_la, where="post", color=color, linewidth=2.2,
                label=f"{gs} — Valid Optical Link (> {min_ogs_el:.0f}°)"
            )

        ax_status.set_xlim(w_start, w_end)
        ax_status.set_ylim(-0.15, 1.35)
        ax_status.set_yticks([0, 1])
        ax_status.set_yticklabels(["0 (Inactive)", "1 (Active)"])
        ax_status.set_ylabel("LCT Status")
        ax_status.set_title(
            f"{tod_label} ({w_start.strftime('%Y-%m-%d %H:%M')} – {w_end.strftime('%H:%M')} UTC)",
            fontweight="bold", fontsize=11
        )
        ax_status.grid(True, which="both", linestyle=":", alpha=0.6)
        ax_status.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
        ax_status.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=6, maxticks=12))
        ax_status.tick_params(axis="x", rotation=30, labelsize=9)
        ax_status.legend(loc="upper right", ncol=2, fontsize=8.5)

        # ---------------------------------------------------------------------
        # GROUND STATION ELEVATION SUB-PANELS FOR THIS WINDOW
        # ---------------------------------------------------------------------
        for idx, gs in enumerate(gs_list):
            ax_el = axes[base_row + 1 + idx]
            contacts_onu = [c for c in gs_onu.get(gs, []) if w_start <= c["dt"] <= w_end]

            # Shade below min OGS elevation (unrecognized zone)
            ax_el.axhspan(0, min_ogs_el, color="#d62728", alpha=0.07, lw=0)
            ax_el.axhline(
                min_ogs_el, color="#d62728", linestyle="--", linewidth=1.5,
                label=f"Min OGS Elevation ({min_ogs_el:.0f}°)"
            )

            # Shade valid LCT optical link intervals (> 30 deg):
            # Green if duration > 30s, Yellow if duration <= 30s
            for ts, status in sorted(valid_ts_status[gs].items()):
                dt_start = parse_dt(ts)
                if w_start <= dt_start <= w_end:
                    shade_color = "#ffbf00" if status == "yellow" else "#2ca02c"
                    shade_alpha = 0.30 if status == "yellow" else 0.22
                    ax_el.axvspan(dt_start, dt_start + step_delta, color=shade_color, alpha=shade_alpha, lw=0)

            sat_series = defaultdict(list)
            for c in contacts_onu:
                el_val = parse_el(c["el_gs"])
                if el_val > -900:
                    sat_series[c["sat"]].append((c["dt"], el_val))

            for sat in all_sats:
                pts = sorted(sat_series.get(sat, []), key=lambda x: x[0])
                if not pts:
                    continue

                plot_x, plot_y = [], []
                for i, (dt_val, el_val) in enumerate(pts):
                    if i > 0 and (dt_val - pts[i - 1][0]).total_seconds() > step_s * 2.5:
                        plot_x.append(None)
                        plot_y.append(None)
                    plot_x.append(dt_val)
                    plot_y.append(el_val)

                short_label = sat.split("_")[-1] if "_" in sat else sat
                ax_el.plot(
                    plot_x, plot_y,
                    marker="o", markersize=4.5, linewidth=2.0,
                    color=sat_colors[sat],
                    label=f"{sat} (Phase {short_label}°)"
                )

            ax_el.set_xlim(w_start, w_end)
            ax_el.set_ylim(0, 90)
            ax_el.set_ylabel(f"{gs}\nElevation [deg]")
            ax_el.grid(True, which="both", linestyle=":", alpha=0.6)
            ax_el.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
            ax_el.xaxis.set_major_locator(mdates.AutoDateLocator(minticks=6, maxticks=12))
            ax_el.tick_params(axis="x", rotation=30, labelsize=9)

            handles, labels = ax_el.get_legend_handles_labels()
            handles.append(Patch(facecolor="#2ca02c", alpha=0.25, label="Active LCT Link (> 30s)"))
            handles.append(Patch(facecolor="#ffbf00", alpha=0.35, label="Short LCT Link (≤ 30s)"))
            ax_el.legend(handles=handles, loc="upper right", ncol=3, fontsize=8)

    axes[-1].set_xlabel("Simulation Time (UTC) — 5-minute major ticks, 1-minute minor ticks")
    plt.tight_layout()

    out_png = os.path.join(run_dir, "lct_link_visibility_analysis.png")
    plt.savefig(out_png, dpi=200)
    print(f"\n[VISUALIZATION] Saved zoomed pass window plot to: {out_png}")

    if os.environ.get("DISPLAY") or sys.platform in ("darwin", "win32"):
        plt.show()


def main():
    run_dir = sys.argv[1] if len(sys.argv) > 1 else get_latest_run()
    if not os.path.exists(run_dir):
        print(f"Error: Directory '{run_dir}' does not exist.")
        sys.exit(1)

    gs_list, step_s = print_scenario_header(run_dir)

    onu_ts, la_ts, tncc_ts = [], [], []
    gs_onu = defaultdict(list)
    gs_la = defaultdict(list)
    tncc_gs_active_ts = defaultdict(set)

    # 2. ONUDRON
    onu_dir = os.path.join(run_dir, "onudron")
    if os.path.exists(onu_dir):
        onu_ts, isl_steps, tot_isl, gs_onu = parse_p2p_folder(onu_dir, gs_list, has_budget=False)
        tot = len(onu_ts)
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
        la_ts, isl_steps, tot_isl, gs_la = parse_p2p_folder(la_dir, gs_list, has_budget=True)
        tot = len(la_ts)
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
        tncc_ts, avg_isl, active_gs, prov, blocked, tncc_gs_active_ts = parse_tncc_folder(tncc_dir, gs_list)
        tot = len(tncc_ts)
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

    merged_ts = sorted(set(onu_ts) | set(la_ts) | set(tncc_ts))
    plot_timeline_analysis(run_dir, gs_list, merged_ts, gs_onu, gs_la, tncc_gs_active_ts, step_s=step_s)


if __name__ == "__main__":
    main()

