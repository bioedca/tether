<!--
SPDX-FileCopyrightText: 2026 The Tether Authors <bioedca@u.northwestern.edu>
SPDX-License-Identifier: GPL-3.0-or-later
-->

# 0112 — Every publishing writer holds its destination lock, and one helper names a file

- **Status:** accepted; amends [ADR-0055](0055-gui-session-writer-ownership.md) on the GUI write
  freeze and the file identity
- **Date:** 2026-11-15
- **Deciders:** bioedca
- **PRD anchor:** §5.4 (single writer), §7.10 FR-CONCURRENCY
- **Milestone:** M12
- **Issue:** [#346](https://github.com/bioedca/tether/issues/346), which absorbs
  [#249](https://github.com/bioedca/tether/issues/249) and defect 1 of
  [#257](https://github.com/bioedca/tether/issues/257)

## Context and problem statement

Three writers build a complete project at a temporary sibling and publish it with one
`os.replace`: `extract_movie`, `reconstruct_project` and `import_analysis_only_project`. The
replace gives the destination name a **new inode**. A writer that already holds the project open —
a GUI session, a batch job — keeps its descriptor on the old inode, and every later write it makes
goes to a file that no name points to any more. The single-writer lock (§5.4) did not stop this:
`extract_movie` took an *optional* `publish_guard` that only the batch resume path passed, and the
other two asserted the lock once at the start, which a holder that is this same process passes by
identity alone.

\#249 recorded the defect "conceptually". The regression test this ADR adds
(`test_second_process_cannot_replace_a_project_another_process_holds`) makes it real: on the tree
before this change, process B's `extract_movie(..., overwrite=True)` replaced the project that
process A held, and the test fails there.

Separately, three places each built their own idea of "the same file": the GUI writer registry
(`_project_owner_key`), the guard-sharing check in `lock.py`, and nothing at all in the publish path.
And the lock sidecar is named after the path, so two hard-link names of one project had two
`<file>.lock` files: two processes could each claim one name and write the same HDF5 file (#249).

How does Tether make a destructive publish respect the writer lock, what is the one definition
of "the same file", and how do hard-link names of one file share one writer?

## Decision drivers

- §5.4: one writer at a time; a writer that holds the lock must never lose its file to another.
- A guard that is optional is a guard most callers forget: before this change one production caller
  passed it.
- The GUI session holds the lock under this process's `(host, user, pid)` identity, so any check
  that accepts "this identity already holds it" lets an in-process publish replace the open session.
- #249's decided identity: `(st_dev, st_ino)`, built by one helper only.

## Considered options

1. **Keep the guard optional; document it.** Rejected: that is the state that produced the defect.
2. **Have each writer acquire the lock itself.** Rejected: the CLI, batch and the Deep-LASI wizard
   each hold the destination for different spans (batch holds it from before the existence check to
   after the last stage), so a writer that acquired its own lock would either double-claim or release
   a claim its caller still needs.
3. **Make the guard mandatory for an existing destination, and give callers one strict helper that
   supplies it** (chosen).

## Decision outcome

Chosen option: **3**.

### The mandatory-guard rule

- `extract_movie`, `reconstruct_project` and `import_analysis_only_project` take
  `publish_guard: Callable[[], None] | None`. To replace a path where **any** entry exists they
  require one, and refuse with `PublishGuardRequiredError` (a `LockError`) otherwise — before any
  movie or source I/O, and again at publish time. `extract_movie` reports the first refusal as its
  own `ExtractionError`, like its other input errors.
- With a guard, the guard runs immediately before the one `os.replace`, and an exception from it
  aborts the publish with the destination unchanged.
- Without a guard, a new path is published with `os.link(stage, destination)`, which fails rather
  than replaces when another writer created the destination meanwhile, and the stage is then
  unlinked. Where the filesystem has no hard links, an exclusive create (`O_CREAT | O_EXCL`)
  reserves the name instead, failing the same way, under the destination's writer lock held from
  the reservation to the `os.replace` that fills the placeholder.
- `lock.publish_lock(path)` is the helper callers use. It claims the destination **strictly**
  (`allow_existing_owner=False`) under a process-local reservation, so a lock that this process
  already holds — an open GUI window — is refused like any other. It yields a guard that requires
  the sidecar to carry this claim's nonce, so a steal during a long build stops the publish, and it
  releases the lock nonce-checked on exit.
- Callers: `tether extract --overwrite` holds `publish_lock` across the run. The Deep-LASI wizard
  holds it per acquisition when overwrite is on. Batch keeps its own job-level strict claim for a
  rejected checkpoint (ADR-0056) and holds `publish_lock` for any other overwrite of an existing
  output. Batch's provenance stamp writes only under a writer lock: the job-level claim, or else
  `publish_lock` for just that write, so a writer that opened the project after the job
  published it stops the stamp (a provenance warning). A job whose unguarded extraction fails
  stamps nothing, because the project at its output path may be another writer's.
- `steal_lock` honors the process-local reservation, as `acquire` does, so no thread can steal
  the destination from an active `publish_lock` in the same process.
- `guarded_project_write` (the staged-copy path of the correction, γ, leakage, photobleach and
  idealization writers) takes the canonical file's identity before its copy and refuses to publish
  if the identity changed, so a staged copy of a replaced file never overwrites the newer file.

### The file identity

`lock.file_identity(path)` is the one canonical helper: `(st_dev, st_ino)` of the file `path`
names, following symbolic links, so every hard-link spelling has the same identity in every
process. It returns `None` for a missing path and for a filesystem that reports `st_ino == 0`,
which cannot prove that two names are one file. The GUI registry and the lock module call it; a
test asserts no other source file mentions `st_ino`.

### The GUI write freeze

ADR-0055's freeze list — the controls disabled while background idealization owns the HDF5 file —
now includes the Deep-LASI import, and `import_deeplasi_bundle` refuses while idealization runs.
The import publishes whole projects and could target the loaded one. (The GUI has no extraction
action yet; FR-EXTRACT-UI adds one, and it belongs on the same list.) The import needs no writable
session: each output is written under its own `publish_lock`, which refuses the loaded project
while this shell holds it.

### Hard-link names: two locks

The maintainer chose two locks (2026-11-16), which replaces #249's 2026-08-03 policy of moving the
lock into a per-user directory. That policy conflicted with PRD §5.4 and §7.10: other users and
other OneDrive machines see a writer only through `<file>.lock` beside the project.

- **`<file>.lock` stays beside the project**, unchanged: the cross-user, cross-machine lock and the
  one the read-only banner and the steal flow read.
- **A second lock, the identity lock, joins every name of one file for one user.** It is a JSON
  record in `tether.project.lock.user_lock_dir()` — `%LOCALAPPDATA%\tether\locks`
  on Windows, else `$XDG_STATE_HOME/tether/locks`, `~/Library/Caches/tether/locks` on macOS or
  `~/.local/state/tether/locks` — named by a SHA-256 of `file_identity(path)`. It records which
  name's `<file>.lock` owns the file and with which nonce.
- A record is **live** while that name's `<file>.lock` still carries the record's nonce (a
  corrupt `<file>.lock` counts as live: its owner is unknown). A claim, strict or not, through any
  other name is refused with the holder's `LockedError` while the record is live, also for this
  same process. `assert_writable` refuses another identity the same way, and `read_lock` on a name
  with no `<file>.lock` reports the holder, so the banner shows it.
- **A steal through another name takes over the holder's name too**: the stealer's record lists
  it, `release` and `refresh` reach it, and the ousted writer's nonce checks fail there. A later
  claim through the stealer's own name carries that list forward under its new nonce, so a renewed
  claim still releases every name it holds; if the file has a new inode since, the list is found
  by the nonce the name's `<file>.lock` carried.
- **A guarded replace moves the record with the file.** Every guarded `os.replace` of a project
  (`publish_staged_project`, `guarded_project_write`, the idealization writer) runs inside
  `lock.replacement_identity(stage, destination)`: before the replace, the stage's identity (which
  the replace gives the destination) is recorded under the nonce `<destination>.lock` carries, with
  every name that nonce holds, so a hard link made to the new file is refused at once. A failed
  replace removes that record again; a record left on the old inode is removed unless another name
  still points there.
- **Reaping.** A dead record (its name's lock gone or holding another nonce) never blocks, is
  overwritten by the next claim, and `release` removes every record that carries its nonce (found
  by nonce, since a staged publish moves the file to a new identity) and every dead record. A
  crashed writer's live record is cleared the same way as its `<file>.lock`: an explicit steal
  once the lock is stale.
- One directory-wide guard, `identity.lock.guard`, serializes the records; it is always taken
  before any `<file>.lock` guard.
- **Not covered, by decision:** a hard-link name opened by *another user*, whose identity lock is
  in their own directory (their `<file>.lock` still guards their name); and a file with no usable
  identity — a path that does not exist yet, or a filesystem that reports `st_ino == 0` (some
  network, FUSE and exFAT mounts). There only `<file>.lock` protects the name. Those filesystems
  are also the ones without hard links, so the case #249 reports cannot occur on them. A file
  replaced by a tool other than Tether's guarded writers gets its new identity recorded at the
  holder's next `refresh`.

### Reopening the loaded project

Reopening the loaded project, by its own name or by a hard-link alias, already reused and
refreshed the retained epoch (ADR-0055); with the registry on `file_identity`, a test now covers
the alias spelling too. That closes #257's defect 1.

### Consequences

- Good: a project that any cooperating writer holds can no longer be replaced under it — from
  another process, another thread, or the same process's GUI.
- Good: one definition of "the same file", shared by the lock module and the GUI.
- Trade-off: a library caller that replaced an existing project without a guard now gets
  `PublishGuardRequiredError` (`ExtractionError` from `extract_movie`) and must use `publish_lock`. That is the purpose of the rule.
- Trade-off: `tether extract --overwrite` and the wizard now refuse a project that this user has
  open in a Tether window; the user closes it there first.
- Good: two hard-link names of one file can no longer have two writers in one user's
  processes, and `<file>.lock` still works across users and machines as PRD §5.4 says.
- Trade-off: every claim, refresh and release also reads and writes one small file in the
  per-user directory. A claim fails closed with `OSError` if that directory cannot be made (the
  GUI then opens the project browse-only), and a claim whose record cannot be written releases
  its `<file>.lock` before it raises.
- Enforced by: `tests/test_extract_cli.py` (the two-process regression, refusal before movie I/O,
  the no-replace new-path publish), `tests/test_reconstruct.py` and `tests/test_analysis_import.py`
  (unguarded refusal, guard before replace, foreign lock), `tests/test_lock.py` (identity, strict
  publish lock, steal detection, the single `st_ino` site, the two-process hard-link regression,
  alias steal, reaping, no-identity files, renewal after a replacement, the record moved by a
  guarded publish, the in-process steal refused), `tests/test_project_guarded_publish.py`
  (replaced canonical file), `tests/test_project_batch.py` (batch overwrite and provenance stamp under the lock) and
  `tests/test_shell_load_project.py` (the freeze, alias reopen, the wizard refused on the loaded
  project).

## More information

- [ADR-0055](0055-gui-session-writer-ownership.md) — GUI session ownership and the freeze list.
- [ADR-0056](0056-policy-fail-rejected-extraction-checkpoint.md) — the batch strict claim.
- [ADR-0096](0096-the-lock-guard-is-shared-with-directory-writers.md) — the shared guard.
- `src/tether/project/lock.py` (`file_identity`, `publish_lock`), `src/tether/project/_guarded_publish.py`.

## Amendment, 2026-12-06 — the subset export is a publishing writer (#1667)

The subset export is a fourth writer that builds a complete project at a temporary sibling and
publishes it with one `os.replace`. `export_subset_tether` stages the subset beside `out_path` and
moves it into place. The context above names three writers and leaves this one out. So
`tether export subset SOURCE -o OUT --overwrite` replaced a project that another writer held. It
exited `0` and left that writer on the orphaned file. The check of milestone M12 found the gap on
`main` at `21e6bdf`. The application's export, `tether.services.exports.run_export`, already
published a subset under the `publish_lock` of its destination.

**The rule for this writer.**

- `export_subset_tether` takes `publish_guard: Callable[[], None] | None`. A guard runs once, after
  the subset is complete and closed, immediately before the replace. The order is the
  application's (`tether.services.exports._publish`): `replacement_identity` outside, then
  `holding` on the lock record that `<out_path>.lock` carries, and inside it the guard and the one
  `os.replace`. A steal by another process takes the same lifecycle guard, so it waits for the
  replace to end and cannot land between the check and the move. An exception from the guard
  stops the export, removes the staged file and leaves `out_path` unchanged. A guard with no lock
  record on `out_path` is refused with `LockError`.
- Unlike the three writers above, the function keeps a path without a guard. Without one, it moves
  the subset into place with `os.replace`, as before. Two callers need that path:
    - The application's export passes `overwrite=True` for a placeholder that it made itself. It
      then moves that file onto the destination under the destination's `publish_lock`.
    - A library caller that replaces its own subset, which no writer holds, keeps working
      (`test_overwrite_replaces_an_existing_subset`).

  A mandatory guard would refuse both.
- So the rule is held at the callers. **Each caller in `src/` that can replace an existing project
  holds that project's `publish_lock`.**
    - `tether export subset --overwrite` holds it across the export and passes its check as
      `publish_guard`. This is the span that `tether extract --overwrite` holds. Without
      `--overwrite` the command takes no lock, as before.
    - `run_export` holds it while it moves its staged copy into place.

  A held destination is refused with the holder's `LockedError` before anything is written. The
  command then exits `1` with that message, which names the holder.
- Taking the lock inside the function was not chosen, for the reason that rejects option 2 above:
  the callers hold the destination for different spans.
- Enforced by `tests/test_cli_export_lock.py` and `tests/test_export_subset_lock.py`:
    - the regression: a lock record of another writer, and a real second process that holds the
      lock, give exit `1`, name the holder and leave the bytes and the inode of the destination
      unchanged;
    - the command holds the lock during the export and passes its check as the guard, and a
      takeover during the build stops the publish;
    - the guard runs once on the complete subset just before the replace, and a failed guard
      leaves the destination unchanged;
    - a steal by a second process, started after the check has passed, waits until the replace
      has ended;
    - a scan of `src/` pins each caller of `export_subset_tether`, each with the test that proves
      it holds the lock.

## Amendment, 2026-12-07 — the guarded publish holds the lifecycle guard across its replace (#1720)

`publish_staged_project` ran its guard and then the `os.replace` with no guard of the lock held
between them. `replacement_identity` lets go of its own guard before it yields, and the check of
`publish_lock` compares only the nonce. So a steal by another process could land after the check
passed and before the replace. The publish then replaced the project that the new owner held, and
the caller reported success. The CodeRabbit review of PR #1712 found it, and that pull request
closed it for the subset export only.

**The rule.** A guarded publish runs in the order of the application's export
(`tether.services.exports._publish`) and of `export_subset_tether`:

- `replacement_identity` outside, then `holding` on the lock record that `<destination>.lock`
  carries, and inside it the guard and the one `os.replace`. A steal takes the same lifecycle
  guard, so a steal that starts after the check waits until the replace has ended.
- A record that changed before `holding` is refused there with `LockedError`. One that changed
  before it was read fails the guard inside `holding`.
- With no lock record on the destination, the guard still runs first and reports the loss in its
  own words. A guard that passes anyway is refused with `LockError`, as for the subset export.
- The same order covers the publish of a new path on a filesystem without hard links, which
  holds the destination's `publish_lock` across its reserved name.

This covers `extract_movie` (`tether extract --overwrite`), `reconstruct_project` and
`import_analysis_only_project`, which all publish through `publish_staged_project`. The lock's
design and the guard that `publish_lock` yields are unchanged.

Enforced by `tests/test_project_guarded_publish.py`. In each test, a second process starts a steal
just after the check has passed:

- for `publish_staged_project` and for each of the three callers, the steal is still waiting when
  the replace runs, and the lock then names the thief;
- the same holds for the new-path publish without hard links.

## Amendment, 2026-12-11 — the staged guarded write holds the lifecycle guard across its replace (#1744)

`guarded_project_write` ran its last `check_publish` and then the `os.replace` with no guard of the
lock held between them. So a steal by another process could land between the two, as for
`publish_staged_project` before #1720. The staged copy then replaced the project that the new owner
held, and the writer reported success. The append, the re-extraction and the correction passes all
publish through this function.

**The rule.** The last check and the replace of a staged write run in the order of the amendment
of 2026-12-07:

- `replacement_identity` outside, then `holding` on the lock record that `<project>.lock` carries,
  and inside it the last `check_publish` and the one `os.replace`. A steal that starts after the
  check waits until the replace has ended.
- A corrupt record, or one that vanished before it was read, names no owner to hold. The check
  still runs, and a check that passes anyway is refused with `LockError`.
- With no `<project>.lock`, the project has no lock to hold or to steal, and the caller's check
  runs before the replace, as before. `publish_staged_project` refuses that case, but the guard of
  a staged write can be `assert_writable`, which lets a writer change an unlocked project.

The earlier checks, the nested stage and the lock's design are unchanged. Enforced by
`tests/test_project_guarded_publish.py`: a steal that starts after the last check is still waiting
when the replace runs, an unlocked project publishes, and a corrupt record is refused.

`write_idealization_model` has its own staged replace, with the same window. This amendment does
not cover it: [#1862](https://github.com/bioedca/tether/issues/1862) tracks it.

## Amendment, 2026-12-11 — the idealization writer holds the lifecycle guard across its replace (#1862)

`write_idealization_model` with a `write_guard` ran its last guard and then the `os.replace` of its
staged copy with no guard of the lock held between them. This is the window that the amendment
above closed for `guarded_project_write`. The fit in the application, the batch run and the tMAVEN
return leg each pass a guard, so each publishes its model through this replace.

**The rule.** The writer publishes through the helper of that amendment, so the same order holds:

- `replacement_identity` outside, then `holding` on the lock record that `<project>.lock` carries,
  and inside it the last `write_guard` and the one `os.replace`. A steal that starts after the
  check waits until the replace has ended.
- A corrupt record, or one that vanished before it was read, names no owner to hold. The guard
  still runs, and a guard that passes anyway is refused with `LockError`.
- With no `<project>.lock`, the guard runs before the replace, as before.

The earlier guards, the unguarded in-file path and the lock's design are unchanged. Enforced by
`tests/test_project_guarded_publish.py`: a steal that starts after the last guard is still waiting
when the replace runs, an unlocked project publishes, and a corrupt record is refused.

## Amendment, 2026-12-11 — a publish replaces the reservation that a killed publish left (#1762)

A publish of a new path on a filesystem without hard links reserves the name with an empty file,
under the destination's `publish_lock`. A process that is killed before the `os.replace` leaves that
empty file and a `<destination>.lock` that names the dead process. A later publish without a guard
then refused the name as an existing project, but the empty file is not a readable project. To
clear it, the user had to steal the lock and overwrite, or remove both files by hand. The CodeRabbit
review of PR #1741 found it.

**The rule.** `publish_staged_project` without a guard replaces an abandoned reservation:

- An abandoned reservation is an empty regular file at the destination, whose own
  `<destination>.lock` `lock_recovery` judges `RECOVER`: a process of this user on this computer
  that no longer runs.
  A remote process cannot be probed, so a holder on another computer never makes a reservation
  abandoned (PRD §5.4).
- The publish recovers the lock with `recover_lock`. Under `holding` on the recovered record, it
  checks that the entry is still the same empty file and removes it. Then it releases the lock and
  publishes as for an absent destination, by either route.
- Every other entry is refused as before: a file that is not empty, and an empty file with no lock,
  a corrupt lock, or a lock whose holder still runs, runs on another computer or is another user.
  A recovery that another writer wins leaves the entry, and that entry is refused.

The callers of `publish_staged_project` still refuse an existing output before they build, so this
rule acts only at the publish. [#1874](https://github.com/bioedca/tether/issues/1874) tracks the
callers' early checks. The route with hard links, the `--overwrite` paths and the lock's
design are unchanged. Enforced by `tests/test_project_guarded_publish.py`: a second process is
killed between its reservation and its replace, and a later publish by either route replaces the
empty file. Each entry of the list above is still refused, and its bytes and its lock are unchanged.

## Amendment, 2026-12-23 — clearing an abandoned reservation that stops keeps a retry path (#1881)

The amendment above cleared an abandoned reservation in three steps: it recovered the lock, removed
the empty file under it, and released the recovered lock. That could stop between two steps and lose
what a later publish needs. The CodeRabbit review of PR #1875 found two such cases:

- The removal fails, for example because another program has the empty file open. The recovery had
  already replaced the dead holder's record, and then released its own. An empty file with no lock
  was left, which every later publish refuses.
- The process is killed after it removed the empty file and before it released the lock. No
  destination was left, and the lock named the killed process. A later publish without hard links
  was refused. One with hard links published the project and left the lock beside it.

**The rule.** This replaces the second item of the amendment above. The publish no longer recovers
the lock. It holds the lock's lifecycle guard, and inside it:

- it judges the lock with `lock_recovery`, and checks that the entry is an empty regular file or
  absent. Every lock that is not `RECOVER`, and every other entry, stays as it is.
- it removes the empty file first and `<destination>.lock` last.

So the dead process's record is never replaced, and it stays until the file is gone. A step that
fails or is killed leaves either the reservation as it was or an absent destination beside the dead
lock. A later publish by either route clears both. `tether lock recover` (#1721) clears the second
without a publish. Every other writer takes the same guard to claim the lock, so none can claim it
in between. Only the lock of this name is removed: another hard-link name that the dead process held
keeps its own, for the recovery that records the takeover.

When the lock itself cannot be removed, the destination is already gone, and the publish goes on. It
succeeds with hard links, and without them `publish_lock` refuses the lock that stayed. The lock's
design and `tether lock recover` are unchanged. Enforced by `tests/test_project_guarded_publish.py`:
a process killed between the two removals, a failure of each removal, an entry that appears before
the guard is held, a second hard-link name, and the locks that must stay.

## Amendment, 2026-12-25 — the writers of a new project let an abandoned reservation pass (#1874)

The amendments above act only at the publish, because its callers refused an existing output before
they built anything. So after a killed publish, the next run of the same writer still refused the
name.

**The rule.** `extract_movie`, `reconstruct_project`, `import_analysis_only_project` and
`export_subset_tether`, without overwrite, treat an abandoned reservation as an absent output at
their early check too, and so does the check of `tether export subset`. They ask one function,
`is_abandoned_reservation`, which uses the definition above. It only reads: it takes and recovers no
lock. The publish judges the entry again, and it alone removes the file and the lock. Every other
existing output is refused as before, and the `--overwrite` paths are unchanged.
Three commands that check the output themselves ask the same function
([#2366](https://github.com/bioedca/tether/issues/2366)): `tether deeplasi-import`, `tether import`
and `tether batch --into`. The dry run of `tether batch` asks it too, so its plan says that the
project will be created. `tests/test_killed_publish_commands.py` covers them.
Enforced by `tests/test_project_guarded_publish.py`, for each writer: after a killed publish the
project is written, the file and the lock are unchanged when the publish starts, and each other entry
is refused before the build. `tests/test_cli_export_lock.py` covers the command.

## Amendment, 2026-12-26 — on Windows, a refused replace of a project is tried again (#2370)

Windows refuses an `os.replace` with a `PermissionError` while another program has the destination
open without delete sharing. A guarded write tried its replace once, so one short refusal removed
the staged copy, and a finished fit was lost with it. The replace of the lock file already tried
again for up to 5 s.

**The rule.** In the amendments above, the last check and the one `os.replace` are one step, and on
Windows that step can be tried again:

- The caller's check runs directly before each try. A lock that was lost, or a project that was
  replaced, between two tries stops the write with the same error as before.
- All tries run inside one hold of the lock's lifecycle guard, so a claim or a steal waits until the
  last try has ended. With a `<destination>.lock` that is `holding`. A project with no lock now takes
  the guard too. Before, its check and its replace ran without one.
- A program that takes no guard, such as a sync client, can still change the project or its lock
  between two tries, and not every caller's check sees that. So before each try, the identity, the
  size and the modification time of the project, and the record of its lock, must be what they were
  before the first try. A change stops the write with `LockError`.
- Only a sharing refusal is tried again: a `PermissionError`, or Windows error 5, 32 or 33. Any other
  error, and any error on macOS or Linux, fails at the first try. The lock file and the project use
  one function for this rule, `_replace_with_retry` in `lock.py`.
- No further try starts later than 3 s after the step began, also when the check itself is slow.
  Another process waits only 5 s for the lifecycle guard. With 5 s for both, that process could fail.
  The lock file keeps its 5 s, which include the write of its temporary file.
- A refusal that lasts longer fails the write as before: the refusal is raised, the project is
  unchanged and the staged copy is removed. A permission that is missing for good gives the same
  Windows error, so that failure now comes 3 s later.

This covers `publish_staged_project` with a guard, its new-path publish without hard links,
`guarded_project_write` and `write_idealization_model`. The replaces of exports, compositions, maps,
settings and packages still try once. Enforced by `tests/test_project_guarded_publish.py`, with and
without a lock record: a refusal that ends, one that lasts, a slow check, a lock or a project that is
lost or changed between two tries, any other error, and a real open handle, which Windows itself
refuses. `tests/test_lock.py` covers the two limits.

## Amendment, 2027-01-02 — each staged write holds the transition lock of its project (#2482)

The writer lock keeps other processes out. It does not keep out a second thread of this process that
shares the open project. Such a thread can write a row while a staged write has its copy, and the
replace then removes that row with no message.
[#2407](https://github.com/bioedca/tether/issues/2407) made `record_approval` wait for the transition
lock of the project (`_transition_lock` in `correction_states.py`), a reentrant lock of this process.
But ten staged writers did not take that lock, so an approval recorded beside one of them was lost.

**The rule.** A staged write with a guard holds the transition lock from before its first check and
its copy until its replace has ended. Two functions take the lock, and no caller has to:

- `guarded_project_write` takes it for each writer that stages through it. Some of these writers did
  not have the lock before: the correction, γ and leakage passes, and the correct stage of a batch.
  The append and the re-extraction of a movie, and the append of a reconstruction, did not have it.
  A deposit record, and the upgrade of an old project that gains its source registry, did not have
  it either. The other callers, such as a snapshot or a calibration window, took the lock themselves
  and still do. A nested stage takes nothing, because the enclosing write has the lock.
- `write_idealization_model` makes its own copy, so it takes the lock itself.

**The order.** A thread takes the three locks in this order, and it can leave out any of them:

1. the transition lock of the project;
2. `WINDOW_WRITE_GUARD`, which a write of analysis windows holds;
3. the lifecycle guard of `<project>.lock`, through `holding` or `writing`, which must be held only
   briefly.

A thread that has the second or the third lock therefore starts no staged write. Two threads that
keep to this order for one project cannot each wait for the other.

**Two projects.** A thread that has the transition lock of one project does not wait for that of a
second project. If another thread has the second lock, the acquire is refused with `LockError`. Two
threads that each stage one project inside a stage of the other would otherwise wait with no end. No
writer of Tether does this today: the only second lock that one takes is that of its own stage, which
no other thread knows.

**A fork.** A child process starts with no transition lock. The thread that held one in the parent
is not in the child, so nothing there could release it. The writer lock of the parent still refuses
the child.

**Which writers take the lock.** Each staged write with a guard takes it. So do the writes in place
that must not land between the steps of another write: approvals, labels, categories, a window that
is set through `Project`, correction events, factor versions and the re-key of a condition. The
other writes in place, such as `save_deposit_metadata`, a tag, or a photobleach pass on its own, take
no transition lock. A row that one of them writes beside a staged write of another thread can still
be lost. A write without a guard changes the project in place, and it takes no lock here either.

**How long a thread waits.** It waits for the whole staged write: the copy, the work on the copy and
the replace. A model fit and the extraction of a movie end before the copy, so no thread waits for
them. The correction passes compute on the copy. These times were measured on a cloud computer with
4 cores, in a project of 10,000 molecules with 2,000 frames each:

| Staged write | The lock is held for |
|---|---|
| correct stage of a batch (four passes) | 9.4 s |
| γ | 2.3 s |
| leakage | 2.1 s |
| store of a fit | 1.6 s |
| append of a small movie | 1.0 s |
| corrected FRET | 0.6 s |
| deposit record | 0.2 s |

A larger project or a slower disk takes longer, and a replace that Windows refuses adds up to 3 s.
The window starts no other project write while a background task runs, so today only a script with
two threads waits.

Enforced by `tests/test_project_guarded_publish.py`, `tests/test_project_idealize.py` and
`tests/test_deposits.py`. Each writer that gained the lock has a test: an approval that another
thread records after the copy waits for that lock, and it is in the published project. A staged
write that waits for the transition lock holds neither of the other two and has made no copy. A
thread that has the transition lock can start a staged write. Two threads that nest two projects in
opposite orders both end, and a forked child can take the lock.
