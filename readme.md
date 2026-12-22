# Total Power System Simulator (TPSS) — Net Zero Chronological Power System Simulation

The Total Power System Simulator (TPSS) is a chronological global power system simulation developed to model electricity system adequacy under accelerated net zero pathways from the *2030s Net Zero Playbook*.

TPSS connects annual Total Energy System (TES) pathways to net zero with hourly power system simulation using PyPSA. It enables researchers, energy professionals, policymakers and climate advocates to investigate how a proposed electricity generation and storage portfolio can meet electricity demand throughout the entire year under specified modeling assumptions.

This repository contains a frozen version of the verified v15e implementation used in the simulation experiments.

## How the model works

The Total Energy System (TES) model establishes annual electricity demand, generation mix, installed renewable capacity, storage requirements and the fossil phaseout trajectory. TPSS translates these annual global requirements into a seven-region chronological power system model.

The simulation:

- Allocates annual electricity demand, generation and installed capacity across seven global superregions using historical inventories, International Energy Agency World Energy Outlook (WEO) geographic data and renewable resource characteristics.
- Constructs 8,760-hour electricity demand and renewable generation profiles using 2025 ERA5 weather reanalysis data and historical and transformed demand chronologies.
- Models solar, wind, hydro, nuclear, other clean generation, remaining fossil generation, battery storage, pumped hydro storage and interregional electricity transfers.
- Solves hourly power dispatch and reports unserved energy, shortage hours, renewable curtailment, storage utilization and electricity transfers.
- Supports iterative testing of alternative TES generation and capacity portfolios to investigate resource adequacy along the transition pathway.

Annual generation and capacity requirements are supplied through a multi-year TES export derived from a companion Google Sheets workbook. The runner reads the requirements for the selected year directly, allowing the simulation to evaluate electricity system adequacy throughout the economy-wide pathway to net zero, including intermediate transition years, the net zero endpoint and subsequent fossil phaseout.

## Scope and interpretation

The canonical launcher uses a global lossless copperplate and 2025 weather for all scenario years. The copperplate abstraction assumes unconstrained, lossless electricity transfers between regions mimicking lossless electricity transfers within a region. This provides a global resource adequacy upper bound under the modeled assumptions.&#x20;

However is not a forecast of grid feasibility as it is unable to forecast or precisely model transmission deliverability. Model results demonstrating hourly resource adequacy do not independently establish infrastructure deployment feasibility, economic feasibility, reliability across multiple weather years or the achievement of economy-wide net zero. These require additional analysis.

The reference experiments cover the 2025–2050 TES central pathway, with annual preflight validation across all 26 years and full hourly dispatch simulations for 2025, 2026, 2031, 2038 and 2050.

## Run or reproduce the experiments

Clone this Git repository. The simulation is implemented in Python and designed to be run from the repository root, with experiment outputs preserved in the `processed/` subdirectory.

The verified reference runtime uses Python 3.11.9. Earlier development also used a Python 3.12 environment. Historical environment inventories are preserved for reproducibility.

Create an isolated Python environment and install the curated runtime dependencies:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

Fresh isolated installation and cross-platform numerical reproduction have not yet been independently validated.

### Run a single scenario year

```bash
./bin/make_run_pypsa.bash 2038
```

### Validate annual inputs without running the hourly solver

```bash
./bin/make_run_pypsa.bash 2038 --preflight-only
```

### Reproduce the reference annual preflight experiments

```bash
for year in $(seq 2025 2050); do
    ./bin/make_run_pypsa.bash "$year" --preflight-only || exit 1
done
```

### Reproduce the reference hourly simulation experiments

```bash
for year in 2025 2026 2031 2038 2050; do
    ./bin/make_run_pypsa.bash "$year" || exit 1
done
```

The canonical launcher resolves the repository root, applies the reference simulation configuration, creates a unique output directory and records the execution command and console log.

Results are written to `processed/`, including regional annual controls, geographic and renewable resource audits, hourly dispatch data, regional summaries, transmission summaries and solved-network checkpoints.

### Investigate alternative TES pathways

The runner accepts alternative annual TES export files and configurable simulation parameters. This allows users to investigate different electricity demand trajectories, generation portfolios, renewable siting envelopes, storage configurations and interregional transmission assumptions.

Alternative pathways must satisfy the runner's input contracts and physical consistency checks. Refer to the reproduction and model assumptions documentation before modifying the canonical configuration.

## Repository layout

- `bin/`: canonical simulation runner and launcher scripts.
- `config/`: annual TES controls, demand profiles, hydro inventories and ERA5-derived renewable resource inputs.
- `IN/`: WEO source data.
- `provenance/`, `hotfixes/`: historical demand preparation and methodological evidence.
- `docs/`: reproduction instructions, model assumptions, validation and data provenance.
- `processed/`: generated simulation results, excluded from Git.
- `requirements*.txt`: curated dependencies and historical development environment records.

## Documentation

- [Reproduction](docs/REPRODUCTION.md) — execution instructions and reference environment history.
- [Model assumptions](docs/MODEL_ASSUMPTIONS.md) — geographic allocation, generation, storage, dispatch and transmission assumptions.
- [Validation](docs/VALIDATION.md) — scientific verification, regression results and validation boundaries.
- [Data provenance](docs/DATA_PROVENANCE.md) — input data sources, derivations and traceability.

## Research and review

TPSS is intended to support transparent, reproducible investigation of accelerated energy transition pathways. Its assumptions, input data, computational methods and validation results are documented to facilitate independent reproduction, technical scrutiny, domain-specific peer review and further experimentation.

# License
This software is CC-BY-4.0 and carries no warranty towards any liability, use at your own risk. See license.txt for more information.
