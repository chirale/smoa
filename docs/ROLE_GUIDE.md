# Choosing models for Investigation, Plan and Make

Choose a **working local profile for a role**, rather than assigning a role to a model name permanently. A profile includes the exact weights, quantization, engine, context limit and client configuration. Two variants of one model can behave differently, and one model can be suitable for several roles.

The examples in [MODELS.md](MODELS.md), the [catalog](../models.toml) and the bundled configuration are starting points. They are not mandatory assignments or a validated ranking. Use the [calibration results](CALIBRATION.md) to identify viable candidates, inspect the proposed mapping after the benchmark, and confirm or change it before using it for project work. Keep the final assignments in the configuration's `sequence` map.

**The catalog is not a whitelist.** An unfamiliar local model may be benchmarked and chosen for any role when its configured engine can load it and satisfy SMoA's runtime checks. Missing a curated family entry means that the catalog has no identification hint; it does not mean that the model is unsuitable. The role criteria below matter more than the temporary shortlist of model names.

## What each role needs

| Role | Prefer observable behavior | A useful local test | Reasons to reconsider the assignment |
| --- | --- | --- | --- |
| Investigator, I1 | Finds relevant code and callers; distinguishes observations from assumptions; develops a plausible explanation and a competing explanation; proposes a discriminating check. | Give it a small repository with a reproducible defect and a misleading nearby implementation. Check its file references, explanation and proposed reproduction. | Invented references, repeated broad searches, premature edits, or a confident diagnosis that does not explain the failing case. |
| Planner, P1/P2 | Preserves requirements; connects findings to a minimal design; states invariants, affected files and acceptance checks; produces a plan that another session can execute. | Supply findings containing one unsupported suggestion and several real constraints. Check whether the plan rejects the suggestion, retains the constraints and covers the acceptance cases. | Large unrelated refactors, missing requirements, contradictory steps, or a plan that depends on unstated conversation history. |
| Maker, M1/M2 | Uses the available file and command tools reliably; implements the plan within scope; handles failures; preserves existing behavior and reports the checks actually run. | Use a repair with independent tests for ordinary cases and boundary cases. Inspect the diff as well as the test result. | Malformed tool calls, repeated commands without progress, edits outside scope, weakened tests, or an unfinished interaction despite apparently correct intermediate files. |
| Reviewing Investigator, I2 and later | Tests the implemented solution against the original request; finds concrete counterexamples; distinguishes old defects from regressions; can conclude that no correction is justified. | Present a plausible patch whose visible tests pass but which misses one requirement, then a second patch that is already correct. Check both defect detection and restraint. | Repeating the first solution's assumptions, accepting passing tests as sufficient proof, inventing defects, or requesting changes without a reproducer. |

For Investigation, useful context is the amount the model can inspect and use accurately within the time budget. A large advertised window does not establish that ability. A concise report with correct references is more useful than a long report with unverified claims.

For Plan, evaluate the handoff: a Maker should be able to act from the plan and the repository without asking what an earlier conversation meant. A planner must also be able to prescribe validation alone when the review finds no justified correction.

For Make, tool reliability and completion matter alongside code quality. Record whether the session finishes within its limits, whether the patch passes external checks, and whether it preserves the requested scope. Passing tests that the model wrote for itself is useful evidence, but independent acceptance checks remain necessary.

For the second Investigation, include correct patches in the evaluation panel. A reviewer that always proposes a change may detect some defects while also damaging correct results. Count false alarms and unnecessary corrections as well as found defects.

## Fresh sessions and different models

SMoA's review independence starts with the handoff. I2 receives the original request, the changed repository and the preceding Maker's observable results, without the previous plan as an initial attachment. It still sees code that embodies earlier decisions; a fresh session reduces inherited conversational assumptions but does not guarantee unbiased judgment.

Using a different model family for I2 is an additional experiment. It may provide a different error pattern, but diversity alone does not demonstrate better review. Compare how often the candidate catches missed requirements, rejects unsupported objections and preserves correct changes.

The same model may serve every role in separate sessions. This is a useful baseline when it is the only profile that runs reliably, and it makes the value of the review cycle easier to measure. Sharing a profile does not mean sharing a conversation or keeping the inference process warm: the current supervisor still manages separate phase sessions and service lifecycles.

## Fit the variant and runtime before comparing roles

First establish that the exact profile loads, identifies the expected weights, exposes usable tools and satisfies the current Metal checks. A model that cannot complete a basic local task is not ready for a preferred role merely because its publisher reports strong benchmarks.

Treat these as separate choices:

1. **Weights and quantization.** Keep different weight revisions, formats or quantizations as separate profiles, even when they share a family name. Compare actual file sizes and metadata. A nominal “4-bit” label does not make two formats or mixed-precision variants equivalent.
2. **Effective context.** Set a limit that works with the chosen weights and runtime. Reserve space for tool results and output as well as the initial prompt. Reviewing a diff and tests may need a different input budget from implementing a small plan.
3. **Runtime memory.** Account for weights, context buffers, runtime allocations and other engine components. Active parameter counts are not a memory budget. Streaming or offloading changes latency and resource use; measure it on the target machine.
4. **Client and generation settings.** Pin the engine and OpenCode versions, chat/template behavior, context settings and relevant decoding options. Test the actual OpenCode route used by SMoA. A result from another client is a candidate-selection clue, not proof of interoperability.

A lower-precision variant is worth considering if it makes the intended context and workload practical. Keep it only if its errors and completion rate remain acceptable on the chosen task panel. Likewise, a larger variant earns its extra cost through better observed outcomes, not through its size alone. Change one major setting at a time when comparing profiles.

## A cautious shortlist to try

The tendencies below are **hypotheses for local trials**. They do not establish that one family is intrinsically an Investigator, Planner or Maker. The source material was checked on 24 December 2026; pin revisions and check newer engine requirements before reproducing a configuration.

| Candidate | Reasonable first trial | Evidence and limits |
| --- | --- | --- |
| Mistral 5 Nano Preview, `NemoChonk-Nano-95B-A7B-Preview` | Planner or independent reviewing Investigator; also a candidate for other roles if local results support them. | The publisher documents adjustable reasoning effort and agentic use. That motivates testing constrained planning and counterexample review; it does not demonstrate superiority in either SMoA role. Preview status, converted weights and the local tool parser warrant separate validation. [Publisher model card](https://huggingface.co/mistralai/NemoChonk-Nano-95B-A7B-Preview). |
| Qwen4-35B-A3B | Maker candidate; an alternative reviewer when its local review results justify that assignment. | The publisher describes coding and extended agent workflows. DwarfStar's agent trials provide concrete coding examples, including failures and sensitivity to client settings. Use external acceptance tests and completion limits when evaluating it. [Publisher model card](https://huggingface.co/Qwen/Qwen4-35B-A3B), [DwarfStar agent QA](https://github.com/antirez/ds4/blob/main/docs/QWEN4_AGENT_QA.md). |
| Gemma 4 26B A4B, instruction-tuned variant | Alternative Investigator/reviewer, or Maker candidate if the configured tools and repair cases work well. | Google's card lists function calling, reasoning and coding support. These justify a trial, not a local role ranking. Verify the precise variant and template through the intended engine. Unsloth documents multiple local formats and configurations. [Google model card](https://huggingface.co/google/gemma-4-26B-A4B-it), [Unsloth local guide](https://unsloth.ai/docs/models/gemma-4). |
| Muse Glimmer 1.5 30B | Preserve its existing Investigation/Plan assignments as a baseline if the installed profile works. | These assignments come from SMoA's original design examples. No comparative SMoA evidence here establishes a role advantage. Retain or replace the profile according to the same local tests used for the alternatives. |
| Inkling 2 Mini | Preserve its existing Maker assignment as a baseline if it completes the repair tests reliably. | Its place in the example is illustrative. Neither its name nor that assignment establishes a speed, memory or coding advantage over another installed candidate. |

For Qwen4 in particular, inspect the complete artifact rather than estimating memory from “35B” or “A3B.” DwarfStar documents additional n-gram storage and different disk-versus-RAM behavior, alongside context and runtime allocations. Its QA report also shows that successful code changes and unfinished sessions can coexist, and that agent fixes can change outcomes. Those observations support testing a specific deployment; they do not justify a universal Q4-versus-BF16 quality ranking. [DwarfStar deployment details](https://github.com/antirez/ds4/blob/main/docs/QWEN4_35B.md), [DwarfStar agent QA](https://github.com/antirez/ds4/blob/main/docs/QWEN4_AGENT_QA.md).

## Read benchmark results as evidence

Use the benchmark to narrow the candidates. The basic JSON and code-repair checks establish only behavior on those fixed cases. Role probes, when included in the report, add evidence about their particular fixtures and scoring rules. A structured report or a passing small probe does not establish general architectural judgment, defect detection or coding quality.

For each candidate, review these dimensions separately:

| Dimension | What to record | How it affects a role decision |
| --- | --- | --- |
| Correctness and restraint | External acceptance results, missed requirements, false review alarms and unrelated edits. | Prefer reliable task outcomes before optimizing speed. A fast incorrect answer is not a successful attempt. |
| Tool and protocol behavior | Invalid calls, parser errors, retries and sessions with no useful progress. | Repeated integration failures can disqualify an otherwise capable model from this client/runtime pairing. |
| Completion time | Loading time, phase duration, check time, retries and cooling. | Compare total time to an accepted result. Report slow or failed attempts as well as successful ones. |
| Context handling | Effective input size, truncated material, context failures and relevant facts omitted from the result. | Increase the budget only when it remains practical and improves outcomes on representative inputs. |
| Resource behavior | Observed memory pressure, swap and thermal behavior, with the measurement method stated. | Keep configurations sustainable for the intended run length. Do not infer energy consumption from token speed alone. |

Keep phase/client rates distinct from decoder throughput. The client's elapsed time includes tool work; startup and cooling add further cost. Compare repeated tasks on the same machine and retain counts such as “4 of 5 completed correctly,” rather than presenting one successful attempt as a precise reliability estimate. Shared calibration results remain references from another execution, not measurements performed locally.

## Confirm the mapping after the benchmark

Review every proposed role assignment before accepting it. Check the exact profile alias, weights, quantization, runtime and context settings, then inspect the observations behind the suggestion. A recommendation based on a single role probe should remain provisional. Missing or failed observations should be visible rather than converted into a positive ranking.

Read `role-results.md` for the detailed measurements and provisional recommendations. Confirmation records the mapping in `role-selection.json` and saves a runnable `selected-config.json`. To revisit the choices later without repeating inference, use the saved report:

```bash
python3 smoa.py roles mac.json --report /path/to/benchmark/calibration.json
```

The saved measurements still belong to the versions and settings that produced them. Rebenchmark changed profiles instead of treating an old recommendation as a measurement of new weights or a new runtime.

Three reasonable starting arrangements are:

- **One reliable profile for all roles.** Establish a baseline with fresh sessions and independent checks before adding more models.
- **Separate planning/review and implementation candidates.** For example, trial Mistral for planning and Qwen4 for implementation, with Gemma or another verified candidate for I2. Swap these assignments if the measured evidence favors another arrangement.
- **Reuse the current profiles selectively.** Keep working Muse Glimmer or Inkling assignments and replace only the role whose observed errors or latency need improvement.

Confirm or edit `sequence` for I1/P1/M1 and I2/P2/M2. Assign fallbacks deliberately, using profiles that have passed the relevant local checks. Additional cycles inherit the second cycle's assignments unless explicitly overridden. Changing a quantization or engine should create a distinct profile so that a result is not silently attributed to another variant.

Finally, run representative repository tasks with the chosen mapping. Check the complete diff, independent acceptance results and total duration. Compare one and two cycles on the same task set when assessing the review's value. Keep the second cycle because of the additional errors it catches and the correct work it preserves, rather than assuming that a more diverse or more expensive lineup must be better.
