"""YTM4K Music Hub (1103), Home widget, and Global Search wiring and one-time migration."""

import json
import re
import tempfile
import types
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from test_legacy_image_path_migration import SKIN_ROOT, _load_service


ICONS = "resource://resource.images.arctic.fuse.3/extras/icons/"
YTM_PLUGIN = "plugin://plugin.audio.ytm4k/"
MARKER = "Migration.YTM4KMusic"
ROLLBACK = ".before-ytm4k-music-migration"

BASEMENT_SUBMENU = [
    {"label": "", "icon": "", "path": "", "target": "", "submenu": [], "widgets": [], "guid": "guid-d0ecac60"},
    {"label": "Liked Songs", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_saved_tracks",
     "icon": ICONS + "heart.png", "target": "music", "guid": "guid-4291dee1"},
    {"label": "Playlists", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_playlists&ownerid=1268906659",
     "icon": ICONS + "list.png", "target": "music", "guid": "guid-1fe39e29"},
    {"label": "Artists", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_saved_artists",
     "icon": ICONS + "artist.png", "target": "music", "guid": "guid-48381896"},
    {"label": "Albums", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_saved_albums",
     "icon": ICONS + "cd.png", "target": "music", "guid": "guid-6d980107"},
    {"label": "Search", "path": "plugin://plugin.audio.spotifykodiconnect/?action=search",
     "icon": ICONS + "search.png", "target": "music", "guid": "guid-5c6caded"},
]

BASEMENT_WIDGETS = [
    {"label": "Made For You", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_category&applyfilter=0JQ5DAt0tbjZptfcdMSKl3",
     "icon": ICONS + "spotify.png", "target": "music", "guid": "guid-bc61f05d", "widget_style": "Square", "widget_limit": "7"},
    {"label": "New Releases", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_category&applyfilter=0JQ5DAqbMKFGaKcChsSgUO",
     "icon": ICONS + "audiogenre.png", "target": "music", "guid": "guid-75df402d", "widget_style": "Square", "widget_limit": "7"},
    {"label": "Trending", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_category&applyfilter=0JQ5DAqbMKFQIL0AXnG5AK",
     "icon": ICONS + "arrow-trend-up.png", "target": "music", "guid": "guid-edf37a67", "widget_style": "Square", "widget_limit": "7"},
    {"label": "Mood", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_category&applyfilter=0JQ5DAqbMKFzHmL4tf05da",
     "icon": ICONS + "masks-theater.png", "target": "music", "guid": "guid-02cc099a", "widget_style": "Square"},
    {"label": "Workout", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_category&applyfilter=0JQ5DAqbMKFAXlCG6QvYQ4",
     "icon": ICONS + "dumbbell.png", "target": "music", "guid": "guid-4330f18d", "widget_style": "Square"},
    {"label": "Featured playlists", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_playlists&applyfilter=featured",
     "icon": ICONS + "list.png", "target": "music", "guid": "guid-dbc406cb", "widget_style": "Square", "widget_limit": "7"},
]

BASEMENT_HOME = [
    {"label": "Continue Watching", "icon": ICONS + "circle-play.png",
     "path": "plugin://plugin.video.plexkodiconnect/?mode=browseplex&key=%2Fhubs%2FcontinueWatching&plex_type=mixed",
     "target": "videos", "guid": "guid-56451e64", "widget_style": "Landscape"},
    {"label": "Explore", "path": "plugin://plugin.audio.spotifykodiconnect/?action=browse_main_explore",
     "icon": ICONS + "spotify.png", "target": "music", "guid": "guid-60f10386", "widget_style": "Square"},
]

SAVED_SEARCH = [
    {"label": "Movies", "icon": ICONS + "film.png", "path": "DefaultSearch-Movies",
     "target": "videos", "widget_style": "Poster", "guid": "guid-808f8787"},
    {"label": "Spotify Songs", "path": "DefaultSearch-SpotifySongs", "icon": ICONS + "spotify.png",
     "target": "", "guid": "guid-59a5fcca"},
    {"label": "Spotify Artists", "path": "DefaultSearch-SpotifyArtists", "icon": ICONS + "spotify.png",
     "target": "", "guid": "guid-7f96c997"},
    {"label": "Spotify Playlists", "path": "DefaultSearch-SpotifyPlaylists", "icon": ICONS + "spotify.png",
     "target": "", "guid": "guid-2095d5c6"},
    {"label": "Spotify Albums", "path": "DefaultSearch-SpotifyAlbums", "icon": ICONS + "spotify.png",
     "target": "", "guid": "guid-83d47800"},
    {"label": "YouTube", "icon": ICONS + "youtube.png", "path": "DefaultSearch-Youtube",
     "target": "videos", "widget_style": "Landscape", "guid": "guid-4bac588c"},
]


class YTM4KSkinDefaultsTests(unittest.TestCase):
    def test_search_path_rules_cover_all_five_ytm4k_searches(self):
        rules_root = ET.parse(SKIN_ROOT / "shortcuts/generator/data/setup/search_path.xml").getroot()
        expected = {
            "DefaultSearch-YTM4KSongs": ("plugin://plugin.audio.ytm4k/search/?filter=songs&amp;q=", "music"),
            "DefaultSearch-YTM4KArtists": ("plugin://plugin.audio.ytm4k/search/?filter=artists&amp;q=", "music"),
            "DefaultSearch-YTM4KAlbums": ("plugin://plugin.audio.ytm4k/search/?filter=albums&amp;q=", "music"),
            "DefaultSearch-YTM4KPlaylists": ("plugin://plugin.audio.ytm4k/search/?filter=playlists&amp;q=", "music"),
            "DefaultSearch-YTM4KVideos": ("plugin://plugin.audio.ytm4k/search/?filter=videos&amp;q=", "videos"),
        }
        groups = {group.get("name"): {
            rule.findtext("condition"): (rule.findtext("value") or "")
            for rule in group.findall("rule")
        } for group in rules_root.findall("rules")}

        for key, (path, target) in expected.items():
            cond = f"{{item_path}}=={key}"
            with self.subTest(key=key):
                self.assertEqual(path, groups["widget_path"][cond])
                self.assertEqual(target, groups["widget_target"][cond])
                self.assertEqual("Path_SearchTerm_SingleEncoded", groups["widget_search_variable"][cond])

    def test_default_1103_menus_and_search_defaults_target_ytm4k(self):
        submenu = json.loads((SKIN_ROOT / "shortcuts/skinvariables-shortcut-1103submenu.json").read_text(encoding="utf-8"))
        self.assertEqual(
            ["liked/", "playlists/", "artists/", "albums/", "history/", "search/", "cast/"],
            [row["path"][len(YTM_PLUGIN):] for row in submenu],
        )
        for row in submenu:
            self.assertTrue(row["path"].startswith(YTM_PLUGIN))
            self.assertEqual("music", row["target"])
            self.assertTrue(row["icon"].startswith(ICONS))

        widgets = json.loads((SKIN_ROOT / "shortcuts/skinvariables-shortcut-1103widgets.json").read_text(encoding="utf-8"))
        self.assertEqual(
            ["quick_picks/", "listen_again/", "new_releases/", "charts/", "moods/", "playlists/"],
            [row["path"][len(YTM_PLUGIN):] for row in widgets],
        )
        for row in widgets:
            self.assertTrue(row["path"].startswith(YTM_PLUGIN))
            self.assertEqual("music", row["target"])
            self.assertEqual("Square", row["widget_style"])
            self.assertTrue(row["icon"].startswith(ICONS))

        search_defaults = json.loads((SKIN_ROOT / "shortcuts/skinvariables-shortcut-searchwidgets.json").read_text(encoding="utf-8"))
        paths = [row["path"] for row in search_defaults]
        for expected_path in (
            "DefaultSearch-YTM4KSongs",
            "DefaultSearch-YTM4KArtists",
            "DefaultSearch-YTM4KAlbums",
            "DefaultSearch-YTM4KPlaylists",
        ):
            self.assertIn(expected_path, paths)

        config = json.loads((SKIN_ROOT / "shortcuts/skinvariables-shortcut-config.json").read_text(encoding="utf-8"))
        search_picker_paths = [row["path"] for row in config["grouping://shortcuts/search/"]]
        for expected_path in (
            "DefaultSearch-YTM4KSongs",
            "DefaultSearch-YTM4KArtists",
            "DefaultSearch-YTM4KAlbums",
            "DefaultSearch-YTM4KPlaylists",
            "DefaultSearch-YTM4KVideos",
        ):
            self.assertIn(expected_path, search_picker_paths)


class YTM4KMusicMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.profile = root / "profile"
        self.nodes = self.profile / "addon_data/script.skinvariables/nodes/skin.arctic.fuse.3"
        self.nodes.mkdir(parents=True)
        self.values = {}
        self.commands = []
        self.addons = {"plugin.audio.ytm4k"}
        self.service = _load_service(root / "skin", self.profile, root / "resource", self.values, [])
        self.service.xbmc.getInfoLabel = lambda query: self.values.get(query[12:-1], "") \
            if query.startswith("Skin.String(") else ""

        def visible(condition):
            match = re.fullmatch(r"System\.HasAddon\(([^()]+)\)", condition)
            return bool(match) and match[1] in self.addons

        def execute(command):
            self.commands.append(command)
            match = re.fullmatch(r"Skin\.SetString\(([^,()]+),(.*)\)", command)
            if match:
                self.values[match[1]] = match[2]

        self.service.xbmc.getCondVisibility = visible
        self.service.xbmc.executebuiltin = execute

    def save(self, name, data):
        path = self.nodes / name
        text = json.dumps(data, indent=4) + "\n"
        path.write_text(text, encoding="utf-8")
        return path, text

    def test_remaps_hub_home_search_and_icon_with_rollback_and_cache_clear(self):
        sub_path, sub_orig = self.save("skinvariables-shortcut-1103submenu.json", BASEMENT_SUBMENU)
        wid_path, wid_orig = self.save("skinvariables-shortcut-1103widgets.json", BASEMENT_WIDGETS)
        home_path, home_orig = self.save("skinvariables-shortcut-homewidgets.json", BASEMENT_HOME)
        srch_path, srch_orig = self.save("skinvariables-shortcut-searchwidgets.json", SAVED_SEARCH)
        self.values["HomeSwitcher.1103.Icon"] = ICONS + "spotify.png"

        self.assertTrue(self.service._migrate_ytm4k_music())

        # Submenu keeps leading spacer, remaps 5 tabs with original GUIDs, and adds History + Cast & Remote.
        sub = json.loads(sub_path.read_text(encoding="utf-8"))
        self.assertEqual("guid-d0ecac60", sub[0]["guid"])
        self.assertEqual("", sub[0]["path"])
        self.assertEqual(
            [
                "plugin://plugin.audio.ytm4k/liked/",
                "plugin://plugin.audio.ytm4k/playlists/",
                "plugin://plugin.audio.ytm4k/artists/",
                "plugin://plugin.audio.ytm4k/albums/",
                "plugin://plugin.audio.ytm4k/history/",
                "plugin://plugin.audio.ytm4k/search/",
                "plugin://plugin.audio.ytm4k/cast/",
            ],
            [row["path"] for row in sub[1:]],
        )
        self.assertEqual("guid-4291dee1", sub[1]["guid"])
        self.assertEqual("guid-5c6caded", sub[6]["guid"])
        self.assertEqual(len(sub), len({row["guid"] for row in sub}))

        # Music Hub widgets remap all 6 Spotify rows while keeping widget_limit and GUIDs.
        wid = json.loads(wid_path.read_text(encoding="utf-8"))
        self.assertEqual(
            [
                ("Quick Picks", "plugin://plugin.audio.ytm4k/quick_picks/"),
                ("New Releases", "plugin://plugin.audio.ytm4k/new_releases/"),
                ("Charts & Trending", "plugin://plugin.audio.ytm4k/charts/"),
                ("Moods & Genres", "plugin://plugin.audio.ytm4k/moods/"),
                ("Listen Again", "plugin://plugin.audio.ytm4k/listen_again/"),
                ("Playlists", "plugin://plugin.audio.ytm4k/playlists/"),
            ],
            [(row["label"], row["path"]) for row in wid],
        )
        self.assertEqual("7", wid[0]["widget_limit"])
        self.assertEqual("guid-bc61f05d", wid[0]["guid"])

        # Home widgets remap Spotify Explore to Quick Picks while preserving Plex Continue Watching.
        home = json.loads(home_path.read_text(encoding="utf-8"))
        self.assertEqual(BASEMENT_HOME[0], home[0])
        self.assertEqual("plugin://plugin.audio.ytm4k/quick_picks/", home[1]["path"])
        self.assertEqual("Quick Picks", home[1]["label"])
        self.assertEqual("guid-60f10386", home[1]["guid"])

        # Search widgets remap all 4 Spotify rows in place and leave Movies + YouTube intact.
        srch = json.loads(srch_path.read_text(encoding="utf-8"))
        self.assertEqual(SAVED_SEARCH[0], srch[0])
        self.assertEqual(SAVED_SEARCH[-1], srch[-1])
        self.assertEqual(
            [
                "DefaultSearch-YTM4KSongs",
                "DefaultSearch-YTM4KArtists",
                "DefaultSearch-YTM4KPlaylists",
                "DefaultSearch-YTM4KAlbums",
            ],
            [row["path"] for row in srch[1:5]],
        )
        self.assertTrue(all(row["target"] == "music" and row["widget_style"] == "Square" for row in srch[1:5]))

        # Hub 1103 icon switches from spotify.png to music.png.
        self.assertEqual(ICONS + "music.png", self.values["HomeSwitcher.1103.Icon"])
        self.assertEqual("1", self.values[MARKER])

        # Rollback files hold exact original contents and Home cache properties are cleared.
        for path, orig in ((sub_path, sub_orig), (wid_path, wid_orig), (home_path, home_orig), (srch_path, srch_orig)):
            self.assertEqual(orig, path.with_name(path.name + ROLLBACK).read_text(encoding="utf-8"))
            self.assertIn(f"ClearProperty(SkinVariables.ShortcutsNode.skin.arctic.fuse.3-{path.name},Home)", self.commands)
        self.assertIn("ClearProperty(Shortcuts.Checked.Version,Home)", self.commands)

        # Second run is a complete no-op.
        self.commands.clear()
        self.assertFalse(self.service._migrate_ytm4k_music())
        self.assertEqual([], self.commands)

    def test_appends_ytm4k_search_widgets_when_saved_search_had_no_spotify_entries(self):
        saved = [SAVED_SEARCH[0], SAVED_SEARCH[-1]]
        srch_path, _ = self.save("skinvariables-shortcut-searchwidgets.json", saved)
        self.assertTrue(self.service._migrate_ytm4k_music())
        srch = json.loads(srch_path.read_text(encoding="utf-8"))
        self.assertEqual(saved, srch[:2])
        self.assertEqual(
            [
                "DefaultSearch-YTM4KSongs",
                "DefaultSearch-YTM4KArtists",
                "DefaultSearch-YTM4KAlbums",
                "DefaultSearch-YTM4KPlaylists",
            ],
            [row["path"] for row in srch[2:]],
        )
        self.assertEqual(len(srch), len({row["guid"] for row in srch}))

    def test_absent_addon_stays_pending_until_installed(self):
        self.addons.clear()
        srch_path, orig = self.save("skinvariables-shortcut-searchwidgets.json", SAVED_SEARCH)
        self.assertFalse(self.service._migrate_ytm4k_music())
        self.assertEqual(orig, srch_path.read_text(encoding="utf-8"))
        self.assertNotIn(MARKER, self.values)

        self.addons.add("plugin.audio.ytm4k")
        self.assertTrue(self.service._migrate_ytm4k_music())
        self.assertEqual("1", self.values[MARKER])

    def test_corrupt_json_leaves_marker_unset_and_retries(self):
        bad = self.nodes / "skinvariables-shortcut-1103widgets.json"
        bad.write_bytes(b"[{corrupt")
        with patch.object(self.service.xbmc, "log") as log:
            self.assertFalse(self.service._migrate_ytm4k_music())
        log.assert_called()
        self.assertNotIn(MARKER, self.values)

        self.save("skinvariables-shortcut-1103widgets.json", BASEMENT_WIDGETS)
        self.assertTrue(self.service._migrate_ytm4k_music())
        self.assertEqual("1", self.values[MARKER])

    def test_startup_migrates_without_skin_version_change(self):
        self.service.xbmc.Monitor = lambda: types.SimpleNamespace(waitForAbort=lambda seconds: False)
        self.service.xbmc.executeJSONRPC = lambda payload: json.dumps({"result": {"currentwindow": {"id": 10000}}})
        version = self.profile / "addon_data/skin.arctic.fuse.3/update_recovery.version"
        version.parent.mkdir(parents=True)
        version.write_text("3.9.0")
        srch_path, _ = self.save("skinvariables-shortcut-searchwidgets.json", SAVED_SEARCH)
        self.service.main()
        srch = json.loads(srch_path.read_text(encoding="utf-8"))
        self.assertIn("DefaultSearch-YTM4KSongs", [row["path"] for row in srch])


if __name__ == "__main__":
    unittest.main()
