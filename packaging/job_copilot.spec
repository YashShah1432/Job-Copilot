# Builds dist/JobCopilot/JobCopilot.exe. Run from the project folder:
#   uv run pyinstaller packaging/job_copilot.spec --noconfirm
from pathlib import Path

root = Path(SPECPATH).parent
code = root / "job_copilot"

analysis = Analysis(
    [str(code / "main.py")],
    pathex=[str(root)],
    datas=[
        (str(code / "templates"), "job_copilot/templates"),
        (str(code / "ui" / "static"), "job_copilot/ui/static"),
    ],
    excludes=["tkinter"],
)
program = EXE(
    PYZ(analysis.pure),
    analysis.scripts,
    exclude_binaries=True,
    name="JobCopilot",
    icon=str(root / "packaging" / "icon.ico"),
    console=False,
)
COLLECT(program, analysis.binaries, analysis.datas, name="JobCopilot")
