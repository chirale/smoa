# Hermes Agent evidence notes

Research notes, including an initial axis proposal. The final rubric and comparison are in [LANDSCAPE.md](../LANDSCAPE.md).

Observed **2026-12-24**. These are source-based classification notes, not a local execution or performance comparison. The latest official Hermes release resolved to **v1.1.0**, dated December 23, 2026, commit [`064c0c9df2d1df27a813b5978bcd11fd757dcb2d`](https://github.com/NousResearch/hermes-agent/commit/064c0c9df2d1df27a813b5978bcd11fd757dcb2d). The documentation below is the live documentation observed on that date; it was not exhaustively audited against the release tree. [Release](https://github.com/NousResearch/hermes-agent/releases/tag/v1.1.0).

## What Hermes is

Hermes is a **general agent harness packaged as a persistent assistant**, with terminal, desktop, messaging, API and library entry points. Its application core owns prompt assembly, provider routing, tool execution, compression, recovery and session persistence. Calling it only a framework misses the usable assistant; calling it an inference engine misses the external model boundary. Desktop and messaging are interfaces to the system, not its entire classification. Its architecture documents CLI, gateway, ACP, batch, API and Python-library entry points around `AIAgent`. [Architecture](https://hermesagent.com/docs/developer-guide/architecture).

The normal action loop builds context, calls a model, dispatches returned tool calls, appends results and repeats; a text response ends the turn. Thus the model normally chooses the next task action within deterministic host machinery. The default iteration cap is currently unlimited, with an explicit positive cap available. Provider fallback and compression are harness policies, not evidence that the whole task follows a predetermined phase graph. [Agent loop](https://hermesagent.com/docs/developer-guide/agent-loop).

## Persistence, memory and “learning”

Separate three mechanisms:

1. **Conversation storage:** SQLite stores messages and session metadata, with FTS5 search and lineage. An archived transcript is available evidence; it is not automatically all present in the next model prompt. [Session storage](https://hermesagent.com/docs/developer-guide/session-storage).
2. **Curated semantic memory:** `MEMORY.md` and `USER.md` are enabled by default, with default limits of 2,200 and 1,375 characters. They hold durable notes and user preferences; disabling either stops its prompt inclusion and writes. [Memory introduction](https://hermesagent.com/docs/getting-started/memory-explained). Their contents enter a session as a frozen prompt snapshot; subsequent disk updates become fresh prompt memory at the next session. [File responsibilities](https://hermesagent.com/docs/user-guide/which-file-does-what).
3. **Procedural memory:** skills are documents loaded on demand, copied or authored under the agent's skills directory. The agent can create and revise procedures, including after corrections or a successful multistep workflow; `/learn` is an explicit authoring route. Bundled skills are seeded normally, with opt-out controls. Skill writes are unrestricted by the dedicated approval gate by default; `skills.write_approval` makes that tool stage changes. These are editable instructions, not trained parameters. [Skills](https://hermesagent.com/docs/user-guide/features/skills).

Automatic background review can update memory and skills after a turn. It uses the main model by default and preserves the parent's conversation/prompt prefix; another model can be configured. Automatic forks can be disabled. The memory-write gate defaults off, can be enabled, and applies to the dedicated memory tool rather than every possible filesystem write. Managed-local-model reviews defer to an idle period by default. This mechanism accumulates lessons; it is **not the same contract as reviewing a code patch against independent acceptance checks**. [Persistent memory](https://hermesagent.com/docs/user-guide/features/memory).

External providers such as Honcho are optional plugins, additive to built-in memory; only one external provider is active at a time. They can inject recall, synchronize conversations and add memory tools. Consequently “Hermes has Honcho user modeling” must be qualified as configured capability, not a universal default. [Memory providers](https://hermesagent.com/docs/user-guide/features/memory-providers).

## Controls, automation and local inference

The user can change models, interrupt work and enable selected tools/skills. Messaging requires configured gateway connections; Telegram, Discord, Slack, WhatsApp and Signal are examples, not mandatory services. Product-specific integrations increasingly live in separately installed plugins, while the core retains loop, memory, skills, routing and tool runtime. [Repository](https://github.com/NousResearch/hermes-agent), [official plugins](https://github.com/NousResearch/hermes-official-plugins).

Cron supports recurring or one-shot tasks, attached skills, pause/edit/remove operations, fresh agent sessions and delivery to configured destinations. Agent jobs require the gateway scheduler; a bare tick does not start the gateway. Script-only scheduled jobs can avoid the model entirely. Current documentation also describes proactive suggestions/creation with permission rules dependent on job effects. “Scheduled” therefore describes a trigger and lifecycle, not whether the job body is deterministic. [Cron](https://hermesagent.com/docs/user-guide/features/cron).

Hermes accepts custom OpenAI-compatible endpoints, including Ollama, vLLM and llama-server; the documented agent-use context minimum is 64K. Tool-call compatibility and actual server context matter. Auxiliary tasks have their own routing, so a locally served main model alone does not establish that every feature is local. [Providers](https://hermesagent.com/docs/integrations/providers), [routing configuration](https://hermesagent.com/docs/user-guide/configuration).

There is now also a **managed local llama.cpp runtime**. The Desktop Local Models surface is available by default on supported desktop platforms, but installing an engine/model and selecting Use are separate actions. `local_runtime.enabled` defaults false until enabled; engine downloads are pinned, and macOS supports Metal or CPU. This is bundled runtime management around an inference engine, not evidence that Hermes itself implements tensor inference. Avoid outdated “API client only” descriptions. [Local models](https://hermesagent.com/docs/user-guide/local-models).

## Verification, containment and reproducibility

Hermes' local terminal backend has no OS isolation. Container and remote backends provide different boundaries. Dangerous-command approvals currently default to smart assessment, with manual/off alternatives; unattended dangerous actions default to deny in the documented modes. These controls concern permission and containment, not task correctness. [Security](https://hermesagent.com/docs/user-guide/security).

Checkpoints are **opt-in** according to the dedicated guide, using a separate shadow Git store and rollback controls. The broad features overview describes automatic snapshots without making that switch as clear; use the dedicated guide for defaults. Checkpoints do not make results reproducible or prove a patch correct, and container-path checkpoint limitations are documented. [Checkpoints](https://hermesagent.com/docs/user-guide/checkpoints-and-rollback).

Do not claim Hermes lacks falsification or regression machinery. Nous maintains a **separate research toolkit** for evolving skills, tool descriptions and prompts without model retraining, including held-out evaluation and regression comparisons. Its recorded-outcome comparison explicitly does not execute patches or validate omitted requirements. This is not a mandatory second pass on every ordinary Hermes task. [Self-evolution toolkit](https://github.com/NousResearch/hermes-agent-self-evolution).

For a reproducible comparison, record the release, model/weights, provider and sampling settings, prompts, tools, backend, skill revisions and initial memory snapshot. Otherwise a changing skill or remembered preference changes the experimental treatment. SMoA's fresh review and fixed macro sequence make a narrower protocol easier to inspect; they do not prove superior outcomes, unbiased review or OS containment. Compare accepted results and regressions on the same fixtures, not product feature counts.

## Optional OpenClaw cross-check

The latest release resolved to [v2026.12.19](https://github.com/openclaw/openclaw/releases/tag/v2026.12.19), short commit `52db31d`; the release page displays publication on December 23. Its documented loop also builds context, calls a model, executes tools and stores transcripts. Treat it as another assistant/harness, not an engine. [Agent loop](https://docs.openclaw.ai/concepts/agent-loop).

OpenClaw uses workspace Markdown for durable memory and separate searchable sessions; its default pre-compaction flush asks the model to save context. Current docs say **Dreaming was removed after stable 2026.12.15**: old descriptions of that mechanism are unsuitable for a current comparison. [Memory](https://docs.openclaw.ai/concepts/memory). Sandboxing is explicitly **off by default**, with configurable tool sandboxes and a host-resident gateway. [Sandboxing](https://docs.openclaw.ai/gateway/sandboxing). This brief cross-check does not establish equivalent defaults or capabilities across every Hermes/OpenClaw subsystem.

## Three-axis interpretation for the proposed graphic

Use ordinal, qualitative placement rather than numeric scores:

| Opposite poles | Interpretation and placement |
| --- | --- |
| Model service ↔ completed-task responsibility | An abstraction/responsibility axis, not model intelligence. Hermes and SMoA both occupy the task side, for different scopes. Hermes additionally manages an optional local service; distinguish the core product from that subcomponent. |
| Prescribed workflow ↔ model-directed next action | Specify the granularity: SMoA prescribes the IPM macro sequence, while its agents choose actions inside phases. Hermes normally lets model/tool turns determine task progression, with host guards and optional structured skills. Neither endpoint means “no deterministic code” or “no autonomy.” |
| Task-local working context ↔ cross-task retained knowledge | Hermes is strongly toward retained knowledge under defaults; disabling memory changes the deployment. SMoA is nearer task-local semantic context. SMoA's logs, calibration cache and reusable configuration are persistent data, not automatic conversational learning. |

These axes are useful but not strictly orthogonal: the first partly distinguishes architectural layers. Give engines a **separate layer marker** and mark workflow/semantic-memory coordinates **N/A**; zero would misleadingly mean a midpoint or an absence of ordinary runtime state. Label positions “typical configuration, 2026-12-24,” indicate optional capabilities separately, and avoid ranking security, speed or correctness through geometric distance. No reviewed evidence supports universal performance ordering.
