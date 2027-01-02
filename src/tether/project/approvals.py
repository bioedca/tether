# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""The record of each approval of a step that needs a person (ADR-0102 §4, #899).

Four steps of the workflow need a person: ``map.accept``, ``alpha.confirm``,
``gamma.approve`` and ``fit.select`` ([`APPROVAL_STEPS`][]). A person approves one in the
application or with ``tether approve``; a recipe run approves one only with a policy that
the recipe names. Either way one row of ``/settings/approvals`` records it:

* ``step`` and ``subject`` (the map, the condition, the analysis set);
* ``by`` (``person`` or ``policy``) and ``actor``: the person's name, read as the
  ``labeler`` of a curation label is, or the policy text exactly as the recipe gives it;
* ``recipe_sha256`` and ``recipe_version``: the identity of the recipe that asked for the
  approval, empty for an approval that no recipe run asked for;
* ``report``: the evidence, a JSON object of file name to SHA-256 for the report's JSON
  and each of its PNG images. An approval with no report is refused;
* ``timestamp`` (UTC, ISO 8601) and ``app_version``.

``/settings/approvals`` is a lazily created, append-only compound dataset under the frozen
``/settings`` container, as ``/settings/jobs`` is (ADR-0126), so ``SCHEMA_VERSION`` does not
change and a project from before it reads as having no approval. Only an approval is
recorded: a policy that does not approve (``apparent``, ``fail``, ``stop``) writes no row.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tether.project.core import Project

__all__ = [
    "APPROVAL_STEPS",
    "Approval",
    "find_approval",
    "read_approvals",
    "record_approval",
    "report_files",
]

#: The four approval steps of ADR-0102 §1, and no other.
APPROVAL_STEPS: tuple[str, ...] = ("map.accept", "alpha.confirm", "gamma.approve", "fit.select")

_SETTINGS = "settings"
_DATASET = "approvals"
_FIELDS = (
    "step",
    "subject",
    "by",
    "actor",
    "recipe_sha256",
    "recipe_version",
    "report",
    "timestamp",
    "app_version",
)

# HDF5 refuses to open a file to write while the same process has it open to read. The open is
# tried again until a refusal comes this long after the first one. The longest run of reads of
# a scan took 2.4 s for 10,000 molecules of 1,500 frames.
_READER_REFUSAL = "already open for read-only"
_READER_TIMEOUT_S = 5.0
_READER_POLL_S = 0.02


@dataclass(frozen=True)
class Approval:
    """One stored approval, as [`read_approvals`][] returns it.

    ``recipe_version`` is ``0`` and ``recipe_sha256`` is ``""`` when no recipe run asked
    for the approval. ``report`` maps each evidence file name to its SHA-256.
    """

    step: str
    subject: str
    by: str
    actor: str
    recipe_sha256: str
    recipe_version: int
    report: Mapping[str, str]
    timestamp: str
    app_version: str


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def report_files(report: str | Path) -> dict[str, str]:
    """Return ``{file name: SHA-256}`` for a report's JSON and its PNG images.

    The images are the PNG files beside the JSON whose names start with its stem
    (``gamma.png``, ``gamma-steps.png`` for ``gamma.json``). A PNG that fits the name of
    another report beside it better is an image of that one (``fits-2.png`` of ``fits-2.json``).
    Raise ``ValueError`` when the report is not readable JSON or when an evidence file cannot
    be read.
    """
    path = Path(report)
    if path.suffix.lower() != ".json" or not path.is_file():
        raise ValueError(f"the report must be an existing .json file: {report}")
    try:
        json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"the report {report} is not readable JSON: {exc}") from exc

    def is_of(image: Path, stem: str) -> bool:
        return image.stem == stem or image.stem.startswith(f"{stem}-")

    others = [
        other.stem
        for other in path.parent.glob("*.json")
        if other.stem != path.stem and is_of(other, path.stem)
    ]
    evidence = [path]
    for image in sorted(path.parent.glob("*.png")):
        if is_of(image, path.stem) and not any(is_of(image, stem) for stem in others):
            evidence.append(image)
    files = {}
    for item in evidence:
        try:
            files[item.name] = _sha256(item)
        except OSError as exc:
            raise ValueError(f"cannot read approval evidence {item}: {exc}") from exc
    return files


def _app_version() -> str:
    from tether.io.schema import _app_version as version  # noqa: PLC0415

    return version()


def _text(value: object) -> str:
    return value.decode("utf-8") if isinstance(value, bytes) else str(value)


def _check_approval(step: str, subject: str, by: str, actor: str) -> None:
    """Refuse an unknown step, a blank subject or actor, and a ``by`` that is not known."""
    if step not in APPROVAL_STEPS:
        raise ValueError(f"unknown approval step {step!r} (known: {', '.join(APPROVAL_STEPS)})")
    if not subject.strip():
        raise ValueError("an approval needs a subject")
    if by not in ("person", "policy"):
        raise ValueError(f"an approval is by a 'person' or a 'policy', not {by!r}")
    if not actor.strip():
        raise ValueError(f"a {by} approval needs a name or a policy text")


def _new_approval(
    *,
    step: str,
    subject: str,
    by: str,
    actor: str,
    report: str | Path,
    recipe_sha256: str = "",
    recipe_version: int = 0,
) -> Approval:
    """Return the approval to store, with the checksums of its evidence; write nothing.

    Raises ``ValueError`` as [`record_approval`][] does. A writer that stores another record
    in the same write as the approval (the bleedthrough factor of #926) builds it here and
    appends it with [`_append_approval`][].
    """
    _check_approval(step, subject, by, actor)
    files = report_files(report)
    return Approval(
        step=step,
        subject=subject,
        by=by,
        actor=actor,
        recipe_sha256=recipe_sha256,
        recipe_version=int(recipe_version),
        report=files,
        timestamp=datetime.now(UTC).isoformat(timespec="microseconds"),
        app_version=_app_version(),
    )


def _approval_row(approval: Approval) -> dict[str, str]:
    """Return the text of each field of the row that stores ``approval``, as written."""
    return {
        **{k: str(getattr(approval, k)) for k in _FIELDS},
        "report": json.dumps(dict(approval.report), sort_keys=True),
    }


def _append_approval(settings: object, approval: Approval) -> int:
    """Append ``approval`` to ``approvals`` in the open ``/settings`` group, created on first use.

    The row is built before the dataset grows, and a failed write shrinks it back, so a
    failed append leaves no empty row (the ``/settings/jobs`` idiom). Returns the number of
    rows before the append, which ``_shrink_approvals`` takes to remove it again.
    """
    import h5py  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    row = _approval_row(approval)
    string = h5py.string_dtype(encoding="utf-8")
    dtype = np.dtype([(name, string) for name in _FIELDS])
    block = np.zeros(1, dtype=dtype)
    for name in _FIELDS:
        block[name][0] = row[name]
    if _DATASET not in settings:  # type: ignore[operator]
        settings.create_dataset(_DATASET, shape=(0,), maxshape=(None,), dtype=dtype)  # type: ignore[attr-defined]
    ds = settings[_DATASET]  # type: ignore[index]
    n0 = ds.shape[0]
    ds.resize((n0 + 1,))
    try:
        ds[n0:] = block
    except BaseException:
        ds.resize((n0,))
        raise
    return int(n0)


def _shrink_approvals(settings: object, rows: int) -> None:
    """Remove the rows after the first ``rows`` of ``approvals`` in the open ``/settings`` group.

    A writer that stores another record in the same write as an approval calls it when that
    record fails after the approval was appended (the bleedthrough factor of #926), with the
    count that [`_append_approval`][] returned.
    """
    ds = settings[_DATASET]  # type: ignore[index]
    if ds.shape[0] > rows:
        ds.resize((rows,))


def record_approval(
    project: Project,
    *,
    step: str,
    subject: str,
    by: str,
    actor: str,
    report: str | Path,
    recipe_sha256: str = "",
    recipe_version: int = 0,
) -> Approval:
    """Append one approval to ``/settings/approvals`` and return it.

    Needs a single-writer lock retained by ``project`` until the approval is stored.
    Accepts a step in [`APPROVAL_STEPS`][], a nonempty subject and actor, ``person`` or
    ``policy`` as ``by``, and readable evidence from [`report_files`][]. Invalid values
    raise ``ValueError``.

    The call waits while another thread of this process writes to the project under its
    transition lock, as the store of a scan fit or the selection of the active fit does.
    Such a write replaces the project with a changed copy, and an approval that landed after
    the copy was made would be lost (#2407). A thread that has that lock already can call this.

    HDF5 does not open a file to write while this process has it open to read. When another
    thread reads the project, the call tries again. A refusal 5 s or more after the first one
    raises ``OSError``, and nothing is stored. Other threads can write between two tries, unless
    the caller itself has the transition lock: they then wait for this call.
    """
    import h5py  # noqa: PLC0415

    from tether.project import lock  # noqa: PLC0415
    from tether.project.correction_states import _transition_lock  # noqa: PLC0415

    _check_approval(step, subject, by, actor)
    nonce = project._assert_held_lock()
    held = project._held_lock
    assert held is not None  # established by _assert_held_lock
    approval = _new_approval(
        step=step,
        subject=subject,
        by=by,
        actor=actor,
        report=report,
        recipe_sha256=recipe_sha256,
        recipe_version=recipe_version,
    )
    # The transition lock first: the publish of a staged write takes ``holding`` under it too,
    # and ``holding`` must be held only briefly.
    deadline = None  # from the first refusal, so that a long wait for a lock uses none of it
    while True:
        with _transition_lock(project.path), lock.holding(project.path, held):
            project._assert_writable()
            try:
                f = h5py.File(project.path, "r+")
            except OSError as exc:
                if _READER_REFUSAL not in str(exc):
                    raise
                now = time.monotonic()
                deadline = now + _READER_TIMEOUT_S if deadline is None else deadline
                if now >= deadline:
                    raise
            else:
                with f:
                    project._assert_held_lock(expected_nonce=nonce)
                    _append_approval(f[_SETTINGS], approval)
                return approval
        time.sleep(_READER_POLL_S)  # both locks are free, except one that the caller had before


def read_approvals(path: str | Path) -> list[Approval]:
    """Return every approval of the project at ``path``, oldest first (a read)."""
    import h5py  # noqa: PLC0415

    with h5py.File(path, "r") as f:
        settings = f.get(_SETTINGS)
        if settings is None or _DATASET not in settings:
            return []
        data = settings[_DATASET][()]
    out = []
    for raw in data:
        row = {name: _text(raw[name]) for name in _FIELDS}
        out.append(
            Approval(
                **{
                    **row,
                    "recipe_version": int(row["recipe_version"] or 0),
                    "report": json.loads(row["report"] or "{}"),
                }
            )
        )
    return out


def find_approval(path: str | Path, step: str, subject: str) -> Approval | None:
    """Return the latest approval of ``step`` for ``subject``, or ``None``.

    An ``alpha.confirm`` approval counts only when it pairs with the ``confirm`` row of a
    confirmed bleedthrough factor version of the condition (#1788): the row's ``by``,
    ``actor`` and ``timestamp`` are the approval's, as the factor writer stores them in one
    write ([`tether.project.leakage_factors`][]). An ``alpha.confirm`` approval with no such
    row confirms no factor and is not returned: one that a process left when it died
    between the two rows, and one recorded on its own, which names no α. So the result is
    the approval of the condition's latest confirmed factor version, or ``None``.
    [`read_approvals`][] still returns every row.
    """
    paired = None
    if step == "alpha.confirm":
        from tether.project.leakage_factors import _confirmations  # noqa: PLC0415

        paired = _confirmations(path)
    for approval in reversed(read_approvals(path)):
        if approval.step != step or approval.subject != subject:
            continue
        if paired is None or (subject, approval.by, approval.actor, approval.timestamp) in paired:
            return approval
    return None
