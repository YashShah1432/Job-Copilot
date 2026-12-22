"""A made-up resume for tests."""

from job_copilot.core.resume import (
    Achievement,
    Contact,
    Experience,
    Link,
    Project,
    Resume,
    School,
    SkillGroup,
)

RESUME = Resume(
    contact=Contact(
        name="Asha Rao",
        phone="5550100",
        email="asha@example.com",
        city="Pune",
        links=[Link(text="GitHub", url="https://github.com/example")],
    ),
    summary="Graduate skilled in Python and SQL.",
    experience=[
        Experience(
            company="Acme & Sons",
            role="Data Intern",
            dates="Jan 2026 - Jun 2026",
            location="Pune",
            bullets=[
                "Cleaned 10,000+ records using Python.",
                "Built 5 dashboards in Power BI.",
                "Cut manual effort by 30%.",
            ],
        )
    ],
    projects=[
        Project(
            name="Finder",
            link=Link(text="Live", url="https://example.com/a_b?x=1&y=50%25#top"),
            technologies=["Python", "Flask"],
            bullets=["Built a search tool with Flask.", "Wrote 20 tests."],
        ),
        Project(name="Chatter", technologies=["LangChain"], bullets=["Built a chat assistant."]),
    ],
    skills=[
        SkillGroup(name="Languages", skills=["Python", "SQL"]),
        SkillGroup(name="Tools", skills=["Power BI", "Flask", "LangChain"]),
    ],
    education=[
        School(institution="City College", degree="B.Tech", dates="2022 - 2026", location="Pune")
    ],
    achievements=[Achievement(title="Badge", detail="100 days")],
)
