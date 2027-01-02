# SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
# SPDX-License-Identifier: GPL-3.0-or-later
"""Make the synthetic demo dataset of the demo videos, or check it against its manifest (#1577).

The tutorial movie of ``scripts/make_tutorial_movie.py`` has three molecules. The demo videos
need data that shows each feature of Tether, so this script makes a larger set. It is first-party
synthetic output and comes from no external dataset. The constructs Demo-A and Demo-B do not
exist.

Make the files in a new folder, or make them again in memory and compare them with the committed
manifest ``docs/reference/demo-data-manifest.json``::

    python scripts/make_demo_dataset.py demo-dataset
    python scripts/make_demo_dataset.py --check

The folder then holds about 860 MB:

* eight movies, two for each of four conditions (construct x ligand),
* ``Demo-beads.tif``, a movie of a bead slide for the channel map,
* ``demo-data-truth.csv``, one row for each molecule,
* ``demo-data-manifest.json``, the size and the SHA-256 checksum of each other file.

Only the manifest is in Git. ``docs/reference/demo-data.md`` describes the files for a user.
[`Values`][] is the one table of the numbers behind them.

**The same bytes on each system.** Each file has its own seed. A picture is a sum of whole
numbers: the shape of a spot and the brightness of a molecule in a frame are both rounded to
integers first. So a last-bit difference in ``exp()`` between two systems cannot change the mean
that a Poisson draw gets, as in the tutorial movie. NumPy and tifffile come from ``conda-lock.yml``.
A different version of one of them can give other bytes.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import math
import sys
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import tifffile

_REPO_ROOT = Path(__file__).resolve().parent.parent
MANIFEST_PATH = _REPO_ROOT / "docs" / "reference" / "demo-data-manifest.json"

TRUTH_NAME = "demo-data-truth.csv"
MANIFEST_NAME = MANIFEST_PATH.name
BEADS_NAME = "Demo-beads.tif"

# --- The kinds of molecules, as the truth table writes them ------------------------------------
STATIC = "static"
DYNAMIC = "dynamic"
STEPS = "bleaching-in-steps"
ONE_DYE = "one-dye"
BLINKING = "blinking-noise"
BRIGHTNESS = "brightness-change"
PROBLEM_KINDS = (STEPS, ONE_DYE, BLINKING, BRIGHTNESS)


@dataclass(frozen=True)
class Condition:
    """One condition: its two factors, and the mean dwell times that the factors give."""

    construct: str
    ligand_nm: int
    #: Mean dwell in the low and in the high FRET state, in frames.
    dwell_low: float
    dwell_high: float

    @property
    def name(self) -> str:
        """The condition part of a movie's file name, in the form that Tether reads."""
        return f"{self.construct}_Ligand_{self.ligand_nm}nM"

    @property
    def high_share(self) -> float:
        """The share of the time that a molecule is in the high state."""
        return self.dwell_high / (self.dwell_low + self.dwell_high)


@dataclass(frozen=True)
class Values:
    """Every number of the dataset. The defaults are the demo dataset itself."""

    # The design. The ligand doubles the dwell in the high state and halves the dwell in the low
    # state. Demo-B is two times slower than Demo-A, with the same share of time in each state.
    conditions: tuple[Condition, ...] = (
        Condition("Demo-A", 0, dwell_low=30, dwell_high=15),
        Condition("Demo-A", 100, dwell_low=15, dwell_high=30),
        Condition("Demo-B", 0, dwell_low=60, dwell_high=30),
        Condition("Demo-B", 100, dwell_low=30, dwell_high=60),
    )
    movies_per_condition: int = 2
    #: Molecules of each kind in one movie.
    counts: dict[str, int] = field(
        default_factory=lambda: {
            STATIC: 40,
            DYNAMIC: 40,
            STEPS: 5,
            ONE_DYE: 5,
            BLINKING: 5,
            BRIGHTNESS: 5,
        }
    )
    #: The seed of the first movie. Each later movie adds 1, and the bead movie has its own.
    first_seed: int = 157701
    bead_seed: int = 157700

    # The frame. The donor half is at the left and the acceptor half is at the right. In a frame
    # of 384 x 192 pixels the spots are so near each other that Tether misses 4 in 10 of them.
    height: int = 256
    half_width: int = 256
    frames: int = 400
    frame_time_s: float = 0.1
    #: Molecules stay this far from each edge of a half, and from each other, in pixels.
    margin: float = 14.0
    min_distance: float = 17.0

    # The signal, in counts.
    background: int = 100
    spot_sigma: float = 1.5
    #: Peak of the donor and the acceptor spot together, when gamma is 1 and nothing leaks.
    brightness: float = 150.0
    brightness_spread: float = 0.15  # each molecule is within this fraction of the mean
    leakage: float = 0.08  # the share of the donor signal that the acceptor half also gets
    gamma: float = 0.7  # the acceptor is detected less well than the donor

    # FRET and bleaching.
    fret_low: float = 0.3
    fret_high: float = 0.7
    bleach_start: int = 30  # no dye bleaches before this frame
    acceptor_lifetime: float = 150.0  # mean, in frames after bleach_start
    donor_lifetime: float = 350.0

    # The problem traces.
    step_gap: tuple[int, int] = (40, 80)  # frames between two bleaching steps
    one_dye_factor: float = 2.0  # so that the leakage makes a spot that Tether finds
    brightness_factor: float = 2.0
    brightness_change_frame: tuple[int, int] = (60, 150)
    blink_bright: float = 25.0  # mean length of a bright and of a dark period, in frames
    blink_dark: float = 8.0
    blink_noise: float = 0.7  # the brightness of each frame changes by up to this fraction

    # The channel map: the acceptor half is turned and scaled about its center, then moved.
    map_rotation_deg: float = 0.3
    map_scale: float = 1.003
    map_shift: tuple[float, float] = (2.0, -1.0)

    # The bead movie.
    beads: int = 110
    bead_frames: int = 50
    bead_brightness: float = 2000.0


VALUES = Values()


@dataclass(frozen=True)
class Molecule:
    """One molecule: what the truth table says about it, and its brightness in each frame."""

    kind: str
    #: The FRET states, in the order in which the molecule is in them.
    states: tuple[float, ...]
    change_frames: tuple[int, ...]
    donor_bleach: tuple[int, ...]  # one frame for each dye, in order; can be after the end
    acceptor_bleach: tuple[int, ...]
    brightness_change: int | None
    donor: np.ndarray  # whole counts at the peak of the spot, one value for each frame
    acceptor: np.ndarray


# --- Random numbers: each one comes from rng.random(), with the math written here --------------


def _between(rng: np.random.Generator, low: int, high: int) -> int:
    """A whole number from *low* to *high* - 1."""
    return low + int(rng.random() * (high - low))


def _lifetime(rng: np.random.Generator, start: int, mean: float) -> int:
    """*start* plus an exponential time with this mean, in whole frames."""
    return start + int(-mean * math.log(1.0 - rng.random()))


def _switching(
    rng: np.random.Generator, frames: int, first: bool, dwell_false: float, dwell_true: float
) -> np.ndarray:
    """A two-state chain, one value for each frame, with these mean dwell times."""
    draws = rng.random(frames)
    state = np.empty(frames, dtype=bool)
    now = first
    for frame in range(frames):
        if frame and draws[frame] < 1.0 / (dwell_true if now else dwell_false):
            now = not now
        state[frame] = now
    return state


# --- The molecules ------------------------------------------------------------------------------


def _signal(
    v: Values,
    brightness: float | np.ndarray,
    efficiency: float | np.ndarray,
    donor_bleach: int,
    acceptor_on: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """The donor and the acceptor peak of one donor-acceptor pair in each frame."""
    donor_on = np.arange(v.frames) < donor_bleach
    e = np.where(acceptor_on, efficiency, 0.0)
    total = np.where(donor_on, brightness, 0.0)
    donor = total * (1.0 - e)
    return donor, v.gamma * total * e + v.leakage * donor


def _molecule(
    rng: np.random.Generator, v: Values, condition: Condition, kind: str, high: bool
) -> Molecule:
    """Draw one molecule. *high* is the FRET state of a molecule that has only one."""
    frames = np.arange(v.frames)
    brightness = v.brightness * (1.0 + v.brightness_spread * (2.0 * rng.random() - 1.0))
    state = v.fret_high if high else v.fret_low
    states: tuple[float, ...] = (state,)
    changes: tuple[int, ...] = ()
    brightness_change = None
    acceptor_bleach = (_lifetime(rng, v.bleach_start, v.acceptor_lifetime),)
    donor_bleach = (_lifetime(rng, v.bleach_start, v.donor_lifetime),)

    if kind == STEPS:
        # Two pairs in one spot. The two acceptors bleach one after the other, then the donors.
        steps = np.cumsum([_between(rng, *v.step_gap) for _ in range(4)]).tolist()
        acceptor_bleach, donor_bleach = tuple(steps[:2]), tuple(steps[2:])
        pairs = [
            _signal(v, brightness, state, d, frames < a)
            for a, d in zip(acceptor_bleach, donor_bleach, strict=True)
        ]
        donor, acceptor = pairs[0][0] + pairs[1][0], pairs[0][1] + pairs[1][1]
    elif kind == ONE_DYE:
        # A donor with no acceptor. Its leakage makes the spot in the acceptor half.
        states, acceptor_bleach = (), ()
        donor, acceptor = _signal(
            v, brightness * v.one_dye_factor, 0.0, donor_bleach[0], frames < 0
        )
    elif kind == BLINKING:
        bright = _switching(rng, v.frames, True, v.blink_dark, v.blink_bright)
        donor, acceptor = _signal(
            v, brightness, state, donor_bleach[0], bright & (frames < acceptor_bleach[0])
        )
        donor = donor * (1.0 + v.blink_noise * (2.0 * rng.random(v.frames) - 1.0))
        acceptor = acceptor * (1.0 + v.blink_noise * (2.0 * rng.random(v.frames) - 1.0))
    elif kind == BRIGHTNESS:
        brightness_change = _between(rng, *v.brightness_change_frame)
        later = brightness_change + v.bleach_start
        acceptor_bleach = (_lifetime(rng, later, v.acceptor_lifetime),)
        donor_bleach = (_lifetime(rng, later, v.donor_lifetime),)
        factor = np.where(frames < brightness_change, 1.0, v.brightness_factor)
        donor, acceptor = _signal(
            v, brightness * factor, state, donor_bleach[0], frames < acceptor_bleach[0]
        )
    elif kind == DYNAMIC:
        # Draw again until the two states both show before the first dye bleaches.
        seen = min(acceptor_bleach[0], donor_bleach[0], v.frames)
        while not changes:
            first = rng.random() < condition.high_share
            path = _switching(rng, v.frames, first, condition.dwell_low, condition.dwell_high)
            changes = tuple((np.flatnonzero(path[1:seen] != path[: seen - 1]) + 1).tolist())
        states = (v.fret_high, v.fret_low) if first else (v.fret_low, v.fret_high)
        efficiency = np.where(path, v.fret_high, v.fret_low)
        donor, acceptor = _signal(
            v, brightness, efficiency, donor_bleach[0], frames < acceptor_bleach[0]
        )
    else:
        donor, acceptor = _signal(
            v, brightness, state, donor_bleach[0], frames < acceptor_bleach[0]
        )
    return Molecule(
        kind=kind,
        states=states,
        change_frames=changes,
        donor_bleach=donor_bleach,
        acceptor_bleach=acceptor_bleach,
        brightness_change=brightness_change,
        donor=np.rint(donor).astype(np.int64),
        acceptor=np.rint(acceptor).astype(np.int64),
    )


def make_molecules(rng: np.random.Generator, v: Values, condition: Condition) -> list[Molecule]:
    """The molecules of one movie, kind by kind.

    The share of the molecules with one state that are in the high state is the share of the time
    that a dynamic molecule of the condition is in it.
    """
    molecules = []
    for kind, count in v.counts.items():
        n_high = round(count * condition.high_share)
        molecules += [_molecule(rng, v, condition, kind, k < n_high) for k in range(count)]
    return molecules


# --- The pictures -------------------------------------------------------------------------------


def make_positions(rng: np.random.Generator, v: Values, count: int) -> np.ndarray:
    """Random donor positions ``(count, 2)`` as ``[x, y]``, each in the middle of a pixel.

    Tether puts each spot on its brightest pixel. Positions between two pixels in both halves
    would give a channel map a residual above the 0.5 pixel limit from the rounding alone.
    """
    points: list[tuple[float, float]] = []
    for _ in range(1000 * count):
        if len(points) == count:
            return np.array(points)
        x = float(round(v.margin + rng.random() * (v.half_width - 1 - 2 * v.margin)))
        y = float(round(v.margin + rng.random() * (v.height - 1 - 2 * v.margin)))
        if all((x - a) ** 2 + (y - b) ** 2 >= v.min_distance**2 for a, b in points):
            points.append((x, y))
    raise ValueError(f"{count} spots do not fit in a {v.half_width} x {v.height} pixel half")


def acceptor_positions(v: Values, donor_xy: np.ndarray) -> np.ndarray:
    """Where the spots at *donor_xy* are in the acceptor half, in steps of 0.01 pixel."""
    center = np.array([(v.half_width - 1) / 2.0, (v.height - 1) / 2.0])
    angle = math.radians(v.map_rotation_deg)
    cos, sin = v.map_scale * math.cos(angle), v.map_scale * math.sin(angle)
    x, y = (donor_xy - center).T
    turned = np.stack([cos * x - sin * y, sin * x + cos * y], axis=1)
    return np.round(turned + center + np.array(v.map_shift), 2)


#: A spot is drawn in a box of 2 * _REACH + 1 pixels, as whole numbers of 1 / 2**_SHIFT.
_REACH = 6
_SHIFT = 12

#: Frames that get their noise in one call. It limits the memory and does not change the numbers.
_BLOCK = 25


def _draw(
    rng: np.random.Generator,
    v: Values,
    spots: Sequence[tuple[float, float, np.ndarray]],
    frames: int,
) -> np.ndarray:
    """Draw the ``(x, y, counts in each frame)`` of *spots*, and add the background and noise."""
    boxes = []
    for x, y, counts in spots:
        left, top = math.floor(x) - _REACH, math.floor(y) - _REACH
        rows, cols = np.mgrid[top : top + 2 * _REACH + 1, left : left + 2 * _REACH + 1]
        shape = np.exp(-((rows - y) ** 2 + (cols - x) ** 2) / (2.0 * v.spot_sigma**2))
        shape = np.rint(shape * (1 << _SHIFT)).astype(np.int64)
        boxes.append((slice(top, rows[-1, 0] + 1), slice(left, cols[0, -1] + 1), shape, counts))
    movie = np.empty((frames, v.height, 2 * v.half_width), dtype=">u2")
    for start in range(0, frames, _BLOCK):
        block = movie[start : start + _BLOCK]
        light = np.zeros(block.shape, dtype=np.int64)
        for rows, cols, shape, counts in boxes:
            light[:, rows, cols] += counts[start : start + _BLOCK, None, None] * shape
        block[:] = rng.poisson(v.background + ((light + (1 << (_SHIFT - 1))) >> _SHIFT))
    return movie


def _tiff(v: Values, movie: np.ndarray) -> bytes:
    """The movie as an ImageJ TIFF, uncompressed, which also records the frame time."""
    buffer = io.BytesIO()
    metadata = {"axes": "TYX", "finterval": v.frame_time_s}
    tifffile.imwrite(buffer, movie, imagej=True, metadata=metadata)
    return buffer.getvalue()


@dataclass(frozen=True)
class MoviePlan:
    """One movie before it is drawn: its name, its condition, its molecules and their places."""

    name: str
    condition: Condition
    molecules: list[Molecule]
    donor_xy: np.ndarray
    acceptor_xy: np.ndarray
    rng: np.random.Generator

    def draw(self, v: Values) -> bytes:
        """The bytes of the movie file. It uses up the random numbers, so call it one time."""
        places = zip(self.donor_xy, self.acceptor_xy, self.molecules, strict=True)
        spots = []
        for (dx, dy), (ax, ay), molecule in places:
            spots.append((dx, dy, molecule.donor))
            spots.append((ax + v.half_width, ay, molecule.acceptor))
        return _tiff(v, _draw(self.rng, v, spots, v.frames))


def plan_movies(v: Values = VALUES) -> Iterator[MoviePlan]:
    """Each movie of the dataset, in order, with its molecules and not yet with its picture."""
    seed = v.first_seed
    for condition in v.conditions:
        for number in range(1, v.movies_per_condition + 1):
            rng = np.random.default_rng(seed)
            seed += 1
            molecules = make_molecules(rng, v, condition)
            donor_xy = make_positions(rng, v, len(molecules))
            yield MoviePlan(
                name=f"{condition.name}_{number:03d}.tif",
                condition=condition,
                molecules=molecules,
                donor_xy=donor_xy,
                acceptor_xy=acceptor_positions(v, donor_xy),
                rng=rng,
            )


def bead_movie(v: Values = VALUES) -> bytes:
    """The bead slide. Each bead shows in the two halves with the same brightness."""
    rng = np.random.default_rng(v.bead_seed)
    donor_xy = make_positions(rng, v, v.beads)
    spots = []
    for (dx, dy), (ax, ay) in zip(donor_xy, acceptor_positions(v, donor_xy), strict=True):
        counts = np.full(v.bead_frames, round(v.bead_brightness * (0.75 + 0.5 * rng.random())))
        spots.append((dx, dy, counts))
        spots.append((ax + v.half_width, ay, counts))
    return _tiff(v, _draw(rng, v, spots, v.bead_frames))


# --- The truth table and the manifest -----------------------------------------------------------

TRUTH_COLUMNS = (
    "movie",
    "molecule",
    "condition",
    "construct",
    "ligand_nM",
    "kind",
    "fret_states",
    "fret_change_frames",
    "donor_bleach_frames",
    "acceptor_bleach_frames",
    "brightness_change_frame",
    "donor_x",
    "donor_y",
    "acceptor_x",
    "acceptor_y",
)


def truth_rows(v: Values, plan: MoviePlan) -> list[dict[str, object]]:
    """The rows of one movie. A dye that does not bleach in the movie has no bleach frame."""

    def frames(values: tuple[int, ...]) -> str:
        return " ".join(str(value) for value in values if value < v.frames)

    return [
        {
            "movie": plan.name,
            "molecule": number,
            "condition": plan.condition.name,
            "construct": plan.condition.construct,
            "ligand_nM": plan.condition.ligand_nm,
            "kind": molecule.kind,
            "fret_states": " ".join(str(state) for state in molecule.states),
            "fret_change_frames": frames(molecule.change_frames),
            "donor_bleach_frames": frames(molecule.donor_bleach),
            "acceptor_bleach_frames": frames(molecule.acceptor_bleach),
            "brightness_change_frame": frames((molecule.brightness_change,))
            if molecule.brightness_change is not None
            else "",
            "donor_x": f"{plan.donor_xy[number - 1, 0]:.2f}",
            "donor_y": f"{plan.donor_xy[number - 1, 1]:.2f}",
            "acceptor_x": f"{plan.acceptor_xy[number - 1, 0]:.2f}",
            "acceptor_y": f"{plan.acceptor_xy[number - 1, 1]:.2f}",
        }
        for number, molecule in enumerate(plan.molecules, start=1)
    ]


def truth_table(v: Values = VALUES) -> bytes:
    """The truth table of every movie, as CSV with a line feed at the end of each line."""
    text = io.StringIO()
    writer = csv.DictWriter(text, TRUTH_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for plan in plan_movies(v):
        writer.writerows(truth_rows(v, plan))
    return text.getvalue().encode("utf-8")


def file_names(v: Values = VALUES) -> list[str]:
    """Every file but the manifest, in the order of the manifest."""
    movies = [
        f"{condition.name}_{number:03d}.tif"
        for condition in v.conditions
        for number in range(1, v.movies_per_condition + 1)
    ]
    return [*movies, BEADS_NAME, TRUTH_NAME]


def make_files(v: Values = VALUES) -> Iterator[tuple[str, bytes]]:
    """Each file but the manifest as ``(name, bytes)``, one at a time."""
    for plan in plan_movies(v):
        yield plan.name, plan.draw(v)
    yield BEADS_NAME, bead_movie(v)
    yield TRUTH_NAME, truth_table(v)


def manifest_entry(name: str, data: bytes) -> dict[str, object]:
    """One file of the manifest."""
    return {"name": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def manifest_bytes(entries: list[dict[str, object]]) -> bytes:
    """The manifest as JSON."""
    manifest = {
        "title": "Tether synthetic demo dataset",
        "description": "Synthetic data. It shows no real sample.",
        "made_by": "scripts/make_demo_dataset.py",
        "source": "https://github.com/bioedca/tether",
        "copyright": "2026 The Tether Authors",
        "license": "CC-BY-4.0",
        "files": entries,
    }
    return (json.dumps(manifest, indent=2) + "\n").encode("utf-8")


def write_dataset(folder: Path, v: Values = VALUES) -> None:
    """Write every file of the dataset into *folder*, the manifest last."""
    folder.mkdir(parents=True, exist_ok=True)
    entries = []
    for name, data in make_files(v):
        (folder / name).write_bytes(data)
        entries.append(manifest_entry(name, data))
        print(f"wrote {name} ({len(data)} bytes)")
    (folder / MANIFEST_NAME).write_bytes(manifest_bytes(entries))
    print(f"wrote {MANIFEST_NAME}")


def check_dataset(v: Values = VALUES) -> list[str]:
    """Make every file again and return the problems against the committed manifest."""
    if not MANIFEST_PATH.is_file():
        return [f"missing: {MANIFEST_PATH.name}"]
    committed = {
        entry["name"]: entry
        for entry in json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))["files"]
    }
    problems = []
    for name, data in make_files(v):
        if committed.pop(name, None) == manifest_entry(name, data):
            print(f"ok: {name}")
        else:
            problems.append(f"stale: {name} differs from the manifest")
    return problems + [f"stale: the script does not make {name}" for name in committed]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "folder",
        nargs="?",
        type=Path,
        help="the folder to write the dataset to (about 860 MB); it is made if it does not exist",
    )
    action.add_argument(
        "--check",
        action="store_true",
        help="make the files again in memory and fail unless each matches the committed manifest",
    )
    args = parser.parse_args(argv)
    if not args.check:
        write_dataset(args.folder)
        return 0
    problems = check_dataset()
    for problem in problems:
        print(problem, file=sys.stderr)
    if problems:
        print(
            f"NumPy {np.__version__} and tifffile {tifffile.__version__} made these files; "
            "conda-lock.yml has the versions of the manifest.",
            file=sys.stderr,
        )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
