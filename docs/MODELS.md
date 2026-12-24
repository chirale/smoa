# Model and environment examples

SMoA separates the **I-P-M workflow — Investigation, Plan, Make —** from the local model profile assigned to each session. This document maps the [method diagram](quadrants.svg) to the illustrative profiles in [mac.example.json](../mac.example.json).

The model assignments below come from the original SMoA design sketch and are carried into the bundled profiles and discovery fixtures. They are starting configurations, not benchmark results.

## Reading the original design

The diagram below places the I-P-M model assignments on the same axes and curve as the [method diagram](quadrants.svg): Investigation starts in the lower-left area, Plan develops the synthesis in the upper-right, and Make implements it in the lower-right. The upper-left area is the findings handoff between Investigation and Plan. The two rows in each model card represent the first and second cycles.

![I-P-M model assignments aligned with the Cartesian method diagram, with a dashed review loop after the first cycle](ipm.svg)

Both diagrams use a `1360 × 814` canvas, with the axes crossing at `(680, 419)` in SVG coordinates, and identical curve and handoff points. For a direct overlay, place [ipm-overlay.svg](ipm-overlay.svg) over [quadrants.svg](quadrants.svg) at the same size and origin. The overlay has a transparent background and model cards that replace the explanatory role labels.

Follow the Cycle 1 row through Investigation, Plan, and Make, then follow the Cycle 2 row. This gives one serial sequence:

```text
I1 → P1 → M1 → I2 → P2 → M2
```

Only one managed model is active at a time. Python remains in control while models are unavailable: it stops the previous service, checks its termination, starts the next service, loads the selected weights, and launches a fresh agent session.

The return arrow from Maker to Investigator is the review step. The first cycle investigates the problem, designs a solution, and implements it. The second tries to falsify that solution against the original request, then plans and applies any justified corrections. Both cycles run in full even if the first cycle's tests pass. I2 starts from the original request, the changed repository, diffs, and test results, without receiving P1's design discussion as an initial attachment.

The intended model-selection criteria follow the work of each role:

| Role | Desired strengths |
| --- | --- |
| Investigator | Explore a broad context, develop a thesis and antithesis, and check both against evidence. The sketch calls out a sliding context window as a desired capability. |
| Planner | Architectural reasoning: critically review the findings and turn them into a coherent design with constraints and acceptance checks. |
| Maker | Implement the plan accurately, preserve its constraints, and report changes and checks. |

These are selection goals. SMoA does not rank models by those capabilities or implement a sliding context window itself; context handling belongs to the chosen agent client and model.

## Four areas, three phases

The horizontal axis runs from **descriptive** to **prescriptive**; the vertical axis runs from **analytical** to **synthetic**. The four areas describe kinds of work. They are not four separate agent sessions: the upper-left area is shared by the end of Investigation and the beginning of Plan.

| Area in the diagram | Work and phase | Cycle 1 models and environments | Cycle 2 models and environments |
| --- | --- | --- | --- |
| Lower-left · descriptive and analytical | **Investigation** breaks the request into testable questions, a thesis, and an antithesis. | [Muse Glimmer 1.5 30B][muse-glimmer] · [Unsloth Studio][unsloth-studio] | [Google Gemma 4][gemma-4] · [oMLX][omlx] |
| Upper-left · descriptive and synthetic | **Investigation → Plan**: the Investigator brings the findings together; the Planner critically reviews them before making a design decision. | [Muse Glimmer 1.5 30B][muse-glimmer] · [Unsloth Studio][unsloth-studio] → [Mistral 5 Nano – NemoChonk 95B (Preview)][mistral-5-nano] · [DwarfStar][dwarfstar] | [Google Gemma 4][gemma-4] · [oMLX][omlx] → [Muse Glimmer 1.5 30B][muse-glimmer] · [Unsloth Studio][unsloth-studio] |
| Upper-right · prescriptive and synthetic | **Plan** develops a design synthesis with constraints, intended changes, and acceptance checks. | [Mistral 5 Nano – NemoChonk 95B (Preview)][mistral-5-nano] · [DwarfStar][dwarfstar] | [Muse Glimmer 1.5 30B][muse-glimmer] · [Unsloth Studio][unsloth-studio] |
| Lower-right · prescriptive and analytical | **Make** breaks the plan into actions, implements them, and records the result. The supervisor runs its checks after the session ends. | [Inkling 2 Mini][inkling-2-mini] · [oMLX][omlx] | [Qwen3-Coder-Next][qwen3-coder-next] · [Unsloth Studio][unsloth-studio] |

Investigation produces `investigation.md`, Plan produces `plan.md`, and Make produces `maker.md`. The supervisor also records diffs and check results. The second cycle reviews the first cycle's observable result against the original request.

## Example models and execution environments

The example reuses five model configurations across six sessions. The `sequence` and `profiles` entries in [mac.example.json](../mac.example.json) encode these assignments. Model links lead to Unsloth's guides for the Unsloth Studio configurations and to the publishers' Hugging Face pages for the others. The Gemma 4 link covers the family. Choose its size and variant locally.

| Session | Phase | Model | Local engine | OpenCode agent |
| --- | --- | --- | --- | --- |
| I1 | Investigation | [Muse Glimmer 1.5 30B][muse-glimmer] | [Unsloth Studio][unsloth-studio] | `plan` |
| P1 | Plan | [Mistral 5 Nano – NemoChonk 95B (Preview)][mistral-5-nano] | [DwarfStar][dwarfstar] | `plan` |
| M1 | Make | [Inkling 2 Mini][inkling-2-mini] | [oMLX][omlx] | `build` |
| I2 | Investigation and review | [Google Gemma 4][gemma-4] | [oMLX][omlx] | `plan` |
| P2 | Plan | [Muse Glimmer 1.5 30B][muse-glimmer] | [Unsloth Studio][unsloth-studio] | `plan` |
| M2 | Make | [Qwen3-Coder-Next][qwen3-coder-next] | [Unsloth Studio][unsloth-studio] | `build` |

OpenCode executes each agent session using the selected local provider and model. The Python supervisor controls the sequence and the engine's startup, loading, and shutdown. The local inference engine runs the weights. OpenCode is the agent client. See the [README](../README.md#local-engine-configuration) for engine control and configuration details.

The table lists the primary profiles in `sequence`. The [recovery policy](../README.md#recovery-policy) can change the profile on the final retry while preserving the I-P-M order. The example uses Muse Glimmer 1.5 30B as a backup for the first Plan and Inkling 2 Mini as a backup for the second Make. Each has already been assigned the same role in the other cycle. These choices illustrate configuration reuse. Check the models against your own workloads before relying on them.

### Choosing an execution environment

For Apple Silicon, [ARCHITECTURE.md](ARCHITECTURE.md) compares energy per generated token and sustained power across inference engines, weight formats, and prompt lengths. The platform table below covers other hardware as well.

| Project | What it provides | When it is useful and what to consider |
| --- | --- | --- |
| [oMLX][omlx] | MLX-based inference optimized for the Mac GPU, continuous batching, and a persistent KV cache spanning RAM and SSD. Includes model management and an API server. | Useful for fast local inference with MLX models and repeated prompts that benefit from cached context. Throughput and latency depend on the model, quantization, context, and workload; MLX alone does not establish a universal speed advantage. |
| [Unsloth Studio][unsloth-studio] | A local web UI for finding, downloading, running, training, and exporting models. Supports GGUF inference and MLX models on Apple Silicon, with API access for agent clients. | Useful when you want model management and inference in one interface, with optional fine-tuning workflows. SMoA uses the inference service; training is separate from its I-P-M cycles. See the [Studio documentation][unsloth-studio-docs] for setup and backend choices. |
| [DwarfStar][dwarfstar] | A native inference engine for selected model architectures and GGUF variants, with [SSD streaming][dwarfstar-streaming] for supported models and backends. | Particularly useful when a supported model is larger than available GPU or unified memory: it caches routed experts and loads missing experts from SSD. This trades speed for capacity; the remaining weights, context cache, and buffers still need memory. Check the [supported models and formats][dwarfstar-models]. |

On Apple Silicon, CPU and GPU share unified memory, so a separate VRAM figure is not the relevant limit. Choose the model variant and context length together, and measure performance with the intended workload. SMoA deliberately runs one managed model at a time even when an engine offers concurrent or multi-model serving.

### Platform support

MLX is the computation framework; oMLX is an inference server built around it. Their platform requirements differ: MLX also has Linux packages, while oMLX's main local server runs on a Mac.

| Project | macOS on Apple Silicon | Linux | Windows |
| --- | --- | --- | --- |
| [oMLX][omlx] | Main local server, using MLX and Metal. | Optional NVIDIA prefill helper for a Mac host; standalone server installation is not documented. | Native server installation is not documented. |
| [MLX framework][mlx-platforms] | Supported, with Metal acceleration. | Supported through CUDA and CPU-only packages. | Native installation is not documented. |
| [Unsloth Studio][unsloth-studio] | Supported. | Supported. | Native PowerShell installation and WSL instructions are available. |
| [DwarfStar][dwarfstar] | Supported, with the Metal backend. | NVIDIA CUDA; ROCm on documented AMD Strix Halo systems. | Native build instructions are not documented. |

These are upstream platform capabilities, not a guarantee of identical model or feature support. SMoA's supervisor currently targets macOS and Linux; native Windows execution is not supported. Check the selected engine's requirements for the actual model, backend, and hardware.

## Choosing actual local variants

From the repository root, run `discover` to inventory installed executables, local weights, and existing OpenCode routes.

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project"
```

Use the resulting `mac.json` as the working configuration, or adapt [mac.example.json](../mac.example.json) manually. Replace every `CHANGE_…` placeholder before running. Select an actual weight file or directory for each model family and verify the corresponding server ID.

- `model` must be the ID exposed by the local engine. `opencode_model` must be the existing OpenCode `provider/model` route for the same weights in that service.
- Use `--select` for an explicit local weight file or directory and `--route` for an existing OpenCode route when discovery is ambiguous. The [README discovery guide](../README.md#resolving-ambiguities) explains these options.
- Resolve quantization, weight format, context length, paths, ports, and required environment variables for the installed engine. Matching a family name or passing structural file checks does not prove that the weights will load or fit in memory.
- The example Mistral 5 Nano configuration uses a locally selected GGUF with DwarfStar and an 8,192-token context. This is a trial setting. Record memory pressure and swap usage before increasing it.

## What has been tested

The bundled tests use synthetic weights, configuration fixtures, and simulated services. They check discovery and orchestration behavior, not the quality of these model families or their performance in the diagram's areas.

`python3 smoa.py probe mac.json` tests engine control and loading without invoking OpenCode or generating text. A successful probe still needs to be followed by a real task to test the selected model through OpenCode. Real-engine compatibility, installed profiles, actual memory release, and token savings remain to be validated on the target machine.

[muse-glimmer]: https://unsloth.ai/docs/models/muse-glimmer
[mistral-5-nano]: https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview
[inkling-2-mini]: https://huggingface.co/thinkingmachines/Inkling-2-Mini
[gemma-4]: https://huggingface.co/collections/google/gemma-4
[qwen3-coder-next]: https://unsloth.ai/docs/models/qwen3-coder-next
[omlx]: https://github.com/jundot/omlx
[mlx-platforms]: https://ml-explore.github.io/mlx/build/html/install.html
[unsloth-studio]: https://github.com/unslothai/unsloth#unsloth-studio-web-ui
[unsloth-studio-docs]: https://unsloth.ai/docs/new/studio
[dwarfstar]: https://github.com/antirez/ds4
[dwarfstar-streaming]: https://github.com/antirez/ds4/blob/main/docs/SSD_STREAMING.md
[dwarfstar-models]: https://github.com/antirez/ds4/blob/main/docs/MODELS.md
