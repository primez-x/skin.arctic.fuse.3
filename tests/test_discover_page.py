"""Discover is the page behind the search icon, and Search opens from the icon.

Failure modes: a press on the icon opens the hub submenu too, Search replaces Discover (Back
then has no page to return to), Left/Right in Search jumps between hubs, Back in Search needs
two presses, or an editor row or an old profile leaves Discover without the menu bar."""

import json
import unittest
import xml.etree.ElementTree as ET

from test_plex_discover import SHORTCUTS, SKIN, WATCHLIST



def _include(name, include):
    return next(n for n in ET.parse(SKIN / name).getroot().iter("include") if n.get("name") == include)


class DiscoverPageTests(unittest.TestCase):
    def test_press_opens_search_on_top_and_nothing_else(self):
        clicks = [(n.get("condition") or "", n.text) for n in _include("Includes_Home.xml", "Home_Control").iter("onclick")]
        discover = [text for condition, text in clicks if "Window.IsVisible(1104)" in condition.replace("!Window.IsVisible(1104)", "")]
        self.assertEqual(["ActivateWindow(1105)"], discover)
        for condition, text in clicks:
            if "Shortcut.Path" in text:
                self.assertIn("!Window.IsVisible(1104)", condition)

    def test_search_has_no_way_to_another_hub_and_closes_on_back(self):
        search = ET.parse(SKIN / "Includes_Search.xml").getroot()
        actions = [n.text or "" for tag in ("onleft", "onright", "onback", "onfocus") for n in search.iter(tag)]
        self.assertFalse([a for a in actions if "Container(399)" in a or "RefocusMenu" in a])
        keys = next(n for n in search.iter("control") if n.get("id") == "301")
        self.assertEqual([], keys.findall("onback"))
        self.assertFalse([a for a in actions if a.startswith("SetProperty(HomeSwitcher.IsVisible")])

    def test_search_moves_up_into_the_place_of_the_date_and_time(self):
        search = _include("Includes_Search.xml", "Search")
        content = next(n for n in search.iter("control") if n.get("id") == "400")
        self.assertEqual(("-40", "1080"), (content.findtext("top"), content.findtext("height")))
        self.assertIsNone(content.find(".//include[@content='Furniture_Header']"))
        header = next(g for g in search.iter("control") if g.find("include[@content='Furniture_Header']") is not None)
        slide = header.find("animation[@effect='slide']")
        self.assertEqual(("WindowOpen", "0", "0,-200"), (slide.text, slide.get("start"), slide.get("end")))

    def test_discover_always_has_the_menu_bar(self):
        startup = json.dumps(json.loads((SHORTCUTS / "skinvariables-startup.json").read_text()))
        self.assertIn("Skin.SetString(HomeSwitcher.1104.Toggle,true)", startup)
        rows = {n.findtext("property[@name='editmenu']"): n
                for n in ET.parse(SKIN / "Custom_1115_Window_Shortcuts.xml").getroot().iter("item")}
        self.assertFalse([n.text for n in rows["menu=1104"].findall("onclick") if ".Toggle]" in n.text])

    def test_the_default_watchlist_is_in_the_home_submenu_only(self):
        paths = {name: [r["path"] for r in json.loads(
            (SHORTCUTS / f"skinvariables-shortcut-{name}.json").read_text(encoding="utf-8"))]
            for name in ("1104widgets", "homesubmenu")}
        self.assertNotIn(WATCHLIST, paths["1104widgets"])
        self.assertIn(WATCHLIST, paths["homesubmenu"])


if __name__ == "__main__":
    unittest.main()
