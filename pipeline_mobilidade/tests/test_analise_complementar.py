import importlib.util
import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

_EXP = Path(__file__).resolve().parents[1] / "experimento"
sys.path.insert(0, str(_EXP))
_spec = importlib.util.spec_from_file_location("analise_complementar", _EXP / "analise_complementar.py")
ac = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = ac
_spec.loader.exec_module(ac)
av = ac.av


class TestBootstrap(unittest.TestCase):
    def test_mesmas_reamostragens_que_avaliacao_v2(self):
        d = np.random.default_rng(1).normal(size=(9, 7))
        reps = ac.bootstrap_medias(d, b=300)
        media, lo, hi = av.bootstrap_dois_niveis(d, b=300)
        self.assertAlmostEqual(lo, np.percentile(reps, 2.5), places=12)
        self.assertAlmostEqual(hi, np.percentile(reps, 97.5), places=12)

    def test_razao_constante_quando_erro_proporcional_as_horas(self):
        n = np.arange(1, 13, dtype=float).reshape(3, 4)
        reps = ac.bootstrap_razao(0.5 * n, n, b=50)
        np.testing.assert_allclose(reps, 0.5)

    def test_tost_usa_a_maior_cauda(self):
        reps = np.linspace(-1, 1, 101)
        self.assertAlmostEqual(ac.tost_bootstrap(reps, 0.9), 6 / 101)
        self.assertEqual(ac.tost_bootstrap(reps, 2.0), 0.0)


class TestMetricas(unittest.TestCase):
    def test_wql_da_previsao_zero_vale_um(self):
        y = np.array([0.0, 0.0, 1.5, 3.0, 0.2])
        self.assertAlmostEqual(av.wql(y, np.zeros((len(y), len(av.QUANTIS)))), 1.0)

    def test_cobertura_separa_horas_com_e_sem_lentidao(self):
        q = {c: 0.0 for c in av.QCOLS}
        linhas = [{"modelo": "M", "y": 0.0, "yhat": 0.0, **q},                                   # coberta
                  {"modelo": "M", "y": 0.0, "yhat": 0.1, **{**q, "q0.1": 0.1, "q0.05": 0.1}},     # limite > 0
                  {"modelo": "M", "y": 2.0, "yhat": 1.0, **{**q, "q0.9": 3.0, "q0.95": 3.0}},     # coberta
                  {"modelo": "M", "y": 2.0, "yhat": 1.0, **{**q, "q0.9": 1.0, "q0.95": 1.0}}]     # acima do q90
        c = ac.cobertura_detalhada(pd.DataFrame(linhas)).loc["M"]
        self.assertEqual(c["cob80"], 0.5)
        self.assertEqual(c["cob80_sem_lentidao"], 0.5)
        self.assertEqual(c["cob80_com_lentidao"], 0.5)
        self.assertEqual(c["frac_acima_q90_com_lentidao"], 0.5)
        self.assertEqual(c["frac_limite_inferior_80_acima_de_zero_sem_lentidao"], 0.5)


class TestContribuicao(unittest.TestCase):
    def test_fracoes_somam_100_e_ordenam_pela_reducao(self):
        tab = pd.DataFrame({"MAE_semanal": [1.0, 0.5, 0.2], "MAE_Chronos2": [0.4, 0.4, 0.3],
                            "extensao_max_km": [9.0, 3.0, 1.0]}, index=["a", "b", "c"])
        t, r = ac.contribuicao_corredores(tab)
        self.assertAlmostEqual(t.contribuicao_pct.sum(), 100.0)
        self.assertEqual(list(t.index), ["a", "b", "c"])
        self.assertEqual(r["series_com_reducao_negativa"], 1)
        self.assertAlmostEqual(r["reducao_total_km"], 0.6)


class TestHorizonte(unittest.TestCase):
    def test_origens_ao_meio_dia_nas_mesmas_datas(self):
        spec = importlib.util.spec_from_file_location("horizonte_origem12h", _EXP / "horizonte_origem12h.py")
        hz = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(hz)
        o12, o0 = hz.origens_12h(), av.origens_teste()
        self.assertEqual(len(o12), len(o0))
        self.assertTrue(all(a - b == pd.Timedelta(hours=12) for a, b in zip(o12, o0)))
        self.assertLessEqual(o12[-1] + pd.Timedelta(hours=av.H - 1), av.FIM_TESTE)


if __name__ == "__main__":
    unittest.main()
