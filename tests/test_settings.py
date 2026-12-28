import json
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from job_copilot.core.settings import (
    SENIORITY_TAGS,
    Config,
    Profile,
    filter_hash,
    load_settings,
    save_settings,
)

EXISTING_CONFIG = {
    "job_titles": ["Software Engineer"],
    "preferred_locations": ["Pune"],
    "work_modes": ["Remote", "Hybrid", "Onsite"],
    "min_experience": 0,
    "max_experience": 3,
    "posted_within_days": 7,
    "blacklisted_companies": [],
    "excluded_keywords": [],
    "priority_urls": [],
}


def test_loads_the_existing_config_format(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(EXISTING_CONFIG), encoding="utf-8")
    config = load_settings(path, Config)
    assert config.max_experience == 3
    assert config.daily_ai_budget_usd == 1
    assert len(config.enabled_portals) == 13
    assert config.posted_within_hours == 7 * 24


def test_senior_words_added_later_reach_lists_that_were_never_changed() -> None:
    saved = [word for word in SENIORITY_TAGS if word != "distinguished"]
    assert Config(seniority_tags=saved).seniority_tags == SENIORITY_TAGS
    assert Config(seniority_tags=["senior"]).seniority_tags == ["senior"]
    assert Config(seniority_tags=[]).seniority_tags == []


def test_missing_file_gives_defaults_without_creating_it(tmp_path: Path) -> None:
    path = tmp_path / "profile.json"
    assert load_settings(path, Profile).years_experience is None
    assert not path.exists()


def test_save_keeps_a_backup_and_unicode(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    save_settings(path, Config(job_titles=["Développeur"]))
    save_settings(path, Config(job_titles=["Second"]))
    assert load_settings(path, Config).job_titles == ["Second"]
    assert load_settings(tmp_path / "config.json.bak", Config).job_titles == ["Développeur"]


@pytest.mark.parametrize(
    "bad",
    [
        {"job_title": ["typo"]},
        {"enabled_portals": ["hirect"]},
        {"min_experience": 5, "max_experience": 2},
        {"daily_ai_budget_usd": -1},
    ],
)
def test_rejects_bad_config(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        Config.model_validate(bad)


def test_filter_hash_changes_only_when_filters_or_profile_change() -> None:
    base = filter_hash(Config(), Profile())
    assert filter_hash(Config(priority_urls=["https://a.com"]), Profile()) == base
    assert filter_hash(Config(daily_ai_budget_usd=Decimal("0.5")), Profile()) == base
    assert filter_hash(Config(fresher_mode=True), Profile()) != base
    assert filter_hash(Config(), Profile(years_experience=1)) != base
