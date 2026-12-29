# Research Lab

English · [Русский](README.md) · [MIT](LICENSE)

[Navigation guide and benchmark (Russian)](docs/navigation.md) · Run `guide` without a query at the start of each agent session. For read-only tasks use `--read-only guide`. Upgrade all clients first. Migration backs up the journal and changes its SQLite compatibility marker so legacy writers stop. Events and exports stay intact. Use `check-index` to verify the generated pages.

**Give the next AI session a record of what failed, why it failed, and what would justify trying again.** Research Lab keeps a searchable experiment journal in the Git repository where the work happens. Codex, Claude Code and DeepSeek Harness (DSH) can pick up the same investigation.

Imagine a search engine that treats the Russian letters *е* and *ё* as interchangeable. It finds more documents in a pilot. On harder examples, it confuses *все* (“everyone”) with *всё* (“everything”). When a later session suggests “normalizing spelling,” the journal helps the assistant recover both results before running another test.

[Sample report](docs/example.html) · [Skill](distribution/research-lab/SKILL.md) · [Protocol](docs/protocol.md) · [Test notes](docs/checks.md)

[Multi-project upgrades](distribution/research-lab/references/rollout.md) rebuild local navigation on request in selected or all available projects. The coordinator assigns a separate subagent per stale journal, verifies backups and collects private reports. Install the shared engine first.

[Research Lab Critic](distribution/research-lab/references/critic.md) is an optional, owner-requested review of the tool itself. The coordinator can collect feedback from experienced agents and fresh reviewers across selected or all available local projects, then compare repeat trials. Feedback requests always go to verified forks of existing Codex chats. The coordinator archives verified temporary chats after saving the reports outside Git. Messaging requires a compatible client and explicit permission.

## Upgrade

Navigation layout v2 surfaces dated decisions on the first page. Use `guide "topic" --decisions`, then `show ID --current` for full fields without event history. Each successful write through `project.py` refreshes the local Markdown map. If that step fails, the events are saved. Resolve the warning and run `guide` without resubmitting the records. At the end of your session, `finish` runs sync, index validation, journal verification and reporting in order. Upgrade all clients sharing one folder before rebuilding it. Older engines may reject layout v2.

Run `git pull --ff-only` in the existing checkout. For an installer-managed setup, run `python install.py --dry-run` and then `python install.py` with your original client selection. The installer backs up the previous release’s unchanged rules and preserves manual edits. Start a new session.

The first `guide` on an older project backs up its local journal and builds the new navigation. Use `python project.py "PROJECT_ROOT" update` to force a rebuild or `python project.py "PROJECT_ROOT" --read-only guide` to skip changes. Backups under `.research/backups/` stay local.

## Install

Use Python 3.11 or newer with SQLite and Git. No package installation, API key or server is required for the journal. The installer and examples below use `python`. Substitute `python3` if needed. The CLI, generated reports, bundled skill and detailed reference documents are primarily in Russian.

```sh
git clone https://github.com/00-Kane/research-lab.git
cd research-lab
python install.py --dry-run
python install.py
```

Start a new session in **your own project**. Try asking “Compare both search methods on the same examples. Check what we already tried and keep the counterexamples.” In a later session ask “What failed last time, and what would have to change to justify a retry?”

The assistant follows an instruction to use the skill for agreed plans, comparisons and significant findings. Ordinary discussion and routine checks with no new evidence are skipped. There is no background process monitoring your commands. The assistant may miss a trigger.

### What the installer changes

By default it connects all three clients in their standard user directories. Choose specific clients with `python install.py --clients codex claude` or `python install.py --clients dsh`.

| Client | Instructions under your home directory | Linked skill |
|---|---|---|
| Codex | `.codex/AGENTS.md` | `.agents/skills/research-lab` |
| Claude Code | `.claude/CLAUDE.md` | `.claude/skills/research-lab` |
| DSH | `.dsh/AGENTS.md` | `.agents/skills/research-lab` |

Each file gets a marked block. The links point to one [skill directory](distribution/research-lab) in this checkout. Keep the checkout in place. The installer uses Windows PowerShell to create NTFS junctions on Windows and symlinks on other platforms. Testing was on Windows. For nonstandard client paths, use the [manual instructions](docs/setup.md) as a reference.

- Backups of existing nonempty instructions go to `~/.research-lab/install-backups/`. Keep these private.
- Running the installer again leaves matching rules in place. Conflicting links or manually edited rules require review.
- Before moving the checkout, run `python install.py --uninstall`. Use `--dry-run` to preview or `--clients` to select clients. Uninstalling leaves project journals intact.

## Try it without an assistant

Open `docs/example.html` locally or run `python demo.py --open`. The demo uses synthetic examples in its own folder. It compares correct matches out of six labelled pairs.

| Check | Baseline | Candidate | Interpretation |
|---|---:|---:|---|
| Simple examples | 2/6 | 6/6 | A promising pilot |
| Ambiguous words | 5/6 | 2/6 | The broad rule creates false matches |
| Dictionary-based rule on a different set | 3/6 | 6/6 | Both the method and the data changed. The cause is still uncertain. |

To start a journal inside an existing project, replace `/path/to/project` with its Git root. Run these commands from the Research Lab checkout.

Keep one journal in the project. Never create a repository just for the journal. For an independent folder outside Git or fully ignored and untracked by its parent repository, use `init --standalone` in the first command. Subsequent commands work unchanged.

```sh
python project.py "/path/to/project" init search "Improve search without new false matches"
python project.py "/path/to/project" guide
python project.py "/path/to/project" guide "normalization"
python project.py "/path/to/project" verify
python project.py "/path/to/project" report
```

On subsequent visits, start with `guide`. For a new clone with a portable journal, use `init` without an ID or goal first. Use `show ID --current` for details and `show ID` for history. To record a finding, follow the [JSON example in the skill](distribution/research-lab/SKILL.md). Check a batch with `-a alex add notes.json --dry-run`, repeat without `--dry-run` to save it, then run `finish` without `-a`.

For a standalone journal, `Lab.cmd` on Windows or `python lab.py --help` provides a separate workflow. Its default database is `.lab/lab.sqlite` under the working directory. Use `project.py` for the per-repository workflow described above.

## How the journal helps

- **A renamed attempt.** Keep a stable `method` across titles. A matching past failure can prompt a review. The journal also checks previous plans for matching data and at least two of the baseline, conditions and metric. Search for synonyms and inspect the earlier evidence. Changing every identifier and description can defeat the checks.
- **A changing dataset.** Declare inputs with `--input` when attaching a measurement script. The runner uses the saved inputs. Only run trusted scripts. They execute with your permissions.
- **Mixed results.** Require gains across multiple groups. Missing results and crashes stay distinct from measured regressions.
- **Disagreement.** An independent repeat can use `replicate_of`. Conflicting results flag the dispute and block acceptance until it is resolved.

## Design influences

| Project | Idea we used | How it appears here |
|---|---|---|
| [Agent-Native Research Artifact](https://github.com/ARA-Labs/Agent-Native-Research-Artifact) | Connect claims to evidence and falsifiers | Trace a conclusion back to a trial and its counterexamples |
| [Arbor](https://github.com/RUC-NLPIR/Arbor) | Keep related attempts and resume from a checkpoint | Find a rejected approach, its parent and the next open question |
| [autoresearch](https://github.com/karpathy/autoresearch) | Fix an evaluation and budget before changing the candidate | Compare paired results, distinguish crashes and support qualitative criteria |

Research Lab combines these ideas to help a person decide whether another experiment is worth running. We reviewed [specific source snapshots](docs/sources.md). We did not run a competitive benchmark against those projects.

## Preliminary results

- An internal blind comparison of **two in-house prototypes** covered 13 scenarios. A scored 97.5/100, B scored 95/100. A became the base for its handling of conflicting replications. B contributed ideas for input snapshots, multiple evaluation groups and handling crashes. The combined release was not scored on that scale. One AI evaluator from the same model family assessed both prototypes.
- In `python compare.py`, the journal rejected six predefined invalid operations. A plain TSV file without validation accepted all six. Manual and scripted verdicts agreed on three valid numerical experiments.
- One project imported 33 historical records from 19 documents. Reopening added no duplicates. A reworded plan using the same previously unsuccessful method required an explanation. The original project data stays outside this repository.

Run `python -X utf8 -m unittest discover -v` to reproduce the automated checks. We have not measured long-term time savings, duplicate detection recall or decision quality.

## Data and privacy

Each project keeps a separate `.research/` directory. Review the files before committing. The portable files are `.gitignore`, `README.md` and `knowledge.json`. Only findings explicitly marked `"visibility":"project"` enter the summary. The full SQLite journal, attachments and HTML stay local by default. Back these up separately if you need the complete history.

`sync` updates local files without committing or pushing them. The journal itself works offline. Your AI client may send context to its provider. Follow your project's data handling rules.

[MIT License](LICENSE) · [Implementation notes](docs/design.md) · [Evidence and limitations](docs/checks.md)
