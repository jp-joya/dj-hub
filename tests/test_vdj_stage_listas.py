"""`vdj_stage` rehace las listas de VirtualDJ aunque no haya canciones procesadas ni database.xml."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from djhub import exporters  # noqa: E402
from djhub.core import organizer as om  # noqa: E402
from djhub.core import pipeline  # noqa: E402


class VdjStageListas(unittest.TestCase):
    def correr(self, target):
        R = pipeline.Run("t")
        R.add("x", "", "Tema")            # queda pendiente: ninguna DONE/REVIEW
        with mock.patch.object(om, "C", {"raw": {}, "root": Path(".")}), \
                mock.patch.object(exporters, "exportar_listas") as ex, \
                mock.patch.object(exporters, "export_rekordbox"), \
                mock.patch("djhub.analyzer.vdj.database_for", return_value=None):
            pipeline.vdj_stage(R, target=target)
        return ex

    def test_virtualdj_sin_canciones_ni_database(self):
        self.assertEqual(self.correr("virtualdj").call_count, 1)

    def test_rekordbox_no_las_llama(self):
        self.assertEqual(self.correr("rekordbox").call_count, 0)


if __name__ == "__main__":
    unittest.main()
