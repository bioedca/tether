# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""``tether run`` prints what the command of a step prints alone about its result.

These are its warnings (#2561), and its problems, which fail the step (#2654).

Each command gets a made-up result with a warning, so that no movie is read and no model is
fitted. The same result goes to the command alone and to a recipe step. The tests check:

* the two texts are the same lines, escaped where they are not printable, and stdout and the
  exit codes stay as they were;
* a step that ends as failed after its command gave a result prints them too;
* a skipped step, ``--dry-run`` and a count-only extraction print none;
* the apparent-E warning comes after them, once in a run;
* a stderr that cannot take a line does not stop the recipe;
* a result for which the command alone does not exit ``0`` fails the step, with the lines of the
  command.

``tests/test_cli_import.py``, ``tests/test_cli_maps.py`` and ``tests/test_cli_plot.py`` run a step
with a real result.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

pytest.importorskip("h5py")

from tether import cli  # noqa: E402
from tether.cli import main  # noqa: E402
from tether.imaging.side_check import DonorSideCheck  # noqa: E402
from tether.project.batch import (  # noqa: E402
    BatchSummary,
    MovieJob,
    MovieResult,
    StageResult,
)
from tether.project.correct import ConditionCorrection, CorrectionSummary  # noqa: E402
from tether.project.extract import ExtractionSummary  # noqa: E402
from tether.services import recipe as recipe_service  # noqa: E402
from tether.services import registry  # noqa: E402
from tether.services.batch import BatchResult  # noqa: E402
from tether.services.compositions import OpenCompositionResult  # noqa: E402
from tether.services.condition_fits import (  # noqa: E402
    FAILED,
    SAVED,
    ConditionFit,
    ConditionFitsResult,
)
from tether.services.correction_commands import CorrectPassResult  # noqa: E402
from tether.services.corrections import CorrectionFailure  # noqa: E402
from tether.services.deeplasi import DeepLasiImportResult, ImportedAcquisition  # noqa: E402
from tether.services.extract import ExtractResult  # noqa: E402
from tether.services.import_movies import (  # noqa: E402
    ImportedMovie,
    ImportFailure,
    ImportResult,
    RegistrationCheck,
)
from tether.services.maps import MapCheckResult, MapCreateResult  # noqa: E402
from tether.services.notices import apparent_e_warning  # noqa: E402
from tether.services.plots import PlotOutcome  # noqa: E402

APPARENT_E = f"  warning: {apparent_e_warning()}."
SWAPPED = DonorSideCheck("swapped", n_molecules=12, n_consistent=1, n_swapped=9)
VOTES = "9 of 10 bleach events are consistent with swapped"
OVER_GATE = "molecules tagged 'low-confidence-registration'."


def _answer(monkeypatch, name: str, *results: Any) -> list[Any]:
    """Make the command ``name`` give ``results`` in turn, the last one again and again.

    Return the list of the requests that it got.
    """
    got: list[Any] = []

    def run(request, **_observers):
        got.append(request)
        return results[min(len(got), len(results)) - 1]

    commands = tuple(
        dataclasses.replace(c, run=run) if c.name == name else c for c in registry.COMMANDS
    )
    monkeypatch.setattr(registry, "COMMANDS", commands)
    return got


def _recipe(folder: Path, name: str, *steps: dict[str, Any]) -> str:
    """Write a recipe with one step of the command ``name`` for each of ``steps``, its fields."""
    path = folder / "recipe.json"
    data = [{"command": name, "version": 1, "fields": fields} for fields in steps]
    text = json.dumps({"format": "tether-recipe", "version": 1, "steps": data})
    path.write_text(text, encoding="utf-8")
    return str(path)


def _warnings(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.lstrip().startswith("warning:")]


# --- a result with a warning, for each command that has one ------------------------------------


def _summary(**fields: Any) -> ExtractionSummary:
    given = {
        "output_path": Path("one.tether"),
        "movie_id": "mov-1",
        "calibration_id": "cal-1",
        "n_molecules": 12,
        "n_control_points": 3,
        "rms_residual": 0.812,
        "low_confidence_registration": True,
        "molecule_tags": ("low-confidence-registration",),
        "registration_source": "native",
        "detection_mode": "both",
        "donor_side_check": SWAPPED,
        "rms_gate": 0.5,
    }
    return ExtractionSummary(**{**given, **fields})


def _import_result(name: str = "a.tif", *failed: ImportFailure) -> ImportResult:
    movie = ImportedMovie(
        movie=name,
        movie_id="mov-1",
        n_molecules=12,
        created=True,
        sources=(),
        frame_time=None,
        donor_side_check=SWAPPED,
        donor_side_note=SWAPPED.describe(),
        registration=RegistrationCheck(
            rms_residual=0.812, rms_gate=0.5, n_control_points=3, low_confidence=True
        ),
    )
    return ImportResult("one.tether", (movie,), failed)


def _fits(*states: str) -> ConditionFitsResult:
    fits = [ConditionFit(f"c{i}", f"C{i}", f"m{i}", state) for i, state in enumerate(states)]
    said = "the movies of C0 have different frame times (0.1 s, 0.2 s)"
    return ConditionFitsResult(Path("one.tether"), "vbconhmm", tuple(fits), warnings=(said,))


def _map(**fields: Any) -> MapCreateResult:
    return MapCreateResult(
        path=Path("m.npz"),
        rms_residual=0.812,
        n_pairs=5,
        coverage=0.5,
        low_confidence=True,
        source_id="src-1",
        **fields,
    )


def _map_check(*, confirmed: bool) -> MapCheckResult:
    said = ("optics: the map has '60x'; the movie has '100x'",)
    return MapCheckResult("map-1", confirmed, (), said, (), confirmed, None)


def _not_drawn() -> OpenCompositionResult:
    shown = _opened(None).composition
    missing = (("WT\n", "the project one\x1b[2J.tether cannot be found"), ("Mut", "no molecules"))
    return OpenCompositionResult(
        Path("c.json"), shown, missing, "the correction state is GAMMA_REVIEW", "no frame time"
    )


def _withheld(*failed: str) -> CorrectPassResult:
    """A pass that left the molecules of ``failed`` at apparent E, and corrected those of "A"."""
    conditions = tuple(
        ConditionCorrection(c, None, None, None, None, 2, 0, 0, 2, True) for c in failed
    )
    corrected = ConditionCorrection("A", 0.1, 1.1, "estimated", "estimated", 2, 2, 0, 0, False)
    n = 2 * len(failed)
    summary = CorrectionSummary(
        2 + n, 2, 0, n, False, False, "s", (corrected, *conditions), None, failed
    )
    failure = CorrectionFailure("GAMMA_REVIEW", failed, False, "k")
    return CorrectPassResult(Path("one.tether"), summary, "GAMMA_REVIEW", failure)


def _opened(refit: str | None) -> Any:
    shown = SimpleNamespace(
        plot="p", project_path="one.tether", model_name=None, states=(), series=(), settings=()
    )
    shown.efficiency, shown.include_rejected = "apparent", False
    return SimpleNamespace(
        path="c.json",
        composition=shown,
        missing=(),
        efficiency_refusal=None,
        rate_refusal=None,
        refit=refit,
    )


def _plotted(refit: str | None, *warnings: str, left: tuple[Path, ...] = ()) -> Any:
    files = SimpleNamespace(
        stem=Path("fig"), paths={}, data_paths={}, provenance_path=Path("fig.provenance.json")
    )
    return SimpleNamespace(
        files=files,
        outcome=PlotOutcome("p", warnings=warnings),
        composition=SimpleNamespace(project_path="one.tether", efficiency="corrected"),
        rules={},
        snapshot=None,
        left_behind=left,
        refit=refit,
    )


def _pair_fields(donor: str, acceptor: str) -> dict[str, Any]:
    return {"movie": donor, "acceptor_movie": acceptor, "output": "one.tether"}


#: ``id: (command, options, fields of the step, result, a part of each warning)``. The names hold a
#: line break or an escape character where the text of the warning can hold a name.
_CASES: dict[str, tuple[str, list[str], dict[str, Any], Any, list[str]]] = {
    "extract": (
        "extract",
        ["extract", "a.tif", "-o", "one.tether"],
        {"movie": "a.tif", "output": "one.tether"},
        ExtractResult(_summary()),
        ["registration RMS 0.812 px exceeds the 0.5 px gate (3 control points)", VOTES],
    ),
    "extract-map-file": (
        "extract",
        ["extract", "a.tif", "-o", "one.tether", "--map", "m\n.npz"],
        {"movie": "a.tif", "output": "one.tether", "map_path": "m\n.npz"},
        ExtractResult(_summary(registration_source="map-file", low_confidence_registration=False)),
        [r"m\n.npz"],
    ),
    "extract-pair": (
        "extract",
        ["extract", "d.tif", "--acceptor-movie", "a\x1b[2J.tif", "-o", "one.tether"],
        _pair_fields("d.tif", "a\x1b[2J.tif"),
        ExtractResult(_summary(low_confidence_registration=False)),
        [r"(a\x1b[2J.tif as the movie and d.tif as --acceptor-movie)"],
    ),
    "import": (
        "import",
        ["import", "a.tif", "--into", "one.tether"],
        {"movies": ["a.tif"], "into": "one.tether"},
        _import_result("a\n.tif"),
        [r"a\n.tif: registration RMS 0.812 px exceeds the 0.5 px gate", VOTES],
    ),
    "each-condition": (
        "idealize --each-condition",
        ["idealize", "one.tether", "--each-condition"],
        {"project": "one.tether"},
        _fits(SAVED),
        ["the movies of C0 have different frame times (0.1 s, 0.2 s).", APPARENT_E],
    ),
    "map": (
        "map",
        ["map", "create", "b.tif", "-o", "m.npz", "--rms-gate", "0.4"],
        {"source": "b.tif", "output": "m.npz", "rms_gate": 0.4},
        _map(),
        ["the RMS residual exceeds the 0.4 px gate"],
    ),
    "map-check": (
        "map check",
        ["map", "check", "m.npz", "a.tif", "--optics", "100x", "--confirm-optics"],
        {"map_path": "m.npz", "movie": "a.tif", "optics": "100x", "confirm_optics": True},
        _map_check(confirmed=True),
        ["the movie has '100x'; confirmed"],
    ),
    "open-composition": (
        "open-composition",
        ["open-composition", "c.json"],
        {"path": "c.json"},
        _opened("The file was saved with another fit of model a\x1b[31m."),
        [r"another fit of model a\x1b[31m."],
    ),
    "plot": (
        "plot",
        ["plot", "c.json", "-o", "fig.svg"],
        {"composition": "c.json", "output": "fig.svg"},
        _plotted(
            "The file was saved with another fit of model m.",
            "The series 'a\n' leaves out 3 molecules of the analysis set.",
            left=(Path("fig.pdf"),),
        ),
        ["another fit of model m.", r"'a\n' leaves out 3 molecules", "Not replaced: fig.pdf."],
    ),
}


@pytest.mark.parametrize("case", _CASES)
def test_a_step_prints_the_warnings_that_its_command_prints_alone(
    tmp_path, monkeypatch, capsys, case
) -> None:
    name, argv, fields, result, parts = _CASES[case]
    monkeypatch.chdir(tmp_path)
    _answer(monkeypatch, name, result)
    assert main(argv) == 0
    alone = _warnings(capsys.readouterr().err)
    assert len(alone) == len(parts)
    assert all(part in line for part, line in zip(parts, alone, strict=True))
    assert all(line.isprintable() for line in alone)

    assert main(["run", _recipe(tmp_path, name, fields)]) == 0
    out, err = capsys.readouterr()
    assert out == f"step 1/1 {name}: done\n"
    assert err.splitlines() == alone


def test_each_command_with_a_rule_is_in_a_test() -> None:
    # A command that gets a rule for its warnings needs a case here, or a test below.
    ruled = {name for name, route in cli._ROUTES.items() if route.warnings is not None}
    # Only a policy makes these warn: tests/test_recipe_correction_policies.py (#2658).
    policy = {"correct bleedthrough"}
    assert ruled - policy == {name for name, *_ in _CASES.values()} | {"batch", "deeplasi-import"}


# --- a result for which the command alone does not exit 0 (#2654) --------------------------------

#: ``id: (command, options, its exit code, fields, result, the message of the step, its lines)``.
_PROBLEMS: dict[str, tuple[str, list[str], int, dict[str, Any], Any, str, list[str]]] = {
    "correct-run": (
        "correct run",
        ["correct", "run", "one.tether"],
        3,
        {"project": "one.tether"},
        _withheld("B\x1b[2J", ""),
        r"corrections unavailable for B\x1b[2J, (no condition): 4 molecule(s) stay at apparent E",
        [r"tether correct run: corrections unavailable for B\x1b[2J, (no condition): a factor was"],
    ),
    "map-check": (
        "map check",
        ["map", "check", "m\n.npz", "a.tif", "--optics", "100x"],
        1,
        {"map_path": "m\n.npz", "movie": "a.tif", "optics": "100x"},
        dataclasses.replace(_map_check(confirmed=False), refusals=("frame size: 4", "other side")),
        "frame size: 4; other side",
        [
            "  warning: optics: the map has '60x'; the movie has '100x'; not confirmed",
            r"tether map check: m\n.npz cannot register a.tif: frame size: 4; other side",
        ],
    ),
    "open-composition": (
        "open-composition",
        ["open-composition", "c.json"],
        1,
        {"path": "c.json"},
        _not_drawn(),
        r"WT\n: the project one\x1b[2J.tether cannot be found; Mut: no molecules; "
        "the correction state is GAMMA_REVIEW; no frame time",
        [
            r"tether open-composition: WT\n: the project one\x1b[2J.tether cannot be found",
            "Mut: no molecules",
            "tether open-composition: the correction state is GAMMA_REVIEW",
            "tether open-composition: no frame time",
        ],
    ),
}


@pytest.mark.parametrize("case", _PROBLEMS)
def test_a_step_fails_with_the_lines_that_its_command_prints_alone(
    tmp_path, monkeypatch, capsys, case
) -> None:
    name, argv, code, fields, result, message, parts = _PROBLEMS[case]
    monkeypatch.chdir(tmp_path)
    ran = _answer(monkeypatch, name, result)
    assert main(argv) == code
    alone = capsys.readouterr().err.splitlines()
    assert len(alone) == len(parts)
    assert all(line.startswith(part) for part, line in zip(parts, alone, strict=True))

    assert main(["run", _recipe(tmp_path, name, fields, fields)]) == 1
    out, err = capsys.readouterr()
    assert out == f"step 1/2 {name}: failed: {message}\n"
    lines = [line.replace(f"{tmp_path.resolve()}{os.sep}", "") for line in err.splitlines()]
    assert lines[:-1] == alone  # a recipe reads a path from its own folder
    assert lines[-1].startswith("tether run: a step failed;")
    assert len(ran) == 2  # the command alone and step 1


def test_each_command_with_a_problem_rule_is_in_a_test() -> None:
    ruled = {name for name, route in cli._ROUTES.items() if route.problems is not None}
    assert ruled == {name for name, *_ in _PROBLEMS.values()}


# --- the two commands that say it on stdout -----------------------------------------------------


def test_a_batch_step_names_the_movies_that_look_swapped_on_stderr(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.tif").write_bytes(b"x")
    swapped = SWAPPED.to_dict()
    results = [
        MovieResult(MovieJob("a.tif", "o/a.tether", name="a\n"), {}, swapped),
        MovieResult(
            MovieJob("d.tif", "o/d.tether", acceptor_path=Path("e.tif")), {}, dict(swapped)
        ),
        MovieResult(MovieJob("c.tif", "o/c.tether"), {}, {**swapped, "verdict": "consistent"}),
    ]
    summary = BatchSummary(results=results, policy="warn", idealize_requested=False)
    _answer(monkeypatch, "batch", BatchResult(summary, Path("o/batch.jsonl")))

    assert main(["batch", "a.tif", "-d", "o", "--quiet"]) == 0
    report, err = capsys.readouterr()
    assert _warnings(err) == []  # the command says it in its report, as before
    said = [line for line in report.splitlines() if "consistent with swapped" in line]
    assert len(said) == 2

    assert main(["run", _recipe(tmp_path, "batch", {"movies": ["a.tif"], "out_dir": "o"})]) == 0
    out, err = capsys.readouterr()
    assert out == "step 1/1 batch: done\n"
    first, second = err.splitlines()
    assert first.startswith(r"  warning: a\n: 9 of 10") and second.startswith("  warning: d: 9 of")
    assert f"  {second.removeprefix('  warning: ').removesuffix('.')}" == said[1]


def test_a_batch_step_names_each_movie_that_was_kept_with_a_flag(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.tif").write_bytes(b"x")
    over = StageResult("extract", "done", "12 molecule(s); low-confidence registration (flagged)")
    few = StageResult("correct", "done", "α=0.100, γ from few clean steps: 1 of 9 (flagged)")
    good = StageResult("extract", "done", "7 molecule(s)")
    results = [
        MovieResult(MovieJob("a.tif", "o/a.tether", name="a\n"), {"extract": over, "correct": few}),
        MovieResult(MovieJob("b.tif", "o/b.tether"), {"extract": good}),
        MovieResult(MovieJob("c.tif", "o/c.tether"), {"extract": good, "correct": few}),
    ]
    summary = BatchSummary(results=results, policy="warn", idealize_requested=False)
    _answer(monkeypatch, "batch", BatchResult(summary, Path("o/batch.jsonl")))

    assert main(["run", _recipe(tmp_path, "batch", {"movies": ["a.tif"], "out_dir": "o"})]) == 0
    out, err = capsys.readouterr()
    assert out == "step 1/1 batch: done\n"
    clean = "correct (α=0.100, γ from few clean steps: 1 of 9)."
    assert err.splitlines() == [
        r"  warning: a\n: flagged: extract (12 molecule(s); low-confidence registration).",
        rf"  warning: a\n: flagged: {clean}",
        f"  warning: c: flagged: {clean}",
    ]


def test_a_deeplasi_import_step_names_the_acquisition_of_each_warning(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    texts = ("the .tdat could not be read\x1b[2J", "two .mat files")
    made = ImportedAcquisition("x_010", "reconstruct", Path("one.tether"), True, warnings=texts)
    bad = dataclasses.replace(made, key="x_011", ok=False, error="E: no", warnings=texts[1:])
    result = DeepLasiImportResult(tmp_path, Path("one.tether"), (made, bad))
    _answer(monkeypatch, "deeplasi-import", result)
    shown = [r"the .tdat could not be read\x1b[2J", "two .mat files"]

    assert main(["deeplasi-import", "in", "-o", "one.tether"]) == 1
    report, err = capsys.readouterr()
    assert _warnings(report) == [f"    warning: {text}" for text in (*shown, shown[1])]
    assert _warnings(err) == []

    fields = {"folder": "in", "output": "one.tether"}
    assert main(["run", _recipe(tmp_path, "deeplasi-import", fields)]) == 1
    out, err = capsys.readouterr()
    assert out.startswith("step 1/1 deeplasi-import: failed: ")
    assert _warnings(err) == [
        f"  warning: x_010: {shown[0]}",
        f"  warning: x_010: {shown[1]}",
        f"  warning: x_011: {shown[1]}",
    ]


# --- which steps print, and how -----------------------------------------------------------------


def test_a_step_whose_result_names_a_failure_prints_its_warnings(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    failed = _import_result("a.tif", ImportFailure("b.tif", "cannot read b.tif"))
    _answer(monkeypatch, "import", failed)
    recipe = _recipe(tmp_path, "import", {"movies": ["a.tif", "b.tif"], "into": "one.tether"})
    assert main(["run", recipe]) == 1
    out, err = capsys.readouterr()
    assert out == "step 1/1 import: failed: 1 movie(s) had a failed stage\n"
    lines = err.splitlines()
    assert len(lines) == 3 and _warnings(err) == lines[:2]
    assert lines[2].startswith("tether run: a step failed;")

    _answer(monkeypatch, "idealize --each-condition", _fits(SAVED, FAILED))
    recipe = _recipe(tmp_path, "idealize --each-condition", {"project": "one.tether"})
    assert main(["run", recipe]) == 1
    said = _warnings(capsys.readouterr().err)
    assert len(said) == 2 and "different frame times" in said[0]
    assert said[1] == APPARENT_E  # as the command alone: after its own warnings


def test_a_step_whose_progress_was_not_recorded_prints_its_warnings(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    _answer(monkeypatch, "map", _map())
    save = recipe_service._save_checkpoint

    def fail_progress(checkpoint, state) -> None:
        if state.completed == 1:
            raise OSError("checkpoint storage is unavailable")
        save(checkpoint, state)

    monkeypatch.setattr(recipe_service, "_save_checkpoint", fail_progress)
    recipe = _recipe(tmp_path, "map", {"source": "b.tif", "output": "m.npz"})
    assert main(["run", recipe]) == 1
    out, err = capsys.readouterr()
    assert out.startswith("step 1/1 map: failed: cannot record recipe progress")
    assert len(_warnings(err)) == 1 and "flagged low-confidence" in err


def test_a_dry_run_a_skipped_step_and_a_count_print_no_warning(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)
    ran = _answer(monkeypatch, "map", _map())
    recipe = _recipe(tmp_path, "map", {"source": "b.tif", "output": "m.npz"})
    assert main(["run", recipe, "--dry-run"]) == 0
    assert capsys.readouterr().err == "" and ran == []
    assert main(["run", recipe]) == 0
    assert len(_warnings(capsys.readouterr().err)) == 1
    assert main(["run", recipe, "--resume"]) == 0
    assert capsys.readouterr() == ("step 1/1 map: skipped\n", "")
    assert len(ran) == 1

    _answer(monkeypatch, "extract", ExtractResult(None, {"partner-in-both": 3}))
    fields = {"movie": "a.tif", "output": "one.tether", "count_only": True}
    assert main(["run", _recipe(tmp_path, "extract", fields)]) == 0
    assert capsys.readouterr().err == ""


def test_the_apparent_e_warning_still_comes_once_in_a_run(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _answer(monkeypatch, "idealize --each-condition", _fits(SAVED))
    steps = ({"project": "one.tether"}, {"project": "two.tether"})
    assert main(["run", _recipe(tmp_path, "idealize --each-condition", *steps)]) == 0
    first, warned, second = capsys.readouterr().err.splitlines()
    assert first == second and "different frame times" in first
    assert warned == APPARENT_E


class _Stream(io.StringIO):
    """A stderr that refuses each line with ``refused`` in it."""

    refused = ""

    def write(self, text: str) -> int:
        if self.refused in text:
            raise BrokenPipeError("Broken pipe")
        return super().write(text)


@pytest.mark.parametrize("refused", ["", "registration RMS"], ids=["each-line", "one-line"])
def test_a_stderr_that_cannot_take_a_line_does_not_stop_the_recipe(
    tmp_path, monkeypatch, capsys, refused
) -> None:
    monkeypatch.chdir(tmp_path)
    ran = _answer(monkeypatch, "import", _import_result())
    recipe = _recipe(
        tmp_path, "import", *({"movies": ["a.tif"], "into": f"{n}.tether"} for n in "ab")
    )
    stream = _Stream()
    stream.refused = refused
    monkeypatch.setattr(sys, "stderr", stream)
    assert main(["run", recipe]) == 0
    assert len(ran) == 2
    assert capsys.readouterr().out == "step 1/2 import: done\nstep 2/2 import: done\n"
    # A line that stderr takes is not lost with the one that it refused.
    assert stream.getvalue().count(VOTES) == (2 if refused else 0)


def test_the_line_of_a_step_is_written_before_its_warnings(tmp_path, monkeypatch) -> None:
    # Of a log that takes both streams: stdout is held back there until it is flushed.
    monkeypatch.chdir(tmp_path)
    _answer(monkeypatch, "map", _map())
    log = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(log, encoding="utf-8"))
    monkeypatch.setattr(sys, "stderr", io.TextIOWrapper(log, encoding="utf-8", write_through=True))
    steps = ({"source": "b.tif", "output": f"{n}.npz"} for n in "ab")
    assert main(["run", _recipe(tmp_path, "map", *steps)]) == 0
    sys.stdout.flush()
    lines = log.getvalue().decode("utf-8").splitlines()
    assert [line.split(":")[0] for line in lines] == ["step 1/2 map", "  warning"] + [
        "step 2/2 map",
        "  warning",
    ]


def test_only_the_progress_of_a_run_gets_the_results(tmp_path, monkeypatch) -> None:
    # A result can hold a figure, so a run of many steps does not keep each one.
    made = _map()
    _answer(monkeypatch, "map", made)
    recipe = recipe_service.read_recipe(
        _recipe(tmp_path, "map", {"source": "b.tif", "output": "m.npz"})
    )
    seen: list[Any] = []
    run = recipe_service.run_recipe(recipe, progress=seen.append)
    assert [outcome.result for outcome in seen] == [made]
    assert [outcome.result for outcome in run.steps] == [None]
    assert run.steps == tuple(seen)  # the result is no part of the comparison
