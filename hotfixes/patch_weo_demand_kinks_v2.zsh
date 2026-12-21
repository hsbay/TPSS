#!/bin/zsh
set -euo pipefail

# Patch only the canonical 2025 WEO regional hourly demand chronology.
# Run from the TPSS repository root, e.g.:
#   cd ~/workbench/TPSS
#   zsh /path/to/patch_weo_demand_kinks.zsh
#
# Optional override:
#   WEO_DEMAND_CSV=/path/to/file.csv zsh patch_weo_demand_kinks.zsh
#
# The script:
#   * creates a timestamped backup beside the source CSV
#   * detects only high-confidence jagged points
#   * repairs only local contiguous windows around those points
#   * protects Europe 2025-04-28
#   * preserves exact region-month demand energy by adjusting repaired points only
#   * atomically replaces the CSV after validation
#   * writes a repair log beside the CSV

CSV_PATH="${WEO_DEMAND_CSV:-IN/era5_resource/weo-regional-demand-2025-monthly-corrected-hourly.csv}"
PYTHON_BIN="${PYTHON:-python3}"

if [[ ! -f "$CSV_PATH" ]]; then
  print -u2 "ERROR: WEO demand CSV not found: $CSV_PATH"
  exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="${CSV_PATH}.pre-kinkfix-${STAMP}.bak"
LOG="${CSV_PATH}.kinkfix-${STAMP}.csv"
TMP="${CSV_PATH}.tmp-${STAMP}"

cp -p "$CSV_PATH" "$BACKUP"
print "Backup: $BACKUP"

CSV_PATH="$CSV_PATH" TMP="$TMP" LOG="$LOG" "$PYTHON_BIN" <<'PY'
import os
import sys
import numpy as np
import pandas as pd

csv_path = os.environ["CSV_PATH"]
tmp_path = os.environ["TMP"]
log_path = os.environ["LOG"]

REGION_COL = "weo_region"
TIME_COL = "timestamp"
DEMAND_COL = "demand_gw"

# Same conservative thresholds used in the notebook diagnostics.
ACCEL_THRESHOLD_PCT = 8.0
PEER_DEVIATION_THRESHOLD_PCT = 4.0
PEER_DEV_FIX = 6.0
ACCEL_FIX = 10.0
WINDOW_PEER_DEV_PCT = 4.0
EXPAND_HOURS = 1

# Known real event: do not auto-repair this region-day.
PROTECTED_REGION_DAYS = {
    ("Europe", pd.Timestamp("2025-04-28")),
}

src = pd.read_csv(csv_path)
required = {REGION_COL, TIME_COL, DEMAND_COL}
missing = required.difference(src.columns)
if missing:
    raise SystemExit(f"Missing required columns: {sorted(missing)}")

orig_columns = list(src.columns)
work = src.copy()
work[TIME_COL] = pd.to_datetime(work[TIME_COL], errors="raise")
work[DEMAND_COL] = pd.to_numeric(work[DEMAND_COL], errors="raise")
work = work.sort_values([REGION_COL, TIME_COL]).reset_index(drop=True)
work["date"] = work[TIME_COL].dt.floor("D")
work["hour"] = work[TIME_COL].dt.hour
work["weekday"] = work[TIME_COL].dt.day_of_week
work["month"] = work[TIME_COL].dt.to_period("M")
work["demand_original_gw"] = work[DEMAND_COL]

# Fail on duplicate region/timestamp keys before making any change.
dups = work.duplicated([REGION_COL, TIME_COL], keep=False)
if dups.any():
    sample = work.loc[dups, [REGION_COL, TIME_COL]].head(20)
    raise SystemExit("Duplicate region/timestamp rows found:\n" + sample.to_string(index=False))

# Local curvature.
work["ramp_gw"] = work.groupby(REGION_COL)[DEMAND_COL].diff()
work["accel_gw"] = work.groupby(REGION_COL)["ramp_gw"].diff()
work["accel_pct"] = (
    100.0 * work["accel_gw"].abs() / work[DEMAND_COL].abs().clip(lower=1e-9)
)

# Same-region + same-UTC-hour + same-weekday peer median, centered over 9 peers.
def add_peer_baseline(g):
    g = g.sort_values(TIME_COL).copy()
    pieces = []
    for (_, _), h in g.groupby(["hour", "weekday"]):
        h = h.sort_values(TIME_COL).copy()
        h["peer_median"] = (
            h[DEMAND_COL]
            .rolling(window=9, center=True, min_periods=5)
            .median()
        )
        pieces.append(h)
    return pd.concat(pieces).sort_values(TIME_COL)

frames = []
for region, g in work.groupby(REGION_COL, sort=False):
    gg = add_peer_baseline(g)
    gg[REGION_COL] = region
    frames.append(gg)

work = (
    pd.concat(frames, ignore_index=True)
    .sort_values([REGION_COL, TIME_COL])
    .reset_index(drop=True)
)

work["peer_deviation_pct"] = (
    100.0 * (work[DEMAND_COL] - work["peer_median"]).abs()
    / work["peer_median"].abs().clip(lower=1e-9)
)

suspect = work[
    (work["accel_pct"] >= ACCEL_THRESHOLD_PCT)
    & (work["peer_deviation_pct"] >= PEER_DEVIATION_THRESHOLD_PCT)
].copy()

confirmed = suspect[
    (suspect["peer_deviation_pct"] >= PEER_DEV_FIX)
    & (suspect["accel_pct"] >= ACCEL_FIX)
].copy()

# Exclude protected real-event region-days from automatic repair.
confirmed = confirmed[
    ~confirmed.apply(
        lambda r: (r[REGION_COL], r["date"]) in PROTECTED_REGION_DAYS,
        axis=1,
    )
].copy()


def contiguous_runs(pos):
    pos = sorted(set(int(x) for x in pos))
    if not pos:
        return []
    runs = []
    start = prev = pos[0]
    for p in pos[1:]:
        if p == prev + 1:
            prev = p
        else:
            runs.append((start, prev))
            start = prev = p
    runs.append((start, prev))
    return runs

repair_records = []
repaired_indices = set()

bad_days = confirmed[[REGION_COL, "date"]].drop_duplicates()

for _, bad in bad_days.iterrows():
    region = bad[REGION_COL]
    date = bad["date"]

    if (region, date) in PROTECTED_REGION_DAYS:
        continue

    day = work[(work[REGION_COL] == region) & (work["date"] == date)].copy()
    day = day.sort_values(TIME_COL)
    if day.empty:
        continue

    # Candidate bad hours on this already-confirmed bad day.
    candidate_pos = np.where(
        (day["peer_deviation_pct"] >= WINDOW_PEER_DEV_PCT).to_numpy()
    )[0]
    if len(candidate_pos) == 0:
        continue

    # Only keep contiguous runs that contain, or directly neighbor, at least one
    # high-confidence confirmed point. This prevents unrelated hours on the same
    # day from being swept into the repair.
    confirmed_hours = set(
        confirmed.loc[
            (confirmed[REGION_COL] == region) & (confirmed["date"] == date),
            "hour",
        ].astype(int)
    )

    runs = []
    for start, end in contiguous_runs(candidate_pos):
        run_hours = set(day.iloc[start:end + 1]["hour"].astype(int))
        near = set()
        for h in confirmed_hours:
            near.update({h - 1, h, h + 1})
        if run_hours & near:
            runs.append((start, end))

    if not runs:
        continue

    # Expand each retained run by one hour for a smoother join, then merge only
    # if expanded windows touch.
    expanded = [
        (max(0, s - EXPAND_HOURS), min(len(day) - 1, e + EXPAND_HOURS))
        for s, e in runs
    ]
    merged = []
    for start, end in expanded:
        if not merged or start > merged[-1][1] + 1:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)

    for start, end in merged:
        idx = list(day.index[start:end + 1])
        repl = work.loc[idx, "peer_median"]
        valid_idx = list(repl[repl.notna()].index)
        if not valid_idx:
            continue

        for i in valid_idx:
            old = float(work.at[i, DEMAND_COL])
            new = float(work.at[i, "peer_median"])
            repair_records.append({
                REGION_COL: region,
                "timestamp": work.at[i, TIME_COL],
                "date": date,
                "hour": int(work.at[i, "hour"]),
                "old_gw": old,
                "peer_median_gw": new,
                "peer_deviation_pct": float(work.at[i, "peer_deviation_pct"]),
                "accel_pct": float(work.at[i, "accel_pct"]),
            })
            work.at[i, DEMAND_COL] = new
            repaired_indices.add(i)

# Preserve exact original region-month energy, adjusting repaired points only.
closure_rows = []
for (region, month), grp in work.groupby([REGION_COL, "month"], sort=False):
    grp_idx = list(grp.index)
    rep_idx = [i for i in grp_idx if i in repaired_indices]
    if not rep_idx:
        continue

    untouched_idx = [i for i in grp_idx if i not in repaired_indices]
    target_total = float(work.loc[grp_idx, "demand_original_gw"].sum())
    untouched_total = float(work.loc[untouched_idx, DEMAND_COL].sum())
    repaired_total = float(work.loc[rep_idx, DEMAND_COL].sum())
    target_repaired_total = target_total - untouched_total

    if abs(repaired_total) < 1e-12:
        raise SystemExit(f"Cannot close energy for {region} {month}: repaired total is zero")

    factor = target_repaired_total / repaired_total
    if factor <= 0 or not np.isfinite(factor):
        raise SystemExit(f"Invalid energy closure factor {factor} for {region} {month}")

    work.loc[rep_idx, DEMAND_COL] *= factor
    closure_rows.append((region, str(month), factor, len(rep_idx)))

# Finalize repair log with post-closure values.
log = pd.DataFrame(repair_records)
if not log.empty:
    final_lookup = work[[REGION_COL, TIME_COL, DEMAND_COL]].rename(
        columns={DEMAND_COL: "new_gw_final"}
    )
    log = log.merge(final_lookup, on=[REGION_COL, TIME_COL], how="left")
    log["change_gw_final"] = log["new_gw_final"] - log["old_gw"]

# Validation: row count, keys, finite demand, exact monthly energy.
if len(work) != len(src):
    raise SystemExit(f"Row count changed: {len(src)} -> {len(work)}")

if work[[REGION_COL, TIME_COL]].duplicated().any():
    raise SystemExit("Duplicate region/timestamp keys after repair")

if not np.isfinite(work[DEMAND_COL]).all():
    raise SystemExit("Non-finite demand values after repair")

energy_audit = (
    work.groupby([REGION_COL, "month"])[[DEMAND_COL, "demand_original_gw"]]
    .sum()
)
energy_audit["difference_gwh"] = (
    energy_audit[DEMAND_COL] - energy_audit["demand_original_gw"]
)
max_resid = float(energy_audit["difference_gwh"].abs().max())
if max_resid > 1e-6:
    raise SystemExit(f"Monthly energy closure failed; max residual = {max_resid} GWh")

# Verify protected date is byte-for-byte numerically unchanged in demand values.
for region, date in PROTECTED_REGION_DAYS:
    orig_slice = work[(work[REGION_COL] == region) & (work["date"] == date)]
    if not np.allclose(
        orig_slice[DEMAND_COL].to_numpy(),
        orig_slice["demand_original_gw"].to_numpy(),
        rtol=0.0,
        atol=0.0,
    ):
        raise SystemExit(f"Protected date changed unexpectedly: {region} {date.date()}")

# Write only original schema/columns back to disk.
out = work.copy()
out[TIME_COL] = out[TIME_COL].dt.strftime("%Y-%m-%d %H:%M:%S")
out = out[orig_columns]
out.to_csv(tmp_path, index=False)

# Re-read temp file before atomic replacement.
check = pd.read_csv(tmp_path)
if len(check) != len(src) or list(check.columns) != orig_columns:
    raise SystemExit("Temporary output failed schema/row-count verification")

if log.empty:
    pd.DataFrame(columns=[
        REGION_COL, "timestamp", "date", "hour", "old_gw", "peer_median_gw",
        "peer_deviation_pct", "accel_pct", "new_gw_final", "change_gw_final",
    ]).to_csv(log_path, index=False)
else:
    log.to_csv(log_path, index=False)

print(f"Confirmed high-confidence points: {len(confirmed)}")
print(f"Repaired hourly rows: {len(log)}")
print(f"Affected region-days: {log[[REGION_COL, 'date']].drop_duplicates().shape[0] if not log.empty else 0}")
print(f"Max monthly energy residual: {max_resid:.3e} GWh")
if closure_rows:
    print("Energy closure factors (repaired points only):")
    for region, month, factor, n in closure_rows:
        print(f"  {region:15s} {month}: {factor:.9f} across {n} repaired hours")
print(f"Repair log: {log_path}")
PY

mv "$TMP" "$CSV_PATH"
print "Patched: $CSV_PATH"
print "Backup remains at: $BACKUP"
print "Repair log: $LOG"
print "Now reopen/rerun the notebook to verify the repaired traces visually."
