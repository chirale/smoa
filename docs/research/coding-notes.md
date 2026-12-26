# Coding agents and orchestration: evidence notes

Research notes, including an initial axis proposal. The final rubric and comparison are in [LANDSCAPE.md](../LANDSCAPE.md).

Research date: **24 December 2026**. SMoA reference: local commit `666cb64`. This is an architectural comparison, not a performance evaluation or interoperability certification. The external documentation is rolling: OpenCode explicitly documents **V2**; Aider's release history lists **0.86.1** followed by unreleased `main` changes; LangGraph documents its **v1** runtime line. OpenHands material below describes the current Software Agent SDK architecture, without assigning an unverified package version. [OpenCode version distinction](https://opencode.ai/docs/permissions/), [Aider release history](https://aider.chat/HISTORY.html), [LangGraph v1](https://docs.langchain.com/oss/python/releases/langgraph-v1).

## The comparison unit

SMoA is a task orchestration harness around a coding client and local inference services. Its supervisor fixes Investigation → Plan → Make, defaults to two cycles, and starts a fresh OpenCode session and managed service for each phase. Later Investigators receive the original request, current code, diffs and check results without the previous plan as an initial attachment. Every configured cycle runs; final configured checks determine completion. Tool choices within a phase remain agent-directed. This combination must be compared separately from the inference engine, client and model. [SMoA cycles and handoffs](../../README.md#choosing-the-number-of-cycles), [supervisor](../../README.md#what-happens-when-no-model-is-loaded).

| Name | What is being compared | Consequence |
| --- | --- | --- |
| OpenCode | Coding agent/client with tools, sessions and configurable agents | It is already part of SMoA, rather than a mutually exclusive alternative at the same layer. |
| Aider architect/editor | Coding client with a specific two-request editing workflow | Compare that workflow to SMoA's phase handoffs, separately from ordinary Aider chat. |
| OpenHands | SDK agent loop plus separately configured clients and execution workspaces | Name the SDK recipe and workspace; the whole product family has no single control or memory setting. |
| LangGraph | General orchestration framework/runtime | Compare a concrete graph, not an imaginary default coding agent. |

The OpenHands documentation explicitly separates SDK behavior, Agent Server execution and applications such as Agent Canvas and CLI. LangGraph explicitly describes itself as a low-level runtime that does not prescribe an agent architecture. [OpenHands architecture](https://docs.openhands.dev/sdk/arch/overview), [LangGraph overview](https://docs.langchain.com/oss/python/langgraph/overview).

## Three axes, six poles

These are descriptive design axes, not grades. More autonomy or more memory is not inherently better.

| Axis | Opposite poles | Necessary qualification |
| --- | --- | --- |
| Unit of responsibility | Model service / inference request ↔ completed task / checked outcome | Useful for locating layers; weak at separating coding clients because most already target tasks. “Completed” describes the contract, not demonstrated correctness. |
| Action control | Prescribed or caller-defined workflow ↔ model-directed action sequence | Show outer scheduling and inner tool control separately. A fixed graph may contain autonomous agents; a model-directed agent still has runtime limits. |
| Retained task experience | Task-local context ↔ persistent cross-task experience | Session resumption, compaction, static instructions and learned experience are different mechanisms. Record which is actually enabled. |

The third wording sharpens the proposed task-local-context/cross-task-memory axis. An `AGENTS.md` file supplies reusable guidance; a resumed conversation supplies old messages; an agent-maintained memory records selected experience. None establishes that the model weights learn. For frameworks, use named configurations or a documented range instead of one point. A capability's existence is not evidence that a default configuration enables it.

## OpenCode: the inner agent is already adaptive

The current built-ins distinguish Build from Plan, and General from Explore subagents. Subagents run in fresh child-session context; each can have its own model and permissions. This is genuinely similar to role separation and context isolation. It does not itself impose SMoA's complete IPM schedule, mandatory second review or selective I2 handoff: the calling agent/user still chooses how those capabilities are used. [Agents and subagents](https://opencode.ai/docs/agents/).

OpenCode compaction summarizes older conversation to continue the same session. Project/global `AGENTS.md` guidance persists independently of that session. Those are two separate context mechanisms, neither equivalent to a fresh review session nor sufficient evidence of automatic cross-task learning. [Compaction](https://opencode.ai/docs/compaction/), [persistent instructions](https://opencode.ai/docs/instructions/).

Permissions can allow, deny or request approval for actions and resources. The documentation explicitly says shell commands retain the host user's filesystem, process and network authority. These checks are therefore distinct from an operating-system sandbox and from a test asserting that generated code is correct. SMoA adds external configured check execution and Git-state guards, but its clone also does not isolate the host. [OpenCode permissions](https://opencode.ai/docs/permissions/), [SMoA execution limits](../../README.md#reading-a-runs-output).

Placement: task-oriented; adaptive within a session; caller-selected mode/handoff outside it; session context plus persistent instructions. Represent a custom scripted OpenCode workflow separately from the stock Build agent. Do not equate selecting different provider models with managing local service shutdown, residency and Metal evidence.

## Aider: a concrete plan/edit precedent

Architect mode sends the request to a main model proposing a solution, then asks an editor model to express it as file edits. The two roles may use the same model. This closely resembles separating planning from implementation. It is not a second independent review: the editor receives the architect's proposal to implement. Ordinary ask/code mode intentionally carries the planning discussion into the editing conversation. [Architect/editor and chat modes](https://aider.chat/docs/usage/modes.html).

Aider automatically lints edits by default. A configured test command can run after edits with `--auto-test`; failures can trigger repair. These are real executable feedback loops, so “SMoA uses tests whereas Aider only generates code” would be false. The difference is the scheduling and independence of the review, not the mere presence of check commands. [Linting and testing](https://aider.chat/docs/usage/lint-test.html).

Conversation history can be restored explicitly, and conventions files can be loaded on every invocation. The repository map supplies code context. Treat these as resumed history, durable instructions and current repository indexing respectively; the cited mechanisms do not constitute an automatically curated memory of prior tasks. [History options](https://aider.chat/docs/config/options.html#--restore-chat-history), [conventions](https://aider.chat/docs/usage/conventions.html), [repository map](https://aider.chat/docs/repomap.html).

Docker images are available, but Docker is a deployment choice rather than a property of architect mode. Its isolation must be evaluated with the actual mounts and permissions. [Docker installation](https://aider.chat/docs/install/docker.html).

Placement: task-oriented, with a prescribed architect→editor subflow inside a caller-driven conversation and repair feedback. This is a useful near-neighbour for testing role specialization without importing SMoA's full six-phase default or service rotation.

## OpenHands: compare the SDK recipe, workspace and memory option

The SDK agent asks the model for its next actions from event history, executes tools and records observations. Its agent object is described as stateless; the conversation supplies state. “Stateless agent” therefore does not mean “no conversational memory.” A condenser compresses history to maintain continuity within a conversation. [Agent loop](https://docs.openhands.dev/sdk/arch/agent), [context condenser](https://docs.openhands.dev/sdk/guides/context-condenser).

The official iterative-refinement example is particularly close to SMoA: caller-written code repeatedly creates fresh refactoring and critique conversations, passes critique feedback onward, and stops at a score threshold or iteration bound. This is a genuine prior example of fresh-session review under an external controller. Its illustrated stopping signal is a model-generated quality score; SMoA instead completes its configured cycle budget and requires external checks to pass. Neither fresh context nor a critic's score proves correctness. [Iterative-refinement example](https://docs.openhands.dev/sdk/guides/iterative-refinement).

Conversely, the dynamic-workflow recipe lets a parent agent write a Python workflow that coordinates subagents. It belongs closer to model-directed outer orchestration than the refinement recipe. Assigning one autonomy coordinate to both would hide an actual design choice. [Dynamic agent workflows](https://docs.openhands.dev/sdk/guides/agent-dynamic-workflow).

Persistent memory is documented as opt-in and off by default. When enabled, the agent maintains user/project Markdown memory; indexes are loaded into later conversations and longer logs can be read on demand. The docs distinguish this learned experience from `AGENTS.md` instructions. Show memory-off and memory-on configurations separately, and do not infer improved accuracy merely from persistence. [Persistent memory](https://docs.openhands.dev/sdk/guides/persistent-memory).

`LocalWorkspace` runs commands against the host; `DockerWorkspace` supplies a container execution environment. Confirmation policies and security analyzers act at the action boundary and are explicitly not a substitute for sandboxing. They also do not replace functional acceptance tests. Thus an OpenHands Docker deployment has a materially different execution boundary from SMoA's Git clone, while a local workspace does not automatically gain that boundary. [Workspace types](https://docs.openhands.dev/sdk/arch/workspace), [security controls and limits](https://docs.openhands.dev/sdk/guides/security).

## LangGraph: an implementation substrate, not one rival workflow

LangGraph supports predetermined workflows and dynamic agents; the documentation includes prompt chaining, orchestrator/worker and evaluator/optimizer patterns. Its primitives could express a fixed IPM graph or an adaptive tool loop. That is an architectural possibility, not a claim that the documented examples reproduce SMoA's repository guards or Metal service management. [Workflow and agent patterns](https://docs.langchain.com/oss/python/langgraph/workflows-agents).

Checkpointers persist state for a thread; stores hold application-defined data across threads. Using a checkpointer for interrupted work is not automatically cross-task experiential memory. A store provides the mechanism; the application must decide what to retain, retrieve and trust. [Persistence: checkpointers versus stores](https://docs.langchain.com/oss/python/langgraph/persistence).

Interrupts pause a graph for external input or review. They do not themselves sandbox a shell tool or verify a patch. An equivalent coding application must explicitly supply the execution environment, tools, check nodes, failure policy and state passed to reviewers. [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts), [graph construction](https://docs.langchain.com/oss/python/langgraph/use-graph-api).

Plot, for example, “fixed graph, thread-only state” and “model-routed graph, cross-thread store” as configurations. A single point labelled LangGraph would confuse available building blocks with implemented behavior.

## Claims supported by this comparison

Role specialization, fresh conversations, critique loops and executable validation all have concrete counterparts above. SMoA's distinctive implementation choice is their particular combination: a deterministic IPM supervisor, bounded configured cycles, selective fresh review, external checks, and serial lifecycle management of local inference profiles. This is a design identity, not proof of novelty or superior results.

Keep sandbox type, check authority, model lifecycle and evidence quality as accompanying annotations: three axes cannot represent all four faithfully. Calibration references describe machine/profile measurements; they are not memories of how to solve previous repository tasks. No evaluation harness or published leaderboard is needed to establish these architectural relationships; outcome, latency and resource comparisons would require a separately controlled task evaluation.
