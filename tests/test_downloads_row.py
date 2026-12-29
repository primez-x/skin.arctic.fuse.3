"""The Downloads row reaches a saved Home menu.

Failure modes: the row is missing after an update, is not the second row, comes back after the
user removes the row, shows twice, or an unreadable menu is lost."""

import json
import re
import tempfile
import unittest
from pathlib import Path

from test_legacy_image_path_migration import SKIN_ROOT, _load_service

SAVED = [{"label": "Continue Watching", "path": "plugin://a", "guid": "guid-00000001"},
         {"label": "New Movies", "path": "special://b", "guid": "guid-00000002"}]


class DownloadsRowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        nodes = root / "profile/addon_data/script.skinvariables/nodes/skin.arctic.fuse.3"
        nodes.mkdir(parents=True)
        self.menu, self.values, self.commands = nodes / "skinvariables-shortcut-homewidgets.json", {}, []
        self.service = _load_service(root / "skin", root / "profile", root / "resource", self.values, [])
        self.service.xbmc.getInfoLabel = lambda query: self.values.get(query[12:-1], "")

        def execute(command):
            self.commands.append(command)
            match = re.fullmatch(r"Skin\.SetString\(([^,()]+),(.*)\)", command)
            if match:
                self.values[match[1]] = match[2]

        self.service.xbmc.executebuiltin = execute

    def paths(self):
        return [row["path"] for row in json.loads(self.menu.read_text())]

    def test_row_is_second_and_the_menus_are_built_again(self):
        self.menu.write_text(json.dumps(SAVED))
        self.assertTrue(self.service._add_downloads_row())
        self.assertEqual(["plugin://a", "Downloads", "special://b"], self.paths())
        self.assertEqual(3, len({row["guid"] for row in json.loads(self.menu.read_text())}))
        self.assertIn("Shortcuts.RebuildDateTime", self.values)

    def test_removed_row_stays_removed(self):
        self.menu.write_text(json.dumps(SAVED))
        self.service._add_downloads_row()
        self.menu.write_text(json.dumps(SAVED))
        self.assertFalse(self.service._add_downloads_row())
        self.assertEqual(2, len(self.paths()))

    def test_menu_with_the_row_does_not_change(self):
        self.menu.write_text(json.dumps(SAVED + [{"path": "Downloads"}]))
        self.assertFalse(self.service._add_downloads_row())
        self.assertEqual({"Migration.DownloadsRow": "1"}, self.values)

    def test_unreadable_menu_is_kept_and_tried_again(self):
        self.menu.write_text("[{")
        self.assertFalse(self.service._add_downloads_row())
        self.assertEqual(("[{", {}), (self.menu.read_text(), self.values))

    def test_new_profile_gets_the_row_from_the_skin_default(self):
        default = json.loads((SKIN_ROOT / "shortcuts/skinvariables-shortcut-homewidgets.json").read_text(encoding="utf-8"))
        self.assertEqual("Downloads", default[1]["path"])
        self.assertFalse(self.service._add_downloads_row())


if __name__ == "__main__":
    unittest.main()
