"""robOS: a planner that keeps saying done, refused each time, stops after 3."""

from freefall.brain.loop import BrainConfig
from freefall.config import Config


def test_robos_limit_is_three_and_library_keeps_no_limit():
    assert Config().max_done_claims == 3
    assert BrainConfig().max_done_claims == 0
