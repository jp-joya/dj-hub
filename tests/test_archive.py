"""El archivo de ya-bajadas de yt-dlp no debe saltar canciones cuyo archivo ya no existe.

    python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from djhub.core import organizer as om  # noqa: E402


class VerifyArchiveTest(unittest.TestCase):
    def test_deja_restaura_u_olvida(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            inbox, trash, cfg = d / "Nuevas", d / "_papelera", d / "_config"
            for p in (inbox, trash / "2026-11-30", cfg):
                p.mkdir(parents=True)
            om.C.update(inbox=inbox, trash=trash, cfgdir=cfg, cfg={**om.DEFAULTS, "dup_tolerance_s": 4})
            om.save_meta({
                "100001": {"artist": "A", "title": "En biblioteca", "duration": 200},
                "100002": {"artist": "B", "title": "En papelera", "duration": 200},
                "100003": {"artist": "C", "title": "Perdida", "duration": 200},
                "100004": {"artist": "D", "title": "En bandeja", "duration": 200},
            })
            (trash / "2026-11-30" / "En papelera [100002].m4a").write_bytes(b"x")
            (inbox / "En bandeja [100004].m4a").write_bytes(b"x")
            arch = cfg / "descargadas.txt"
            arch.write_text("".join(f"soundcloud {i}\n" for i in ("100001", "100002", "100003", "100004", "100005")), "utf-8")
            coll = [{**om.make_entry("A", "En biblioteca", 201), "path": d / "x.mp3"}]
            r = om.verify_archive(arch, ["100001", "100002", "100003", "100004"], coll)
            self.assertEqual(r, {"restored": ["100002"], "forgotten": ["100003"]})
            self.assertTrue((inbox / "En papelera [100002].m4a").exists())
            self.assertEqual(om.archived_ids(arch), {"100001", "100002", "100004", "100005"})


if __name__ == "__main__":
    unittest.main()
