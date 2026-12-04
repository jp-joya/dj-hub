"""Octava del BPM: solo se duplica (o se deja el doble) si el bombo pega también en los medios pulsos."""
import unittest

import librosa
import numpy as np

from djhub.analyzer import structure

SR = structure.SR
FPS = SR / structure.HOP


def bombos(bpm, dur=48.0, saltar_impares=False):
    """Audio sintético: un bombo (seno grave que decae) en cada pulso a `bpm`, más un poco de ruido agudo."""
    y = np.zeros(int(dur * SR), dtype=np.float32)
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    kick = (np.sin(2 * np.pi * 55 * t) * np.exp(-t / 0.03)).astype(np.float32)
    periodo = 60.0 / bpm
    for i, s in enumerate(np.arange(0.5, dur - 0.2, periodo)):
        if saltar_impares and i % 2:
            continue
        a = int(s * SR)
        y[a:a + n] += kick[:y.size - a]
    rng = np.random.default_rng(0)
    return y + 0.002 * rng.standard_normal(y.size).astype(np.float32)


def flujo_graves(y):
    S = np.abs(librosa.stft(y, n_fft=structure.NFFT, hop_length=structure.HOP)) ** 2
    fr = librosa.fft_frequencies(sr=SR, n_fft=structure.NFFT)
    low = structure._band(S, fr, *structure.LOW)
    return np.maximum(0, np.diff(structure._db(low), prepend=structure._db(low)[0]))


class MediosPulsosTest(unittest.TestCase):
    def test_dembow_a_97_no_llena_los_medios_pulsos(self):
        r = structure._medios_pulsos(flujo_graves(bombos(97)), FPS, 60.0 / 97)
        self.assertLess(r, structure.MEDIO_PULSO_MIN)

    def test_bombo_a_200_llena_los_medios_pulsos_de_un_grid_a_100(self):
        r = structure._medios_pulsos(flujo_graves(bombos(200)), FPS, 60.0 / 100)
        self.assertGreater(r, structure.MEDIO_PULSO_MIN_EXT)


class AnalizarOctavaTest(unittest.TestCase):
    def test_bombo_a_97_no_se_duplica_a_194(self):
        r = structure.analyze(bombos(97))
        self.assertAlmostEqual(r["bpm"], 97, delta=1)

    def test_bombo_a_190_se_queda_en_190(self):
        r = structure.analyze(bombos(190))
        self.assertAlmostEqual(r["bpm"], 190, delta=1)

    def test_grid_externo_a_105_con_bombo_en_cada_medio_pulso_se_duplica(self):
        y = bombos(210)
        r = structure.analyze(y, grid=(60.0 / 105, 0.5))
        self.assertAlmostEqual(r["bpm"], 210, delta=1)

    def test_grid_externo_a_97_con_dembow_se_respeta(self):
        r = structure.analyze(bombos(97), grid=(60.0 / 97, 0.5))
        self.assertAlmostEqual(r["bpm"], 97, delta=1)
        self.assertEqual(r["grid"]["fuente"], "externo")


if __name__ == "__main__":
    unittest.main()
