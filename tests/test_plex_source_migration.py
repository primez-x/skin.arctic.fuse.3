"""Profile and skin contracts for the Plex source migration."""

import json
import re
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from test_legacy_image_path_migration import SKIN_ROOT, _load_service

LISTS = "plugin://plugin.video.plexkodiconnect/?mode=discover_lists"
TRENDING = "plugin://plugin.video.plexkodiconnect/?mode=discover_hub&hub_id=trending-for-you"


class PlexSourceMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.profile = root / "profile"
        self.settings = self.profile / "addon_data/skin.arctic.fuse.3/settings.xml"
        self.nodes = self.profile / "addon_data/script.skinvariables/nodes/skin.arctic.fuse.3"
        self.settings.parent.mkdir(parents=True)
        self.nodes.mkdir(parents=True)
        self.values = {}
        self.commands = []
        self.service = _load_service(root / "skin", self.profile, root / "resource", self.values, [])
        self.service.xbmc.getInfoLabel = lambda query: next(
            (value for key, value in self.values.items() if key.lower() == query[12:-1].lower()), ""
        ) if query.startswith("Skin.String(") else ""
        self.service.xbmc.getCondVisibility = lambda query: next(
            (value for key, value in self.values.items() if key.lower() == query[16:-1].lower()), ""
        ) == "true"

        def execute(command):
            self.commands.append(command)
            match = re.fullmatch(r"Skin\.(SetString|SetBool|Reset)\(([^,()]+)(?:,(.*))?\)", command)
            if match:
                key = next((key for key in self.values if key.lower() == match[2].lower()), match[2])
                self.values[key] = match[3] if match[1] == "SetString" else "true" if match[1] == "SetBool" else ""

        self.service.xbmc.executebuiltin = execute

    def write_settings(self, values, bool_ids=()):
        self.values.update(values)
        root = ET.Element("settings")
        for key, value in values.items():
            ET.SubElement(root, "setting", id=key, type="bool" if key in bool_ids else "string").text = value
        self.settings.write_text(ET.tostring(root, encoding="unicode"), encoding="utf-8")

    def migrate(self):
        self.assertTrue(callable(getattr(self.service, "_migrate_plex_sources", None)), "Plex profile migration is absent")
        return self.service._migrate_plex_sources()[0]

    def test_plex_only_removes_unmapped_nodes_and_keeps_preferences_once(self):
        old = "plugin://plugin.video.themoviedb.helper/?info="
        path = self.nodes / "custom.json"
        menu = [{"label": "Keep", "widgets": [{"path": old + "random_keyword"},
                                                {"path": "DefaultSearch-TMDBPeople"},
                                                {"path": "videodb://movies/"}]},
                {"path": "RunPlugin(" + old + "trakt_list)"}]
        path.write_text(json.dumps(menu))
        self.write_settings({"tmdbhelper.enableblur": "false", "TMDbHelper.EnableCrop": "true",
                             "TMDbHelper.Blur.Size": "720", "TMDbHelper.DisableRatings": "true",
                             "TMDbHelper.Service": "true", "other": "safe"})
        self.assertTrue(self.service._migrate_plex_only())
        self.assertEqual([{"label": "Keep", "widgets": [{"path": "DefaultSearch-PlexPeople"},
                                                        {"path": "videodb://movies/"}]}], json.loads(path.read_text()))
        self.assertEqual(menu, json.loads(Path(str(path) + ".before-plex-only").read_text()))
        self.assertEqual("true", self.values["PlexHelper.EnableCrop"])
        self.assertEqual("true", self.values["PlexHelper.DisableRatings"])
        self.assertEqual("720", self.values["PlexHelper.Blur.Size"])
        self.assertIn("Skin.Reset(PlexHelper.EnableBlur)", self.commands)
        self.assertEqual("", self.values["TMDbHelper.Service"])
        self.assertEqual("safe", self.values["other"])
        self.commands.clear()
        self.assertFalse(self.service._migrate_plex_only())
        self.assertEqual([], self.commands)

    def test_plex_only_gives_each_rating_slot_its_own_source(self):
        self.write_settings({"customrating.movies.item01": "Plex", "customrating.movies.item02": "Metacritic",
                             "customrating.movies.item03": "TMDb", "customrating.tvshows.item01": "RottenTomatoesCritic",
                             "customrating.tvshows.item02": "Metacritic"})
        self.service._migrate_plex_only()
        self.assertEqual(["Plex", "RottenTomatoesCritic", "IMDb"], [self.values[f"customrating.movies.item0{n}"] for n in (1, 2, 3)])
        self.assertEqual("IMDb", self.values["customrating.tvshows.item02"])

    def test_plex_only_does_not_mark_partial_migration(self):
        (self.nodes / "invalid.json").write_text("[")
        self.service._migrate_plex_only()
        self.assertNotIn("Migration.PlexOnly", self.values)

    def test_all_six_rating_slots_migrate_and_second_run_has_no_commands(self):
        slots = [f"CustomRating.{content}.Item{index:02}" for content in ("Movies", "TVShows") for index in (1, 2, 3)]
        self.write_settings(dict.fromkeys(slots, "Trakt"))
        self.assertTrue(self.migrate())
        self.assertEqual(["Plex"] * 6, [self.values[key] for key in slots])
        self.commands.clear()
        self.assertFalse(self.migrate())
        self.assertEqual([], self.commands)

    def test_lowercase_rating_slots_calendar_and_unrelated_values(self):
        slots = [f"customrating.{content}.item0{index}" for content in ("movies", "tvshows") for index in (1, 2, 3)]
        values = dict.fromkeys(slots, "Trakt")
        values.update({"homeswitcher.1106.upnextmode": "trakt_calendar", "custom.widget": "unchanged"})
        self.write_settings(values)
        self.assertTrue(self.migrate())
        self.assertEqual(["Plex"] * 6, [self.values[key] for key in slots])
        self.assertEqual("library_nextaired", self.values["homeswitcher.1106.upnextmode"])
        self.assertEqual("unchanged", self.values["custom.widget"])
        self.commands.clear()
        self.assertFalse(self.migrate())
        self.assertEqual([], self.commands)

    def test_lowercase_badge_bools_transfer_saved_choices_over_new_defaults(self):
        for enabled in ("true", "false"):
            for explicit in (None, "true", "false"):
                with self.subTest(enabled=enabled, explicit=explicit):
                    self.values.clear()
                    self.commands.clear()
                    values = {f"indicator.trakt{suffix}": enabled for suffix in ("watchlist", "favourites")}
                    if explicit is not None:
                        values.update({f"indicator.plex{suffix}": explicit for suffix in ("watchlist", "favourites")})
                    values["hub.home.disablesubmenu"] = "true"
                    self.write_settings(values, bool_ids=values)
                    with patch.object(self.service.xbmc, "getInfoLabel", wraps=self.service.xbmc.getInfoLabel) as labels:
                        self.assertTrue(self.migrate())
                    for suffix in ("watchlist", "favourites"):
                        old, new = f"indicator.trakt{suffix}", f"indicator.plex{suffix}"
                        self.assertEqual("", self.values[old])
                        actual = next((value for key, value in self.values.items() if key.lower() == new), "false")
                        self.assertEqual(enabled, actual or "false")
                    self.assertEqual("true", self.values["hub.home.disablesubmenu"])
                    queried = {call.args[0][12:-1].lower() for call in labels.call_args_list}
                    self.assertTrue(set(values).isdisjoint(queried))
                    self.assertFalse(any(command.lower().startswith("skin.setstring(indicator.") for command in self.commands))
                    self.assertTrue(all(node.get("type") == "bool" for node in ET.parse(self.settings).iter("setting")))
                    self.commands.clear()
                    self.assertFalse(self.migrate())
                    self.assertEqual([], self.commands)

    def test_lowercase_saved_path_and_case_variant_paired_label(self):
        for label_id in ("homeswitcher.home.shortcut.label", "HomeSwitcher.Home.Shortcut.Label"):
            with self.subTest(label_id=label_id):
                self.values.clear()
                self.write_settings({"homeswitcher.home.shortcut.path": "DefaultSearch-TMDBListsTrakt", label_id: "Old List", "homeswitcher.home.mode": "Wall"})
                self.assertTrue(self.migrate())
                self.assertEqual(LISTS, self.values["homeswitcher.home.shortcut.path"])
                self.assertEqual("My Plex Lists", self.values[label_id])
                self.assertEqual("Wall", self.values["homeswitcher.home.mode"])
                self.commands.clear()
                self.assertFalse(self.migrate())
                self.assertEqual([], self.commands)

    def test_badge_bools_and_calendar_migrate_without_resetting_customization(self):
        self.write_settings({"Indicator.TraktWatchlist": "true", "Indicator.TraktFavourites": "false", "HomeSwitcher.1106.UpNextMode": "trakt_calendar", "CustomRating.Movies.Item01": "IMDb", "CustomRating.TVShows.Item03": "Versions", "Custom.Widget": "unchanged"})
        self.assertTrue(self.migrate())
        self.assertEqual("true", self.values["Indicator.PlexWatchlist"])
        self.assertEqual("", self.values.get("Indicator.PlexFavourites", ""))
        self.assertEqual("", self.values["Indicator.TraktWatchlist"])
        self.assertEqual("", self.values["Indicator.TraktFavourites"])
        self.assertEqual("library_nextaired", self.values["HomeSwitcher.1106.UpNextMode"])
        self.assertEqual("IMDb", self.values["CustomRating.Movies.Item01"])
        self.assertEqual("Versions", self.values["CustomRating.TVShows.Item03"])
        self.assertEqual("unchanged", self.values["Custom.Widget"])
        self.commands.clear()
        self.assertFalse(self.migrate())
        self.assertEqual([], self.commands)

    def test_boolean_settings_are_not_read_through_the_string_api(self):
        self.write_settings({'Hub.Home.DisableSubmenu': 'true', 'OSD.DisplayInfoOnControls': 'true'})
        root = ET.parse(self.settings)
        for node in root.iter('setting'):
            node.set('type', 'bool')
        root.write(self.settings, encoding='unicode')
        labels = []
        original = self.service.xbmc.getInfoLabel
        self.service.xbmc.getInfoLabel = lambda query: labels.append(query) or original(query)
        self.migrate()
        self.assertNotIn('Skin.String(Hub.Home.DisableSubmenu)', labels)
        self.assertNotIn('Skin.String(OSD.DisplayInfoOnControls)', labels)

    def test_existing_plex_badge_preference_wins(self):
        self.write_settings({"Indicator.TraktWatchlist": "true", "Indicator.PlexWatchlist": "false", "Migration.PlexBadges": "1"})
        self.migrate()
        self.assertEqual("false", self.values["Indicator.PlexWatchlist"])
        self.assertEqual("true", self.values["Indicator.TraktWatchlist"])
        self.assertEqual([], self.commands)

    def test_badge_migration_uses_saved_values_before_runtime_visibility(self):
        values = {"indicator.traktwatchlist": "true", "indicator.traktfavourites": "true"}
        self.write_settings(values, bool_ids=values)
        self.service.xbmc.getCondVisibility = lambda query: False
        self.assertTrue(self.migrate())
        self.assertEqual("true", self.values["Indicator.PlexWatchlist"])
        self.assertEqual("true", self.values["Indicator.PlexFavourites"])

    def test_saved_routes_migrate_across_sibling_files_with_backups(self):
        routes = ["trakt_searchlists", "trakt_trendinglists", "trakt_popularlists", "trakt_likedlists", "trakt_mylists", "trakt_inlists", "trakt_userslists", "trakt_userlist", "random_trendinglists", "random_popularlists", "random_likedlists", "random_mylists", "trakt_becauseyouwatched", "trakt_becausemostwatched"]
        for index, info in enumerate(routes):
            path = self.nodes / f"widgets-{index}.json"
            route = f"plugin://plugin.video.themoviedb.helper/?tmdb_type=movie&info={info}&query=old"
            saved = {"nodes": [{"path": route, "label": "Old source", "icon": "custom.png", "target": "videos"}], "custom": "prefix " + route}
            path.write_text(json.dumps(saved), encoding="utf-8")
        self.assertTrue(self.migrate())
        for index, info in enumerate(routes):
            with self.subTest(info=info):
                path = self.nodes / f"widgets-{index}.json"
                saved = json.loads(path.read_text())
                seed = info.startswith("trakt_because")
                self.assertEqual(TRENDING if seed else LISTS, saved["nodes"][0]["path"])
                self.assertEqual("Plex: Trending for You" if seed else "My Plex Lists", saved["nodes"][0]["label"])
                self.assertEqual("custom.png", saved["nodes"][0]["icon"])
                self.assertTrue(saved["custom"].startswith("prefix plugin://plugin.video.themoviedb.helper/"))
                self.assertTrue(path.with_name(path.name + ".before-plex-source-migration").exists())
        snapshots = {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.nodes.iterdir()}
        self.assertFalse(self.migrate())
        self.assertEqual(snapshots, {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.nodes.iterdir()})

    def test_symbolic_shortcut_and_builtin_routes_migrate_without_prompt(self):
        path = self.nodes / "search.json"
        path.write_text(json.dumps([{"path": "DefaultSearch-TMDBListsTrakt", "name": "Trakt Lists"}, {"path": "ActivateWindow(Videos,plugin://plugin.video.themoviedb.helper/?info=trakt_searchlists&query=old,return)", "label": "Trakt Lists"}]))
        self.migrate()
        migrated = json.loads(path.read_text())
        self.assertEqual({"path": LISTS, "name": "My Plex Lists"}, migrated[0])
        self.assertEqual(f"ActivateWindow(Videos,{LISTS},return)", migrated[1]["path"])

    def test_unrelated_and_malformed_profiles_remain_byte_identical(self):
        examples = {"malformed.json": '{"path":', "unrelated.json": json.dumps([{"path": "plugin://custom/?info=trakt_searchlists", "label": "My custom widget"}, {"path": "plugin://plugin.video.themoviedb.helper/?info=search&query=trakt_searchlists", "label": "Custom"}, {"path": "plugin://plugin.video.themoviedb.helper.evil/?info=trakt_searchlists"}, {"path": "plugin://plugin.video.themoviedb.helper/?info=mdblist_searchlists"}])}
        self.settings.write_text("<settings><broken>")
        for name, value in examples.items():
            (self.nodes / name).write_text(value)
        self.assertFalse(self.migrate())
        self.assertEqual("<settings><broken>", self.settings.read_text())
        self.assertEqual(examples, {p.name: p.read_text() for p in self.nodes.iterdir()})
        self.assertEqual([], self.commands)

    def test_failed_atomic_write_preserves_saved_profile(self):
        path = self.nodes / "widgets.json"
        original = json.dumps({"path": "DefaultSearch-TMDBListsTrakt"})
        path.write_text(original)
        with patch.object(self.service.os, "replace", side_effect=OSError("disk full")):
            self.assertFalse(self.migrate())
        self.assertEqual(original, path.read_text())
        self.assertEqual([], list(self.nodes.glob("*.tmp")))

    def test_quoted_and_two_argument_builtin_routes_migrate(self):
        path = self.nodes / "commands.json"
        path.write_text(json.dumps([
            {"path": 'ActivateWindow(Videos,"plugin://plugin.video.themoviedb.helper/?info=trakt_userlist&list_slug=old",return)', "label": "Old List"},
            {"path": 'ActivateWindow(Videos,plugin://plugin.video.themoviedb.helper/?info=trakt_mylists)', "label": "Old List"},
            {"path": 'RunPlugin("plugin://plugin.video.themoviedb.helper/?info=trakt_becauseyouwatched")', "label": "Old seed"},
        ]))
        self.assertTrue(self.migrate())
        values = json.loads(path.read_text())
        self.assertEqual('ActivateWindow(Videos,"' + LISTS + '",return)', values[0]["path"])
        self.assertEqual('ActivateWindow(Videos,' + LISTS + ')', values[1]["path"])
        self.assertEqual('RunPlugin("' + TRENDING + '")', values[2]["path"])
        self.assertEqual("Plex: Trending for You", values[2]["label"])

    def test_invalid_utf8_profile_data_remains_unchanged(self):
        self.settings.write_bytes(b"<settings>\xff</settings>")
        path = self.nodes / "invalid.json"
        path.write_bytes(b'{"path": "\xff"}')
        self.assertFalse(self.migrate())
        self.assertEqual(b"<settings>\xff</settings>", self.settings.read_bytes())
        self.assertEqual(b'{"path": "\xff"}', path.read_bytes())

    def test_live_saved_shortcut_settings_migrate_with_associated_label(self):
        self.write_settings({"HomeSwitcher.Home.Shortcut.Path": 'ActivateWindow(Videos,plugin://plugin.video.themoviedb.helper/?info=trakt_userlist,return)', "HomeSwitcher.Home.Shortcut.Label": "Old List", "HomeSwitcher.Home.Mode": "Wall"})
        self.assertTrue(self.migrate())
        self.assertEqual('ActivateWindow(Videos,' + LISTS + ',return)', self.values["HomeSwitcher.Home.Shortcut.Path"])
        self.assertEqual("My Plex Lists", self.values["HomeSwitcher.Home.Shortcut.Label"])
        self.assertEqual("Wall", self.values["HomeSwitcher.Home.Mode"])
        self.assertFalse(self.migrate())

    def prepare_startup(self):
        self.service.xbmc.Monitor = lambda: types.SimpleNamespace(waitForAbort=lambda seconds: False)
        self.service.xbmc.executeJSONRPC = lambda payload: json.dumps({"result": {"currentwindow": {"id": 10000}}})
        self.marker = self.settings.parent / "update_recovery.version"
        self.marker.write_text("3.8.9")

    def test_startup_retries_failed_write_then_completes_without_gui_reset(self):
        self.write_settings({"CustomRating.Movies.Item01": "Trakt"})
        self.prepare_startup()
        active, sibling = self.nodes / "a.json", self.nodes / "b.json"
        original = json.dumps({"path": "DefaultSearch-PlexLists", "label": "Old List"})
        active.write_text(original)
        sibling.write_text(original)
        rollback = active.with_name(active.name + ".before-plex-source-migration")
        rollback.write_text("original backup")
        replace = self.service.os.replace

        def fail_first(source, target):
            if Path(target) == active:
                raise OSError("injected shortcut write failure")
            return replace(source, target)

        with patch.object(self.service.os, "replace", side_effect=fail_first):
            self.service.main()
        self.assertEqual("3.8.9", self.marker.read_text())
        self.assertEqual(original, active.read_text())
        self.assertEqual(LISTS, json.loads(sibling.read_text())["path"])
        self.assertEqual("Plex", self.values["CustomRating.Movies.Item01"])
        self.assertIn("ClearProperty(Shortcuts.Checked.Version,Home)", self.commands)
        self.assertFalse(any(command.startswith(("Dialog.Close", "ActivateWindow", "ReloadSkin")) for command in self.commands))
        self.assertEqual("original backup", rollback.read_text())
        self.assertEqual([], list(self.nodes.glob("*.tmp")))
        sibling_before = (sibling.read_bytes(), sibling.stat().st_mtime_ns)

        self.commands.clear()
        self.service.main()
        self.assertEqual("3.9.0", self.marker.read_text())
        self.assertEqual(LISTS, json.loads(active.read_text())["path"])
        self.assertEqual("original backup", rollback.read_text())
        self.assertEqual(sibling_before, (sibling.read_bytes(), sibling.stat().st_mtime_ns))
        self.assertEqual(["ClearProperty(Shortcuts.Checked.Version,Home)"], self.commands)
        snapshots = {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.nodes.iterdir()}
        self.commands.clear()
        with patch.object(self.service.xbmc, "log") as log:
            self.service.main()
        self.assertEqual(snapshots, {path.name: (path.read_bytes(), path.stat().st_mtime_ns) for path in self.nodes.iterdir()})
        self.assertEqual([], self.commands)
        log.assert_not_called()

    def test_startup_retries_read_decode_and_parse_failures(self):
        active, sibling = self.nodes / "a.json", self.nodes / "b.json"
        original = json.dumps({"path": "DefaultSearch-PlexLists"})
        normal_open = open
        for target in (self.settings, active):
            for failure in ("read", "decode", "parse", "empty"):
                with self.subTest(target=target.name, failure=failure):
                    self.values.clear()
                    self.commands.clear()
                    self.write_settings({"CustomRating.Movies.Item01": "Trakt"})
                    valid_settings = self.settings.read_bytes()
                    active.write_text(original)
                    sibling.write_text(original)
                    self.prepare_startup()
                    invalid = {"decode": b"\xff", "parse": b"<broken" if target == self.settings else b"{", "empty": b""}
                    if failure in invalid:
                        target.write_bytes(invalid[failure])
                    before = target.read_bytes()

                    def fail_read(path, *args, **kwargs):
                        if failure == "read" and Path(path) == target:
                            raise PermissionError("injected profile read failure")
                        return normal_open(path, *args, **kwargs)

                    with patch("builtins.open", side_effect=fail_read):
                        self.service.main()
                    self.assertEqual("3.8.9", self.marker.read_text())
                    self.assertEqual(before, target.read_bytes())
                    self.assertEqual(LISTS, json.loads(sibling.read_text())["path"])
                    if target == active:
                        self.assertEqual("Plex", self.values["CustomRating.Movies.Item01"])
                    target.write_bytes(valid_settings if target == self.settings else original.encode())
                    self.service.main()
                    self.assertEqual("3.9.0", self.marker.read_text())
                    self.assertEqual("Plex", self.values["CustomRating.Movies.Item01"])
                    self.assertEqual(LISTS, json.loads(active.read_text())["path"])
                    self.commands.clear()
                    self.service.main()
                    self.assertEqual([], self.commands)

    def test_absent_optional_profile_data_allows_completion(self):
        self.prepare_startup()
        self.nodes.rmdir()
        self.service.main()
        self.assertEqual("3.9.0", self.marker.read_text())
        self.assertEqual(["Skin.SetString(Migration.PlexOnly,1)", "Skin.SetString(Migration.PlexDiscover,1)", "Skin.SetString(Migration.SearchTabs,1)",
                          "Skin.SetString(Migration.DiscoverShortcuts,1)", "Skin.SetString(Migration.DownloadsRow,1)"], self.commands)

    def test_unreadable_shortcut_folder_keeps_completion_pending(self):
        self.write_settings({})
        self.prepare_startup()
        listdir = self.service.os.listdir

        def fail_listdir(path):
            if Path(path) == self.nodes:
                raise PermissionError("injected folder read failure")
            return listdir(path)

        with patch.object(self.service.os, "listdir", side_effect=fail_listdir):
            self.service.main()
        self.assertEqual("3.8.9", self.marker.read_text())
        self.service.main()
        self.assertEqual("3.9.0", self.marker.read_text())

    def test_unreadable_shortcut_metadata_keeps_completion_pending(self):
        self.write_settings({})
        self.prepare_startup()
        active, sibling = self.nodes / "a.json", self.nodes / "b.json"
        original = json.dumps({"path": "DefaultSearch-PlexLists"})
        active.write_text(original)
        sibling.write_text(original)
        stat = self.service.os.stat

        def fail_stat(path, *args, **kwargs):
            if Path(path) == active:
                raise PermissionError("injected shortcut metadata read failure")
            return stat(path, *args, **kwargs)

        with patch.object(self.service.os, "stat", side_effect=fail_stat):
            self.service.main()
        self.assertEqual("3.8.9", self.marker.read_text())
        self.assertEqual(original, active.read_text())
        self.assertEqual(LISTS, json.loads(sibling.read_text())["path"])
        self.service.main()
        self.assertEqual("3.9.0", self.marker.read_text())
        self.assertEqual(LISTS, json.loads(active.read_text())["path"])

    def test_pending_migration_preserves_invalid_window_recovery_and_playback(self):
        for playing in (False, True):
            with self.subTest(playing=playing):
                self.write_settings({})
                self.prepare_startup()
                (self.nodes / "broken.json").write_text("{")
                self.service.xbmc.executeJSONRPC = lambda payload: json.dumps({"result": {"currentwindow": {"id": 9999}}})
                self.service.xbmc.getCondVisibility = lambda query: playing
                with patch.object(self.service, "_run_recovery") as recover:
                    self.service.main()
                self.assertEqual(0 if playing else 1, recover.call_count)
                self.assertEqual("3.8.9", self.marker.read_text())

    def test_version_change_runs_profile_migration(self):
        self.write_settings({"CustomRating.Movies.Item03": "Trakt"})
        self.service.main()
        self.assertEqual("Plex", self.values["CustomRating.Movies.Item03"])


class RatingRenderer:
    """Evaluate the rating include's public label and visibility contracts."""

    def __init__(self, settings, labels):
        self.root = ET.parse(SKIN_ROOT / "1080i/Includes_Info.xml")
        self.settings = settings
        self.labels = labels
        self.expressions = {node.get("name"): node.text for node in ET.parse(SKIN_ROOT / "1080i/Includes_Expressions.xml").findall("expression")}

    @staticmethod
    def split(expression, separator):
        depth = 0
        start = 0
        parts = []
        for index, character in enumerate(expression):
            if character in "([":
                depth += 1
            elif character in ")]":
                depth -= 1
            elif character == separator and not depth:
                parts.append(expression[start:index].strip())
                start = index + 1
        parts.append(expression[start:].strip())
        return parts

    def condition(self, expression):
        expression = expression.strip()
        if not expression:
            return True
        parts = self.split(expression, "|")
        if len(parts) > 1:
            return any(self.condition(part) for part in parts)
        parts = self.split(expression, "+")
        if len(parts) > 1:
            return all(self.condition(part) for part in parts)
        if expression.startswith("!"):
            return not self.condition(expression[1:])
        if expression.startswith("[") and expression.endswith("]"):
            return self.condition(expression[1:-1])
        if expression.lower() in ("true", "false"):
            return expression.lower() == "true"
        if expression.startswith("$EXP["):
            return self.condition(self.expressions[expression[5:-1]])
        name, arguments = expression.split("(", 1)
        args = self.split(arguments[:-1], ",")
        if name == "System.AddonIsEnabled":
            return self.settings.get(args[0], "true") == "true"
        if name == "Skin.HasSetting":
            return self.settings.get(args[0], "false").lower() == "true"
        if name == "Skin.String":
            return self.settings.get(args[0], "").lower() == args[1].lower()
        if name == "String.IsEmpty":
            return not self.labels.get(args[0], "")
        if name == "String.IsEqual":
            return self.labels.get(args[0], args[0]).lower() == args[1].lower()
        raise AssertionError("Unsupported rating condition: " + expression)

    def render(self, name="Info_Meta_Ratings", params=None):
        include = self.root.find(f"include[@name='{name}']")
        self_params = {p.get("name"): p.text or "" for p in include.findall("param")}
        self_params.update(params or {})
        def substitute(text):
            for key, value in self_params.items():
                text = text.replace("$PARAM[" + key + "]", value)
            return text
        output = []
        for child in include.findall("definition/include"):
            if not self.condition(substitute(child.get("condition", "true"))):
                continue
            values = {p.get("name"): substitute(p.text or "") for p in child.findall("param")}
            if child.get("content") != "Info_Meta_Object":
                output.extend(self.render(child.get("content"), values))
                continue
            if not self.condition(values.get("visible", "true")):
                continue
            def info(match):
                fields = match[1].split(",")
                value = self.labels.get(fields[0], "")
                return ((fields[1] if len(fields) > 1 else "") + value + (fields[2] if len(fields) > 2 else "")) if value else ""
            output.append(re.sub(r"\$INFO\[([^\[\]]+)\]", info, values.get("label", "")))
        return output


class PlexRatingContracts(unittest.TestCase):
    PROVIDERS = (
        ("imdb", "IMDb", "IMDb", "IMDb_Rating"),
        ("tvdb", "TVDB", "TVDB", None),
        ("tomatometerallaudience", "Rotten Tomatoes Audience", "RottenTomatoesUser", "RottenTomatoes_UserMeter"),
        ("tomatometerallcritics", "Rotten Tomatoes Critics", "RottenTomatoesCritic", "RottenTomatoes_Rating"),
    )

    def render(self, labels, other=None, item="Item01", content="Movies"):
        settings = {"CustomRating." + content + "." + item: "Plex", "script.plexhelper": "true"}
        settings.update(other or {})
        return RatingRenderer(settings, labels).render(params={"content": content, "item": item, "listitem": "ListItem", "container": "", "visible": "true", "colordiffuse": "main_fg"})

    def test_each_public_provider_keeps_source_and_ten_point_scale(self):
        for key, source in (("imdb", "IMDb"), ("tvdb", "TVDB"), ("tomatometerallaudience", "Rotten Tomatoes Audience"), ("tomatometerallcritics", "Rotten Tomatoes Critics")):
            with self.subTest(key=key):
                self.assertEqual([source + ": 8.4/10"], self.render({f"ListItem.Rating({key})": "8.4"}))

    def test_explicit_rating_takes_precedence_over_named_rating(self):
        self.assertEqual(["IMDb: 7.1/10"], self.render({"ListItem.Property(PlexRating)": "7.1", "ListItem.Property(PlexRatingSource)": "imdb", "ListItem.Rating(imdb)": "8.4"}))

    def test_missing_competing_value_preserves_plex_and_duplicate_plex_slot_stays_hidden(self):
        labels = {"ListItem.Rating(imdb)": "8.4"}
        self.assertEqual(["IMDb: 8.4/10"], self.render(labels, {"CustomRating.Movies.Item02": "IMDb"}))
        self.assertEqual([], self.render(labels, {"CustomRating.Movies.Item01": "Plex"}, "Item03"))

    def test_provider_siblings_suppress_only_when_competing_slot_can_render(self):
        for content in ("Movies", "TVShows"):
            for plex_slot in ("Item01", "Item02", "Item03"):
                for provider_slot in (slot for slot in ("Item01", "Item02", "Item03") if slot != plex_slot):
                    for source, label, provider, helper_key in self.PROVIDERS:
                        for explicit in (False, True):
                            if explicit:
                                labels = {"ListItem.Property(PlexRating)": "7.1", "ListItem.Property(PlexRatingSource)": source}
                            else:
                                labels = {f"ListItem.Rating({source})": "7.1"}
                            for enabled, value in ((True, None), (True, ""), (True, "8.4"), (True, "0"), (True, "0.0"), (False, "8.4")):
                                with self.subTest(content=content, plex_slot=plex_slot, provider_slot=provider_slot, provider=provider, explicit=explicit, enabled=enabled, value=value):
                                    data = dict(labels)
                                    if helper_key and value is not None:
                                        data[f"Window(Home).Property(PlexHelper.ListItem.{helper_key})"] = value
                                    settings = {f"CustomRating.{content}.{provider_slot}": provider, "script.plexhelper": str(enabled).lower()}
                                    expected = [] if helper_key and enabled and value else [label + ": 7.1/10"]
                                    self.assertEqual(expected, self.render(data, settings, plex_slot, content))
                                    if helper_key:
                                        helper = RatingRenderer(settings, data).render(params={"content": content, "item": provider_slot})
                                        suffix = "%" if provider.startswith("RottenTomatoes") else ""
                                        self.assertEqual([value + suffix] if enabled and value else [], helper)

    def test_delayed_helper_values_change_duplicate_visibility_in_all_slots(self):
        for content in ("Movies", "TVShows"):
            for slot in ("Item01", "Item02", "Item03"):
                other_slot = "Item02" if slot == "Item01" else "Item01"
                for source, label, provider, helper_key in self.PROVIDERS:
                    for service in ("ListItem", "Player"):
                        with self.subTest(content=content, slot=slot, provider=provider, service=service):
                            settings = {f"CustomRating.{content}.{slot}": "Plex", f"CustomRating.{content}.{other_slot}": provider, "script.plexhelper": "true"}
                            labels = {"ListItem.Property(PlexRating)": "7.1", "ListItem.Property(PlexRatingSource)": source}
                            renderer = RatingRenderer(settings, labels)
                            params = {"content": content, "item": slot, "service": service}
                            expected = [label + ": 7.1/10"]
                            self.assertEqual(expected, renderer.render(params=params))
                            if helper_key:
                                labels[f"Window(Home).Property(PlexHelper.{service}.{helper_key})"] = "8.4"
                            self.assertEqual([] if helper_key else expected, renderer.render(params=params))
                            settings["script.plexhelper"] = "false"
                            self.assertEqual(expected, renderer.render(params=params))
                            labels.clear()
                            labels[f"ListItem.Rating({source})"] = "7.1"
                            self.assertEqual(expected, renderer.render(params=params))

    def test_duplicate_plex_slots_keep_first_score_across_both_media_groups(self):
        for content in ("Movies", "TVShows"):
            for first in (1, 2):
                for later in range(first + 1, 4):
                    self.assertEqual([], self.render({"ListItem.Rating(imdb)": "7.1"}, {f"CustomRating.{content}.Item0{first}": "Plex"}, f"Item0{later}", content))

    def test_missing_public_ratings_never_use_personal_rating_or_version_count(self):
        self.assertEqual([], self.render({"ListItem.UserRating": "9", "ListItem.Property(Versions)": "4", "ListItem.Rating": "0.0", "ListItem.Rating(imdb)": "0.0"}))
        self.assertEqual([], self.render({}))

    def test_disabled_other_slot_does_not_hide_unknown_provider(self):
        self.assertEqual(["Plex: 6.2/10"], self.render({"ListItem.Rating": "6.2"}, {"CustomRating.Movies.Item02": "None"}))

    def test_unknown_public_default_uses_plex_label(self):
        self.assertEqual(["Plex: 6.2/10"], self.render({"ListItem.Rating": "6.2"}))


class PlexSkinContracts(unittest.TestCase):
    def test_four_search_rules_browse_lists_without_query_affixes(self):
        rules = ET.parse(SKIN_ROOT / "shortcuts/generator/data/setup/search_path.xml").getroot()
        values = {}
        for group in rules.findall("rules"):
            for rule in group.findall("rule"):
                if rule.findtext("condition") == "{item_path}==" + LISTS:
                    values[group.get("name")] = rule.findtext("value") or ""
        self.assertEqual({"widget_path": "", "widget_path_end": "", "widget_target": "videos", "widget_search_variable": "Path_PlexLists"}, values)

    def test_startup_migrates_all_slots_and_preserves_blank_defaults(self):
        startup = json.loads((SKIN_ROOT / "shortcuts/skinvariables-startup.json").read_text())
        records = []
        def collect(value):
            if isinstance(value, dict):
                if "rules" in value:
                    records.append(value)
                for child in value.values():
                    collect(child)
            elif isinstance(value, list):
                for child in value:
                    collect(child)
        collect(startup)
        for content in ("Movies", "TVShows"):
            for index in (1, 2, 3):
                key = f"CustomRating.{content}.Item{index:02}"
                self.assertTrue(any(f"Skin.String({key},Trakt)" in row["rules"] and row["value"] == f"Skin.SetString({key},Plex)" for row in records), key)
            for index, source in ((1, "Plex"), (2, "RottenTomatoesCritic")):
                key = f"CustomRating.{content}.Item{index:02}"
                self.assertTrue(any(f"String.IsEmpty(Skin.String({key}))" in row["rules"] and row["value"] == f"Skin.SetString({key},{source})" for row in records), key)
            self.assertFalse(any(f"String.IsEmpty(Skin.String(CustomRating.{content}.Item03))" in row.get("rules", []) for row in records))

    def test_ratings_monitor_covers_third_slots(self):
        monitor = ET.parse(SKIN_ROOT / "1080i/Includes_Actions.xml").find("expression[@name='Exp_RatingsMonitor_UsesData']")
        for content in ("Movies", "TVShows"):
            for index in (1, 2, 3):
                for source in ("Plex", "IMDb"):
                    self.assertIn(f"Skin.String(CustomRating.{content}.Item{index:02},{source})", monitor.text, (content, index, source))

    def test_plex_badges_share_the_corner_of_the_played_badge(self):
        layouts = ET.parse(SKIN_ROOT / "1080i/Includes_Layouts.xml").getroot()
        # The detailed list shows the played state beside its text, so its thumbnail asks for the Plex badges
        self.assertEqual(["Layout_MediaList_Detailed"], [
            layout.get("name") for layout in layouts.findall("include")
            if layout.find(".//include[@content='Object_PlexOverlays']") is not None])
        objects = ET.parse(SKIN_ROOT / "1080i/Includes_Objects.xml").getroot()
        indicator = objects.find("include[@name='Object_Indicator']")
        nested = indicator.find("definition/include[@content='Object_PlexOverlays']")
        for name in ("listitem", "selected", "focus_dynamic", "focus_condition", "top", "right"):
            self.assertEqual(f"$PARAM[{name}]", nested.findtext(f"param[@name='{name}']"), name)
        self.assertIsNotNone(nested.find("nested"), "The focused or unfocused visibility must reach the Plex badges")
        for include in (indicator, objects.find("include[@name='Object_PlexOverlays']")):
            self.assertEqual(("-36", "-36"), tuple(include.findtext(f"param[@name='{side}']") for side in ("top", "right")))

    def test_played_state_and_library_replace_the_watchlist_badge(self):
        root = ET.parse(SKIN_ROOT / "1080i/Includes_Objects.xml").getroot()
        overlay = root.find("include[@name='Object_PlexOverlays']/definition/control")
        self.assertEqual("group", overlay.get("type"), "A list-item layout cannot pass item context through a grouplist")
        active, watchlist, favourites = overlay.findall("control")
        # A search or a download replaces the library badge and the Watchlist badge
        in_progress = "String.Contains(Window(Home).Property(PlexHelper.Watchlist.Active),$PARAM[listitem].UniqueID(plex))"
        self.assertIn(in_progress, active.findall("visible")[1].text)
        self.assertEqual(f"![{active.findall('visible')[1].text}]", watchlist.findall("visible")[1].text)
        library = root.find("include[@name='Object_Indicator_Visible']/definition/include/param[@name='library']").text
        self.assertIn(f"+ {in_progress}] + ", library)
        self.assertEqual("None", watchlist.findtext("include[@content='Object_Indicator_Visible']/param[@name='include_type']"))
        self.assertIsNone(favourites.find("include[@content='Object_Indicator_Visible']"))
        self.assertEqual("88", favourites.findtext("top"))
        for group, kind, types in ((watchlist, "Watchlist", ["movie", "tvshow"]),
                                   (favourites, "Favourites", ["movie", "tvshow", "season", "episode"])):
            badges = group.findall("include[@content='Object_PlexMembershipBadge']")
            self.assertEqual([(kind, t) for t in types], [
                (b.findtext("param[@name='kind']"), b.findtext("param[@name='type']")) for b in badges])

    def test_discover_and_search_show_the_library_badge_and_no_played_state(self):
        root = ET.parse(SKIN_ROOT / "1080i/Includes_Objects.xml").getroot()
        visible = root.find("include[@name='Object_Indicator_Visible']")
        # Written out in each state: Kodi leaves a $PARAM inside the default of another param unresolved
        self.assertFalse([p.text for p in visible.findall("param") if "$PARAM" in p.text])
        discover = "[!String.IsEmpty($PARAM[listitem].Property(ratingKey)) | Window.IsVisible(1105)]"
        states = {p.get("name"): p.text for p in visible.findall("definition/include/param")}
        self.assertIn("!String.IsEmpty($PARAM[listitem].DBID)", states["library"])
        self.assertIn(f"| {discover}]", states["library"])
        for state in ("episodes", "progress", "watched"):
            self.assertTrue(states[state].startswith(f"!{discover} + "), state)

    def test_nextaired_uses_local_calendar_independent_of_stored_mode(self):
        root = ET.parse(SKIN_ROOT / "1080i/Includes_NextAired.xml")
        self.assertEqual([f"plugin://plugin.video.plexkodiconnect/starlight/calendar?day={day}&reload=$INFO[System.Time(hh)]"
                          for day in range(-1, 7)], [node.text for node in root.iter("content")])


if __name__ == "__main__":
    unittest.main()
