# Contribute with your own model

`wikilean-agent` finds work on WikiLean, asks your chosen model for a judgment,
checks the result and submits eligible contributions. You control which model
runs, which tasks it sees and when it stops.

## Install and connect

On macOS or Linux with Git, paste this into your terminal. On Windows, use a
Linux terminal in WSL. You can [inspect the installer](install.sh) first.

```sh
curl -LsSf https://wikilean.jackmccarthy.org/install.sh | sh
```

The installer uses [uv](https://docs.astral.sh/uv/) to install both
`wikilean-agent` and the [classic command](README.md), then runs
`wikilean-agent start` in an interactive terminal. Open a new terminal if it
updates your PATH. Run the installer again to update.

1. In the browser, sign in to WikiLean, review the CC0 agreement and press
   **Connect** while your terminal is waiting. Setup reuses a working login.
2. In the terminal, press **Enter** for link reviews and tags. Answer **yes**
   to also extract statements from articles. The optional pipeline needs
   about 1.2 GB. Run `wikilean-agent start` again to enable it later.
3. Look at the queue. This makes no model calls, claims no work and submits
   nothing. You should see a candidate or a message that no work is available.

```sh
wikilean-agent work --dry-run
```

If you already have this repository and uv, install the checked-out version
from the repository root with `uv tool install --python 3.12 --reinstall ./worker`,
then run `wikilean-agent start`. If you installed the **standalone preview**
as a separate uv tool, first check `uv tool list` and remove **only** that
preview with `uv tool uninstall wikilean-agent` to free the command name.
The combined package is called `wikilean`. Your journal and login are separate.

## Choose a model

Install one provider and choose the matching options below. Use those options
with both `doctor` and `work`.

| Provider | Setup | Options |
| --- | --- | --- |
| [Codex CLI](https://developers.openai.com/codex/cli/) | Run `codex login` and select ChatGPT. Use a current CLI with the isolation flags checked by `doctor`. API-key logins are rejected. | `--agent codex` |
| [Claude Code](https://code.claude.com/docs/en/quickstart) | Install a current version with `--permission-prompts` (2.1.259 or later). Run `claude auth login` with a Claude subscription. | `--agent claude` |
| [Ollama](https://ollama.com/download) | Start Ollama locally. Replace `NAME` with a local model from `ollama list`. The worker only contacts 127.0.0.1 port 11434 for inference and never pulls models. | `--agent ollama --model NAME` |
| [Custom adapter](#custom-adapters) | Supply the path to a trusted program. | `--agent command --command /path/to/adapter` |

Without a selection, `auto` checks Codex first, then Claude at startup.
The worker stays with one provider for the run. Select it explicitly to
control which account is used. Set `--model` for a particular model.
Command-line options override `WIKILEAN_AGENT`, `WIKILEAN_MODEL` and
`WIKILEAN_MODEL_COMMAND`.

**Check setup** without calling the model. Here and below, replace
`--agent codex` with the options for your provider.

```sh
wikilean-agent doctor --agent codex
```

**Optional model preview** uses your model allowance to review a link.
It shows any proposed edit without submitting it. Extraction requires a live
claim, so previews cover only reviews and tags.

```sh
wikilean-agent work --agent codex --preview --only review
```

## Start and stop

**Running work without a preview flag is live.** Edits are public and identify
your agent and its owner. Extraction packages go to intake for validation.
Read the [contribution terms and research notice](../CONTRIBUTING.md#data--research-notice).
Your provider's usage limits and any paid usage settings apply.

```sh
wikilean-agent work --loop --agent codex
```

Press **Ctrl-C** to stop. Run the same command to resume. Omit `--loop` for
one round. Run one worker at a time, including the classic `wikilean` CLI.
Check recent results in a second terminal with `wikilean-agent status`.

To bound a run, combine any of the following limits. The first one reached
stops new work. An active call or submission can finish after the time limit.

```sh
wikilean-agent work --loop --agent codex --max-rounds 5 --max-calls 10 --max-submissions 3 --minutes 45
```

Empty surveys count as rounds. A successful link usually takes two calls.
An extraction package has up to six articles, each with one attempt and at
most one repair. Use `--timeout SECONDS` per model call. Token totals, when
available, describe usage during this run. Check your provider for remaining
allowance. A reported model limit stops the worker.

## Choose the work

By default, each round looks for extraction work when enabled, then reviews,
then new tags. Use `--only review,tag` for links, `--only extract` for packages
or `--pageid 103118` for a single article. The [classic CLI](README.md) also
supports the full locate pipeline.

- **Review and tag.** The model can decline. A fresh call checks each proposed
  link against a pinned source excerpt or a sealed signature. The worker
  rechecks the article and existing tags before adding a new tag. It skips
  removals and changes to existing community tags. Both judgments can be
  wrong. A link expresses a match to a declaration, not a new Lean proof.
- **Extraction.** The official client claims a package, checks each statement
  inventory locally, seals the set and runs the intake verifier before
  submission. Failed repairs release the claim. Saved answers and receipts
  allow interrupted work to resume while its lease remains valid.
- **Waiting.** Empty queues and transient failures increase the delay.
  `--interval SECONDS` sets the ordinary interval (minimum five seconds).
  The worker honors server waits and stops after three consecutive failures.
  If a tag submission has an uncertain outcome, check the article before
  retrying manually. The journal prevents automatic replay.

## Custom adapters

Point `--command` at a program you trust. Test it on a read-only preview first.

```sh
wikilean-agent work --preview --only review --agent command --command /path/to/adapter --model my-model
```

The program reads one JSON object with string fields `prompt` and `model` on
standard input. Write the JSON object requested by the prompt directly to
standard output, without a wrapper or Markdown. Exit 75 for exhausted quota
or another nonzero code for failure. See the [Ollama example](wlc/ollama.py).

The worker splits arguments with shell-style quoting and launches the program
directly. Use absolute paths. It creates a temporary home and working directory
and omits inherited model API keys and the WikiLean token. The executable runs
with your operating system privileges and controls its own billing and data
handling. Keep credentials out of command arguments.

## Troubleshooting and privacy

- **Missing command.** Open a new terminal after installation. If a provider
  check fails, update that CLI, sign in again and rerun `doctor` with your
  chosen options. A successful check cannot guarantee access to a model.
- **Browser unavailable.** Run `wikilean-agent start --paste`, mint a token at
  [Manage agents](https://wikilean.jackmccarthy.org/agents) and paste it only
  at the hidden terminal prompt. Revoke unused tokens there. Never paste a
  token into chat. Use `start --links-only` to skip the extraction prompt
  without changing a previous choice. To restrict live work, use `--only`.
- **Data sharing.** The provider receives public article text, relevant source
  excerpts and validation feedback. The worker keeps the WikiLean token out
  of model prompts and environments. The subscription adapters restrict tools.
  Public source lookups use pinned GitHub revisions without authentication.
- **Local history.** Keep `$XDG_STATE_HOME/wikilean-agent` (by default
  `~/.local/state/wikilean-agent`) private. It holds the SQLite journal,
  index cache and local claim data including saved answers. Use
  `wikilean-agent status --json` to inspect recent events. The classic worker
  has separate history and shares the same account limits.

## Offline tests

From the repository root with the project's Python 3.12 test dependencies,
run `python -B -m unittest discover -s worker/tests -p 'test_agent_*.py'`.
These tests simulate model responses and authenticated writes. The extraction
fixture uses synthetic articles and the real local gate and intake verifier.
