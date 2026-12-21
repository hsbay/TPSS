# Model assumptions and limits

The 2025 historical control uses WEO historical generation geography and IPF. Candidate portfolios use independent technology allocations; regional demand shares interpolate to WEO CPS 2050 shares at model year 2038 and hold thereafter. TES controls annual world totals. Hydro, nuclear and other-clean follow historical growth corridors; fossil geography retains historical shares. Aggregate generation-share deviations from demand are diagnostic, not enforced constraints.

Hourly demand blends historical and managed shapes through 2038. Weather is fixed to 2025. Regional VRE calibration transitions toward global calibration; bounded separate wind factors enforce individual nameplate ceilings while preserving combined regional wind energy. Offshore capacity share reaches 15% in 2038. Nuclear and other-clean are flat; hydro is energy- and power-constrained. Storage is represented with cyclic state of charge and TES-sourced controls.

The global copperplate is a seven-bus lossless complete mesh with unconstrained sharing in the modeled scope; intra-region networks are not resolved. No claim of actual grid deliverability, transmission expansion feasibility, or multi-weather-year reliability follows. The explicit transmission mode is outside the verified migration scope.

Control accounting reconciliation is normalized to 100 kWh after raw validation, with maximum adjustment 50 kWh; raw and normalized values are audited. Candidate accounting and solver tolerances are unchanged. Dispatch cost coefficients are priority proxies expressed in $/MWh; with GW and hourly snapshots the raw objective is in thousands of dollars, not a system cost estimate.
