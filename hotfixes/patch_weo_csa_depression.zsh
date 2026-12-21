#!/usr/bin/env zsh
set -euo pipefail

TARGET="IN/era5_resource/weo-regional-demand-2025-monthly-corrected-hourly.csv"

if [[ ! -f "$TARGET" ]]; then
  print -u2 "ERROR: not found: $TARGET"
  exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="${TARGET}.pre-csa-depression-fix-${STAMP}.bak"
LOG="IN/era5_resource/weo-demand-csa-depression-fix-${STAMP}.csv"

cp -p "$TARGET" "$BACKUP"
print "Backup: $BACKUP"

python3 - "$TARGET" "$LOG" <<'PY'
import sys
from pathlib import Path
import numpy as np
import pandas as pd

target = Path(sys.argv[1])
log_path = Path(sys.argv[2])

REGION_COL = "weo_region"
TIME_COL = "timestamp"
DEMAND_COL = "demand_gw"
TARGET_REGION = "Central and South America"

# Dates visually confirmed to carry the recurring 15:00-22:00 depressed block.
TARGET_DATES = [
    "2025-05-25",
    "2025-07-06",
    "2025-07-13",
    "2025-08-03",
]

START_HOUR = 15
END_HOUR = 22

PEER_WEEKS_EACH_SIDE = 5
MIN_PEER_DAYS = 3

df = pd.read_csv(target)
required = {REGION_COL, TIME_COL, DEMAND_COL}
missing = required - set(df.columns)
if missing:
    raise SystemExit(f"Missing required columns: {sorted(missing)}")

original_columns = list(df.columns)

df[TIME_COL] = pd.to_datetime(df[TIME_COL])
df[DEMAND_COL] = pd.to_numeric(df[DEMAND_COL], errors="raise")
df = df.sort_values([REGION_COL, TIME_COL]).reset_index(drop=True)

if df.duplicated([REGION_COL, TIME_COL]).any():
    dup = df.loc[
        df.duplicated([REGION_COL, TIME_COL], keep=False),
        [REGION_COL, TIME_COL]
    ].head(20)
    raise SystemExit(f"Duplicate region/timestamp keys found:\n{dup}")

before = df.copy()

for x in (df, before):
    x["_date"] = x[TIME_COL].dt.floor("D")
    x["_hour"] = x[TIME_COL].dt.hour
    x["_weekday"] = x[TIME_COL].dt.day_of_week
    x["_month"] = x[TIME_COL].dt.to_period("M")

region_df = df[df[REGION_COL].eq(TARGET_REGION)].copy()
if region_df.empty:
    raise SystemExit(f"Region not found: {TARGET_REGION}")

repair_rows = []
touched_by_month = {}

def peer_profile_for_date(date):
    weekday = int(
        region_df.loc[region_df["_date"].eq(date), "_weekday"].iloc[0]
    )

    peers = region_df[
        region_df["_weekday"].eq(weekday)
        & region_df["_date"].ne(date)
    ].copy()

    peers["_day_distance"] = (peers["_date"] - date).abs().dt.days
    peers = peers[
        peers["_day_distance"] <= 7 * PEER_WEEKS_EACH_SIDE
    ]

    profiles = []
    for _, g in peers.groupby("_date"):
        g = g.sort_values("_hour").drop_duplicates("_hour")
        if len(g) == 24:
            profiles.append(
                g.set_index("_hour")[DEMAND_COL]
                .reindex(range(24))
                .to_numpy(dtype=float)
            )

    if len(profiles) < MIN_PEER_DAYS:
        raise RuntimeError(
            f"{date.date()}: only {len(profiles)} usable peer days"
        )

    return np.nanmedian(np.vstack(profiles), axis=0), len(profiles)


def anchored_segment(peer, observed, start_hour, end_hour):
    """
    Use peer intraday shape for the repaired block, then apply a linear
    additive anchor correction so the first/last repaired points connect
    smoothly to the intact neighboring hours.
    """
    block_hours = np.arange(start_hour, end_hour + 1)
    seg = peer[block_hours].astype(float).copy()

    # Scale peer profile to the target day using unaffected hours.
    repair_set = set(block_hours.tolist())
    unaffected = np.array([h not in repair_set for h in range(24)])
    denom = np.nansum(peer[unaffected] ** 2)

    if np.isfinite(denom) and denom > 0:
        scale = np.nansum(
            observed[unaffected] * peer[unaffected]
        ) / denom
    else:
        scale = 1.0

    seg *= scale

    # Anchor to intact endpoints at 14:00 and 23:00.
    left_h = start_hour - 1
    right_h = end_hour + 1

    left_target = observed[left_h]
    right_target = observed[right_h]

    # Desired first/last repaired values are interpolated toward intact endpoints
    # using the peer's own local step ratio.
    peer_scaled = peer * scale

    left_step = peer_scaled[start_hour] - peer_scaled[left_h]
    right_step = peer_scaled[right_h] - peer_scaled[end_hour]

    desired_first = left_target + left_step
    desired_last = right_target - right_step

    left_delta = desired_first - seg[0]
    right_delta = desired_last - seg[-1]

    weights = np.linspace(0.0, 1.0, len(seg))
    seg = seg + (1 - weights) * left_delta + weights * right_delta

    return seg, scale


for date_s in TARGET_DATES:
    date = pd.Timestamp(date_s)

    day = region_df[region_df["_date"].eq(date)].copy()
    day = day.sort_values("_hour").drop_duplicates("_hour")

    if len(day) != 24:
        raise RuntimeError(
            f"{TARGET_REGION} {date_s}: expected 24 rows, found {len(day)}"
        )

    observed = (
        day.set_index("_hour")[DEMAND_COL]
        .reindex(range(24))
        .to_numpy(dtype=float)
    )

    peer, n_peers = peer_profile_for_date(date)
    replacement, scale = anchored_segment(
        peer, observed, START_HOUR, END_HOUR
    )

    for j, hour in enumerate(range(START_HOUR, END_HOUR + 1)):
        mask = (
            df[REGION_COL].eq(TARGET_REGION)
            & df["_date"].eq(date)
            & df["_hour"].eq(hour)
        )

        if mask.sum() != 1:
            raise RuntimeError(
                f"{TARGET_REGION} {date_s} {hour:02d}:00: "
                f"expected 1 row, found {int(mask.sum())}"
            )

        idx = df.index[mask][0]
        old = float(df.at[idx, DEMAND_COL])
        new = float(replacement[j])

        if not np.isfinite(new) or new <= 0:
            raise RuntimeError(
                f"{date_s} {hour:02d}:00 invalid replacement {new}"
            )

        df.at[idx, DEMAND_COL] = new

        month = pd.Period(date, freq="M")
        touched_by_month.setdefault(
            (TARGET_REGION, month), []
        ).append(idx)

        repair_rows.append({
            REGION_COL: TARGET_REGION,
            TIME_COL: df.at[idx, TIME_COL],
            "old_demand_gw": old,
            "preclosure_replacement_gw": new,
            "final_demand_gw": np.nan,
            "peer_days": n_peers,
            "peer_scale": scale,
            "repair_window": f"{START_HOUR:02d}:00-{END_HOUR:02d}:00",
            "reason": "recurring artificial C&S America 15:00-22:00 depression",
        })


# Preserve exact original region-month energy, confined only to repaired rows.
for (region, month), idxs in touched_by_month.items():
    idxs = sorted(set(idxs))

    original_total = before.loc[
        before[REGION_COL].eq(region)
        & before["_month"].eq(month),
        DEMAND_COL
    ].sum()

    current_total = df.loc[
        df[REGION_COL].eq(region)
        & df["_month"].eq(month),
        DEMAND_COL
    ].sum()

    delta = original_total - current_total

    repaired_sum = df.loc[idxs, DEMAND_COL].sum()
    if repaired_sum <= 0:
        raise RuntimeError(
            f"{region} {month}: repaired sum is non-positive"
        )

    factor = (repaired_sum + delta) / repaired_sum

    if not np.isfinite(factor) or factor <= 0:
        raise RuntimeError(
            f"{region} {month}: invalid closure factor {factor}"
        )

    df.loc[idxs, DEMAND_COL] *= factor

    closed_total = df.loc[
        df[REGION_COL].eq(region)
        & df["_month"].eq(month),
        DEMAND_COL
    ].sum()

    if not np.isclose(
        closed_total, original_total, rtol=0, atol=1e-8
    ):
        raise RuntimeError(
            f"{region} {month}: monthly energy closure failed "
            f"({closed_total} vs {original_total})"
        )


repair_log = pd.DataFrame(repair_rows)

if not repair_log.empty:
    lookup = df.set_index([REGION_COL, TIME_COL])[DEMAND_COL]
    repair_log["final_demand_gw"] = [
        float(lookup.loc[
            (row[REGION_COL], pd.Timestamp(row[TIME_COL]))
        ])
        for _, row in repair_log.iterrows()
    ]


# Safety checks
if df[DEMAND_COL].isna().any():
    raise RuntimeError("NaN introduced into demand_gw")

if (df[DEMAND_COL] <= 0).any():
    raise RuntimeError("Non-positive demand introduced")


# Write exactly the original schema.
out = df[original_columns].copy()
tmp = target.with_suffix(target.suffix + ".csa.tmp")
out.to_csv(tmp, index=False)

check = pd.read_csv(tmp)
if len(check) != len(out):
    raise RuntimeError("Row-count mismatch after temporary write")

if list(check.columns) != original_columns:
    raise RuntimeError("Column-order/schema mismatch after temporary write")

repair_log.to_csv(log_path, index=False)

tmp.replace(target)

print(f"Patched file: {target}")
print(f"Changed hourly rows: {len(repair_log)}")
print(f"Repair log: {log_path}")
print()

summary = (
    repair_log.assign(
        date=pd.to_datetime(repair_log[TIME_COL]).dt.date
    )
    .groupby([REGION_COL, "date"])
    .size()
    .rename("hours_changed")
)

print("Repairs by date:")
print(summary.to_string())
print()

print("Changed points:")
print(
    repair_log[
        [
            REGION_COL,
            TIME_COL,
            "old_demand_gw",
            "final_demand_gw",
        ]
    ].to_string(index=False)
)
PY

print "Done."
