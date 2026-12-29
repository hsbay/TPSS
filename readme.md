# Total Power System Simulator (TPSS) — Net Zero Chronological Power System Simulation

The Total Power System Simulator (TPSS) is a chronological global power system simulation developed to model electricity system adequacy under accelerated net zero pathways from the *2030s Net Zero Playbook*.

TPSS connects annual Total Energy System (TES) pathways to net zero with hourly power system simulation using PyPSA. It enables researchers, energy professionals, policymakers and climate advocates to investigate how a proposed electricity generation and storage portfolio can meet electricity demand throughout the entire year under specified modeling assumptions.

This repository contains a frozen version of the verified v15e implementation used in the simulation experiments.

## Research objective

Annual energy system models can establish whether a proposed generation portfolio produces sufficient electricity over a year, but annual energy sufficiency does not establish that electricity demand can be met at every hour of that year.

TPSS was developed to investigate whether the electricity generation and storage portfolios established through the 2030s Net Zero Playbook's Total Energy System (TES) model can maintain hourly electricity resource adequacy under an accelerated fossil phaseout and substantial growth in electricity demand resulting from economy-wide electrification.

The simulation provides a chronological test of these portfolios, identifying potential temporal and regional mismatches between electricity supply and demand, assessing the adequacy and utilization of installed storage, and examining renewable generation curtailment and dependence on interregional electricity exchanges under the specified modeling assumptions.

## How the model works

The Total Energy System (TES) model establishes annual electricity demand, generation mix, installed renewable capacity, storage requirements and the fossil phaseout trajectory. TPSS translates these annual global requirements into a seven-region chronological power system model.

The simulation:

- Allocates annual electricity demand, generation and installed capacity across seven global superregions using historical inventories, International Energy Agency World Energy Outlook (WEO) geographic data and renewable resource characteristics.
- Constructs 8,760-hour renewable generation profiles using 2025 ERA5 weather reanalysis data and electricity demand profiles using historical and transformed demand chronologies.
- Models solar, wind, hydro, nuclear, other clean generation, remaining fossil generation, battery storage, pumped hydro storage and interregional electricity transfers.
- Solves hourly power dispatch and reports unserved energy, shortage hours, renewable curtailment, storage utilization and electricity transfers.
- Supports iterative testing of alternative TES generation and capacity portfolios to investigate resource adequacy along the transition pathway.

Annual generation and capacity requirements are supplied through a multi-year TES export derived from a companion Google Sheets workbook. The runner reads the requirements for the selected year directly, allowing the simulation to evaluate electricity system adequacy throughout the economy-wide pathway to net zero, including intermediate transition years, the net zero endpoint and subsequent fossil phaseout.

### Input data and preparation

The 2025 control portfolio uses historical geographic and regional electricity generation inventories. Candidate-year portfolios are geographically allocated using technology-specific allocation methods that consider historical growth trajectories, renewable resource characteristics and regional demand projections derived from the IEA World Energy Outlook 2026.

Regional demand profiles are constructed from historical electricity demand data and transformed to represent changing electricity consumption patterns associated with economy-wide electrification, including managed electricity demand.

Wind and solar generation profiles are derived from 2025 ERA5 weather reanalysis data obtained through NSF/NCAR archives, with geographic processing using Natural Earth and GEBCO datasets.

The annual TES export prescribes global electricity demand, generation and installed capacity requirements. TPSS performs the geographic allocation and hourly profile construction, after which PyPSA determines hourly generation dispatch, storage operation and interregional electricity exchanges.

Detailed input sources, data transformations, calibration methods and geographic allocation assumptions are documented in [Data Provenance](docs/DATA_PROVENANCE.md), [Model Assumptions](docs/MODEL_ASSUMPTIONS.md) and [Historical Demand Data Preparation](docs/download_notes.md).

## Scope and interpretation

The reference experiments cover the 2025–2050 TES central pathway, with annual preflight validation across all 26 years and full hourly dispatch simulations for 2025, 2026, 2031, 2038 and 2050.

| Experiment                 | Purpose                                                                      |
| -------------------------- | ---------------------------------------------------------------------------- |
| 2025                       | Reference control year                                                       |
| 2026                       | Early transition pathway assessment                                          |
| 2031                       | Intermediate transition pathway assessment                                   |
| 2038                       | Final candidate portfolio assessment                                         |
| 2050                       | Longer-term pathway assessment                                               |
| 2025–2050 annual preflight | Annual input consistency and physical consistency checks across all 26 years |

The canonical launcher uses the 2025 reference weather chronology for all scenario years, providing a common meteorological reference against which different electricity system portfolios can be evaluated. Annual preflight validation establishes input consistency but does not establish hourly resource adequacy for years in which full chronological simulations have not been performed.

Due to limitations in modeling interregional transmission globally, TPSS uses a seven-region lossless copperplate representation with unconstrained electricity exchanges between regions. Electricity networks within individual regions are not geographically resolved. This establishes an optimistic global resource adequacy bound under the modeled assumptions.

The principal modeling and interpretation limitations are:

- **Geographic resolution:** Regional aggregation does not resolve local electricity supply and demand mismatches or physical transmission corridors.
- **Temporal resolution:** One-hour simulation intervals do not establish sub-hourly balancing, frequency stability or other operational grid reliability requirements.
- **Weather chronology:** A single reference weather year does not establish adequacy across interannual weather variability or a broader range of extreme weather events.
- **Generation and storage representation:** Generation availability and storage operation are subject to simplified technology-specific assumptions, including constant nuclear and other clean generation profiles, energy- and power-constrained hydro generation, and cyclic storage state of charge.
- **Infrastructure deployment:** Installed generation and storage portfolios are prescribed inputs. Hourly resource adequacy does not independently establish their deployment feasibility.
- **Economic feasibility:** Dispatch cost coefficients represent operational priorities rather than actual system costs. The simulation is not an economic optimization of the transition pathway.
- **Interregional exchanges:** Modeled electricity transfers characterize the resulting dispatch and do not establish minimum transmission requirements or physical transmission deliverability.

The simulation evaluates the electricity system component of the TES pathway. Its results do not independently establish the achievement of economy-wide net zero.

Further methodological details are provided in [Model Assumptions](docs/MODEL_ASSUMPTIONS.md).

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

### Reproduce the sampled reference hourly simulation experiments

```bash
for year in 2025 2026 2031 2038 2050; do
    ./bin/make_run_pypsa.bash "$year" || exit 1
done
```

The canonical launcher resolves the repository root, applies the reference simulation configuration, creates a unique output directory and records the execution command and console log. Direct execution of the Python runner with its default parameters does not necessarily reproduce the canonical configuration.

The reference configuration and runtime environment history are documented in [Reproduction](docs/REPRODUCTION.md).

Results are written to `processed/`, including regional annual controls, geographic and renewable resource audits, hourly dispatch data, regional summaries, transmission summaries and solved-network checkpoints.

### Reference Simulation Outputs and Analysis Notebooks

Two reference simulation runs are distributed with the project: the 2025 control and the 2038 final candidate. Each run is identified by a unique run identifier, which also serves as its directory name under `processed/`.

| Scenario | Run identifier |
|---|---|
| 2025 | `TES2025pypsa20261220225213` |
| 2038 | `TES2038pypsa20261220225603` |

The reference outputs provide the source data for two complementary analysis notebooks:

- [TPSS System Characteristics](notebooks/TPSS_system_diagnostics.ipynb) — installed capacity, annual energy, hourly system closure, demand and generation characteristics, storage operation and interregional electricity exchanges.
- [TPSS Adequacy Diagnostics](notebooks/TPSS_adequacy_diagnostics.ipynb) — detailed examination of chronological resource adequacy, periods of system stress and storage utilization.

The notebooks operate on existing simulation outputs without modifying the underlying model or executing additional solver runs.

## Validation and Verification

The present and latest (version 15e) implementation underwent hourly simulation verification and annual input validation, as well as repository migration regression testing.

Annual preflight validation passed for all 26 years of the 2025–2050 TES central pathway. Full chronological simulations for the five sampled years — 2025, 2026, 2031, 2038 and 2050 — completed with optimal solver status that resulted in zero reported unserved energy and zero shortage hours, both before and after repository migration.

Migration regression testing established byte-identical reproduction for 28 of 32 candidate-year CSV comparisons, including hourly dispatch outputs, regional and interregional transfer summaries, annual controls, geographic and renewable resource audits, and envelope scans. Differences in demand-shape audit files remain documented, and historical control equivalence was assessed at reported console precision.

The system characteristics notebook provides additional numerical verification of the 2025 control and 2038 final candidate, including hourly electricity balance, interregional transfer reconciliation, unserved demand and storage state-of-charge bounds.

These verification activities establish numerical consistency for reproducibility within the tested reference configuration and runtime environment. Independent scientific review, fresh-environment installation, cross-platform numerical reproduction and hourly adequacy testing of unsampled years remain outstanding.

Detailed verification results and validation boundaries are documented in [Validation](docs/VALIDATION.md) and [Reproduction](docs/REPRODUCTION.md). The [Migration SHA-256 Manifest](docs/MIGRATION-SHA256SUMS.txt) records file integrity evidence for the reviewed source and input files.

## Results Summary and Interpretation

| System characteristic                | 2025   | 2038   |
| ------------------------------------ | ------ | ------ |
| Annual demand (TWh)                  | 32,402 | 63,421 |
| Clean generation share               | 42.24% | 100%   |
| Solar capacity (TW)                  | 2.82   | 26.94  |
| Wind capacity (TW)                   | 1.29   | 5.85   |
| Battery storage energy capacity (TWh)| 0.83   | 31.88  |
| Pumped hydro storage energy capacity (TWh)| 1.61   | 19.20  |
| Variable renewable energy (VRE) curtailment| 0%     | 0.73%  |
| Annual interregional exchanges (TWh) | 379    | 10,187 |
| Peak aggregate hourly interregional exports (TW)| 1.09   | 2.62   |
| Unserved hours                       | 0      | 0      |

The 2038 final candidate demonstrates hourly electricity resource adequacy throughout the 2025 reference weather chronology without fossil electricity generation, while serving approximately 96% more annual electricity demand than the 2025 control portfolio.

This result is conditional on the prescribed generation and storage portfolio, regional allocation, demand and renewable generation profiles, and unconstrained interregional electricity exchanges. It establishes chronological resource adequacy under the modeled assumptions but does not independently establish physical grid feasibility or economy-wide net zero.


### Investigate alternative TES pathways

The runner accepts alternative annual TES export files and configurable simulation parameters. This allows users to investigate different electricity demand trajectories, generation portfolios, renewable siting envelopes, storage configurations and interregional transmission assumptions.

Alternative pathways must satisfy the runner's input contracts and physical consistency checks. Refer to the reproduction and model assumptions documentation before modifying the canonical configuration.

## Repository layout

- `bin/`: canonical simulation runner and launcher scripts.
- `config/`: annual TES controls, demand profiles, hydro inventories and ERA5-derived renewable resource inputs.
- `IN/`: WEO source data.
- `provenance/`, `hotfixes/`: historical demand preparation and methodological evidence.
- `docs/`: reproduction instructions, model assumptions, validation and data provenance.
- `processed/`: generated simulation results, generally excluded from Git minus the core reference simulations.
- `requirements*.txt`: curated dependencies and historical development environment records.
- `notebooks/TPSS_system_diagnostics.ipynb`: system characteristics and numerical verification of reference simulation outputs.
- `notebooks/TPSS_adequacy_diagnostics.ipynb`: chronological resource adequacy, system stress and storage operation analysis.

## Documentation

- [Reproduction](docs/REPRODUCTION.md) — reference execution configuration, reproduction instructions, runtime environment history and reproduction boundaries.
- [Model Assumptions](docs/MODEL_ASSUMPTIONS.md) — geographic allocation, demand and generation profiles, storage representation, dispatch methodology and transmission assumptions.
- [Validation](docs/VALIDATION.md) — scientific verification, migration regression results and outstanding validation activities.
- [Data Provenance](docs/DATA_PROVENANCE.md) — input data sources, processing provenance, traceability and distribution considerations.
- [Historical Demand Data Preparation](docs/download_notes.md) — historical demand data acquisition, regional proxies, imputation and profile corrections.
- [Migration SHA-256 Manifest](docs/MIGRATION-SHA256SUMS.txt) — recorded SHA-256 checksums of reviewed source code, input data and supporting files at the time of repository migration.

## Research and review

TPSS was developed as part of the [2030s Net Zero Playbook](https://bit.ly/NZpbk) research project, which investigates accelerated, institutionally plausible pathways to economy-wide net zero.

Independent review is welcomed, particularly in the areas of electricity resource adequacy, renewable resource modeling, regional electricity demand projections, storage representation, geographic allocation, transmission assumptions and computational reproducibility.

### AI-Assisted Development

TPSS was developed by Shannon A. Fiume in collaboration with ChatGPT. ChatGPT contributed to methodological development, software implementation, debugging, numerical verification, data analysis, visualization and technical documentation.

The research direction, methodological decisions, modeling assumptions, acceptance criteria and final implementation and editorial decisions remained under human direction and control.

Shannon A. Fiume retains responsibility for the published implementation, research findings and their interpretation.

## License

Original TPSS software and independently authored project materials are licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) license, except where otherwise indicated.

### IEA World Energy Outlook Data

This repository includes data from the International Energy Agency's World Energy Outlook 2026 Free Dataset, reformatted into CSV for computational use.

Source: International Energy Agency (2026), [World Energy Outlook 2026 Free Dataset](https://www.iea.org/data-and-statistics/data-product/world-energy-outlook-2026-free-dataset-2), IEA, Paris.

The IEA dataset and adaptations of its licensed content remain subject to the [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 license (CC BY-NC-SA 4.0)](https://creativecommons.org/licenses/by-nc-sa/4.0/).

Based on data from International Energy Agency (2026), as modified by Shannon A. Fiume for the TPSS research project.

Commercial use of the licensed IEA data requires separate permission from the IEA. Commercial licensing inquiries should be directed to compliance@iea.org.

Other third-party source materials remain subject to their respective licenses and terms of use.

The project is provided without warranty. See [license.md](license.md) for further information.