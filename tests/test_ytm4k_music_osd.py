import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


SKIN_ROOT = Path(__file__).resolve().parents[1]


class YTM4KMusicOSDTests(unittest.TestCase):
    def test_music_osd_has_ytm4k_like_and_mode_toggle_buttons(self):
        root = ET.parse(SKIN_ROOT / "1080i" / "MusicOSD.xml").getroot()
        btn_like = root.find(".//control[@id='6009']")
        self.assertIsNotNone(btn_like)
        onclicks = [el.text or "" for el in btn_like.findall("onclick")]
        self.assertTrue(any("NotifyAll(plugin.audio.spotifykodiconnect,ToggleLike,true)" in c for c in onclicks))
        self.assertTrue(any("NotifyAll(plugin.audio.ytm4k,ToggleLike,true)" in c for c in onclicks))

        btn_dislike = root.find(".//control[@id='6011']")
        self.assertIsNotNone(btn_dislike)
        self.assertIn("YTM4K.CurrentTrackId", btn_dislike.findtext("visible") or "")
        self.assertIn("NotifyAll(plugin.audio.ytm4k,ToggleDislike,true)", [el.text for el in btn_dislike.findall("onclick")])

        btn_mode = root.find(".//control[@id='6010']")
        self.assertIsNotNone(btn_mode)
        self.assertIn("YTM4K.CurrentTrackId", btn_mode.findtext("visible") or "")
        mode_clicks = [el.text or "" for el in btn_mode.findall("onclick")]
        self.assertIn("NotifyAll(plugin.audio.ytm4k,ToggleMode,true)", mode_clicks)

        icon_overlay = next(
            (inc for inc in root.findall(".//include[@content='OSD_Button_Icon_Overlay']") if inc.findtext("param[@name='id']") == "6010"),
            None,
        )
        self.assertIsNotNone(icon_overlay)
        self.assertIn("YTM4K.CurrentTrackId", icon_overlay.findtext("param[@name='visible']") or "")

    def test_youtube_shows_thumbs_and_spotify_keeps_the_heart(self):
        osd = ET.parse(SKIN_ROOT / "1080i" / "Includes_OSD.xml").getroot()

        def icon(variable, **state):
            props = {"Spotify.CurrentTrackId": "", "Spotify.CurrentTrackLiked": "", "YTM4K.CurrentTrackLiked": "",
                     "YTM4K.CurrentTrackDisliked": ""}
            props.update({key.replace("_", ".", 1): value for key, value in state.items()})
            for value in osd.findall(f"./variable[@name='{variable}']/value"):
                terms = [t for t in (value.get("condition") or "").split(" + ") if t]
                if all(bool(props[re.search(r"Property\((.+?)\)", t).group(1)]) == t.startswith("!") for t in terms):
                    return value.text.rsplit("/", 1)[1]

        spotify = {"Spotify_CurrentTrackId": "x"}
        self.assertEqual(icon("Image_OSD_Like"), "thumbs-up-regular.png")
        self.assertEqual(icon("Image_OSD_Like", YTM4K_CurrentTrackLiked="true"), "thumbs-up.png")
        self.assertEqual(icon("Image_OSD_Dislike"), "thumbs-down-regular.png")
        self.assertEqual(icon("Image_OSD_Dislike", YTM4K_CurrentTrackDisliked="true"), "thumbs-down.png")
        self.assertEqual(icon("Image_OSD_Like", YTM4K_CurrentTrackLiked="true", **spotify), "heart-regular.png")
        self.assertEqual(icon("Image_OSD_Like", Spotify_CurrentTrackLiked="true", **spotify), "heart.png")
        self.assertEqual(icon("Image_OSD_Like_Focus", **spotify), "heart-circle-plus.png")
        self.assertEqual(icon("Image_OSD_Like_Focus", Spotify_CurrentTrackLiked="true", **spotify), "heart-circle-xmark.png")

    def test_next_track_and_artist_fanart_support_ytm4k(self):
        osd = ET.parse(SKIN_ROOT / "1080i" / "Includes_OSD.xml").getroot()
        avail = osd.find("./expression[@name='Exp_OSD_MusicNext_Available']").text or ""
        self.assertIn("YTM4K.NextTrackAvailable", avail)
        for name in ("Image_OSD_MusicNext_Art", "Label_OSD_MusicNext_Title", "Label_OSD_MusicNext_Artist"):
            values = osd.findall(f"./variable[@name='{name}']/value")
            self.assertTrue(any("YTM4K.NextTrackAvailable" in (v.get("condition") or "") for v in values), name)

        images = ET.parse(SKIN_ROOT / "1080i" / "Includes_Images.xml").getroot()
        fanart_vals = images.findall("./variable[@name='Image_ArtistFanartVis']/value")
        self.assertTrue(any("YTM4K.ArtistFanartCurrent" in (v.get("condition") or "") for v in fanart_vals))


if __name__ == "__main__":
    unittest.main()
