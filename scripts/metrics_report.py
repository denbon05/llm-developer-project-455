"""Отчёт по рантайму: llm_calls за период — латентность, токены, стоимость.

    python -m scripts.metrics_report                  # за последние сутки
    python -m scripts.metrics_report --hours 168      # за неделю
    python -m scripts.metrics_report --server http://127.0.0.1:8081
                                      # + живые счётчики llama-server

Стоимость: облако — цены из .env (LLM_CLOUD_PRICE_IN/OUT), локаль —
оценка владения (LLM_LOCAL_RUB_PER_1M, электричество+амортизация).
Это отчёт по факту: числа берутся из llm_calls, не из модели.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import config, db  # config loads .env, as the backend does
from scripts.markdown_table import format_markdown_table


def _percentile(values: list[float], p: int) -> float:
    ordered = sorted(values)
    return ordered[int(p / 100 * (len(ordered) - 1))] if ordered else 0.0


def calculate_call_cost(*, provider: str, input_tokens: int, output_tokens: int,
                        local_rub_per_1m: float) -> float:
    """What the calls cost: the cloud's input and output prices, or the local price per token."""
    if provider == "cloud":
        return (input_tokens * config.LLM_CLOUD_PRICE_IN_RUB_PER_1M
                + output_tokens * config.LLM_CLOUD_PRICE_OUT_RUB_PER_1M) / 1e6
    return (input_tokens + output_tokens) * local_rub_per_1m / 1e6


def report(hours: int, *, local_rub_per_1m: float) -> None:
    """Print llm_calls of the last hours per provider and model: calls, tokens, latency, cost."""
    call_rows = db.fetchall(
        "select provider, model, coalesce(input_tokens, 0) as input_tokens,"
        " coalesce(output_tokens, 0) as output_tokens, latency_ms from llm_calls"
        " where ts > now() - make_interval(hours => %s)",
        (hours,),
    )
    if not call_rows:
        print(f"no llm_calls in the last {hours} h")
        return
    call_rows_by_model: dict[tuple[str, str], list[dict]] = {}
    for call_row in call_rows:
        call_rows_by_model.setdefault((call_row["provider"], call_row["model"]), []).append(call_row)

    # I18N: the currency is RUB.
    print(f"llm_calls of the last {hours} h\n")
    table_rows = []
    total_cost = 0.0
    for (provider, model), model_call_rows in sorted(call_rows_by_model.items()):
        input_tokens = sum(call_row["input_tokens"] for call_row in model_call_rows)
        output_tokens = sum(call_row["output_tokens"] for call_row in model_call_rows)
        latencies_ms = [call_row["latency_ms"] for call_row in model_call_rows
                        if call_row["latency_ms"] is not None]
        cost = calculate_call_cost(provider=provider, input_tokens=input_tokens,
                                   output_tokens=output_tokens, local_rub_per_1m=local_rub_per_1m)
        total_cost += cost
        input_share = input_tokens / (input_tokens + output_tokens) if input_tokens + output_tokens else 0.0
        table_rows.append([provider, model, str(len(model_call_rows)), str(input_tokens), str(output_tokens),
                           f"{input_share:.2f}", f"{_percentile(latencies_ms, 50):.0f}",
                           f"{_percentile(latencies_ms, 95):.0f}", f"{cost:.2f}"])
    header = ["provider", "model", "calls", "in tokens", "out tokens", "in share", "p50, ms", "p95, ms",
              "cost, RUB"]
    print("\n".join(format_markdown_table(header, table_rows, text_column_count=2)))
    print(f"\ntotal cost: {total_cost:.2f} RUB")


def server_metrics(base_url: str) -> None:
    """Живые счётчики llama-server (/metrics, prometheus-текст); иначе skip."""
    try:
        import httpx

        with httpx.Client(trust_env=False, timeout=5) as client:
            r = client.get(f"{base_url.rstrip('/')}/metrics")
        if r.status_code != 200:
            print(f"\n/metrics недоступен на {base_url} (стек без prometheus-эндпоинта) — skip")
            return
    except Exception:  # noqa: BLE001
        print(f"\n/metrics недоступен на {base_url} — skip")
        return
    interesting = {}
    for line in r.text.splitlines():
        for key in ("llamacpp:prompt_tokens_total", "llamacpp:prediction_tokens_total",
                    "llamacpp:prompt_tokens_seconds_total", "llamacpp:prediction_seconds_total"):
            if line.startswith(key):
                interesting[key.split(":")[1].replace("_total", " total")] = line.split()[-1]
    print(f"\nживые счётчики llama-server ({base_url}):")
    for key, value in interesting.items():
        print(f"  {key}: {value}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hours", type=int, default=24)
    parser.add_argument("--server", default="", help="http://127.0.0.1:8081 — добавить /metrics")
    parser.add_argument("--local-rub-per-1m", type=float, default=config.LLM_LOCAL_RUB_PER_1M,
                        help="local cost per 1M tokens, RUB")
    args = parser.parse_args()
    report(args.hours, local_rub_per_1m=args.local_rub_per_1m)
    if args.server:
        server_metrics(args.server)


if __name__ == "__main__":
    main()
