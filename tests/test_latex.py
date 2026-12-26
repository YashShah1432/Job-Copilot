import shutil
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfReader

from job_copilot.compiler.latex import LatexError, build_one_page_pdf, escape, render, safe_url
from job_copilot.core.resume import Resume
from tests.resume_data import RESUME

needs_latex = pytest.mark.skipif(shutil.which("pdflatex") is None, reason="pdflatex not installed")


def pdf_text(pdf: bytes) -> str:
    reader = PdfReader(BytesIO(pdf))
    assert len(reader.pages) == 1
    return " ".join(reader.pages[0].extract_text().split())


def test_escape_covers_every_special_character_once() -> None:
    assert escape(r"\&%$#_{}~^") == (
        r"\textbackslash{}\&\%\$\#\_\{\}\textasciitilde{}\textasciicircum{}"
    )
    assert escape("a – b\u2011c") == "a -- b-c"


def test_a_character_the_font_lacks_is_reported_not_dropped() -> None:
    with pytest.raises(LatexError, match="日"):
        render(RESUME.model_copy(update={"summary": "日"}))


def test_all_resume_text_is_escaped() -> None:
    evil = RESUME.model_copy(update={"summary": r"\input{secret} 100% C#"})
    tex = render(evil)
    assert r"\input{secret}" not in tex
    assert r"\textbackslash{}input\{secret\} 100\% C\#" in tex


@pytest.mark.parametrize(
    "url", ["javascript:alert(1)", "file:///C:/x", r"https://a.com/}\input{x}"]
)
def test_unsafe_links(url: str) -> None:
    if url.startswith("https"):
        assert "\\input" not in safe_url(url)
        assert "}" not in safe_url(url)
    else:
        with pytest.raises(ValueError, match="link"):
            safe_url(url)


def test_the_icons_in_the_header_belong_to_the_links() -> None:
    tex = render(RESUME)
    assert r"\href{mailto:asha@example.com}{\faEnvelope\ asha@example.com}" in tex
    assert r"\href{https://github.com/example}{\faGithub\ GitHub}" in tex


@needs_latex
def test_pdf_has_readable_text_and_working_links() -> None:
    result = build_one_page_pdf(RESUME)
    text = pdf_text(result.pdf)
    for expected in ("Asha Rao", "Acme & Sons", "10,000+", "30%", "asha@example.com", "Pune"):
        assert expected in text
    page = PdfReader(BytesIO(result.pdf)).pages[0]
    links = [a.get_object()["/A"]["/URI"] for a in page.annotations or []]
    assert "mailto:asha@example.com" in links
    assert "https://example.com/a_b?x=1&y=50%25#top" in links
    assert result.removed == []


@needs_latex
def test_a_long_resume_is_cut_to_one_page_from_the_end_of_lists() -> None:
    long = "Did a long and detailed piece of work that fills most of the line " * 2
    project = RESUME.projects[0]
    projects = [
        project.model_copy(update={"bullets": [f"P{p} item{b} {long}" for b in range(12)]})
        for p in range(3)
    ]
    result = build_one_page_pdf(RESUME.model_copy(update={"projects": projects}))
    text = pdf_text(result.pdf)
    assert result.removed
    for number in range(3):
        assert f"P{number} item0" in text
        assert f"P{number} item11" not in text


@needs_latex
def test_a_resume_that_can_never_fit_is_an_error() -> None:
    huge = RESUME.model_copy(update={"summary": "word " * 3000})
    with pytest.raises(LatexError, match="one page"):
        build_one_page_pdf(huge)


def test_missing_compiler_is_explained(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda name: None)
    with pytest.raises(LatexError, match="pdflatex"):
        build_one_page_pdf(RESUME)


def test_resume_survives_saving(tmp_path: Path) -> None:
    assert Resume.model_validate_json(RESUME.model_dump_json()) == RESUME
