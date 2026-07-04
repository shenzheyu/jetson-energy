"""Example: measuring the energy cost of one LLM generate() call.

Run directly for a runnable demo (falls back to a synthetic workload if no
local model is configured via JETSON_ENERGY_EXAMPLE_MODEL); point it at a
real model to get real numbers.
"""

from __future__ import annotations

import os
import time

from jetson_energy import measure

MODEL_PATH = os.environ.get("JETSON_ENERGY_EXAMPLE_MODEL")


def real_generate(prompt: str, max_tokens: int = 64) -> str:
    from llama_cpp import Llama

    model = Llama(model_path=MODEL_PATH, n_gpu_layers=-1)
    output = model(prompt, max_tokens=max_tokens)
    return output["choices"][0]["text"]


def synthetic_generate(prompt: str, max_tokens: int = 64) -> str:
    # Stand-in so this example is runnable without a real model on hand:
    # burns CPU for roughly the same order of magnitude of time as a short
    # generation, so the energy numbers below are non-trivial.
    end = time.monotonic() + 0.5
    count = 0
    while time.monotonic() < end:
        count += 1
    return f"<{count} synthetic tokens>"


def main() -> None:
    prompt = "Explain energy efficiency on edge AI hardware in one sentence."
    generate = real_generate if MODEL_PATH else synthetic_generate
    if generate is synthetic_generate:
        print("JETSON_ENERGY_EXAMPLE_MODEL not set -- running a synthetic workload, not a real model.")

    with measure(label="generate") as m:
        output = generate(prompt)

    print(f"output: {output!r}")
    print(f"energy: {m.total_joules:.2f} J over {m.result.duration_s:.2f}s (avg {m.average_power_w:.2f} W)")


if __name__ == "__main__":
    main()
