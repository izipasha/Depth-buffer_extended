#!/usr/bin/env python3
"""Build generic_depth_ex.cpp from clean crosire/reshade upstream.

Usage (CI):
  python GenericDepthEx/make_ex.py \
    --src reshade-main/examples/09-depth/generic_depth_addon.cpp \
    --dst GenericDepthEx/generic_depth_ex.cpp

Also applies: depth buffer switch debounce (SwitchDelayFrames, default 30),
automatic RESHADE_DEPTH_INPUT_IS_REVERSED preprocessor toggle (AutoSetReversed,
default true), and per-game auto profiles (see GAME_PROFILES below).
Periodic auto refresh is off by default.

Applies: lowest_vertices/lowest_drawcalls heuristics, empty-stats guard,
inverted copy logic, FilterReversed config + UI, custom resolution RANGE filter
(min/max width + height), NAME rename to Generic Depth Ex.
Fails loudly if upstream drifted (pattern not found).

Line endings: the upstream checkout may use CRLF (e.g. actions/checkout on
windows-2022 with core.autocrlf=true) or LF. Input is normalized to LF via
universal newlines and output is always written as LF, so the same patterns
work regardless of platform.
"""

import argparse
import sys

# ---------------------------------------------------------------------------
# АВТО-ПРОФИЛИ ИГР: одна игра = одна строка. После правки пересоберите аддон.
#
# (exe,  DepthCopyBeforeClears, DepthCopyAtClearIndex, FilterReversed, DrawStatsHeuristic)
#
#   DepthCopyBeforeClears: 0 = выкл, 1 = перед очисткой, 2 = ещё и перед fullscreen draw
#   DepthCopyAtClearIndex: 0 = авто, 1, 2, ... = номер очистки, -1 = последняя
#   FilterReversed:        0 = любой, 1 = только reversed, 2 = без reversed
#   DrawStatsHeuristic:    0 = default, 1 = больше вершин, 2 = больше draw calls,
#                          3 = меньше вершин, 4 = меньше draw calls
# ---------------------------------------------------------------------------
GAME_PROFILES = [
    ("left4dead.exe", 1, 0, 0, 1),
    ("left4dead2.exe", 1, 0, 0, 1),
]


def profile_table():
    rows = []
    seen = set()
    for exe, copy, index, reversed_, heuristic in GAME_PROFILES:
        if exe.lower() in seen:
            raise SystemExit(f"FAIL: duplicate profile for {exe}")
        seen.add(exe.lower())
        if copy not in (0, 1, 2) or reversed_ not in (0, 1, 2) or heuristic not in range(5):
            raise SystemExit(f"FAIL: bad value in profile for {exe}")
        name = "".join(
            c if 32 <= ord(c) < 127 and c not in '\\"' else f"\\u{ord(c):04x}" for c in exe
        )
        rows.append(f'\t{{ L"{name}", {copy}, {int(index)}, {reversed_}, {heuristic} }},\n')
    return "".join(rows)

REPLACEMENTS = [
    # 1. enum lowest heuristics
    (
        "prefer_vertices = 0,\n\tvertices,\n\tdrawcalls\n};",
        "prefer_vertices = 0,\n\tvertices,\n\tdrawcalls,\n\tlowest_vertices,\n\tlowest_drawcalls\n};",
    ),
    # 2. s_reversed_filtering global
    (
        "static unsigned int s_custom_resolution_filtering[2] = {};\n",
        "static unsigned int s_custom_resolution_filtering[2] = {};\n// Filter by reversed depth buffer detection (0 = any, 1 = prefer reversed, 2 = exclude reversed)\nstatic unsigned int s_reversed_filtering = 0;\n// Automatically set RESHADE_DEPTH_INPUT_IS_REVERSED based on detected depth buffer\nstatic bool s_auto_set_reversed = true;\n",
    ),
    # 3a. operator> empty guard (unique context with function head)
    (
        "\tbool operator>(const draw_stats &other) const\n\t{\n\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::vertices)",
        "\tbool operator>(const draw_stats &other) const\n\t{\n\t\tconst bool is_empty = vertices == 0 && drawcalls == 0;\n\t\tconst bool other_empty = other.vertices == 0 && other.drawcalls == 0;\n\t\tif (is_empty != other_empty)\n\t\t\treturn other_empty; // Any real stats are better than empty, regardless of heuristic\n\n\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::vertices)",
    ),
    # 3b. lowest branches (unique: drawcalls branch + closing brace + empty line + return)
    (
        "\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::drawcalls)\n\t\t\treturn drawcalls > other.drawcalls;\n\n\t\treturn (drawcalls_indirect",
        "\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::drawcalls)\n\t\t\treturn drawcalls > other.drawcalls;\n\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::lowest_vertices)\n\t\t\treturn vertices < other.vertices;\n\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::lowest_drawcalls)\n\t\t\treturn drawcalls < other.drawcalls;\n\n\t\treturn (drawcalls_indirect",
    ),
    # 4. inverted copy logic (full block incl. original do_copy line)
    (
        "\t\t\tif (s_force_clear_index.first == 0)\n\t\t\t{\n\t\t\t\t// Use greater equals operator here to handle case where the same scene is first rendered into a shadow map and then for real (e.g. Mirror's Edge main menu)\n\t\t\t\tdo_copy = current_stats.vertices >= state.best_copy_stats.vertices || (op == clear_op::fullscreen_draw && current_stats.drawcalls >= state.best_copy_stats.drawcalls);\n\t\t\t}",
        "\t\t\tif (s_force_clear_index.first == 0)\n\t\t\t{\n\t\t\t\tif (s_draw_stats_heuristic == draw_stats_heuristic::lowest_vertices || s_draw_stats_heuristic == draw_stats_heuristic::lowest_drawcalls)\n\t\t\t\t{\n\t\t\t\t\tconst bool best_empty = state.best_copy_stats.vertices == 0 && state.best_copy_stats.drawcalls == 0;\n\t\t\t\t\t// Inverted logic for lowest heuristics: keep the smallest workload (e.g. for UI / small depth buffers)\n\t\t\t\t\tdo_copy = best_empty || current_stats.vertices <= state.best_copy_stats.vertices || (op == clear_op::fullscreen_draw && current_stats.drawcalls <= state.best_copy_stats.drawcalls);\n\t\t\t\t}\n\t\t\t\telse\n\t\t\t\t{\n\t\t\t\t\t// Use greater equals operator here to handle case where the same scene is first rendered into a shadow map and then for real (e.g. Mirror's Edge main menu)\n\t\t\t\t\tdo_copy = current_stats.vertices >= state.best_copy_stats.vertices || (op == clear_op::fullscreen_draw && current_stats.drawcalls >= state.best_copy_stats.drawcalls);\n\t\t\t\t}\n\t\t\t}",
    ),
    # 5a. clamp heuristic after config load
    (
        'reshade::get_config_value(nullptr, "DEPTH", "DrawStatsHeuristic", reinterpret_cast<unsigned int &>(s_draw_stats_heuristic));\n',
        'reshade::get_config_value(nullptr, "DEPTH", "DrawStatsHeuristic", reinterpret_cast<unsigned int &>(s_draw_stats_heuristic));\n\tif (s_draw_stats_heuristic > draw_stats_heuristic::lowest_drawcalls)\n\t\ts_draw_stats_heuristic = draw_stats_heuristic::prefer_vertices;\n',
    ),
    # 5b. FilterReversed + AutoSetReversed config load
    (
        'reshade::get_config_value(nullptr, "DEPTH", "FilterFormat", s_format_filtering);\n',
        'reshade::get_config_value(nullptr, "DEPTH", "FilterFormat", s_format_filtering);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterReversed", s_reversed_filtering);\n\treshade::get_config_value(nullptr, "DEPTH", "AutoSetReversed", s_auto_set_reversed);\n',
    ),
    # 6. reversed filter in selection loop (full aspect_ratio check context)
    (
        "\t\tif (s_aspect_ratio_heuristic != aspect_ratio_heuristic::none && !check_aspect_ratio(static_cast<float>(info.desc.texture.width), static_cast<float>(info.desc.texture.height), static_cast<float>(frame_width), static_cast<float>(frame_height)))\n\t\t\tcontinue; // Not a good fit\n",
        "\t\tif (s_aspect_ratio_heuristic != aspect_ratio_heuristic::none && !check_aspect_ratio(static_cast<float>(info.desc.texture.width), static_cast<float>(info.desc.texture.height), static_cast<float>(frame_width), static_cast<float>(frame_height)))\n\t\t\tcontinue; // Not a good fit\n\n\t\t// Filter by reversed depth buffer detection\n\t\tconst bool is_reversed = info.last_frame_stats.reversed_clear_value;\n\t\tif (s_reversed_filtering == 1 && !is_reversed)\n\t\t\tcontinue; // Only allow reversed\n\t\tif (s_reversed_filtering == 2 && is_reversed)\n\t\t\tcontinue; // Exclude reversed\n",
    ),
    # 7. heuristic combo items
    (
        '\t\t"Default",\n\t\t"Higher vertices",\n\t\t"Higher draw calls"\n\t};',
        '\t\t"Default",\n\t\t"Higher vertices",\n\t\t"Higher draw calls",\n\t\t"Lowest vertices",\n\t\t"Lowest draw calls"\n\t};',
    ),
    # 8. reversed combo UI + AutoSetReversed checkbox (full FilterFormat combo block)
    (
        '\tif (ImGui::Combo("Filter by depth buffer format", reinterpret_cast<int *>(&s_format_filtering), depth_format_items, static_cast<int>(std::size(depth_format_items))))\n\t{\n\t\treshade::set_config_value(nullptr, "DEPTH", "FilterFormat", s_format_filtering);\n\t\tforce_reset = true;\n\t}\n',
        '\tif (ImGui::Combo("Filter by depth buffer format", reinterpret_cast<int *>(&s_format_filtering), depth_format_items, static_cast<int>(std::size(depth_format_items))))\n\t{\n\t\treshade::set_config_value(nullptr, "DEPTH", "FilterFormat", s_format_filtering);\n\t\tforce_reset = true;\n\t}\n\n\tconst char *const reversed_items[] = {\n\t\t"Any",\n\t\t"Prefer reversed",\n\t\t"Exclude reversed"\n\t};\n\tif (ImGui::Combo("Filter by reversed depth", reinterpret_cast<int *>(&s_reversed_filtering), reversed_items, static_cast<int>(std::size(reversed_items))))\n\t{\n\t\treshade::set_config_value(nullptr, "DEPTH", "FilterReversed", s_reversed_filtering);\n\t\tforce_reset = true;\n\t}\n\tif (ImGui::Checkbox("Auto-set RESHADE_DEPTH_INPUT_IS_REVERSED", &s_auto_set_reversed))\n\t{\n\t\treshade::set_config_value(nullptr, "DEPTH", "AutoSetReversed", s_auto_set_reversed);\n\t\tforce_reset = true;\n\t}\n',
    ),
    # 9a. NAME rename
    (
        'extern "C" __declspec(dllexport) const char *NAME = "Generic Depth";',
        'extern "C" __declspec(dllexport) const char *NAME = "Generic Depth Ex";',
    ),
    # 9b. DESCRIPTION rename
    (
        'extern "C" __declspec(dllexport) const char *DESCRIPTION = "Automatic depth buffer detection that works in the majority of games.";',
        'extern "C" __declspec(dllexport) const char *DESCRIPTION = "Extended depth buffer detection (lowest heuristics + reversed filter + auto reversed toggle). Disable built-in \'Generic Depth\' when using this.";',
    ),
    # 10. aspect enum: custom resolution RANGE mode (appended last, value 5)
    (
        "match_resolution_exactly,\n\tmatch_custom_resolution_exactly\n};",
        "match_resolution_exactly,\n\tmatch_custom_resolution_exactly,\n\tmatch_custom_resolution_range\n};",
    ),
    # 11. range filter bounds (0 = no bound on that side)
    (
        "static unsigned int s_format_filtering = 0;\n",
        "static unsigned int s_format_filtering = 0;\n// Custom width/height range filter (0 = no bound on that side)\nstatic unsigned int s_custom_resolution_range_min[2] = {};\nstatic unsigned int s_custom_resolution_range_max[2] = {};\n",
    ),
    # 12. range check in check_aspect_ratio
    (
        "\tif (s_aspect_ratio_heuristic == aspect_ratio_heuristic::match_custom_resolution_exactly)\n\t\treturn width_to_check == s_custom_resolution_filtering[0] && height_to_check == s_custom_resolution_filtering[1];\n",
        "\tif (s_aspect_ratio_heuristic == aspect_ratio_heuristic::match_custom_resolution_exactly)\n\t\treturn width_to_check == s_custom_resolution_filtering[0] && height_to_check == s_custom_resolution_filtering[1];\n\tif (s_aspect_ratio_heuristic == aspect_ratio_heuristic::match_custom_resolution_range)\n\t\treturn (s_custom_resolution_range_min[0] == 0 || width_to_check >= s_custom_resolution_range_min[0]) &&\n\t\t\t(s_custom_resolution_range_max[0] == 0 || width_to_check <= s_custom_resolution_range_max[0]) &&\n\t\t\t(s_custom_resolution_range_min[1] == 0 || height_to_check >= s_custom_resolution_range_min[1]) &&\n\t\t\t(s_custom_resolution_range_max[1] == 0 || height_to_check <= s_custom_resolution_range_max[1]);\n",
    ),
    # 13. range config load + extend upstream clamp to the new last value
    (
        '\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionWidth", s_custom_resolution_filtering[0]);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionHeight", s_custom_resolution_filtering[1]);\n\n\tif (s_aspect_ratio_heuristic > aspect_ratio_heuristic::match_custom_resolution_exactly)\n\t\ts_aspect_ratio_heuristic = aspect_ratio_heuristic::similar_aspect_ratio;\n',
        '\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionWidth", s_custom_resolution_filtering[0]);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionHeight", s_custom_resolution_filtering[1]);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionMinWidth", s_custom_resolution_range_min[0]);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionMaxWidth", s_custom_resolution_range_max[0]);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionMinHeight", s_custom_resolution_range_min[1]);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterResolutionMaxHeight", s_custom_resolution_range_max[1]);\n\n\tif (s_aspect_ratio_heuristic > aspect_ratio_heuristic::match_custom_resolution_range)\n\t\ts_aspect_ratio_heuristic = aspect_ratio_heuristic::similar_aspect_ratio;\n',
    ),
    # 14. range entry in the aspect ratio combo
    (
        '\t\t"Match resolution exactly",\n\t\t"Match custom width and height exactly"\n\t};',
        '\t\t"Match resolution exactly",\n\t\t"Match custom width and height exactly",\n\t\t"Match custom width and height range"\n\t};',
    ),
    # 16. per-runtime last auto-refresh stamp + last_auto_reversed
    (
        "\t// The current depth shader resource view bound to shaders\n\t// This can be created from either the selected depth-stencil resource (if it supports shader access) or from a backup resource\n\tresource_view selected_shader_resource = { 0 };\n",
        "\t// The current depth shader resource view bound to shaders\n\t// This can be created from either the selected depth-stencil resource (if it supports shader access) or from a backup resource\n\tresource_view selected_shader_resource = { 0 };\n\n\t// Frame index of the last automatic selection refresh\n\tuint64_t last_auto_refresh_frame = 0;\n\t// Last auto-applied RESHADE_DEPTH_INPUT_IS_REVERSED value (-1 = not set yet)\n\tint last_auto_reversed = -1;\n",
    ),
    # 17. auto-refresh interval (frames, 0 = off)
    (
        "static bool s_disable_intz = false;\n",
        "static bool s_disable_intz = false;\n// Automatically restart depth detection every N frames, so a stuck selection after scene changes is re-picked (0 = off)\nstatic unsigned int s_auto_refresh_frames = 0;\n",
    ),
    # 18. auto-refresh config load
    (
        'reshade::get_config_value(nullptr, "DEPTH", "FilterFormat", s_format_filtering);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterReversed", s_reversed_filtering);\n\treshade::get_config_value(nullptr, "DEPTH", "AutoSetReversed", s_auto_set_reversed);\n',
        'reshade::get_config_value(nullptr, "DEPTH", "FilterFormat", s_format_filtering);\n\treshade::get_config_value(nullptr, "DEPTH", "FilterReversed", s_reversed_filtering);\n\treshade::get_config_value(nullptr, "DEPTH", "AutoSetReversed", s_auto_set_reversed);\n\treshade::get_config_value(nullptr, "DEPTH", "AutoRefreshFrames", s_auto_refresh_frames);\n',
    ),
    # 19. auto-refresh: tear down selection so the normal flow re-picks + rebuilds
    (
        "\tconst resource_view prev_shader_resource = data.selected_shader_resource;\n",
        "\tconst resource_view prev_shader_resource = data.selected_shader_resource;\n\n\t// Periodic auto-refresh (skipped while a manual override is active)\n\tif (s_auto_refresh_frames != 0 && data.override_depth_stencil == 0 && data.selected_depth_stencil != 0 &&\n\t\tdevice_data->frame_index - data.last_auto_refresh_frame >= s_auto_refresh_frames)\n\t{\n\t\tdata.last_auto_refresh_frame = device_data->frame_index;\n\t\tdevice_data->untrack_depth_stencil(device, data.selected_depth_stencil);\n\t\tdata.using_backup_texture = false;\n\t\tdata.selected_depth_stencil = { 0 };\n\t\tdata.selected_shader_resource = { 0 };\n\t}\n",
    ),
    # 20. auto-refresh UI
    (
        '\t\treshade::set_config_value(nullptr, "DEPTH", "AutoSetReversed", s_auto_set_reversed);\n\t\tforce_reset = true;\n\t}\n',
        '\t\treshade::set_config_value(nullptr, "DEPTH", "AutoSetReversed", s_auto_set_reversed);\n\t\tforce_reset = true;\n\t}\n\tif (ImGui::InputInt("Auto refresh every N frames (0 = off)", reinterpret_cast<int *>(&s_auto_refresh_frames)))\n\t{\n\t\treshade::set_config_value(nullptr, "DEPTH", "AutoRefreshFrames", s_auto_refresh_frames);\n\t\tforce_reset = true;\n\t}\n',
    ),
    # 15. range UI (min/max pairs, 0 = no limit)
    (
        '\tif (s_aspect_ratio_heuristic == aspect_ratio_heuristic::match_custom_resolution_exactly)\n\t{\n\t\tif (ImGui::InputInt2("Filter by width and height", reinterpret_cast<int *>(s_custom_resolution_filtering)))\n\t\t{\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionWidth", s_custom_resolution_filtering[0]);\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionHeight", s_custom_resolution_filtering[1]);\n\t\t\tforce_reset = true;\n\t\t}\n\t}\n',
        '\tif (s_aspect_ratio_heuristic == aspect_ratio_heuristic::match_custom_resolution_exactly)\n\t{\n\t\tif (ImGui::InputInt2("Filter by width and height", reinterpret_cast<int *>(s_custom_resolution_filtering)))\n\t\t{\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionWidth", s_custom_resolution_filtering[0]);\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionHeight", s_custom_resolution_filtering[1]);\n\t\t\tforce_reset = true;\n\t\t}\n\t}\n\tif (s_aspect_ratio_heuristic == aspect_ratio_heuristic::match_custom_resolution_range)\n\t{\n\t\tif (ImGui::InputInt2("Filter by min width and height (0 = no limit)", reinterpret_cast<int *>(s_custom_resolution_range_min)))\n\t\t{\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionMinWidth", s_custom_resolution_range_min[0]);\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionMinHeight", s_custom_resolution_range_min[1]);\n\t\t\tforce_reset = true;\n\t\t}\n\t\tif (ImGui::InputInt2("Filter by max width and height (0 = no limit)", reinterpret_cast<int *>(s_custom_resolution_range_max)))\n\t\t{\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionMaxWidth", s_custom_resolution_range_max[0]);\n\t\t\treshade::set_config_value(nullptr, "DEPTH", "FilterResolutionMaxHeight", s_custom_resolution_range_max[1]);\n\t\t\tforce_reset = true;\n\t\t}\n\t}\n',
    ),
    # 21. debounce setting
    (
        "static unsigned int s_auto_refresh_frames = 0;\n",
        "static unsigned int s_auto_refresh_frames = 0;\n// Another depth buffer must win this many frames in a row before it is selected (0 = switch instantly)\nstatic unsigned int s_switch_delay_frames = 30;\n",
    ),
    # 22. per-runtime debounce state
    (
        "\tuint64_t last_auto_refresh_frame = 0;\n",
        "\tuint64_t last_auto_refresh_frame = 0;\n\n\t// Debounce of depth buffer switches\n\tresource pending_depth_stencil = { 0 };\n\tuint32_t pending_frames = 0;\n\tuint32_t missing_frames = 0;\n\tuint64_t debounce_frame = 0;\n",
    ),
    # 23. debounce between candidate selection and view (re)creation
    (
        "\tconst resource_view prev_shader_resource = data.selected_shader_resource;\n\n\t// Periodic auto-refresh",
        r'''	// Debounce: keep the current depth buffer until another one wins (or the current one stays unused) for N frames in a row
	bool holding_unused = false;
	if (s_switch_delay_frames != 0 && data.override_depth_stencil == 0 && data.selected_depth_stencil != 0 && selected_depth_stencil != data.selected_depth_stencil)
	{
		const auto current = current_depth_stencil_resources.find(data.selected_depth_stencil);
		// Destroyed or no longer fitting (e.g. resolution change) buffers are dropped immediately
		if (current != current_depth_stencil_resources.end() &&
			(s_aspect_ratio_heuristic == aspect_ratio_heuristic::none || check_aspect_ratio(static_cast<float>(current->second.desc.texture.width), static_cast<float>(current->second.desc.texture.height), static_cast<float>(frame_width), static_cast<float>(frame_height))))
		{
			const auto &stats = current->second.last_frame_stats.total;
			const bool usable = current->second.last_used_in_frame >= device_data->frame_index &&
				stats.drawcalls != 0 && (stats.vertices > 3 || stats.drawcalls_indirect != 0);

			if (data.debounce_frame != device_data->frame_index)
			{
				if (data.debounce_frame + 1 != device_data->frame_index) // Streak was interrupted
					data.pending_frames = data.missing_frames = 0;

				data.pending_frames = selected_depth_stencil == data.pending_depth_stencil ? data.pending_frames + 1 : 1;
				data.pending_depth_stencil = selected_depth_stencil;
				data.missing_frames = usable ? 0 : data.missing_frames + 1;
				data.debounce_frame = device_data->frame_index;
			}

			const bool confirmed = selected_depth_stencil.handle != 0 && data.pending_frames >= s_switch_delay_frames;
			if (!confirmed && data.missing_frames < s_switch_delay_frames)
			{
				selected_depth_stencil = data.selected_depth_stencil;
				selected_depth_stencil_info = &current->second;
				holding_unused = !usable;
			}
		}
	}

	// Auto-apply RESHADE_DEPTH_INPUT_IS_REVERSED only when the detected value changes (set_preprocessor_definition recompiles effects)
	if (s_auto_set_reversed && selected_depth_stencil_info != nullptr)
	{
		const int is_reversed = selected_depth_stencil_info->last_frame_stats.reversed_clear_value ? 1 : 0;
		if (data.last_auto_reversed != is_reversed)
		{
			data.last_auto_reversed = is_reversed;
			runtime->set_preprocessor_definition("RESHADE_DEPTH_INPUT_IS_REVERSED", is_reversed ? "1" : "0");
		}
	}

	const resource_view prev_shader_resource = data.selected_shader_resource;

	// Periodic auto-refresh''',
    ),
    # 24. do not overwrite the last good backup with a buffer that was not used this frame
    (
        "if (!selected_depth_stencil_info->last_frame_stats.copied_during_frame &&",
        "if (!holding_unused && !selected_depth_stencil_info->last_frame_stats.copied_during_frame &&",
    ),
    # 25. debounce config load
    (
        'reshade::get_config_value(nullptr, "DEPTH", "AutoRefreshFrames", s_auto_refresh_frames);\n',
        'reshade::get_config_value(nullptr, "DEPTH", "AutoRefreshFrames", s_auto_refresh_frames);\n\treshade::get_config_value(nullptr, "DEPTH", "SwitchDelayFrames", s_switch_delay_frames);\n',
    ),
    # 26. debounce UI
    (
        'reshade::set_config_value(nullptr, "DEPTH", "AutoRefreshFrames", s_auto_refresh_frames);\n\t\tforce_reset = true;\n\t}\n',
        'reshade::set_config_value(nullptr, "DEPTH", "AutoRefreshFrames", s_auto_refresh_frames);\n\t\tforce_reset = true;\n\t}\n\tif (int delay = static_cast<int>(s_switch_delay_frames);\n\t\tImGui::InputInt("Frames to confirm a buffer switch (0 = off)", &delay))\n\t{\n\t\ts_switch_delay_frames = static_cast<unsigned int>(std::max(delay, 0));\n\t\treshade::set_config_value(nullptr, "DEPTH", "SwitchDelayFrames", s_switch_delay_frames);\n\t}\n',
    ),
    # 27. per-game profiles: written to ReShade.ini once, before the config is read
    (
        "static void on_init_device(device *device)\n{",
        r'''struct game_profile
{
	const wchar_t *exe;
	unsigned int copy_before_clears;
	int clear_index;
	unsigned int reversed;
	unsigned int heuristic;
};

static const game_profile s_game_profiles[] = {
@GAME_PROFILES@	{ nullptr, 0, 0, 0, 0 }
};

// Writes the profile of the running game into ReShade.ini. Applied once, so later changes in the UI are kept;
// it is applied again only when the values in the table change.
static void apply_game_profile()
{
	wchar_t path[MAX_PATH] = L"";
	const DWORD length = GetModuleFileNameW(nullptr, path, MAX_PATH);
	if (length == 0 || length >= MAX_PATH)
		return;
	const wchar_t *exe = wcsrchr(path, L'\\');
	exe = exe != nullptr ? exe + 1 : path;

	for (const game_profile *profile = s_game_profiles; profile->exe != nullptr; ++profile)
	{
		if (_wcsicmp(exe, profile->exe) != 0)
			continue;

		char signature[64] = "";
		std::snprintf(signature, sizeof(signature), "%u_%d_%u_%u", profile->copy_before_clears, profile->clear_index, profile->reversed, profile->heuristic);

		char applied[64] = "";
		size_t applied_size = sizeof(applied);
		if (reshade::get_config_value(nullptr, "DEPTH", "ProfileApplied", applied, &applied_size) && std::strcmp(applied, signature) == 0)
			return;

		reshade::set_config_value(nullptr, "DEPTH", "DepthCopyBeforeClears", profile->copy_before_clears);
		reshade::set_config_value(nullptr, "DEPTH", "DepthCopyAtClearIndex", profile->clear_index);
		reshade::set_config_value(nullptr, "DEPTH", "FilterReversed", profile->reversed);
		reshade::set_config_value(nullptr, "DEPTH", "DrawStatsHeuristic", profile->heuristic);
		reshade::set_config_value(nullptr, "DEPTH", "ProfileApplied", static_cast<const char *>(signature));
		reshade::log::message(reshade::log::level::info, "Generic Depth Ex: applied game profile.");
		return;
	}
}

static void on_init_device(device *device)
{''',
    ),
    # 28. apply the profile before reading the config
    (
        '\treshade::get_config_value(nullptr, "DEPTH", "DisableINTZ", s_disable_intz);\n',
        '\tapply_game_profile();\n\n\treshade::get_config_value(nullptr, "DEPTH", "DisableINTZ", s_disable_intz);\n',
    ),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", required=True)
    ap.add_argument("--dst", required=True)
    args = ap.parse_args()
    # newline=None enables universal newlines: CRLF/CR are translated to LF,
    # so patterns below always match no matter how git checked the file out.
    with open(args.src, "r", encoding="utf-8", newline=None) as f:
        content = f.read()
    table = profile_table()
    for i, (old, new) in enumerate(REPLACEMENTS):
        if old not in content:
            print(f"FAIL: pattern {i} not found in {args.src} (upstream drifted?)")
            return 1
        if content.count(old) != 1:
            print(f"WARN: pattern {i} found {content.count(old)}x, replacing all")
        content = content.replace(old, new.replace("@GAME_PROFILES@", table))
    # Always write LF for a deterministic output on every platform.
    with open(args.dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    print(
        f"OK: wrote {args.dst} ({len(content)} chars, {len(REPLACEMENTS)} replacements)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
