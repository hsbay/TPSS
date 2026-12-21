#!/usr/bin/env python3
"""TES candidate-year seven-region stress test with explicit interregional transfer, canonical BESS plus modest pumped storage, using real 2025 chronology.

This runner deliberately separates geographic construction from chronological adequacy.

Annual demand geography
-----------------------
* Start from the authoritative control row's WEO Historical regional Electricity / Final demand.
* Define the 2038 candidate endpoint from WEO CPS 2050 Electricity /
  Final demand in each region, normalized to a seven-region share vector.
* For 2026-2037, linearly interpolate regional demand SHARES from the exact 2025 WEO
  Historical geography to that fixed 2038 candidate endpoint; 2038 and later hold the
  endpoint shares. The selected TES row still controls the exact global annual demand.
* Control/legacy demand chronology uses the monthly-corrected 2025 seven-region hourly file,
  whose monthly shares are anchored to Ember demand and annual totals are rescaled to WEO controls.
  Candidate transformed cases may still use the sector-aware uncontrolled or managed dispatcher.

Annual generation geography (v15e)
---------------------------------
* Historical control retains its WEO-based IPF allocation.
* Candidate technology portfolios are independent: solar and wind target CPS demand
  shares at 2038; hydro, nuclear and other-clean use historical growth corridors.
* Fossil generation retains historical shares during phaseout. Aggregate geographic
  deviations are diagnostic; no residual candidate IPF is applied.
* VRE capacity additions follow fixed regional 2025-to-2038 construction requirements;
  endpoint shares hold thereafter.
* Control-only accounting reconciliation is rounded to 100 kWh after raw validation;
  raw and normalized values and their difference are audited.

Chronology
----------
* Candidate hourly demand blends historical and transformed shapes through 2038,
  preserving annual regional demand. Managed flexibility never sees the PyPSA solution.
* 2025 ERA5 weather is retained. Regional historical VRE calibration transitions toward
  global calibration; separate bounded onshore/offshore factors preserve combined wind
  energy and enforce individual nameplate ceilings. Historical offshore mix is retained.
* Regions are connected by a data-driven superconnection network loaded from IN/TES_trans_supconn_*.csv.
* Each CSV row is a physical/plausible interregional interface or project. Multiple rows may connect the same superblock pair; they remain parallel PyPSA links and therefore aggregate naturally.
* Symmetric rows become two directed links; optional directional-capacity columns can represent asymmetric interfaces. A legacy peak-share mode is retained only for regression tests.
* Canonical TES BESS reference portfolio (65.39369453 TWh / 5.449474544 TW / 85% RTE) is scaled to the selected TES-export energy value and can be distributed by
  regional solar+wind generation share (default) or regional demand share (control), and uses
  cyclic state of charge to avoid an arbitrary Jan-1 starting-energy assumption.
* Nuclear and other-clean are treated as flat annual generation. Hydro has an exact
  annual energy budget and a regional power ceiling scaled from the 2025 non-pumped
  hydro fleet; candidate capacity scales with global TES hydro growth.

The output is a stress-test scenario reconstruction, not a forecast of exact hourly load or a detailed transmission expansion plan.
"""
from __future__ import annotations

import argparse
import math
import re
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

try:
    import pypsa
except ImportError as exc:
    pypsa = None
    PYPSA_IMPORT_ERROR = exc
else:
    PYPSA_IMPORT_ERROR = None

YEAR = 2039
WEATHER_YEAR = 2025
DEMAND_GEOGRAPHY_TARGET_YEAR = 2038
GEOGRAPHY_SCENARIO_POLICY = "cps"  # v15: consistent CPS geography
HOURS = 8760
PARENTS = [
    "North America",
    "Central and South America",
    "Europe",
    "Africa",
    "Middle East",
    "Eurasia",
    "Asia Pacific",
]
ENVELOPES = [5,10,15,20,25,30,40,50,60,70,80,90,100]

# Offshore-wind controls. Candidate-year offshore share is a share of TOTAL wind
# nameplate, not a growth percentage applied to the 2025 offshore stock.
# The default 15% is the accelerated central case; 17% is the supported upper
# sensitivity for this Playbook stress test. The 2025 control ignores this knob
# and instead preserves the observed regional 2025 onshore/offshore mix.
OFFSHORE_WIND_DEFAULT_SHARE = 0.15
OFFSHORE_WIND_MAX_SHARE = 1.00

# IRENA Renewable Capacity Statistics 2026, observed offshore wind at end-2025.
# Values are GW, mapped to the runner's seven WEO parent regions. Regions not
# listed had no material observed offshore wind in the IRENA 2025 control ledger.
OFFSHORE_WIND_2025_GW = {
    "North America": 0.171,
    "Central and South America": 0.0,
    "Europe": 38.598,
    "Africa": 0.0,
    "Middle East": 0.0,
    "Eurasia": 0.0,
    "Asia Pacific": 52.611,
}

# Approximate 2035 regional offshore market trajectory used ONLY as a normalized
# spatial weighting for candidate-year offshore capacity. The values represent
# stock implied by 2025 observed capacity plus GWEC 2026-35 regional additions;
# they are not imposed as absolute 2038 forecasts. The global offshore share
# remains the explicit scenario control.
OFFSHORE_WIND_2035_WEIGHT_GW = {
    "North America": 7.0,
    "Central and South America": 5.0,
    "Europe": 161.0,
    "Africa": 0.0,
    "Middle East": 0.0,
    "Eurasia": 0.0,
    "Asia Pacific": 246.0,
}

# Legacy synthetic transfer topology retained only for regression comparisons.
# The default execution path now reads explicit interface/project capacities from CSV.
TRANSFER_CORRIDORS = [
    ("North America", "Central and South America"),
    ("North America", "Europe"),
    ("Europe", "Africa"),
    ("Europe", "Middle East"),
    ("Europe", "Eurasia"),
    ("Africa", "Middle East"),
    ("Middle East", "Eurasia"),
    ("Middle East", "Asia Pacific"),
    ("Eurasia", "Asia Pacific"),
]
TRANSFER_DEFAULT_SHARE_OF_SMALLER_PEAK = 0.10
TRANSFER_DEFAULT_EFFICIENCY = .97
TRANSFER_DEFAULT_MARGINAL_COST = 0.00001
TRANSFER_DEFAULT_CAPACITY_MULTIPLIER = 1.0

REGION_ALIASES = {
    "NA": "North America",
    "North America": "North America",
    "C&S America": "Central and South America",
    "C&S America ": "Central and South America",
    "Central and South America": "Central and South America",
    "CSA": "Central and South America",
    "Europe": "Europe",
    "Africa": "Africa",
    "Middle East": "Middle East",
    "Eurasia": "Eurasia",
    "Asia Pacific": "Asia Pacific",
    "AP": "Asia Pacific",
}

# 2038 Canonical TES storage controls from the current TES ledger / prior validated runner.
BESS_E_TWH = 65.39369453
BESS_P_GW = 5449.474544
BESS_RTE = 0.85

# Pumped-storage hydropower diagnostic controls.
# IHA reports 201 GW globally installed at end-2025. Regional allocation uses
# IRENA pumped-hydro shares from the existing TPSS hydro inventory, scaled to
# this global control. Default 2038 growth is deliberately modest: 25% of the
# cumulative percentage growth of ordinary TES hydro from the authoritative control row.
# The empirical 201 GW value is a hard floor: candidate-year PSH may grow above
# it under the heuristic, but never falls below the observed control baseline.
PSH_2025_GLOBAL_GW = 201.0
PSH_DEFAULT_HOURS = 12.0
PSH_DEFAULT_RTE = 0.80
PSH_DEFAULT_HYDRO_GROWTH_FRACTION = 0.25

# Conventional-hydro dependable minimum used by TPSS adequacy dispatch.
# Proxy derivation: 80% dependable output * 45% share represented by the three
# largest hydro portfolios * 31.3% non-reservoir conventional-hydro share.
# This is a hard physical dispatch floor, not an economic preference.
HYDRO_HARD_FLOOR_SHARE = 0.80 * 0.45 * 0.313  # 0.11268 = 11.268%

# 2025-control dispatch proxies and reconstructed fossil fleet ceilings.
# Fossil p_nom is inferred from the upper edge of the credible hourly operating
# cluster in the 2025 control, then buffered by +10% chronology/data uncertainty
# and +7.5% capacity headroom: 1.10 * 1.075 = 1.1825.
FOSSIL_PNOM_BUFFER = 1.1825
FOSSIL_CREDIBLE_MAX_GW = {
    "Africa": {"coal": 128.0, "gas": 115.0, "oil_other_fossil": 126.0},
    "Asia Pacific": {"coal": 2139.95, "gas": 2122.44, "oil_other_fossil": 40.0},
    "Central and South America": {"coal": 152.0, "gas": 130.0, "oil_other_fossil": 127.46},
    "Eurasia": {"coal": 173.12, "gas": 158.98, "oil_other_fossil": 104.33},
    "Europe": {"coal": 438.33, "gas": 425.0, "oil_other_fossil": 343.51},
    "Middle East": {"coal": 0.0, "gas": 230.0, "oil_other_fossil": 230.0},
    "North America": {"coal": 705.0, "gas": 760.0, "oil_other_fossil": 506.0},
}

# Existing-fleet 2025 dispatch-cost proxies ($/MWh). These are dispatch-order
# controls, not new-build LCOE assumptions. Transmission and storage use the maximum active physical generation
# dispatch cost plus their existing marginal-cost premiums.
DISPATCH_COST = {
    "solar": 0.0,
    "wind": 0.0,
    "hydro": 5.0,
    "other_clean": 30.0,
    "gas": 31.5,
    "nuclear": 34.0,
    "coal": 72.5,
    "oil_other_fossil": 190.0,
}

# ISO3 -> seven-parent mapping used only if the audited seven-parent hourly file is absent.
PARENT_BY_ISO3: dict[str,str] = {}
def _add(parent: str, codes: str) -> None:
    for code in codes.split():
        PARENT_BY_ISO3[code] = parent
_add("North America", "USA CAN MEX")
_add("Central and South America", "COL PER ECU DOM PRI CRI SLV BRA ARG CHL PRY URY BOL")
_add("Europe", "DEU FRA ITA GBR ESP NOR SWE NLD FIN BEL AUT CHE PRT DNK IRL ISL LUX MLT POL CZE GRC ROU HUN BLR SRB BGR SVK HRV SVN LTU BIH ALB EST LVA XKX MKD MDA MNE TUR CYP ISR")
_add("Africa", "EGY MAR TUN ZAF NGA ETH KEN")
_add("Middle East", "SAU IRN ARE KWT OMN")
_add("Eurasia", "RUS KAZ UZB AZE TJK KGZ GEO ARM")
_add("Asia Pacific", "IND PAK BGD LKA CHN JPN KOR TWN MNG IDN VNM THA MYS PHL SGP KHM AUS NZL")


def require(ok: bool, msg: str) -> None:
    if not ok:
        raise ValueError(msg)


def root_from_script() -> Path:
    root = Path(__file__).resolve().parents[1]
    require(
        (root / "config/TES-export.csv").is_file()
        and (root / "IN").is_dir(),
        f"Invalid TPSS repository root: {root}",
    )
    return root


def exact_index() -> pd.DatetimeIndex:
    return pd.date_range("2025-01-01 00:00:00", periods=HOURS, freq="h")


def normalize(v: np.ndarray, label: str) -> np.ndarray:
    x = np.asarray(v, dtype=float)
    require(np.isfinite(x).all(), f"{label}: non-finite values")
    require((x >= 0).all(), f"{label}: negative values")
    s = float(x.sum())
    require(s > 0, f"{label}: zero annual sum")
    return x / s


def load_tes_year(path: Path, requested_year: int) -> dict[str, float | int | str]:
    """Load one year from the canonical multi-year TES export.

    CSV contract:
      * config/TES-export.csv is the canonical runtime export.
      * year 2025 is the authoritative control row and must exist exactly once.
      * zero or more candidate years may follow in any row order.
      * every year must be unique.
      * --year selects the matching row directly.

    This deliberately removes the old two-row control/candidate convention and all
    year-specific TES-export{year}.csv behavior.
    """
    df = pd.read_csv(path)
    require("year" in df.columns, f"{path}: missing required TES column year")
    require(len(df) >= 1, f"{path}: TES export is empty")

    years_num = pd.to_numeric(df["year"], errors="coerce")
    require(years_num.notna().all(), f"{path}: every TES row must have a numeric year")
    years = years_num.astype(int)
    require((years_num == years).all(), f"{path}: TES year values must be whole integers")
    require(not years.duplicated().any(),
            f"{path}: duplicate TES years are not allowed: {sorted(years[years.duplicated(keep=False)].unique().tolist())}")

    control_year = 2025
    require((years == control_year).sum() == 1,
            f"{path}: canonical TES export must contain exactly one {control_year} control row")
    require(int(requested_year) in set(years.tolist()),
            f"{path}: requested --year {requested_year} is not present; available years: {sorted(years.tolist())}")

    control = df.loc[years == control_year].iloc[0]
    r = df.loc[years == int(requested_year)].iloc[0]
    row_role = "control" if int(requested_year) == control_year else "candidate"

    def numeric(name: str, row: pd.Series = r) -> float:
        require(name in df.columns, f"{path}: missing required TES column {name}")
        value = pd.to_numeric(pd.Series([row[name]]), errors="coerce").iloc[0]
        require(pd.notna(value), f"{path}: year {int(row['year'])} has invalid {name}={row.get(name)}")
        return float(value)

    def nz(name: str) -> float:
        require(name in df.columns, f"{path}: missing required TES column {name}")
        value = pd.to_numeric(pd.Series([r[name]]), errors="coerce").iloc[0]
        return 0.0 if pd.isna(value) else float(value)

    def optional_numeric(name: str) -> float | None:
        if name not in df.columns:
            return None
        value = pd.to_numeric(pd.Series([r[name]]), errors="coerce").iloc[0]
        return None if pd.isna(value) else float(value)

    return {
        "row_role": row_role,
        "control_year": control_year,
        "selected_year": int(requested_year),
        "available_years": ",".join(str(y) for y in sorted(years.tolist())),
        "control_hydro_twh": numeric("hydro_generation_twh", control),
        "demand_twh": numeric("annual_demand_twh"),
        "final_generation_twh": numeric("final_generation_requirement_twh"),
        "storage_losses_twh": nz("storage_losses_twh"),
        "solar_twh": numeric("solar_generation_twh"),
        "wind_twh": numeric("wind_generation_twh"),
        "hydro_twh": numeric("hydro_generation_twh"),
        "nuclear_twh": numeric("nuclear_generation_twh"),
        "other_clean_twh": numeric("other_clean_generation_twh"),
        "coal_twh": nz("coal_generation_twh"),
        "gas_twh": nz("gas_generation_twh"),
        "oil_twh": nz("oil_other_fossil_generation_twh"),
        "solar_gw": numeric("solar_capacity_tw") * 1000.0,
        "wind_gw": numeric("wind_capacity_tw") * 1000.0,
        "existing_bess_energy_twh": numeric("existing_bess_energy_twh"),
        # Optional runtime controls. These are only enforced when the matching
        # CLI switch is explicitly requested.
        "tes_psh_power_gw": optional_numeric("psh_power_gw"),
        "tes_psh_duration_hours": optional_numeric("psh_duration_hours"),
        "tes_offshore_wind_share": optional_numeric("offshore_wind_share"),
    }

def weo_region_table(weo: pd.DataFrame, scenario: str, year: int, flow: str,
                     product: str) -> pd.Series:
    q = weo[(weo.SCENARIO == scenario) & (weo.CATEGORY == "Energy") &
            (weo.FLOW == flow) & (weo.PRODUCT == product) &
            (weo.UNIT == "TWh") & (weo.YEAR == year) & weo.REGION.isin(PARENTS)]
    require(q.REGION.is_unique, f"duplicate WEO rows: {scenario=} {year=} {flow=} {product=}")
    s = q.set_index("REGION").VALUE.astype(float).reindex(PARENTS)
    require(s.notna().all(), f"missing WEO rows: {scenario=} {year=} {flow=} {product=}")
    return s


def build_demand_targets(weo: pd.DataFrame, tes_demand_twh: float,
                         scenario_role: str, control_year: int, selected_year: int) -> pd.DataFrame:
    """Build annual regional demand controls before returning to the common dispatch path.

    The control keeps exact WEO Historical regional final-demand shares. Candidate years
    transition those SHARES linearly toward a fixed 2038 endpoint derived from the
    WEO CPS 2050 final demand. TES controls the global annual
    demand magnitude for every selected year. Years after 2038 hold the 2038 endpoint
    rather than extrapolating beyond it.
    """
    require(scenario_role in {"control", "candidate"}, f"invalid scenario role {scenario_role}")
    require(DEMAND_GEOGRAPHY_TARGET_YEAR > control_year,
            "demand geography target year must be later than control year")

    d_control = weo_region_table(weo, "Historical", control_year, "Final demand", "Electricity")
    control_share = d_control / d_control.sum()

    if scenario_role == "control":
        cps50 = pd.Series(np.nan, index=PARENTS)
        steps50 = pd.Series(np.nan, index=PARENTS)
        endpoint_weights = pd.Series(np.nan, index=PARENTS)
        endpoint_share = pd.Series(np.nan, index=PARENTS)
        chosen = pd.Series(f"Historical {control_year}", index=PARENTS, dtype=object)
        alpha = 0.0
        selected_share = control_share.copy()
    else:
        require(selected_year > control_year,
                f"candidate demand geography requires selected year > {control_year}; got {selected_year}")
        cps50 = weo_region_table(weo, "Current Policies Scenario", 2050, "Final demand", "Electricity")
        steps50 = weo_region_table(weo, "Stated Policies Scenario", 2050, "Final demand", "Electricity")
        require(GEOGRAPHY_SCENARIO_POLICY == "cps", "v15 demand policy is CPS-only")
        endpoint_weights = cps50.copy()
        endpoint_share = endpoint_weights / endpoint_weights.sum()
        chosen = pd.Series("CPS", index=PARENTS, dtype=object)
        alpha = min(1.0, max(0.0,
            (float(selected_year) - float(control_year)) /
            (float(DEMAND_GEOGRAPHY_TARGET_YEAR) - float(control_year))
        ))
        selected_share = (1.0 - alpha) * control_share + alpha * endpoint_share
        selected_share = selected_share / selected_share.sum()

    target = selected_share * tes_demand_twh
    out = pd.DataFrame({
        "region": PARENTS,
        "control_year": control_year,
        "selected_year": selected_year,
        "demand_geography_target_year": DEMAND_GEOGRAPHY_TARGET_YEAR,
        "demand_geography_interpolation_alpha": alpha,
        "weo_control_electricity_final_demand_twh": d_control.values,
        "weo_control_demand_share": control_share.values,
        "weo_cps_2050_electricity_final_demand_twh": cps50.values,
        "weo_steps_2050_electricity_final_demand_twh": steps50.values,
        "selected_weight_scenario": chosen.values,
        "candidate_endpoint_weight_electricity_final_demand_twh": endpoint_weights.values,
        "candidate_2038_endpoint_share": endpoint_share.values,
        # Compatibility fields retained for downstream audits. In candidate years these
        # now represent the effective selected-year interpolated geography, not raw 2050 weights.
        "selected_weight_electricity_final_demand_twh": (selected_share * tes_demand_twh).values,
        "selected_weight_share": selected_share.values,
        "tes_candidate_demand_twh": target.values,
    })
    out["tes_candidate_demand_share"] = out.tes_candidate_demand_twh / tes_demand_twh
    require(abs(float(out.tes_candidate_demand_twh.sum()) - float(tes_demand_twh)) < 1e-6,
            "regional demand targets do not close to TES global demand")
    require(abs(float(out.tes_candidate_demand_share.sum()) - 1.0) < 1e-12,
            "regional demand shares do not sum to one")
    return out

def bounded_relative_shares(raw: pd.Series, base: pd.Series, max_rel: float) -> pd.Series:
    """Normalize positive raw weights to sum 1 while keeping shares within +/-max_rel of base."""
    require(0 <= max_rel < 1, "max_rel must be in [0,1)")
    raw = raw.astype(float).reindex(PARENTS)
    base = base.astype(float).reindex(PARENTS)
    require((raw > 0).all() and (base > 0).all(), "bounded shares require positive weights")
    base = base / base.sum()
    lo = base * (1.0 - max_rel)
    hi = base * (1.0 + max_rel)
    require(float(lo.sum()) <= 1.0 + 1e-12 and float(hi.sum()) >= 1.0 - 1e-12,
            "share bounds cannot contain a unit-sum solution")

    # Find scale k such that sum(clip(k*raw, lo, hi)) == 1. Monotone in k.
    left, right = 0.0, 1.0
    def f(k: float) -> float:
        return float(np.clip((raw * k).to_numpy(), lo.to_numpy(), hi.to_numpy()).sum())
    while f(right) < 1.0:
        right *= 2.0
    for _ in range(200):
        mid = 0.5 * (left + right)
        if f(mid) < 1.0:
            left = mid
        else:
            right = mid
    vals = np.clip((raw * right).to_numpy(), lo.to_numpy(), hi.to_numpy())
    vals /= vals.sum()
    out = pd.Series(vals, index=PARENTS)
    # Numerical guard: the normalization above should not meaningfully break the band.
    require(((out >= lo - 1e-10) & (out <= hi + 1e-10)).all(), "bounded share projection failed")
    return out

def build_2025_parent_shapes(root: Path, demand_targets: pd.DataFrame) -> tuple[pd.DataFrame,pd.DataFrame]:
    idx = exact_index()
    t = demand_targets.set_index("region").tes_candidate_demand_twh
    existing = root / "config/demand/weo-regional-demand-2025-monthly-corrected-hourly.csv"
    if existing.exists():
        d = pd.read_csv(existing, parse_dates=["timestamp"])
        require({"timestamp","weo_region","demand_gw"} <= set(d.columns),
                f"{existing}: expected timestamp,weo_region,demand_gw")
        out = pd.DataFrame(index=idx)
        rows=[]
        for region in PARENTS:
            x = d[d.weo_region == region].copy().set_index("timestamp")
            require(len(x) == HOURS and x.index.is_unique and x.index.equals(idx),
                    f"{existing}: {region} not exact 2025 8760 chronology")
            shape = normalize(x.demand_gw.to_numpy(float), f"{region} load shape")
            out[region] = shape * float(t[region]) * 1000.0
            rows.append({"region":region,"shape_source":str(existing),
                         "source_annual_twh":float(x.demand_gw.sum()/1000.0),
                         "target_candidate_demand_twh":float(t[region])})
        return out, pd.DataFrame(rows)
    raise FileNotFoundError(f"Monthly-corrected seven-parent 2025 hourly demand file not found: {existing}")



def build_transformed_parent_shapes(root: Path, demand_targets: pd.DataFrame, load_case: str) -> tuple[pd.DataFrame,pd.DataFrame]:
    """Load a sector-aware chronology produced by build_tes2038_load_dispatcher.py."""
    require(load_case in {"uncontrolled", "managed"}, f"unsupported transformed load case: {load_case}")
    idx = exact_index()
    p = root / "config/demand" / f"TES2038-load-{load_case}-hourly.csv"
    require(p.exists(),
            f"transformed load file missing: {p}. Run bin/build_tes2038_load_dispatcher.py first")
    d = pd.read_csv(p, parse_dates=["timestamp"])
    require({"timestamp", "weo_region", "demand_gw"} <= set(d.columns),
            f"{p}: expected timestamp,weo_region,demand_gw")
    targets = demand_targets.set_index("region").tes_candidate_demand_twh.astype(float)
    out = pd.DataFrame(index=idx)
    rows=[]
    for region in PARENTS:
        x=d[d.weo_region == region].copy().set_index("timestamp")
        require(len(x)==HOURS and x.index.is_unique and x.index.equals(idx),
                f"{p}: {region} not exact 2025 8760 chronology")
        arr=x.demand_gw.to_numpy(float)
        require(np.isfinite(arr).all() and (arr >= 0).all(), f"{p}: invalid demand for {region}")
        actual=float(arr.sum()/1000.0)
        target=float(targets[region])
        require(actual > 0.0, f"{p}: {region} annual demand is non-positive")
        scale = target / actual
        arr = arr * scale
        scaled=float(arr.sum()/1000.0)
        require(abs(scaled-target) < 1e-6,
                f"{p}: {region} rescaled annual demand {scaled:.9f} TWh != target {target:.9f} TWh")
        out[region]=arr
        rows.append({"region":region,"shape_source":str(p),"load_case":load_case,
                     "source_annual_twh":actual,"target_candidate_demand_twh":target,
                     "annual_rescale_factor":scale,
                     "peak_gw":float(arr.max()),"load_factor":float(arr.mean()/arr.max())})
    return out,pd.DataFrame(rows)

def read_resource_cf(root: Path, solar_envelope: int, onshore_wind_envelope: int) -> tuple[pd.Series,pd.Series]:
    s = pd.read_csv(root / "config/era5_resource/weo-solar-siting-annual-2025.csv")
    w = pd.read_csv(root / "config/era5_resource/weo-wind-siting-annual-2025.csv")
    slabel = f"top{solar_envelope:02d}"
    wlabel = f"top{onshore_wind_envelope:02d}"
    ss = s[s.envelope == slabel].set_index("weo_region").annual_mean_cf.astype(float).reindex(PARENTS)
    ww = w[w.siting_label == wlabel].set_index("weo_region").mean_cf.astype(float).reindex(PARENTS)
    require(ss.notna().all(), f"missing annual ERA5 solar CF for {slabel}")
    require(ww.notna().all(), f"missing annual ERA5 onshore-wind CF for {wlabel}")
    return ss, ww


def read_offshore_wind_cf(root: Path, envelope: int) -> pd.Series:
    p = root / "config/era5_resource/weo-wind-offshore-siting-annual-2025.csv"
    require(p.exists(), f"missing offshore-wind annual ERA5 file: {p}")
    d = pd.read_csv(p)
    label = f"top{envelope:02d}"
    q = d[(d["siting_label"] == label) & (d["profile_class"] == "offshore")]
    out = q.set_index("weo_region").mean_cf.astype(float).reindex(PARENTS)
    require(out.notna().all(), f"missing offshore annual ERA5 CF for {label}")
    return out


def offshore_candidate_shares(root: Path, offshore_envelope: int, reference_share: pd.Series, offshore_resource_tilt: float = 0.15) -> pd.Series:
    """Blend 2035 offshore market-trajectory geography with ERA5 offshore resource geography.

    tilt=0 preserves the existing 2035 market-weight allocation exactly.
    tilt=1 uses a demand-weighted offshore-resource allocation. Intermediate values
    linearly blend the two normalized regional share vectors. Global offshore GW
    remains fixed by --offshore-wind-share.
    """
    require(0.0 <= offshore_resource_tilt <= 1.0,
            "offshore_resource_tilt must be between 0 and 1")
    market = pd.Series(OFFSHORE_WIND_2035_WEIGHT_GW, dtype=float).reindex(PARENTS).fillna(0.0)
    require((market >= 0.0).all() and float(market.sum()) > 0.0, "invalid candidate offshore regional weights")
    market = market / market.sum()

    # Resource-weighted signal anchored to the run's existing regional wind target
    # geography. This keeps the offshore tilt independent without allowing pure-CF
    # concentration into a single region.
    cf = read_offshore_wind_cf(root, offshore_envelope)
    reference_share = reference_share.reindex(PARENTS).astype(float).clip(lower=0.0)
    require(float(reference_share.sum()) > 0.0, "invalid offshore reference shares")
    reference_share = reference_share / reference_share.sum()
    resource = (reference_share * cf).clip(lower=0.0)
    require(float(resource.sum()) > 0.0, "invalid offshore resource weights")
    resource = resource / resource.sum()

    out = (1.0-offshore_resource_tilt)*market + offshore_resource_tilt*resource
    return out / out.sum()


def control_hydro_inventory_path(root: Path, control_year: int) -> Path:
    """Resolve hydro geography for the authoritative control year without silently substituting another year."""
    candidates = [
        root / f"config/hydro/hydro-constrained-regional-inventory-{control_year}.csv",
        root / f"config/hydro/hydro-constrained-regional-inventory.csv",
    ]
    if control_year == WEATHER_YEAR:
        candidates.append(root / "config/hydro/hydro-constrained-regional-inventory-2025.csv")
    path = next((x for x in candidates if x.exists()), None)
    require(path is not None,
            f"no hydro inventory found for authoritative control year {control_year}; checked: " +
            ", ".join(str(x) for x in candidates))
    return path


def build_control_generation_matrix(root: Path, weo: pd.DataFrame, tes: dict[str,float],
                                    demand_targets: pd.DataFrame, control_year: int) -> tuple[pd.DataFrame,pd.DataFrame]:
    """Build the control regional generation split from WEO Historical geography.

    The authoritative control keeps WEO Historical regional *generation* geography as the
    row control. It does NOT force each region's annual generation to equal its annual demand.
    Exact TES world technology totals remain hard column controls. Because the published WEO
    regional totals and TES/world totals differ by only a few hundredths of a TWh from rounding,
    the WEO regional row totals receive one uniform global scaling factor solely to reconcile
    that published rounding difference; their relative geography is otherwise unchanged.

    Hydro and other-clean are split inside the WEO renewable residual while preserving both
    the fixed regional row totals and exact TES global technology columns.
    """
    q = weo[(weo.SCENARIO == "Historical") & (weo.CATEGORY == "Energy") &
            (weo.FLOW == "Electricity generation") & (weo.UNIT == "TWh") &
            (weo.YEAR == control_year) & weo.REGION.isin(PARENTS)]
    p = q.pivot_table(index="REGION", columns="PRODUCT", values="VALUE", aggfunc="first").reindex(PARENTS)
    for c in ["Total", "Coal", "Natural gas", "Nuclear", "Renewables", "Solar PV", "Wind"]:
        require(c in p.columns and p[c].notna().all(),
                f"WEO Historical {control_year} regional generation missing {c}")

    raw = pd.DataFrame(index=PARENTS)
    raw["solar_twh"] = p["Solar PV"].astype(float).clip(lower=0.0)
    raw["wind_twh"] = p["Wind"].astype(float).clip(lower=0.0)
    raw["nuclear_twh"] = p["Nuclear"].astype(float).clip(lower=0.0)
    raw["renewable_residual_twh"] = (p["Renewables"] - p["Solar PV"] - p["Wind"]).astype(float).clip(lower=0.0)
    raw["coal_twh"] = p["Coal"].astype(float).clip(lower=0.0)
    raw["gas_twh"] = p["Natural gas"].astype(float).clip(lower=0.0)
    raw["oil_twh"] = (p["Total"] - p["Coal"] - p["Natural gas"] - p["Nuclear"] - p["Renewables"]).astype(float).clip(lower=0.0)

    physical_cols = pd.Series({
        "solar_twh": tes["solar_twh"],
        "wind_twh": tes["wind_twh"],
        "nuclear_twh": tes["nuclear_twh"],
        "renewable_residual_twh": tes["hydro_twh"] + tes["other_clean_twh"],
        "coal_twh": tes["coal_twh"],
        "gas_twh": tes["gas_twh"],
        "oil_twh": tes["oil_twh"],
    }, dtype=float)

    demand_rows = demand_targets.set_index("region").tes_candidate_demand_twh.astype(float).reindex(PARENTS)

    # WEO regional generation is the authoritative spatial row control. The only adjustment
    # is a uniform sub-ppm scaling needed because published regional totals sum to a few
    # hundredths of a TWh different from the exact TES technology-column total.
    weo_rows_raw = p["Total"].astype(float).reindex(PARENTS)
    require(weo_rows_raw.notna().all() and (weo_rows_raw > 0.0).all(),
            f"invalid WEO Historical {control_year} regional Total generation rows")
    row_scale = float(physical_cols.sum() / weo_rows_raw.sum())
    physical_rows = weo_rows_raw * row_scale
    require(abs(float(physical_rows.sum() - physical_cols.sum())) < 1e-6,
            "control WEO-generation row totals and TES technology columns do not close after rounding reconciliation")

    # Balance technology geography to exact TES world columns while preserving WEO regional
    # generation row totals. This is an IPF disaggregation problem, not a demand rebalance.
    positive = physical_cols[physical_cols > 1e-12].index.tolist()
    balanced7 = pd.DataFrame(0.0, index=PARENTS, columns=physical_cols.index)
    if positive:
        seed = raw[positive].clip(lower=1e-12)
        balanced7.loc[:, positive] = ipf_balance(seed, physical_rows, physical_cols[positive])

    # Split the balanced hydro+other-clean residual while preserving both row totals and TES columns.
    hp = control_hydro_inventory_path(root, control_year)
    h = pd.read_csv(hp).set_index("weo_region").reindex(PARENTS)
    hydro_seed = h.hydro_generation_baseline_twh.astype(float)
    require(hydro_seed.notna().all() and (hydro_seed > 0).all(), "invalid regional hydro baseline")
    residual_raw = raw["renewable_residual_twh"].clip(lower=1e-12)
    other_seed = (residual_raw - hydro_seed).clip(lower=1e-12)
    split_seed = pd.DataFrame({"hydro_twh": hydro_seed, "other_clean_twh": other_seed}, index=PARENTS)
    split_cols = pd.Series({"hydro_twh": tes["hydro_twh"], "other_clean_twh": tes["other_clean_twh"]})
    split_rows = balanced7["renewable_residual_twh"]
    split = ipf_balance(split_seed, split_rows, split_cols)

    gen = pd.DataFrame(index=PARENTS)
    gen["solar_twh"] = balanced7["solar_twh"]
    gen["wind_twh"] = balanced7["wind_twh"]
    gen["hydro_twh"] = split["hydro_twh"]
    gen["nuclear_twh"] = balanced7["nuclear_twh"]
    gen["other_clean_twh"] = split["other_clean_twh"]
    gen["coal_twh"] = balanced7["coal_twh"]
    gen["gas_twh"] = balanced7["gas_twh"]
    gen["oil_twh"] = balanced7["oil_twh"]
    gen["rounding_reconciliation_twh"] = 0.0

    audit = pd.DataFrame(index=PARENTS)
    audit["geography_mode"] = f"control-WEO-Historical-{control_year}-generation-fixed"
    audit["demand_share"] = demand_rows / demand_rows.sum()
    audit["solar_share"] = gen.solar_twh / max(float(gen.solar_twh.sum()), 1e-12)
    audit["wind_share"] = gen.wind_twh / max(float(gen.wind_twh.sum()), 1e-12)
    audit["generation_share"] = gen.drop(columns=["rounding_reconciliation_twh"]).sum(axis=1) / physical_cols.sum()
    audit["raw_generation_twh"] = weo_rows_raw
    audit["balanced_physical_generation_twh"] = gen.drop(columns=["rounding_reconciliation_twh"]).sum(axis=1)
    audit["weo_row_rounding_scale"] = row_scale
    audit["rounding_reconciliation_twh"] = physical_rows - weo_rows_raw
    audit["annual_generation_minus_demand_twh"] = gen.sum(axis=1) - demand_rows
    audit["share_bounds_pass"] = True
    return gen, audit


def bounded_growth_endpoint(hist, total, demand, width, years=13):
    """Weighted least squares projection with exact total and regional CAGR bounds."""
    require(total > 0 and hist.sum() > 0 and width >= 0, "invalid growth inputs")
    rate = (total / hist.sum()) ** (1 / years) - 1
    lo = hist * max(0, 1 + rate - width) ** years
    hi = hist * (1 + rate + width) ** years
    require(lo.sum() <= total + 1e-8 and hi.sum() >= total - 1e-8, "growth bounds infeasible")
    target = demand * total
    # minimize sum((x-target)^2 / demand), subject to box and sum
    left, right = float(((lo-target)/demand).min())-1, float(((hi-target)/demand).max())+1
    for _ in range(120):
        mid = (left+right)/2
        x = (target+mid*demand).clip(lower=lo, upper=hi)
        if x.sum() < total: left = mid
        else: right = mid
    x = (target+(left+right)/2*demand).clip(lower=lo, upper=hi)
    require(abs(x.sum()-total)<1e-7, "growth endpoint closure failed")
    return x, lo, hi, rate


def build_independent_generation(tes, demand_targets, historical_gen, endpoint_tes, widths, max_share_variance):
    dt = demand_targets.set_index("region").reindex(PARENTS)
    d = dt.candidate_2038_endpoint_share.astype(float)
    alpha = float(dt.demand_geography_interpolation_alpha.iloc[0])
    cols = ["solar_twh","wind_twh","hydro_twh","nuclear_twh","other_clean_twh","coal_twh","gas_twh","oil_twh"]
    gen = pd.DataFrame(index=PARENTS, columns=cols, dtype=float)
    geo = pd.DataFrame(index=PARENTS)
    geo["endpoint_scenario"] = "CPS"
    geo["interpolation_alpha"] = alpha
    geo["demand_share"] = dt.tes_candidate_demand_share
    geo["preferred_generation_share"] = geo.demand_share
    geo["max_allowed_relative_deviation"] = max_share_variance
    for col in cols:
        hist = historical_gen[col].reindex(PARENTS).astype(float)
        hs = hist/hist.sum() if hist.sum()>0 else d
        es = d if col in ("solar_twh","wind_twh") else hs
        if col in widths:
            x,lo,hi,rate = bounded_growth_endpoint(hist, float(endpoint_tes[col]), d, widths[col])
            es = x/x.sum()
            geo["endpoint_lower_"+col]=lo
            geo["endpoint_upper_"+col]=hi
            geo["endpoint_cagr_"+col]=(x/hist.replace(0,np.nan))**(1/13)-1
        blend=(1-alpha)*hs+alpha*es
        gen[col]=blend*float(tes[col])
        geo["endpoint_seed_"+col]=es
        geo["blended_seed_"+col]=blend
    return gen, geo.reset_index().rename(columns={"index":"region"})

def ipf_balance(seed: pd.DataFrame, row_targets: pd.Series, col_targets: pd.Series,
                tol: float=1e-10, max_iter: int=100000) -> pd.DataFrame:
    x = seed.to_numpy(float).copy()
    require((x > 0).all(), "IPF seed must be strictly positive")
    r = row_targets.reindex(seed.index).to_numpy(float)
    c = col_targets.reindex(seed.columns).to_numpy(float)
    require(abs(r.sum()-c.sum()) < 1e-6, f"IPF row/column totals differ by {r.sum()-c.sum()} TWh")
    for _ in range(max_iter):
        x *= (r / x.sum(axis=1))[:,None]
        x *= (c / x.sum(axis=0))[None,:]
        err = max(float(np.max(np.abs(x.sum(axis=1)-r))), float(np.max(np.abs(x.sum(axis=0)-c))))
        if err <= tol:
            out = pd.DataFrame(x,index=seed.index,columns=seed.columns)
            return out
    raise RuntimeError("IPF did not converge")


def find_vre_column(cols: list[str], region: str, envelope: int, solar: bool) -> str:
    token=f"top{envelope:02d}"
    if solar:
        aliases={
            "North America":"NA", "Central and South America":"CSA", "Europe":"EUR",
            "Africa":"AFR", "Middle East":"ME", "Eurasia":"EUA", "Asia Pacific":"AP",
        }
        exact=f"{aliases[region]}_{token}"
        if exact in cols: return exact
    exact=f"{region}__{token}"
    if exact in cols: return exact
    cand=[c for c in cols if token.lower() in c.lower() and re.sub(r"[^a-z0-9]","",region.lower()) in re.sub(r"[^a-z0-9]","",c.lower())]
    require(bool(cand),f"no {'solar' if solar else 'wind'} column for {region} {token}")
    return cand[0]


def bounded_wind_factors(land, sea, land_cap, sea_cap, preferred, target_gwh):
    """Preserve combined energy, with independent profile multiplier bounds."""
    e = np.array([land.sum()*land_cap, sea.sum()*sea_cap], dtype=float)
    upper = np.array([1/max(float(land.max()), 1e-30), 1/max(float(sea.max()), 1e-30)])
    require(target_gwh >= 0 and target_gwh <= float(e @ upper)+1e-7,
            f"wind energy infeasible: target={target_gwh:.9f} GWh, ceiling={e @ upper:.9f} GWh")
    f = np.minimum(preferred, upper)
    # Reallocate energy only to available headroom, not by clipping hourly output.
    residual = target_gwh - float(e @ f)
    room = upper-f if residual >= 0 else f
    available = float(e @ room)
    if abs(residual) > 1e-8:
        require(available > 0 and abs(residual) <= available+1e-7, "wind calibration headroom exhausted")
        f = f + np.sign(residual)*room*min(1.0, abs(residual)/available)
    require(abs(float(e @ f)-target_gwh)<=1e-6, "wind calibration energy mismatch")
    return float(f[0]), float(f[1])


def build_control_vre(root: Path, gen: pd.DataFrame, tes: dict[str,float], solar_envelope: int,
                       onshore_wind_envelope: int, offshore_wind_envelope: int, control_year: int):
    """Use 2025 control VRE geography, preserving the observed regional offshore-wind mix."""
    idx = exact_index()
    sp = root / "config/era5_resource/weo-solar-siting-hourly-2025-expanded.csv"
    wp = root / "config/era5_resource/weo-wind-onshore-siting-hourly-2025-expanded.csv"
    op = root / "config/era5_resource/weo-wind-offshore-siting-hourly-2025-expanded.csv"
    sd = pd.read_csv(sp, parse_dates=["timestamp"]).set_index("timestamp")
    wd = pd.read_csv(wp, parse_dates=["timestamp"]).set_index("timestamp")
    od = pd.read_csv(op, parse_dates=["timestamp"]).set_index("timestamp")
    require(sd.index.equals(idx) and wd.index.equals(idx) and od.index.equals(idx),
            "VRE files not exact 2025 chronology")

    cap_path = root / "config" / f"weo-regional-vre-capacity-{control_year}.csv"
    if not cap_path.exists() and control_year == WEATHER_YEAR:
        cap_path = root / "config/weo-regional-vre-capacity-2025.csv"
    require(cap_path.exists(),
            f"control VRE-capacity geography missing for control year {control_year}: {cap_path}")
    cap = pd.read_csv(cap_path).set_index("weo_region").reindex(PARENTS)
    require(cap.notna().all().all(), f"missing regional VRE capacity geography in {cap_path}")
    solar_candidates=[c for c in cap.columns if c.startswith("solar_capacity_") and c.endswith("_gw")]
    wind_candidates=[c for c in cap.columns if c.startswith("wind_capacity_") and c.endswith("_gw")]
    require(len(solar_candidates)==1 and len(wind_candidates)==1,
            f"{cap_path}: expected one solar_capacity_*_gw and one wind_capacity_*_gw column")
    solar_col=solar_candidates[0]; wind_col=wind_candidates[0]
    cap["solar_allocated_gw"] = cap[solar_col] / cap[solar_col].sum() * tes["solar_gw"]
    cap["wind_allocated_gw"] = cap[wind_col] / cap[wind_col].sum() * tes["wind_gw"]

    # Preserve the observed 2025 offshore fraction INSIDE each region's actual/control
    # wind capacity geography. This keeps the control fixed to what existed rather than
    # applying the candidate offshore scenario knob retroactively.
    source_wind = cap[wind_col].astype(float)
    observed_offshore = pd.Series(OFFSHORE_WIND_2025_GW, dtype=float).reindex(PARENTS).fillna(0.0)
    require((source_wind > 0.0).all(), f"{cap_path}: regional control wind capacity must be positive")
    require((observed_offshore <= source_wind + 1e-9).all(),
            "observed 2025 offshore capacity exceeds regional total wind capacity control")
    offshore_fraction = (observed_offshore / source_wind).clip(lower=0.0, upper=1.0)
    cap["wind_offshore_allocated_gw"] = cap["wind_allocated_gw"] * offshore_fraction
    cap["wind_onshore_allocated_gw"] = cap["wind_allocated_gw"] - cap["wind_offshore_allocated_gw"]

    solar = pd.DataFrame(index=idx); wind = pd.DataFrame(index=idx); rows=[]
    for region in PARENTS:
        sc = find_vre_column(list(sd.columns), region, solar_envelope, True)
        wc = find_vre_column(list(wd.columns), region, onshore_wind_envelope, False)
        oc = find_vre_column(list(od.columns), region, offshore_wind_envelope, False)
        sraw = sd[sc].to_numpy(float)
        wland = wd[wc].to_numpy(float)
        woff = od[oc].to_numpy(float)
        scap = float(cap.loc[region, "solar_allocated_gw"])
        won = float(cap.loc[region, "wind_onshore_allocated_gw"])
        woffcap = float(cap.loc[region, "wind_offshore_allocated_gw"])
        wcap = won + woffcap
        sg = float(gen.loc[region, "solar_twh"]) * 1000.0
        wg = float(gen.loc[region, "wind_twh"]) * 1000.0
        sden = float(np.sum(sraw * scap))
        require(sden > 0, f"{region}: invalid control solar denominator")
        sf = sg / sden
        # Regional control calibration preserves the balanced 2025 wind energy while
        # mixing observed onshore/offshore capacity shares with their distinct weather.
        wden = float(np.sum(wland * won + woff * woffcap))
        require(wden > 0, f"{region}: invalid control wind denominator")
        wf = wg / wden
        scf = sraw * sf
        wfon, wfoff = bounded_wind_factors(wland, woff, won, woffcap, wf, wg)
        wind_avail = wland * won * wfon + woff * woffcap * wfoff
        solar[region] = scf * scap
        wind[region] = wind_avail
        wind_pu = wind_avail / max(wcap, 1e-12)
        rows.append({
            "region": region, "envelope": f"solar-top{solar_envelope:02d}/onshore-top{onshore_wind_envelope:02d}/offshore-top{offshore_wind_envelope:02d}",
            "solar_envelope": solar_envelope, "onshore_wind_envelope": onshore_wind_envelope, "offshore_wind_envelope": offshore_wind_envelope,
            "vre_mode": "control-capacity-geography-with-observed-offshore",
            "solar_column": sc, "wind_onshore_column": wc, "wind_offshore_column": oc,
            "solar_capacity_gw": scap, "wind_capacity_gw": wcap,
            "wind_onshore_capacity_gw": won, "wind_offshore_capacity_gw": woffcap,
            "wind_offshore_share": (woffcap / wcap if wcap > 0 else 0.0),
            "solar_target_twh": sg/1000.0, "wind_target_twh": wg/1000.0,
            "solar_available_twh": float(solar[region].sum()/1000.0),
            "wind_available_twh": float(wind[region].sum()/1000.0),
            "solar_global_calibration": sf, "wind_global_calibration": wf,
            "solar_max_pu": float(np.max(scf)), "wind_max_pu": float(np.max(wind_pu)),
            "wind_onshore_calibration": wfon, "wind_offshore_calibration": wfoff,
            "wind_onshore_max_pu": float(np.max(wland)*wfon),
            "wind_offshore_max_pu": float(np.max(woff)*wfoff),
            "capacity_ceiling_pass": bool(np.max(scf) <= 1+1e-9 and np.max(wind_pu) <= 1+1e-9
                and (won == 0 or np.max(wland)*wfon <= 1+1e-9)
                and (woffcap == 0 or np.max(woff)*wfoff <= 1+1e-9)),
        })
    return {"solar":solar,"wind":wind,
            "solar_capacity":cap["solar_allocated_gw"],"wind_capacity":cap["wind_allocated_gw"]}, pd.DataFrame(rows)

def allocate_capacity_additions(historical, endpoint_share, total, endpoint_total, year, label):
    """Allocate net additions against fixed endpoint construction requirements."""
    start = float(historical.sum())
    end = endpoint_share * endpoint_total
    if year >= 2038:
        return endpoint_share * total
    require(endpoint_total > start, f"{label}: endpoint global capacity must exceed historical capacity")
    additions = end - historical
    require(bool((additions >= -1e-8).all()), f"{label}: endpoint requires regional retirement")
    require(start - 1e-8 <= total <= endpoint_total + 1e-8,
            f"{label}: annual global capacity outside historical-to-endpoint range")
    return historical + additions * ((total-start)/(endpoint_total-start))

def build_vre(root: Path, gen: pd.DataFrame, tes: dict[str,float], solar_envelope: int,
              onshore_wind_envelope: int, offshore_wind_envelope: int,
              offshore_wind_share: float = OFFSHORE_WIND_DEFAULT_SHARE,
              offshore_resource_tilt: float = 0.15,
              *, geo_audit, historical_vre_audit, endpoint_tes, endpoint_offshore_share):
    idx=exact_index()
    require(0.0 <= offshore_wind_share <= OFFSHORE_WIND_MAX_SHARE + 1e-12,
            f"offshore wind share must be in [0,{OFFSHORE_WIND_MAX_SHARE:.2f}]")
    sp=root/"config/era5_resource/weo-solar-siting-hourly-2025-expanded.csv"
    wp=root/"config/era5_resource/weo-wind-onshore-siting-hourly-2025-expanded.csv"
    op=root/"config/era5_resource/weo-wind-offshore-siting-hourly-2025-expanded.csv"
    sd=pd.read_csv(sp,parse_dates=["timestamp"]).set_index("timestamp")
    wd=pd.read_csv(wp,parse_dates=["timestamp"]).set_index("timestamp")
    od=pd.read_csv(op,parse_dates=["timestamp"]).set_index("timestamp")
    require(sd.index.equals(idx) and wd.index.equals(idx) and od.index.equals(idx),
            "VRE files not exact 2025 chronology")
    solar_cf_annual,wind_land_cf_annual=read_resource_cf(root,solar_envelope,onshore_wind_envelope)
    wind_offshore_cf_annual=read_offshore_wind_cf(root,offshore_wind_envelope)

    # Capacity geography is independent of the current-year generation balance.
    geo = geo_audit.set_index("region").reindex(PARENTS)
    hist = historical_vre_audit.set_index("region").reindex(PARENTS)
    alpha = float(geo.interpolation_alpha.iloc[0])
    def unit(x):
        require(bool((x >= 0).all()) and float(x.sum()) > 0, "invalid capacity weights")
        return x / x.sum()
    def blend_capacity(column, endpoint, total, endpoint_total):
        return allocate_capacity_additions(hist[column], unit(endpoint), total,
                                           endpoint_total, tes["selected_year"], column)
    solar_endpoint = geo.endpoint_seed_solar_twh / pd.Series({r: sd[find_vre_column(list(sd.columns),r,solar_envelope,True)].sum() for r in PARENTS})
    wind_endpoint = geo.endpoint_seed_wind_twh / wind_land_cf_annual
    offshore_endpoint = offshore_candidate_shares(root, offshore_wind_envelope,
        geo.endpoint_seed_wind_twh, offshore_resource_tilt)
    offshore_global_gw = tes["wind_gw"] * offshore_wind_share
    onshore_global_gw = tes["wind_gw"] - offshore_global_gw
    land_hours = pd.Series({r: wd[find_vre_column(list(wd.columns),r,onshore_wind_envelope,False)].sum() for r in PARENTS})
    sea_hours = pd.Series({r: od[find_vre_column(list(od.columns),r,offshore_wind_envelope,False)].sum() for r in PARENTS})
    end_sea = unit(offshore_endpoint) * endpoint_tes["wind_gw"] * endpoint_offshore_share
    end_land_total = endpoint_tes["wind_gw"] * (1-endpoint_offshore_share)
    target_share = geo.endpoint_seed_wind_twh
    raw_total = (end_land_total + (end_sea*sea_hours/land_hours).sum()) / (target_share/land_hours).sum()
    end_land = (target_share*raw_total-end_sea*sea_hours)/land_hours
    require(bool((end_land >= 0).all()), "demand-proportional wind endpoint incompatible with offshore allocation")
    wind_endpoint = end_land
    scap = blend_capacity("solar_capacity_gw", solar_endpoint, tes["solar_gw"], endpoint_tes["solar_gw"])
    woncap = blend_capacity("wind_onshore_capacity_gw", wind_endpoint, onshore_global_gw, endpoint_tes["wind_gw"] * (1-endpoint_offshore_share))
    woffcap = blend_capacity("wind_offshore_capacity_gw", offshore_endpoint, offshore_global_gw, endpoint_tes["wind_gw"] * endpoint_offshore_share)
    offshore_share_regional = unit(woffcap) if offshore_global_gw > 0 else unit(offshore_endpoint)
    wcap = woncap + woffcap

    # A single global calibration factor for wind preserves the relative chronology and
    # CF differences between land/offshore profiles while closing exact TES world wind TWh.
    # Calibrate against the actual hourly profiles, not rounded annual summaries.
    sraw_total = sum(float(sd[find_vre_column(list(sd.columns), r, solar_envelope, True)].sum()) * float(scap[r]) for r in PARENTS) / 1000.0
    wraw_total = sum(float(wd[find_vre_column(list(wd.columns), r, onshore_wind_envelope, False)].sum()) * float(woncap[r]) + float(od[find_vre_column(list(od.columns), r, offshore_wind_envelope, False)].sum()) * float(woffcap[r]) for r in PARENTS) / 1000.0
    require(sraw_total > 0 and wraw_total > 0, "invalid hourly VRE calibration denominator")
    sf=tes["solar_twh"]/sraw_total
    wf=tes["wind_twh"]/wraw_total

    # Blend regional historical calibration toward global calibration, then
    # renormalize against current capacity-weighted hourly resource energy.
    sr=pd.Series({r: float(sd[find_vre_column(list(sd.columns),r,solar_envelope,True)].sum())*scap[r]/1000 for r in PARENTS})
    wr=(land_hours*woncap+sea_hours*woffcap)/1000
    def transition_factors(raw, historical, global_factor, target):
        if alpha >= 1.0:
            return pd.Series(global_factor,index=PARENTS)
        factors=(1-alpha)*historical.astype(float)+alpha*global_factor
        denominator=float((raw*factors).sum())
        require(denominator>0 and np.isfinite(denominator),"invalid transition calibration")
        return factors*(target/denominator)
    sf_region=transition_factors(sr,hist.solar_global_calibration,sf,tes["solar_twh"])
    wf_region=transition_factors(wr,hist.wind_global_calibration,wf,tes["wind_twh"])
    solar=pd.DataFrame(index=idx); wind=pd.DataFrame(index=idx); rows=[]
    for region in PARENTS:
        sf=float(sf_region[region]); wf=float(wf_region[region])
        sc=find_vre_column(list(sd.columns),region,solar_envelope,True)
        wc=find_vre_column(list(wd.columns),region,onshore_wind_envelope,False)
        oc=find_vre_column(list(od.columns),region,offshore_wind_envelope,False)
        scf=sd[sc].to_numpy(float)*sf
        land_raw=wd[wc].to_numpy(float)
        sea_raw=od[oc].to_numpy(float)
        wfon,wfoff=bounded_wind_factors(land_raw,sea_raw,float(woncap[region]),float(woffcap[region]),wf,float(wr[region])*wf*1000)
        wland=land_raw*wfon
        woff=sea_raw*wfoff
        solar[region]=scf*float(scap[region])
        wind_avail=wland*float(woncap[region])+woff*float(woffcap[region])
        wind[region]=wind_avail
        total_wcap=float(wcap[region])
        wind_pu=wind_avail/max(total_wcap,1e-12)
        rows.append({
            "region":region,
            "solar_envelope":f"top{solar_envelope:02d}",
            "wind_onshore_envelope":f"top{onshore_wind_envelope:02d}",
            "wind_offshore_envelope":f"top{offshore_wind_envelope:02d}",
            "solar_column":sc,"wind_onshore_column":wc,"wind_offshore_column":oc,
            "solar_mean_cf_raw":float(solar_cf_annual[region]),
            "wind_onshore_mean_cf_raw":float(wind_land_cf_annual[region]),
            "wind_offshore_mean_cf_raw":float(wind_offshore_cf_annual[region]),
            "solar_capacity_gw":float(scap[region]),"wind_capacity_gw":total_wcap,
            "wind_onshore_capacity_gw":float(woncap[region]),
            "wind_offshore_capacity_gw":float(woffcap[region]),
            "wind_offshore_share_global":offshore_wind_share,
            "wind_offshore_regional_weight":float(offshore_share_regional[region]),
            "wind_offshore_resource_tilt":offshore_resource_tilt,
            "solar_target_twh":float(gen.loc[region,"solar_twh"]),
            "wind_target_twh":float(gen.loc[region,"wind_twh"]),
            "solar_available_twh":float(solar[region].sum()/1000.0),
            "wind_available_twh":float(wind[region].sum()/1000.0),
            "solar_global_calibration":sf,"wind_global_calibration":wf,
            "wind_onshore_calibration":wfon,"wind_offshore_calibration":wfoff,
            "calibration_interpolation_alpha":alpha,
            "solar_max_pu":float(np.max(scf)),"wind_max_pu":float(np.max(wind_pu)),
            "wind_onshore_max_pu":float(np.max(wland)),
            "wind_offshore_max_pu":float(np.max(woff)),
            "capacity_ceiling_pass":bool(np.max(scf)<=1+1e-9 and np.max(wind_pu)<=1+1e-9
                and (woncap[region] == 0 or np.max(wland)<=1+1e-9)
                and (woffcap[region] == 0 or np.max(woff)<=1+1e-9)),
        })
    return {"solar":solar,"wind":wind,"solar_capacity":scap,"wind_capacity":wcap},pd.DataFrame(rows)

def reconcile_fixed_vre(gen, geo_audit, vre_audit):
    geo=geo_audit.set_index("region").reindex(PARENTS).copy()
    va=vre_audit.set_index("region").reindex(PARENTS)
    totals=gen.sum(axis=0)
    for tech in ("solar","wind"):
        col=tech+"_twh"
        gen[col]=va[tech+"_available_twh"]
        vre_audit[tech+"_target_twh"]=vre_audit.region.map(gen[col])
        geo[tech+"_share"]=gen[col]/max(float(totals[col]),1e-12)
    require(float((gen.sum()-totals).abs().max())<=1e-6,"technology totals mismatch")
    total=float(totals.sum())
    geo["generation_share"]=gen.sum(axis=1)/total
    for col in ("solar_share","wind_share","generation_share"):
        geo[col+"_relative_to_demand"]=geo[col]/geo.demand_share
    geo["share_bounds_pass"]=(geo.generation_share_relative_to_demand-1).abs()<=geo.max_allowed_relative_deviation+1e-10
    geo["generation_target_deviation_twh"]=gen.sum(axis=1)-total*geo.preferred_generation_share
    geo["geography_mode"]="v15e-independent-portfolios"
    return gen,geo.reset_index()


def hydro_power_2038(root: Path, hydro_targets: pd.Series) -> pd.Series:
    hp=root/"config/hydro/hydro-constrained-regional-inventory-2025.csv"
    h=pd.read_csv(hp).set_index("weo_region").reindex(PARENTS)
    nonpumped=(h.irena_hydro_capacity_2025_gw-h.irena_pumped_hydro_capacity_2025_gw).astype(float)
    baseline=h.hydro_generation_baseline_twh.astype(float)
    require((nonpumped>0).all() and (baseline>0).all(),"invalid hydro capacity/generation baseline")
    return nonpumped*(hydro_targets/baseline)



def pumped_storage_for_selected_year(root: Path, tes: dict[str, float],
                                     hydro_growth_fraction: float, duration_hours: float,
                                     global_power_override_gw: float | None = None) -> tuple[pd.Series, pd.Series, float]:
    """Return regional PSH power (GW), energy (TWh), and global selected-year power.

    Pumped storage is an independent storage technology; it is not part of the
    conventional-hydro generation value in TES. Regional PSH shares come from
    the IRENA pumped-hydro capacity inventory. The independent empirical PSH
    baseline remains IHA's 201 GW at end-2025.

    If ``global_power_override_gw`` is supplied, that exact global PSH power
    replaces the growth heuristic while retaining the same IRENA regional shares.

    The selected-year PSH growth heuristic is intentionally tied only to the
    *relative growth* of ordinary TES hydro generation versus the authoritative
    control row. Thus the control row has exactly zero ordinary-hydro growth by
    construction and retains the 201 GW PSH baseline. Future/test rows scale PSH
    by only ``hydro_growth_fraction`` of their ordinary-hydro growth. The older
    standalone 2025 control predated this PSH refinement and contained no PSH;
    the unified runner intentionally retains the newer refinement.
    """
    hp = root / "config/hydro/hydro-constrained-regional-inventory-2025.csv"
    h = pd.read_csv(hp).set_index("weo_region").reindex(PARENTS)
    regional_seed = h.irena_pumped_hydro_capacity_2025_gw.astype(float)
    require(regional_seed.notna().all() and (regional_seed >= 0).all() and regional_seed.sum() > 0,
            "invalid regional pumped-hydro capacity baseline")
    shares = regional_seed / regional_seed.sum()
    control_hydro_generation_twh = float(tes["control_hydro_twh"])
    test_candidate_hydro_generation_twh = float(tes["hydro_twh"])
    require(control_hydro_generation_twh > 0.0, "TES control hydro generation must be positive")
    ordinary_hydro_growth = (
        test_candidate_hydro_generation_twh / control_hydro_generation_twh - 1.0
    )
    require(hydro_growth_fraction >= 0.0, "PSH hydro-growth fraction must be non-negative")
    # The user-selectable fraction is applied directly to ordinary-hydro percentage
    # growth. Example: 40% ordinary-hydro growth at the default 0.25 fraction gives
    # 10% PSH growth. The empirical PSH baseline remains a hard 201 GW floor.
    psh_growth = hydro_growth_fraction * ordinary_hydro_growth
    if global_power_override_gw is not None:
        require(np.isfinite(global_power_override_gw) and global_power_override_gw >= 0.0,
                "TES PSH power override must be finite and non-negative")
        global_power = float(global_power_override_gw)
    else:
        unconstrained_power = PSH_2025_GLOBAL_GW * (1.0 + psh_growth)
        global_power = max(PSH_2025_GLOBAL_GW, unconstrained_power)
    power = shares * global_power
    energy = power * duration_hours / 1000.0
    return power, energy, global_power

def add_energy_budget_generator(n, bus: str, name: str, energy_twh: float, p_nom_gw: float,
                                marginal_cost: float, specs: list[tuple[str,float]],
                                carrier: str = "hydro", p_min_pu: float = 0.0,
                                ramp_limit_up: float | None = None,
                                ramp_limit_down: float | None = None) -> None:
    annual_floor_twh = float(p_nom_gw) * float(p_min_pu) * HOURS / 1000.0
    require(annual_floor_twh <= float(energy_twh) + 1e-9,
            f"{name} minimum-output floor requires {annual_floor_twh:.6f} TWh/yr "
            f"but annual energy budget is only {float(energy_twh):.6f} TWh")
    kwargs = dict(
        bus=bus, p_nom=float(p_nom_gw), p_min_pu=float(p_min_pu), p_max_pu=1.0,
        marginal_cost=marginal_cost, carrier=carrier,
    )
    if ramp_limit_up is not None:
        kwargs["ramp_limit_up"] = float(ramp_limit_up)
    if ramp_limit_down is not None:
        kwargs["ramp_limit_down"] = float(ramp_limit_down)
    n.add("Generator", name, **kwargs)
    specs.append((name,float(energy_twh)*1000.0))


def fossil_p_nom_gw(region: str, carrier: str, annual_energy_twh: float) -> float:
    """Reconstructed regional-fuel nameplate proxy for the 2025 control.

    The selected credible hourly ceiling is buffered by 1.1825. If a selected
    ceiling is zero but WEO still carries a small nonzero annual generation
    target (Middle East coal), retain the near-zero judgment while giving the
    generator the minimum similarly-buffered capacity required to make its
    annual equality physically feasible.
    """
    selected = float(FOSSIL_CREDIBLE_MAX_GW[region][carrier])
    selected_based = selected * FOSSIL_PNOM_BUFFER
    annual_average_gw = float(annual_energy_twh) * 1000.0 / HOURS
    annual_feasibility = annual_average_gw * FOSSIL_PNOM_BUFFER
    return max(selected_based, annual_feasibility)



def _region_name(value: object) -> str:
    raw = str(value).strip()
    mapped = REGION_ALIASES.get(raw, raw)
    require(mapped in PARENTS, f"unknown transmission endpoint {value!r}")
    return mapped


def _parse_gw(value: object, label: str, range_point: str = "midpoint") -> float:
    """Parse a human-readable GW cell, including ranges such as ``~0.6–0.7 GW``.

    ``range_point`` controls how a range is converted to one deterministic model value:
    lower, midpoint (default), or upper. Exact scalar cells are returned unchanged.
    """
    require(range_point in {"lower", "midpoint", "upper"}, f"invalid range point {range_point}")
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return 0.0
    if isinstance(value, (int, float, np.number)):
        out = float(value)
    else:
        text = str(value).replace(",", "").replace("−", "-").replace("–", "-").replace("—", "-")
        nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", text)]
        require(nums, f"{label}: cannot parse GW value {value!r}")
        nonneg = [x for x in nums if x >= 0.0]
        require(nonneg, f"{label}: no non-negative GW value in {value!r}")
        if len(nonneg) >= 2 and re.search(r"\d\s*-\s*\d", text):
            lo, hi = nonneg[0], nonneg[1]
            require(hi >= lo, f"{label}: reversed range {value!r}")
            out = lo if range_point == "lower" else hi if range_point == "upper" else 0.5 * (lo + hi)
        else:
            out = nonneg[0]
    require(out >= 0.0, f"{label}: negative capacity {out}")
    return out


def resolve_transfer_file(root: Path, requested_year: int, scenario_role: str,
                          control_year: int, explicit_path: Path | None) -> tuple[Path, int]:
    """Resolve the single exported superconnection table.

    The maintained Google Sheet exports its first tab as ``config/TES_trans_supconn.csv``.
    Scenario/year selection is therefore performed by choosing the appropriate capacity
    column inside that one file, not by choosing a different file per year.
    """
    if explicit_path is not None:
        path = explicit_path if explicit_path.is_absolute() else root / explicit_path
        require(path.exists(), f"explicit transmission file missing: {path}")
        return path, int(control_year if scenario_role == "control" else 2038)
    path = root / "config" / "TES_trans_supconn.csv"
    require(path.exists(), f"transmission file missing: {path}")
    return path, int(control_year if scenario_role == "control" else 2038)


def load_transfer_specs(path: Path, default_efficiency: float,
                        capacity_multiplier: float = 1.0,
                        scenario_role: str = "candidate",
                        transfer_scenario: str = "central",
                        range_point: str = "midpoint") -> list[dict[str, object]]:
    """Load explicit superconnection rows.

    Current maintained-sheet format:
      Endpoint A, Endpoint B, 2025_operational_gw,
      2038_central_mobilization_gw, 2038_high_mobilization_gw, notes, rationale

    Control runs select ``2025_operational_gw``. Candidate runs select the requested
    2038 mobilization column. Human-readable ranges are accepted and converted according
    to ``range_point``.

    Preferred future format additionally supports:
      link_id
      capacity_gw                         # symmetric capacity
      capacity_a_to_b_gw / capacity_b_to_a_gw
      efficiency / efficiency_a_to_b / efficiency_b_to_a
      commission_year, status, source, notes

    Repeated endpoint pairs are intentionally allowed: each row becomes a parallel
    physical/plausible project in PyPSA rather than being collapsed in the parser.
    """
    require(0.0 < default_efficiency <= 1.0, "default transfer efficiency must be in (0,1]")
    require(capacity_multiplier >= 0.0, "transfer capacity multiplier must be non-negative")
    require(scenario_role in {"control", "candidate"}, f"invalid scenario role {scenario_role}")
    require(transfer_scenario in {"central", "high"}, f"invalid transfer scenario {transfer_scenario}")
    require(range_point in {"lower", "midpoint", "upper"}, f"invalid transfer range point {range_point}")
    # keep_default_na=False is essential because the endpoint abbreviation "NA" means North America, not missing data.
    df = pd.read_csv(path, keep_default_na=False)
    require(len(df) > 0, f"{path}: transmission table is empty")
    cols = list(df.columns)
    lower = {str(c).strip().lower(): c for c in cols}

    def col(*names: str):
        for name in names:
            if name.lower() in lower:
                return lower[name.lower()]
        return None

    a_col = col("Endpoint A", "region_a", "endpoint_a", "from_region", "source_region")
    b_col = col("Endpoint B", "region_b", "endpoint_b", "to_region", "destination_region")
    require(a_col is not None and b_col is not None,
            f"{path}: expected Endpoint A/Endpoint B (or region_a/region_b) columns")

    scenario_col = None
    if scenario_role == "control":
        scenario_col = col("2025_operational_gw")
    elif transfer_scenario == "central":
        scenario_col = col("2038_central_mobilization_gw")
    else:
        scenario_col = col("2038_high_mobilization_gw")

    sym_col = scenario_col or col("capacity_gw", "Capacity GW", "capacity", "Order of magnitude")
    ab_col = col("capacity_a_to_b_gw", "a_to_b_gw", "forward_capacity_gw")
    ba_col = col("capacity_b_to_a_gw", "b_to_a_gw", "reverse_capacity_gw")
    if sym_col is None and ab_col is None and ba_col is None:
        excluded = {a_col, b_col, col("unit"), col("notes"), col("source"), col("status"), col("link_id")}
        candidates = [c for c in cols if c not in excluded and str(c).lower().startswith("unnamed")]
        if not candidates:
            # Current exported sheet often has a blank third header; accept the first
            # non-metadata column with at least one parseable numeric value.
            for c in cols:
                if c in excluded:
                    continue
                vals = df[c].dropna().astype(str)
                if len(vals) and vals.str.contains(r"\d", regex=True).any():
                    candidates.append(c)
                    break
        require(bool(candidates), f"{path}: no transmission capacity column found")
        sym_col = candidates[0]

    eff_col = col("efficiency", "transfer_efficiency")
    eff_ab_col = col("efficiency_a_to_b", "a_to_b_efficiency")
    eff_ba_col = col("efficiency_b_to_a", "b_to_a_efficiency")
    id_col = col("link_id", "project_id", "corridor_id")
    notes_col = col("notes")
    source_col = col("source", "evidence")
    status_col = col("status")
    commission_col = col("commission_year", "in_service_year")

    def present(value: object) -> bool:
        return value is not None and str(value).strip() != "" and not (isinstance(value, float) and math.isnan(value))

    specs: list[dict[str, object]] = []
    for i, row in df.iterrows():
        if not present(row[a_col]) or not present(row[b_col]):
            continue
        # Allow explanatory/subheader rows in the current Google Sheet export. A row
        # is a transmission record only when at least one capacity cell is populated.
        if sym_col is not None:
            if not present(row[sym_col]):
                continue
        else:
            has_ab = ab_col is not None and present(row[ab_col])
            has_ba = ba_col is not None and present(row[ba_col])
            if not has_ab and not has_ba:
                continue
        a = _region_name(row[a_col]); b = _region_name(row[b_col])
        require(a != b, f"{path}: row {i+2} has identical endpoints {a}")
        if sym_col is not None:
            symmetric = _parse_gw(row[sym_col], f"{path} row {i+2} capacity", range_point) * capacity_multiplier
            cap_ab = symmetric; cap_ba = symmetric
        else:
            cap_ab = _parse_gw(row[ab_col], f"{path} row {i+2} A->B capacity", range_point) * capacity_multiplier if ab_col is not None and present(row[ab_col]) else 0.0
            cap_ba = _parse_gw(row[ba_col], f"{path} row {i+2} B->A capacity", range_point) * capacity_multiplier if ba_col is not None and present(row[ba_col]) else 0.0
        # Zero is a valid scenario statement: this interface does not exist in the selected
        # control/mobilization case. Keep it out of PyPSA rather than treating it as malformed.
        if cap_ab <= 0.0 and cap_ba <= 0.0:
            continue

        base_eff = float(row[eff_col]) if eff_col is not None and present(row[eff_col]) else default_efficiency
        eff_ab = float(row[eff_ab_col]) if eff_ab_col is not None and present(row[eff_ab_col]) else base_eff
        eff_ba = float(row[eff_ba_col]) if eff_ba_col is not None and present(row[eff_ba_col]) else base_eff
        require(0.0 < eff_ab <= 1.0 and 0.0 < eff_ba <= 1.0,
                f"{path}: row {i+2} efficiency must be in (0,1]")
        link_id = str(row[id_col]).strip() if id_col is not None and present(row[id_col]) else f"row{i+2}"
        specs.append({
            "link_id": link_id,
            "region_a": a, "region_b": b,
            "capacity_a_to_b_gw": cap_ab, "capacity_b_to_a_gw": cap_ba,
            "efficiency_a_to_b": eff_ab, "efficiency_b_to_a": eff_ba,
            "commission_year": (int(float(row[commission_col])) if commission_col is not None and present(row[commission_col]) else None),
            "status": (str(row[status_col]) if status_col is not None and present(row[status_col]) else ""),
            "source": (str(row[source_col]) if source_col is not None and present(row[source_col]) else ""),
            "notes": (str(row[notes_col]) if notes_col is not None and present(row[notes_col]) else ""),
            "source_row": int(i + 2),
        })
    require(bool(specs), f"{path}: no usable transmission rows")
    return specs


def legacy_transfer_specs(demand: pd.DataFrame, share: float, efficiency: float) -> list[dict[str, object]]:
    require(0.0 <= share <= 1.0, "transfer share must be between 0 and 1")
    require(0.0 < efficiency <= 1.0, "transfer efficiency must be in (0,1]")
    peaks = demand.max(axis=0).astype(float)
    specs = []
    for i, (a, b) in enumerate(TRANSFER_CORRIDORS, start=1):
        cap = share * min(float(peaks[a]), float(peaks[b]))
        specs.append({
            "link_id": f"legacy{i}", "region_a": a, "region_b": b,
            "capacity_a_to_b_gw": cap, "capacity_b_to_a_gw": cap,
            "efficiency_a_to_b": efficiency, "efficiency_b_to_a": efficiency,
            "commission_year": None, "status": "legacy peak-share regression",
            "source": "synthetic", "notes": "share x smaller endpoint peak", "source_row": None,
        })
    return specs



def global_copperplate_specs(demand: pd.DataFrame) -> list[dict[str, object]]:
    """Lossless, effectively unconstrained complete mesh for global-adequacy diagnostics.

    This is deliberately nonphysical.  It preserves seven regional buses and accounting while
    removing interregional transfer capacity as a constraint.  Each directed interface receives
    capacity equal to the maximum global hourly demand, which is sufficient for any single region
    to exchange the entire contemporaneous system load through one interface if the optimizer
    ever needs to do so.
    """
    global_peak_gw = float(demand[PARENTS].sum(axis=1).max())
    require(global_peak_gw > 0.0 and math.isfinite(global_peak_gw),
            "invalid global peak demand for copper-plate diagnostic")
    specs: list[dict[str, object]] = []
    k = 0
    for i, a in enumerate(PARENTS):
        for b in PARENTS[i+1:]:
            k += 1
            specs.append({
                "link_id": f"copperplate{k:02d}",
                "region_a": a, "region_b": b,
                "capacity_a_to_b_gw": global_peak_gw,
                "capacity_b_to_a_gw": global_peak_gw,
                "efficiency_a_to_b": 1.0, "efficiency_b_to_a": 1.0,
                "commission_year": None,
                "status": "GLOBAL_COPPERPLATE_DIAGNOSTIC",
                "source": "synthetic diagnostic abstraction",
                "notes": "Complete seven-bus lossless mesh; not a physical transmission scenario",
                "source_row": None,
            })
    return specs

def build_network(root: Path, demand: pd.DataFrame, gen: pd.DataFrame, vre: dict,
                  tes: dict[str,float], solver: str,
                  bess_power_multiplier: float = 1.0,
                  bess_energy_multiplier: float = 1.0,
                  psh_hydro_growth_fraction: float = PSH_DEFAULT_HYDRO_GROWTH_FRACTION,
                  psh_duration_hours: float = PSH_DEFAULT_HOURS,
                  psh_global_power_override_gw: float | None = None,
                  psh_rte: float = PSH_DEFAULT_RTE,
                  transfer_specs: list[dict[str, object]] | None = None,
                  transfer_marginal_cost: float = TRANSFER_DEFAULT_MARGINAL_COST,
                  bess_allocation: str = "vre-share",
                  checkpoint_path: Path | None = None,
                  resume_checkpoint: Path | None = None):
    if pypsa is None:
        raise RuntimeError(f"PyPSA unavailable: {PYPSA_IMPORT_ERROR}")
    idx=exact_index(); n=pypsa.Network(); n.set_snapshots(idx)
    for c in ["AC","solar","wind","nuclear","other_clean","hydro","coal","gas","oil_other_fossil","accounting_reconciliation","battery","pumped_hydro","transmission","slack"]:
        n.add("Carrier",c)
    hydro_p=vre.get("hydro_capacity", hydro_power_2038(root,gen.hydro_twh))
    bess_eta=math.sqrt(BESS_RTE)
    psh_eta=math.sqrt(psh_rte)
    psh_power, psh_energy, psh_global_power = pumped_storage_for_selected_year(
        root, tes, psh_hydro_growth_fraction, psh_duration_hours, psh_global_power_override_gw
    )
    demand_share=pd.Series({r:float(demand[r].sum()) for r in PARENTS}); demand_share/=demand_share.sum()
    vre_share=(gen["solar_twh"].astype(float)+gen["wind_twh"].astype(float)).reindex(PARENTS)
    require(float(vre_share.sum()) > 0.0, "regional VRE generation sum must be positive for BESS allocation")
    vre_share/=vre_share.sum()
    if bess_allocation == "demand-share":
        bess_share=demand_share.copy()
    elif bess_allocation == "vre-share":
        bess_share=vre_share.copy()
    else:
        raise ValueError(f"unsupported BESS allocation mode: {bess_allocation}")
    energy_specs=[]
    for region in PARENTS:
        bus=f"bus::{region}"; n.add("Bus",bus,carrier="AC")
        n.add("Load",f"load::{region}",bus=bus,p_set=demand[region].values)
        n.add("Generator",f"solar::{region}",bus=bus,p_nom=float(vre["solar_capacity"][region]),
              p_max_pu=(vre["solar"][region].values/float(vre["solar_capacity"][region])),
              p_min_pu=0.0,marginal_cost=0.0,carrier="solar")
        n.add("Generator",f"wind::{region}",bus=bus,p_nom=float(vre["wind_capacity"][region]),
              p_max_pu=(vre["wind"][region].values/float(vre["wind_capacity"][region])),
              p_min_pu=0.0,marginal_cost=0.0,carrier="wind")
        # Flat nuclear and other clean preserve exact regional annual allocations.
        for tech,cost in [("nuclear",DISPATCH_COST["nuclear"]),("other_clean",DISPATCH_COST["other_clean"])]:
            e=float(gen.loc[region,f"{tech}_twh"]); p=e*1000.0/HOURS
            n.add("Generator",f"{tech}::{region}",bus=bus,p_nom=p,p_min_pu=1.0,p_max_pu=1.0,
                  marginal_cost=cost,carrier=tech)
        # Flexible hydro with both annual energy budget and regional power ceiling.
        add_energy_budget_generator(n,bus,f"hydro::{region}",float(gen.loc[region,"hydro_twh"]),
                                    float(hydro_p[region]),DISPATCH_COST["hydro"],energy_specs,
                                    p_min_pu=HYDRO_HARD_FLOOR_SHARE)
        # Tiny published world-row reconciliation used by the authoritative control.
        # Candidate scenarios normally carry zero here. It is an accounting closure term, not a fuel.
        recon_e = float(gen.loc[region, "rounding_reconciliation_twh"]) if "rounding_reconciliation_twh" in gen.columns else 0.0
        if recon_e > 1e-12:
            recon_p = recon_e * 1000.0 / HOURS
            n.add("Generator",f"rounding_reconciliation::{region}",bus=bus,p_nom=recon_p,
                  p_min_pu=1.0,p_max_pu=1.0,marginal_cost=0.0,carrier="accounting_reconciliation")
        # Fossil generation remains an exact annual regional-fuel WEO/TES control, but
        # instantaneous output is now bounded by a reconstructed 2025 fleet p_nom rather
        # than the former 1,000,000-GW placeholder. p_min_pu stays zero because this
        # aggregate non-unit-commitment generator represents a fleet whose individual
        # units may be off. The 2025 control deliberately leaves hourly ramping unbinding
        # (1.0 of p_nom per hourly snapshot) so the reconstructed hourly maxima remain
        # reproducible.
        for tech,col,carrier in [
            ("coal","coal_twh","coal"),
            ("gas","gas_twh","gas"),
            ("oil_other_fossil","oil_twh","oil_other_fossil"),
        ]:
            e=float(gen.loc[region,col])
            if e > 1e-9:
                p_nom_fossil = fossil_p_nom_gw(region, carrier, e)
                add_energy_budget_generator(
                    n, bus, f"{tech}::{region}", e, p_nom_fossil,
                    DISPATCH_COST[carrier], energy_specs, carrier=carrier,
                    p_min_pu=0.0, ramp_limit_up=1.0, ramp_limit_down=1.0,
                )
        # Canonical TES BESS is distributed using the selected geographic allocation rule.
        # vre-share follows regional solar+wind generation; demand-share preserves the prior control.
        # Cyclic SOC avoids arbitrary Jan-1 charge.
        bp=BESS_P_GW*bess_power_multiplier*float(bess_share[region]); be=BESS_E_TWH*bess_energy_multiplier*float(bess_share[region])
        if bp > 0.0 and be > 0.0:
            n.add("StorageUnit",f"bess::{region}",bus=bus,p_nom=bp,max_hours=be*1000.0/bp,
                  cyclic_state_of_charge=True,efficiency_store=bess_eta,efficiency_dispatch=bess_eta,
                  p_min_pu=-1.0,p_max_pu=1.0,marginal_cost=0.02,carrier="battery")
        # Separate pumped-storage fleet. It is deliberately modest and distributed by
        # observed 2025 regional pumped-hydro capacity shares rather than demand share.
        pp=float(psh_power[region]); pe=float(psh_energy[region])
        if pp > 0:
            n.add("StorageUnit",f"psh::{region}",bus=bus,p_nom=pp,max_hours=pe*1000.0/pp,
                  cyclic_state_of_charge=True,efficiency_store=psh_eta,efficiency_dispatch=psh_eta,
                  p_min_pu=-1.0,p_max_pu=1.0,marginal_cost=0.015,carrier="pumped_hydro")
        n.add("Generator",f"unserved::{region}",bus=bus,p_nom=1e6,marginal_cost=1e6,carrier="slack")
        n.add("Generator",f"spill::{region}",bus=bus,p_nom=1e6,p_min_pu=-1.0,p_max_pu=0.0,
              marginal_cost=-1e-4,carrier="slack")

    # Derive the dispatch-cost base from the constructed physical fleet.
    # Slack and accounting reconciliation are not generation resources.
    active = n.generators.loc[
        n.generators.carrier.isin(DISPATCH_COST) & (n.generators.p_nom > 0.0),
        "marginal_cost",
    ].astype(float)
    require(not active.empty and np.isfinite(active).all(),
            "no valid active physical generation dispatch costs")
    dispatch_max_cost = float(active.max())
    require(math.isfinite(transfer_marginal_cost) and transfer_marginal_cost >= 0.0,
            "transfer marginal-cost premium must be finite and non-negative")
    effective_transfer_cost = dispatch_max_cost + transfer_marginal_cost
    n.storage_units.loc[:, "marginal_cost"] = (
        n.storage_units.marginal_cost.astype(float) + dispatch_max_cost
    )

    transfer_specs = list(transfer_specs or [])
    for spec_i, spec in enumerate(transfer_specs, start=1):
        a=str(spec["region_a"]); b=str(spec["region_b"]); link_id=str(spec["link_id"])
        cap_ab=float(spec["capacity_a_to_b_gw"]); cap_ba=float(spec["capacity_b_to_a_gw"])
        eff_ab=float(spec["efficiency_a_to_b"]); eff_ba=float(spec["efficiency_b_to_a"])
        spec["link_a_to_b_name"] = ""
        spec["link_b_to_a_name"] = ""
        if cap_ab > 0.0:
            name=f"transfer::{spec_i}::{link_id}::{a}->{b}"
            spec["link_a_to_b_name"] = name
            n.add("Link",name,bus0=f"bus::{a}",bus1=f"bus::{b}",p_nom=cap_ab,
                  p_min_pu=0.0,p_max_pu=1.0,efficiency=eff_ab,
                  marginal_cost=effective_transfer_cost,carrier="transmission")
        if cap_ba > 0.0:
            name=f"transfer::{spec_i}::{link_id}::{b}->{a}"
            spec["link_b_to_a_name"] = name
            n.add("Link",name,bus0=f"bus::{b}",bus1=f"bus::{a}",p_nom=cap_ba,
                  p_min_pu=0.0,p_max_pu=1.0,efficiency=eff_ba,
                  marginal_cost=effective_transfer_cost,carrier="transmission")

    def extra(network,snapshots):
        p=network.model.variables["Generator-p"]
        for name,target_gwh in energy_specs:
            network.model.add_constraints(p.sel(name=name).sum()==target_gwh,name=f"annual_energy::{name}")

    if resume_checkpoint is not None:
        resume_checkpoint=Path(resume_checkpoint)
        require(resume_checkpoint.exists(),f"resume checkpoint missing: {resume_checkpoint}")
        n=pypsa.Network(resume_checkpoint)
        require(len(n.snapshots)==len(idx),"resume checkpoint snapshot count does not match current chronology")
        print(f"Resumed solved network:              {resume_checkpoint}")
        print("Checkpoint reporting only: stored objective coefficients retained; no reoptimization.")
    else:
        print(f"Maximum active generation dispatch cost: {dispatch_max_cost:.5f}", flush=True)
        print(f"Effective transfer marginal cost:       {effective_transfer_cost:.5f}", flush=True)
        print(f"Effective BESS discharge cost:          {dispatch_max_cost + 0.02:.5f}", flush=True)
        print(f"Effective PSH discharge cost:           {dispatch_max_cost + 0.015:.5f}", flush=True)
        status,condition=n.optimize(solver_name=solver,extra_functionality=extra,include_objective_constant=False)
        require(str(status).lower()=="ok",f"optimization status={status}, condition={condition}")
        if checkpoint_path is not None:
            checkpoint_path=Path(checkpoint_path)
            checkpoint_path.parent.mkdir(parents=True,exist_ok=True)
            n.export_to_netcdf(checkpoint_path)
            print(f"Solved-network checkpoint:          {checkpoint_path}")

    gp=n.generators_t.p; lp=n.loads_t.p_set; sp=n.storage_units_t.p; soc=n.storage_units_t.state_of_charge
    link_p0=n.links_t.p0 if len(n.links) else pd.DataFrame(index=idx)
    hrows=[]; srows=[]
    for region in PARENTS:
        def gs(prefix):
            name=f"{prefix}::{region}"; return gp[name] if name in gp.columns else pd.Series(0.0,index=idx)
        load=lp[f"load::{region}"]; solar=gs("solar"); wind=gs("wind"); nuclear=gs("nuclear")
        other=gs("other_clean"); hydro=gs("hydro")
        coal=gs("coal"); gas=gs("gas"); oil=gs("oil_other_fossil"); recon=gs("rounding_reconciliation")
        uns=gs("unserved"); spill=-gs("spill")
        bname=f"bess::{region}"
        bess=sp[bname] if bname in sp.columns else pd.Series(0.0,index=idx)
        bsoc=soc[bname] if bname in soc.columns else pd.Series(0.0,index=idx)
        pname=f"psh::{region}"
        ph=sp[pname] if pname in sp.columns else pd.Series(0.0,index=idx)
        psoc=soc[pname] if pname in soc.columns else pd.Series(0.0,index=idx)
        savail=vre["solar"][region]; wavail=vre["wind"][region]
        imports = pd.Series(0.0,index=idx)
        exports = pd.Series(0.0,index=idx)
        for spec in transfer_specs:
            a=str(spec["region_a"]); b=str(spec["region_b"])
            ab_name=str(spec.get("link_a_to_b_name", "")); ba_name=str(spec.get("link_b_to_a_name", ""))
            eff_ab=float(spec["efficiency_a_to_b"]); eff_ba=float(spec["efficiency_b_to_a"])
            if region == a:
                if ab_name and ab_name in link_p0.columns: exports = exports + link_p0[ab_name]
                if ba_name and ba_name in link_p0.columns: imports = imports + link_p0[ba_name] * eff_ba
            elif region == b:
                if ba_name and ba_name in link_p0.columns: exports = exports + link_p0[ba_name]
                if ab_name and ab_name in link_p0.columns: imports = imports + link_p0[ab_name] * eff_ab
        tmp=pd.DataFrame({"timestamp":idx,"region":region,"demand_gw":load.values,
                          "solar_available_gw":savail.values,"solar_dispatch_gw":solar.values,
                          "wind_available_gw":wavail.values,"wind_dispatch_gw":wind.values,
                          "nuclear_gw":nuclear.values,"other_clean_gw":other.values,"hydro_gw":hydro.values,
                          "coal_gw":coal.values,"gas_gw":gas.values,"oil_other_fossil_gw":oil.values,
                          "rounding_reconciliation_gw":recon.values,
                          "bess_net_gw":bess.values,"bess_soc_gwh":bsoc.values,
                          "psh_net_gw":ph.values,"psh_soc_gwh":psoc.values,
                          "transfer_import_gw":imports.values,"transfer_export_gw":exports.values,
                          "transfer_net_import_gw":(imports-exports).values,
                          "unserved_gw":uns.values,"spill_gw":spill.values})
        tmp["vre_curtailment_gw"]=(tmp.solar_available_gw-tmp.solar_dispatch_gw).clip(lower=0)+(tmp.wind_available_gw-tmp.wind_dispatch_gw).clip(lower=0)
        hrows.append(tmp)
        srows.append({
            "region":region,"demand_twh":float(load.sum()/1000.0),
            "gross_generation_target_twh":float(gen.loc[region].sum()),
            "solar_available_twh":float(savail.sum()/1000.0),"solar_dispatch_twh":float(solar.sum()/1000.0),
            "wind_available_twh":float(wavail.sum()/1000.0),"wind_dispatch_twh":float(wind.sum()/1000.0),
            "hydro_dispatch_twh":float(hydro.sum()/1000.0),"nuclear_twh":float(nuclear.sum()/1000.0),
            "other_clean_twh":float(other.sum()/1000.0),
            "coal_twh":float(coal.sum()/1000.0),"gas_twh":float(gas.sum()/1000.0),
            "oil_other_fossil_twh":float(oil.sum()/1000.0),
            "rounding_reconciliation_twh":float(recon.sum()/1000.0),
            "bess_net_discharge_twh":float(bess.sum()/1000.0),
            "psh_net_discharge_twh":float(ph.sum()/1000.0),
            "transfer_import_twh":float(imports.sum()/1000.0),
            "transfer_export_twh":float(exports.sum()/1000.0),
            "peak_import_gw":float(imports.max()),"peak_export_gw":float(exports.max()),
            "unserved_twh":float(uns.sum()/1000.0),"unserved_hours":int((uns>1e-6).sum()),
            "peak_unserved_gw":float(uns.max()),"spill_twh":float(spill.sum()/1000.0),
            "spill_hours":int((spill>1e-6).sum()),"peak_spill_gw":float(spill.max()),
            "vre_curtailment_twh":float(((savail-solar).clip(lower=0)+(wavail-wind).clip(lower=0)).sum()/1000.0),
            "bess_allocation":bess_allocation,"bess_allocation_share":float(bess_share[region]),
            "bess_power_gw":BESS_P_GW*bess_power_multiplier*float(bess_share[region]),"bess_energy_twh":BESS_E_TWH*bess_energy_multiplier*float(bess_share[region]),
            "psh_power_gw":float(psh_power[region]),"psh_energy_twh":float(psh_energy[region]),
        })
    transfer_rows=[]
    for spec in transfer_specs:
        a=str(spec["region_a"]); b=str(spec["region_b"]); link_id=str(spec["link_id"])
        cap_ab=float(spec["capacity_a_to_b_gw"]); cap_ba=float(spec["capacity_b_to_a_gw"])
        eff_ab=float(spec["efficiency_a_to_b"]); eff_ba=float(spec["efficiency_b_to_a"])
        ab_name=str(spec.get("link_a_to_b_name", "")); ba_name=str(spec.get("link_b_to_a_name", ""))
        ab=link_p0[ab_name] if ab_name and ab_name in link_p0.columns else pd.Series(0.0,index=idx)
        ba=link_p0[ba_name] if ba_name and ba_name in link_p0.columns else pd.Series(0.0,index=idx)
        util_ab=float(ab.max()/cap_ab) if cap_ab > 0 else 0.0
        util_ba=float(ba.max()/cap_ba) if cap_ba > 0 else 0.0
        transfer_rows.append({
            "link_id":link_id,"region_a":a,"region_b":b,
            "capacity_a_to_b_gw":cap_ab,"capacity_b_to_a_gw":cap_ba,
            "efficiency_a_to_b":eff_ab,"efficiency_b_to_a":eff_ba,
            "a_to_b_sent_twh":float(ab.sum()/1000.0),
            "b_to_a_sent_twh":float(ba.sum()/1000.0),
            "a_to_b_received_twh":float(ab.sum()*eff_ab/1000.0),
            "b_to_a_received_twh":float(ba.sum()*eff_ba/1000.0),
            "peak_a_to_b_gw":float(ab.max()),"peak_b_to_a_gw":float(ba.max()),
            "max_utilization_fraction":max(util_ab,util_ba),
            "commission_year":spec.get("commission_year"),"status":spec.get("status", ""),
            "source":spec.get("source", ""),"notes":spec.get("notes", ""),
            "source_row":spec.get("source_row"),
        })
    return n,pd.concat(hrows,ignore_index=True),pd.DataFrame(srows),pd.DataFrame(transfer_rows)

def main() -> None:
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root",type=Path,default=None)
    ap.add_argument("--solver",default="highs")
    ap.add_argument("--hydro-cagr-width-pp",type=float,default=1.0)
    ap.add_argument("--nuclear-cagr-width-pp",type=float,default=1.0)
    ap.add_argument("--other-clean-cagr-width-pp",type=float,default=1.0)

    ap.add_argument("--resource-tilt",type=float,default=0.15,
                    help="Resource-quality influence inside the conservative geography band; default 0.15")
    ap.add_argument("--solar-resource-tilt",type=float,default=None,
                    help="Override resource tilt for solar geography only; default inherits --resource-tilt")
    ap.add_argument("--onshore-wind-resource-tilt",type=float,default=None,
                    help="Override resource tilt for onshore-wind geography only; default inherits --resource-tilt")
    ap.add_argument("--offshore-wind-resource-tilt",type=float,default=None,
                    help="Blend offshore regional allocation from 2035 market weights (0) toward demand-weighted ERA5 offshore resource geography (1); default inherits --resource-tilt")
    ap.add_argument("--clean-resource-tilt",type=float,default=None,
                    help="Override tilt used for total clean-generation row geography; default inherits --resource-tilt")
    ap.add_argument("--max-share-variance",type=float,default=0.10,
                    help="Maximum RELATIVE deviation of total regional generation shares from regional demand share; default 0.10, use 0.05 for stricter test")
    ap.add_argument("--envelope",default="auto",help="Common candidate-year solar/onshore/offshore ERA5 envelope; integer 5-100 or auto")
    ap.add_argument("--control-envelope",type=int,default=20,
                    help="Common ERA5 solar/onshore/offshore siting envelope for the control year only; default 20. Used as the fallback for any control-specific split envelope not provided.")
    ap.add_argument("--control-solar-envelope",type=int,default=None,
                    help="Control-year solar ERA5 siting envelope; default inherits --control-envelope.")
    ap.add_argument("--control-onshore-wind-envelope",type=int,default=None,
                    help="Control-year onshore-wind ERA5 siting envelope; default inherits --control-envelope.")
    ap.add_argument("--control-offshore-wind-envelope",type=int,default=None,
                    help="Control-year offshore-wind ERA5 siting envelope; default inherits --control-envelope.")
    ap.add_argument("--solar-envelope",type=int,default=None,
                    help="Override ERA5 solar siting envelope; default inherits --envelope")
    ap.add_argument("--onshore-wind-envelope",type=int,default=None,
                    help="Override ERA5 onshore-wind siting envelope; default inherits --envelope")
    ap.add_argument("--offshore-wind-envelope",type=int,default=None,
                    help="Override ERA5 offshore-wind siting envelope; default inherits --envelope")
    ap.add_argument("--offshore-wind-share",type=float,default=OFFSHORE_WIND_DEFAULT_SHARE,
                    help="Candidate-year offshore share of TOTAL wind nameplate; default 0.15, sensitivity range 0.0-1.0. Ignored for the 2025 control, which uses observed 2025 regional offshore shares.")
    ap.add_argument("--offshore-wind-share-from-tes",action="store_true",
                    help="Read candidate offshore-wind share from selected TES-export.csv row column offshore_wind_share; overrides --offshore-wind-share. Control still uses observed 2025 regional offshore shares.")
    ap.add_argument("--bess-power-multiplier",type=float,default=None,
                    help="Diagnostic override on canonical TES BESS power. Default: derive from selected TES-export.csv existing_bess_energy_twh relative to canonical BESS energy.")
    ap.add_argument("--bess-energy-multiplier",type=float,default=None,
                    help="Diagnostic override on canonical TES BESS energy. Default: derive from selected TES-export.csv existing_bess_energy_twh relative to canonical BESS energy.")
    ap.add_argument("--bess-allocation",choices=["demand-share","vre-share"],default="vre-share",
                    help="Regional allocation of canonical BESS GW and TWh. vre-share follows regional solar+wind generation; demand-share reproduces the prior control. Default: vre-share")
    ap.add_argument("--psh-hydro-growth-fraction",type=float,default=PSH_DEFAULT_HYDRO_GROWTH_FRACTION,
                    help="User-selectable fraction of ordinary-hydro percentage growth versus the authoritative control row applied to PSH power above the 201 GW floor; default 0.25 (e.g. 40%% hydro growth -> 10%% PSH growth)")
    ap.add_argument("--psh-duration-hours",type=float,default=PSH_DEFAULT_HOURS,
                    help="Pumped-storage energy duration in hours; default 12")
    ap.add_argument("--psh-power-from-tes",action="store_true",
                    help="Read exact global PSH power from selected TES-export.csv row column psh_power_gw; overrides the hydro-growth PSH power heuristic and retains IRENA regional shares.")
    ap.add_argument("--psh-duration-from-tes",action="store_true",
                    help="Read PSH duration from selected TES-export.csv row column psh_duration_hours; overrides --psh-duration-hours.")
    ap.add_argument("--psh-rte",type=float,default=PSH_DEFAULT_RTE,
                    help="Pumped-storage round-trip efficiency; default 0.80")
    ap.add_argument("--load-case", choices=["legacy","uncontrolled","managed"], default="uncontrolled",
                    help="Hourly demand chronology: legacy scales all 2038 demand with 2025 aggregate shape; uncontrolled and managed use the sector-aware dispatcher")
    ap.add_argument("--preflight-only",action="store_true")
    ap.add_argument("--resume-checkpoint",type=Path,default=None,
                    help="Load a previously solved PyPSA .nc checkpoint and regenerate reports without optimizing again")
    ap.add_argument("--year", type=int, default=YEAR)
    ap.add_argument("--tes-file", type=Path, default=None,
                    help="Canonical multi-year TES export CSV. Default: config/TES-export.csv; --year selects the matching row")
    ap.add_argument("--transfer-mode", choices=["explicit","legacy-peak-share"], default="explicit",
                    help="Transmission formulation. explicit reads TES_trans_supconn CSV capacities; legacy-peak-share preserves the old regression model")
    ap.add_argument("--transfer-file", type=Path, default=None,
                    help="Explicit transmission CSV. Default: config/TES_trans_supconn.csv; control/candidate selection is by scenario column")
    ap.add_argument("--transfer-scenario", choices=["central","high"], default="central",
                    help="Candidate explicit-grid scenario column: central (default) or high mobilization; control always uses 2025_operational_gw")
    ap.add_argument("--transfer-range-point", choices=["lower","midpoint","upper"], default="midpoint",
                    help="How to convert human-readable GW ranges such as 5-7 GW; default midpoint")
    ap.add_argument("--transfer-capacity-multiplier", type=float, default=TRANSFER_DEFAULT_CAPACITY_MULTIPLIER,
                    help="Diagnostic multiplier on every explicit transmission capacity; default 1.0")
    ap.add_argument("--transfer-share", type=float, default=TRANSFER_DEFAULT_SHARE_OF_SMALLER_PEAK,
                    help="LEGACY MODE ONLY: each corridor capacity as share of smaller endpoint peak demand; default 0.10")
    ap.add_argument("--transfer-efficiency", type=float, default=TRANSFER_DEFAULT_EFFICIENCY,
                    help="Default one-way efficiency for explicit rows without an efficiency column, and legacy-mode efficiency; default 0.97")
    ap.add_argument("--transfer-marginal-cost", type=float, default=TRANSFER_DEFAULT_MARGINAL_COST,
                    help="Transfer marginal-cost premium above maximum active generation dispatch cost; default 0.00001")
    ap.add_argument("--global-copperplate-diagnostic", action="store_true",
                    help="NONPHYSICAL DIAGNOSTIC: force the complete seven-region lossless mesh. Control rows use this copperplate automatically.")
    ap.add_argument("--output-dir", type=Path, default=None, help="processed/TES{year}pypsa{datetime YYYYmmddHHMM}")
    args=ap.parse_args()
    solar_resource_tilt = args.resource_tilt if args.solar_resource_tilt is None else args.solar_resource_tilt
    onshore_wind_resource_tilt = args.resource_tilt if args.onshore_wind_resource_tilt is None else args.onshore_wind_resource_tilt
    offshore_wind_resource_tilt = args.resource_tilt if args.offshore_wind_resource_tilt is None else args.offshore_wind_resource_tilt
    clean_resource_tilt = args.resource_tilt if args.clean_resource_tilt is None else args.clean_resource_tilt
    for _name,_value in [("solar",solar_resource_tilt),("onshore wind",onshore_wind_resource_tilt),
                         ("offshore wind",offshore_wind_resource_tilt),("clean",clean_resource_tilt)]:
        require(0.0 <= _value <= 1.0, f"{_name} resource tilt must be between 0 and 1")

    root=(args.root or root_from_script()).resolve()
    run_stamp = datetime.now().strftime("%Y%m%d%H%M")
    if args.output_dir is not None:
        outdir = args.output_dir
    else:
        stamp = datetime.now().strftime("%Y%m%d%H%M")
        outdir = Path("processed") / f"TES{args.year}pypsa{stamp}"
    outdir.mkdir(parents=True, exist_ok=True)
    if args.tes_file is not None:
        tes_path=args.tes_file if args.tes_file.is_absolute() else root/args.tes_file
    else:
        tes_path=root/"config/TES-export.csv"
    weo_path=root/"IN/WEO2026_AnnexA_Free_Dataset_Regions.csv"
    require(tes_path.exists(),f"TES export missing: {tes_path}"); require(weo_path.exists(),f"WEO annex missing: {weo_path}")
    tes=load_tes_year(tes_path, args.year); weo=pd.read_csv(weo_path)
    scenario_role=str(tes["row_role"]); control_year=int(tes["control_year"])
    use_copperplate = bool(args.global_copperplate_diagnostic or scenario_role == "control")

    # Optional direct TES controls. They are opt-in so legacy/manual runs remain
    # byte-for-byte equivalent in parameter selection unless a switch is passed.
    psh_global_power_override_gw = None
    if args.psh_power_from_tes:
        require(tes["tes_psh_power_gw"] is not None,
                f"{tes_path}: --psh-power-from-tes requires selected year {args.year} column psh_power_gw")
        psh_global_power_override_gw = float(tes["tes_psh_power_gw"])
        require(np.isfinite(psh_global_power_override_gw) and psh_global_power_override_gw >= 0.0,
                f"{tes_path}: invalid psh_power_gw for year {args.year}")

    if args.psh_duration_from_tes:
        require(tes["tes_psh_duration_hours"] is not None,
                f"{tes_path}: --psh-duration-from-tes requires selected year {args.year} column psh_duration_hours")
        args.psh_duration_hours = float(tes["tes_psh_duration_hours"])
        require(np.isfinite(args.psh_duration_hours) and args.psh_duration_hours > 0.0,
                f"{tes_path}: invalid psh_duration_hours for year {args.year}")

    if args.offshore_wind_share_from_tes:
        require(tes["tes_offshore_wind_share"] is not None,
                f"{tes_path}: --offshore-wind-share-from-tes requires selected year {args.year} column offshore_wind_share")
        args.offshore_wind_share = float(tes["tes_offshore_wind_share"])

    require(0.0 <= args.offshore_wind_share <= OFFSHORE_WIND_MAX_SHARE + 1e-12,
            f"effective offshore wind share must be between 0 and {OFFSHORE_WIND_MAX_SHARE:.2f}")

    # Default BESS sizing now comes directly from the selected TES export row.
    # The canonical BESS constants define the 1.0 reference portfolio; the selected
    # year's existing_bess_energy_twh determines the multiplier. CLI multipliers are
    # retained only as explicit diagnostic overrides.
    tes_bess_multiplier = float(tes["existing_bess_energy_twh"]) / BESS_E_TWH
    require(tes_bess_multiplier >= 0.0, "TES existing_bess_energy_twh must be non-negative")
    if args.bess_energy_multiplier is None:
        args.bess_energy_multiplier = tes_bess_multiplier
    if args.bess_power_multiplier is None:
        args.bess_power_multiplier = tes_bess_multiplier

    transfer_path = None
    transfer_reference_year = None
    if args.transfer_mode == "explicit" and not use_copperplate:
        transfer_path, transfer_reference_year = resolve_transfer_file(
            root, args.year, scenario_role, control_year, args.transfer_file
        )

    # Scenario-specific input construction ends here; downstream dispatch is shared.
    demand_targets=build_demand_targets(weo,tes["demand_twh"],scenario_role,control_year,args.year)
    if scenario_role == "control":
        demand,demand_audit=build_2025_parent_shapes(root,demand_targets)
        demand_audit["load_case"]=f"control-{control_year}"
        demand_audit["requested_load_case"]=args.load_case
        effective_load_case=f"control-{control_year}"
    elif args.load_case == "legacy":
        demand,demand_audit=build_2025_parent_shapes(root,demand_targets)
        demand_audit["load_case"]="legacy"
        demand_audit["requested_load_case"]=args.load_case
        effective_load_case="legacy"
    else:
        demand,demand_audit=build_transformed_parent_shapes(root,demand_targets,args.load_case)
        alpha=float(demand_targets.demand_geography_interpolation_alpha.iloc[0])
        if alpha < 1.0:
            historical_shape,historical_shape_audit=build_2025_parent_shapes(root,demand_targets)
            demand=(1-alpha)*historical_shape+alpha*demand
            demand_audit["historical_shape_source"]=historical_shape_audit["shape_source"].to_numpy()
        demand_audit["chronology_interpolation_alpha"]=alpha
        demand_audit["peak_gw"]=demand_audit.region.map(demand.max())
        demand_audit["load_factor"]=demand_audit.region.map(demand.mean()/demand.max())
        require(np.max(np.abs(demand.sum().to_numpy()/1000-demand_targets.set_index("region").tes_candidate_demand_twh.reindex(PARENTS).to_numpy()))<1e-6,"blended demand totals mismatch")
        demand_audit["requested_load_case"]=args.load_case
        effective_load_case=args.load_case if alpha==1 else f"{args.load_case}-blend-{alpha:.6f}"

    if use_copperplate:
        transfer_specs = global_copperplate_specs(demand)
    elif args.transfer_mode == "explicit":
        transfer_specs = load_transfer_specs(transfer_path, args.transfer_efficiency, args.transfer_capacity_multiplier,
                                             scenario_role, args.transfer_scenario, args.transfer_range_point)
    else:
        transfer_specs = legacy_transfer_specs(demand, args.transfer_share, args.transfer_efficiency)

    col_targets=pd.Series({"solar_twh":tes["solar_twh"],"wind_twh":tes["wind_twh"],"hydro_twh":tes["hydro_twh"],
                           "nuclear_twh":tes["nuclear_twh"],"other_clean_twh":tes["other_clean_twh"],
                           "coal_twh":tes["coal_twh"],"gas_twh":tes["gas_twh"],"oil_twh":tes["oil_twh"]})

    # The exported TES row is the runtime accounting contract. Any upstream demand-baseline
    # hand patch is already reflected in annual_demand_twh and final_generation_requirement_twh;
    # do not apply it again here. The COMPLETE generation stack (clean + fossil) must close to
    # the exported final-generation requirement, allowing only tiny source-rounding noise.
    tech_total_twh = float(col_targets.sum())
    generation_gap_twh = tech_total_twh - tes["final_generation_twh"]
    require(
        abs(generation_gap_twh) <= 0.1,
        ("TES generation stack does not close to final-generation requirement: "
         f"technology total={tech_total_twh:.6f} TWh, "
         f"final generation={tes['final_generation_twh']:.6f} TWh, "
         f"gap={generation_gap_twh:+.6f} TWh; allowed rounding tolerance is +/-0.1 TWh"),
    )
    if abs(generation_gap_twh) > 1e-3:
        print(f"Accounting note: full TES generation stack differs from final-generation requirement by "
              f"{generation_gap_twh:+.6f} TWh (within rounding tolerance).")

    scan=[]; candidates=[]
    if scenario_role == "control":
        require(1 <= int(args.control_envelope) <= 100, "--control-envelope must be an integer in [1,100]")
        control_env = int(args.control_envelope)
        # For control years, honor the standard split-envelope CLI flags so the same
        # passthrough invocation used for candidate years can request e.g. 40/10/40.
        # Legacy control-specific split flags remain supported as secondary fallbacks;
        # --control-envelope remains the common fallback.
        se = (args.solar_envelope if args.solar_envelope is not None else
              args.control_solar_envelope if args.control_solar_envelope is not None else control_env)
        we = (args.onshore_wind_envelope if args.onshore_wind_envelope is not None else
              args.control_onshore_wind_envelope if args.control_onshore_wind_envelope is not None else control_env)
        oe = (args.offshore_wind_envelope if args.offshore_wind_envelope is not None else
              args.control_offshore_wind_envelope if args.control_offshore_wind_envelope is not None else control_env)
        for name,value in (("control solar",se),("control onshore wind",we),("control offshore wind",oe)):
            require(1 <= int(value) <= 100, f"{name} envelope must be an integer in [1,100]")
        envelope_combos=[(int(se),int(we),int(oe))]
    else:
        split_envelopes_requested = any(x is not None for x in (
            args.solar_envelope, args.onshore_wind_envelope, args.offshore_wind_envelope
        ))
        if split_envelopes_requested:
            if str(args.envelope).lower() == "auto":
                require(args.solar_envelope is not None and args.onshore_wind_envelope is not None and args.offshore_wind_envelope is not None,
                        "with --envelope auto, all three split envelope overrides must be provided")
                common_env = None
            else:
                common_env = int(args.envelope)
            se = args.solar_envelope if args.solar_envelope is not None else common_env
            we = args.onshore_wind_envelope if args.onshore_wind_envelope is not None else common_env
            oe = args.offshore_wind_envelope if args.offshore_wind_envelope is not None else common_env
            for name,value in (("solar",se),("onshore wind",we),("offshore wind",oe)):
                require(value is not None and 1 <= int(value) <= 100, f"{name} envelope must be an integer in [1,100]")
            envelope_combos=[(int(se),int(we),int(oe))]
        else:
            envs=ENVELOPES if str(args.envelope).lower()=="auto" else [int(args.envelope)]
            envelope_combos=[(e,e,e) for e in envs]
    # Geography/VRE construction is the final scenario-specific stage. Every feasible result
    # returns the same gen/vre table shapes to the common PyPSA execution below.
    control_gen = control_geo_audit = None
    if scenario_role == "control":
        control_gen,control_geo_audit=build_control_generation_matrix(root,weo,tes,demand_targets,control_year)
    historical_gen = None
    endpoint_tes = None
    endpoint_offshore_share = None
    if scenario_role == "candidate":
        endpoint_tes = load_tes_year(tes_path, 2038)
        endpoint_offshore_share = endpoint_tes["tes_offshore_wind_share"] if args.offshore_wind_share_from_tes else args.offshore_wind_share
        require(endpoint_offshore_share is not None and 0 <= endpoint_offshore_share <= OFFSHORE_WIND_MAX_SHARE + 1e-12, "invalid 2038 offshore share")
        historical_tes = load_tes_year(tes_path, control_year)
        historical_demand = build_demand_targets(weo, historical_tes["demand_twh"], "control", control_year, control_year)
        historical_gen, _ = build_control_generation_matrix(root, weo, historical_tes, historical_demand, control_year)
    for solar_env,onshore_env,offshore_env in envelope_combos:
        if scenario_role == "control":
            gen=control_gen.copy(); geo_audit=control_geo_audit.copy()
            vre,audit=build_control_vre(root,gen,tes,solar_env,onshore_env,offshore_env,control_year)
            feasible=bool(audit.capacity_ceiling_pass.all())
            score=float((np.log(audit.solar_global_calibration)**2 + np.log(audit.wind_global_calibration)**2).mean())
        else:
            gen,geo_audit=build_independent_generation(tes,demand_targets,historical_gen,endpoint_tes,
                {"hydro_twh":args.hydro_cagr_width_pp/100,"nuclear_twh":args.nuclear_cagr_width_pp/100,"other_clean_twh":args.other_clean_cagr_width_pp/100},args.max_share_variance)
            _, historical_vre_audit = build_control_vre(root,historical_gen,historical_tes,solar_env,onshore_env,offshore_env,control_year)
            vre,audit=build_vre(root,gen,tes,solar_env,onshore_env,offshore_env,
                                args.offshore_wind_share,offshore_wind_resource_tilt,
                                geo_audit=geo_audit, historical_vre_audit=historical_vre_audit,
                                endpoint_tes=endpoint_tes, endpoint_offshore_share=endpoint_offshore_share)
            gen,geo_audit=reconcile_fixed_vre(gen,geo_audit,audit)
            feasible=bool(audit.capacity_ceiling_pass.all())
            if not bool(geo_audit.share_bounds_pass.all()):
                print("DIAGNOSTIC: aggregate geography outside reference band; no residual redistribution")
            score=float((np.log(audit.solar_global_calibration)**2+np.log(audit.wind_global_calibration)**2).mean())
        scan.append({"solar_envelope":solar_env,"onshore_wind_envelope":onshore_env,"offshore_wind_envelope":offshore_env,
                     "scenario_role":scenario_role,
                     "feasible_capacity_ceilings_and_share_bounds":feasible,"calibration_score":score,
                     "max_solar_pu":float(audit.solar_max_pu.max()),"max_wind_pu":float(audit.wind_max_pu.max()),
                     "max_relative_share_variance":(args.max_share_variance if scenario_role == "candidate" else np.nan)})
        if not feasible:
            print(f"\n{scenario_role.upper()} ENVELOPES solar=top{solar_env:02d} onshore=top{onshore_env:02d} offshore=top{offshore_env:02d} REJECTED BY REGIONAL VRE CAPACITY CEILING")
            print("  region                         solar max p.u.   wind max p.u.   status")
            print("  " + "-" * 75)
            for _, row in audit.iterrows():
                solar_pu = float(row.solar_max_pu)
                wind_pu = float(row.wind_max_pu)
                status = "PASS" if bool(row.capacity_ceiling_pass) else "FAIL"
                print(f"  {str(row.region):30s} {solar_pu:14.6f} {wind_pu:14.6f}   {status}")
            failed = audit.loc[~audit.capacity_ceiling_pass.astype(bool),
                               ["region", "solar_max_pu", "wind_max_pu", "capacity_ceiling_pass"]]
            if not failed.empty:
                print("  Binding failed row(s):")
                for _, row in failed.iterrows():
                    causes = []
                    if float(row.solar_max_pu) > 1.0 + 1e-9:
                        causes.append(f"solar={float(row.solar_max_pu):.6f} p.u.")
                    if float(row.wind_max_pu) > 1.0 + 1e-9:
                        causes.append(f"wind={float(row.wind_max_pu):.6f} p.u.")
                    print(f"    {row.region}: " + ", ".join(causes))
            # Preserve diagnostics even though the run will abort if no envelope is feasible.
            pd.DataFrame(scan).to_csv(outdir/f"TES{args.year}-envelope-scan.csv",index=False,float_format="%.10f")
            rejected_audit_path = outdir/f"TES{args.year}-vre-audit-rejected-s{solar_env:02d}-on{onshore_env:02d}-off{offshore_env:02d}.csv"
            audit.to_csv(rejected_audit_path,index=False,float_format="%.10f")
            print(f"  Rejected VRE audit: {rejected_audit_path}")
            print(f"  Envelope scan:      {outdir/f'TES{args.year}-envelope-scan.csv'}")
        if feasible: candidates.append((score,solar_env,onshore_env,offshore_env,gen,geo_audit,vre,audit))
    require(candidates,"no feasible ERA5 siting envelope combination under TES capacities and conservative geography bounds")
    candidates.sort(key=lambda z:(z[0],z[1],z[2],z[3]))
    _,solar_env,onshore_env,offshore_env,gen,geo_audit,vre,vre_audit=candidates[0]

    if scenario_role == "candidate":
        hydro_capacity = hydro_power_2038(root,historical_gen.hydro_twh) * (float(tes["hydro_twh"])/historical_gen.hydro_twh.sum())
        hydro_cf = gen.hydro_twh*1000/(hydro_capacity*HOURS)
        require(bool(((hydro_cf >= HYDRO_HARD_FLOOR_SHARE-1e-9)&(hydro_cf <= 1+1e-9)).all()), "hydro physical capacity/floor conflict: "+str(hydro_cf.to_dict()))
        vre["hydro_capacity"]=hydro_capacity
        geo_audit["hydro_capacity_gw"]=geo_audit.region.map(hydro_capacity)
        geo_audit["hydro_required_cf"]=geo_audit.region.map(hydro_cf)

    # TES accounting reconciliation. Support both workbook accounting conventions:
    #   1) legacy/inclusive: final generation = demand + exported storage-loss allowance
    #   2) current/exclusive: final generation = demand; storage-loss allowance is informational
    #      and storage conversion losses are handled endogenously by PyPSA.
    # Pick the convention that closes to the exported final-generation requirement within the
    # existing source-rounding tolerance. Tiny positive residuals are represented explicitly as
    # non-physical accounting supply rather than as unserved energy.
    _demand_twh = float(tes["demand_twh"])
    _storage_losses_twh = float(tes["storage_losses_twh"])
    _final_generation_twh = float(tes["final_generation_twh"])
    _residual_excluding_losses = _demand_twh - _final_generation_twh
    _residual_including_losses = _demand_twh + _storage_losses_twh - _final_generation_twh
    _tol_twh = 0.1

    if abs(_residual_excluding_losses) <= _tol_twh:
        storage_loss_accounting_mode = "excluded-from-final-generation"
        accounting_reconciliation_twh = _residual_excluding_losses
    elif abs(_residual_including_losses) <= _tol_twh:
        storage_loss_accounting_mode = "included-in-final-generation"
        accounting_reconciliation_twh = _residual_including_losses
    else:
        raise ValueError(
            "TES export does not close under either supported storage-loss accounting convention: "
            f"demand={_demand_twh:.6f} TWh, storage_losses={_storage_losses_twh:.6f} TWh, "
            f"final_generation={_final_generation_twh:.6f} TWh, "
            f"residual_excluding_losses={_residual_excluding_losses:+.6f} TWh, "
            f"residual_including_losses={_residual_including_losses:+.6f} TWh; "
            f"allowed source-rounding tolerance is +/-{_tol_twh:.1f} TWh"
        )

    if accounting_reconciliation_twh < -1e-9:
        raise ValueError(
            "TES final-generation requirement exceeds the selected accounting demand basis by "
            f"{-accounting_reconciliation_twh:.6f} TWh. A negative accounting reconciliation is not "
            "silently converted into a sink; inspect the TES export."
        )
    # Validate the raw residual above before normalizing only the control.
    raw_accounting_reconciliation_twh = accounting_reconciliation_twh
    reconciliation_resolution_twh = 1e-7  # 100 kWh
    if scenario_role == "control":
        accounting_reconciliation_twh = (
            round(accounting_reconciliation_twh / reconciliation_resolution_twh)
            * reconciliation_resolution_twh
        )
    reconciliation_normalization_delta_twh = (
        accounting_reconciliation_twh - raw_accounting_reconciliation_twh
    )
    require(abs(reconciliation_normalization_delta_twh) <= 5e-8 + 1e-15,
            "accounting normalization exceeds 50 kWh")
    if "rounding_reconciliation_twh" not in gen.columns:
        gen["rounding_reconciliation_twh"] = 0.0
    if accounting_reconciliation_twh > 1e-12:
        _demand_share = demand_targets.set_index("region").tes_candidate_demand_twh.astype(float).reindex(PARENTS)
        _demand_share /= _demand_share.sum()
        gen.loc[PARENTS, "rounding_reconciliation_twh"] = _demand_share * accounting_reconciliation_twh

    row_targets=gen.sum(axis=1)

    annual=pd.concat([demand_targets.set_index("region"),row_targets.rename("gross_generation_target_twh"),gen],axis=1)
    annual["tes_storage_loss_accounting_mode"] = storage_loss_accounting_mode
    annual["tes_accounting_reconciliation_twh"] = accounting_reconciliation_twh
    annual["tes_raw_accounting_reconciliation_twh"] = raw_accounting_reconciliation_twh
    annual["tes_reconciliation_normalization_delta_twh"] = reconciliation_normalization_delta_twh
    annual["tes_reconciliation_normalization_delta_kwh"] = reconciliation_normalization_delta_twh * 1e9
    annual["tes_reconciliation_resolution_twh"] = reconciliation_resolution_twh if scenario_role == "control" else 0.0
    annual["annual_generation_minus_gross_target_twh"]=gen.sum(axis=1)-row_targets
    annual.reset_index().to_csv(outdir/f"TES{args.year}-geographic-annual-controls.csv",index=False,float_format="%.10f")
    geo_audit.to_csv(outdir/f"TES{args.year}-geographic-audit.csv",index=False,float_format="%.10f")
    pd.DataFrame(scan).to_csv(outdir/f"TES{args.year}-envelope-scan.csv",index=False,float_format="%.10f")
    vre_audit.to_csv(outdir/f"TES{args.year}-vre-audit.csv",index=False,float_format="%.10f")
    demand_audit.to_csv(outdir/f"TES{args.year}-demand-shape-audit.csv",index=False,float_format="%.10f")

    print(f"\nTES {args.year} GEOGRAPHIC + TRANSFER + 2025-WEATHER stress-test preflight")
    print("="*80)
    print(f"Hourly demand chronology:           {effective_load_case} (requested {args.load_case})")
    print(f"TES export:                         {tes_path}")
    print(f"TES row role:                       {tes['row_role']} (control year {control_year})")
    print(f"TES available years:                {tes['available_years']}")
    print(f"TES pre-storage demand:             {tes['demand_twh']:,.6f} TWh")
    print(f"Regional demand sum:                {demand_targets.tes_candidate_demand_twh.sum():,.6f} TWh")
    print(f"TES final generation requirement:   {tes['final_generation_twh']:,.6f} TWh")
    print(f"TES storage-loss allowance:         {tes['storage_losses_twh']:,.6f} TWh")
    print(f"Storage-loss accounting mode:       {storage_loss_accounting_mode}")
    print(f"Accounting reconciliation:          {accounting_reconciliation_twh:,.6f} TWh")
    print(f"Raw accounting reconciliation:      {raw_accounting_reconciliation_twh:.12f} TWh")
    print(f"Normalized accounting reconciliation: {accounting_reconciliation_twh:.12f} TWh")
    print(f"Reconciliation normalization delta: {reconciliation_normalization_delta_twh * 1e9:+.6f} kWh")
    print(f"Regional gross generation targets:  {row_targets.sum():,.6f} TWh")
    print(f"Selected ERA5 solar envelope:       top{solar_env:02d}")
    print(f"Selected ERA5 onshore envelope:     top{onshore_env:02d}")
    print(f"Selected ERA5 offshore envelope:    top{offshore_env:02d}")
    print(f"Regional VRE resource-geography weighting (legacy/default): {args.resource_tilt:.3f}")
    print(f"Solar resource-geography weighting:                 {solar_resource_tilt:.3f}")
    print(f"Onshore wind resource-geography weighting:          {onshore_wind_resource_tilt:.3f}")
    print(f"Offshore wind resource-geography weighting:         {offshore_wind_resource_tilt:.3f}")
    print(f"Total clean-generation geography weighting:         {clean_resource_tilt:.3f}")
    if scenario_role == "control":
        print("Offshore wind treatment:            observed 2025 regional onshore/offshore mix (candidate share ignored)")
    else:
        _offshore_source = "TES-export.csv" if args.offshore_wind_share_from_tes else "CLI/default"
        print(f"Offshore wind share of total wind:  {args.offshore_wind_share:.1%} ({_offshore_source}; candidate; historical-to-fixed-endpoint capacity geography)")
        print(f"Offshore wind capacity:             {tes['wind_gw']*args.offshore_wind_share:,.3f} GW of {tes['wind_gw']:,.3f} GW total wind")
    print(f"Max gen-share variance vs demand:   +/-{args.max_share_variance:.1%} relative")
    print(f"Max calibrated solar p.u.:          {vre_audit.solar_max_pu.max():.6f}")
    print(f"Max calibrated wind p.u.:           {vre_audit.wind_max_pu.max():.6f}")
    print(f"TES BESS canonical:                 {BESS_P_GW:,.6f} GW / {BESS_E_TWH:,.8f} TWh / {BESS_RTE:.1%} RTE")
    print(f"TES BESS export energy:             {tes['existing_bess_energy_twh']:,.8f} TWh")
    print(f"TES BESS export multiplier:         {tes_bess_multiplier:.15f}x")
    print(f"TES BESS diagnostic run:            {BESS_P_GW*args.bess_power_multiplier:,.6f} GW / {BESS_E_TWH*args.bess_energy_multiplier:,.8f} TWh")
    print(f"BESS geographic allocation:         {args.bess_allocation}")
    _dshare=pd.Series({r:float(demand[r].sum()) for r in PARENTS}); _dshare/=_dshare.sum()
    _vshare=(gen["solar_twh"].astype(float)+gen["wind_twh"].astype(float)).reindex(PARENTS); _vshare/=_vshare.sum()
    _bshare=_vshare if args.bess_allocation=="vre-share" else _dshare
    print("BESS regional shares:")
    for _r in PARENTS:
        print(f"  {_r:28s} share={_bshare[_r]:.3%}  power={BESS_P_GW*args.bess_power_multiplier*_bshare[_r]:10.3f} GW  energy={BESS_E_TWH*args.bess_energy_multiplier*_bshare[_r]:8.3f} TWh")
    _pshp,_pshe,_pshglob=pumped_storage_for_selected_year(
        root,tes,args.psh_hydro_growth_fraction,args.psh_duration_hours,psh_global_power_override_gw
    )
    _control_hydro_generation_twh=float(tes["control_hydro_twh"])
    _test_candidate_hydro_generation_twh=float(tes["hydro_twh"])
    _ordinary_hydro_growth=_test_candidate_hydro_generation_twh/_control_hydro_generation_twh-1.0
    _hydro_power = vre.get("hydro_capacity", hydro_power_2038(root, gen.hydro_twh))
    _hydro_total_power_gw = float(_hydro_power.sum())
    _hydro_floor_power_gw = _hydro_total_power_gw * HYDRO_HARD_FLOOR_SHARE
    _hydro_dispatchable_above_floor_gw = _hydro_total_power_gw - _hydro_floor_power_gw
    print(f"Hydro hard-floor share:                {HYDRO_HARD_FLOOR_SHARE:.3%}")
    print(f"Hydro hard-floor capacity:             {_hydro_floor_power_gw:,.3f} GW")
    print(f"Hydro dispatchable above floor:        {_hydro_dispatchable_above_floor_gw:,.3f} GW")
    print(f"PSH empirical baseline (IHA end-2025): {PSH_2025_GLOBAL_GW:,.3f} GW")
    print(f"Ordinary-hydro growth vs control row:  {_ordinary_hydro_growth:.1%} "
          f"({_test_candidate_hydro_generation_twh:,.3f} / {_control_hydro_generation_twh:,.3f} TWh)")
    if args.psh_power_from_tes:
        print(f"PSH power source:                      TES-export.csv psh_power_gw = {_pshglob:,.6f} GW")
    if args.psh_duration_from_tes:
        print(f"PSH duration source:                   TES-export.csv psh_duration_hours = {args.psh_duration_hours:,.6f} h")
    else:
        print(f"PSH growth rule:                       {args.psh_hydro_growth_fraction:.1%} of ordinary-hydro growth, 201 GW floor")
    print(f"Pumped storage diagnostic:          {_pshglob:,.3f} GW / {_pshe.sum():,.6f} TWh / {args.psh_rte:.1%} RTE ({args.psh_duration_hours:.1f} h)")
    print(f"Transfer formulation:                {'global-copperplate-control' if use_copperplate and scenario_role == 'control' else ('global-copperplate-diagnostic' if use_copperplate else args.transfer_mode)}")
    if use_copperplate:
        _cp_cap=float(transfer_specs[0]["capacity_a_to_b_gw"]) if transfer_specs else float("nan")
        print("Transmission abstraction:            COMPLETE 7-BUS LOSSLESS MESH (NONPHYSICAL ADEQUACY UPPER BOUND)")
        print(f"Copper-plate cap per direction:      {_cp_cap:,.3f} GW (= peak global hourly demand)")
        print("Copper-plate efficiency:             100.0%")
    elif args.transfer_mode == "explicit":
        print(f"Transmission dataset:                {transfer_path}")
        print(f"Transmission reference year:         {transfer_reference_year}")
        print(f"Transmission capacity multiplier:    {args.transfer_capacity_multiplier:.3f}x")
        print(f"Transmission scenario column:        {'2025_operational_gw' if scenario_role == 'control' else '2038_' + args.transfer_scenario + '_mobilization_gw'}")
        print(f"Transmission range point:            {args.transfer_range_point}")
        print(f"Default transfer efficiency:         {args.transfer_efficiency:.1%}")
    else:
        print(f"Transfer cap per corridor:           {args.transfer_share:.1%} of smaller endpoint peak")
        print(f"Transfer one-way efficiency:         {args.transfer_efficiency:.1%}")
    if scenario_role == "control":
        _geo_label=f"WEO Historical {control_year} control"
        print(f"\nDerived {args.year} annual demand geography ({_geo_label}):")
    else:
        _alpha=float(demand_targets.demand_geography_interpolation_alpha.iloc[0])
        _geo_label=(f"WEO Historical {control_year} -> {DEMAND_GEOGRAPHY_TARGET_YEAR} "
                    "candidate endpoint [CPS 2050]")
        print(f"\nDerived {args.year} annual demand geography ({_geo_label}):")
        print(f"  interpolation alpha: {_alpha:.6f} "
              f"({args.year}-{control_year})/({DEMAND_GEOGRAPHY_TARGET_YEAR}-{control_year}), clamped to [0,1]")
    for r in demand_targets.itertuples(index=False):
        if scenario_role == "control":
            _source=f"Historical {control_year}"
        else:
            _source=f"endpoint={r.selected_weight_scenario}"
        print(f"  {r.region:28s} {r.tes_candidate_demand_twh:10.3f} TWh  share={r.tes_candidate_demand_share:.3%}  source={_source}")
    print("\nAnnual generation geography before chronology:")
    for region in PARENTS:
        print(f"  {region:28s} demand={demand_targets.set_index('region').loc[region,'tes_candidate_demand_twh']:10.3f}  gross_gen={gen.loc[region].sum():10.3f}  net={gen.loc[region].sum()-demand_targets.set_index('region').loc[region,'tes_candidate_demand_twh']:+10.3f} TWh")
    if use_copperplate:
        print("\nGlobal copper-plate diagnostic links (complete mesh; nonphysical):")
        for spec in transfer_specs:
            print(f"  {str(spec['region_a']):28s} <-> {str(spec['region_b']):28s} "
                  f"{float(spec['capacity_a_to_b_gw']):10.3f} GW each direction, 100% efficient")
    elif args.transfer_mode == "explicit":
        print("\nTransmission interfaces/projects (explicit directional capacity):")
        for spec in transfer_specs:
            a=str(spec["region_a"]); b=str(spec["region_b"]); lid=str(spec["link_id"])
            print(f"  {lid:16s} {a:28s} -> {b:28s} {float(spec['capacity_a_to_b_gw']):9.3f} GW  "
                  f"{b} -> {a} {float(spec['capacity_b_to_a_gw']):9.3f} GW")
    else:
        print("\nTransfer corridors (LEGACY capacity = share x smaller endpoint peak):")
        for spec in transfer_specs:
            print(f"  {str(spec['region_a']):28s} <-> {str(spec['region_b']):28s} "
                  f"{float(spec['capacity_a_to_b_gw']):10.3f} GW")
    print(f"\nAnnual controls: {outdir/f'TES{args.year}-geographic-annual-controls.csv'}")
    print(f"VRE audit:       {outdir/f'TES{args.year}-vre-audit.csv'}")
    print(f"Geo audit:       {outdir/f'TES{args.year}-geographic-audit.csv'}")
    if args.preflight_only: return

    _transfer_label = "global copper-plate sharing" if use_copperplate else "interregional transfer"
    print(f"\nSolving seven-region TES {args.year} stress test with {_transfer_label}, {effective_load_case} demand chronology, and 2025 weather")
    checkpoint_path=outdir/f"TES{args.year}-solved-network.nc"
    resume_path=None
    if args.resume_checkpoint is not None:
        resume_path=args.resume_checkpoint if args.resume_checkpoint.is_absolute() else root/args.resume_checkpoint
    _,hourly,summary,transfer_summary=build_network(root,demand,gen,vre,tes,args.solver,
                                   args.bess_power_multiplier,args.bess_energy_multiplier,
                                   args.psh_hydro_growth_fraction,args.psh_duration_hours,psh_global_power_override_gw,args.psh_rte,
                                   transfer_specs,args.transfer_marginal_cost,
                                   args.bess_allocation,checkpoint_path,resume_path)
    hourly_path=outdir/f"TES{args.year}-hourly.csv"
    summary_path=outdir/f"TES{args.year}-regional-summary.csv"
    transfer_path=outdir/f"TES{args.year}-transfer-summary.csv"
    hourly.to_csv(hourly_path,index=False,float_format="%.10f")
    summary.to_csv(summary_path,index=False,float_format="%.10f")
    transfer_summary.to_csv(transfer_path,index=False,float_format="%.10f")
    print(f"  Unserved energy: {summary.unserved_twh.sum():,.6f} TWh")
    print(f"  Shortage hours:  {int(summary.unserved_hours.sum()):,d} region-hours")
    print(f"  Peak unserved:   {summary.peak_unserved_gw.max():,.3f} GW")
    print(f"  Spill:           {summary.spill_twh.sum():,.6f} TWh")
    print(f"  VRE curtailment: {summary.vre_curtailment_twh.sum():,.6f} TWh")
    print(f"  Transfer sent:   {(transfer_summary.a_to_b_sent_twh.sum()+transfer_summary.b_to_a_sent_twh.sum()):,.6f} TWh")
    print(f"  Max corridor utilization: {transfer_summary.max_utilization_fraction.max():.1%}" if len(transfer_summary) else "  Max corridor utilization: n/a")
    print("\nOutputs")
    print("="*80)
    print(f"Summary:  {summary_path}")
    print(f"Hourly:   {hourly_path}")
    print(f"Transfers:{transfer_path}")

if __name__ == "__main__":
    main()
