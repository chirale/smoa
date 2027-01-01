# Agent atlas: 60 projects and their documented capabilities

This atlas compares documented features of coding workflows, agent interfaces and frameworks, inference runtimes, model serving and API gateways. Each project is described through its own purpose and represented mode. The selection covers applications and the infrastructure beneath them; it is not a market census or a recommendation ranking.

[![Static preview of the 60-project atlas; open the interactive map.](agent-atlas.svg)](https://chirale.github.io/smoa/agent-atlas.html)

## Open the interactive map

Open the [interactive atlas on GitHub Pages](https://chirale.github.io/smoa/agent-atlas.html), or download the standalone version for offline use.

The [standalone HTML](agent-atlas.html) contains its styles, JavaScript and dataset. Download it and open the saved file in a browser; no server, package installation or internet connection is needed to explore the map. Opening external source links requires a connection. The map's interface is in Italian.

On GitHub, the HTML file viewer shows source rather than running the interactive page. Use **Download raw file** on that file, or [download the HTML directly](https://github.com/chirale/smoa/raw/refs/heads/master/docs/agent-atlas.html), then open the saved file. The SVG preview works directly in GitHub Markdown.

Search by project or feature, select a point or use the project menu, and zoom to inspect dense regions. Each project has a description, limitations and primary-source links. The related-project buttons use the original feature distances, not distances measured from the drawing.

## Compare two projects

Select project **A** with a normal click or the project menu, then **Shift+click** another point to choose **B**. A stays selected; another Shift+click replaces B. A normal click chooses a new A and closes the comparison. On a shared point, Shift+click cycles through the projects other than A. For a precise choice, including on mobile or with a keyboard, use **Confronta con**. **Chiudi confronto** returns to A's individual card.

The table places A and B in columns, with rows for family, represented mode, description, tags, limitations, repository activity, snapshot and project sources. It includes the union of their tags: each is marked **Annotato** or **Non annotato**, and differing annotations are highlighted. **Non annotato** means the reviewed evidence did not establish the tag; it does not mean **No**. Sources support the project record and are not automatically assigned to individual table cells.

A solid segment joins the two MDS positions. Its **d(tag)** label is the original weighted Jaccard distance, from **0** (identical annotated tag sets) to **1** (no shared tags). It is not the segment's exact length or a quality, performance or compatibility score. Projects with identical tags stay at the same point: the label appears beside that shared marker with distance zero, without artificial separation. Zooming and panning change the drawing, not the tag distance.

## Link to a project or comparison

Append the project's stable `id` from the dataset as a URL fragment. Examples include [Bureau](https://chirale.github.io/smoa/agent-atlas.html#bureau), [Pi](https://chirale.github.io/smoa/agent-atlas.html#pi), [Zed](https://chirale.github.io/smoa/agent-atlas.html#zed), [oMLX](https://chirale.github.io/smoa/agent-atlas.html#omlx) and [DwarfStar](https://chirale.github.io/smoa/agent-atlas.html#ds4). This also works on the downloaded HTML, such as `agent-atlas.html#bureau`.

For a comparison, join two IDs with `~`: [compare SMoA and Bureau](https://chirale.github.io/smoa/agent-atlas.html#smoa~bureau), or use `agent-atlas.html#smoa~bureau` on the downloaded file. The first ID is A and the second is B. Repeating an ID, as in `#smoa~smoa`, opens the single project instead.

Selecting a project or comparison updates the address, so copying the URL shares that selection. Browser Back and Forward follow these selections. An explicit valid link takes precedence over the saved selection and opens with an unfiltered, complete view. Unknown or malformed fragments are ignored; an invalid pair is ignored in full rather than opening only its valid member. Links use IDs rather than display names, including for projects that share a position.

## Why these 12 additions

The expansion from 48 to 60 projects fills gaps by architectural role. It preserves the original projects and adds the following comparisons:

| Group | Projects | Value for the comparison |
| --- | --- | --- |
| Coding harness and editor | Pi Coding Agent, Zed | An extensible terminal agent with SDK/RPC support and a desktop editor hosting native and ACP agents. |
| Local model runtimes | oMLX, DwarfStar (ds4) | Model execution and service lifecycle management; DwarfStar also has its own coding-agent mode. |
| Inference libraries and servers | llama.cpp, MLX LM, vLLM | Distinguish model execution, hardware backends and serving libraries from agent orchestration. |
| Model management and applications | Ollama, LM Studio, LocalAI, Jan | Show different combinations of model management, local serving, chat and application interfaces. Each card identifies the represented mode. |
| API gateway | LiteLLM | Represent provider mediation and routing without treating the gateway as an engine that executes model weights. |

SGLang was also reviewed and deferred: its current tags would overlap substantially with vLLM in this map. That is a limit of the chosen annotations and sample, not a judgment about either project's quality. Inclusion does not establish that integrations between the selected projects were tested here.

## What the map represents

The evidence snapshot is **1 January 2027**. The map does not fetch live project information. Some included projects have changed names, entered maintenance or been archived; their cards explain the status observed in the sources. The sample also includes proprietary, source-available and fair-code projects, so it should not be described as 60 open-source coding agents.

Each record identifies a project and, where needed, a specific mode. For example, Aider represents architect/editor and OpenHands SDK represents the iterative-refinement recipe. These are not claims about every mode of either product. Frameworks describe available building blocks; an application must still choose and implement a procedure. Renamed projects and their aliases are counted once.

Features are annotated editorially from the linked documentation. A missing tag can mean that the reviewed sources did not establish the capability. It does not prove that the capability is absent. Conversely, a documented capability is not evidence that it was tested here or that it works equally well with every model or configuration.

The broad tags need to be read with each project's evidence:

- **Workflow / planning** includes configured procedures and planning facilities; it does not always mean an enforced outer protocol.
- **Verification / review** includes executable checks, model critique and human diff review. It does not imply an independent reviewer or mandatory acceptance tests.
- **Local inference** requires documented support for local models, directly or through an explicitly supported configuration. Running an interface or tool process on one's computer is insufficient.
- **Runtime / model serving** (`inference`, weight **3**) means the represented mode executes or serves models, including through a bundled backend. Merely connecting to a provider does not qualify: Zed and LiteLLM can use local models without receiving this tag. Unsloth Studio now carries it for its inference facilities; Hermes remains represented as a persistent personal agent, not an inference engine.
- **Multiple agents**, **sessions** and **sandbox** describe different mechanisms across projects. Serial roles, parallel workers, persistent conversations and optional execution backends retain their limits in the cards.

The family colors are editorial groupings for navigation. The new **Runtime e inferenza** family identifies projects primarily represented as model runtimes or servers. Family and tags answer different questions: an interface such as Jan can include serving, and a broader workbench such as Unsloth Studio can expose inference without moving into that family. The families are not clusters discovered by the projection.

## Repository activity and the dagger marker

**†** identifies a repository whose latest default-branch commit predates the activity check by more than one calendar year. The comparison uses the commit's **committer date**, not its author date or GitHub's `pushed_at`. The cutoff is midnight UTC on `activity.checked_at`, minus one calendar year; a 29 February check uses 28 February in the preceding year when needed. The commit must be **strictly earlier** than the cutoff. The status is fixed to the recorded check, so opening the same offline file later does not change it.

The generator derives `project.activity_status` as `inactive`, `recent` or `unknown`. A verified commit on or after the cutoff is `recent`; this does not assert that a project is actively maintained. Missing or unverifiable commit data is `unknown` and retains a dot instead of †. Repository archiving is a separate recorded fact and does not determine the annual inactivity marker.

At the **1 January 2027** check, **Plandex** (latest commit 3 October 2025) and **Agentless** (22 December 2024) receive †. **1Code** and **Flowise** are archived but have commits within the preceding year, so they do not receive it. The measure concerns the checked repository and branch, including documentation or automated commits; it does not establish whether an entire product has been abandoned.

Activity records include source URLs and any component limits in `scope_it`. For example, LM Studio's public activity record covers the **lms CLI**, and Claude Code's covers its **public repository**, not the proprietary runtime or the whole product. Read that scope alongside the date.

## Similarity, projection and density

The [dataset](agent-atlas-data.json) assigns positive weights to feature tags. For projects with tag sets A and B, the distance is weighted Jaccard dissimilarity:

```text
distance(A, B) = 1 - weight(A intersect B) / weight(A union B)
```

Shared features reduce distance; features recorded for only one project increase it. The weights express the editorial emphasis of this comparison. They are not performance scores or learned estimates.

Classical multidimensional scaling (MDS) projects those distances into two dimensions, using the two largest positive eigenvalues of the centered squared-distance matrix. Rotation and reflection orient SMoA toward the left and Bureau toward the right without changing pairwise projected distances. The axes have no independent meaning or unit. Projection compresses information: a nearby point in the drawing may not be one of the nearest projects in the original tag distances. The interface reports projection diagnostics and calculates related-project links from the original distances.

Projects with identical tag sets share a position. The current generated bundle reports five groups: Bureau/CloudCLI; OpenChamber/Claude Code/Paradev; Trae Agent/Pi Coding Agent; oMLX/llama.cpp; and Ollama/LM Studio. Coincidence means the annotation does not distinguish them, not that the products are interchangeable. The interface and project menu allow these records to be inspected individually. Recheck the generated `projection.coincidentGroups` when updating the dataset.

The heat layer sums Gaussian kernels centered on the projected points, with sigma 0.17 in the normalized map coordinates. Intensity is relative to the maximum in this map. It shows the density of the **selected sample**, not quality, popularity, adoption or benchmark results. Search highlights matches without changing the underlying density. Adding 12 projects and introducing the inference tag changes the distances and projection. More generally, changing the sample, tags or weights can move every point and change the heat layer; those changes do not measure performance or by themselves indicate product evolution.

## Update the evidence and regenerate

[agent-atlas-data.json](agent-atlas-data.json) is the authoritative input. Its schema has `schema_version: 1`, the evidence `date`, `weights`, `tag_labels`, `family_labels` and the `projects` array. The generated HTML embeds a copy so that it works offline; editing the JSON alone does not update the HTML or preview.

Each project's `activity` records `checked_at`, the canonical `repository`, `branch`, `archived`, `last_commit_at`, `last_commit_sha`, `last_commit_url` and `source_url`, with an optional `scope_it` or note for limits. The generated `activity_status` is derived from these observations; do not enter a maintenance verdict manually.

If repository metadata cannot be verified, `branch` and `archived` may be null with an explanatory `note_it`. An unknown branch also requires null commit date, SHA and URL. Keep the attempted metadata URL as `source_url`; an entirely absent `activity` record is also shown as unknown.

1. Revisit the primary sources for the affected projects. Confirm the named mode, feature claims, maintenance status and any renaming. Preserve the distinction between a commit identifier and a README blob identifier in snapshot metadata.
2. Update the project's tags, evidence URLs and claims, description, caveats and snapshot. Describe its purpose and mode independently, without using another atlas project as the baseline. Retain stable IDs for renamed projects rather than adding an alias as another project. Change the dataset date when publishing a newly reviewed snapshot.
3. Refresh activity from repository metadata at `https://api.github.com/repos/OWNER/REPO`: resolve the canonical repository, read `default_branch` and record `archived` separately. Request `https://api.github.com/repos/OWNER/REPO/commits?sha=DEFAULT_BRANCH&per_page=1` with the branch URL-encoded. Record the first commit's `commit.committer.date`, SHA and HTML URL, the request URL and the UTC check date. Do not substitute `pushed_at` or the author date. If access or evidence is unavailable, retain null values with an explanatory note rather than inferring inactivity. Document a component-only repository in `scope_it`.
4. If changing tag meanings or weights, review the affected records together. Do not silently interpret an existing tag more strongly than its supporting evidence.
5. From a repository checkout, regenerate both artifacts with **Node.js 18 or later**:

```bash
node tools/render_agent_atlas.mjs
```

The generator runs offline using Node's standard library; it does not fetch repository activity, install npm packages or run model inference. It reads the JSON and [HTML template](../tools/agent-atlas.template.html), then writes `docs/agent-atlas.html` and `docs/agent-atlas.svg`. Review the generated diff, confirm the record count, source links and activity markers, and open the standalone HTML to check search, selection, zoom, coincident records, comparison controls and shared pair links. Regeneration with unchanged inputs should produce unchanged artifacts. Check that the committed artifacts match their inputs without rewriting them:

```bash
node tools/render_agent_atlas.mjs --check
```

The installed SMoA documentation includes this guide, dataset, HTML and preview. Regeneration tools belong to the source checkout. This atlas is separate from the [three-axis landscape analysis](LANDSCAPE.md), whose dataset and generator remain independent.

## Maintain GitHub Pages publishing

Publish the documentation from the repository's `master` branch and `/docs` folder. The map's address is [https://chirale.github.io/smoa/agent-atlas.html](https://chirale.github.io/smoa/agent-atlas.html). To configure or verify the publishing source, a repository administrator or maintainer can:

1. Open the repository's **Settings → Pages**.
2. Under **Build and deployment**, choose **Deploy from a branch**.
3. Select **master** and **/docs**, then save.
4. Wait for the Pages deployment to finish and verify the published map.

The included `docs/.nojekyll` marks these files as already-generated static content. No custom build workflow is needed for this publishing route. See [GitHub's publishing-source documentation](https://docs.github.com/en/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site).

For updates, regenerate and check the artifacts, then commit and push the dataset, template or generator changes together with their generated HTML and SVG to `master`. Changes under `/docs` trigger Pages publishing from that source. Check the deployment result in the repository's Actions tab and verify the map URL after publishing. The offline HTML remains usable independently of Pages.
