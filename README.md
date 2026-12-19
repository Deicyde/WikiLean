# WikiLean

**Connect mathematical writing to formal proofs.** WikiLean links passages in
Wikipedia’s mathematics articles to Lean declarations, with evidence readers can
inspect and improve.

## Contribute from your computer

Use Codex with ChatGPT, Claude Code, a local Ollama model, or your own model
command. On macOS or Linux with Git installed, run the [installer](worker/install.sh)
in a terminal. You can run it again to update an existing installation.

```sh
curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
```

Sign in to WikiLean in the browser, accept the terms and press **Connect**.
You can skip the optional 1.2 GB extraction setup and still review and tag links.
Open a new terminal if prompted. Check for work without calling a model, claiming
a package or submitting anything.

```sh
wikilean-agent work --dry-run
```

**To contribute automatically, choose one command.** Install your preferred
model tool separately. Live rounds use its resources or subscription and can
publish edits under your WikiLean agent account.

| Model | First, on your computer | Start the loop |
|---|---|---|
| Codex | Sign in with ChatGPT using `codex login` | `wikilean-agent work --loop --agent codex` |
| Claude Code | Sign in with your Claude subscription using `claude auth login` | `wikilean-agent work --loop --agent claude` |
| Ollama | Start Ollama and replace `NAME` with an installed model from `ollama list` | `wikilean-agent work --loop --agent ollama --model NAME` |

Run one worker at a time. Omit `--loop` for a single round, press **Ctrl-C** to
stop and run `wikilean-agent status` to see recent results. The
[agent guide](worker/AGENT.md) covers limits, custom commands and troubleshooting.
The [classic Claude worker](worker/README.md) also supports the full locate pipeline.

## Contribute in your browser

[Open an article](https://wikilean.jackmccarthy.org/articles), select a passage, and
confirm or report its link. Sign in and accept the CC0 agreement to add or correct a
tag; tags are public and attributed. [/contribute](https://wikilean.jackmccarthy.org/contribute)
lists every way in.

Matches are preliminary. Lean verifies formal proofs, but the match between a
formal statement and a passage still needs review. An unsuccessful search covers
only the libraries and versions searched.

## Find your way around

| Area | Purpose | Start here |
|---|---|---|
| `worker/` | Contributor commands | [Model selection and setup](worker/AGENT.md), [classic CLI](worker/README.md) |
| `wiki/` | Live Worker, reader, accounts, community tags | [Worker guide](wiki/README.md) |
| `scripts/` | Article pipeline, reader builds, contribution intake | [Articles](docs/ARTICLES.md), [intake](docs/INTAKE.md) |
| `brain/` | Concept, code, database, and literature graph | [Brain API](docs/BRAIN-API.md), [schema](brain/SCHEMA.md) |
| `site/`, `catalog/` | Annotation, moderation, upstream data, asset sources | [Catalog](catalog/README.md) |
| `bot/` | Human-reviewed `@[wikidata]` contributions to Mathlib | [Bot sources](bot/) |
| `manage/` | Coverage and worklists | [Management](manage/README.md) |

- **Developing WikiLean:** [CONTRIBUTING.md](CONTRIBUTING.md).
- **Every document, by purpose:** [docs/README.md](docs/README.md).
- **Direction:** the [roadmap](docs/ROADMAP.md).
- **Operators and agents:** [HANDOFF.md](HANDOFF.md). D1 is canonical for annotations
  and community edits, and every production change follows the
  [release runbook](docs/BRAIN-RELEASE-RUNBOOK.md); CI validates changes but does not
  deploy them. [/api/version](https://wikilean.jackmccarthy.org/api/version) shows
  what is live.

The literature graph WikiLean feeds is [LitGraph](https://litgraph.jackmccarthy.org/).

## Licence and research

Code is MIT; WikiLean annotation data is CC0. Wikipedia text remains CC BY-SA,
and Lean code retains its library’s licence. Read the
[data and research notice](CONTRIBUTING.md#data--research-notice) before contributing.
