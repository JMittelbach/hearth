#!/usr/bin/env python3
"""Where does prefill time go for Qwen3.5 (hybrid GatedDeltaNet + attention) in MLX?

1. Prefill speed for several chunk sizes (prefill_step).
2. Prefill speed with the GatedDeltaNet recurrence replaced by a no-op of the same
   shape: the difference is what the token-by-token recurrence kernel costs.
"""
import argparse
import sys
import time
from pathlib import Path

import mlx.core as mx
from mlx_lm import load
from mlx_lm.models import qwen3_5
from mlx_lm.models.cache import make_prompt_cache

sys.path.insert(0, str(Path(__file__).parent))
from agent_bench import CORPUS  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="mlx-community/Qwen3.5-9B-4bit")
    ap.add_argument("--tokens", type=int, default=8192)
    a = ap.parse_args()

    model, tok = load(a.model)
    ids = mx.array(tok.encode(CORPUS[:a.tokens * 6])[:a.tokens])
    n = ids.shape[0]

    def prefill(step, reps=2):
        best = float("inf")
        for _ in range(reps):
            cache = make_prompt_cache(model)
            t0 = time.perf_counter()
            for i in range(0, n, step):
                model(ids[None, i:i + step], cache=cache)
                mx.eval([c.state for c in cache])
            best = min(best, time.perf_counter() - t0)
            mx.clear_cache()
        return best

    prefill(512, reps=1)  # warm-up / kernel compilation
    print(f"{n} tokens")
    for step in (512, 1024, 2048, 4096, 8192):
        s = prefill(step)
        print(f"  step {step:>5}: {s:6.2f} s  {n / s:6.0f} tok/s")

    real = qwen3_5.gated_delta_update

    def noop(q, k, v, a, b, A_log, dt_bias, state=None, mask=None, **kw):
        B, _, _, Dk = q.shape
        Hv, Dv = v.shape[-2:]
        if state is None:
            state = mx.zeros((B, Hv, Dv, Dk), dtype=mx.float32)
        return mx.zeros_like(v), state

    qwen3_5.gated_delta_update = noop
    s_noop = prefill(2048)
    qwen3_5.gated_delta_update = real
    s_real = prefill(2048)
    print(f"  with recurrence    : {s_real:6.2f} s  {n / s_real:6.0f} tok/s")
    print(f"  recurrence replaced: {s_noop:6.2f} s  {n / s_noop:6.0f} tok/s")
    print(f"  -> recurrence share of prefill time: {100 * (s_real - s_noop) / s_real:.0f}%")


if __name__ == "__main__":
    main()
