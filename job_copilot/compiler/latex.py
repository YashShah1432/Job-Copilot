"""Turn a resume into a PDF that is always exactly one page."""

import re
import shutil
import subprocess
import tempfile
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Environment, FileSystemLoader, StrictUndefined
from pypdf import PdfReader

from job_copilot.core.paths import get_bundle_dir
from job_copilot.core.resume import Experience, Project, Resume
from job_copilot.core.text import plain
from job_copilot.packaged import NO_WINDOW

TIMEOUT_SECONDS = 60
MAX_COMPILES = 12

_SPECIAL = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
    "–": "--",
    "—": "---",
    "‘": "'",
    "’": "'",
    "“": "``",
    "”": "''",
    "•": r"\textbullet{}",
}
_ICONS = {
    "linkedin": r"\faLinkedin",
    "github": r"\faGithub",
    "leetcode": r"\faCode",
}


class LatexError(Exception):
    """The PDF could not be made. The message is safe to show."""


class _Tex(str):
    """Text that is already LaTeX and must not be escaped."""


@dataclass
class ResumePdf:
    pdf: bytes
    removed: list[str] = field(default_factory=list)


def escape(text: str) -> str:
    """Make any text safe to place in LaTeX."""
    text = unicodedata.normalize("NFC", plain(text))
    # Dropping a character silently would change the meaning, so stop instead.
    if bad := next((c for c in text if ord(c) >= 0x250 and c not in _SPECIAL), None):
        raise LatexError(f"The resume font cannot show the character {bad!r}. Replace it.")
    return "".join(_SPECIAL.get(c, c) for c in text)


def safe_url(url: str) -> str:
    """A link target for \\href. Only web and email links are allowed."""
    if urlsplit(url).scheme not in ("http", "https", "mailto"):
        raise ValueError(f"Not a web or email link: {url!r}")
    for char in ("\\", "{", "}", " ", "^", "~"):
        url = url.replace(char, f"%{ord(char):02X}")
    return _Tex(re.sub(r"([%#&])", r"\\\1", url))


def _finalize(value: object) -> str:
    # Runs on every value placed in the template, so nothing can skip escaping by accident.
    return value if isinstance(value, _Tex) else escape(str(value))


def render(resume: Resume, *, size: int = 11, show_city: bool = True) -> str:
    environment = _environment()
    environment.filters["url"] = safe_url
    environment.filters["icon"] = lambda name: _Tex(_ICONS.get(name.casefold(), r"\faLink"))
    template = environment.get_template("resume.tex")
    return template.render(r=resume, size=size, show_city=show_city)


def build_letter_pdf(name: str, text: str, day: date | None = None) -> bytes:
    """A letter with its paragraphs and line breaks as they are in the text."""
    day = day or datetime.now().date()
    paragraphs = [
        [line for line in paragraph.splitlines() if line.strip()]
        for paragraph in re.split(r"\n\s*\n", text)
    ]
    template = _environment().get_template("letter.tex")
    tex = template.render(
        name=name, date=f"{day.day} {day:%B %Y}", paragraphs=[p for p in paragraphs if p]
    )
    return compile_pdf(tex)


def _environment() -> Environment:
    # Autoescape is for HTML; LaTeX escaping happens in _finalize.
    return Environment(  # noqa: S701
        loader=FileSystemLoader(get_bundle_dir() / "templates"),
        variable_start_string="<<",
        variable_end_string=">>",
        block_start_string="<%",
        block_end_string="%>",
        comment_start_string="<#",
        comment_end_string="#>",
        trim_blocks=True,
        undefined=StrictUndefined,
        finalize=_finalize,
    )


def compile_pdf(tex: str) -> bytes:
    compiler = shutil.which("pdflatex")
    if compiler is None:
        raise LatexError("pdflatex is not installed. Install MiKTeX or TeX Live.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        (Path(folder) / "resume.tex").write_text(tex, encoding="utf-8")
        try:
            result = subprocess.run(  # noqa: S603 - fixed arguments, shell commands disabled
                [
                    compiler,
                    "-no-shell-escape",
                    "-interaction=nonstopmode",
                    "-halt-on-error",
                    "resume.tex",
                ],
                cwd=folder,
                capture_output=True,
                stdin=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT_SECONDS,
                creationflags=NO_WINDOW,
            )
        except subprocess.TimeoutExpired as error:
            raise LatexError(f"pdflatex took over {TIMEOUT_SECONDS} seconds.") from error
        output = Path(folder) / "resume.pdf"
        if result.returncode != 0 or not output.exists():
            problem = next((x for x in result.stdout.splitlines() if x.startswith("!")), "")
            raise LatexError(f"pdflatex failed. {problem or result.stderr[-300:]}".strip())
        return output.read_bytes()


def build_one_page_pdf(resume: Resume, *, show_city: bool = True) -> ResumePdf:
    """Compile, first with smaller text, then with fewer points, until it fits on one page."""
    removed: list[str] = []
    size = 11
    for _ in range(MAX_COMPILES):
        pdf = compile_pdf(render(resume, size=size, show_city=show_city))
        extra_lines = _lines_after_first_page(pdf)
        if extra_lines is None:
            return ResumePdf(pdf, removed)
        if size > 10:
            size = 10
            continue
        # A point usually takes two lines.
        for _ in range(max(1, extra_lines // 2)):
            resume, dropped = _drop_least_important(resume)
            if dropped is None:
                break
            removed.append(dropped)
        if dropped is None:
            break
    raise LatexError("The resume does not fit on one page. Shorten the base resume.")


def _lines_after_first_page(pdf: bytes) -> int | None:
    """Number of text lines past page one, or None if there is only one page."""
    pages = PdfReader(BytesIO(pdf)).pages
    if len(pages) == 1:
        return None
    return sum(len(page.extract_text().splitlines()) for page in pages[1:])


def _drop_least_important(resume: Resume) -> tuple[Resume, str | None]:
    """Remove the last point of the longest list, projects first. Every entry keeps one."""
    entries: list[Experience | Project] = [*resume.experience, *resume.projects]
    longest = max(range(len(entries)), key=lambda i: (len(entries[i].bullets), i), default=None)
    if longest is None or len(entries[longest].bullets) < 2:
        return resume, None
    resume = resume.model_copy(deep=True)
    jobs = len(resume.experience)
    entry = resume.experience[longest] if longest < jobs else resume.projects[longest - jobs]
    return resume, entry.bullets.pop()
