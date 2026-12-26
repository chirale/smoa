# Where SMoA fits: three axes, six poles

**SMoA is a deterministic orchestration harness for serial local coding agents.** Its outer program prescribes a repository-change procedure; OpenCode supplies the adaptive agent loop inside each phase. Its proposition combines selective review evidence, external checks, local inference lifecycle management and user-selected model roles.

This analysis compares **operating modes**, not brand names or model intelligence. Research date: **24 December 2026**. SMoA reference: commit `666cb64`. External features come from primary documentation and implementation source. No competing product was benchmarked for this report. Positions are editorial classifications, not measured scores.

![Three-dimensional map of named operating modes along scope, control and knowledge continuity. SMoA's outer supervisor shares a position with an OpenHands refinement recipe.](landscape.svg)

[Interactive map](landscape.html) · [PNG figure](landscape.png) · [Coordinates, explanations and sources](landscape-data.json)

The HTML contains its plotting library and data: download it and open it locally to rotate the map, select a mode or inspect a two-dimensional projection. Source links require internet access; the SMoA references point to the recorded GitHub commit and work without a local repository checkout. GitHub's file viewer does not execute it. The table below remains usable without JavaScript.

## Identify the layers first

“Agent” and “harness” are not opposite ends of a useful axis. An agent needs software that builds context, calls a model, interprets tool requests and handles execution. The Codex engineering account describes that relationship directly. A harness can also impose an outer procedure around an existing agent. Terminology varies; these are this report's working definitions. [Codex agent loop](https://openai.com/index/unrolling-the-codex-agent-loop/).

| Layer | Responsibility | Examples relevant here |
| --- | --- | --- |
| Model artifact | Weights, architecture, tokenizer and quantization | A local model variant from the inventory |
| Inference engine/service | Load supported weights and compute outputs | oMLX serving; DwarfStar `ds4-server`; Studio inference |
| Agent loop/client | Execute permitted model-requested tools and return observations | OpenCode Build; Hermes; DwarfStar native agent; Studio tool chat |
| Orchestration harness/workflow | Set task boundaries, handoffs, context policy, checks and stopping rules | SMoA; a caller-written OpenHands refinement loop |
| Framework/runtime | Supply reusable building blocks, execution and state facilities | LangGraph; LangChain; OpenHands SDK |
| Workbench | Organize model discovery, training, datasets, inference and export | Unsloth Studio |
| Evaluation harness | Apply a defined test protocol and score a candidate | lm-evaluation-harness; SWE-bench evaluation |

These are responsibilities, not exclusive product categories. LangChain's stack places a harness such as Deep Agents above reusable framework/runtime facilities. An application can include several layers and can be nested inside another. [Runtime/framework/harness distinctions](https://docs.langchain.com/oss/python/concepts/products).

```mermaid
flowchart TD
    U[User: task, checks and chosen model roles] --> S[SMoA: fixed outer IPM procedure]
    S --> O[OpenCode: adaptive tool loop in each phase]
    O --> E[Local inference engine]
    E --> W[Selected weights and quantization]
    O --> R[Working Git clone]
    S --> C[External configured checks]
    R --> C
    C --> S
```

Calling SMoA an *agentic workflow* is also reasonable: its components take model-directed actions inside a prescribed outer sequence. “Multi-agent” describes distinct role sessions here; it does not imply concurrency or different models for every role. “Mixture” in the name describes orchestration, not a neural mixture-of-experts architecture.

## Three axes, six poles

The poles answer three questions: **what work is this mode designed for, who chooses its next step, and what knowledge carries into another job?**

| Axis | Negative pole | Positive pole | Question |
| --- | --- | --- | --- |
| **X — Scope** | General assistance | Specialized procedure | How narrowly does this mode define the work and deliverable? |
| **Y — Control** | Prescribed sequence | Model-directed sequence | At the named controller level, who chooses the next task step? |
| **Z — Knowledge continuity** | Task-local context | Cross-task knowledge | What information is deliberately available to later work? |

The distinction between predefined workflows and model-selected action sequences supports Y. Prompt chaining, routing and evaluator/optimizer loops are established patterns. The 2024 source is useful for those concepts; its own notice warns that its tooling examples have aged. [Anthropic's workflow and agent patterns](https://www.anthropic.com/research/building-effective-agents).

Why reject other axes? **Agent ↔ harness** confuses composable responsibilities. **Inference service ↔ completed-task delivery** puts almost every agent on one side and encourages invented server coordinates. **Local ↔ cloud** is deployment metadata that misses the main workflow differences. **Fast ↔ reliable** or **autonomous ↔ safe** implies empirical trade-offs this review did not measure.

These axes describe different properties, but are neither statistically proven independent nor exhaustive. A specialist agent can choose its own sequence; a general assistant can execute a fixed recipe; either can have durable memory. The cube cannot also encode containment, verification strength, resource use and interface design.

### Coordinate rubric

Coordinates are ordinal bins from **−2 to +2**. Zero is a named category, not “unknown”; unknown/inapplicable entries stay outside the cube. Equal spacing is a drawing convention. Do not compute distances, averages, volumes or a winning corner from these numbers.

| Bin | X: scope | Y: control | Z: knowledge continuity |
| --- | --- | --- | --- |
| −2 | General assistant/tool chat | Caller-coded stage graph | Task-bounded context and explicit handoffs |
| −1 | General workspace with narrower context | Prescribed role handoff | Session continuity/history restoration |
| 0 | Broad coding agent | Explicitly mixed sequencing | Reusable instruction files in this configuration |
| +1 | Named coding subworkflow | Adaptive actions inside a narrow routine | Selective cross-task notes with limited scope |
| +2 | Dedicated change/refinement procedure | Model-directed tool/delegation loop | Enabled agent-maintained facts or procedures |

Z distinguishes mechanisms, not a universal ladder of memory sophistication. Static instructions can matter more than a large learned store. A transcript becomes cross-task knowledge when a policy retrieves or supplies it to another task. A KV cache reuses computation. Fine-tuning changes weights. Neither is automatically the external semantic memory represented here.

### Reading the positions

| Mode shown | X | Y | Z | Why this point is useful |
| --- | ---: | ---: | ---: | --- |
| **SMoA outer IPM supervisor** | +2 | −2 | −2 | Fixed change procedure and phase evidence; no supervisor-curated knowledge base across jobs |
| OpenHands refinement recipe, learned memory off | +2 | −2 | −2 | Caller loop with fresh refactor/critic conversations in a task workspace |
| Aider architect/editor, ordinary session history | +1 | −1 | −1 | Prescribed planning/editing handoff inside an interactive coding session |
| OpenCode Build with project `AGENTS.md` | 0 | +2 | 0 | Broad coding loop with reusable project instructions |
| DwarfStar native `ds4-agent`, session resumption | 0 | +2 | −1 | Coding loop with transcript and session continuity |
| Hermes with built-in memory and skills enabled | −2 | +2 | +2 | General assistant with reusable facts and procedures |
| Studio tool chat with `AGENTS.md`, learned facts disabled | −2 | +2 | 0 | General tool chat with reusable instructions |
| Studio tool chat with optional learned facts enabled | −2 | +2 | +2 | Separate configuration using a cross-chat fact store |
| OpenHands SDK coding agent with persistent memory enabled | 0 | +2 | +2 | Adaptive coding agent with opt-in user/project memory |

**Two modes deliberately occupy SMoA's coordinates.** The OpenHands recipe demonstrates that this architectural region is already populated. Hermes and the optional Studio memory mode also coincide. Label offsets do not move the underlying data. These coincidences expose what the axes omit; they do not mean the products are equivalent.

SMoA is plotted at the **outer supervisor** level, as is the OpenHands recipe. The OpenCode point also describes an adaptive component SMoA can contain. SMoA's Z=−2 does not mean an empty repository or that OpenCode cannot read `AGENTS.md`: repository content, global instructions and configured tools can supply persistent information. It means SMoA itself does not curate knowledge across tasks. A “fresh” review is a new initial session with a selective handoff, not statistical independence or removal of every prior influence. See [phase instructions](../method.py), [execution and checks](../smoa.py).

## The closest comparisons

### OpenCode: a component and a baseline

OpenCode already provides Build/Plan roles, subagents, configurable models and distinct child-session contexts. Compaction continues a conversation; project/global instruction files provide another form of context. Those facilities can implement many workflows, but do not by themselves require SMoA's complete IPM schedule. [Agents](https://opencode.ai/docs/agents/), [compaction](https://opencode.ai/docs/compaction/), [instructions](https://opencode.ai/docs/instructions/).

The fair baseline is **the same OpenCode client, model and tools without SMoA's outer protocol**. Counting OpenCode features as independent advantages of SMoA would double-count the component. SMoA adds phase scheduling, bounded handoffs, externally run checks, process supervision and service lifecycle policy; whether these additions justify their overhead requires task-level experiments.

### Aider: role separation and executable feedback

Aider's architect/editor mode separates proposing a solution from expressing the edits; the models may be identical. The editor implements the architect's proposal, so the handoff is not an independent second review. Aider also supports automatic linting and configured test-and-repair behavior. [Architect/editor modes](https://aider.chat/docs/usage/modes.html), [lint and test integration](https://aider.chat/docs/usage/lint-test.html).

This is a precedent for role specialization and execution feedback. SMoA's comparison point is its additional fresh investigation, evidence selection and outer acceptance policy. Ordinary session history is represented here; restoring earlier chat is explicit, and supplying reusable convention files would change the stated memory configuration. [History settings](https://aider.chat/docs/config/options.html#--restore-chat-history), [conventions](https://aider.chat/docs/usage/conventions.html).

### OpenHands: the strongest procedural near-neighbor

The documented iterative-refinement example creates fresh refactoring and critique conversations in a caller-controlled loop. A critique score and iteration limit determine continuation. This directly overlaps the idea of separate production and evaluation sessions. SMoA instead fixes the requested number of IPM cycles and uses configured external checks for final completion. Neither a critic score nor an incomplete passing test suite establishes full correctness. [OpenHands refinement example](https://docs.openhands.dev/sdk/guides/iterative-refinement), [SMoA cycle policy](../README.md#choosing-the-number-of-cycles).

OpenHands is not limited to that recipe. Its SDK also supports ordinary adaptive agents and optional persistent user/project memory, disabled by default. Local and Docker workspaces have different execution boundaries. These variants justify separate points and a separate containment column. [Agent architecture](https://docs.openhands.dev/sdk/arch/agent), [persistent memory](https://docs.openhands.dev/sdk/guides/persistent-memory), [workspaces](https://docs.openhands.dev/sdk/arch/workspace).

### Hermes: continuity across jobs is central

Hermes is a general assistant whose core loop coordinates models, tools, context and sessions across several interfaces. Its built-in memory holds selected facts/preferences; skills hold reusable procedures. Searchable session storage is a further mechanism. These are distinct from training model weights. [Architecture](https://hermesagent.com/docs/developer-guide/architecture), [agent loop](https://hermesagent.com/docs/developer-guide/agent-loop), [memory](https://hermesagent.com/docs/user-guide/features/memory), [skills](https://hermesagent.com/docs/user-guide/features/skills).

Background memory review can preserve the parent's context prefix and update future guidance. That addresses continuity across work, while SMoA's later investigation reassesses a particular patch from selected evidence. These purposes can coexist; neither proves an unbiased review. Hermes also has an optional managed local llama.cpp runtime, so describing it as only a remote API client would be inaccurate. Auxiliary routing still needs inspection before claiming every feature is local. [Memory review](https://hermesagent.com/docs/user-guide/features/memory), [local models](https://hermesagent.com/docs/user-guide/local-models), [routing configuration](https://hermesagent.com/docs/user-guide/configuration).

Hermes' local terminal is not an OS sandbox; alternative backends change that boundary. Its dedicated checkpoint guide makes rollback opt-in. A separate self-evolution research toolkit includes evaluation/regression mechanisms, but does not make an independent patch-verification pass mandatory in ordinary assistant turns. [Security](https://hermesagent.com/docs/user-guide/security), [checkpoints](https://hermesagent.com/docs/user-guide/checkpoints-and-rollback), [self-evolution toolkit](https://github.com/NousResearch/hermes-agent-self-evolution).

### Unsloth Studio: one name, several comparison units

Studio is a workbench for models, data, training, inference and export. Its built-in chat executes tools, including Bash/Python and connected MCP tools. It has an agentic mode as well as model-service modes. Launching an external client through `unsloth start` leaves that client's loop and memory policy relevant; it does not make every supported client part of one Studio workflow. [Studio overview](https://unsloth.ai/docs/new/studio), [tool chat](https://unsloth.ai/docs/new/studio/chat), [MCP](https://unsloth.ai/docs/basics/mcp), [external client integration](https://unsloth.ai/docs/integrations/unsloth-start).

Current source distinguishes reusable `AGENTS.md` instructions from an optional learned fact store carrying personal/project knowledge between chats. Learned facts default to disabled. The fact tool accepts durable user-stated or user-confirmed information; it excludes model guesses and temporary requests. This is not equivalent to learning procedures from experience. The enabled-memory point describes the reviewed implementation, not every installed release. [Instruction implementation](https://github.com/unslothai/unsloth/blob/main/studio/backend/core/agents_md.py), [fact-store implementation](https://github.com/unslothai/unsloth/blob/main/studio/backend/core/chat_memory.py).

Disabling that store does not prevent an agent from editing instruction files with file tools. Z=0 represents instruction reuse without an active agent-maintained memory procedure, not a capability limit. Training/export and plain inference remain outside this task-controller cube. [Maintainer explanation](https://github.com/unslothai/unsloth/issues/10775), [API modes](https://unsloth.ai/docs/basics/api).

### oMLX and DwarfStar: separate server and client

oMLX combines inference serving and model management with chat/MCP and client integrations. Its RAM/SSD KV cache is computational persistence; the reviewed README does not establish a general cross-task semantic-memory policy. Its service receives no invented agent coordinate, and its chat mode remains unplaced where that policy is unestablished. [oMLX v0.8.9 README](https://github.com/jundot/omlx/blob/v0.8.9/README.md).

DwarfStar distinguishes an interactive engine, HTTP server and native coding agent. The latter preserves session history and supports transcript search/resumption, warranting a separate agent point. A client connected to `ds4-server` supplies its own action policy. Compatibility still depends on supported architecture, GGUF layout, quantization and backend; an API dialect is insufficient evidence. [DwarfStar README](https://github.com/antirez/ds4/blob/main/README.md), [clients](https://github.com/antirez/ds4/blob/main/docs/CLIENTS.md), [model support](https://github.com/antirez/ds4/blob/main/docs/MODELS.md).

### Frameworks and evaluation harnesses

LangGraph can express fixed workflows or adaptive agents and provides thread persistence and cross-thread storage. A specific application built on it can occupy many positions. Deep Agents supplies a more opinionated harness, but the selected application and memory/backend configuration still matter. Neither receives a single brand-level coordinate. [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview), [workflow/agent patterns](https://docs.langchain.com/oss/python/langgraph/workflows-agents), [persistence](https://docs.langchain.com/oss/python/langgraph/persistence), [Deep Agents' layer](https://docs.langchain.com/oss/python/concepts/products).

The word *harness* also occurs in evaluation tooling. lm-evaluation-harness evaluates models on defined tasks; SWE-bench's evaluation machinery tests candidate repository patches. They measure systems, but are not the task-creating agent being positioned here. [lm-evaluation-harness](https://github.com/EleutherAI/lm-evaluation-harness), [SWE-bench evaluation](https://www.swebench.com/SWE-bench/guides/evaluation/).

## What the cube leaves out

| Mode | Acceptance evidence | Execution boundary | Local-model/resource responsibility |
| --- | --- | --- | --- |
| **SMoA outer procedure** | Supervisor runs configured checks; later phases receive evidence; user reviews the result | Separate Git clone and process guards; host execution remains | Serial managed services, Metal evidence, thermal/process supervision, calibration and confirmed role mapping |
| OpenCode Build | Agent/user choose checks; an enclosing workflow can require them | Permissions do not create an OS sandbox | Provider/client configuration; any outer lifecycle policy must be named |
| Aider architect/editor | Lint plus configured automatic tests/repair | Repository edits and configured host commands | Main/editor model configuration; provider-dependent serving |
| OpenHands refinement recipe | Documented sample uses a model critique score; caller can add executable gates | Depends on Local/Docker workspace selection | SDK/provider and caller configuration |
| Hermes assistant | Tools, user instructions and configured procedures; no universal fixed IPM pass | Local/container/remote backend choices | Provider routing plus optional managed local runtime |
| Studio tool chat | Tools and configured instructions; no fixed SMoA procedure established here | Tool permissions depend on mode; no universal boundary inferred | Integrated model workbench and local-serving facilities |

The table refers to the primary sources above. OpenCode explicitly distinguishes permissions from OS isolation. SMoA's guards and clone likewise do not roll back external side effects. These are limits of the selected execution modes, not a security ranking. [OpenCode permissions](https://opencode.ai/docs/permissions/), [SMoA output and limits](../README.md#reading-a-runs-output).

SMoA's distinctive proposition is the **combination** of a fixed serial protocol, selective fresh review, external checks, local service lifecycle management and measured-but-user-confirmed roles. None of the individual patterns justifies a novelty claim. Fresh sessions with durable artifacts are also an established harness technique; what matters is which artifacts are retained and why. [Long-running agent harnesses](https://www.anthropic.com/research/effective-harnesses-for-long-running-agents).

The combination creates costs. A normal run schedules `3 × cycles` phase sessions: six by default, before retries. Startup, weight loading, context processing and recovery can dominate a short change. A fixed outer graph makes the protocol inspectable; it does not make model outputs, timing or task outcomes deterministic. Model diversity can change error correlation, but assigning different names does not demonstrate independent reasoning.

The [calibration protocol](CALIBRATION.md) is a small local screening exercise, including role probes and a coding fixture. Suggestions are provisional. A catalog description explains intended strengths; the actual artifact, quantization, engine, available memory and measured behavior determine suitability here. A machine match in a shared report is a reusable reference, not a fresh local measurement or proof that the software stack is unchanged.

## What would establish that the approach helps?

The map cannot answer this. Separate **architectural classification**, **operational feasibility on Metal**, and **quality/cost on real repository tasks**. The first is this report; the other two require execution.

1. **Fix comparison conditions.** Use the same tasks, initial commits, machine, model artifacts/quantizations, context limits, tool permissions and acceptance commands. Record engine/client versions, sampling, initial memory/instructions, cache state and configuration. Give every run a fresh working copy.
2. **Compare the procedure.** Include plain OpenCode, SMoA with one cycle, and SMoA with two. Evaluate both equal-resource budgets and the actual defaults: equal budgets test allocation, while defaults expose the real extra cost.
3. **Isolate fresh review.** Compare selected-evidence review with review inheriting the earlier plan, holding the rest constant. Compare the same reviewer model against a different one. Keep this as an experimental fork until results justify a product change.
4. **Test role selection separately.** Compare calibration-suggested assignments with a fixed/user baseline on tasks excluded from calibration. Otherwise the benchmark may only recognize its own fixture. Record quantizations rather than treating a family name as the treatment.
5. **Use independent outcomes.** Evaluate fixes and regressions with checks the agent cannot rewrite or inspect in advance where feasible. Record incomplete requirements and unwanted changes with blinded review. A passing visible suite is evidence, not the entire outcome.
6. **Measure complete cost.** Record wall-clock time, startup/load time, calls/tokens, retries, peak memory, swap and thermal behavior. Measure energy with a documented boundary and instrument; do not compare GPU-only power to whole-machine consumption. Randomize run order and repeat cases/seeds enough to report uncertainty and paired differences.

Especially informative failures are second cycles damaging a correct first result, plausible reviewers missing an identical bug, and “fast” models whose retries erase their token-rate advantage. Report these alongside successful corrections. A two-cycle default is a design choice to test, not a result established by the simulated regression suite.

The [architecture measurements](ARCHITECTURE.md) mix hardware, quantization and power-measurement boundaries. They provide context and hypotheses, not a normalized ranking for this map. Python/process tests establish implemented behavior under their fixtures; they do not establish real engine compatibility, released memory or comparative model quality on an Apple Silicon machine.

## Evidence scope and maintenance

| Evidence snapshot | Qualification |
| --- | --- |
| SMoA `666cb64` | Local source and tests; onboarding diagrams describe this implementation |
| Hermes v1.1.0, published 23 December | Release plus current dedicated documentation; configuration determines capabilities |
| oMLX v0.8.9, published 23 December | Tagged README used for serving/chat claims |
| Unsloth v0.1.941-beta, published 23 December | Prerelease; v0.1.940-beta retained the Latest label at review; some claims use rolling `main` source |
| OpenCode V2, Aider 0.86.1/current docs, LangGraph v1 | Documentation lines differ; installed clients may differ |
| DwarfStar and OpenHands SDK | Current documentation/source; no unverified package version assigned |

Release/source details and further primary links appear in the research notes: [Hermes and assistant continuity](research/hermes-notes.md), [Studio, oMLX and DwarfStar](research/runtime-notes.md), [coding agents and frameworks](research/coding-notes.md). Those notes preserve initial axis proposals; this report's rubric and the JSON dataset supersede them.

Selection is purposeful rather than exhaustive: direct components, a persistent assistant, a model workbench, procedural near-neighbors, configurable frameworks and evaluation tools. This is not a market census or universal taxonomy. Rolling links can change; record release/commit and configuration again before using this analysis for a later decision.

To update the map, edit [the dataset](landscape-data.json), keep each mode and source explicit, and regenerate from a repository checkout:

```bash
python3 -m pip install -r tools/requirements-landscape.txt
python3 tools/render_landscape.py
```

Plotting dependencies are for documentation generation only. SMoA's runtime remains independent of them. Preserve coincident coordinates and N/A entries: an attractive visual separation is not evidence of an architectural difference.
