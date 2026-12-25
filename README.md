# Bank chat on a local model

[![hexlet-check](https://github.com/denbon05/llm-developer-project-455/actions/workflows/hexlet-check.yml/badge.svg)](https://github.com/denbon05/llm-developer-project-455/actions)
[![ci](https://github.com/denbon05/llm-developer-project-455/actions/workflows/ci.yml/badge.svg)](https://github.com/denbon05/llm-developer-project-455/actions/workflows/ci.yml)

A bank's support chat answers clients about their accounts, cards and operations, and prepares actions such as blocking a card for the client to confirm. It runs on a local model (Gemma 4 E4B on llama.cpp) with a cloud model (Gemini) as a fallback. Eval scenarios with a gate measure the model layer against the cloud baseline.

Clients write in Russian, so the chat answers in Russian.

## How it works

- `app/`: a planner turns a client's message into steps for domain agents (data, operations, knowledge base, actions, tickets), and an editor writes the reply from their reports.
- `inference/`: the pool of model providers with failover, and guided JSON for the local model.
- `actions/`: actions are prepared as confirmation cards; `pdp/` checks the client's rights, and `guardrail/` stops attacks before any model call.
- `stand.py`: the bank's mock services and the web chat.
- `evals/`: the eval scenarios and the gate thresholds; every labelled run is kept in `runs/`.

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Docker for Postgres with pgvector
- [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`) and a GGUF of the model; the measured one is Gemma 4 E4B, Q4_K_M
- tmux, if the services should start with one command
- optional: [LM Studio](https://lmstudio.ai/) or any server of OpenAI-compatible embeddings on port 1234, with EmbeddingGemma 300M (`lmstudio-community/embeddinggemma-300m-qat-GGUF` in LM Studio's search); without it the knowledge base search ranks articles by words instead of meaning

## Setup

```bash
git clone https://github.com/denbon05/llm-developer-project-455.git
cd llm-developer-project-455
make install                    # uv sync and requirements.txt
cp .env.example .env
make infra migrate seed         # Postgres in Docker, schema, demo data
```

Download the local model; git ignores `models/`. The URL names the repository's commit, not `main`: the file on `main` was uploaded four times, and the released version pins this one by its sha256:

```bash
mkdir -p models
curl -fL -o models/gemma-4-E4B-it-Q4_K_M.gguf \
  https://huggingface.co/lmstudio-community/gemma-4-E4B-it-GGUF/resolve/99210a71094c6aa8559f764e0cadedd7d89de94d/gemma-4-E4B-it-Q4_K_M.gguf
```

In `.env`, fill in the providers:

- `LLM_LOCAL_MODEL_PATH`: the path to the GGUF file, `models/gemma-4-E4B-it-Q4_K_M.gguf`;
- `LLM_LOCAL_MODEL`: the name the server gives the model, one per file (`gemma-4-e4b-it-q4_k_m`): a release records the file under it;
- `LLM_LOCAL_BASE_URL=http://127.0.0.1:8081/v1` and `LLM_LOCAL_STACK=llama.cpp` for `make llm`;
- `LLM_CLOUD_*`: an OpenAI-compatible cloud endpoint, its model and key;
- `LLM_PROVIDER_ORDER`: the providers to try, in order (`local,cloud`: the local model first, the cloud as fallback; or `local` alone);
- `ROUTING_MODE`: `prompt` sends complex questions to the cloud and the rest to the local model; `off` sends every question to the first provider in the order.

`.env.example` already has `LLM_PROVIDER_ORDER=local,cloud`, `ROUTING_MODE=prompt` and `ANONYMIZE_CLOUD=1`, the settings [v0.6 was accepted with](docs/acceptance.md).

## Run

```bash
make up      # the local model and five services in tmux session "bank"
make down    # stop them; the database keeps running
```

The web chat opens on http://127.0.0.1:8100. To run the services one by one, start each in its own terminal:

```bash
make llm         # llama-server on :8081, reasoning off
make stand       # mock bank and web chat, :8100
make api         # backend and orchestrator, BACKEND_PORT
make actions     # action server, :8220
make pdp         # rights checks, :9100
make guardrail   # attack filter, :8300
```

## Checks

```bash
make lint typecheck
uv run pytest tests/unit
make smoke G=8       # one group of the step checks; make help lists them
make gate            # every eval scenario on the running stack, compared with evals/thresholds.json
make scenarios       # multi-turn dialogs on the running stack
```

`make gate` and `make scenarios` call the real models: run them with one provider in `LLM_PROVIDER_ORDER` and `ROUTING_MODE=off` to measure that provider. `make hooks` makes `git push` run the gate first.

## Fine-tuning

The local model learns from the cloud model's calls:

```bash
LLM_PROVIDER_ORDER=cloud LLM_CAPTURE_DIR=data/finetune/capture make up
make dataset    # replay with every model call captured, plus the cloud model's synthetic data: paid calls
```

`data/finetune/dataset.jsonl` is the training set. `heldout.jsonl` keeps out the golden set (the eval scenarios) and every record that repeats one of its messages. Train on Kaggle with [training/lora_kaggle.ipynb](training/lora_kaggle.ipynb) (its first cell says how to set it up): it uploads the GGUF to a Hugging Face model repo. `uv run python -m scripts.build_dataset --eval-paraphrases` replays the held-out paraphrases of the golden messages on the running stack: run it on the local model before and after fine-tuning.

To run the fine-tuned model, download it from its private Hugging Face repo (with a token that can read it) and point `LLM_LOCAL_MODEL_PATH` in `.env` at it:

```bash
hf download denbon05/bank-chat-gemma-4-E4B-it-GGUF bank-chat-gemma-4-E4B-it-Q4_K_M.gguf --revision v1 --local-dir models
```

## Documentation

- [docs/specs](docs/specs/README.md): the decisions behind each part, written for coding agents.
- [docs/README.md](docs/README.md): the original template's notes.

<details>
<summary>Hexlet project checks</summary>

This is a project of the [Hexlet](https://ru.hexlet.io/programs/llm-developer) LLM developer program. Its tests run on every commit from `.github/workflows/hexlet-check.yml`: don't delete or rename that file or the repository.

</details>
