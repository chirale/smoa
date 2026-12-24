# Model and environment examples

SMoA separates the **I-P-M workflow — Investigation, Plan, Make —** from the local model profile assigned to each session. This document maps the [method diagram](quadrants.svg) to the illustrative profiles in [mac.example.json](mac.example.json).

The model-family labels and assignments below are the examples used by the bundled profiles and discovery fixtures, not benchmark results.

## Four areas, three phases

The horizontal axis runs from **descriptive** to **prescriptive**; the vertical axis runs from **analytical** to **synthetic**. The four areas describe kinds of work. They are not four separate agent sessions: the upper-left area is shared by the end of Investigation and the beginning of Plan.

| Area in the diagram | Work and phase | Cycle 1 example profiles | Cycle 2 example profiles |
| --- | --- | --- | --- |
| Lower-left · descriptive and analytical | **Investigation** breaks the request into testable questions, a thesis, and an antithesis. | I1 · `U_MG15` | I2 · `X_G4` |
| Upper-left · descriptive and synthetic | **Investigation → Plan**: the Investigator brings the findings together; the Planner critically reviews them before making a design decision. | I1 · `U_MG15` → P1 · `D_M5N` | I2 · `X_G4` → P2 · `U_MG15` |
| Upper-right · prescriptive and synthetic | **Plan** develops a design synthesis with constraints, intended changes, and acceptance checks. | P1 · `D_M5N` | P2 · `U_MG15` |
| Lower-right · prescriptive and analytical | **Make** breaks the plan into actions, implements them, and records the result. The supervisor runs its checks after the session ends. | M1 · `X_I2M` | M2 · `U_QCN` |

Investigation produces `investigation.md`, Plan produces `plan.md`, and Make produces `maker.md`. The supervisor also records diffs and check results. The second cycle reviews the first cycle's observable result against the original request.

## Example models and execution environments

The example reuses five profiles across six sessions. These assignments come from the `sequence` and `profiles` entries in [mac.example.json](mac.example.json); the expanded family labels come from discovery matching and the synthetic discovery fixtures. A profile ID is a configuration key, not a server model ID.

| Session | Phase | Profile | Illustrative family label | Local engine | OpenCode agent |
| --- | --- | --- | --- | --- | --- |
| I1 | Investigation | `U_MG15` | Muse Glimmer 1.5 | Unsloth Studio | `plan` |
| P1 | Plan | `D_M5N` | Mistral 5 Nano | DwarfStar | `plan` |
| M1 | Make | `X_I2M` | Inkling 2 Mini | oMLX | `build` |
| I2 | Investigation and review | `X_G4` | Gemma 4 | oMLX | `plan` |
| P2 | Plan | `U_MG15` | Muse Glimmer 1.5 | Unsloth Studio | `plan` |
| M2 | Make | `U_QCN` | Qwen3 Coder Next | Unsloth Studio | `build` |

OpenCode executes each agent session using the selected local provider and model. The Python supervisor controls the sequence and the engine's startup, loading, and shutdown. An engine is the local service running the weights; OpenCode is the agent client. See the [README](README.md#local-engine-configuration) for engine control and configuration details.

The reuse of `U_MG15` in I1 and P2 illustrates that a profile can serve more than one phase. Changing a session's entry in `sequence` selects a configured profile; the I-P-M order remains fixed.

## Choosing actual local variants

Start with `discover` to inventory installed executables, local weights, and existing OpenCode routes:

```bash
python3 smoa.py discover --repo "$HOME/Developer/my-project"
```

Use the resulting `mac.json` as the working configuration, or adapt [mac.example.json](mac.example.json) manually. Replace every `CHANGE_…` placeholder before running. The family names in the table are not enough to launch a model: select an actual weight file or directory and verify the corresponding server ID.

- `model` must be the ID exposed by the local engine. `opencode_model` must be the existing OpenCode `provider/model` route for the same weights in that service.
- Use `--select` for an explicit local weight file or directory and `--route` for an existing OpenCode route when discovery is ambiguous. The [README discovery guide](README.md#resolving-ambiguities) explains these options.
- Resolve quantization, weight format, context length, paths, ports, and required environment variables for the installed engine. Matching a family name or passing structural file checks does not prove that the weights will load or fit in memory.
- The example `D_M5N` profile uses a locally selected GGUF with DwarfStar and an 8,192-token context. This is a trial setting. Record memory pressure and swap usage before increasing it.

## What has been tested

The bundled tests use synthetic weights, configuration fixtures, and simulated services. They check discovery and orchestration behavior, not the quality of these model families or their performance in the diagram's areas.

`python3 smoa.py probe mac.json` tests engine control and loading without invoking OpenCode or generating text. A successful probe still needs to be followed by a real task to test the selected model through OpenCode. Real-engine compatibility, installed profiles, actual memory release, and token savings remain to be validated on the target machine.
