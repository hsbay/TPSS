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

`requirements-lock.txt` and `requirements-lock-original.txt` preserve the early lock; `requirements-lock-era5-shared.txt` captures the shared ERA5 virtual environment; `requirements-lock-regression.txt` captures the final native hut8 environment. `requirements-development.txt` preserves the earlier broad requirements. Both captured environments reference a local Apache Arrow 18.1.0 source build. The shared environment passed pip check; native pip check reported `pyarrow 18.1.0 is not supported on this platform`. The native environment nevertheless completed all five migration solves. Do not treat that environment as dependency-clean. PyArrow is not explicitly imported by the canonical runner. Fresh isolated installation and cross-platform numerical reproduction remain untested.
