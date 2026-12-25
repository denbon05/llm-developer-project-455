# Cost and break-even

What a dialog costs in the cloud, on the local model and in the hybrid, and from what volume the local stack costs less. Computed on 2026-12-20 with `scripts/tco.py`; sums in rubles at the Central Bank of Russia rate of 19.12.2026 (83.4458 ₽ per USD, 20.1278 ₽ per PLN).

## Inputs

| Input | Value | Source |
| --- | --- | --- |
| Cloud | 25.03 ₽ input, 208.61 ₽ output per 1M tokens | Vertex AI `gemini-3.5-flash-lite`, global, standard: $0.30 / $2.50 |
| Hardware | 2,097 ₽ a month | MacBook Air 15" M4 24 GB, 5000 zł, 4 years |
| Power | 7.98 W idle, 31.33 W under load | the whole stack, battery telemetry, 178 s each, load during `runs/2026-12-20_1744_local-power` |
| Tariff | 18.98 ₽ per kWh | Tauron G11 2026, per-kWh charges 0.7668 zł + 23% VAT |
| Local per 1M tokens | 0.55 ₽ | 23.35 W extra × 314.8 s / 70,575 tokens = 28.9 Wh |
| Dialog | 3 turns, 8.68 calls, 10,303 tokens | v0.6's run: 55 calls, 65,303 tokens over 19 one-message scenarios; 3 turns is an assumption |
| Volume | 40,000 dialogs a month | an assumption: the bank has no traffic yet |

Idle power is fixed (the machine is on all month); only the extra power under load grows with tokens. The tariff's monthly fees stay out, since the server doesn't change them.

## Three setups at 40,000 dialogs a month

One Mac answers a turn in 16.6 s, 217 turns an hour. With 90% of dialogs in 12 daytime hours a month holds about 29,000 dialogs, so 40,000 need two Macs.

| Setup | Quality | Turn, median | ₽ a month | ₽ per dialog | Run |
| --- | --- | --- | --- | --- | --- |
| cloud | 19/19 | 3.7 s | 25,447 | 0.636 | `runs/2026-12-20_1156_cloud-masked` |
| local, two Macs | 19/19 | 10.8 s | 4,638 | 0.116 | `runs/2026-12-20_1744_local-power` |
| hybrid v0.6, two Macs | 19/19 | 10.2 s | 8,800 | 0.220 | `runs/2026-12-20_1533_v0.6-hybrid` |

Per model call (`llm_calls`, last 24 h): cloud p50 1.27 s, p95 3.55 s; local 3.57 s and 12.87 s. The first token comes in 0.45 s and 0.11 s (`docs/benchmarks.md`).

## Break-even

- One Mac pays off from 3,498 dialogs a month. Electricity ×2 moves it to 3,704: power is 5% of the fixed cost. Volume ÷2 doesn't move the point, only where we stand.
- The cloud's real input share in `llm_calls` is 0.88, not the 0.8 `tco.py` assumes: the cloud is a quarter cheaper (47.06 ₽ per 1M) and break-even moves to 4,603.
- Above 29,000 dialogs the fixed cost steps up by one Mac.

## People

People who work on both setups (app developers, product, support) cancel out. What decides is the extra time only the local stack needs:

- only local: the model server, hardware, OS and model updates, monitoring, on-call, buying the next machine;
- only cloud: keys and quotas, the bill, provider outages, model retirements with a new eval run, the data processing agreement.

At 40,000 dialogs the two Macs save 20,809 ₽ a month against the cloud (14,757 ₽ with the real input share, 20,365 ₽ with electricity ×2; at 20,000 dialogs one Mac saves 10,405 ₽). The local stack is cheaper while its extra people time costs less than that. `--staff-monthly` adds a known cost to the fixed part.

## Not counted

Maintenance and a spare machine, a UPS, rack space and network, cooling, the hardware's resale value. `tco.py` gives the hybrid 0.8 of the local fixed cost, though a fraction of a machine can't be bought: with the whole of it the hybrid costs 9,681 ₽.

## Conclusion

1. Hardware and electricity are cheap: two Macs cost a fifth of the cloud. Whether local wins depends on the people it needs beyond the cloud's.
2. We keep the hybrid, v0.6, for what the price doesn't show: the usual turns keep the client's data in the bank, complex questions go to the cloud masked and answer in 6–12 s instead of 23–33 s (`docs/versions.md`), and either side covers when the other fails (`docs/modes.md`).
3. Local: balances, transactions, the knowledge base, actions with a confirmation card, routing. Cloud: complex questions, and every turn in `cloud_only` mode.

## Commands

```
uv run python -m scripts.tco --hardware-cost 100639 --amort-years 4 --power-w 7.978 --kwh-price 18.98 \
  --local-rub-per-1m 0.549 --dialogs-per-month 40000 --tokens-per-call 1187 --calls-per-dialog 8.68 --local-share 0.8
```

Two Macs: `--hardware-cost 201278 --power-w 15.956`. Electricity ×2: `--kwh-price 37.96 --local-rub-per-1m 1.098`. Volume ÷2: `--dialogs-per-month 20000`. Cloud prices come from `.env`, as in `.env.example`. What `llm_calls` recorded: `uv run python -m scripts.metrics_report --hours 24 --local-rub-per-1m 0.549`.
