# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for the ``tether`` CLI entry point (PRD §7.11, NFR-REPRO)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tether import __version__
from tether.cli import build_parser, main
from tether.extract_choices import DETECTION_MODES, DONOR_SIDES, PREALIGN_MODES


def test_version_flag_reports_git_version(capsys) -> None:
    # ``--version`` exits 0 (argparse) and prints the git-derived app version.
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith("tether ")
    assert __version__ in out


def test_no_args_prints_help_and_succeeds(capsys) -> None:
    rc = main([])
    assert rc == 0
    assert "usage: tether" in capsys.readouterr().out


def test_parser_program_name() -> None:
    assert build_parser().prog == "tether"


def test_batch_requires_out_dir(tmp_path) -> None:
    # ``-d/--out-dir`` is required; argparse exits 2 on a missing required option.
    with pytest.raises(SystemExit) as exc:
        main(["batch", str(tmp_path / "m.tif")])
    assert exc.value.code == 2


def test_batch_gives_movies_with_one_basename_their_own_outputs(tmp_path, monkeypatch) -> None:
    # Two movies with the same basename in different folders would map to the same
    # <out-dir>/<stem>.tether and collide on the checkpoint. Since #653 each output name
    # takes its parent folder instead of the run being refused.
    captured = _capture_run_batch(monkeypatch)
    (tmp_path / "condA").mkdir()
    (tmp_path / "condB").mkdir()
    m1 = tmp_path / "condA" / "movie_010.tif"
    m2 = tmp_path / "condB" / "movie_010.tif"
    m1.write_bytes(b"x")
    m2.write_bytes(b"y")
    out = tmp_path / "out"

    rc = main(["batch", str(m2), str(m1), "--out-dir", str(out), "--no-idealize"])

    assert rc == 0
    assert [(j.movie_path, j.output_path) for j in captured["jobs"]] == [
        (m1, out / "condA__movie_010.tether"),
        (m2, out / "condB__movie_010.tether"),
    ]


def test_batch_isolates_failure_and_exits_nonzero(tmp_path, capsys) -> None:
    # A non-TIFF "movie" makes the extract stage fail; the batch must isolate it
    # (continue-on-error), print an end-of-run summary naming the failure, write a
    # JSONL log, and exit 1 because a stage failed.
    bad = tmp_path / "not_a_movie_010.tif"
    bad.write_bytes(b"not a tiff at all")
    out = tmp_path / "out"

    rc = main(["batch", str(bad), "--out-dir", str(out), "--no-idealize"])

    assert rc == 1
    report = capsys.readouterr().out
    assert "1 movie(s), 0 ok, 1 failed" in report
    assert "not_a_movie_010.tif" in report
    assert (out / "batch-log.jsonl").exists()


# --- Sidecar supervision wiring (PR7-B) --------------------------------------


def _capture_run_batch(monkeypatch):
    """Replace batch.run_batch with a capture stub; return the captured jobs and kwargs.

    The stub also writes one record through the ``log`` it is given, so a test can find
    the file that the batch log writes to.
    """
    import tether.project.batch as batch_mod

    captured: dict[str, object] = {}

    def _fake(jobs, **kwargs):
        captured["jobs"] = list(jobs)
        captured["kwargs"] = kwargs
        kwargs["log"].event(movie="capture", stage="batch", status="done")
        return SimpleNamespace(
            format_report=lambda: "(report)",
            n_failed=0,
            n_deferred=0,
            results=[SimpleNamespace(job=job, stages={}) for job in captured["jobs"]],
        )

    monkeypatch.setattr(batch_mod, "run_batch", _fake)
    return captured


def test_batch_builds_supervision_from_flags(tmp_path, monkeypatch) -> None:
    captured = _capture_run_batch(monkeypatch)
    m = tmp_path / "movie_001.tif"
    m.write_bytes(b"x")
    rc = main(
        [
            "batch",
            str(m),
            "--out-dir",
            str(tmp_path / "out"),
            "--max-restarts",
            "5",
            "--sidecar-timeout",
            "60",
            "--sidecar-python",
            "/x/py",
            "--no-defer",
        ]
    )
    assert rc == 0
    sup = captured["kwargs"]["supervision"]
    assert sup.max_restarts == 5
    assert sup.timeout == 60.0
    assert str(sup.sidecar_python) == "/x/py"
    assert sup.defer_if_unavailable is False


def test_batch_supervision_defaults(tmp_path, monkeypatch) -> None:
    captured = _capture_run_batch(monkeypatch)
    m = tmp_path / "movie_001.tif"
    m.write_bytes(b"x")
    rc = main(["batch", str(m), "--out-dir", str(tmp_path / "out")])
    assert rc == 0
    sup = captured["kwargs"]["supervision"]
    assert sup.max_restarts == 3  # §11.2 default
    assert sup.defer_if_unavailable is True


def test_batch_no_idealize_disables_supervision(tmp_path, monkeypatch) -> None:
    captured = _capture_run_batch(monkeypatch)
    m = tmp_path / "movie_001.tif"
    m.write_bytes(b"x")
    rc = main(["batch", str(m), "--out-dir", str(tmp_path / "out"), "--no-idealize"])
    assert rc == 0
    assert captured["kwargs"]["supervision"] is None
    assert captured["kwargs"]["idealize"] is False


def test_batch_warns_about_conflict_copies_of_each_output(tmp_path, monkeypatch, capsys) -> None:
    # #560 / PRD §5.4: every per-movie project the batch opens is checked for
    # OneDrive/SharePoint conflict siblings, and only a flagged one is named.
    _capture_run_batch(monkeypatch)
    movies = [tmp_path / "movie_001.tif", tmp_path / "movie_002.tif"]
    for movie in movies:
        movie.write_bytes(b"x")
    out = tmp_path / "out"
    out.mkdir()
    (out / "movie_002.tether").write_bytes(b"project")
    (out / "movie_002-DESKTOP-AB12.tether").write_bytes(b"copy")

    rc = main(["batch", *map(str, movies), "--out-dir", str(out), "--no-idealize"])

    assert rc == 0  # advisory: never changes the exit code
    err = capsys.readouterr().err
    assert (
        "  warning: 1 possible OneDrive/SharePoint conflict copy beside movie_002.tether: "
        "movie_002-DESKTOP-AB12.tether." in err
    )
    assert "beside movie_001.tether" not in err
    assert (out / "movie_002-DESKTOP-AB12.tether").read_bytes() == b"copy"


def test_batch_checks_the_projects_it_made_from_a_folder_and_colliding_names(
    tmp_path, monkeypatch, capsys
) -> None:
    # #560: a folder argument and two movies with one file name give output names that
    # the raw arguments do not spell, so the check reads each job's own output path.
    captured = _capture_run_batch(monkeypatch)
    for folder in ("a", "b"):
        (tmp_path / "data" / folder).mkdir(parents=True)
        (tmp_path / "data" / folder / "movie.tif").write_bytes(b"x")
    out = tmp_path / "out"
    out.mkdir()

    assert (
        main(
            ["batch", str(tmp_path / "data"), "--recursive", "--out-dir", str(out), "--no-idealize"]
        )
        == 0
    )
    outputs = [job.output_path for job in captured["jobs"]]
    assert len(set(outputs)) == 2 and out / "movie.tether" not in outputs
    capsys.readouterr()

    flagged = outputs[1]
    copy = flagged.with_name(f"{flagged.stem}-DESKTOP-AB12{flagged.suffix}")
    copy.write_bytes(b"copy")
    assert (
        main(
            ["batch", str(tmp_path / "data"), "--recursive", "--out-dir", str(out), "--no-idealize"]
        )
        == 0
    )

    err = capsys.readouterr().err
    assert f"conflict copy beside {flagged.name}: {copy.name}." in err
    assert f"beside {outputs[0].name}" not in err


# --- Flags that reach the batch run (#730) ----------------------------------


def _log_movies(path) -> list[str]:
    """The movies of the run's own records: the ``input`` mapping records (#653) left out."""
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [r["movie"] for r in records if r["stage"] != "input"]


def test_batch_forwards_tmap_tdat_policy_overwrite_and_log(tmp_path, monkeypatch, capsys) -> None:
    # A batch that dropped --tmap/--tdat would fit a native registration for each
    # movie instead of the imported map, with no message; --log, --overwrite and
    # --policy must reach the run too.
    captured = _capture_run_batch(monkeypatch)
    movies = [tmp_path / "movie_001.tif", tmp_path / "movie_002.tif"]
    for movie in movies:
        movie.write_bytes(b"x")
    tmap, tdat = tmp_path / "beads.tmap", tmp_path / "movie.tdat"
    out, log = tmp_path / "out", tmp_path / "logs" / "night.jsonl"

    rc = main(
        [
            "batch",
            *map(str, movies),
            "--out-dir",
            str(out),
            "--tmap",
            str(tmap),
            "--tdat",
            str(tdat),
            "--policy",
            "fail",
            "--overwrite",
            "--log",
            str(log),
            "--no-idealize",
        ]
    )

    assert rc == 0
    assert [(j.movie_path, j.output_path, j.tmap, j.tdat) for j in captured["jobs"]] == [
        (movies[0], out / "movie_001.tether", tmap, tdat),
        (movies[1], out / "movie_002.tether", tmap, tdat),
    ]
    kwargs = captured["kwargs"]
    assert kwargs["policy"] == "fail"
    assert kwargs["overwrite"] is True
    assert _log_movies(log) == ["capture"]  # the run's log writes to --log ...
    assert not (out / "batch-log.jsonl").exists()  # ... and not to the default path
    assert f"structured log: {log}" in capsys.readouterr().err


def test_batch_forwards_the_map_file_the_condition_and_the_frame_time(
    tmp_path, monkeypatch
) -> None:
    # A batch that dropped one of the three would fit a native registration, or record the
    # condition of the file name or no frame time, with no message (#2644).
    captured = _capture_run_batch(monkeypatch)
    movies = [tmp_path / "movie_001.tif", tmp_path / "movie_002.tif"]
    for movie in movies:
        movie.write_bytes(b"x")
    beads = tmp_path / "beads.npz"
    argv = ["batch", *map(str, movies), "--out-dir", str(tmp_path / "out"), "--no-idealize"]

    given = ["--map", str(beads), "--condition", "wild type", "--frame-time", "0.1"]
    assert main([*argv, *given]) == 0

    assert [(j.map_path, j.condition, j.frame_time) for j in captured["jobs"]] == [
        (beads, "wild type", 0.1)
    ] * 2

    assert main(argv) == 0
    assert [(j.map_path, j.condition, j.frame_time) for j in captured["jobs"]] == [
        (None, None, None)
    ] * 2


def test_batch_refuses_a_map_file_beside_a_tmap_and_names_both(
    tmp_path, monkeypatch, capsys
) -> None:
    captured = _capture_run_batch(monkeypatch)
    movie = tmp_path / "movie_001.tif"
    movie.write_bytes(b"x")
    beads, tmap, out = tmp_path / "beads.npz", tmp_path / "beads.tmap", tmp_path / "out"

    rc = main(["batch", str(movie), "-d", str(out), "--map", str(beads), "--tmap", str(tmap)])

    assert rc == 2
    err = capsys.readouterr().err
    assert str(beads) in err and str(tmap) in err
    assert not captured and not out.exists()


def test_batch_defaults_reach_run_batch(tmp_path, monkeypatch) -> None:
    captured = _capture_run_batch(monkeypatch)
    m = tmp_path / "movie_001.tif"
    m.write_bytes(b"x")
    out = tmp_path / "out"

    rc = main(["batch", str(m), "--out-dir", str(out), "--no-idealize"])

    assert rc == 0
    assert [(j.tmap, j.tdat) for j in captured["jobs"]] == [(None, None)]
    assert captured["kwargs"]["policy"] == "warn"
    assert captured["kwargs"]["overwrite"] is False
    assert _log_movies(out / "batch-log.jsonl") == ["capture"]


def test_batch_real_run_applies_tmap_and_tdat_and_writes_log(tmp_path, monkeypatch, capsys) -> None:
    # `tether batch` on a readable movie, with the real run_batch, extract and correct
    # stages: the profile records the imported map and the detection file.
    for module in ("h5py", "scipy", "skimage", "tifffile"):
        pytest.importorskip(module)
    import h5py  # noqa: PLC0415

    import test_extract_cli as helpers  # noqa: PLC0415
    import tether.project.extract as extract_module  # noqa: PLC0415

    monkeypatch.setattr(
        extract_module, "read_tmap", lambda _path: helpers._synthetic_tmap_channels()
    )
    movie = helpers._make_movie(tmp_path, name="movie_010.tif")
    tmap = tmp_path / "map.tmap"
    tmap.write_bytes(b"stub .tmap; read_tmap is monkeypatched")
    tdat = helpers._write_tdat(tmp_path / "data.tdat", mode_code=2.0)
    out, log = tmp_path / "out", tmp_path / "night.jsonl"

    rc = main(
        [
            "batch",
            str(movie),
            "--out-dir",
            str(out),
            "--tmap",
            str(tmap),
            "--tdat",
            str(tdat),
            "--log",
            str(log),
            "--no-idealize",
        ]
    )

    assert rc == 0, capsys.readouterr()
    with h5py.File(out / "movie_010.tether", "r") as f:
        profile = json.loads(f["/settings/extraction"].attrs["profile_json"])
    assert profile["registration_source"] == "imported"
    assert profile["tmap_source"] == "map.tmap"
    assert profile["tdat_source"] == "data.tdat"
    records = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert ("movie_010", "extract", "done") in [
        (r["movie"], r["stage"], r["status"]) for r in records
    ]


def test_batch_real_run_with_a_map_file_matches_extract(tmp_path, capsys) -> None:
    # The same map file, condition and frame time give a movie the same records from
    # `tether batch` as from `tether extract` (#2644).
    for module in ("h5py", "scipy", "skimage", "tifffile"):
        pytest.importorskip(module)
    import test_batch_map_file as map_helpers  # noqa: PLC0415
    import test_extract_cli as helpers  # noqa: PLC0415

    beads = map_helpers.make_map(tmp_path / "maps")
    movie = helpers._make_movie(tmp_path, name="Bla_wt_010.tif")
    alone, out = tmp_path / "alone.tether", tmp_path / "out"
    given = ["--map", str(beads), "--condition", "wild type", "--frame-time", "0.1"]

    assert main(["extract", str(movie), "-o", str(alone), *given]) == 0, capsys.readouterr()
    rc = main(["batch", str(movie), "--out-dir", str(out), "--no-idealize", *given])
    assert rc == 0, capsys.readouterr()

    expected = map_helpers.movie_records(alone)
    assert map_helpers.movie_records(out / "Bla_wt_010.tether") == expected
    assert expected[movie.name]["frame_time"] == (0.1, "user")


def test_batch_rejects_negative_max_restarts(tmp_path, capsys) -> None:
    m = tmp_path / "movie_001.tif"
    m.write_bytes(b"x")
    rc = main(["batch", str(m), "--out-dir", str(tmp_path / "out"), "--max-restarts", "-1"])
    assert rc == 2
    assert "max_restarts must be >= 0" in capsys.readouterr().err


# --- choice options of ``tether extract`` (#654) -------------------------------------

_CHOICE_FLAGS = [
    ("--donor-side", "donor_side", DONOR_SIDES),
    ("--detection-mode", "detection_mode", DETECTION_MODES),
    ("--prealign", "prealign", PREALIGN_MODES),
]


def _extract_action(dest: str) -> argparse.Action:
    parser = build_parser()
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))  # noqa: SLF001
    extract = sub.choices["extract"]
    return next(a for a in extract._actions if a.dest == dest)  # noqa: SLF001


@pytest.mark.parametrize(("flag", "dest", "allowed"), _CHOICE_FLAGS)
def test_extract_choice_flag_uses_the_library_constants(flag, dest, allowed) -> None:
    # The parser's choices are the very tuples ExtractOptions validates against.
    assert _extract_action(dest).choices is allowed


@pytest.mark.parametrize(("flag", "dest", "allowed"), _CHOICE_FLAGS)
def test_extract_rejects_a_wrong_choice_at_parse_time(
    tmp_path, monkeypatch, capsys, flag, dest, allowed
) -> None:
    # A wrong value is a usage error: exit 2 and the usage line, before the extract
    # handler (and with it any file access) runs.
    import tether.cli as cli  # noqa: PLC0415

    def _no_extract(args):  # pragma: no cover - reached only if parsing let it through
        raise AssertionError("the extract handler ran for a wrong choice value")

    monkeypatch.setattr(cli, "_run_extract", _no_extract)
    out = tmp_path / "out.tether"
    with pytest.raises(SystemExit) as exc:
        main(["extract", str(tmp_path / "movie.tif"), "-o", str(out), flag, "sideways"])
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert err.startswith("usage: tether extract")
    assert f"argument {flag}: invalid choice: 'sideways'" in err
    for value in allowed:
        assert value in err
    assert not out.exists()


def test_extract_detection_mode_default_still_means_not_given() -> None:
    # None tells "no flag" apart from an explicit --detection-mode for the --tdat check.
    args = build_parser().parse_args(["extract", "m.tif", "-o", "o.tether"])
    assert args.detection_mode is None
    assert args.donor_side == "left"
    assert args.prealign == "translation"


def test_extract_help_lists_the_choices(capsys) -> None:
    with pytest.raises(SystemExit):
        main(["extract", "--help"])
    out = capsys.readouterr().out
    for allowed in (DONOR_SIDES, DETECTION_MODES, PREALIGN_MODES):
        assert "{" + ",".join(allowed) + "}" in out


# --- Exit codes (#647) -------------------------------------------------------


def _summary(*movies: dict[str, str], idealize: bool = True):
    """A real ``BatchSummary`` whose movies carry the given ``{stage: status}`` maps."""
    from tether.project.batch import (  # noqa: PLC0415 - keep the batch stack lazy
        BatchSummary,
        MovieJob,
        MovieResult,
        StageResult,
    )

    results = [
        MovieResult(
            job=MovieJob(movie_path=f"movie_{i:03d}.tif", output_path=f"movie_{i:03d}.tether"),
            stages={
                name: StageResult(
                    stage=name,
                    status=status,
                    error="boom" if status == "failed" else None,
                )
                for name, status in stages.items()
            },
        )
        for i, stages in enumerate(movies)
    ]
    return BatchSummary(results=results, policy="warn", idealize_requested=idealize)


_DONE = {"extract": "done", "correct": "done", "idealize": "done"}
_DEFERRED = {"extract": "done", "correct": "done", "idealize": "deferred"}
_FAILED = {"extract": "failed", "correct": "blocked", "idealize": "blocked"}
_NOT_REQUESTED = {"extract": "done", "correct": "done", "idealize": "not-requested"}


def _run_cli_with(monkeypatch, tmp_path, summary, *extra: str) -> int:
    import tether.project.batch as batch_mod  # noqa: PLC0415

    monkeypatch.setattr(batch_mod, "run_batch", lambda jobs, **kwargs: summary)
    movie = tmp_path / "movie_000.tif"
    movie.write_bytes(b"x")
    return main(["batch", str(movie), "--out-dir", str(tmp_path / "out"), *extra])


@pytest.mark.parametrize(
    ("movies", "extra", "expected"),
    [
        pytest.param((_DONE, _DONE), (), 0, id="every-stage-ran"),
        pytest.param((_DONE, _DEFERRED), (), 3, id="one-movie-deferred"),
        pytest.param((_DEFERRED, _DEFERRED), (), 3, id="all-deferred"),
        pytest.param((_FAILED, _DONE), (), 1, id="failed"),
        pytest.param((_FAILED, _DEFERRED), (), 1, id="failed-takes-precedence-over-deferred"),
        pytest.param((_NOT_REQUESTED,), ("--no-idealize",), 0, id="idealize-not-requested"),
    ],
)
def test_batch_exit_code(monkeypatch, tmp_path, capsys, movies, extra, expected) -> None:
    """0 every requested stage ran, 1 a movie failed (wins over 3), 3 a stage deferred."""
    from tether.cli import BATCH_EXIT_MEANINGS  # noqa: PLC0415

    summary = _summary(*movies, idealize="--no-idealize" not in extra)
    rc = _run_cli_with(monkeypatch, tmp_path, summary, *extra)
    assert rc == expected
    out = capsys.readouterr().out.rstrip("\n").splitlines()
    # The final line of the report names the code and what it means.
    assert out[-1] == f"Exit code {expected}: {BATCH_EXIT_MEANINGS[expected]}."


def test_batch_report_states_deferred_stages_on_their_own_line(
    monkeypatch, tmp_path, capsys
) -> None:
    summary = _summary(_DONE, _DEFERRED, _DEFERRED)
    assert summary.n_deferred == 2
    assert _run_cli_with(monkeypatch, tmp_path, summary) == 3
    lines = capsys.readouterr().out.splitlines()
    deferred = [line for line in lines if line.startswith("Deferred:")]
    assert deferred == ["Deferred: idealize in 2 of 3 movie(s); re-run the same command to resume."]


def test_batch_report_has_no_deferred_line_when_nothing_was_deferred(
    monkeypatch, tmp_path, capsys
) -> None:
    assert _run_cli_with(monkeypatch, tmp_path, _summary(_DONE)) == 0
    assert "Deferred:" not in capsys.readouterr().out


def test_batch_help_states_the_four_exit_codes() -> None:
    """``tether batch --help`` lists 0, 1, 2 and 3, one per line, and the precedence."""
    from tether.cli import BATCH_EXIT_MEANINGS  # noqa: PLC0415

    parser = build_parser()
    batch = parser._subparsers._group_actions[0].choices["batch"]  # noqa: SLF001
    text = batch.format_help()
    assert sorted(BATCH_EXIT_MEANINGS) == [0, 1, 2, 3]
    for code, meaning in BATCH_EXIT_MEANINGS.items():
        assert f"  {code}  {meaning}" in text.splitlines()
    assert "1 takes precedence over 3." in text


# --- tether approve --by (#1758) ---------------------------------------------


def test_approve_by_help_and_page_name_the_login_name_it_records(tmp_path, monkeypatch) -> None:
    """``tether approve`` without ``--by`` records the login name, and its help and page say so.

    The default is ``default_labeler``: the operating-system login name, the same default as
    the ``labeler`` of a label written from the command line. The help once named "the curator
    name of new labels", which reads as the curator name set in the application (#1758).
    """
    pytest.importorskip("h5py")
    from tether.project.approvals import read_approvals  # noqa: PLC0415 - keep HDF5 lazy
    from tether.project.core import Project  # noqa: PLC0415

    monkeypatch.setattr("getpass.getuser", lambda: "login-1758")
    project = tmp_path / "exp.tether"
    Project.create(project)
    report = tmp_path / "gamma.json"
    report.write_text('{"gamma": 1.1}', encoding="utf-8")
    argv = ["approve", str(project), "gamma.approve", "--subject", "c1", "--report", str(report)]
    assert main(argv) == 0
    (approval,) = read_approvals(project)
    assert (approval.by, approval.actor) == ("person", "login-1758")

    approve = build_parser()._subparsers._group_actions[0].choices["approve"]  # noqa: SLF001
    (by,) = [a for a in approve._actions if "--by" in a.option_strings]  # noqa: SLF001
    page = Path(__file__).resolve().parents[1] / "docs" / "cli.md"
    section = page.read_text(encoding="utf-8").split("## `tether approve`", 1)[1]
    (row,) = [line for line in section.split("\n## ", 1)[0].splitlines() if "`--by NAME`" in line]
    for text in (by.help, row):
        assert "login name" in text, text
        assert "curator name of new labels" not in text, text


# --- a project folder that refuses the lock guard (#1809) --------------------


@pytest.mark.parametrize(
    "command",
    [
        ["label", "reject", "{project}", "--molecule", "k1", "--reason", "artifact", "--by", "ana"],
        ["approve", "{project}", "gamma.approve", "--subject", "c1", "--report", "{report}"],
    ],
    ids=["label-reject", "approve"],
)
def test_a_folder_that_refuses_the_lock_guard_exits_one_with_one_line(
    tmp_path, monkeypatch, capsys, command
) -> None:
    """Taking the lock creates its guard file beside the project, which may raise ``OSError``.

    A folder the user may read and not write refuses that file with ``PermissionError``. It is
    not a ``LockError``, and ``tether label reject`` and ``tether approve`` once let it out as a
    traceback. Each now says ``cannot take the lock of …`` and exits 1, writing nothing (#1809).
    """
    pytest.importorskip("h5py")
    import hashlib  # noqa: PLC0415

    from tether.project.core import Project  # noqa: PLC0415 - keep HDF5 lazy

    project = tmp_path / "exp.tether"
    Project.create(project)
    report = tmp_path / "gamma.json"
    report.write_text('{"gamma": 1.1}', encoding="utf-8")
    before = hashlib.sha256(project.read_bytes()).hexdigest()

    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", f"{self.path}.lock.guard")

    monkeypatch.setattr(Project, "acquire_lock", refuse)
    argv = [arg.format(project=project, report=report) for arg in command]
    assert main(argv) == 1
    err = capsys.readouterr().err
    assert f"cannot take the lock of {project}: " in err
    assert "Permission denied" in err
    assert "Traceback" not in err
    assert hashlib.sha256(project.read_bytes()).hexdigest() == before
