# Releases and rollback

A release pins what the model layer answers with: the GGUF file (sha256 and source revision), the launch flags, the code and prompts (git rev and tag), and the eval run that proves this combination passes the gate. `scripts/release.py` writes it to `versions.json`, commits it together with the run directory, and tags the commit.

## Release

- `check_last_run_for_release()` (template name `run_is_green_and_current`): `runs/last` must be readable, taken at HEAD on committed code (the runner writes `<rev>-dirty` otherwise), carry `outcome_pass`, and pass `evals.gate.check_thresholds`. Each refusal names the next command.
- `compute_file_sha256()` (template name `sha256_of`): `hashlib.file_digest`, which reads in chunks.
- A local release needs a run in which the local model answered (`describe_local_run_problem`), and the run's `inference.server_model_file` must be the released file, paths resolved from the repository root. Without that check a release can borrow the proof of another file.
- A run without a label is a draft that git ignores (`runs/*_run/`), so the release refuses it: its commit couldn't include the run. `make eval LABEL=<label>`.
- `versions.json` keys models by `LLM_LOCAL_MODEL`, and a release refuses a different file under a key that is already released. One alias per file: `gemma-4-e4b-it-q4_k_m` (base) and `bank-chat-gemma-4-e4b-it-q4_k_m` (fine-tuned). The alias names the file. A stable role name for clients comes with the LiteLLM Router.
- `--model-source hf://<repo>@<revision>` goes into the model record. Nothing reads it yet. The base pins `lmstudio-community/gemma-4-E4B-it-GGUF` at commit `99210a71094c`: the Q4_K_M file on `main` was uploaded four times, and ours (sha256 `0ffb122c8b69`) is the last one. The fine-tuned model pins the tag `v1` of `denbon05/bank-chat-gemma-4-E4B-it-GGUF` (commit `762150ce9489`).
- Order: commit the code, `make eval LABEL=...`, then release right away. The release commit moves HEAD, so the next release needs a new run.

## Serving

- `make llm` serves a candidate before its release, from `.env`. Exported `LLM_LOCAL_MODEL` and `LLM_LOCAL_MODEL_PATH` win over `.env` (`export -p` is saved before `.env` is sourced), and `scripts/up.sh` passes both to the tmux panes.
- `scripts/launch_local.py` serves a released version: file and flags from `versions.json`, `.env` for the stack, context and port. It waits for `/v1/models`, runs `check_version` with `--check`, then stays in the foreground with the server. A failed check stops the server.
- Proving runs use `LLM_PROVIDER_ORDER=local`, so that no answer in them comes from the cloud.

## Verify

- `make verify` (`scripts/check_version.py`) checks the sha256, that `/v1/models` serves the alias, the server settings, the smoke evals, and `llm_calls.model_version` of the last call.
- Server settings: `read_llama_server_settings` in `evals/run_evals.py` reads `/props` and `/apply-template`. Every run writes them into its manifest, and verify compares the live ones with the release run's: build, model file, context, chat template hash, rendered prompt hash, LoRA adapters, sampling defaults.
- The rendered prompt is where `--reasoning` shows: with reasoning on, Gemma 4's template adds a system turn with `<|think|>` (checked on llama.cpp b12774). `/props` is the same with reasoning on and off.
- A llama.cpp upgrade fails verify, because the build differs: it needs a new release. Flags that change nothing the server reports, such as the thread count, pass unseen.

## Rollback

- `scripts/rollback.py` switches `current` and commits `versions.json`. The confirmation is `launch_local --check` after the restart.
- The course rolls back to v0.1. The drill swapped the file of v0.3, so it rolled back to v0.2, the version before it. Steps and results are in `docs/versions.md`.

## Runs

- v0.1 `2026-12-18_1405_v0.1-cloud`, v0.2 `2026-12-18_1449_v0.2-base`, v0.3 `2026-12-18_1523_v0.3-finetuned`: each 16/16, committed by its release. `2026-12-18_1445_v0.2-base` repeats v0.2 on the same commit.
- Labelled runs stay in git, red ones included (step 11 compares them). Drafts `runs/*_run/` don't.

## Known issues

- `rollback.py` runs its smoke evals before the restart, so they reach the server of the version being rolled back from (`# POST-QA:` there).
- A rollback switches only the model and its flags. Code and prompts stay at HEAD (`# POST-QA:` there).
- `make verify` doesn't compare the prompts, code and schemas the stack runs with the release run's `layer` hashes in its manifest. Goes with the rollback of code and prompts.
- `make verify` runs the smoke evals after a failed check (`# POST-QA:` in `scripts/check_version.py`).
- A release makes its version `current` whatever its status, so a candidate is what `launch_local` serves until a rollback.
- A local release rewrites its model's whole record: without `--model-source` the source becomes empty. v0.5 lost the base model's source this way; v0.6 restored it.
- `release.py` doesn't refuse a version that is already released: it overwrites the record and commits, and `git tag` then fails on the existing tag.
- The proving run's file is compared by path. A file replaced at the same path between the run and the release passes, and the release pins the replaced file's sha256, so verify passes too.
