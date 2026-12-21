#!/usr/bin/env zsh
set -euo pipefail

TARGET="IN/era5_resource/weo-regional-demand-2025-monthly-corrected-hourly.csv"

if [[ ! -f "$TARGET" ]]; then
  print -u2 "ERROR: not found: $TARGET"
  exit 1
fi

STAMP="$(date +%Y%m%d-%H%M%S)"
BACKUP="${TARGET}.pre-final-demand-fix-${STAMP}.bak"
LOG="IN/era5_resource/weo-demand-final-residual-fix-${STAMP}.csv"

cp -p "$TARGET" "$BACKUP"
print "Backup: $BACKUP"

python3 - "$TARGET" "$LOG" <<'PY'
import sys
from pathlib import Path
import numpy as np
import pandas as pd

target = Path(sys.argv[1])
log_path = Path(sys.argv[2])

REGION = "weo_region"
TIME = "timestamp"
DEMAND = "demand_gw"

df = pd.read_csv(target)
required = {REGION, TIME, DEMAND}
missing = required - set(df.columns)
if missing:
    raise SystemExit(f"Missing required columns: {sorted(missing)}")

original_columns = list(df.columns)
df[TIME] = pd.to_datetime(df[TIME])
df[DEMAND] = pd.to_numeric(df[DEMAND], errors="raise")
df = df.sort_values([REGION, TIME]).reset_index(drop=True)

if df.duplicated([REGION, TIME]).any():
    raise RuntimeError("Duplicate region/timestamp keys found")

before = df.copy()
for x in (df, before):
    x["_date"] = x[TIME].dt.floor("D")
    x["_hour"] = x[TIME].dt.hour
    x["_weekday"] = x[TIME].dt.day_of_week
    x["_month"] = x[TIME].dt.to_period("M")

LOCAL_WINDOWS = [
    ("Africa", "2025-03-21", 9, 11, "isolated mid-morning V-notch"),
    ("Africa", "2025-11-24", 4, 6, "isolated early-morning V-notch"),
    ("Middle East", "2025-03-31", 16, 22, "remaining month-end evening zig-zag"),
    ("Europe", "2025-12-10", 12, 20, "remaining low shelf / edge cliff"),
]

CSA_REGION = "Central and South America"
CSA_REFERENCE_DATE = pd.Timestamp("2025-06-01")
CSA_TARGET_DATES = [
    pd.Timestamp("2025-04-28"),
    pd.Timestamp("2025-05-05"),
    pd.Timestamp("2025-05-19"),
    pd.Timestamp("2025-07-07"),
    pd.Timestamp("2025-07-14"),
    pd.Timestamp("2025-07-28"),
    pd.Timestamp("2025-08-04"),
    pd.Timestamp("2025-09-01"),
]
CSA_START = 10
CSA_END = 22

PROTECTED = {
    ("Europe", pd.Timestamp("2025-04-28")),
}

PEER_WEEKS = 5
MIN_PEERS = 3
repair_rows = []
touched_by_month = {}

def day_profile(region, date):
    g = df[(df[REGION] == region) & (df["_date"] == date)].sort_values("_hour").drop_duplicates("_hour")
    if len(g) != 24:
        raise RuntimeError(f"{region} {date.date()}: expected 24 hourly rows, got {len(g)}")
    return g.set_index("_hour")[DEMAND].reindex(range(24)).to_numpy(float)

def same_weekday_peer(region, date):
    rdf = df[df[REGION] == region].copy()
    wd = int(rdf.loc[rdf["_date"] == date, "_weekday"].iloc[0])
    peers = rdf[(rdf["_weekday"] == wd) & (rdf["_date"] != date)].copy()
    peers["_distance"] = (peers["_date"] - date).abs().dt.days
    peers = peers[peers["_distance"] <= 7 * PEER_WEEKS]

    profiles = []
    for _, g in peers.groupby("_date"):
        g = g.sort_values("_hour").drop_duplicates("_hour")
        if len(g) == 24:
            profiles.append(g.set_index("_hour")[DEMAND].reindex(range(24)).to_numpy(float))

    if len(profiles) < MIN_PEERS:
        raise RuntimeError(f"{region} {date.date()}: only {len(profiles)} usable peer days")
    return np.nanmedian(np.vstack(profiles), axis=0), len(profiles)

def anchored_peer_segment(observed, peer, h0, h1):
    hours = np.arange(h0, h1 + 1)
    repair_set = set(hours.tolist())
    unaffected = np.array([h not in repair_set for h in range(24)])

    denom = np.nansum(peer[unaffected] ** 2)
    scale = np.nansum(observed[unaffected] * peer[unaffected]) / denom if np.isfinite(denom) and denom > 0 else 1.0
    p = peer * scale
    seg = p[hours].copy()

    left = h0 - 1
    right = h1 + 1
    desired_first = observed[left] + (p[h0] - p[left])
    desired_last = observed[right] - (p[right] - p[h1])

    delta0 = desired_first - seg[0]
    delta1 = desired_last - seg[-1]
    w = np.linspace(0, 1, len(seg))
    seg += (1 - w) * delta0 + w * delta1
    return seg, scale

def csa_template_segment(observed, reference, h0, h1):
    left = h0 - 1
    right = h1 + 1
    hours_full = np.arange(left, right + 1)

    ref_line = np.linspace(reference[left], reference[right], len(hours_full))
    tgt_line = np.linspace(observed[left], observed[right], len(hours_full))
    ref_resid = reference[hours_full] - ref_line

    ref_amp = np.nanmax(reference) - np.nanmin(reference)
    tgt_amp = np.nanmax(observed) - np.nanmin(observed)
    amp_scale = tgt_amp / ref_amp if ref_amp > 0 else 1.0

    shaped = tgt_line + ref_resid * amp_scale
    return shaped[1:-1], amp_scale

def write_segment(region, date, h0, h1, values, method, reason, extra=None):
    if (region, date) in PROTECTED:
        raise RuntimeError(f"Attempt to modify protected date {region} {date.date()}")
    if len(values) != h1 - h0 + 1:
        raise RuntimeError("Replacement segment length mismatch")

    for j, hour in enumerate(range(h0, h1 + 1)):
        mask = (df[REGION] == region) & (df["_date"] == date) & (df["_hour"] == hour)
        if mask.sum() != 1:
            raise RuntimeError(f"{region} {date.date()} {hour:02d}: expected 1 row, got {int(mask.sum())}")

        idx = df.index[mask][0]
        old = float(df.at[idx, DEMAND])
        new = float(values[j])
        if not np.isfinite(new) or new <= 0:
            raise RuntimeError(f"Invalid replacement {new}")

        df.at[idx, DEMAND] = new
        month = pd.Period(date, freq="M")
        touched_by_month.setdefault((region, month), []).append(idx)

        row = {
            REGION: region,
            TIME: df.at[idx, TIME],
            "old_demand_gw": old,
            "preclosure_replacement_gw": new,
            "final_demand_gw": np.nan,
            "method": method,
            "reason": reason,
        }
        if extra:
            row.update(extra)
        repair_rows.append(row)

for region, date_s, h0, h1, reason in LOCAL_WINDOWS:
    date = pd.Timestamp(date_s)
    obs = day_profile(region, date)
    peer, npeers = same_weekday_peer(region, date)
    seg, scale = anchored_peer_segment(obs, peer, h0, h1)
    write_segment(
        region, date, h0, h1, seg,
        method="anchored_same_weekday_peer",
        reason=reason,
        extra={"peer_days": npeers, "shape_scale": scale},
    )

csa_reference = day_profile(CSA_REGION, CSA_REFERENCE_DATE)
for date in CSA_TARGET_DATES:
    obs = day_profile(CSA_REGION, date)
    seg, amp_scale = csa_template_segment(obs, csa_reference, CSA_START, CSA_END)
    write_segment(
        CSA_REGION, date, CSA_START, CSA_END, seg,
        method="accepted_2025-06-01_template",
        reason="remove artificial afternoon/evening depression while preserving double bump",
        extra={"reference_date": str(CSA_REFERENCE_DATE.date()), "shape_scale": amp_scale},
    )

for (region, month), idxs in touched_by_month.items():
    idxs = sorted(set(idxs))
    original_total = before.loc[(before[REGION] == region) & (before["_month"] == month), DEMAND].sum()
    current_total = df.loc[(df[REGION] == region) & (df["_month"] == month), DEMAND].sum()
    delta = original_total - current_total
    repair_sum = df.loc[idxs, DEMAND].sum()

    if repair_sum <= 0:
        raise RuntimeError(f"{region} {month}: non-positive repaired sum")

    factor = (repair_sum + delta) / repair_sum
    if not np.isfinite(factor) or factor <= 0:
        raise RuntimeError(f"{region} {month}: invalid closure factor {factor}")

    df.loc[idxs, DEMAND] *= factor

    closed = df.loc[(df[REGION] == region) & (df["_month"] == month), DEMAND].sum()
    if not np.isclose(closed, original_total, rtol=0, atol=1e-8):
        raise RuntimeError(f"{region} {month}: monthly closure failed {closed} vs {original_total}")

log = pd.DataFrame(repair_rows)
if not log.empty:
    lookup = df.set_index([REGION, TIME])[DEMAND]
    log["final_demand_gw"] = [
        float(lookup.loc[(r[REGION], pd.Timestamp(r[TIME]))])
        for _, r in log.iterrows()
    ]

if df[DEMAND].isna().any():
    raise RuntimeError("NaN introduced")
if (df[DEMAND] <= 0).any():
    raise RuntimeError("Non-positive demand introduced")

for region, date in PROTECTED:
    b = before[(before[REGION] == region) & (before["_date"] == date)].sort_values(TIME)[DEMAND].to_numpy()
    a = df[(df[REGION] == region) & (df["_date"] == date)].sort_values(TIME)[DEMAND].to_numpy()
    if len(b) and not np.array_equal(a, b):
        raise RuntimeError(f"Protected date changed: {region} {date.date()}")

out = df[original_columns].copy()
tmp = target.with_suffix(target.suffix + ".final.tmp")
out.to_csv(tmp, index=False)

check = pd.read_csv(tmp)
if len(check) != len(out):
    raise RuntimeError("Row-count mismatch on re-read")
if list(check.columns) != original_columns:
    raise RuntimeError("Schema mismatch on re-read")

log.to_csv(log_path, index=False)
tmp.replace(target)

print(f"Patched file: {target}")
print(f"Changed hourly rows: {len(log)}")
print(f"Repair log: {log_path}")
print()

print("Repairs by region/date:")
summary = (
    log.assign(date=pd.to_datetime(log[TIME]).dt.date)
       .groupby([REGION, "date"])
       .size()
       .rename("hours_changed")
)
print(summary.to_string())

print("\nMonthly energy check (difference should be ~0):")
for (region, month), idxs in sorted(touched_by_month.items(), key=lambda x: (x[0][0], str(x[0][1]))):
    b = before.loc[(before[REGION] == region) & (before["_month"] == month), DEMAND].sum()
    a = df.loc[(df[REGION] == region) & (df["_month"] == month), DEMAND].sum()
    print(f"{region:28s} {month}: {a-b:+.12f} GW-h")
PY

print "Done."
