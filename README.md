# jetson-energy

Measure energy/power consumption of workloads on Jetson hardware — as a CLI or
as a Python library.

Developed and verified against a **Jetson AGX Orin** (Tegra234, L4T R36.4.7).
Power rail discovery is label-driven, not hardcoded to this device, so it has
a reasonable chance of working unmodified on other Jetson generations
(including Jetson Thor) — but this hasn't been verified against real Thor
hardware. Run `energy discover` on any new device first: it reports exactly
which backend works and what rails it found, with no code changes needed to
find out.

## Install

```bash
pip install -e .              # core: zero third-party dependencies
pip install -e ".[analysis]"  # adds `energy plot` (pandas + matplotlib)
```

## Important caveat: whole-system power

Jetson hardware has no per-process power attribution. Every measurement here
is **whole-system power during the measurement window** — `energy run -- <cmd>`
measures the whole board while your command runs, not that process's
exclusive draw. Keep other work off the device while measuring if you want a
clean number.

## CLI

```bash
energy discover                                  # what power sources are available here?
energy watch                                      # live power draw in the terminal
energy log --duration 30 --csv run.csv            # log power for 30s to CSV + a JSON summary
energy run -- python3 generate.py --temperature 0.8   # measure one command's energy
energy plot run.csv -o run.png --rails VDD_GPU_SOC     # plot a saved CSV (needs [analysis])
```

`energy run` splits on the first bare `--`: everything after it is passed
through to the wrapped command untouched, so the command's own flags are
never confused with `energy`'s.

## Python API

```python
from jetson_energy import measure

# Context manager, around a block of code:
with measure(label="prefill") as m:
    run_llm_prefill(prompt)
print(m.total_joules, m.average_power_w)

# Decorator, around a function -- e.g. one LLM generate() call:
@measure()
def generate(prompt):
    ...

generate("hello")
print(generate.last_energy.total_joules)  # reflects the most recent call

# Continuous logging is the same class, just with csv_path set:
with measure(interval_s=0.1, csv_path="session.csv"):
    serve_requests_for_a_while()
```

`source` defaults to `"auto"` (tries the hwmon backend, falls back to
tegrastats). Pass `source="hwmon-ina3221"` or `source="tegrastats"` to pin one
explicitly, or pass your own object implementing `open()`/`sample()`/
`close()`/`rail_names()`/`min_interval_s()` (this is also how the test suite
injects fakes instead of touching real hardware).

## Output formats

**CSV** (`--csv`/`csv_path`) — one row per sample, columns built from
whatever rails were actually discovered:

```
t_wall_iso, t_rel_s, total_power_mw,
<RAIL>_power_mw, <RAIL>_voltage_mv, <RAIL>_current_ma  (repeated per rail),
warnings
```

**JSON summary** (always produced) — `schema_version` is bumped on any
incompatible change:

```json
{
  "schema_version": 1, "source": "hwmon-ina3221", "duration_s": 149.756, "sample_count": 1498,
  "total_joules": 4821.3, "avg_power_mw": 32201.5, "peak_power_mw": 41022.0, "peak_at_s": 12.4,
  "start_wall_time_iso": "...", "end_wall_time_iso": "...",
  "rails": {
    "VDD_GPU_SOC": {"joules": 3011.2, "avg_power_mw": 20112.9, "peak_power_mw": 28800.0, "peak_at_s": 12.4, "min_power_mw": 3187.2}
  },
  "warnings": [], "label": "llama_generate_call_1",
  "note": "Whole-system power during the measurement window, not exclusive to any single process. Jetson hardware has no per-process power attribution."
}
```

Note `peak_power_mw` at the top level is the peak of *total* power at one
instant, not the sum of each rail's own peak — different rails can peak at
different times.

## Development

```bash
pip install -e ".[dev]"
pytest                 # fixture-based; no hardware needed
pytest -m hardware      # additionally cross-checks against this real device
```
