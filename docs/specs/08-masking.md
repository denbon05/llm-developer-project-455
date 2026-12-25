# Personal data masking

Requests to the cloud carry placeholders instead of the client's data, and the cloud's answer gets the values back before a tool runs or the client reads it (`inference/anonymizer.py`). The local model is inside the perimeter and sees the data as is.

## Masking

- `Pseudonymizer`: one per cloud request. `value_by_placeholder` lives in memory for that request only and never goes to the cloud or the log. Placeholders are `[EMAIL_1]`, `[ACCOUNT_1]`, `[PHONE_1]`, `[NAME_1]`; the same value gets the same placeholder within a request. The brackets keep `[NAME_1]` from matching inside `[NAME_11]`.
- Order matters: email (a phone can sit inside an address), account (16 of its 20 digits would read as a card), card, phone, names.
- Phones, two patterns. `PHONE_WITH_COUNTRY_CODE`: `+7`, `7` or `8` and ten digits, in any split without dots after an opening bracket, otherwise in a usual one. `MOBILE_PHONE`, after it: ten digits that start with 9. Usual splits end in 123-45-67, 123.45.67 or 12-34-567, so amounts split by thousands («79 161 234 567 ₽») and an amount before a date («900 000 01.10.26») stay. An order number of ten digits that starts with 9 is masked too: the answer gets it back, while a leaked phone can't be taken back.
- The contacts tool must accept every form that gets masked: the model sees `[PHONE_1]` and can't repair the number. When `normalize_phone` refused ten digits, the model made up another phone for the card, so it adds the 7 to a mobile number itself (`test_contacts_tool_takes_every_masked_phone`).
- A full card number (four groups of four, one separator or none) becomes `•NNNN` and stays so: the action tools take the last four (`normalize_mask`), and PCI DSS 3.4.1 allows showing them. The mask `•4417` itself is not personal data and stays.
- Names, three rules: a full name with a patronymic (surname on either side), a name with an initial («Ивану К.» in the mock transactions), and the client dictionary from `store.clients_all_names()`, read on every cloud request. A dictionary name loses its final «а/я/й/ь» (names over three letters), then up to three letters may follow, case ignored: «Анна» matches «Анне» and «анну», «аннулировать» stays. The rules and the phone and account formats are Russian: `# I18N:`.
- `Pseudonymizer.mask_messages` returns copies: `content` (a string or text parts) and `tool_calls[].function.arguments` are masked. System prompts and tool results are messages too. The template's module-level `mask_messages` became this method: nothing imports it.
- `mask_text(text)` at module level is what smoke 10 and `evals.pii_check` import. It reads the names from the database, so both need Postgres.

## The wrapper

- `MaskedAsyncOpenAI(client, *, load_client_names=...)`: `chat.completions.create` masks `messages`, logs `cloud_request_masked` with the placeholders (never the values), calls the wrapped client, then restores `content` and the function tool-call arguments of every choice.
- The wrapper passes on only `base_url` of the wrapped client, which the Agents SDK and smoke 11 read. Any other attribute raises `AttributeError`: a pass-through `__getattr__` would send a call past `chat.completions`, such as `client.responses` after a switch to `OpenAIResponsesModel`, unmasked and without an error.
- `with_options` returns a masked client: the Agents SDK calls it to turn off retries when its own retry policy is on.
- Why restore: the action tools need real values. In `action_update_email` a one-way mask would send `email="[EMAIL]"`, which `normalize_email` refuses, and a reply with the client's own contacts would show placeholders. The course's data-protection lesson does the same: code puts the client's name back after the model's answer.
- `setup_model_providers` wraps the provider named `cloud` unless `ANONYMIZE_CLOUD=0`; unset means on. `ANONYMIZE_LOG=1` adds one `cloud_message_masked` line per masked message, cut at `DEBUG_TEXT_MAX_CHARS`. `scripts/up.sh` passes both variables to the panes, and warns that a running session keeps its settings: `make down` first.
- When the names can't be loaded, the request raises before anything leaves. The error is not an `APIError`, so there is no failover: the turn fails.

## Measuring

- `evals/pii_cases.json`, 27 cases. The format comes from the step (`cases` of `id`, `text`, `must_mask`, `must_keep`), and smoke 10 reads the file by this path. Besides the five kinds of data, the cases hold records simple rules miss (phones without a country code, with dots or non-breaking spaces, an upper-case email, a JSON tool result) and text that must stay (the card mask, amounts, also ones as long as a phone, dates, order numbers, ids, «аннулировать»).
- The rules are deterministic, so this is a test: every case must pass (post-QA backlog item 20). A NER model may make part of it an eval.
- `uv run python -m evals.pii_check`: recall 27/27, precision 27/27 (2026-12-25). Smoke 10: 5/5.
- Unit tests: `tests/unit/test_anonymizer.py` runs an agent through the wrapper against an echo server, which gets placeholders while the tool and the final answer get the values; it also checks that `with_options` stays masked and other client APIs aren't reachable. `test_only_the_cloud_gets_masked_requests` in `test_providers.py` checks the wiring.

## Results

- Live, `local,cloud`, `prompt`, `ANONYMIZE_LOG=1`, as anna: «Проверь мои контакты и карты: всё ли у меня актуально, и что посоветуешь улучшить, если сравнить обе карты?» went to the cloud (planner, data, kb, editor). The `get_my_contacts` result left as `[NAME_1]`, `[PHONE_1]`, `[EMAIL_1]`, the editor got the data agent's report masked again, and the reply carried the real phone and email. No `error` event.
- `runs/2026-12-20_1156_cloud-masked` (`cloud,local`, routing off, masking on): 19/19, tool_hit_rate 1.0, 52 cloud calls, the same as the cloud baseline without masking (`runs/2026-12-19_1101_cloud-baseline`). Only a cloud-first run sends `action_update_email` to the cloud: it reached `pending_confirmation` with the real address.
- Released as v0.5, stable: `runs/2026-12-20_1256_v0.5-hybrid` (`local,cloud`, `prompt`, masking on), 19/19, `routing_accuracy` 0.89, 44 local and 12 cloud calls. See `docs/versions.md`.

## Known issues

- Names outside the dictionary leak: a third party's bare first name («Посмотри мой последний перевод Абалбеку», «Ивану»), diminutives («Аннушка»). Post-QA: a NER model (backlog item 28). A leaking case can't go into `pii_cases.json`: smoke 10 would turn red.
- Phones that leak: foreign ones, landlines without a country code («495 123-45-67») or with a longer area code and no brackets («8 4012 12-34-56») or with dots after them («8 (4012) 12.34.56»), and unusual splits («8 916 12-345-67»).
- Two kinds of text read as a phone: a card mask that starts with 7 or 8 with a seven-digit amount written together right after it («•8902 3000000 ₽»), and a 7 or 8 before a bracket with ten digits («операций 8 (2026-10-10 12:30)»). Nothing leaks and the answer gets the text back, but the cloud doesn't see it.
- A phone next to a full card number with only spaces between them reads as an account number: some of its digits leak. With a comma or a word between them both are masked.
- The example number in the contacts tool's errors («+7 900 123-45-67») reaches the cloud as a placeholder too, so the model can't read the format from it.
- The dictionary holds every client's name. With many clients, names that are also words (Вера, Надежда) get masked in ordinary text. Post-QA: mask the session client's own values instead.
- `FULL_NAME` takes a capitalized word right before «Имя Отчество» as a surname: in «Здравствуйте Иван Сергеевич» the greeting is masked too. The answer gets it back, but the cloud doesn't see it.
- A placeholder the model changes (`[EMAIL 1]`) is not restored: the client sees it, or the tool refuses the value. Not seen in the runs. The model may also write around one: for «мои переводы Борису нр тел +7 (916) 555-0198» a routed turn's task came back as «по номеру телефона ••••-•+7 (916) 555-0198». The masking writes one bullet and four digits, so the bullets are the model's.
- Names in tool-call arguments with `\u`-escaped Cyrillic are invisible to the patterns. Gemini escapes, but it writes only placeholders; the local model writes raw Cyrillic (checked 2026-12-20).
- Telemetry is not masked: `tool_calls.args` and the debug logs keep the values. They stay inside the perimeter; the developer chose not to mask them.
- `scripts/build_dataset.py` calls the teacher model over HTTP, past the wrapper: it sends mock dialogs only.
- An eval run's manifest records the runner's `LLM_PROVIDER_ORDER` and `ROUTING_MODE`, but the turns go through the running backend with its own. Start the stack with the same exported variables as the run.
