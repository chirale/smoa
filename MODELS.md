# Model and environment examples

SMoA separates the **I-P-M workflow — Investigation, Plan, Make —** from the local model profile assigned to each session. This document maps the [method diagram](quadrants.svg) to the illustrative profiles in [mac.example.json](mac.example.json).

The model assignments below come from the original SMoA design sketch and are carried into the bundled profiles and discovery fixtures. They are starting configurations, not benchmark results.

## Reading the original design

The two rows in each Investigator, Planner, and Maker box represent the first and second cycles. They form one serial sequence:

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
| Lower-left · descriptive and analytical | **Investigation** breaks the request into testable questions, a thesis, and an antithesis. | [Muse Glimmer 1.5 30B][muse-glimmer] · Unsloth Studio | [Google Gemma 4][gemma-4] · oMLX |
| Upper-left · descriptive and synthetic | **Investigation → Plan**: the Investigator brings the findings together; the Planner critically reviews them before making a design decision. | [Muse Glimmer 1.5 30B][muse-glimmer] · Unsloth Studio → [Mistral 5 Nano – NemoChonk 95B (Preview)][mistral-5-nano] · DwarfStar | [Google Gemma 4][gemma-4] · oMLX → [Muse Glimmer 1.5 30B][muse-glimmer] · Unsloth Studio |
| Upper-right · prescriptive and synthetic | **Plan** develops a design synthesis with constraints, intended changes, and acceptance checks. | [Mistral 5 Nano – NemoChonk 95B (Preview)][mistral-5-nano] · DwarfStar | [Muse Glimmer 1.5 30B][muse-glimmer] · Unsloth Studio |
| Lower-right · prescriptive and analytical | **Make** breaks the plan into actions, implements them, and records the result. The supervisor runs its checks after the session ends. | [Inkling 2 Mini][inkling-2-mini] · oMLX | [Qwen3-Coder-Next][qwen3-coder-next] · Unsloth Studio |

Investigation produces `investigation.md`, Plan produces `plan.md`, and Make produces `maker.md`. The supervisor also records diffs and check results. The second cycle reviews the first cycle's observable result against the original request.

## Example models and execution environments

The example reuses five model configurations across six sessions. The `sequence` and `profiles` entries in [mac.example.json](mac.example.json) encode these assignments. Model links lead to Unsloth's guides for the Unsloth Studio configurations and to the publishers' Hugging Face pages for the others. The Gemma 4 link covers the family; its size and variant remain a local configuration choice.

| Session | Phase | Model | Local engine | OpenCode agent |
| --- | --- | --- | --- | --- |
| I1 | Investigation | [Muse Glimmer 1.5 30B][muse-glimmer] | Unsloth Studio | `plan` |
| P1 | Plan | [Mistral 5 Nano – NemoChonk 95B (Preview)][mistral-5-nano] | DwarfStar | `plan` |
| M1 | Make | [Inkling 2 Mini][inkling-2-mini] | oMLX | `build` |
| I2 | Investigation and review | [Google Gemma 4][gemma-4] | oMLX | `plan` |
| P2 | Plan | [Muse Glimmer 1.5 30B][muse-glimmer] | Unsloth Studio | `plan` |
| M2 | Make | [Qwen3-Coder-Next][qwen3-coder-next] | Unsloth Studio | `build` |

OpenCode executes each agent session using the selected local provider and model. The Python supervisor controls the sequence and the engine's startup, loading, and shutdown. An engine is the local service running the weights; OpenCode is the agent client. See the [README](README.md#local-engine-configuration) for engine control and configuration details.

The reuse of Muse Glimmer 1.5 30B in the first Investigation and second Plan illustrates that a model configuration can serve more than one phase. Changing a session's entry in `sequence` selects a configured profile; the I-P-M order remains fixed.

## Choosing actual local variants

Start with `discover` to inventory installed executables, local weights, and existing OpenCode routes:

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project"
```

Use the resulting `mac.json` as the working configuration, or adapt [mac.example.json](mac.example.json) manually. Replace every `CHANGE_…` placeholder before running. The family names in the table are not enough to launch a model: select an actual weight file or directory and verify the corresponding server ID.

- `model` must be the ID exposed by the local engine. `opencode_model` must be the existing OpenCode `provider/model` route for the same weights in that service.
- Use `--select` for an explicit local weight file or directory and `--route` for an existing OpenCode route when discovery is ambiguous. The [README discovery guide](README.md#resolving-ambiguities) explains these options.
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
