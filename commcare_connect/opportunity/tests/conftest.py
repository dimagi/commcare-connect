import pytest

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.flags.tests.factories import FlagFactory


@pytest.fixture
def learn_less_flag(clear_flag_cache, opportunity):
    """The learn_less_opportunities flag, on for the `opportunity` fixture's program."""
    flag = FlagFactory(name=LEARN_LESS_OPPORTUNITIES, everyone=None)
    flag.programs.add(opportunity.program)
    return flag
