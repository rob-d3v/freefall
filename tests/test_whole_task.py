"""robOS: the user hands over the whole task; freefall carries it to the end."""

import asyncio

from freefall.brain.loop import BrainConfig
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from test_brain import _screen_moves_after_each_action, make


def go(script, p=0.9, **cfg):
    decider = FakeDecider({"risk": 0, "step_done": p})
    cfg = {"max_turns": 4, "whole_task": True, "early_done_threshold": None, "app_response_timeout_s": 0.01, **cfg}
    brain, provider, _, _ = make(script, decider=decider, dry_run=False, **cfg)
    _screen_moves_after_each_action(brain)
    return asyncio.run(brain.run("fill in the form, then stop")), provider, decider


def told(provider, i):
    return provider.calls[i]["messages"][1].content


def test_on_for_the_cli_and_off_for_the_library():
    assert Config().whole_task is True
    assert BrainConfig().whole_task is False


def test_done_before_doing_anything_gets_another_turn():
    result, provider, _ = go(['done "the form is open"\n', 'click 10 10\ndone "filled"\n'])
    assert result.status == "done" and result.summary == "filled"
    assert "have not done anything yet" in told(provider, 1)


def test_a_task_already_complete_ends_on_the_second_done():
    result, provider, _ = go(['done "already on"\n', 'done "already on"\n'])
    assert result.status == "done" and len(provider.calls) == 2


def test_a_say_instead_of_acting_is_answered_once_then_ends_the_run():
    result, provider, _ = go(['say "shall I?"\n', 'say "really?"\n'])
    assert result.status == "asked" and len(provider.calls) == 2
    assert "do not ask" in told(provider, 1)


def test_done_is_judged_against_the_task_and_the_commands_that_ran():
    _, _, decider = go(['click 10 10\ndone "ready to continue"\n'])
    text = [c["text"] for c in decider.calls if c["questions"] == ["step_done"]][-1]
    assert "every step the task asks for" in text and "click 10 10" in text and "ready to continue" in text


def test_the_planner_gets_the_date_and_the_whole_task_rule():
    _, provider, _ = go(['click 10 10\ndone "ok"\n'])
    assert "Today: " in told(provider, 0) and "handed you the whole task" in told(provider, 0)


def test_off_keeps_the_old_behaviour():
    result, provider, _ = go(['done "the form is open"\n'], whole_task=False)
    assert result.status == "done" and len(provider.calls) == 1
    assert "Today: " not in told(provider, 0)
