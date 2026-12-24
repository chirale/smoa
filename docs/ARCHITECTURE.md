# Local inference on Apple Silicon

SMoA runs [six OpenCode sessions](../README.md#six-opencode-sessions) in sequence by default. `--cycles N` selects 3N sessions before retries. For each session, the Python supervisor starts a local service, loads the weights selected by the [model profile](MODELS.md#example-models-and-execution-environments), and stops the service when the session ends. Each phase can use a different inference engine and weight format. Real execution currently requires macOS Apple Silicon and recognized runtime Metal evidence.

On a Mac mini M4, **MLX-LM with MLX 4-bit weights used about 20% less energy per generated token than Ollama with GGUF** across six dense models. The ranking changed for some models at long context and for other engines on a Mac Studio.

These public benchmarks compare complete configurations. SMoA currently manages [oMLX, Unsloth Studio and DwarfStar](../README.md#local-engine-configuration). The other engines provide comparison points. SMoA does not measure energy or automatically select profiles based on these results.

## What to measure

| Question | Metric | How to interpret it |
| --- | --- | --- |
| How much energy does generation cost? | Joules per output token (J/token) | Lower is better for the same amount of generated text with the same tokenizer. |
| How much power does the machine draw while generating? | Decode power (W) | Sustained power helps assess thermal load. Fan speed and noise require separate measurements. |
| How long does generation take? | Output tokens per second (tok/s) | More throughput can offset higher power by shortening the run. |

GGUF packages model weights and metadata. MLX is a computation framework. In the tables, **MLX 4-bit** means weights quantized for MLX. A GGUF Q4_K_M model and its MLX 4-bit counterpart can differ in quantization, kernels, and cache behavior. The comparisons below cannot isolate the effect of the file format alone.

## Mac mini M4 · dense models

Yuvraj Singh tested a 16 GB Mac mini with Metal acceleration. The [benchmark design][method] uses 20 requests per configuration, one at a time. Six models shared all five prompt lengths (256, 512, 1,024, 2,048 and 4,096 tokens) and three requested output lengths (256, 512 and 1,024 tokens). This gives **90 matched configurations** on one machine.

The two format columns show the energy index with Ollama set to 100. Lower values mean less energy per generated token. A dash means the report has no measurement for that combination.

| Engine | GGUF Q4_K_M | MLX 4-bit | Median J/token | Median decode W |
| --- | ---: | ---: | ---: | ---: |
| Ollama [¹][ollama] | 100.0 | — | 0.588 | 14.26 |
| llama.cpp [²][llama] | 99.1 | — | 0.583 | 14.28 |
| MLX-LM [³][mlx] | — | **80.1** | **0.470** | **11.77** |

### Energy index by model

Each row summarizes 15 matched configurations. The last column shows the reduction in energy per token relative to Ollama.

| Model | Ollama · GGUF [¹][ollama] | llama.cpp · GGUF [²][llama] | MLX-LM · MLX [³][mlx] | MLX-LM savings |
| --- | ---: | ---: | ---: | ---: |
| Gemma 3 4B | 100 | 98.3 | 76.3 | 23.7% |
| Gemma 3 12B | 100 | 103.0 | 79.4 | 20.6% |
| Granite 4.1 3B | 100 | 98.8 | 86.2 | 13.8% |
| Granite 4.1 8B | 100 | 99.9 | 86.4 | 13.6% |
| Qwen3 4B | 100 | 99.1 | 78.5 | 21.5% |
| Qwen3 8B | 100 | 99.1 | 78.5 | 21.5% |

With GGUF Q4_K_M, direct llama.cpp used less energy than Ollama in 66 of 90 comparisons. Its median advantage was 0.9%. MLX-LM used less energy and drew less power than both GGUF configurations in all 90 comparisons.

Some generations ended early. Restricting the comparison to the 58 configurations where all three outputs were within 5% of the requested length gives indices of **100.0**, **99.1** and **78.5** for Ollama, llama.cpp and MLX-LM respectively.

## Mac mini M4 · long prompts and mixture-of-experts models

The second set of reports compares llama.cpp [⁴][moe-llama] and MLX-LM [⁵][moe-mlx] on Granite 4.0 H Tiny, LFM2.5-8B-A1B and Trinity Nano. It adds a 30,720-token prompt. One Trinity Nano configuration lacks power data, leaving 53 pairs.

| Prompt length | Lower J/token with MLX-LM · MLX | Lower J/token with llama.cpp · GGUF |
| --- | ---: | ---: |
| 256 to 4,096 tokens | 44 of 44 | 0 of 44 |
| 30,720 tokens | 3 of 9 | 6 of 9 |

All six reversals occurred with LFM2.5 and Trinity Nano. For example, both engines generated 511 tokens for LFM2.5-8B-A1B with a 30,720-token prompt and a target of 512 output tokens.

| Configuration | Decode W | Output tok/s | J/token |
| --- | ---: | ---: | ---: |
| llama.cpp · GGUF Q4_K_M [⁴][moe-llama] | 13.79 | 64.06 | 0.215 |
| MLX-LM · MLX 4-bit [⁵][moe-mlx] | 13.47 | 55.27 | 0.243 |

MLX-LM drew slightly less power but needed more time, increasing energy per token by **13.3%**. Across both M4 datasets, MLX-LM drew less decode power than llama.cpp in **143 of 143** pairs and used less energy per token in **137 of 143**.

## Other Apple Silicon measurements

### Mac Studio M5 Ultra · whole machine

The [Qwen4 35B A3B benchmark][qwen] on a 96 GB Mac Studio reports whole-machine energy from the Mac's internal sensors. Its [energy chart][energy-chart] omits Ollama, so **llama.cpp with multi-token prediction (MTP) is 100** in this table only.

| Engine and decoding method | Weights | J/token [⁶][energy-chart] | Local index |
| --- | --- | ---: | ---: |
| llama.cpp + MTP | GGUF 4-bit | 0.99 | 100.0 |
| Strata + MTP | Unsloth GGUF 4-bit | 0.77 | 77.8 |
| oMLX + DFlash2 | MLX oQ4e | 0.63 | 63.6 |
| Splash + DFlash2 | GGUF UD-Q4_K_M | **0.44** | **44.4** |

With DFlash2 on both engines, Splash with GGUF used **30.2% less energy per token** than oMLX with MLX. Even within the GGUF group using MTP, Strata used **22.2% less energy per token** than llama.cpp. The exact weight variants may differ.

### Mac mini M4 Pro · GPU only

In [asiai's Qwen3-Coder-30B comparison][asiai] on a 64 GB Mac mini M4 Pro, LM Studio with MLX 4-bit drew **12.4 W** at 102.2 tok/s. Ollama with llama.cpp and GGUF Q4_K_M drew **15.4 W** at 69.8 tok/s. Each engine had one warm-up and one measured run. KV cache allocation differed between the two. These GPU-only figures have a different scope from both the M4 chip and the M5 Ultra whole-machine measurements.

## Reproducing the M4 comparisons

The [143 matched configurations](metal-m4-joule-per-token.csv) include reported output lengths, decode power, throughput, tokens per joule, derived J/token, indices and links to the original reports.

1. Match rows within each suite by model, prompt length and requested output length. Use the reported output length and percentage deviation to recover the target when a response ended early. Exclude rows without energy data.
2. Compute `J/token = 1 / (reported tok/J)`. The reports estimate decode energy from median power times median decode duration. They use the combined CPU, GPU and Neural Engine reading from `powermetrics` and exclude prompt processing.
3. For each pair, compute `100 × (candidate J/token) / (reference J/token)`. Take the median of those indices. The absolute J/token and power columns each have their own medians. Round only after aggregation.
4. For the output-length check, filter on `all_output_lengths_within_5pct = 1`.

The MLX-LM dataset cards for [dense models][mlx] and [mixture-of-experts models][moe-mlx] identify the weights as MLX 4-bit despite the historical Q4_K_M labels in the exports.

The CSV adapts Yuvraj Singh's *smolperfleaderboard* reports [¹][ollama] [²][llama] [³][mlx] [⁴][moe-llama] [⁵][moe-mlx] under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The matching, filtering, energy conversions and index calculations are specific to this analysis.

## Applying the results to SMoA

The opt-in [first-run calibration](CALIBRATION.md) measures local loading and basic functional checks. It does not reproduce these energy benchmarks or turn the measurements below into an engine ranking. Compare one, two or more cycles on identical project tasks, accounting for all selected phases and retries. The default remains two cycles.

Compare candidate profiles using the prompt lengths and output sizes of the intended phase. For example, a second Investigation may receive diffs and test results that substantially lengthen its input. Record the engine version, weight variant, context and cache settings, decoding method and measurement scope alongside the result.

For a complete [two-cycle run](../README.md#what-happens-when-no-model-is-loaded), also account for service startup, model loading, prompt processing, tool calls, retries, cooling and shutdown. The tables above cannot predict the total cost of those six sessions or the fan noise of an Unsloth Studio or DwarfStar installation.

### Measuring unattended work

Start with the final checks and total elapsed time in `status.json`. A fast first attempt can still cost more time overall if it repeatedly exhausts the context window or needs a different engine to finish.

Use the [supervisor events](../README.md#unattended-runs) to compare similar tasks on the same machine.

| Signal in `events.jsonl` | What it tells you |
| --- | --- |
| `assignment` and `retry` | The initial prompt size, any shortened inputs and why a new attempt started. |
| `heartbeat` and `agent_metrics` | Time since the last visible progress, peak reported input and effective output tokens per second. The rate includes tool time and excludes engine startup. |
| `thermal`, `thermal_wait` and `thermal_resume` | Pressure reported by macOS and time spent waiting for the next launch. These events provide no watt or temperature readings. |
| `checks` and `finished` or `blocked` | Whether the task met its configured checks within the recovery limits. |

SMoA reads [OpenCode's step events](https://github.com/anomalyco/opencode/blob/dev/packages/cli/src/run/noninteractive.ts) and [token usage fields](https://github.com/anomalyco/opencode/blob/dev/packages/core/src/session/usage.ts). It keeps the largest reported input including cache reads and writes, and totals visible output separately from reasoning. A missing usage report leaves the corresponding metric unknown. No extra inference request is needed for monitoring.

[method]: https://github.com/YuvrajSingh-mist/smolperfleaderboard/blob/master/benchmark-mac-mini-m4/non-reasoning-models/BLOG.md
[ollama]: https://huggingface.co/datasets/YuvrajSingh9886/mac-mini-m4-non-reasoning-benchmark-ollama
[llama]: https://huggingface.co/datasets/YuvrajSingh9886/mac-mini-m4-non-reasoning-benchmark-llamacpp
[mlx]: https://huggingface.co/datasets/YuvrajSingh9886/mac-mini-m4-non-reasoning-benchmark-mlxlm
[moe-llama]: https://huggingface.co/datasets/YuvrajSingh9886/mac-mini-m4-moe-benchmark-llamacpp
[moe-mlx]: https://huggingface.co/datasets/YuvrajSingh9886/mac-mini-m4-moe-benchmark-mlxlm
[qwen]: https://libre-software.net/ai/qwen4-35b-a3b-mac-studio-m5-ultra/
[energy-chart]: https://libre-software.net/wp-content/uploads/sites/2/2026/12/qwen4-mac-studio-chart-energy-3fbddfeddc.png
[asiai]: https://asiai.dev/ollama-vs-lmstudio/
