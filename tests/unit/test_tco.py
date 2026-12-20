"""The cost of cloud, local and hybrid setups and the break-even volume."""
import pytest

from scripts import tco

SMOKE_FIXED_INPUTS = {"hardware_cost": 120000, "amort_years": 4, "rent_monthly": 0,
                      "power_w": 400, "kwh_price": 5, "staff_monthly": 0}


@pytest.mark.parametrize(("fixed_inputs", "expected_fixed_monthly"), [
    # Smoke 12's inputs: 120000 / 48 months + 0.4 kW × 720 h × 5 RUB.
    (SMOKE_FIXED_INPUTS, 3940),
    # Rent replaces the hardware's amortization.
    ({**SMOKE_FIXED_INPUTS, "rent_monthly": 25000}, 26440),
    # Staff is paid every month, whatever the volume.
    ({**SMOKE_FIXED_INPUTS, "staff_monthly": 24400}, 28340),
])
def test_local_fixed_monthly(fixed_inputs: dict, expected_fixed_monthly: float) -> None:
    """The fixed cost is hardware or rent, power for the whole month, and staff."""
    assert tco.calculate_local_fixed_monthly(**fixed_inputs) == pytest.approx(expected_fixed_monthly)


@pytest.mark.parametrize(("cloud_rub_per_1m", "expected_total_by_setup", "expected_break_even"), [
    # Smoke 12: 40000 dialogs × 4000 tokens = 160M tokens; the template's prices give 84 RUB per 1M.
    (84, {"cloud": 13440, "local": 4260, "hybrid": 3152 + 160 * (0.8 * 2 + 0.2 * 84)}, 3940 / 0.328),
    # The cloud costs less per token than the local stack: local never pays off.
    (1, {"cloud": 160, "local": 4260, "hybrid": 3152 + 160 * (0.8 * 2 + 0.2 * 1)}, None),
])
def test_cost_by_setup_and_break_even(cloud_rub_per_1m: float, expected_total_by_setup: dict,
                                      expected_break_even: float | None) -> None:
    """Each setup's monthly total, and the volume from which the local stack is cheaper."""
    cost_by_setup = tco.calculate_cost_by_setup(
        dialogs_per_month=40000, tokens_per_dialog=4000, local_fixed_monthly=3940,
        local_rub_per_1m=2, cloud_rub_per_1m=cloud_rub_per_1m, local_share=0.8)
    total_by_setup = {setup: cost["total"] for setup, cost in cost_by_setup.items()}
    assert total_by_setup == pytest.approx(expected_total_by_setup)

    break_even = tco.find_break_even_dialogs(
        tokens_per_dialog=4000, local_fixed_monthly=3940, local_rub_per_1m=2,
        cloud_rub_per_1m=cloud_rub_per_1m)
    assert break_even == pytest.approx(expected_break_even)
