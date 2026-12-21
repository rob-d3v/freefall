"""robOS: a task the user started runs to the end; only Esc x3 stops it."""

from freefall.config import Config
from freefall.safety.killswitch import KillSwitch


def test_config_defaults_do_not_pause_and_need_three_escs():
    cfg = Config()
    assert cfg.pause_on_user is False
    assert cfg.stop_esc_presses == 3


def test_three_escs_inside_window_stop():
    ks = KillSwitch(window_s=1.5, presses=3)
    assert not ks.on_escape(0.0)
    assert not ks.on_escape(0.5)
    assert ks.on_escape(1.0)
    assert ks.stopped and ks.reason == "Esc pressed 3x"


def test_two_escs_do_not_stop_and_slow_escs_do_not_add_up():
    ks = KillSwitch(window_s=1.5, presses=3)
    assert not ks.on_escape(0.0)
    assert not ks.on_escape(0.4)
    assert not ks.on_escape(5.0)  # the first two fell out of the window
    assert not ks.on_escape(5.5)
    assert not ks.stopped


def test_brain_ignores_user_input_when_not_pausing():
    from freefall.brain.loop import Brain, BrainConfig

    b = Brain.__new__(Brain)
    b.cfg = BrainConfig(pause_on_user=False)
    logged = []
    b._log = lambda kind, **kw: logged.append(kind)
    b._answers_dialog = lambda when: False
    b._answers_prompt = lambda keycode, when: False
    b.takeovers = 0
    import asyncio

    b.interrupted = asyncio.Event()
    b.interrupt("user mouse_move")
    b.interrupt("user mouse_down")
    assert not b.interrupted.is_set()
    assert b.takeovers == 0
    assert logged == ["interrupt_ignored", "interrupt_ignored"]
