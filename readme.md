# TPSS

Seven-region TES/PyPSA hourly adequacy diagnostic, migrated from the verified v15e implementation. The canonical launcher uses a global lossless copperplate and 2025 weather for all scenario years. This is an adequacy upper bound, not a grid feasibility forecast.

## Run

Reference Python: 3.11.9. Install the curated runtime in an isolated environment (`python -m pip install -r requirements.txt`); fresh installation has not been validated. Run `./bin/make_run_pypsa.bash 2038` or add `--preflight-only`. The launcher resolves the repository root and creates a unique output directory.

## Layout

- `bin/`: canonical runner and launcher.
- `config/`: annual TES controls, demand, hydro, VRE and weather inputs.
- `IN/`: WEO source data.
- `provenance/`, `hotfixes/`: historical demand preparation evidence.
- `processed/`: generated results, excluded from Git.

See [reproduction](docs/REPRODUCTION.md), [model assumptions](docs/MODEL_ASSUMPTIONS.md), [validation](docs/VALIDATION.md), and [data provenance](docs/DATA_PROVENANCE.md).
