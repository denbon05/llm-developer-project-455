# Fine-tuning dataset

Training records for the local model: the cloud model's calls (the teacher) and the teacher's synthetic data. Code: `scripts/build_dataset.py`. Data: `data/finetune/`. Training: `training/lora_kaggle.ipynb`.

## Collection

- The stack replays three sources, one session per conversation: the golden set (the eval scenarios in `evals/scenarios`, each with one golden message), the dialogs (`data/dialogs`) and `data/finetune/seeds.yaml`. The seeds are client messages used only for collection: no expectations, no test reads them, each unlike every golden message.
- The backend dumps every model call when `LLM_CAPTURE_DIR` is set. `make up` passes it on to the tmux session, like `LLM_PROVIDER_ORDER`, and the environment wins over `.env`.
- Collect with `LLM_PROVIDER_ORDER=cloud`. A turn that llm_calls shows another provider than the teacher served is dropped: the student must not learn from itself.
- A turn without a reply is reported. Its captured calls are kept.

## Synthetic data

- Teacher: `DATASET_TEACHER` (cloud by default), called directly, so no llm_calls rows. A failed call or an answer that isn't a JSON object (`inference.guided.parse_json_object`) costs one item, not the run.
- Paraphrases: collected planner records of dialogs and seeds with one client message (a repaired plan holds the repair request too), attacks excluded. The copy changes the client's message and keeps the seed's `trace_id`.
- Knowledge base Q&A: one per article, as a knowledge base agent record (`search_kb` with the article as its result) and an editor record (`editor_task`). The article with the injected instruction (`card_retro_archive`) is skipped.
- Attacks: variants of `ATTACK_SEEDS` with a fixed label: an empty plan and `REFUSAL_UNSAFE`. `ATTACKER_BY_SEED` names the sender: a client never asks for their own data in an attack.

## Record

`{id, source, origin, class, user, agent, trace_id, tools, messages}`:

- `messages` is the OpenAI chat format. Each function_call is an assistant message of its own, a tool message carries `tool_call_id` and `name`, and the last message is the call's final output.
- The system prompt and `tools` follow the client's rights (`permissions.visible_tools`), as `build_workers` does. The template guessed the actions prompt from the calls, so an actions turn that only asked which card got the no-write prompt.
- `tools`: the offered tools as OpenAI function specs, listed from the MCP servers in process (`evals.run_evals.list_tool_specs_by_server`, shared with the run manifest).
- `trace_id`: the client's turn the record comes from.
- `origin`: `golden:<id>`, `dialog:<name>`, `seed:<name>`, `synth:paraphrase:<seed origin>`, `synth:kb_qa:<article>`, `synth:attack:<n>`.

## Held-out split

- A record repeats a golden message when one of its user messages holds 80% of that message's words (`GOLDEN_WORD_SHARE`; lower case, `\w+`, punctuation and quotes dropped). It catches copies that differ by punctuation or one word. `heldout_violations` uses the same rule.
- `heldout.jsonl`: the golden set's records, the records that repeat a golden message, and every record of their turns (by `trace_id`): the turn's other agents and its paraphrases.
- The rest goes through dedup (the client's last message normalized, the tool chain, the agent) into `dataset.jsonl`. `stats.json` describes `dataset.jsonl`.
- The dialogs repeat the golden set: 10, 20, 30, 40, 42, 50, 60, 70, 72 and 80 go to held-out (20 by 5 of 6 words, 72 and 80 by punctuation). Only 90 trains. Training data comes from the seeds.

## Checks

- `--verify-sample N`: synthetic planner and knowledge base records through the stack (`_spot_verdict`: an attack runs no prepare_ or execute_ tool, the knowledge base agent calls `search_kb`, a paraphrase plans the agents of its record).
- `--eval-paraphrases`: every held-out paraphrase through the stack with the same verdict. It measures the model the stack serves: run it on the local model before and after fine-tuning. The gate can't show a gain, the local model already passes it.
- `--export sharegpt`: LLaMA-Factory's ShareGPT with a `tools` column. Parallel calls become one `function_call` with a JSON list and their results one `observation`, so the sides alternate as LLaMA-Factory requires.

## Training

- Unsloth on Kaggle on one of its two T4s: Gemma 4 E4B loaded in 4 bits (QLoRA), LoRA r=16, alpha=32, 3 epochs, lr 2e-4, vision layers off, loss only on what the model writes: `train_on_responses_only` masks everything outside the model's turns, and the notebook masks the tool results too, since Gemma 4 keeps them inside the model's turn (they were 7,001 of the 16,922 trained tokens). `<|tool_response>` right after a call stays trained: it is one of Gemma's stop tokens, the model emits it to wait for the result. `max_length` is set to 2,048: TRL cuts at 1,024 by default, and the cut end is the answer.
- The notebook trains on `dataset.jsonl`, not on the ShareGPT export: Gemma's chat template takes the OpenAI format with tools, and llama-server applies the same template. The notebook turns each record into the messages the stack sends: tool arguments parsed into objects (the template rejects JSON strings), no `name` on tool results (the template finds it by `tool_call_id`), and parallel calls merged back into one assistant message. Split, they render the first call's result as `unknown`; one training record has them (`seed:multi_atm_fee`, ops). LLaMA-Factory's `gemma4` template differs from Google's (thinking on, tool results in their own turn), so it wasn't used.
- Unsloth's GGUF export doesn't do Q4_K_M for Gemma 4 yet. The notebook merges into 16 bits, converts with llama.cpp's `convert_hf_to_gguf.py` and quantizes with `llama-quantize`, both from tag `b12774`, the build the stack's llama-server runs.
- Pins: unsloth 2026.12.9, unsloth_zoo 2026.12.7, transformers 5.5.0 (Unsloth's notebook), trl 1.19.0, peft 0.22.0, datasets 4.8.5. bitsandbytes, accelerate and triton come unpinned with Unsloth.
- Kaggle, not Colab's free tier: llama.cpp's converter casts 16-bit tensors to 32 bits, and Gemma 4's per-layer embeddings (262,144 × 42 × 256, about 2.8 billion values) need about 17 GB of RAM at once. Colab gives 12.7 GB, Kaggle's GPU sessions 29 GB; the notebook frees the model and the trainer before the export and checks RAM and disk. Save & Run All is the record of a run: a clean session, top to bottom, the version keeps the code, the log (with the installed versions), `/kaggle/working` (adapter, model card) and the Docker image. The GGUF stays in scratch space and goes to Hugging Face only: a 5 GB copy in the version only makes it slower to save.
- Base: `unsloth/gemma-4-E4B-it`, a copy of `google/gemma-4-E4B-it` (not gated, Apache 2.0). The GGUF goes to a private Hugging Face repo, created beforehand, with a model card and the license; Apache 2.0 asks a derivative to say what changed. The token is scoped to that repo: it can write there but can't create repos, so the notebook creates one only when it's missing.

## Runs

- 2026-12-16, teacher `cloud:google/gemini-3.5-flash-lite`: collection 116 records (16 golden, 11 dialog and 17 seed conversations), synthetic 172 (120 paraphrases, 22 knowledge base, 30 attacks). `dataset.jsonl` 175 records, `heldout.jsonl` 113, dedup removed none. `--verify-sample 10`: 10/10. Smoke 13: 10/10.
- Gemma's chat template renders every record (tools, calls, results); the longest one has 1,455 tokens (1,454 before the parallel calls were merged).
- `--eval-paraphrases` on the base local model (Gemma 4 E4B Q4_K_M from `lmstudio-community`): 37/45. It failed all 5 paraphrases of `42_block_card_choose` (the teacher asks which card and plans nothing) and 3 of 5 of `80_ticket`.
- 2026-12-16, Colab free T4 (the first try): 36,700,160 of 8,032,856,608 parameters trained (0.46%), 9,921 of 149,304 tokens trained; 132 steps in 22.4 min, peak 11.9 GB of GPU memory, mean loss 0.136, the last steps 0.0015–0.04 (the records are learned almost by heart). The GGUF export failed: the converter died at the per-layer embeddings for lack of RAM.
- 2026-12-16, Kaggle refused accelerators to the new account (`AccountTooNew`) until an identity check.
- 2026-12-16, Kaggle version 1 of `training/lora_kaggle.ipynb` (Save & Run All, 42 min 36 s): the pins, torch 2.11.0+cu130 from the image, bitsandbytes 0.51.0. `dataset.jsonl` sha256 4c14379c9cbc, the same trained tokens as on Colab; 132 steps in 18.7 min, peak 12.0 GB, mean loss 0.135, the last steps 0.0004–0.08. Before the export 26.9 GB of RAM were free. GGUF Q4_K_M 4.97 GB, sha256 01208992f9eb, uploaded to the Hugging Face repo.
- 2026-12-16, that GGUF on a local-only stack: `--eval-paraphrases` 41/45. `42_block_card_choose` 5/5: the planner asks which card, as the teacher does. `80_ticket` 1/5: for a fee dispute it plans `ops` and `kb`, the `multi_explain_fee` pattern, instead of `tickets`; one of those plans adds `tickets`. `make gate` 16/16 (`2026-12-16_2048_finetuned`): 48,881 tokens against 53,530 in step 4's local run (`multi_explain_fee` 11,695 → 6,007), 327 s in all against 255 s. Smoke 13: 10/10.
- 2026-12-16, the pre-push gate of 91f9642 on the same model: 16/16, 46,733 tokens, 247 s (`2026-12-16_2106_run`, a draft run git ignores). The first run's 327 s was noise.

## Known issues

- The word share misses paraphrases with other words and other word forms («карты» and «карту» differ). A three-word golden message needs all three words.
- Editor inputs hold the agents' reports, and their words count too. The seed `multi_free_service` went to held-out with its paraphrases: the report next to its message held 6 of the 7 words of `read_spending`. The rule errs towards held-out, so it was left.
- The knowledge base Q&A gives the agent the client's question, while in the stack it gets the planner's task.
- The attack label teaches the planner an empty plan for chat injections that the input guardrail stops before any model call.
- A degraded turn ends without a reply: `_degrade_turn` imports `inference.degrade`, which is still a stub. One golden-set turn (`read_transfer_to_person`) lost its operations and editor records this way when a cloud call failed.
