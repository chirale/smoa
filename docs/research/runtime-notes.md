# Runtime, workbench and agent modes: primary-source notes

Research notes, including an initial axis proposal. The final rubric and comparison are in [LANDSCAPE.md](../LANDSCAPE.md).

Evidence checked **2026-12-24**. These are architectural observations, not comparative performance measurements. oMLX's verified latest release is [v0.8.9, released 23 December](https://github.com/jundot/omlx/releases/tag/v0.8.9). Unsloth's release page lists [v0.1.941-beta, 23 December, as a prerelease](https://github.com/unslothai/unsloth/releases/tag/v0.1.941-beta); [v0.1.940-beta retains the Latest label](https://github.com/unslothai/unsloth/releases/tag/v0.1.940-beta). DwarfStar's [release page has no published releases](https://github.com/antirez/ds4/releases), so its evidence below is the current `main` documentation. Unsloth implementation links also identify `main`; they do not establish which older installed version contains a feature.

## Compare operating modes, not whole brands

A **workbench** manages models, datasets, training and exported artifacts. A **runtime/service** turns supported model inputs into outputs and manages computation. An **agent loop** interprets model tool requests, executes permitted actions and returns results for further decisions. A **harness** can prescribe phases, budgets, verification and stopping rules around that loop. One product can contain all four; an API compatibility badge or a tool-call parser does not identify who owns the complete loop.

For each plotted item, name the mode, model, tools and memory settings. The user supplies the objective and permissions; the controller supplies execution rules; the model proposes text or actions. Their responsibilities can be nested. A fixed outer workflow can contain an inner loop in which the model chooses files, commands and retries. This is a more useful description than calling an entire stack either autonomous or deterministic.

## What Unsloth Studio actually supplies

The [Studio overview](https://unsloth.ai/docs/new/studio) describes a workbench covering model discovery, local inference, datasets, training and export. Those activities produce different deliverables. Training a model is not the same comparison unit as asking an agent to repair a repository, even when both are accessible in one application.

Studio's [built-in chat documentation](https://unsloth.ai/docs/new/studio/chat) explicitly describes Bash/Python execution and web search. [MCP support](https://unsloth.ai/docs/basics/mcp) connects additional tools. This is stronger evidence than merely accepting a `tools` field: the application can execute actions and continue the conversation. Its [Apps & Skills documentation](https://github.com/unslothai/unsloth/blob/main/studio/MCP.md) describes permission modes and global, project or chat scopes. Model-directed action selection therefore coexists with application controls and user approval.

The [API documentation](https://unsloth.ai/docs/basics/api) exposes OpenAI-compatible and Anthropic-compatible interfaces, including tool calling, and describes server-side tool capabilities. Classify plain inference separately from tool-enabled endpoints. Meanwhile, [`unsloth start`](https://unsloth.ai/docs/integrations/unsloth-start) configures local-model connections for Claude Code, Codex, OpenCode, Hermes and other clients. In that arrangement, the external client owns its agent loop; launching it does not transfer its workflow or memory design to Studio.

Studio also has evidence of persistent knowledge beyond chat history. A maintainer's [October implementation confirmation](https://github.com/unslothai/unsloth/issues/10775) describes global/project `AGENTS.md` instructions reused across chats and models, with project file tools able to revise them. Current [`agents_md.py`](https://github.com/unslothai/unsloth/blob/main/studio/backend/core/agents_md.py) implements bounded instruction loading and an enable/disable control. Current [`chat_memory.py`](https://github.com/unslothai/unsloth/blob/main/studio/backend/core/chat_memory.py) separately stores bounded personal/project facts, tracks revisions and source threads, and builds context for later chats; learned memory defaults to disabled. This establishes an optional cross-chat knowledge mechanism, not universal continuous learning or proof of its usefulness. The prerelease notes also expose per-project instructions and memory settings.

## oMLX and DwarfStar are not interchangeable points

The [oMLX v0.8.9 README](https://github.com/jundot/omlx/blob/v0.8.9/README.md) centers inference serving, continuous batching, model management and Apple Silicon. It also documents built-in chat, MCP integration and external-agent launch integrations. Tool calling requires a compatible model chat template. Its hot RAM/cold SSD KV cache reuses matching prefixes, including after server restart. That persistence accelerates computation; it does not by itself select useful facts from earlier tasks. The cited documentation does not establish a general cross-task semantic-memory subsystem. Mark that dimension as unestablished for the service, and assess connected agents separately.

DwarfStar's [README](https://github.com/antirez/ds4/blob/main/README.md) distinguishes interactive `ds4`, HTTP `ds4-server`, and native `ds4-agent`. The native coding agent runs inference directly, retaining model state and token history without a separate HTTP service. Its transcript log can be searched after compaction; saved sessions can be resumed with or without their KV payload. These are concrete session-continuity mechanisms, not evidence that every new task automatically receives selected durable knowledge. The [client guide](https://github.com/antirez/ds4/blob/main/docs/CLIENTS.md) separately configures Pi, OpenCode, Codex CLI and Claude Code against the server. Their action policies belong to those clients.

Portability needs its own metadata, not an implied universal pole. DwarfStar's [model guide](https://github.com/antirez/ds4/blob/main/docs/MODELS.md) explicitly limits compatible GGUF layouts, quantizations and model/backend combinations. oMLX's tagged README specifies macOS/Apple Silicon while documenting optional external engines and helper machines; that does not make its principal runtime platform-neutral. Studio's broad [installation matrix](https://unsloth.ai/docs/new/studio/install) likewise does not promise every training/inference feature on every platform. Compare the exact artifact, backend and version; a shared filename extension or API dialect is insufficient.

## Recommended three axes and six poles

**1. Model access/service focus ↔ task-execution focus.** Keep this as a description of the interface's responsibility, not a quality ranking. “Completed task” overpromises: an agent can attempt execution and still fail verification. Service and task execution are composable layers, not strict opposites. A training/export workbench should be a separate feature marker or N/A, rather than an arbitrary midpoint between serving and coding. The useful question is what the selected mode promises to deliver to its caller.

**2. Caller/prescribed action sequence ↔ model-directed action sequence.** This is the strongest candidate axis when the level of control is specified. Ask who chooses the next action, not who authored the initial goal. Approval requirements do not turn a model-selected action sequence into a prescribed one. Bare inference is N/A because it has no task loop; an enclosing agent can supply one. Show nested controllers explicitly where necessary, rather than averaging a fixed supervisor and an adaptive inner agent into a misleading central point.

**3. Task-local context ↔ reusable cross-task knowledge.** Define the latter operationally: information survives a task and is intentionally supplied to another task, with identifiable write/read scope and controls. Distinguish manually maintained instructions from model-written facts, and show whether the feature is enabled. Saved transcripts, resumable sessions, KV caches and trained weights require separate labels. Transcripts can become a memory source when something retrieves them; mere disk persistence does not establish that behavior. Fine-tuned weights change model parameters, not an inspectable task-memory store.

| Mode to plot | Delivery focus | Next-action control | Knowledge persistence |
| --- | --- | --- | --- |
| Studio training/export | Model artifact; separate category | User-selected workflow | Weights/artifacts; not this memory axis |
| Studio plain inference API | Model service | Caller; task loop N/A | Caller-dependent |
| Studio built-in tool chat | Task execution possible | Model within application permissions | Cross-chat instructions; optional learned facts |
| Studio launching OpenCode/Hermes/etc. | Composite stack | External agent's controller | External agent's configuration |
| oMLX inference service | Model service | Caller; task loop N/A | KV reuse; semantic memory unestablished |
| DwarfStar server | Model service | Caller; task loop N/A | Client/session-dependent |
| DwarfStar native agent | Task execution | Native agent and model | Resumable context/transcripts; cross-task knowledge unestablished |

Use qualitative positions, feature labels and N/A markers. For Unsloth in particular, a single point would erase the distinction between its workbench, API, built-in agentic chat and external-agent integration. Optional memory should produce an annotated mode variant, not a permanent brand-level score. None of these positions measures task success, model intelligence or safety; those need separate empirical evidence.
