import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


SKIN_ROOT = Path(__file__).resolve().parents[1]
NULL_PLAYLIST = "special://skin/extras/playlists/Null.xsp"
EPISODE_PATH = "$INFO[Container(5018).ListItem.FolderPath]"


class DialogInfoEpisodeProviderTests(unittest.TestCase):
    def test_episode_provider_has_a_nonempty_fallback_path(self):
        paths = ET.parse(SKIN_ROOT / "1080i" / "Includes_Paths.xml").getroot()
        variable = paths.find("./variable[@name='Path_VideoInfo_OnlineEpisodes']")

        self.assertIsNotNone(variable)
        values = variable.findall("value")
        self.assertEqual(len(values), 2)
        self.assertEqual(values[0].text, NULL_PLAYLIST)
        self.assertEqual(
            values[0].get("condition"),
            "String.IsEmpty(Container(5018).ListItem.FolderPath)",
        )
        self.assertEqual(values[1].text, EPISODE_PATH)
        self.assertIsNone(values[1].get("condition"))
        ET.parse(SKIN_ROOT / "extras" / "playlists" / "Null.xsp")

    def test_episode_widget_uses_the_guarded_path_variable(self):
        dialog_info = ET.parse(
            SKIN_ROOT / "1080i" / "Includes_DialogInfo.xml"
        ).getroot()
        episode_rows = [
            include
            for include in dialog_info.findall(".//include[@content='Widget_Info_Row']")
            if (include.find("param[@name='id']") is not None)
            and include.find("param[@name='id']").text == "19"
            and (include.find("param[@name='label']") is not None)
            and "Container(5018)" in (include.find("param[@name='label']").text or "")
        ]

        # One row for library and Plex Discover shows (under the action buttons), one for other online shows.
        self.assertEqual(len(episode_rows), 2)
        for row in episode_rows:
            self.assertEqual(
                row.find("content").text,
                "$VAR[Path_VideoInfo_OnlineEpisodes]",
            )
        self.assertEqual(
            sorted("Exp_DialogInfo_ShowRows" in row.get("condition") and
                   not row.get("condition").startswith("!") for row in episode_rows),
            [False, True],
        )

    def test_discover_shows_use_the_rows_of_library_shows(self):
        skin = SKIN_ROOT / "1080i"
        expressions = {n.get("name"): n.text for n in ET.parse(skin / "Includes_Expressions.xml").getroot().findall("expression")}
        # Never both: each row id may exist once on the page
        self.assertIn("!$EXP[Exp_DialogInfo_DiscoverTV]", expressions["Exp_DialogInfo_LibraryTV"])
        self.assertIn("!String.IsEmpty(ListItem.Property(ratingKey))", expressions["Exp_DialogInfo_DiscoverTV"])
        rows = ET.parse(skin / "Includes_DialogInfo.xml").getroot().findall(".//include[@content='Widget_Info_Row']")
        seasons = {row.get("condition"): row for row in rows if row.findtext("param[@name='id']") == "18"}
        discover = seasons["$EXP[Exp_DialogInfo_DiscoverTV]"].find("content")
        self.assertEqual("plugin://plugin.video.plexkodiconnect/?mode=discover_children&rating_key=$INFO[ListItem.Property(ratingKey)]", discover.text)
        self.assertIsNone(discover.get("sortby"), "a sort by season puts the specials first")
        self.assertIn("$EXP[Exp_DialogInfo_LibraryTV]", seasons)


if __name__ == "__main__":
    unittest.main()
