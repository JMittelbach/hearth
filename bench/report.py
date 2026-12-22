#!/usr/bin/env python3
"""Print a comparison of bench/results/ollama*.json and mlx*.json as Markdown."""
import json
import sys
from pathlib import Path

RESULTS = Path(__file__).parent / "results"


def load(name):
    p = RESULTS / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else None


def main():
    tag = ("_" + sys.argv[1]) if len(sys.argv) > 1 else ""
    o, m = load("ollama_idle") or load("ollama"), load(f"mlx{tag}")
    if not (o and m):
        sys.exit("need results/ollama.json and results/mlx%s.json" % tag)
    mc = m["machine"]
    print(f"# Kopernikus benchmark: {m['model']} (MLX) vs {o['model']} (Ollama "
          f"{o['info']['version']})\n")
    print(f"{mc['chip']}, {mc['ram_gb']} GB, macOS {mc['macos']}, "
          f"MLX {m['info']['mlx']}, prefill step {m['prefill_step']}\n")

    print("## Reading a long prompt (cold, no cache)\n")
    print("| Prompt | Ollama | MLX | MLX faster by |")
    print("|---:|---:|---:|---:|")
    for po, pm in zip(o["prefill"], m["prefill"]):
        ro = po["prefill_tokens"] / po["prefill_s"]
        rm = pm["prefill_tokens"] / pm["prefill_s"]
        print(f"| {pm['prefill_tokens']:,} tok | {po['prefill_s']:.1f} s ({ro:,.0f} tok/s) "
              f"| {pm['prefill_s']:.1f} s ({rm:,.0f} tok/s) | {rm / ro:.2f}× |")

    do, dm = o["decode"], m["decode"]
    print("\n## Writing (generation speed)\n")
    print("| Ollama | MLX | MLX faster by |")
    print("|---:|---:|---:|")
    print(f"| {do['gen_tps']:.1f} tok/s | {dm['gen_tps']:.1f} tok/s "
          f"| {dm['gen_tps'] / do['gen_tps']:.2f}× |")

    ao, an, ac = o["agent"]["ollama"], m["agent"]["naive"], m["agent"]["cached"]
    print("\n## Agent session: time until the model starts answering, per turn\n")
    print("| Turn | Prompt size | Ollama | MLX without cache | MLX with cache |")
    print("|---:|---:|---:|---:|---:|")
    for to, tn, tc in zip(ao["turns"], an["turns"], ac["turns"]):
        hit = "" if tc["cache_hit"] is None else (" (hit)" if tc["cache_hit"] else " (MISS)")
        print(f"| {tc['turn']} | {tc['prompt_tokens']:,} tok "
              f"| {to['ttft_s']:.2f} s "
              f"| {tn['ttft_s']:.2f} s | {tc['ttft_s']:.2f} s ({tc['prefill_tokens']:,} new){hit} |")
    print(f"| **Total** | | **{ao['session_s']:.1f} s** | **{an['session_s']:.1f} s** "
          f"| **{ac['session_s']:.1f} s** |")
    later = lambda t: sum(x["ttft_s"] for x in t["turns"][1:]) / (len(t["turns"]) - 1)
    print(f"\nAverage wait in turns 1+: Ollama {later(ao):.2f} s, MLX without cache "
          f"{later(an):.2f} s, MLX with cache {later(ac):.2f} s.")
    print(f"MLX peak memory: {m['info']['peak_mem_gb']:.1f} GB.")


if __name__ == "__main__":
    main()
