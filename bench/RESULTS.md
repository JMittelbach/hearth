# Kopernikus benchmark: mlx-community/Qwen3.5-9B-4bit (MLX) vs qwen3.5:9b (Ollama 0.40.19)

Apple M5 Pro, 48 GB, macOS 26.5.1, MLX 0.33.0, prefill step 2048

## Reading a long prompt (cold, no cache)

| Prompt | Ollama | MLX | MLX faster by |
|---:|---:|---:|---:|
| 4,182 tok | 7.0 s (595 tok/s) | 5.2 s (809 tok/s) | 1.36× |
| 14,618 tok | 26.5 s (552 tok/s) | 19.4 s (755 tok/s) | 1.37× |
| 32,482 tok | 66.0 s (492 tok/s) | 44.6 s (728 tok/s) | 1.48× |

## Writing (generation speed)

| Ollama | MLX | MLX faster by |
|---:|---:|---:|
| 23.2 tok/s | 34.6 tok/s | 1.49× |

## Agent session: time until the model starts answering, per turn

| Turn | Prompt size | Ollama | MLX without cache | MLX with cache |
|---:|---:|---:|---:|---:|
| 0 | 19,793 tok | 37.34 s | 25.84 s | 26.15 s (19,793 new) |
| 1 | 21,821 tok | 4.53 s | 29.09 s | 3.02 s (2,029 new) (hit) |
| 2 | 24,306 tok | 5.65 s | 32.62 s | 3.97 s (2,486 new) (hit) |
| 3 | 26,714 tok | 5.61 s | 36.28 s | 3.87 s (2,409 new) (hit) |
| 4 | 28,954 tok | 5.59 s | 39.43 s | 3.71 s (2,241 new) (hit) |
| 5 | 31,346 tok | 5.92 s | 43.16 s | 4.01 s (2,393 new) (hit) |
| **Total** | | **80.2 s** | **215.6 s** | **56.6 s** |

Average wait in turns 1+: Ollama 5.46 s, MLX without cache 36.12 s, MLX with cache 3.71 s.
MLX peak memory: 7.8 GB.

## What follows from this

**Where prefill time goes** (`bench/profile_prefill.py`, 8,192 tokens):

| | Tokens/s |
|---|---:|
| Chunk size 512 | 937 |
| Chunk size 2048 (mlx-lm default) | 823 |
| Chunk size 8192 | 683 |
| GatedDeltaNet recurrence replaced by a stub | +3 % |

| Matrix multiply 2048×4096×12288 | TFLOPS |
|---|---:|
| dense, bf16 | 28.2 |
| dense, fp16 | 23.4 |
| quantized, 4 bit (how the model runs) | 16.5 |
| quantized, 8 bit | 10.9 |

- Prefill reaches about 14.5 TFLOPS. It is bound by the quantized matmul kernel, which
  manages only about 60 % of dense bf16. The linear-attention recurrence barely matters.
- Smaller chunks (512) give about 14 % for free.

**Cache design** (important for hybrid models such as Qwen3.5):

- Three quarters of the layers (GatedDeltaNet) keep a state that cannot be rewound. A
  cache can only be reused when the new prompt starts exactly with the cached one.
- Solution: a snapshot of the cache at the end of every prompt, before generation. The
  next round starts there and only processes the model's own answer and the tool result
  again, about 2,000 tokens. This hit in all 5 rounds.
- The chat template drops the `<think>` block of earlier answers once a new user message
  arrives. Inside a tool loop the prompt stays stable; on a new user message the agent
  falls back to the snapshot taken before the last answer.

**Next levers**

1. A MoE model (e.g. Qwen3.5-35B-A3B, about 20 GB at 4 bit): only about 3B parameters
   are active per token, so it is faster and smarter than the 9B.
2. Speculative decoding with Qwen3.5's MTP heads (there are `-MTP-4bit` variants).
3. Prefill with a faster matmul path (see the table above). More research, for later.
