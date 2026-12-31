import pytest

from job_copilot.core.company_boards import is_in_india
from job_copilot.core.jobs import normalise_location
from job_copilot.core.places import CITY_ALIASES, FOR_JOBS, STATE_CODES, indian_cities, state_names
from job_copilot.core.roles import all_roles, suggest_roles


def test_every_city_is_listed_once_with_its_state() -> None:
    cities = {city["name"]: city for city in indian_cities()}
    assert len(cities) == len(indian_cities()) > 450
    assert {city["state"] for city in cities.values()} == set(STATE_CODES.values())
    assert len(STATE_CODES) == 36  # 28 states and 8 union territories
    assert list(cities)[: len(FOR_JOBS)] == FOR_JOBS
    assert cities["Kochi"] == {"name": "Kochi", "state": "Kerala", "also": "Cochin"}
    assert "London" not in cities


def test_an_old_name_is_the_same_city() -> None:
    assert normalise_location("Trivandrum, Kerala") == normalise_location("Thiruvananthapuram")
    assert all(is_in_india(name) for names in CITY_ALIASES.items() for name in names)


@pytest.mark.parametrize(
    ("given", "other"),
    [("MH", ["Maharashtra"]), ("maharashtra", ["MH"]), ("TG", ["Telangana"]), ("Pune", [])],
)
def test_states_have_a_code(given: str, other: list[str]) -> None:
    assert state_names(given) == other


def test_roles_like_the_chosen_ones_are_suggested() -> None:
    found = suggest_roles(["AI Engineer", "ML Engineer", "Data Analyst"], ["SQL", "Python"])
    assert found[:4] == ["LLM Engineer", "Data Scientist", "NLP Engineer", "Business Analyst"]
    assert "SQL Developer" in found
    assert "Tableau Developer" not in found  # not among the user's skills
    assert "Machine Learning Engineer" not in found  # "ML Engineer" in other words
    assert "AI Research Engineer" not in found  # found with "AI Engineer" anyway
    assert "Graphic Designer" not in found


def test_there_is_a_start_without_any_role() -> None:
    assert len(suggest_roles([], [])) > 7
    assert suggest_roles(["Barista"], [])[0] == suggest_roles([], [])[0]
    assert len(all_roles()) == len(set(all_roles()))
