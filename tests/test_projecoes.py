"""Testes de sanidade da camada de projeções (Sprint 4)."""

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

REPO_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_DIR))

from src import projection_assumptions as A  # noqa: E402
from src import projections as P  # noqa: E402


class ProjectionTestBase(unittest.TestCase):
    """Executa run_all uma única vez, gravando os CSVs em diretório temporário."""

    payload = None
    tmp = None

    @classmethod
    def setUpClass(cls):
        if ProjectionTestBase.payload is None:
            ProjectionTestBase.tmp = tempfile.TemporaryDirectory()
            ProjectionTestBase.payload = P.run_all(write=True, out_dir=Path(ProjectionTestBase.tmp.name))
        cls.out_dir = Path(ProjectionTestBase.tmp.name)
        cls.payload = ProjectionTestBase.payload


class TestBloco1Clientes(ProjectionTestBase):
    def test_curva_logistica_monotonica_e_abaixo_do_teto(self):
        params = self.payload["customers"]["summary"]["params_logistica"]
        t = np.linspace(0, 10, 200)
        curve = P.logistic(t, params["K"], params["r"], params["t0"])
        self.assertTrue(np.all(np.diff(curve) > 0), "A curva logística deve ser crescente")
        self.assertTrue(np.all(curve < params["K"]))

    def test_teto_acima_do_ultimo_real_e_ressalva_da_base_total(self):
        s = self.payload["customers"]["summary"]
        self.assertGreaterEqual(s["teto_mi"]["base"], s["ultimo_real"]["clientes_mi"])
        self.assertIn("México", s["nota"])
        self.assertIn("Colômbia", s["nota"])

    def test_cenarios_de_clientes_ordenados(self):
        df = pd.read_csv(self.out_dir / P.OUTPUT_FILES["customers"])
        proj = df[(df["modelo"] == "logistica") & (df["tipo"] == "projecao")]
        wide = proj.pivot(index="periodo", columns="cenario", values="clientes_mi")
        self.assertTrue((wide["pessimista"] <= wide["base"]).all())
        self.assertTrue((wide["base"] <= wide["otimista"]).all())
        self.assertEqual(wide.index.max(), f"{A.HORIZON_END_YEAR}-12-31")
        self.assertTrue({"cenario", "unidade", "moeda"}.issubset(df.columns))

    def test_seed_reprodutivel_no_bootstrap(self):
        a, _ = P.project_customers(seed=A.SEED, n_boot=200)
        b, _ = P.project_customers(seed=A.SEED, n_boot=200)
        pd.testing.assert_frame_equal(a, b)


class TestBloco3Capital(ProjectionTestBase):
    def test_basileia_4t25_reproduz_pilar3(self):
        capital = P.load_capital_quarterly()
        last = capital.iloc[-1]
        self.assertEqual(last["trimestre"], "4T25")
        self.assertAlmostEqual(float(last["basileia_pct"]), 16.57, places=2)

    def test_basileia_positivo_e_cenarios_ordenados(self):
        df = pd.read_csv(self.out_dir / P.OUTPUT_FILES["capital"])
        self.assertTrue((df["basileia_pct"] > 0).all())
        self.assertTrue((df["moeda"] == "BRL").all())
        proj = df[df["tipo"] == "projecao"].pivot(index="periodo", columns="cenario", values="basileia_pct")
        # acelerado (pessimista) <= base <= moderado (otimista)
        self.assertTrue((proj["acelerado"] <= proj["base"]).all())
        self.assertTrue((proj["base"] <= proj["moderado"]).all())
        self.assertEqual(proj.index.max(), f"{A.HORIZON_END_YEAR}-12-31")

    def test_cruzamentos_reportados_para_os_dois_gatilhos(self):
        crossings = self.payload["capital"]["summary"]["cruzamentos"]
        self.assertEqual(set(crossings), set(A.CAPITAL_SCENARIOS))
        for c in crossings.values():
            self.assertEqual(set(c), {"gatilho_12", "minimo_10_5"})


if __name__ == "__main__":
    unittest.main()
