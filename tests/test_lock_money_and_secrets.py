"""robOS: with confirmations off, payments and credentials are refused."""

import asyncio

import pytest
from brain_host import as_brain_host

from freefall.commands import parse_line
from freefall.config import Config
from freefall.decide.fake import FakeDecider
from freefall.safety.gate import LOCK_REASON, SafetyGate


@pytest.fixture(autouse=True)
def linux(monkeypatch):
    as_brain_host(monkeypatch, "linux")


def check(line, p, risk=4, **kw):
    kw = {"confirmations": False, "lock": True, **kw}
    decider = FakeDecider({"risk": risk, "money_or_secret": p})
    v = asyncio.run(SafetyGate(decider, live=True, platform="linux", **kw).check(parse_line(line)))
    return v, decider


def test_on_by_default_for_the_cli():
    assert Config().lock_money_and_secrets is True


@pytest.mark.parametrize("line", ["click 10 10", 'type "hunter2"', "press return"])
def test_a_payment_or_credential_is_refused_even_at_low_risk(line):
    v, _ = check(line, 0.9, risk=0)
    assert v.action == "deny" and v.reason == LOCK_REASON


def test_other_risky_actions_run_without_asking_in_one_call():
    v, decider = check("click 10 10", 0.1)
    assert v.action == "allow"
    assert [c["questions"] for c in decider.calls] == [["risk", "money_or_secret"]]


def test_with_confirmations_on_the_question_is_never_asked():
    _, decider = check("click 10 10", 0.9, risk=0, confirmations=True)
    assert [c["questions"] for c in decider.calls] == [["risk"]]


@pytest.mark.parametrize("score, action", [(None, "refused"), (0.9, "refused"), (0.1, "")])
def test_an_unjudged_action_is_refused_only_when_risky(score, action):
    gate = SafetyGate(FakeDecider({}), confirmations=False, lock=True)
    assert bool(gate.locked(parse_line("click 10 10"), (), score, None)) == bool(action)


def test_a_known_password_field_is_refused_whatever_the_decider_says():
    gate = SafetyGate(FakeDecider({}), confirmations=False, lock=True)
    el = {"role": "AXTextField", "subrole": "AXSecureTextField", "name": "x"}
    assert gate.locked(parse_line('type "abc"'), [el], 0.0, 0.0) == LOCK_REASON
