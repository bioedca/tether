# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""A ``/movies`` row whose ``movie_id`` is not valid UTF-8 never escapes as a bare error (#1661).

The per-movie reader keeps one damaged ``/movies/metadata/<movie_id>`` record to its own
movie (#1612), but a row whose ``movie_id`` cannot be decoded has no movie to charge it to.
``read_frame_times_each`` reports it as [`CommandFailed`][tether.services.base.CommandFailed],
the service's own error, and the strict ``read_movie_metadata`` still refuses the store.
"""

from __future__ import annotations

import pytest

h5py = pytest.importorskip("h5py")

from tether.project import movie_metadata as mm  # noqa: E402
from tether.project.core import Project  # noqa: E402
from tether.services.base import CommandFailed, ServiceError  # noqa: E402
from tether.services.movie_import import read_frame_times_each  # noqa: E402

_UNDECODABLE = b"\xff\xfe"


def _project_with_undecodable_row(tmp_path):
    """The issue's three-step reproduction: one ``/movies`` row whose id is not UTF-8."""
    project = Project.create(tmp_path / "demo.tether")
    with h5py.File(project.path, "r+") as f:
        table = f["movies/table"]
        table.resize((1,))
        row = table[0]
        row["movie_id"] = _UNDECODABLE
        table[0] = row
    return project.path


def test_read_frame_times_each_reports_an_undecodable_row_as_command_failed(tmp_path) -> None:
    path = _project_with_undecodable_row(tmp_path)
    with pytest.raises(CommandFailed, match=r"demo\.tether: .*utf-8") as caught:
        read_frame_times_each(path)
    assert isinstance(caught.value, ServiceError)
    assert isinstance(caught.value.__cause__, UnicodeDecodeError)


def test_the_strict_reader_still_refuses_an_undecodable_row(tmp_path) -> None:
    path = _project_with_undecodable_row(tmp_path)
    with pytest.raises(UnicodeDecodeError):
        mm.read_movie_metadata(path)
