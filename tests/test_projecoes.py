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


class TestBloco2Financeiro(ProjectionTestBase):
    def test_cenarios_de_receita_e_lucro_ordenados(self):
        df = pd.read_csv(self.out_dir / P.OUTPUT_FILES["financials"])
        proj = df[df["tipo"] != "real"]
        for metric in ("receita_usd_b", "lucro_liquido_usd_b"):
            wide = proj.pivot_table(index=["granularidade", "periodo"], columns="cenario", values=metric)
            self.assertTrue((wide["pessimista"] <= wide["base"] + 1e-9).all(), metric)
            self.assertTrue((wide["base"] <= wide["otimista"] + 1e-9).all(), metric)

    def test_moeda_usd_e_2026_marcado_como_parcial(self):
        df = pd.read_csv(self.out_dir / P.OUTPUT_FILES["financials"])
        self.assertTrue((df["moeda"] == "USD").all())
        annual_2026 = df[(df["granularidade"] == "anual") & (df["ano"] == 2026)]
        self.assertFalse(annual_2026.empty)
        self.assertTrue((annual_2026["tipo"] == "parcial_real_mais_projecao").all())
        self.assertTrue(annual_2026["periodo"].str.contains(r"\*").all())

    def test_2026_inclui_realizado_do_ytd(self):
        from src.data_pipeline import compute_metrics_2026

        ytd = compute_metrics_2026()["ytd_comparison"]["revenue_2026_usd_b"]
        df = pd.read_csv(self.out_dir / P.OUTPUT_FILES["financials"])
        rev_2026 = df[(df["granularidade"] == "anual") & (df["ano"] == 2026)]["receita_usd_b"]
        self.assertTrue((rev_2026 > ytd).all())


class TestBloco4Acao(ProjectionTestBase):
    def test_percentis_ordenados_por_dia(self):
        df = pd.read_csv(self.out_dir / P.OUTPUT_FILES["stock_fan"])
        proj = df[df["tipo"] == "projecao"]
        wide = proj.pivot_table(index=["ticker", "dia"], columns="cenario", values="preco")
        self.assertTrue((wide["p05"] <= wide["p50"]).all())
        self.assertTrue((wide["p50"] <= wide["p95"]).all())
        self.assertEqual(int(proj["dia"].max()), A.N_DAYS)
        self.assertEqual(set(proj["ticker"]), set(A.STOCK_TICKERS))
        self.assertTrue((df["moeda"] == "USD").all())

    def test_volatilidade_positiva_e_aviso(self):
        s = self.payload["stock_fan"]["summary"]
        for v in s["ativos"].values():
            self.assertGreater(v["vol_anualizada_pct"], 0)
        self.assertIn("não previsão", s["aviso"])

    def test_seed_reprodutivel_no_monte_carlo(self):
        a, _ = P.stock_fan(n_sims=500, n_days=20)
        b, _ = P.stock_fan(n_sims=500, n_days=20)
        pd.testing.assert_frame_equal(a, b)

    def test_cobertura_reportada(self):
        cov = self.payload["backtest"]["summary"]["acao_cobertura"]
        self.assertGreater(cov["total"]["janelas"], 0)
        self.assertTrue(0 <= cov["total"]["taxa_acerto_pct"] <= 100)


class TestBacktest(ProjectionTestBase):
    def test_backtest_gerado_com_clientes_receita_e_lucro(self):
        path = self.out_dir / P.OUTPUT_FILES["backtest"]
        self.assertTrue(path.exists())
        bt = pd.read_csv(path)
        required = {"bloco", "metrica", "modelo", "cenario", "previsto", "real", "erro_pct", "unidade", "moeda"}
        self.assertTrue(required.issubset(bt.columns))
        metricas = set(bt["metrica"])
        for m in ("clientes_2025", "receita_2025", "lucro_liquido_2025"):
            self.assertIn(m, metricas)
        b12 = bt[bt["bloco"].isin(["1_clientes", "2_financeiro"])]
        expected = 100 * (b12["previsto"] / b12["real"] - 1)
        self.assertTrue(np.allclose(expected, b12["erro_pct"], atol=0.01))
        self.assertTrue((bt["bloco"] == "4_acao_cobertura").any(), "Cobertura do Monte Carlo ausente")

    def test_resumo_do_backtest_explica_o_lucro(self):
        s = self.payload["backtest"]["summary"]
        self.assertIn("lucro", s)
        self.assertIn("explicacao_lucro", s)


if __name__ == "__main__":
    unittest.main()
