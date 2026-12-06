import pathlib
import unittest
import xml.etree.ElementTree as ET


SKIN_ROOT = pathlib.Path(__file__).resolve().parent.parent


class BackgroundVisualisationTests(unittest.TestCase):
    def test_background_video_guards_visualisation_control_as_opt_in(self):
        tree = ET.parse(SKIN_ROOT / "1080i" / "Includes_Background.xml")
        root = tree.getroot()
        bg_video = None
        for inc in root.findall("include"):
            if inc.get("name") == "Background_Video":
                bg_video = inc
                break
        self.assertIsNotNone(bg_video, "Background_Video include missing")
        vis_controls = [
            ctrl for ctrl in bg_video.iter("control")
            if ctrl.get("type") == "visualisation"
        ]
        self.assertEqual(len(vis_controls), 1)
        vis_text = (vis_controls[0].findtext("visible") or "").strip()
        self.assertIn("Skin.HasSetting(Background.EnableVisualisation)", vis_text)
        self.assertIn("Player.HasAudio", vis_text)
        self.assertIn("!Player.Paused", vis_text)
        self.assertIn("Visualisation.Enabled", vis_text)

    def test_video_is_not_playing_expression_matches_opt_in_setting(self):
        tree = ET.parse(SKIN_ROOT / "1080i" / "Includes_Expressions.xml")
        expr_text = ""
        for expr in tree.getroot().findall("expression"):
            if expr.get("name") == "Exp_Video_IsNotPlaying":
                expr_text = (expr.text or "").strip()
                break
        self.assertIn("Skin.HasSetting(Background.EnableVisualisation)", expr_text)
        self.assertNotIn("Background.Visualisation.Disabled", expr_text)

    def test_skin_settings_and_strings_expose_background_visualisation_toggle(self):
        settings_xml = (SKIN_ROOT / "1080i" / "Includes_SkinSettings.xml").read_text(encoding="utf-8")
        self.assertIn("Skin.ToggleSetting(Background.EnableVisualisation)", settings_xml)
        self.assertIn("$LOCALIZE[31998]", settings_xml)

        strings = (SKIN_ROOT / "language" / "resource.language.en_gb" / "strings.po").read_text(encoding="utf-8")
        self.assertIn('msgctxt "#31998"\nmsgid "Background visualisation"', strings)

    def test_music_visualisation_keeps_fullscreen_vis_and_skips_hidden_slideshow(self):
        tree = ET.parse(SKIN_ROOT / "1080i" / "MusicVisualisation.xml")
        root = tree.getroot()
        onloads = [elem.get("condition", "") for elem in root.findall("onload") if "script.artistslideshow" in (elem.text or "")]
        self.assertEqual(len(onloads), 1)
        self.assertIn("!Skin.HasSetting(Visualisation.HideSlideshow)", onloads[0])

        vis_controls = [ctrl for ctrl in root.iter("control") if ctrl.get("type") == "visualisation"]
        self.assertEqual(len(vis_controls), 1)
        vis_conditions = [elem.text or "" for elem in vis_controls[0].findall("visible")]
        self.assertIn("Visualisation.Enabled", vis_conditions)


if __name__ == "__main__":
    unittest.main()
