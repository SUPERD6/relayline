"""Colon-containing legacy model names remain unqualified."""
import pytest

from ccx.review_contract import reviewer


@pytest.mark.parametrize("pin", ["llama3:8b", "org/model:tag", "llama3:8b:custom"])
def test_colon_model_without_known_vendor_is_legacy(pin):
    assert reviewer([("claude", "old", "low")], {"tests_model": pin}) == ("claude", pin, "low")


def test_shipped_provider_is_recognized_without_a_user_config():
    with pytest.raises(ValueError, match="deepseek"):
        reviewer([("claude", "old", "low")], {"tests_model": "deepseek:deepseek-flash:high"})


def test_a_qualified_model_needs_no_candidate_to_supply_its_effort():
    assert reviewer([], {"tests_model": "antigravity:custom"}) == ("antigravity", "custom", "default")
    assert reviewer([], {"tests_model": "antigravity:custom:low", "tests_effort": "high"}) == ("antigravity", "custom", "high")


@pytest.mark.parametrize("pin", ["codex:", "claude:sonnet:low:extra"])
def test_known_vendor_still_validates_pin(pin):
    with pytest.raises(ValueError):
        reviewer([("claude", "old", "low")], {"tests_model": pin})
