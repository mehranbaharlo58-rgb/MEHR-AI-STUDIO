from pathlib import Path


def test_cross_parser_wrapper_uses_one_snapshot_for_both_parsers() -> None:
    script = (
        Path(__file__).resolve().parents[1]
        / "scripts"
        / "compare-dwg-parsers.ps1"
    )
    lines = script.read_text(encoding="utf-8").splitlines()

    libre_calls = [
        line.strip()
        for line in lines
        if "$dwgreadCommand.Source --format JSON" in line
    ]
    acadsharp_calls = [
        line.strip()
        for line in lines
        if "$dotnetCommand.Source $probeAssembly" in line
    ]

    assert len(libre_calls) == 1
    assert len(acadsharp_calls) == 1
    assert libre_calls[0].endswith("$snapshotDwg")
    assert acadsharp_calls[0].endswith("$snapshotDwg")
