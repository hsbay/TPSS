# Reproduction

From the repository root, activate a Python 3.11.9 environment and install `requirements.txt`. The curated requirements are not a complete transitive lock. Historical freezes are evidence, not portable install manifests.

```bash
python -m pip install -r requirements.txt
./bin/make_run_pypsa.bash 2026 --preflight-only
for year in 2025 2026 2031 2038 2050; do
    ./bin/make_run_pypsa.bash "$year" || exit 1
done
```

The launcher selects managed load, VRE-share BESS allocation, global copperplate, solar/onshore/offshore envelopes 50/20/50, resource tilts 0/0/1, hydro/nuclear/other-clean CAGR widths of one percentage point, and TES-sourced PSH power, duration and offshore share. The historical control retains its own observed geography. The launcher owns output paths and records command and console logs. Direct runner defaults are not necessarily equivalent to launcher defaults.

For annual preflights use years 2025 through 2050 with `--preflight-only`. These do not establish hourly adequacy for every year.

## Environment history

`requirements-lock.txt` and `requirements-lock-original.txt` preserve the early lock; `requirements-lock-era5-shared.txt` captures the shared ERA5 virtual environment; `requirements-lock-regression.txt` captures the final native Workstation B environment. `requirements-development.txt` preserves the earlier broad requirements. Both captured environments reference a local Apache Arrow 18.1.0 source build. The shared environment passed pip check; native pip check reported `pyarrow 18.1.0 is not supported on this platform`. The native environment nevertheless completed all five migration solves. Do not treat that environment as dependency-clean. PyArrow is not explicitly imported by the canonical runner. Fresh isolated installation and cross-platform numerical reproduction remain untested.

## Development environment lineage

### Workstation A — original Linux development environment

Initial TPSS development began on Workstation A in December 2026,
using an x86-64 Linux virtual environment with Python 3.12.
The original environment was established on December 1.

The original TPSS requirements lockfile originated from this
environment and is preserved in requirements-lock-original.txt.

Representative package versions:

- NumPy 2.5.5
- pandas 3.1.2
- SciPy 1.18.1
- PyArrow 26.0.1
- PyPSA 1.4.0
- Linopy 0.10.1
- HiGHS 1.16.0
- NetCDF4 1.7.5.1.post1
- xarray 2026.9.0

The environment also contained notebook, visualization,
geographic processing, cloud storage, ERA5 acquisition,
and spreadsheet-processing packages.

The installed package inventory does not establish which
packages were used exclusively by TPSS, which were used by
ERA5 tooling, or which were transitive dependencies.

### Transition from Workstation A to Workstation B

Around December 6, 2026, TPSS development moved from Workstation A
to Workstation B following the decision to discontinue the
Codex-based development workflow.

Subsequent development, including the new TPSS runners
and WEO-based geographic processing code, was conducted
exclusively on Workstation B.

Two Python environments were used during this period:
the shared ERA5 virtual environment and the native
Workstation B Python environment. Both environments
had PyPSA and PyArrow installed by December 7, 2026,
as established from installed package metadata.

The precise chronology and distribution of development
and model execution between these two environments
have not been reconstructed.

### Workstation B — shared ERA5/TPSS virtual environment

Platform: x86-64 macOS 11.7.11
Python: 3.11.9

Environment record: requirements-lock-era5-shared.txt

Representative differences from Workstation A include:

- NumPy 2.2.6
- SciPy 1.17.1
- PyArrow 18.1.0, locally compiled
- HiGHS 1.16.1
- NetCDF4 1.7.5.1

This environment was used during ERA5 and TPSS
development. Its dependency consistency check passed
on December 20, 2026.

### Workstation B — native Python environment

Platform: x86-64 macOS 11.7.11
Python: 3.11.9

Environment record: requirements-lock-regression.txt

This environment was used during TPSS development
and model execution, including the final v15e scientific
verification and migration regression tests.

Representative package versions:

- NumPy 2.2.6
- pandas 3.1.2
- SciPy 1.17.1
- PyArrow 18.1.0, locally compiled
- PyPSA 1.4.0
- Linopy 0.10.1
- HiGHS 1.16.0
- NetCDF4 1.7.5.1.post1
- xarray 2026.9.0

The native environment reported a PyArrow platform
compatibility warning during pip check. All five final
TPSS migration solver regressions nevertheless completed
successfully.

### Interpretation of environment records

The historical lockfiles document development environment
provenance rather than exclusive TPSS runtime dependencies.

Differences between these records reflect platform,
Python version, local compilation, and development history.

The curated requirements.txt reflects the runtime package
versions used for the successful final migration regressions.
The final migration regressions demonstrated byte-identical
reproduction of candidate-year hourly dispatch outputs
within the native Workstation B environment.

Reproduction of the final v15e scientific results using
the shared ERA5 virtual environment has not been tested.
Fresh-environment installation and cross-platform numerical
reproduction remain to be independently verified.

The December 6 development transition is approximate and
based on the developer's recollection.
