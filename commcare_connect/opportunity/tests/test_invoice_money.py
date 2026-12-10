from decimal import Decimal

import pytest

from commcare_connect.opportunity.utils.invoice_line_items import Money


class TestMoney:
    @pytest.mark.parametrize(
        "local, rate, expected_usd",
        [
            pytest.param("100", "1", "100.00", id="parity"),
            pytest.param("100", "3.6725", "27.23", id="rounds-to-cents"),
            # Both land exactly on a half cent; ROUND_HALF_EVEN sends them to the even neighbour,
            # which is what Django's DecimalField does when it stores the result.
            pytest.param("0.125", "1", "0.12", id="half-rounds-down-to-even"),
            pytest.param("0.135", "1", "0.14", id="half-rounds-up-to-even"),
        ],
    )
    def test_from_local_amount_prices_and_quantizes(self, local, rate, expected_usd):
        money = Money.from_local_amount(Decimal(local), Decimal(rate))

        assert money.local == Decimal(local)  # local amounts are never rounded
        assert money.usd == Decimal(expected_usd)

    def test_addition_keeps_the_two_amounts_in_step(self):
        assert Money(Decimal("100"), Decimal("27.23")) + Money(Decimal("20"), Decimal("5.45")) == Money(
            Decimal("120"), Decimal("32.68")
        )

    def test_sum_starts_from_its_implicit_zero(self):
        amounts = [Money.from_local_amount(Decimal("100"), Decimal("3.6725")) for _ in range(3)]

        assert sum(amounts) == Money(Decimal("300"), Decimal("81.69"))
        assert sum([], Money.zero()) == Money.zero()

    def test_adding_a_bare_number_is_refused(self):
        with pytest.raises(TypeError):
            Money.zero() + Decimal("10")
