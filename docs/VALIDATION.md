# Validation record

The prior v15e annual preflight audit passed all 26 years (2025–2050). Five sampled hourly solves passed before and after migration, with optimal status and zero reported unserved energy and shortage hours.

| Year | Reference solver seconds | Migrated seconds | Peak corridor utilization |
|---|---:|---:|---:|
| 2025 | 33.44 | 36.46 | 20.9% |
| 2026 | 33.13 | 32.86 | 30.5% |
| 2031 | 81.60 | 83.53 | 30.1% |
| 2038 | 79.14 | 79.06 | 21.8% |
| 2050 | 93.71 | 90.89 | 21.4% |

Prior migration review reported 28/32 candidate CSV comparisons byte-identical, including hourly dispatch, regional and transfer summaries, annual controls, geographic and VRE audits, and envelope scans. Demand-shape audits differed; path relocation is a plausible explanation but every field was not isolated. Historical equivalence was assessed at reported console precision. These are recorded prior results, not independently rerun for this documentation package.

The 100 kWh control normalization restored historical solver performance; general HiGHS scaling warnings remain. Subsequent diagnostic analysis of the frozen 2025 and 2038 reference simulations completed full hourly balance reconstruction across all seven modeled regions and verified global interregional electricity exchange balance. Separate offshore annual energy verification, fresh-environment reproduction, cross-platform numerical reproduction, and hourly simulation of unsampled pathway years remain outstanding. Geographic share deviations and copperplate abstraction are retained limitations.
