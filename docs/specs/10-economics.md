# Cost and break-even

What a dialog costs on the cloud, on the local model and in the hybrid, and from what monthly volume the local stack is cheaper than the cloud. `scripts/tco.py` computes it, `scripts/metrics_report.py` reports what `llm_calls` recorded, `docs/economics.md` holds the numbers and the conclusion.

## Inputs

All in ₽ until the move to English (`# I18N:` at each price), converted at the Central Bank of Russia rate of 19.12.2026, in force on 20.12: USD 83.4458 ₽, PLN 20.1278 ₽.

- Cloud: Vertex AI `gemini-3.5-flash-lite`, global endpoint, standard tier: $0.30 input and $2.50 output per 1M tokens, so 25.03 ₽ and 208.61 ₽. Our key is Vertex, not AI Studio, whose prices differ. They go in `LLM_CLOUD_PRICE_IN_RUB_PER_1M` / `LLM_CLOUD_PRICE_OUT_RUB_PER_1M` in `.env` and `.env.example`.
- Hardware: the MacBook Air 15" M4, 24 GB, that runs the stack, bought for 5000 zł (100,639 ₽), amortized over 4 years.
- Tariff: Tauron G11, 2026, marginal price only: energy 0.4769 + variable network 0.2464 + quality 0.0332 + OZE 0.0073 + cogeneration 0.0030 = 0.7668 zł net, 0.9432 zł with 23% VAT, 18.98 ₽ per kWh. The monthly fixed fees stay out: the household pays them with or without the server. VAT stays in: a bank mostly can't reclaim it.
- Power of the whole stack, from the battery telemetry's accumulators (`AccumulatedSystemPowerIn` / `SystemPowerInAccumulatorCount`, one sample a second; `SystemPowerIn` alone refreshes once a minute): idle with the stack up 7.98 W, under load 31.33 W during `runs/2026-12-20_1744_local-power`.
- Extra energy per token: 23.35 W more under load × 314.8 s of that run / 70,575 tokens = 28.9 Wh per 1M tokens, 0.55 ₽ per 1M.
- People: no salary or time share is guessed. People on both setups cancel out; the report gives the budget for the extra people time only the local stack needs: the cloud's monthly cost minus the local one. `--staff-monthly` adds a known cost.
- Volume: 40,000 dialogs a month, an assumption; the bank has no traffic of its own yet.
- A dialog is 3 turns, our assumption: an eval scenario is one client message, a real dialog has several. Per turn from v0.6's proving run `runs/2026-12-20_1533_v0.6-hybrid`: 65,303 tokens in 55 calls (44 local) over 19 scenarios, so 1187 tokens per call and 2.89 calls per turn, 8.68 calls per dialog; local share 0.8.

## Cost model

T is the month's tokens in millions (dialogs × tokens per call × calls per dialog / 1e6).

- Cloud: T × (0.8 × input price + 0.2 × output price), 61.75 ₽ per 1M with our prices. The split is fixed; `docs/economics.md` shows the real one from `llm_calls` next to it.
- Local fixed per month: hardware / (years × 12) + `--power-w` / 1000 × 720 h × `--kwh-price` + `--staff-monthly`. `--power-w` is the idle power: the machine is on all month.
- Local variable: T × `--local-rub-per-1m`, the extra energy under load. The template's `LLM_LOCAL_RUB_PER_1M=2` also covers electricity and amortization, which the fixed part already counts.
- Hybrid: variable = T × (share × local price + (1 − share) × cloud price), fixed = local fixed × share, the template's cost model.
- Break-even: local fixed / (cloud per dialog − local variable per dialog), in dialogs a month. When the difference is zero or less the local stack never pays off, and the line says so.
- Output: a markdown table with fixed, variable and total per month and ₽ per dialog for the three configurations, then the break-even line. Monthly sums in whole rubles without a thousands separator (smoke 12 looks for `3940` and `4260` as substrings); ₽ per dialog with three decimals.

## Scripts

- `tco.py` adds `--local-rub-per-1m` (default `LLM_LOCAL_RUB_PER_1M`) and `--staff-monthly` (default 0). `.env` keeps `LLM_LOCAL_RUB_PER_1M=2`: smoke 12 reads it and expects local 4260 ₽.
- `tco.py` reads `llm_calls` only with `--from-llm-calls` or when `--tokens-per-call` or `--calls-per-dialog` is 0. Smoke 12 passes both and may run where no database is up.
- `--from-llm-calls` averages the whole `llm_calls` table, every run since the database was created. The report passes the proving run's numbers instead.
- Both print markdown tables padded so the columns line up in a terminal (`scripts/markdown_table.py`).
- `metrics_report.py`: per provider and model over `--hours`: calls, input and output tokens, input share, p50 and p95 of `latency_ms`, cost at the cloud prices or `--local-rub-per-1m`.

## Report

`docs/economics.md`, written from the scripts' output, each number with the command that reproduces it:

1. The three configurations: quality from their runs (`cloud-masked`, the cloud as the bank would run it; `local-power`; v0.6), latency (TTFT p50 from `docs/benchmarks.md`, p50/p95 per provider from `make metrics`), ₽ per dialog.
2. Break-even; its shift with electricity ×2 (both `--kwh-price` and `--local-rub-per-1m` double, the per-token cost is electricity too) and with volume ÷2.
3. The people budget, with what only local and only cloud need.
4. Capacity of one Mac: 16.6 s per local turn, 217 turns an hour. With 90% of dialogs in 12 daytime hours a month holds about 87,000 turns, 29,000 dialogs. Above that a second machine doubles the fixed cost at once; `tco.py` prices one machine, two come from doubling `--hardware-cost` and `--power-w`.
5. What the model leaves out: maintenance and a spare machine, a UPS, rack space and network, cooling, resale value.
6. The conclusion: what stays local, what goes to the cloud, and why.

## Measuring

- `tests/unit/test_tco.py`: a table of the cost calculation, the smoke's inputs and a cloud cheaper than local (no break-even).
- Smoke 12: 3/3.

## Results

`docs/economics.md`, 2026-12-20, 40,000 dialogs a month, which need two Macs: cloud 25,447 ₽, local 4,638 ₽, hybrid 8,800 ₽. One Mac pays off from 3,498 dialogs. The local stack stays cheaper while its extra people time costs less than 20,809 ₽ a month. The hybrid stays for privacy, the complex turns' speed and failover, not for price.

## Known issues

- The 3 turns per dialog is an assumption: the bank has no traffic, and the scripted dialogs in `data/dialogs/` average 1.2 messages because they are checks.
- The hybrid's fixed cost is 0.8 of the local one, though a fraction of a machine or of an engineer can't be bought.
- The cloud price uses a fixed 0.8/0.2 input split; `llm_calls` shows 0.88–0.90, which makes the cloud a quarter cheaper. `docs/economics.md` shows both.
- Every setup is priced with the hybrid run's tokens per turn; the cloud and local runs differ by 2–8%.
- `make metrics` prices local tokens at the template's `LLM_LOCAL_RUB_PER_1M=2`; pass `--local-rub-per-1m` for the measured cost (`# POST-QA:` in `core/config.py`).
