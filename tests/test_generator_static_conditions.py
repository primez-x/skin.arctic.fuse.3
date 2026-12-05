import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


SKIN_ROOT = Path(__file__).resolve().parents[1]
GENERATOR_DATA = SKIN_ROOT / "shortcuts" / "generator" / "data"

# script.skinvariables evaluates the comparison operators (==, !=, >>, <<, !>, !<,
# ||) in Python. Any other condition text goes to xbmc.getCondVisibility, which
# waits for the GUI render lock. A build evaluates each data file once per widget,
# so one constant condition costs thousands of locked calls: about 67 s per
# rebuild on an AM6B. Write an always-true fallback as True==True.
CONSTANTS = {"true", "false", "1", "0"}


class GeneratorStaticConditionTests(unittest.TestCase):
    def test_no_condition_sends_a_constant_to_kodi(self):
        offenders = []
        for path in sorted(GENERATOR_DATA.rglob("*.xml")):
            root = ET.parse(path).getroot()
            for element in root.iter("condition"):
                text = (element.text or "").strip()
                if text.lower() in CONSTANTS:
                    offenders.append(f"{path.relative_to(SKIN_ROOT)}: <condition>{text}</condition>")
            for rule in root.iter("rule"):
                if rule.find("condition") is None:
                    offenders.append(f"{path.relative_to(SKIN_ROOT)}: <rule> without <condition> (defaults to Kodi 'true')")
        self.assertEqual([], offenders)


if __name__ == "__main__":
    unittest.main()
