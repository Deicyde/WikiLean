# WikiLean

**Connect mathematical writing to formal proofs.** WikiLean links passages in
Wikipedia’s mathematics articles to Lean declarations, with evidence readers can
inspect and improve.

## Contribute from your computer

You need macOS or Linux, and [Claude Code](https://claude.com/claude-code) logged in.

```sh
curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
```

```sh
wikilean work --loop
```

The first command installs `wikilean`, connects it to your WikiLean account in your
browser, and checks your machine. The second keeps contributing until you press
Ctrl-C: each round, your Claude takes one open job, such as checking a passage’s link
to Lean or pulling the statements out of an article, and sends the result to WikiLean.

Rounds run on your own Claude plan. WikiLean never sees your Claude credentials and
bills nothing. Run `wikilean` alone to see what is open and what you last did, or
`wikilean work` for a single round. The [CLI guide](worker/README.md) has the details,
and the [installer](worker/install.sh) is short enough to read first.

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
| `worker/` | The `wikilean` contributor command | [CLI guide](worker/README.md) |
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
