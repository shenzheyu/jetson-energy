"""Optional post-hoc analysis of saved CSV output.

pandas/matplotlib are soft-imported inside each function body, so a
matplotlib-less environment still gets a fully working discover/watch/log/run
-- only these functions (and `energy plot`) need
`pip install "jetson-energy[analysis]"`.
"""

from __future__ import annotations


def load_csv(path: str):
    """Load a CSV produced by CsvSampleWriter into a pandas DataFrame."""
    try:
        import pandas as pd
    except ImportError as e:
        raise ImportError(
            'pandas is required for this function -- install with `pip install "jetson-energy[analysis]"`'
        ) from e
    return pd.read_csv(path)


def plot_power(csv_path: str, out_path: str, rails: list[str] | None = None) -> None:
    """Plot total (and optionally per-rail) power over time from a saved CSV."""
    try:
        import matplotlib.pyplot as plt
    except ImportError as e:
        raise ImportError(
            'matplotlib is required for this function -- install with `pip install "jetson-energy[analysis]"`'
        ) from e

    df = load_csv(csv_path)
    fig, ax = plt.subplots()
    ax.plot(df["t_rel_s"], df["total_power_mw"] / 1000.0, label="total")
    for rail in rails or []:
        col = f"{rail}_power_mw"
        if col in df.columns:
            ax.plot(df["t_rel_s"], df[col] / 1000.0, label=rail)
    ax.set_xlabel("time (s)")
    ax.set_ylabel("power (W)")
    ax.legend()
    fig.savefig(out_path)
    plt.close(fig)
