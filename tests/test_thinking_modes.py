from __future__ import annotations

import pytest

from ultron.core import ThinkingMode, get_thinking_profile, thinking_modes


def test_all_eight_modes_have_distinct_bounded_profiles() -> None:
    assert len(thinking_modes()) == 8
    profiles = [get_thinking_profile(mode) for mode in ThinkingMode]
    assert len({p.mode for p in profiles}) == 8
    assert all(p.max_steps >= 1 and p.max_tool_calls >= 0 and p.max_duration_seconds > 0 for p in profiles)
    assert get_thinking_profile(ThinkingMode.INSTANT).allow_tools is False
    assert get_thinking_profile("research").research_tools is True
    assert get_thinking_profile("coding").verify_results is True
    assert get_thinking_profile("autonomous").max_tool_calls > get_thinking_profile("balanced").max_tool_calls


def test_unknown_thinking_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown thinking mode"):
        get_thinking_profile("unbounded")
