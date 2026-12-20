"""TCO-калькулятор: локаль против облака против гибрида, точка break-even.

    python -m scripts.tco --hardware-cost 150000 --power-w 450 --kwh-price 6 \
        --amort-years 3 --dialogs-per-month 50000
    python -m scripts.tco --rent-monthly 25000 --dialogs-per-month 50000
    python -m scripts.tco --from-llm-calls        # фактические средние из llm_calls
    python -m scripts.tco --from-llm-calls --local-share 0.7   # доли гибрида по трекам

Выход — стоимость диалога на трёх конфигурациях и объём диалогов в
месяц, после которого локаль дешевле облака (break-even). Числа — из
ваших замеров и llm_calls, не из брошюр.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from core import config  # loads .env, as the backend does
from scripts.markdown_table import format_markdown_table

HOURS_PER_MONTH = 24 * 30
DEFAULT_TOKENS_PER_TURN = 900  # in+out на вызов, калибруется по llm_calls
DEFAULT_CALLS_PER_DIALOG = 4
# A fixed split of a dialog's tokens: input is the prompt, output the answer;
# metrics_report shows the real split.
INPUT_SHARE = 0.8


def _avg_from_llm_calls() -> tuple[float, int]:
    """(токенов на вызов, вызовов на диалог) по факту llm_calls."""
    from core import db

    row = db.fetchone(
        "select avg(input_tokens + output_tokens) as tok, count(*) as calls from llm_calls"
    )
    tok = float(row["tok"]) if row and row["tok"] else DEFAULT_TOKENS_PER_TURN
    dialogs = db.fetchone("select count(distinct trace_id) as n from llm_calls where trace_id <> ''")
    calls = DEFAULT_CALLS_PER_DIALOG
    if row and dialogs and dialogs["n"]:
        calls = max(1.0, float(row["calls"]) / float(dialogs["n"]))
    return tok, round(calls)


def resolve_dialog_size(*, tokens_per_call: float, calls_per_dialog: float,
                        from_llm_calls: bool) -> tuple[float, float]:
    """Tokens per call and calls per dialog: the flags, with llm_calls's averages for a flag left at 0."""
    if from_llm_calls:
        return _avg_from_llm_calls()
    # Smoke 12 passes both and may run where no database is up.
    if tokens_per_call and calls_per_dialog:
        return tokens_per_call, calls_per_dialog
    average_tokens_per_call, average_calls_per_dialog = _avg_from_llm_calls()
    return tokens_per_call or average_tokens_per_call, calls_per_dialog or average_calls_per_dialog


def calculate_local_fixed_monthly(*, hardware_cost: float, amort_years: float, rent_monthly: float,
                                  power_w: float, kwh_price: float, staff_monthly: float) -> float:
    """The local stack's cost a month at any volume: hardware or rent, power all month, staff."""
    hardware_monthly = rent_monthly or hardware_cost / (amort_years * 12)
    electricity_monthly = power_w / 1000 * HOURS_PER_MONTH * kwh_price
    return hardware_monthly + electricity_monthly + staff_monthly


def calculate_cost_by_setup(*, dialogs_per_month: float, tokens_per_dialog: float,
                            local_fixed_monthly: float, local_rub_per_1m: float,
                            cloud_rub_per_1m: float, local_share: float) -> dict[str, dict[str, float]]:
    """Fixed, variable and total cost a month and the cost of one dialog for cloud, local and hybrid."""
    tokens_millions = dialogs_per_month * tokens_per_dialog / 1e6
    hybrid_rub_per_1m = local_share * local_rub_per_1m + (1 - local_share) * cloud_rub_per_1m
    fixed_and_price_by_setup = {
        "cloud": (0.0, cloud_rub_per_1m),
        "local": (local_fixed_monthly, local_rub_per_1m),
        # The template's cost model: the hybrid carries the local fixed cost in its local share,
        # as if a fraction of the machine and of the staff could be bought.
        "hybrid": (local_fixed_monthly * local_share, hybrid_rub_per_1m),
    }
    cost_by_setup = {}
    for setup, (fixed_monthly, rub_per_1m) in fixed_and_price_by_setup.items():
        variable_monthly = tokens_millions * rub_per_1m
        total_monthly = fixed_monthly + variable_monthly
        cost_by_setup[setup] = {"fixed": fixed_monthly, "variable": variable_monthly,
                                "total": total_monthly, "per_dialog": total_monthly / dialogs_per_month}
    return cost_by_setup


def find_break_even_dialogs(*, tokens_per_dialog: float, local_fixed_monthly: float,
                            local_rub_per_1m: float, cloud_rub_per_1m: float) -> float | None:
    """Dialogs a month from which the local stack costs less than the cloud; None if it never does."""
    saving_per_dialog = tokens_per_dialog / 1e6 * (cloud_rub_per_1m - local_rub_per_1m)
    if saving_per_dialog <= 0:
        return None
    return local_fixed_monthly / saving_per_dialog


def format_cost_report(*, cost_by_setup: dict[str, dict[str, float]], break_even_dialogs: float | None,
                       dialogs_per_month: float, tokens_per_call: float, calls_per_dialog: float) -> str:
    """The markdown table of the three setups and the break-even line."""
    # Monthly sums in whole rubles without a thousands separator: smoke 12 looks for 3940 as a substring.
    # I18N: the currency is RUB.
    lines = [
        (f"{dialogs_per_month:.0f} dialogs a month, {tokens_per_call:.0f} tokens per call, "
         f"{calls_per_dialog:g} calls per dialog"),
        "",
        *format_markdown_table(
            ["setup", "fixed, RUB/month", "variable, RUB/month", "total, RUB/month", "RUB per dialog"],
            [[setup, f"{cost['fixed']:.0f}", f"{cost['variable']:.0f}", f"{cost['total']:.0f}",
              f"{cost['per_dialog']:.3f}"] for setup, cost in cost_by_setup.items()],
            text_column_count=1),
        "",
    ]
    if break_even_dialogs is None:
        lines.append("break-even: never, a dialog costs no more in the cloud than its variable cost locally")
    else:
        lines.append(f"break-even: {break_even_dialogs:.0f} dialogs a month, "
                     "from this volume the local stack costs less than the cloud")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hardware-cost", type=float, default=150000,
                        help="разовая покупка железа, ₽ (или --rent-monthly)")
    parser.add_argument("--rent-monthly", type=float, default=0,
                        help="аренда GPU-сервера в месяц, ₽")
    parser.add_argument("--power-w", type=float, default=450, help="потребление стенда, Вт")
    parser.add_argument("--kwh-price", type=float, default=6.0, help="₽ за кВт·ч")
    parser.add_argument("--amort-years", type=float, default=3, help="амортизация железа, лет")
    parser.add_argument("--dialogs-per-month", type=float, default=50000)
    parser.add_argument("--tokens-per-call", type=float, default=0, help="in+out, шт; 0 — из llm_calls")
    parser.add_argument("--calls-per-dialog", type=float, default=0, help="0 — из llm_calls")
    parser.add_argument("--from-llm-calls", action="store_true", help="средние из llm_calls")
    parser.add_argument("--local-share", type=float, default=0.8,
                        help="доля вызовов гибрида на локали, 0..1 (по трекам llm_calls)")
    parser.add_argument("--local-rub-per-1m", type=float, default=config.LLM_LOCAL_RUB_PER_1M,
                        help="local cost per 1M tokens beyond the fixed cost, RUB")
    parser.add_argument("--staff-monthly", type=float, default=0,
                        help="staff and maintenance of the local stack, RUB a month")
    parser.add_argument("--out", default="", help="путь для markdown (по умолчанию stdout)")
    args = parser.parse_args()

    tokens_per_call, calls_per_dialog = resolve_dialog_size(
        tokens_per_call=args.tokens_per_call, calls_per_dialog=args.calls_per_dialog,
        from_llm_calls=args.from_llm_calls)
    tokens_per_dialog = tokens_per_call * calls_per_dialog
    cloud_rub_per_1m = (INPUT_SHARE * config.LLM_CLOUD_PRICE_IN_RUB_PER_1M
                        + (1 - INPUT_SHARE) * config.LLM_CLOUD_PRICE_OUT_RUB_PER_1M)
    local_fixed_monthly = calculate_local_fixed_monthly(
        hardware_cost=args.hardware_cost, amort_years=args.amort_years, rent_monthly=args.rent_monthly,
        power_w=args.power_w, kwh_price=args.kwh_price, staff_monthly=args.staff_monthly)
    cost_by_setup = calculate_cost_by_setup(
        dialogs_per_month=args.dialogs_per_month, tokens_per_dialog=tokens_per_dialog,
        local_fixed_monthly=local_fixed_monthly, local_rub_per_1m=args.local_rub_per_1m,
        cloud_rub_per_1m=cloud_rub_per_1m, local_share=args.local_share)
    break_even_dialogs = find_break_even_dialogs(
        tokens_per_dialog=tokens_per_dialog, local_fixed_monthly=local_fixed_monthly,
        local_rub_per_1m=args.local_rub_per_1m, cloud_rub_per_1m=cloud_rub_per_1m)
    cost_report = format_cost_report(
        cost_by_setup=cost_by_setup, break_even_dialogs=break_even_dialogs,
        dialogs_per_month=args.dialogs_per_month, tokens_per_call=tokens_per_call,
        calls_per_dialog=calls_per_dialog)
    print(cost_report, end="")
    if args.out:
        Path(args.out).write_text(cost_report, encoding="utf-8")


if __name__ == "__main__":
    main()
