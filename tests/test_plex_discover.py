"""Search and the Discover hub use Plex Discover (PlexKodiConnect), not TMDb Helper.

Failure modes: a saved menu keeps TMDb rows, a TMDb row the user adds later is converted
again, an owned menu entry changes, or the search term reaches PlexKodiConnect unencoded."""

import json
import re
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from test_legacy_image_path_migration import SKIN_ROOT, _load_service

SKIN = SKIN_ROOT / "1080i"
SHORTCUTS = SKIN_ROOT / "shortcuts"
PKC = "plugin://plugin.video.plexkodiconnect/"
TMDB = "plugin://plugin.video.themoviedb.helper/"
RELOAD = "&reload=$INFO[Window(Home).Property(TMDbHelper.Widgets.Reload)]&widget=true"
MARKER = "Migration.PlexDiscover"
WATCHLIST = "plugin://plugin.video.plexkodiconnect/?mode=watchlist"
# Kodi adds the slash to the open folder, so Back does not find this start folder again
WATCHLIST_SAVED = "plugin://plugin.video.plexkodiconnect?mode=watchlist"
BLANK = {"label": "", "icon": "", "path": "", "target": "", "submenu": [], "widgets": [], "guid": "guid-blank"}


def _tmdb(info, label, guid, tmdb_type="movie"):
    return {"label": label, "icon": "old.png", "path": f"{TMDB}?info={info}&tmdb_type={tmdb_type}{RELOAD}",
            "target": "videos", "guid": guid, "widget_style": "Poster"}


class PlexDiscoverMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.profile = root / "profile"
        self.nodes = self.profile / "addon_data/script.skinvariables/nodes/skin.arctic.fuse.3"
        self.nodes.mkdir(parents=True)
        self.values = {}
        self.commands = []
        self.service = _load_service(root / "skin", self.profile, root / "resource", self.values, [])
        self.service.xbmc.getInfoLabel = lambda query: self.values.get(query[12:-1], "")

        def execute(command):
            self.commands.append(command)
            match = re.fullmatch(r"Skin\.SetString\(([^,()]+),(.*)\)", command)
            if match:
                self.values[match[1]] = match[2]

        self.service.xbmc.executebuiltin = execute

    def save(self, name, menu):
        path = self.nodes / f"skinvariables-shortcut-{name}.json"
        path.write_text(json.dumps(menu), encoding="utf-8")
        return path

    def test_discover_hub_rows_become_distinct_plex_rows_in_place(self):
        infos = ("popular", "top_rated", "upcoming", "trending_week", "now_playing", "genres")
        path = self.save("1104widgets", [_tmdb(info, info, f"guid-{i}") for i, info in enumerate(infos)])
        self.assertTrue(self.service._migrate_plex_discover())
        menu = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([f"guid-{i}" for i in range(6)], [row["guid"] for row in menu])
        hubs = [parse_qs(urlsplit(row["path"]).query)["hub_id"][0] for row in menu]
        self.assertEqual(["trending-plex", "recommended-on-services", "coming-soon", "top_watchlisted",
                          "new-for-you", "genres"], hubs)
        self.assertEqual("Trending on Plex", menu[0]["label"])
        self.assertTrue(all(row["path"].startswith(PKC) and "TMDb" not in json.dumps(row) for row in menu))
        self.assertTrue(all(row["icon"].endswith("/icons/plex.png") for row in menu))
        # The value is part of the script.skinvariables build hash; without a new one the old menus stay
        self.assertRegex(self.values["Shortcuts.RebuildDateTime"], r"^\d{4}-\d\d-\d\d_\d\d:\d\d:\d\d$")
        self.assertIn(f"ClearProperty(SkinVariables.ShortcutsNode.skin.arctic.fuse.3-{path.name},Home)", self.commands)
        self.assertTrue(path.with_name(path.name + ".before-plex-discover-migration").exists())

    def test_search_rows_become_plex_rows_and_other_rows_stay(self):
        library = {"label": "Movies", "path": "DefaultSearch-Movies", "guid": "guid-a"}
        people = {"label": "People", "path": "DefaultSearch-TMDBPeople", "guid": "guid-b"}
        recommended = _tmdb("recommendations", "Similar", "guid-c")
        path = self.save("searchwidgets", [
            library, {"label": "Movies (TMDb)", "icon": "film.png", "path": "DefaultSearch-TMDBMovies", "guid": "guid-d"},
            people, recommended, {"label": "TV Shows (TMDb)", "path": "DefaultSearch-TMDBShows", "guid": "guid-e"}])
        self.assertTrue(self.service._migrate_plex_discover())
        menu = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([library, people, recommended], [menu[0], menu[2], menu[3]])
        self.assertEqual(("Movies (Plex)", "DefaultSearch-PlexMovies", "film.png"),
                         (menu[1]["label"], menu[1]["path"], menu[1]["icon"]))
        self.assertEqual(("TV Shows (Plex)", "DefaultSearch-PlexShows"), (menu[4]["label"], menu[4]["path"]))

    def test_tmdb_row_added_after_the_migration_is_kept(self):
        self.save("1104widgets", [_tmdb("popular", "Popular", "guid-a")])
        self.assertTrue(self.service._migrate_plex_discover())
        path = self.save("1104widgets", [_tmdb("popular", "Popular", "guid-a")])
        self.commands.clear()
        self.assertFalse(self.service._migrate_plex_discover())
        self.assertIn(TMDB, path.read_text(encoding="utf-8"))
        self.assertEqual([], self.commands)

    def test_unreadable_menu_stays_pending(self):
        broken = self.save("1104widgets", [])
        broken.write_text("[", encoding="utf-8")
        self.assertFalse(self.service._migrate_plex_discover())
        self.assertNotIn(MARKER, self.values)


    def test_search_tabs_get_the_default_order_and_labels_once(self):
        def tab(path, label):
            return {"label": label, "path": path, "guid": f"guid-{path}"}
        path = self.save("searchwidgets", [
            tab("DefaultSearch-Movies", "Movies"), tab("DefaultSearch-TvShows", "Series"),
            tab("DefaultSearch-YTM4KSongs", "YTM4K Songs"), tab("DefaultSearch-PlexMovies", "Movies (Plex)"),
            tab("DefaultSearch-PlexShows", "TV Shows (Plex)"), tab("DefaultSearch-Youtube", "YouTube")])
        self.assertTrue(self.service._migrate_search_tabs())
        menu = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(["Movies", "TV Shows", "My Movies", "Series", "Songs", "YouTube"], [t["label"] for t in menu])
        self.assertEqual("guid-DefaultSearch-PlexMovies", menu[0]["guid"])
        self.assertIn("Shortcuts.RebuildDateTime", self.values)
        self.assertTrue(path.with_name(path.name + ".before-search-tabs-migration").exists())
        self.commands.clear()
        self.assertFalse(self.service._migrate_search_tabs())
        self.assertEqual([], self.commands)

    def row(self, hub, guid):
        return {"label": hub, "path": f"plugin://plugin.video.plexkodiconnect/?mode=discover_hub&hub_id={hub}",
                "target": "videos", "guid": guid, "widget_style": "Poster"}

    def shortcut(self, label, path, guid):
        return {"label": label, "path": path, "icon": "i.png", "target": "videos", "guid": guid}

    def read(self, path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_discover_shortcuts_move_to_the_home_submenu_once(self):
        # 4.15.0 made rows of the shortcuts; a profile from before has only the submenu
        for rows in ([BLANK, self.row("a", "guid-a"), self.shortcut("Watchlist", WATCHLIST_SAVED, "guid-r")],
                     [BLANK, self.row("a", "guid-a")]):
            with self.subTest(rows=len(rows)):
                self.values.clear()
                widgets = self.save("1104widgets", rows)
                home = self.save("homesubmenu", [BLANK])
                self.save("1104submenu", [BLANK, self.shortcut("Watchlist", WATCHLIST_SAVED, BLANK["guid"])])
                self.assertTrue(self.service._migrate_discover_submenu())
                self.assertEqual(["", "a"], [r["label"] for r in self.read(widgets)])
                menu = self.read(home)
                self.assertEqual(["", "Watchlist"], [r["label"] for r in menu])
                self.assertEqual((WATCHLIST, "videos", "i.png"), (menu[1]["path"], menu[1]["target"], menu[1]["icon"]))
                self.assertEqual(2, len({r["guid"] for r in menu}))
                self.assertIn("Shortcuts.RebuildDateTime", self.values)
                # A shortcut the user removes later stays removed
                self.save("homesubmenu", [BLANK])
                self.assertFalse(self.service._migrate_discover_submenu())
                self.assertEqual([BLANK], self.read(home))

    def test_a_home_shortcut_that_exists_is_not_added_again(self):
        home = self.save("homesubmenu", [self.shortcut("My list", WATCHLIST, "guid-m")])
        self.save("1104submenu", [self.shortcut("Watchlist", WATCHLIST_SAVED, "guid-w")])
        self.assertFalse(self.service._migrate_discover_submenu())
        self.assertEqual(["My list"], [r["label"] for r in self.read(home)])

    def test_no_discover_submenu_changes_nothing(self):
        rows = [self.shortcut("Watchlist", WATCHLIST_SAVED, "guid-w")]
        widgets, home = self.save("1104widgets", rows), self.save("homesubmenu", [BLANK])
        self.assertFalse(self.service._migrate_discover_submenu())
        self.assertEqual((rows, [BLANK]), (self.read(widgets), self.read(home)))

    def test_unreadable_home_submenu_keeps_the_discover_row(self):
        rows = [self.shortcut("Watchlist", WATCHLIST_SAVED, "guid-r")]
        widgets = self.save("1104widgets", rows)
        self.save("1104submenu", rows)
        self.save("homesubmenu", []).write_text("[", encoding="utf-8")
        self.assertFalse(self.service._migrate_discover_submenu())
        self.assertEqual(rows, self.read(widgets))
        self.assertNotIn("Migration.DiscoverShortcuts", self.values)


class PlexDiscoverSkinTests(unittest.TestCase):
    def test_every_search_key_ends_its_letter(self):
        # "HI" typed within a second gave "I": both letters are on phone key 4
        root = ET.parse(SKIN / "Includes_Search.xml")
        keys = next(n for n in root.iter("control") if n.get("id") == "301").findall("content/item")
        self.assertEqual(39, len(keys))
        for key in keys[:37]:
            includes = [n.text for n in key.findall("include")]
            zero = includes[0].endswith(("_0", "__"))
            self.assertEqual("Search_Key_Commit_Digit0" if zero else "Search_Key_Commit", includes[1])

    def test_search_window_has_no_tmdb_discover(self):
        for name in ("Custom_1105_Search.xml", "Includes_Search.xml"):
            self.assertNotIn("themoviedb.helper", (SKIN / name).read_text(encoding="utf-8").lower())

    def test_discover_row_shows_a_plex_hub_until_the_user_types(self):
        variable = next(n for n in ET.parse(SKIN / "Includes_Paths.xml").iter("variable")
                        if n.get("name") == "Path_PlexDiscoverSearch")
        empty, search = variable.findall("value")
        self.assertEqual("String.IsEmpty(Control.GetLabel(3000).index(1))", empty.get("condition"))
        self.assertIn("mode=discover_hub&hub_id=", empty.text)
        self.assertIn("Property(guid),discover) | !$EXP[Exp_Search_Typing]", search.get("condition"))
        self.assertEqual(f"{PKC}?mode=discover_search&text=$INFO[Control.GetLabel(3000).index(1)]", search.text)

    def test_plex_search_rows_are_defaults_and_have_every_generator_rule(self):
        defaults = [r["path"] for r in json.loads((SHORTCUTS / "skinvariables-shortcut-searchwidgets.json").read_text())]
        config = json.loads((SHORTCUTS / "skinvariables-shortcut-config.json").read_text(encoding="utf-8"))
        choices = [r["path"] for r in config["grouping://shortcuts/search/"]]
        rules = {n.get("name"): {r.findtext("condition"): r.findtext("value") for r in n}
                 for n in ET.parse(SHORTCUTS / "generator/data/setup/search_path.xml").iter("rules")}
        self.assertFalse([p for p in defaults if "TMDB" in p])
        for path, plex_type in (("DefaultSearch-PlexMovies", "movie"), ("DefaultSearch-PlexShows", "show")):
            self.assertIn(path, defaults)
            self.assertIn(path, choices)
            key = "{item_path}==" + path
            self.assertEqual(f"{PKC}?mode=discover_search&amp;plex_type={plex_type}&amp;text=", rules["widget_path"][key])
            self.assertEqual("videos", rules["widget_target"][key])
            self.assertEqual("Path_SearchTerm", rules["widget_search_variable"][key])

    def test_skin_requires_the_pkc_release_with_discover_seasons(self):
        imports = {n.get("addon"): n.get("version") for n in ET.parse(SKIN_ROOT / "addon.xml").iter("import")}
        self.assertEqual("4.3.0", imports["plugin.video.plexkodiconnect"])


if __name__ == "__main__":
    unittest.main()
