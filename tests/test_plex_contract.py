"""Check static skin references, including generated include stand-ins."""
import json
import re
from pathlib import Path
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]


def test_skin_contract():
    definitions = {kind: set() for kind in ("variable", "expression", "include")}
    references = {kind: set() for kind in definitions}
    for path in (ROOT / "1080i").glob("*.xml"):
        root = ET.parse(path).getroot()
        for node in root.iter():
            if node.tag in definitions and node.get("name"):
                definitions[node.tag].add(node.get("name"))
            if node.tag == "include" and not node.get("name"):
                name = node.get("content") or (node.text or "").strip()
                if name and "$" not in name:
                    references["include"].add(name)
        xml = ET.tostring(root, encoding="unicode")
        for token, kind in (("VAR", "variable"), ("EXP", "expression")):
            references[kind].update(re.findall(r"\$" + token + r"\[([\w.-]+)(?=,|\])", xml))
    views = json.loads((ROOT / "shortcuts/skinviewtypes.json").read_text())
    for view in views["viewtypes"]:
        for suffix in ("", "_Include"):
            definitions["expression"].add(f"{views['prefix']}_{view}{suffix}")
    assert {k: sorted(v - definitions[k]) for k, v in references.items() if v - definitions[k]} == {}
