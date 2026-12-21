#!/usr/bin/env zsh
set -euo pipefail

TARGET="IN/era5_resource/weo-regional-demand-2025-monthly-corrected-hourly.csv"

if [[ ! -f "$TARGET" ]]; then
  print -u2 "ERROR: not found: $TARGET"
  exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="${TARGET}.pre-surgical-kinkfix-${STAMP}.bak"
LOG="IN/era5_resource/weo-demand-surgical-kinkfix-${STAMP}.csv"

cp -p "$TARGET" "$BACKUP"
print "Backup: $BACKUP"

python3 - "$TARGET" "$LOG" <<'PY'
import sys
from pathlib import Path
import numpy as np
import pandas as pd

target = Path(sys.argv[1])
log_path = Path(sys.argv[2])
REGION, TIME, DEMAND = "weo_region", "timestamp", "demand_gw"

df = pd.read_csv(target)
orig_cols = list(df.columns)
req = {REGION, TIME, DEMAND}
missing = req - set(df.columns)
if missing:
    raise SystemExit(f"Missing required columns: {sorted(missing)}")

df[TIME] = pd.to_datetime(df[TIME])
df[DEMAND] = pd.to_numeric(df[DEMAND], errors="raise")
df = df.sort_values([REGION, TIME]).reset_index(drop=True)
if df.duplicated([REGION, TIME]).any():
    raise RuntimeError("Duplicate region/timestamp keys found")

before = df.copy()
df["_date"] = df[TIME].dt.floor("D")
df["_hour"] = df[TIME].dt.hour
df["_weekday"] = df[TIME].dt.day_of_week
df["_month"] = df[TIME].dt.to_period("M")
before["_month"] = before[TIME].dt.to_period("M")

WINDOWS = [
    ("Africa",      "2025-03-31", 18, 21, "localized evening V/spike before Apr boundary"),
    ("Africa",      "2025-04-30", 18, 20, "localized evening notch before May boundary"),
    ("Africa",      "2025-07-31",  7,  9, "isolated morning spike"),
    ("Africa",      "2025-11-29", 12, 14, "isolated midday notch"),
    ("Middle East", "2025-03-31", 18, 21, "large localized evening V/spike before Apr boundary"),
    ("Middle East", "2025-04-30", 18, 20, "localized evening notch before May boundary"),
    ("Europe",      "2025-12-10", 13, 19, "isolated multi-hour block discontinuity"),
]
PROTECTED = {("Europe", pd.Timestamp("2025-04-28"))}
PEER_WEEKS = 5


def peer_profile(region_df, date):
    weekday = int(region_df.loc[region_df["_date"].eq(date), "_weekday"].iloc[0])
    peers = region_df[
        region_df["_weekday"].eq(weekday) & region_df["_date"].ne(date)
    ].copy()
    peers["_dist"] = (peers["_date"] - date).abs().dt.days
    peers = peers[peers["_dist"] <= 7 * PEER_WEEKS]
    profiles = []
    for _, g in peers.groupby("_date"):
        g = g.sort_values("_hour").drop_duplicates("_hour")
        if len(g) == 24:
            profiles.append(g.set_index("_hour")[DEMAND].reindex(range(24)).to_numpy(float))
    if len(profiles) < 3:
        raise RuntimeError(f"Not enough peers for {date.date()}")
    return np.nanmedian(np.vstack(profiles), axis=0), len(profiles)

repair_rows = []
touched = {}

for region, date_s, h0, h1, reason in WINDOWS:
    date = pd.Timestamp(date_s)
    if (region, date) in PROTECTED:
        raise RuntimeError(f"Attempted to alter protected date {region} {date_s}")

    rdf = df[df[REGION].eq(region)].copy()
    day = rdf[rdf["_date"].eq(date)].sort_values("_hour").drop_duplicates("_hour")
    if len(day) != 24:
        raise RuntimeError(f"{region} {date_s}: expected 24 rows, got {len(day)}")

    peer, npeers = peer_profile(rdf, date)
    obs = day.set_index("_hour")[DEMAND].reindex(range(24)).to_numpy(float)
    repair_hours = list(range(h0, h1 + 1))
    unaffected = np.array([h not in repair_hours for h in range(24)])
    denom = np.nansum(peer[unaffected] ** 2)
    scale = 1.0 if denom <= 0 else np.nansum(obs[unaffected] * peer[unaffected]) / denom
    expected = peer * scale

    for h in repair_hours:
        mask = df[REGION].eq(region) & df["_date"].eq(date) & df["_hour"].eq(h)
        if mask.sum() != 1:
            raise RuntimeError(f"{region} {date_s} {h}:00 expected 1 row, got {int(mask.sum())}")
        idx = df.index[mask][0]
        old = float(df.at[idx, DEMAND])
        new = float(expected[h])
        if not np.isfinite(new) or new <= 0:
            raise RuntimeError(f"Invalid replacement {new} for {region} {date_s} {h}:00")
        df.at[idx, DEMAND] = new
        month = pd.Period(date, freq="M")
        touched.setdefault((region, month), []).append(idx)
        repair_rows.append({
            REGION: region, TIME: df.at[idx, TIME],
            "old_demand_gw": old, "peer_replacement_gw": new,
            "final_demand_gw": np.nan, "peer_days": npeers,
            "peer_scale": scale, "reason": reason,
        })

# Exact region-month closure, confined to repaired points only.
for (region, month), idxs in touched.items():
    idxs = sorted(set(idxs))
    original_total = before.loc[before[REGION].eq(region) & before["_month"].eq(month), DEMAND].sum()
    current_total = df.loc[df[REGION].eq(region) & df["_month"].eq(month), DEMAND].sum()
    delta = original_total - current_total
    repair_sum = df.loc[idxs, DEMAND].sum()
    factor = (repair_sum + delta) / repair_sum
    if factor <= 0 or not np.isfinite(factor):
        raise RuntimeError(f"Invalid closure factor for {region} {month}: {factor}")
    df.loc[idxs, DEMAND] *= factor
    closed_total = df.loc[df[REGION].eq(region) & df["_month"].eq(month), DEMAND].sum()
    if not np.isclose(closed_total, original_total, rtol=0, atol=1e-8):
        raise RuntimeError(f"Monthly energy failed to close for {region} {month}")

repair_log = pd.DataFrame(repair_rows)
lookup = df.set_index([REGION, TIME])[DEMAND]
repair_log["final_demand_gw"] = [float(lookup.loc[(r[REGION], pd.Timestamp(r[TIME]))]) for _, r in repair_log.iterrows()]

if df[DEMAND].isna().any() or (df[DEMAND] <= 0).any():
    raise RuntimeError("Invalid demand values after repair")

# Verify protected Europe 2025-04-28 unchanged.
pd0 = pd.Timestamp("2025-04-28")
a = before[before[REGION].eq("Europe") & before[TIME].dt.floor("D").eq(pd0)][DEMAND].to_numpy()
b = df[df[REGION].eq("Europe") & df[TIME].dt.floor("D").eq(pd0)][DEMAND].to_numpy()
if len(a) and not np.array_equal(a, b):
    raise RuntimeError("Protected Europe 2025-04-28 changed")

out = df[orig_cols].copy()
tmp = target.with_suffix(target.suffix + ".surgical.tmp")
out.to_csv(tmp, index=False)
check = pd.read_csv(tmp)
if len(check) != len(out) or list(check.columns) != orig_cols:
    raise RuntimeError("Re-read validation failed")

repair_log.to_csv(log_path, index=False)
tmp.replace(target)

print(f"Patched file: {target}")
print(f"Changed hourly rows: {len(repair_log)}")
print(f"Repair log: {log_path}")
print("\nRepairs by region/date:")
print(repair_log.assign(date=pd.to_datetime(repair_log[TIME]).dt.date).groupby([REGION, "date"]).size().rename("hours_changed").to_string())
PY

print "Done."
