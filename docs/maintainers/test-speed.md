---
description: "Where the time of the GUI and shell tests goes on each test leg: the parts, the twenty slowest tests of each leg, the method and the runs."
---

# How long the tests take

**Who this page is for.** Maintainers and agent sessions who make the tests faster. It assumes that you know pytest and the three test legs of the CI. You need read access to `bioedca/tether`.

The numbers are from 2026-12-24, on `main` at `b7ee931a`. That commit frees each closed window ([#2095](https://github.com/bioedca/tether/issues/2095)). Earlier measurements are much slower and do not compare.

**The largest cost is the main window.** The tests build about 1,090 of them, and that takes about a third of the time of the GUI and shell tests. Theme changes take about 1 %.

## The parts

A second counts in one part only. A part that runs inside a different part is taken out of it. On Windows three workers ran at the same time, so a second of that leg holds about three seconds of this table.

| Part | Linux | macOS | Windows |
| --- | ---: | ---: | ---: |
| Building main windows | 279 s, 33 % | 376 s, 37 % | 603 s, 32 % |
| Opening projects in a window | 106 s, 13 % | 112 s, 11 % | 306 s, 16 % |
| Drawing Analyze plots | 90 s, 11 % | 89 s, 9 % | 183 s, 10 % |
| Events that pytest-qt handles after each phase of a test | 73 s, 9 % | 72 s, 7 % | 137 s, 7 % |
| Building and closing napari viewers | 30 s, 4 % | none | 67 s, 4 % |
| Waits | 42 s, 5 % | 62 s, 6 % | 58 s, 3 % |
| Closing main windows | 10 s, 1 % | 5 s, under 1 % | 35 s, 2 % |
| Collector passes inside tests | 11 s, 1 % | 6 s, under 1 % | 17 s, under 1 % |
| Theme changes | 10 s, 1 % | 11 s, 1 % | 20 s, 1 % |
| Imports | 6 s, under 1 % | 18 s, 2 % | 14 s, under 1 % |
| Everything else in the tests | 194 s, 23 % | 277 s, 27 % | 454 s, 24 % |
| All GUI and shell tests | 850 s | 1,028 s | 1,892 s |
| All tests of the leg | 1,663 s | 1,975 s | 3,638 s |
| Collector passes between all tests | 277 s | 272 s | 576 s |

- The last row is time between the tests, and the rows above it do not include it. The collector is the garbage collector of Python.
- Pytest-qt handles the pending events after the setup, the call and the teardown of each test. Work that a test leaves in the queue shows there.
- A wait is a call of `qtbot`, for example `waitUntil`. On Linux the processor works in 13 s of the 42 s.
- The macOS leg skips the tests that need OpenGL, so it builds no napari viewer.

## The processes and the shifts

The macOS runner has 3 processors and 7 GiB of memory. The other two have 4 processors and 16 GiB. In these runs, Linux and macOS ran six pytest processes one after the other, and Windows ran three shifts of three workers. Since [#2074](https://github.com/bioedca/tether/issues/2074) and [#2075](https://github.com/bioedca/tether/issues/2075), macOS and Linux run three workers for the whole leg. Since [#2602](https://github.com/bioedca/tether/issues/2602), Windows runs four workers for the whole leg. The tables below show the earlier way.

| Process | Linux: time | Linux: GUI and shell tests | Linux: peak memory | macOS: time | macOS: GUI and shell tests | macOS: peak memory |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 398 s | 190 s | 1.05 GiB | 590 s | 349 s | 0.88 GiB |
| 2 | 450 s | 77 s | 1.40 GiB | 433 s | 89 s | 1.56 GiB |
| 3 | 364 s | 168 s | 1.34 GiB | 396 s | 172 s | 1.31 GiB |
| 4 | 290 s | 149 s | 1.10 GiB | 240 s | 96 s | 0.90 GiB |
| 5 | 282 s | 147 s | 0.97 GiB | 382 s | 201 s | 0.84 GiB |
| 6 | 258 s | 119 s | 0.98 GiB | 320 s | 122 s | 0.98 GiB |

| Windows shift | Time | GUI and shell tests of its three workers | Peak memory of its three workers |
| --- | ---: | ---: | ---: |
| 1 | 581 s | 289, 169, 267 s | 1.11, 0.82, 0.70 GiB |
| 2 | 501 s | 301, 204, 162 s | 0.81, 0.85, 0.79 GiB |
| 3 | 476 s | 205, 117, 178 s | 0.79, 1.20, 0.92 GiB |

## The twenty slowest tests

The third column names the largest parts of the test. "Its own steps" is the time in no other part.

### Linux

| Test | Time | Main cost |
| --- | ---: | --- |
| `test_gui_help_links.py::test_every_dialog_of_the_gui_has_a_guide` | 24.1 s | walks the same syntax trees again and again |
| `test_shell_curation_edits.py::test_the_key_line_comes_back_once_the_messages_panel_has_dropped_it` | 17.8 s | posts messages: row heights and log writes |
| `test_analysis_section.py::test_color_name_limits_and_smoothing_change_no_exported_number[population_transition_density]` | 4.2 s | Analyze plots 3.0 s, its own steps 0.9 s |
| `test_shell_movie_panel.py::test_a_movie_whose_open_failed_in_a_rebuild_is_retried_by_the_next_refresh` | 4.1 s | its own steps 1.5 s, napari viewer 0.9 s |
| `test_gui_accessibility_ratchet.py::test_the_ratchet_of_the_movie_viewer` | 4.0 s | imports 1.1 s, napari viewer 1.1 s |
| `test_gui_generation_reconcile.py::test_the_curation_menu_opens_the_page_and_the_shell_writes_the_confirmation` | 4.0 s | napari viewer 1.1 s, imports 1.0 s |
| `test_gui_requirements.py::test_the_correction_controls_say_why_they_are_off` | 4.0 s | imports 1.1 s, napari viewer 1.0 s |
| `test_gui_section_contract.py::test_closing_a_reader_ignores_the_lock_the_writer_holds` | 3.7 s | opening projects 1.4 s, napari viewer 0.6 s |
| `test_shell_movie_panel.py::test_the_frame_link_is_opt_out_in_curate_and_not_a_preference` | 3.5 s | opening projects 1.3 s, napari viewer 0.6 s |
| `test_gui_section_contract.py::test_a_second_close_ignores_a_lock_another_shell_took_since` | 3.3 s | opening projects 1.4 s, napari viewer 0.6 s |
| `test_gui_extraction.py::test_the_real_viewer_shows_the_overlays_as_napari_layers` | 3.3 s | imports 1.0 s, napari viewer 0.9 s |
| `test_shell_lock_recovery.py::test_banner_offers_take_over_once_the_lock_turns_stale` | 3.3 s | wait 2.9 s |
| `test_shell_movie_panel.py::test_a_rebuild_keeps_the_reader_of_a_movie_whose_place_did_not_change` | 2.8 s | its own steps 0.9 s, opening projects 0.7 s |
| `test_shell_movie_panel.py::test_a_rebuild_opens_again_a_movie_whose_file_was_replaced_at_its_path` | 2.8 s | its own steps 0.8 s, opening projects 0.7 s |
| `test_shell_movie_panel.py::test_reopening_builds_one_new_panel` | 2.8 s | opening projects 1.4 s, napari viewer 0.6 s |
| `test_gui_theme.py::test_the_napari_viewer_follows_the_theme` | 2.6 s | theme change 1.7 s, its own steps 0.4 s |
| `test_shell_session_memory.py::test_reset_layout_gives_the_first_start_layout_in_each_section` | 2.5 s | its own steps 1.0 s, main windows 0.8 s |
| `test_shell_movie_panel.py::test_the_curation_keys_act_in_a_floating_movie_dock` | 2.5 s | its own steps 0.9 s, opening projects 0.7 s |
| `test_shell_movie_panel.py::test_a_shorter_trace_of_the_previous_movie_still_jumps` | 2.4 s | opening projects 0.7 s, its own steps 0.6 s |
| `test_shell_movie_panel.py::test_enter_jumps_back_to_the_molecules_spot_and_writes_nothing[Key_Enter]` | 2.3 s | opening projects 0.6 s, its own steps 0.6 s |

### macOS

| Test | Time | Main cost |
| --- | ---: | --- |
| `test_shell_curation_edits.py::test_the_key_line_comes_back_once_the_messages_panel_has_dropped_it` | 81.1 s | posts messages: row heights and log writes |
| `test_analysis_section.py::test_two_selections_are_two_named_removable_series` | 18.1 s | waits until Matplotlib has built its list of fonts |
| `test_gui_help_links.py::test_every_dialog_of_the_gui_has_a_guide` | 14.0 s | walks the same syntax trees again and again |
| `test_shell_session_memory.py::test_hiding_the_project_docks_does_not_change_the_stored_layout[open]` | 3.7 s | main windows 2.1 s, its own steps 1.0 s |
| `test_gui_identity.py::test_identity_is_set_before_the_splash_and_loads_no_scientific_library` | 3.6 s | starts a Python process |
| `test_gui_preferences.py::test_each_change_is_stored_shown_in_its_menu_and_survives_a_restart` | 3.5 s | theme change 2.0 s, main windows 0.9 s |
| `test_gui_extraction.py::test_no_page_a_test_let_go_is_freed_on_a_worker_thread` | 3.5 s | starts a Python process |
| `test_shell_lock_recovery.py::test_banner_offers_take_over_once_the_lock_turns_stale` | 3.4 s | wait 2.8 s |
| `test_shell_session_memory.py::test_reset_layout_gives_the_first_start_layout_in_each_section` | 3.4 s | main windows 1.3 s, its own steps 1.2 s |
| `test_analysis_section.py::test_color_name_limits_and_smoothing_change_no_exported_number[population_transition_density]` | 3.2 s | Analyze plots 2.6 s, its own steps 0.5 s |
| `test_gui_theme.py::test_view_theme_recolours_the_open_window_and_plots` | 3.2 s | theme change 2.7 s |
| `test_gui_ranker_seed.py::test_a_switch_to_another_project_drops_a_pending_seed` | 3.0 s | its own steps 1.4 s, opening projects 0.6 s |
| `test_shell_session_memory.py::test_reopening_a_project_selects_the_molecule_selected_at_close` | 2.9 s | main windows 1.1 s, opening projects 1.0 s |
| `test_gui_preferences.py::test_a_palette_theme_is_stored_and_applied_at_the_next_start` | 2.9 s | theme change 1.5 s, main windows 0.9 s |
| `test_gui_ranker_model.py::test_the_loop_over_two_movies_gives_the_library_model` | 2.7 s | wait 1.1 s, its own steps 0.7 s |
| `test_shell_session_memory.py::test_hiding_the_project_docks_does_not_change_the_stored_layout[closed]` | 2.7 s | main windows 1.4 s, its own steps 0.7 s |
| `test_shell_guided.py::test_curated_traces_with_no_approved_correction_lead_to_the_corrections[mapped-movie]` | 2.3 s | wait 1.0 s, main windows 0.5 s |
| `test_analysis_section.py::test_two_conditions_keep_one_named_model_through_a_fit_an_export_and_a_reopen` | 2.2 s | Analyze plots 0.8 s, its own steps 0.5 s |
| `test_shell_guided.py::test_curated_traces_with_no_approved_correction_lead_to_the_corrections[imported-traces]` | 2.2 s | wait 1.0 s, main windows 0.5 s |
| `test_shell_session_memory.py::test_a_dock_hidden_only_by_its_section_shows_on_the_next_launch` | 2.1 s | main windows 1.2 s, opening projects 0.4 s |

### Windows

| Test | Time | Main cost |
| --- | ---: | --- |
| `test_shell_curation_edits.py::test_the_key_line_comes_back_once_the_messages_panel_has_dropped_it` | 57.3 s | posts messages: row heights and log writes |
| `test_gui_help_links.py::test_every_dialog_of_the_gui_has_a_guide` | 21.4 s | walks the same syntax trees again and again |
| `test_gui_section_contract.py::test_the_section_constructs_on_a_project[curate]` | 14.1 s | imports 6.3 s, napari viewer 4.1 s |
| `test_shell_save_recipe.py::test_save_as_recipe_writes_a_recipe_that_tether_run_runs_on_a_new_copy[movie panel]` | 11.4 s | its own steps 3.7 s, napari viewer 2.3 s |
| `test_shell_calibration.py::test_an_over_gate_map_is_a_warning_not_a_plain_success` | 9.4 s | opening projects 3.5 s, napari viewer 2.4 s |
| `test_shell_movie_panel.py::test_a_movie_whose_open_failed_in_a_rebuild_is_retried_by_the_next_refresh` | 8.9 s | its own steps 3.1 s, napari viewer 2.3 s |
| `test_gui_section_contract.py::test_closing_a_reader_ignores_the_lock_the_writer_holds` | 8.5 s | opening projects 3.0 s, main windows 1.7 s |
| `test_gui_section_contract.py::test_a_second_close_ignores_a_lock_another_shell_took_since` | 7.7 s | opening projects 2.8 s, napari viewer 1.5 s |
| `test_analysis_section.py::test_color_name_limits_and_smoothing_change_no_exported_number[population_transition_density]` | 7.6 s | Analyze plots 6.3 s, its own steps 1.0 s |
| `test_shell_movie_panel.py::test_the_frame_link_is_opt_out_in_curate_and_not_a_preference` | 7.2 s | opening projects 2.7 s, napari viewer 1.5 s |
| `test_gui_accessibility_ratchet.py::test_the_ratchet_of_the_movie_viewer` | 7.1 s | napari viewer 2.0 s, opening projects 1.7 s |
| `test_shell_movie_panel.py::test_reopening_builds_one_new_panel` | 6.4 s | opening projects 3.1 s, napari viewer 1.5 s |
| `test_gui_identity.py::test_shortcut_carries_the_app_id` | 6.3 s | starts PowerShell |
| `test_shell_curation_edits.py::test_finish_and_reopen_draw_the_analyze_layers_again` | 6.2 s | opening projects 3.1 s, its own steps 2.0 s |
| `test_gui_requirements.py::test_the_correction_controls_say_why_they_are_off` | 6.1 s | napari viewer 1.8 s, imports 1.4 s |
| `test_shell_movie_panel.py::test_a_rebuild_keeps_the_reader_of_a_movie_whose_place_did_not_change` | 6.1 s | its own steps 2.1 s, napari viewer 1.4 s |
| `test_shell_movie_panel.py::test_enter_jumps_back_to_the_molecules_spot_and_writes_nothing[Key_Enter]` | 5.9 s | its own steps 1.8 s, opening projects 1.2 s |
| `test_shell_calibration.py::test_a_map_made_in_one_session_is_reloaded_for_a_later_movie` | 5.8 s | main windows 1.7 s, opening projects 1.6 s |
| `test_gui_extraction.py::test_the_real_viewer_shows_the_overlays_as_napari_layers` | 5.5 s | napari viewer 1.9 s, imports 1.6 s |
| `test_shell_session_memory.py::test_reset_layout_gives_the_first_start_layout_in_each_section` | 5.4 s | main windows 1.8 s, its own steps 1.7 s |

## What can be saved

Each row is a saving of more than 30 s on at least one leg.

| Saving | Measured size | Issue |
| --- | --- | --- |
| Run fewer collector passes between tests | 277 s of the Linux leg, 272 s of the macOS leg and 576 worker seconds on Windows go to them | [#2094](https://github.com/bioedca/tether/issues/2094) |
| Build the pages of Prepare when the user opens it | At most 30 % of the time of each window: 80 s on Linux, 120 s on macOS and 180 worker seconds on Windows | [#2260](https://github.com/bioedca/tether/issues/2260) |
| Do not draw the Analyze preview while it is hidden | At most 90 s on Linux, 89 s on macOS and 183 worker seconds on Windows | [#2259](https://github.com/bioedca/tether/issues/2259) |
| Build the list of fonts of Matplotlib once on macOS | Four tests wait for it, 67 s together. Only one of them is a GUI test | [#2264](https://github.com/bioedca/tether/issues/2264) |
| Post the messages of the key-line test faster | 18 s on Linux, 81 s on macOS and 57 s on Windows | [#2153](https://github.com/bioedca/tether/issues/2153) |
| Walk each syntax tree once in the dialog-guide test | 24 s and 43 s in two runs on Linux | [#2258](https://github.com/bioedca/tether/issues/2258) |

These issues have no such saving left after [#2095](https://github.com/bioedca/tether/issues/2095):

- [#1912](https://github.com/bioedca/tether/issues/1912) and [#2089](https://github.com/bioedca/tether/issues/2089), the theme tests: the module `test_gui_theme.py` takes 10 s on Linux, 9 s on macOS and 18 s on Windows
- [#1913](https://github.com/bioedca/tether/issues/1913), the extraction page tests: the module `test_gui_extraction.py` takes 20 s on Linux, 21 s on macOS and 30 s on Windows
- [#1914](https://github.com/bioedca/tether/issues/1914), the tests that reopen the last project: the module `test_shell_reopen_last.py` takes 10 s on Linux, 11 s on macOS and 26 s on Windows

## How it was measured

- **The tests.** The GUI and shell tests are the 2,268 tests of 80 modules. The name of such a module starts with `test_gui_`, `test_shell` or `test_analysis_section`, or it names a dock or a panel.
- **The probe.** A pytest plugin on a branch that never merges (commit `ff2bafbe`, folder `time-probe`) measures each part with a clock on the main thread. It also reads the stack of that thread every 20 ms.
- **The runs.** One run of each leg, with coverage, as in the CI: [Linux and Windows](https://github.com/bioedca/tether/actions/runs/51550618537) and [macOS](https://github.com/bioedca/tether/actions/runs/51550620621). The probe adds about 1 % of the time.
- **The check.** No test has a different outcome from the [CI run of pull request 2191](https://github.com/bioedca/tether/actions/runs/51519904781), which tested the same code.
- **The limits.** One run of a leg is not an average. The Linux leg took 55 minutes in the CI run and 35 minutes in the probe run, because the runners differ in speed. Compare the shares, not the seconds.
