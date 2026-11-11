"""Camada de projeções por cenários (Sprint 4).

Blocos (cada um funciona sozinho):
    1. Teto de clientes — curva logística vs. Gompertz e linear, faixa por bootstrap.
    2. Receita e lucro por cenários (2026*–2028), em US$.
    3. Fôlego de capital — simulação mecânica do Índice de Basileia (PR / RWA), em R$.
    4. Faixa de risco da ação — Monte Carlo por bootstrap de log-retornos (NU, ITUB, BBD).
    + Backtest: reajuste até 2024 e comparação com o 2025 real; cobertura do Monte Carlo.

Todas as premissas estão em ``src/projection_assumptions.py``. Execução:
    python -m src.projections
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd
from scipy.optimize import OptimizeWarning, curve_fit

from src import projection_assumptions as A
from src.data_pipeline import load_financial_history, load_financial_quarterly


ROOT = Path(__file__).resolve().parents[1]
PROCESSED = ROOT / "data" / "processed"

OUTPUT_FILES = {
    "customers": "projections_customers.csv",
    "financials": "projections_financials.csv",
    "capital": "projections_capital.csv",
    "stock_fan": "projections_stock_fan.csv",
    "backtest": "projection_backtest.csv",
}

CUSTOMERS_UNIT = "mi de clientes"


# ---------------------------------------------------------------------------
# Utilitários
# ---------------------------------------------------------------------------
def quarter_label(date: Any) -> str:
    ts = pd.Timestamp(date)
    return f"{(ts.month - 1) // 3 + 1}T{str(ts.year)[-2:]}"


def years_since_t0(dates: Any) -> np.ndarray:
    delta = pd.to_datetime(pd.Series(dates)).reset_index(drop=True) - pd.Timestamp(A.CUSTOMERS_T0)
    return (delta.dt.days / 365.25).to_numpy(dtype=float)


def quarter_ends(start: Any, end: Any) -> list[pd.Timestamp]:
    return list(pd.date_range(pd.Timestamp(start), pd.Timestamp(end), freq="QE"))


def pct_error(predicted: float, actual: float) -> float:
    return round(100.0 * (predicted / actual - 1.0), 2)


def _round(value: Any, digits: int = 4) -> Any:
    if value is None or (isinstance(value, float) and np.isnan(value)):
        return None
    return round(float(value), digits)


# ---------------------------------------------------------------------------
# Bloco 1 — Teto de clientes
# ---------------------------------------------------------------------------
def logistic(t: np.ndarray, K: float, r: float, t0: float) -> np.ndarray:
    """Curva logística: K / (1 + e^{-r (t - t0)}); K = teto, t0 = ponto de inflexão."""
    return K / (1.0 + np.exp(-r * (t - t0)))


def gompertz(t: np.ndarray, K: float, b: float, c: float) -> np.ndarray:
    """Curva de Gompertz: K · e^{-b e^{-c t}} (crescimento assimétrico, desacelera mais devagar)."""
    return K * np.exp(-b * np.exp(-c * t))


def customer_series(
    annual: pd.DataFrame | None = None,
    quarterly: pd.DataFrame | None = None,
    cutoff_year: int | None = None,
) -> pd.DataFrame:
    """Série de clientes (estoque, mi): anual 2021–2025 (fim de ano) + trimestral disponível.

    O 4T25 coincide com o estoque anual de 2025 e é deduplicado (mantém-se o anual 20-F).
    """
    annual = load_financial_history() if annual is None else annual
    quarterly = load_financial_quarterly() if quarterly is None else quarterly
    a = pd.DataFrame(
        {
            "periodo": pd.to_datetime(annual["year"].astype(int).astype(str) + "-12-31"),
            "clientes_mi": annual["customers_m"].astype(float),
            "fonte": "anual (20-F)",
        }
    )
    q = pd.DataFrame(
        {
            "periodo": pd.to_datetime(quarterly["periodo_fim"]),
            "clientes_mi": quarterly["clientes"].astype(float),
            "fonte": "trimestral (6-K/20-F)",
        }
    )
    series = (
        pd.concat([a, q], ignore_index=True)
        .dropna(subset=["clientes_mi"])
        .drop_duplicates(subset="periodo", keep="first")
        .sort_values("periodo")
        .reset_index(drop=True)
    )
    if cutoff_year is not None:
        series = series[series["periodo"].dt.year <= cutoff_year].reset_index(drop=True)
    series["t"] = years_since_t0(series["periodo"])
    return series


def _k_bounds(y: np.ndarray) -> tuple[float, float]:
    last = float(np.max(y))
    return last * A.CUSTOMERS_K_LOWER_MULT, last * A.CUSTOMERS_K_UPPER_MULT


def fit_logistic(t: np.ndarray, y: np.ndarray, k_bounds: tuple[float, float] | None = None) -> np.ndarray:
    k_lo, k_hi = k_bounds or _k_bounds(y)
    p0 = [min(max(1.3 * y.max(), k_lo * 1.01), k_hi * 0.99), 0.5, float(np.mean(t))]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", OptimizeWarning)
        params, _ = curve_fit(
            logistic, t, y, p0=p0,
            bounds=([k_lo, 0.01, -10.0], [k_hi, 5.0, 30.0]), maxfev=20000,
        )
    return params


def fit_gompertz(t: np.ndarray, y: np.ndarray, k_bounds: tuple[float, float] | None = None) -> np.ndarray:
    k_lo, k_hi = k_bounds or _k_bounds(y)
    p0 = [min(max(1.5 * y.max(), k_lo * 1.01), k_hi * 0.99), 1.0, 0.3]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", OptimizeWarning)
        params, _ = curve_fit(
            gompertz, t, y, p0=p0,
            bounds=([k_lo, 0.01, 0.001], [k_hi, 20.0, 5.0]), maxfev=20000,
        )
    return params


def fit_customer_models(series: pd.DataFrame) -> dict[str, dict[str, Any]]:
    """Ajusta logística, Gompertz e linear e devolve parâmetros, RMSE e função de previsão."""
    t = series["t"].to_numpy(dtype=float)
    y = series["clientes_mi"].to_numpy(dtype=float)
    models: dict[str, dict[str, Any]] = {}

    p_log = fit_logistic(t, y)
    models["logistica"] = {
        "params": {"K": p_log[0], "r": p_log[1], "t0": p_log[2]},
        "predict": lambda tt, p=p_log: logistic(np.asarray(tt, dtype=float), *p),
    }
    p_gom = fit_gompertz(t, y)
    models["gompertz"] = {
        "params": {"K": p_gom[0], "b": p_gom[1], "c": p_gom[2]},
        "predict": lambda tt, p=p_gom: gompertz(np.asarray(tt, dtype=float), *p),
    }
    p_lin = np.polyfit(t, y, 1)
    models["linear"] = {
        "params": {"inclinacao_mi_por_ano": p_lin[0], "intercepto": p_lin[1]},
        "predict": lambda tt, p=p_lin: np.polyval(p, np.asarray(tt, dtype=float)),
    }
    for m in models.values():
        resid = y - m["predict"](t)
        m["rmse"] = float(np.sqrt(np.mean(resid**2)))
    return models


def bootstrap_logistic(
    series: pd.DataFrame,
    t_grid: np.ndarray,
    n_boot: int = A.N_BOOT_CUSTOMERS,
    seed: int = A.SEED,
) -> dict[str, np.ndarray]:
    """Bootstrap dos resíduos: reamostra resíduos, reajusta a logística e guarda previsões e tetos."""
    t = series["t"].to_numpy(dtype=float)
    y = series["clientes_mi"].to_numpy(dtype=float)
    k_bounds = _k_bounds(y)
    base = fit_logistic(t, y, k_bounds)
    fitted = logistic(t, *base)
    resid = y - fitted
    rng = np.random.default_rng(seed)
    preds, ks = [], []
    for _ in range(n_boot):
        y_b = fitted + rng.choice(resid, size=len(resid), replace=True)
        try:
            p = fit_logistic(t, y_b, k_bounds)
        except (RuntimeError, ValueError):
            continue
        preds.append(logistic(t_grid, *p))
        ks.append(p[0])
    return {"preds": np.asarray(preds), "K": np.asarray(ks), "base": base}


def project_customers(
    annual: pd.DataFrame | None = None,
    quarterly: pd.DataFrame | None = None,
    seed: int = A.SEED,
    n_boot: int = A.N_BOOT_CUSTOMERS,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Bloco 1: projeta clientes até o 4T28 com faixa p5–p95 (bootstrap) e compara modelos."""
    series = customer_series(annual, quarterly)
    models = fit_customer_models(series)
    last_obs = series["periodo"].max()
    grid_dates = quarter_ends(series["periodo"].min(), f"{A.HORIZON_END_YEAR}-12-31")
    t_grid = years_since_t0(grid_dates)

    boot = bootstrap_logistic(series, t_grid, n_boot=n_boot, seed=seed)
    central = models["logistica"]["predict"](t_grid)
    p_lo = np.percentile(boot["preds"], A.BAND_PERCENTILES[0], axis=0)
    p_hi = np.percentile(boot["preds"], A.BAND_PERCENTILES[2], axis=0)
    # Garante a ordem pessimista ≤ base ≤ otimista quando o ajuste central fica fora dos
    # percentis do bootstrap (pode ocorrer por viés de amostras pequenas).
    p_lo, p_hi = np.minimum(p_lo, central), np.maximum(p_hi, central)
    gomp = models["gompertz"]["predict"](t_grid)
    lin = models["linear"]["predict"](t_grid)

    rows: list[dict[str, Any]] = []
    base_cols = {"unidade": CUSTOMERS_UNIT, "moeda": "n/a", "escopo": "Brasil + México + Colômbia"}
    for _, r in series.iterrows():
        rows.append({
            "periodo": r["periodo"].strftime("%Y-%m-%d"), "trimestre": quarter_label(r["periodo"]),
            "tipo": "real", "modelo": "observado", "cenario": "observado",
            "clientes_mi": round(float(r["clientes_mi"]), 2), **base_cols,
        })
    for i, d in enumerate(grid_dates):
        tipo = "ajuste" if d <= last_obs else "projecao"
        common = {"periodo": d.strftime("%Y-%m-%d"), "trimestre": quarter_label(d), "tipo": tipo}
        for modelo, cenario, val in (
            ("logistica", "pessimista", p_lo[i]),
            ("logistica", "base", central[i]),
            ("logistica", "otimista", p_hi[i]),
            ("gompertz", "base", gomp[i]),
            ("linear", "base", lin[i]),
        ):
            rows.append({**common, "modelo": modelo, "cenario": cenario,
                         "clientes_mi": round(float(val), 2), **base_cols})
    df = pd.DataFrame(rows)

    k_central = float(models["logistica"]["params"]["K"])
    k_lo = float(min(np.percentile(boot["K"], A.BAND_PERCENTILES[0]), k_central))
    k_hi = float(max(np.percentile(boot["K"], A.BAND_PERCENTILES[2]), k_central))
    t0 = float(models["logistica"]["params"]["t0"])
    inflection = pd.Timestamp(A.CUSTOMERS_T0) + pd.to_timedelta(round(t0 * 365.25), unit="D")
    end_idx = len(grid_dates) - 1
    last_real = float(series.loc[series["periodo"] == last_obs, "clientes_mi"].iloc[0])

    comparison = [
        {"modelo": name, "rmse_mi": round(m["rmse"], 3),
         "teto_mi": _round(m["params"].get("K"), 1),
         "clientes_2028_mi": round(float(m["predict"](t_grid[end_idx:])[0]), 1)}
        for name, m in models.items()
    ]
    best = min(comparison, key=lambda c: c["rmse_mi"])["modelo"]
    summary = {
        "titulo": "Teto de clientes (curva logística)",
        "ultimo_real": {"trimestre": quarter_label(last_obs), "clientes_mi": last_real},
        "teto_mi": {"pessimista": round(k_lo, 1), "base": round(k_central, 1), "otimista": round(k_hi, 1)},
        "clientes_2028_mi": {
            "pessimista": round(float(p_lo[end_idx]), 1),
            "base": round(float(central[end_idx]), 1),
            "otimista": round(float(p_hi[end_idx]), 1),
            "gompertz": round(float(gomp[end_idx]), 1),
        },
        "pct_do_teto_no_ultimo_real": round(100.0 * last_real / k_central, 1),
        "ponto_inflexao": quarter_label(inflection),
        "params_logistica": {k: round(float(v), 4) for k, v in models["logistica"]["params"].items()},
        "comparacao_modelos": comparison,
        "melhor_modelo_in_sample": best,
        "n_pontos": int(len(series)),
        "n_bootstrap_validos": int(len(boot["K"])),
        "nota": A.CUSTOMERS_SCOPE_NOTE,
    }
    return df, summary


def customers_backtest_rows(
    annual: pd.DataFrame | None = None,
    quarterly: pd.DataFrame | None = None,
    seed: int = A.SEED,
    n_boot: int = A.N_BOOT_CUSTOMERS,
) -> tuple[list[dict[str, Any]], dict[str, float]]:
    """Reajusta os modelos só com dados até o corte (2024) e projeta o estoque do ano seguinte."""
    annual = load_financial_history() if annual is None else annual
    cutoff = A.BACKTEST_CUTOFF_YEAR
    target_year = cutoff + 1
    # A série trimestral começa em 1T25, então o corte deixa apenas os estoques anuais 2021–2024.
    train = customer_series(annual, quarterly, cutoff_year=cutoff)
    actual = float(annual.loc[annual["year"] == target_year, "customers_m"].iloc[0])
    t_target = years_since_t0([f"{target_year}-12-31"])
    models = fit_customer_models(train)
    boot = bootstrap_logistic(train, t_target, n_boot=n_boot, seed=seed)
    central = float(models["logistica"]["predict"](t_target)[0])
    lo = min(float(np.percentile(boot["preds"][:, 0], A.BAND_PERCENTILES[0])), central)
    hi = max(float(np.percentile(boot["preds"][:, 0], A.BAND_PERCENTILES[2])), central)

    note = f"Modelos reajustados só com estoques anuais 2021–{cutoff} ({len(train)} pontos)."
    rows = []
    for modelo, cenario, pred in (
        ("logistica", "pessimista", lo),
        ("logistica", "base", central),
        ("logistica", "otimista", hi),
        ("gompertz", "base", float(models["gompertz"]["predict"](t_target)[0])),
        ("linear", "base", float(models["linear"]["predict"](t_target)[0])),
    ):
        rows.append({
            "bloco": "1_clientes", "metrica": f"clientes_{target_year}", "modelo": modelo,
            "cenario": cenario, "previsto": round(pred, 2), "real": actual,
            "erro_pct": pct_error(pred, actual), "unidade": CUSTOMERS_UNIT, "moeda": "n/a", "nota": note,
        })
    return rows, {"lo": lo, "base": central, "hi": hi}


# ---------------------------------------------------------------------------
# Bloco 3 — Fôlego de capital (Basileia = PR / RWA, em R$)
# ---------------------------------------------------------------------------
PR_DESCRIPTIONS = {"patrimonio de referencia", "patrimonio de referencia (pr)"}
RWA_DESCRIPTIONS = {"rwa total", "total de ativos ponderados pelo risco (rwa)"}
CAPITAL_UNIT = "R$ bilhões (PR e RWA); % (Basileia)"


def load_capital_quarterly(path: Path | None = None) -> pd.DataFrame:
    """Série trimestral de PR e RWA (R$ bi) a partir de ``capital_risk_history_long.csv``.

    Cada planilha do Pilar 3 traz a matriz KM1 com o trimestre de referência e os quatro
    anteriores (e algumas datas da coluna ``periodo`` vêm deslocadas, ex.: 2022-06-22).
    Para cada arquivo, usamos apenas a primeira linha cujo ``periodo`` cai no próprio
    trimestre do arquivo (inferido pelo nome ``...-qN-AAAA.xlsx``).
    """
    from src.data_pipeline import _normalize
    from src.ingest_pillar3 import infer_period_from_filename

    raw = pd.read_csv(path or PROCESSED / "capital_risk_history_long.csv")
    raw["desc"] = raw["descricao"].map(_normalize)
    raw["metric"] = np.where(raw["desc"].isin(PR_DESCRIPTIONS), "pr_brl_b",
                             np.where(raw["desc"].isin(RWA_DESCRIPTIONS), "rwa_brl_b", ""))
    raw = raw[raw["metric"] != ""].copy()
    raw["periodo_arquivo"] = pd.to_datetime(
        raw["arquivo"].map(lambda f: infer_period_from_filename(Path(str(f))))
    )
    raw["periodo_linha"] = pd.to_datetime(raw["periodo"], errors="coerce")
    same_quarter = raw["periodo_linha"].dt.to_period("Q") == raw["periodo_arquivo"].dt.to_period("Q")
    raw = raw[same_quarter]
    raw["valor"] = pd.to_numeric(raw["valor"], errors="coerce") / 1e9
    wide = (
        raw.groupby(["periodo_arquivo", "metric"], sort=True)["valor"].first()
        .unstack("metric").dropna().reset_index().rename(columns={"periodo_arquivo": "periodo"})
    )
    wide["trimestre"] = wide["periodo"].map(quarter_label)
    wide["basileia_pct"] = 100.0 * wide["pr_brl_b"] / wide["rwa_brl_b"]
    return wide[["periodo", "trimestre", "pr_brl_b", "rwa_brl_b", "basileia_pct"]].sort_values("periodo").reset_index(drop=True)


def capital_growth_assumptions(capital: pd.DataFrame) -> dict[str, Any]:
    """Taxas anuais de crescimento de PR e RWA no perímetro consistente (4T23–4T25)."""
    c = capital.set_index("periodo")
    start, end = pd.Timestamp(A.CAPITAL_BASE_START), pd.Timestamp(A.CAPITAL_BASE_END)
    mid = end - pd.DateOffset(years=1) + pd.offsets.QuarterEnd(0)
    years = (end - start).days / 365.25
    rwa_first = c.loc[mid, "rwa_brl_b"] / c.loc[start, "rwa_brl_b"] - 1.0
    rwa_last = c.loc[end, "rwa_brl_b"] / c.loc[mid, "rwa_brl_b"] - 1.0
    rwa_cagr = (c.loc[end, "rwa_brl_b"] / c.loc[start, "rwa_brl_b"]) ** (1.0 / years) - 1.0
    pr_first = c.loc[mid, "pr_brl_b"] / c.loc[start, "pr_brl_b"] - 1.0
    pr_last = c.loc[end, "pr_brl_b"] / c.loc[mid, "pr_brl_b"] - 1.0
    return {
        "periodo_base": f"{quarter_label(start)}–{quarter_label(end)}",
        "pr_crescimento_anual": {"usado_em_todos_os_cenarios": pr_last,
                                 f"{mid.year}_referencia": pr_first, f"{end.year}": pr_last},
        "rwa_crescimento_anual": {"moderado": rwa_first, "base": rwa_cagr, "acelerado": rwa_last},
        "rotulos_rwa": {
            "moderado": f"crescimento do RWA em {mid.year}",
            "base": f"CAGR de 2 anos ({quarter_label(start)}–{quarter_label(end)})",
            "acelerado": f"crescimento do RWA em {end.year}",
        },
    }


def _first_cross(dates: list[pd.Timestamp], values: np.ndarray, threshold: float) -> str | None:
    below = np.nonzero(values < threshold)[0]
    return quarter_label(dates[below[0]]) if len(below) else None


def project_capital(capital: pd.DataFrame | None = None) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Bloco 3: projeção mecânica trimestral de PR e RWA (R$) e do Índice de Basileia até 4T28."""
    capital = load_capital_quarterly() if capital is None else capital
    g = capital_growth_assumptions(capital)
    last = capital.iloc[-1]
    start = pd.Timestamp(last["periodo"])
    ext_dates = quarter_ends(start + pd.offsets.QuarterEnd(1), f"{A.CAPITAL_EXTRAPOLATION_END_YEAR}-12-31")
    horizon_end = pd.Timestamp(f"{A.HORIZON_END_YEAR}-12-31")
    k = np.arange(1, len(ext_dates) + 1)
    pr_q = (1.0 + g["pr_crescimento_anual"]["usado_em_todos_os_cenarios"]) ** 0.25

    rows: list[dict[str, Any]] = []
    for _, r in capital.iterrows():
        rows.append({
            "periodo": r["periodo"].strftime("%Y-%m-%d"), "trimestre": r["trimestre"], "tipo": "real",
            "cenario": "observado", "pr_brl_b": round(r["pr_brl_b"], 4), "rwa_brl_b": round(r["rwa_brl_b"], 4),
            "basileia_pct": round(r["basileia_pct"], 2), "unidade": CAPITAL_UNIT, "moeda": "BRL",
        })

    crossings: dict[str, Any] = {}
    end_values: dict[str, float] = {}
    in_horizon = np.array([d <= horizon_end for d in ext_dates])
    for scen in A.CAPITAL_SCENARIOS:
        rwa_q = (1.0 + g["rwa_crescimento_anual"][scen]) ** 0.25
        pr = float(last["pr_brl_b"]) * pr_q**k
        rwa = float(last["rwa_brl_b"]) * rwa_q**k
        basel = 100.0 * pr / rwa
        h_dates = [d for d, ok in zip(ext_dates, in_horizon) if ok]
        h_basel = basel[in_horizon]
        for d, p_, w_, b_ in zip(h_dates, pr[in_horizon], rwa[in_horizon], h_basel):
            rows.append({
                "periodo": d.strftime("%Y-%m-%d"), "trimestre": quarter_label(d), "tipo": "projecao",
                "cenario": scen, "pr_brl_b": round(p_, 4), "rwa_brl_b": round(w_, 4),
                "basileia_pct": round(b_, 2), "unidade": CAPITAL_UNIT, "moeda": "BRL",
            })
        end_values[scen] = round(float(h_basel[-1]), 2)
        crossings[scen] = {}
        for key, thr in (("gatilho_12", A.BASEL_INTERNAL_TRIGGER_PCT), ("minimo_10_5", A.BASEL_REGULATORY_FLOOR_PCT)):
            in_h = _first_cross(h_dates, h_basel, thr)
            extrap = _first_cross(ext_dates, basel, thr)
            crossings[scen][key] = {
                "ate_2028": in_h or f"não cruza até {quarter_label(horizon_end)}",
                "extrapolacao": extrap or f"não cruza até {A.CAPITAL_EXTRAPOLATION_END_YEAR}",
            }

    df = pd.DataFrame(rows)
    summary = {
        "titulo": "Fôlego de capital (simulação do Índice de Basileia)",
        "ultimo_real": {"trimestre": str(last["trimestre"]), "basileia_pct": round(float(last["basileia_pct"]), 2),
                        "pr_brl_b": round(float(last["pr_brl_b"]), 2), "rwa_brl_b": round(float(last["rwa_brl_b"]), 2)},
        "premissas": {
            "periodo_base": g["periodo_base"],
            "pr_crescimento_anual_pct": {k_: round(100 * v, 1) for k_, v in g["pr_crescimento_anual"].items()},
            "rwa_crescimento_anual_pct": {k_: round(100 * v, 1) for k_, v in g["rwa_crescimento_anual"].items()},
            "rotulos_rwa": g["rotulos_rwa"],
        },
        "basileia_4t28_pct": end_values,
        "cruzamentos": crossings,
        "gatilhos_pct": {"interno_ilustrativo": A.BASEL_INTERNAL_TRIGGER_PCT,
                         "minimo_mais_colchao": A.BASEL_REGULATORY_FLOOR_PCT},
        "quebra_perimetro": "Entre 2T23 e 3T23 o RWA salta de R$ 35 bi para R$ 97 bi (mudança do conglomerado prudencial); taxas calculadas só a partir do 4T23.",
        "nota": A.CAPITAL_NOTE,
        "moeda": "BRL",
    }
    return df, summary


# ---------------------------------------------------------------------------
# Bloco 2 — Receita e lucro por cenários (US$)
# ---------------------------------------------------------------------------
FIN_UNIT = "receita/lucro=US$ bi; clientes=mi; ARPAC=US$/mês; margem=%"


def _min_med_max(values: list[float]) -> dict[str, float]:
    arr = np.asarray(values, dtype=float)
    return {"pessimista": float(arr.min()), "base": float(np.median(arr)), "otimista": float(arr.max())}


def arpac_growth_by_year(annual: pd.DataFrame) -> dict[int, float]:
    s = annual.set_index("year")["arpac_usd"].astype(float)
    return {int(y): float(s.loc[y] / s.loc[y - 1] - 1.0) for y in s.index[1:]}


def net_margin_by_year(annual: pd.DataFrame) -> dict[int, float]:
    a = annual.set_index("year")
    return {int(y): float(a.loc[y, "net_income_usd_b"] / a.loc[y, "revenue_usd_b"]) for y in a.index}


def financial_assumptions(annual: pd.DataFrame, quarterly: pd.DataFrame) -> dict[str, Any]:
    """Deriva das séries históricas a taxa de atividade, o crescimento do ARPAC, as margens e o ARPAC de partida."""
    activity = float(annual.loc[annual["year"] == A.ACTIVITY_RATE_SOURCE_YEAR, "activity_rate_pct"].iloc[0]) / 100.0
    g_hist = arpac_growth_by_year(annual)
    g_window = {y: g_hist[y] for y in A.ARPAC_GROWTH_YEARS}
    m_hist = net_margin_by_year(annual)
    m_window = {str(y): m_hist[y] for y in A.MARGIN_YEARS}

    q = quarterly.sort_values("periodo_fim").reset_index(drop=True)
    ltm = q.tail(4)
    ltm_label = f"LTM {ltm.iloc[-1]['trimestre']}"
    if A.MARGIN_INCLUDE_LTM:
        m_window[ltm_label] = float(ltm["lucro_liquido_ifrs"].sum() / ltm["receita"].sum())

    # ARPAC efetivo do LTM: receita LTM / (ativos médios no LTM × 12). Ativos médios de cada
    # trimestre = atividade × (estoque inicial + estoque final) / 2.
    stocks = q["clientes"].astype(float).to_numpy()
    idx = ltm.index.to_numpy()
    avg_customers = np.mean([(stocks[i - 1] + stocks[i]) / 2.0 for i in idx])
    ltm_revenue = float(ltm["receita"].sum())
    arpac_eff = ltm_revenue * 1000.0 / (activity * avg_customers * 12.0)  # US$ bi / mi → US$
    ltm_start = pd.Timestamp(ltm.iloc[0]["periodo_fim"]) - pd.offsets.QuarterEnd(1)
    ltm_end = pd.Timestamp(ltm.iloc[-1]["periodo_fim"])
    arpac_center = ltm_start + (ltm_end - ltm_start) / 2

    return {
        "taxa_atividade": activity,
        "arpac_crescimento_janela": g_window,
        "arpac_crescimento": _min_med_max(list(g_window.values())),
        "margem_janela": m_window,
        "margem": _min_med_max(list(m_window.values())),
        "ltm_label": ltm_label,
        "ltm_receita_usd_b": ltm_revenue,
        "ltm_lucro_usd_b": float(ltm["lucro_liquido_ifrs"].sum()),
        "ltm_clientes_ativos_medios_mi": activity * avg_customers,
        "arpac_efetivo_ltm_usd": arpac_eff,
        "arpac_centro": arpac_center,
    }


def project_financials(
    customers_df: pd.DataFrame,
    annual: pd.DataFrame | None = None,
    quarterly: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Bloco 2: receita = ativos médios × ARPAC × meses; lucro = receita × margem (US$)."""
    annual = load_financial_history() if annual is None else annual
    quarterly = load_financial_quarterly() if quarterly is None else quarterly
    fa = financial_assumptions(annual, quarterly)
    q = quarterly.sort_values("periodo_fim").reset_index(drop=True)
    last_q = q.iloc[-1]
    last_date = pd.Timestamp(last_q["periodo_fim"])
    last_year = int(last_q["ano"])
    proj_dates = quarter_ends(last_date + pd.offsets.QuarterEnd(1), f"{A.HORIZON_END_YEAR}-12-31")
    cust = customers_df[(customers_df["modelo"] == "logistica")].copy()
    cust["periodo"] = pd.to_datetime(cust["periodo"])

    rows: list[dict[str, Any]] = []
    base_cols = {"unidade": FIN_UNIT, "moeda": "USD"}
    for _, r in annual.iterrows():
        rows.append({
            "granularidade": "anual", "ano": int(r["year"]), "periodo": str(int(r["year"])),
            "tipo": "real", "cenario": "observado", "clientes_fim_mi": float(r["customers_m"]),
            "clientes_ativos_medios_mi": None, "arpac_mensal_usd": float(r["arpac_usd"]),
            "receita_usd_b": round(float(r["revenue_usd_b"]), 4),
            "margem_liquida_pct": round(100.0 * float(r["net_income_usd_b"]) / float(r["revenue_usd_b"]), 2),
            "lucro_liquido_usd_b": round(float(r["net_income_usd_b"]), 4), **base_cols,
        })

    q_actual_partial = q[q["ano"] == last_year]
    summary_years: dict[str, dict[str, Any]] = {}
    for scen in A.SCENARIOS:
        path = cust[cust["cenario"] == scen].set_index("periodo")["clientes_mi"]
        g = fa["arpac_crescimento"][scen]
        m = fa["margem"][scen]
        prev_stock = float(last_q["clientes"])
        q_rows = []
        for d in proj_dates:
            stock = float(path.loc[d])
            active = fa["taxa_atividade"] * (prev_stock + stock) / 2.0
            prev_qe = d - pd.offsets.QuarterEnd(1)
            mid = prev_qe + (d - prev_qe) / 2
            elapsed = (mid - fa["arpac_centro"]).days / 365.25
            arpac = fa["arpac_efetivo_ltm_usd"] * (1.0 + g) ** elapsed
            revenue = active * arpac * 3.0 / 1000.0  # mi × US$ → US$ bi
            q_rows.append({"periodo": d, "ano": d.year, "clientes_fim_mi": stock, "ativos": active,
                           "arpac": arpac, "receita": revenue, "lucro": revenue * m})
            rows.append({
                "granularidade": "trimestral", "ano": d.year, "periodo": quarter_label(d), "tipo": "projecao",
                "cenario": scen, "clientes_fim_mi": round(stock, 2), "clientes_ativos_medios_mi": round(active, 2),
                "arpac_mensal_usd": round(arpac, 2), "receita_usd_b": round(revenue, 4),
                "margem_liquida_pct": round(100 * m, 2), "lucro_liquido_usd_b": round(revenue * m, 4), **base_cols,
            })
            prev_stock = stock
        qdf = pd.DataFrame(q_rows)
        for year, grp in qdf.groupby("ano"):
            is_partial = year == last_year
            receita = grp["receita"].sum() + (q_actual_partial["receita"].sum() if is_partial else 0.0)
            lucro = grp["lucro"].sum() + (q_actual_partial["lucro_liquido_ifrs"].sum() if is_partial else 0.0)
            label = (f"{year}* (real {q_actual_partial.iloc[0]['trimestre']}–{last_q['trimestre']} + projeção)"
                     if is_partial else f"{year}P")
            rows.append({
                "granularidade": "anual", "ano": int(year), "periodo": label,
                "tipo": "parcial_real_mais_projecao" if is_partial else "projecao", "cenario": scen,
                "clientes_fim_mi": round(float(grp["clientes_fim_mi"].iloc[-1]), 2),
                "clientes_ativos_medios_mi": round(float(grp["ativos"].mean()), 2),
                "arpac_mensal_usd": round(float(grp["arpac"].mean()), 2),
                "receita_usd_b": round(float(receita), 4),
                "margem_liquida_pct": round(100.0 * float(lucro / receita), 2),
                "lucro_liquido_usd_b": round(float(lucro), 4), **base_cols,
            })
            summary_years.setdefault(str(int(year)), {})[scen] = {
                "receita_usd_b": round(float(receita), 2), "lucro_liquido_usd_b": round(float(lucro), 2),
            }

    df = pd.DataFrame(rows)
    summary = {
        "titulo": "Receita e lucro por cenários (US$)",
        "ponto_de_partida": {
            "janela": fa["ltm_label"], "receita_usd_b": round(fa["ltm_receita_usd_b"], 2),
            "lucro_usd_b": round(fa["ltm_lucro_usd_b"], 2),
            "arpac_efetivo_usd": round(fa["arpac_efetivo_ltm_usd"], 2),
            "clientes_ativos_medios_mi": round(fa["ltm_clientes_ativos_medios_mi"], 1),
        },
        "premissas": {
            "taxa_atividade_pct": round(100 * fa["taxa_atividade"], 1),
            "arpac_crescimento_pct": {k: round(100 * v, 1) for k, v in fa["arpac_crescimento"].items()},
            "arpac_crescimento_janela_pct": {str(k): round(100 * v, 1) for k, v in fa["arpac_crescimento_janela"].items()},
            "margem_pct": {k: round(100 * v, 1) for k, v in fa["margem"].items()},
            "margem_janela_pct": {k: round(100 * v, 1) for k, v in fa["margem_janela"].items()},
        },
        "por_ano": summary_years,
        "ano_parcial": last_year,
        "nota": (f"{last_year}* combina o realizado até {last_q['trimestre']} com a projeção dos trimestres "
                 "restantes; resultados da Nu Holdings em US$ (sem conversão cambial)."),
        "moeda": "USD",
    }
    return df, summary


def financial_backtest_rows(
    customers_2025: dict[str, float],
    annual: pd.DataFrame | None = None,
) -> list[dict[str, Any]]:
    """Backtest do Bloco 2: com dados até 2024, projeta ARPAC, receita e lucro de 2025."""
    annual = load_financial_history() if annual is None else annual
    cutoff = A.BACKTEST_CUTOFF_YEAR
    target = cutoff + 1
    a = annual.set_index("year")
    activity = float(a.loc[cutoff, "activity_rate_pct"]) / 100.0
    g_hist = arpac_growth_by_year(annual)
    g = _min_med_max([g_hist[y] for y in A.BACKTEST_ARPAC_GROWTH_YEARS])
    m_hist = net_margin_by_year(annual)
    m = _min_med_max([m_hist[y] for y in A.BACKTEST_MARGIN_YEARS])
    stock_prev = float(a.loc[cutoff, "customers_m"])
    real = {
        "arpac": float(a.loc[target, "arpac_usd"]),
        "receita": float(a.loc[target, "revenue_usd_b"]),
        "lucro": float(a.loc[target, "net_income_usd_b"]),
    }
    note = (f"Dados até {cutoff}: atividade {100 * activity:.1f}%, ARPAC com crescimento "
            f"{'/'.join(f'{100 * v:.1f}%' for v in g.values())} (janela {A.BACKTEST_ARPAC_GROWTH_YEARS}), "
            f"margem {'/'.join(f'{100 * v:.1f}%' for v in m.values())} (janela {A.BACKTEST_MARGIN_YEARS}).")
    rows = []
    cust_key = {"pessimista": "lo", "base": "base", "otimista": "hi"}
    for scen in A.SCENARIOS:
        arpac = float(a.loc[cutoff, "arpac_usd"]) * (1.0 + g[scen])
        active = activity * (stock_prev + customers_2025[cust_key[scen]]) / 2.0
        receita = active * arpac * 12.0 / 1000.0
        lucro = receita * m[scen]
        for metrica, pred, unit in (("arpac", arpac, "US$/mês"), ("receita", receita, "US$ bi"),
                                    ("lucro_liquido", lucro, "US$ bi")):
            rows.append({
                "bloco": "2_financeiro", "metrica": f"{metrica}_{target}", "modelo": "ativos_x_arpac_x_margem",
                "cenario": scen, "previsto": round(pred, 4),
                "real": real["lucro" if metrica == "lucro_liquido" else metrica],
                "erro_pct": pct_error(pred, real["lucro" if metrica == "lucro_liquido" else metrica]),
                "unidade": unit, "moeda": "USD", "nota": note,
            })
    return rows


# ---------------------------------------------------------------------------
# Bloco 4 — Faixa de risco da ação (Monte Carlo por bootstrap)
# ---------------------------------------------------------------------------
STOCK_UNIT = "US$ por ação (ADR na NYSE)"


def load_market_snapshot() -> pd.DataFrame:
    """Snapshot versionado das cotações diárias (mesma origem do dashboard quando o MongoDB está indisponível)."""
    return pd.read_csv(PROCESSED / "market_history.csv")


def _ticker_closes(market_df: pd.DataFrame, ticker: str) -> pd.DataFrame:
    df = market_df[market_df["ticker"] == ticker][["datetime", "close"]].copy()
    df["datetime"] = pd.to_datetime(df["datetime"])
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    return df.dropna().drop_duplicates("datetime").sort_values("datetime").reset_index(drop=True)


def simulate_paths(s0: float, log_returns: np.ndarray, n_sims: int, n_days: int,
                   rng: np.random.Generator, zero_drift: bool = A.STOCK_ZERO_DRIFT) -> np.ndarray:
    """Bootstrap i.i.d. dos log-retornos diários históricos → matriz (n_sims, n_days) de preços."""
    r = log_returns - log_returns.mean() if zero_drift else log_returns
    idx = rng.integers(0, len(r), size=(n_sims, n_days))
    return s0 * np.exp(np.cumsum(r[idx], axis=1))


def _rng(seed: int, ticker: str) -> np.random.Generator:
    return np.random.default_rng([seed, sum(ord(ch) for ch in ticker)])


def stock_fan(
    market_df: pd.DataFrame | None = None,
    seed: int = A.SEED,
    n_sims: int = A.N_SIMS,
    n_days: int = A.N_DAYS,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Bloco 4: leque p5/p50/p95 por pregão para os próximos ~6 meses e volatilidade anualizada."""
    market_df = load_market_snapshot() if market_df is None else market_df
    lo_p, mid_p, hi_p = A.BAND_PERCENTILES
    rows: list[dict[str, Any]] = []
    summary: dict[str, Any] = {}
    for ticker in A.STOCK_TICKERS:
        px = _ticker_closes(market_df, ticker)
        if len(px) < A.BACKTEST_MIN_HISTORY_DAYS:
            continue
        closes = px["close"].to_numpy(dtype=float)
        rets = np.diff(np.log(closes))
        paths = simulate_paths(closes[-1], rets, n_sims, n_days, _rng(seed, ticker))
        pct = np.percentile(paths, [lo_p, mid_p, hi_p], axis=0)
        last_date = px["datetime"].iloc[-1]
        dates = pd.bdate_range(last_date + pd.offsets.BDay(1), periods=n_days)
        common = {"ticker": ticker, "unidade": STOCK_UNIT, "moeda": "USD"}
        for _, r in px.tail(n_days).iterrows():
            rows.append({**common, "dia": 0, "data": r["datetime"].strftime("%Y-%m-%d"), "tipo": "real",
                         "cenario": "observado", "preco": round(float(r["close"]), 4)})
        for j, d in enumerate(dates):
            for cen, arr in (("p05", pct[0]), ("p50", pct[1]), ("p95", pct[2])):
                rows.append({**common, "dia": j + 1, "data": d.strftime("%Y-%m-%d"), "tipo": "projecao",
                             "cenario": cen, "preco": round(float(arr[j]), 4)})
        vol = float(np.std(rets, ddof=1) * np.sqrt(A.TRADING_DAYS_PER_YEAR))
        s0 = float(closes[-1])
        summary[ticker] = {
            "ultimo_preco": round(s0, 4), "ultima_data": last_date.strftime("%Y-%m-%d"),
            "vol_anualizada_pct": round(100 * vol, 1),
            "n_retornos": int(len(rets)),
            "historico": f"{px['datetime'].iloc[0]:%Y-%m-%d} a {last_date:%Y-%m-%d}",
            "dia_final": {"p05": round(float(pct[0][-1]), 2), "p50": round(float(pct[1][-1]), 2),
                          "p95": round(float(pct[2][-1]), 2)},
            "variacao_dia_final_pct": {"p05": round(100 * (pct[0][-1] / s0 - 1), 1),
                                       "p50": round(100 * (pct[1][-1] / s0 - 1), 1),
                                       "p95": round(100 * (pct[2][-1] / s0 - 1), 1)},
        }
    df = pd.DataFrame(rows)
    return df, {
        "titulo": "Faixa de risco da ação (Monte Carlo)",
        "n_simulacoes": n_sims, "n_pregoes": n_days,
        "metodo": "bootstrap i.i.d. dos log-retornos diários" + (" centrados (deriva zero)" if A.STOCK_ZERO_DRIFT else ""),
        "datas_nota": "Datas futuras em dias úteis (sem calendário de feriados da NYSE).",
        "ativos": summary, "aviso": A.STOCK_DISCLAIMER, "moeda": "USD",
    }


def stock_coverage_backtest(
    market_df: pd.DataFrame | None = None,
    seed: int = A.SEED,
    n_sims: int = A.BACKTEST_N_SIMS,
    n_days: int = A.N_DAYS,
    zero_drift: bool = A.STOCK_ZERO_DRIFT,
    with_variant: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Valida a faixa p5–p95: a cada 63 pregões simula 126 pregões só com o histórico até ali."""
    market_df = load_market_snapshot() if market_df is None else market_df
    lo_p, _, hi_p = A.BAND_PERCENTILES
    nominal = float(hi_p - lo_p)
    per_ticker: dict[str, Any] = {}
    hits_all, windows_all, path_cov_all = 0, 0, []
    for ticker in A.STOCK_TICKERS:
        closes = _ticker_closes(market_df, ticker)["close"].to_numpy(dtype=float)
        rng = _rng(seed, ticker)
        hits, path_cov, n = 0, [], 0
        for origin in range(A.BACKTEST_MIN_HISTORY_DAYS, len(closes) - n_days, A.BACKTEST_STEP_DAYS):
            rets = np.diff(np.log(closes[: origin + 1]))
            paths = simulate_paths(closes[origin], rets, n_sims, n_days, rng, zero_drift=zero_drift)
            lo, hi = np.percentile(paths, [lo_p, hi_p], axis=0)
            actual = closes[origin + 1: origin + n_days + 1]
            hits += int(lo[-1] <= actual[-1] <= hi[-1])
            path_cov.append(float(np.mean((actual >= lo) & (actual <= hi))))
            n += 1
        if n == 0:
            continue
        per_ticker[ticker] = {"janelas": n, "acertos": hits, "taxa_acerto_pct": round(100 * hits / n, 1),
                              "dias_dentro_da_faixa_pct": round(100 * float(np.mean(path_cov)), 1)}
        hits_all += hits
        windows_all += n
        path_cov_all += path_cov
    total = {"janelas": windows_all, "acertos": hits_all,
             "taxa_acerto_pct": round(100 * hits_all / windows_all, 1) if windows_all else None,
             "dias_dentro_da_faixa_pct": round(100 * float(np.mean(path_cov_all)), 1) if path_cov_all else None}
    note = (f"A cada {A.BACKTEST_STEP_DAYS} pregões (mín. {A.BACKTEST_MIN_HISTORY_DAYS} de histórico), "
            f"{n_sims} simulações de {n_days} pregões ({'deriva zero' if zero_drift else 'deriva histórica'}); "
            "acerto = preço real no último dia dentro de p5–p95. "
            "Janelas sobrepostas (não independentes). erro_pct = diferença em p.p. vs. cobertura nominal.")
    rows = []
    for name, res in list(per_ticker.items()) + [("TOTAL", total)]:
        rows.append({
            "bloco": "4_acao_cobertura", "metrica": f"cobertura_p5_p95_{name}", "modelo": "bootstrap_iid",
            "cenario": "faixa_p5_p95", "previsto": nominal, "real": res["taxa_acerto_pct"],
            "erro_pct": round(res["taxa_acerto_pct"] - nominal, 1) if res["taxa_acerto_pct"] is not None else None,
            "unidade": f"% das janelas ({res['janelas']} janelas)", "moeda": "n/a", "nota": note,
        })
    summary = {"cobertura_nominal_pct": nominal, "deriva_zero": zero_drift, "por_ativo": per_ticker,
               "total": total, "nota": note}
    if with_variant:
        _, variant = stock_coverage_backtest(market_df, seed, n_sims, n_days, zero_drift=not zero_drift,
                                             with_variant=False)
        summary["variante"] = {"deriva_zero": not zero_drift, "total": variant["total"],
                               "por_ativo": variant["por_ativo"]}
    return rows, summary


def summarize_backtest(bt: pd.DataFrame) -> dict[str, Any]:
    """Resumo do backtest (cenário base) com explicação explícita dos erros."""
    base = bt[(bt["cenario"] == "base")].set_index(["metrica", "modelo"])
    year = A.BACKTEST_CUTOFF_YEAR + 1
    out: dict[str, Any] = {"ano_alvo": year, "dados_ate": A.BACKTEST_CUTOFF_YEAR}
    for key, metrica, modelo in (
        ("clientes", f"clientes_{year}", "logistica"),
        ("clientes_gompertz", f"clientes_{year}", "gompertz"),
        ("clientes_linear", f"clientes_{year}", "linear"),
        ("arpac", f"arpac_{year}", "ativos_x_arpac_x_margem"),
        ("receita", f"receita_{year}", "ativos_x_arpac_x_margem"),
        ("lucro", f"lucro_liquido_{year}", "ativos_x_arpac_x_margem"),
    ):
        if (metrica, modelo) in base.index:
            r = base.loc[(metrica, modelo)]
            row = {"previsto": float(r["previsto"]), "real": float(r["real"]), "erro_pct": float(r["erro_pct"]),
                   "unidade": r["unidade"]}
            band = bt[(bt["metrica"] == metrica) & (bt["modelo"] == modelo)].set_index("cenario")
            if {"pessimista", "otimista"}.issubset(band.index):
                lo, hi = float(band.loc["pessimista", "previsto"]), float(band.loc["otimista", "previsto"])
                row.update({"faixa": [lo, hi], "real_dentro_da_faixa": bool(lo <= row["real"] <= hi)})
            out[key] = row
    errs = {k: abs(out[k]["erro_pct"]) for k in ("clientes", "clientes_gompertz", "clientes_linear") if k in out}
    if errs:
        out["melhor_modelo_clientes_backtest"] = min(errs, key=errs.get).replace("clientes_", "").replace("clientes", "logistica")
    if "lucro" in out:
        out["explicacao_lucro"] = (
            "O lucro é a métrica mais difícil: a margem líquida de 2025 ficou acima da faixa de margens "
            "observadas até 2024 (a rentabilidade melhorou mais rápido do que o histórico sugeria). Por isso "
            "o cenário base subestima o lucro; a receita, que depende de clientes e ARPAC, erra bem menos."
            if out["lucro"]["erro_pct"] < -10 else
            "O erro do lucro ficou dentro do esperado para a variação histórica da margem."
        )
    return out


# ---------------------------------------------------------------------------
# Premissas e limitações exportadas para o dashboard
# ---------------------------------------------------------------------------
LIMITATIONS = [
    {"titulo": "Poucos pontos de dados", "texto": "5 anos fechados e 6 trimestres: modelos simples e explicáveis, faixas que medem só parte da incerteza."},
    {"titulo": "Teto da base total", "texto": A.CUSTOMERS_SCOPE_NOTE},
    {"titulo": "Escolha do modelo pesa", "texto": "A faixa do bootstrap mede ruído; a diferença entre logística e Gompertz (teto mais alto) é o maior risco de modelo."},
    {"titulo": "Capital mecânico", "texto": A.CAPITAL_NOTE},
    {"titulo": "Sem mistura de moedas", "texto": "Receita e lucro da holding em US$; PR, RWA e Basileia do conglomerado brasileiro em R$. Nenhuma conversão cambial."},
    {"titulo": "Ação", "texto": A.STOCK_DISCLAIMER + " O bootstrap i.i.d. ignora agrupamento de volatilidade e eventos extremos fora da amostra."},
]


def build_assumptions_table(payload: dict[str, Any]) -> list[dict[str, str]]:
    """Tabela legível de premissas com os valores efetivamente derivados dos dados."""
    rows: list[dict[str, str]] = []
    c = payload.get("customers", {}).get("summary")
    if c:
        rows.append({"bloco": "1 · Clientes", "premissa": "Curva logística (scipy curve_fit) sobre anual 2021–2025 + trimestral",
                     "valor": f"teto {c['teto_mi']['base']} mi (p5–p95: {c['teto_mi']['pessimista']}–{c['teto_mi']['otimista']})",
                     "justificativa": f"{c['n_pontos']} pontos; faixa por bootstrap de resíduos ({A.N_BOOT_CUSTOMERS} reajustes, seed {A.SEED})"})
    f = payload.get("financials", {}).get("summary")
    if f:
        pr = f["premissas"]
        rows += [
            {"bloco": "2 · Receita", "premissa": "Taxa de atividade (ativos/total)", "valor": f"{pr['taxa_atividade_pct']}%",
             "justificativa": f"último ano fechado ({A.ACTIVITY_RATE_SOURCE_YEAR}); estável em 83,0–83,4% desde 2023"},
            {"bloco": "2 · Receita", "premissa": "Crescimento anual do ARPAC (pess./base/otim.)",
             "valor": " / ".join(f"{v}%" for v in pr["arpac_crescimento_pct"].values()),
             "justificativa": "mín./mediana/máx. de " + ", ".join(f"{k}: {v}%" for k, v in pr["arpac_crescimento_janela_pct"].items()) + " (2022 = rampa, excluído)"},
            {"bloco": "2 · Lucro", "premissa": "Margem líquida IFRS (pess./base/otim.)",
             "valor": " / ".join(f"{v}%" for v in pr["margem_pct"].values()),
             "justificativa": "mín./mediana/máx. de " + ", ".join(f"{k}: {v}%" for k, v in pr["margem_janela_pct"].items())},
            {"bloco": "2 · Receita", "premissa": "Ponto de partida", "valor": f"{f['ponto_de_partida']['janela']}: US$ {f['ponto_de_partida']['receita_usd_b']} bi",
             "justificativa": f"ARPAC efetivo US$ {f['ponto_de_partida']['arpac_efetivo_usd']}/mês = receita LTM ÷ (ativos médios × 12)"},
        ]
    k = payload.get("capital", {}).get("summary")
    if k:
        pk = k["premissas"]
        rows += [
            {"bloco": "3 · Capital", "premissa": "Crescimento do PR (todos os cenários)",
             "valor": f"{pk['pr_crescimento_anual_pct']['usado_em_todos_os_cenarios']}% a.a.",
             "justificativa": f"taxa de 2025 (R$); 2024 ({list(pk['pr_crescimento_anual_pct'].values())[1]}%) teve reforço extraordinário de capital"},
            {"bloco": "3 · Capital", "premissa": "Crescimento do RWA (moderado/base/acelerado)",
             "valor": " / ".join(f"{v}%" for v in pk["rwa_crescimento_anual_pct"].values()),
             "justificativa": "; ".join(pk["rotulos_rwa"].values()) + f" — período {pk['periodo_base']}"},
            {"bloco": "3 · Capital", "premissa": "Gatilhos", "valor": f"{A.BASEL_INTERNAL_TRIGGER_PCT}% e {A.BASEL_REGULATORY_FLOOR_PCT}%",
             "justificativa": "12% = gatilho interno ilustrativo; 10,5% = mínimo de 8% + colchão de conservação de 2,5%"},
        ]
    s = payload.get("stock_fan", {}).get("summary")
    if s:
        rows.append({"bloco": "4 · Ação", "premissa": "Monte Carlo por bootstrap de log-retornos diários",
                     "valor": f"{A.N_SIMS // 1000} mil trajetórias × {A.N_DAYS} pregões",
                     "justificativa": f"retornos históricos de {', '.join(A.STOCK_TICKERS)} (snapshot/MongoDB)"
                                      + (", centrados (deriva zero)" if A.STOCK_ZERO_DRIFT else "") + f"; seed {A.SEED}"})
    # Números em formato pt-BR (vírgula decimal).
    return [{k: re.sub(r"(\d)\.(\d)", r"\1,\2", v) for k, v in r.items()} for r in rows]


# ---------------------------------------------------------------------------
# Orquestração
# ---------------------------------------------------------------------------
def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    """Converte para registros JSON-seguros (NaN → None)."""
    return df.astype(object).where(df.notna(), None).to_dict(orient="records")


def _write(df: pd.DataFrame, key: str, out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    df.to_csv(out_dir / OUTPUT_FILES[key], index=False)


def run_all(
    market_df: pd.DataFrame | None = None,
    write: bool = True,
    out_dir: Path | None = None,
    seed: int = A.SEED,
) -> dict[str, Any]:
    """Executa os blocos disponíveis, grava os CSVs e devolve o payload para o dashboard."""
    out_dir = out_dir or PROCESSED
    annual = load_financial_history()
    quarterly = load_financial_quarterly()
    payload: dict[str, Any] = {"seed": seed}

    customers_df, customers_summary = project_customers(annual, quarterly, seed=seed)
    payload["customers"] = {"summary": customers_summary, "series": _records(customers_df)}
    if write:
        _write(customers_df, "customers", out_dir)

    capital_df, capital_summary = project_capital()
    payload["capital"] = {"summary": capital_summary, "series": _records(capital_df)}
    if write:
        _write(capital_df, "capital", out_dir)

    financials_df, financials_summary = project_financials(customers_df, annual, quarterly)
    payload["financials"] = {"summary": financials_summary, "series": _records(financials_df)}
    if write:
        _write(financials_df, "financials", out_dir)

    market_df = load_market_snapshot() if market_df is None else market_df
    fan_df, fan_summary = stock_fan(market_df, seed=seed)
    payload["stock_fan"] = {"summary": fan_summary, "series": _records(fan_df)}
    if write:
        _write(fan_df, "stock_fan", out_dir)

    # Backtest dos Blocos 1 e 2 (reajuste até 2024 → 2025 real) + cobertura do Monte Carlo (Bloco 4).
    bt_rows, cust_2025 = customers_backtest_rows(annual, quarterly, seed=seed)
    bt_rows += financial_backtest_rows(cust_2025, annual)
    coverage_rows, coverage_summary = stock_coverage_backtest(market_df, seed=seed)
    backtest_df = pd.DataFrame(bt_rows + coverage_rows)
    bt_summary = summarize_backtest(backtest_df)
    bt_summary["acao_cobertura"] = coverage_summary
    payload["backtest"] = {"rows": _records(backtest_df), "summary": bt_summary}
    if write:
        _write(backtest_df, "backtest", out_dir)

    payload["assumptions"] = build_assumptions_table(payload)
    payload["limitations"] = LIMITATIONS
    return payload


def main() -> None:
    payload = run_all()
    c = payload["customers"]["summary"]
    print(
        f"[Bloco 1] Teto logístico: {c['teto_mi']['base']} mi "
        f"(faixa {c['teto_mi']['pessimista']}–{c['teto_mi']['otimista']}); "
        f"clientes 4T28: {c['clientes_2028_mi']['base']} mi; melhor in-sample: {c['melhor_modelo_in_sample']}"
    )
    k = payload["capital"]["summary"]
    print(
        f"[Bloco 3] Basileia {k['ultimo_real']['trimestre']}: {k['ultimo_real']['basileia_pct']}% → 4T28 "
        + ", ".join(f"{s}: {v}%" for s, v in k["basileia_4t28_pct"].items())
        + " | cruza 12%: " + ", ".join(f"{s}: {c['gatilho_12']['ate_2028']} (extrap. {c['gatilho_12']['extrapolacao']})" for s, c in k["cruzamentos"].items())
    )
    f = payload["financials"]["summary"]
    print("[Bloco 2] " + " | ".join(
        f"{y}: receita {v['pessimista']['receita_usd_b']}/{v['base']['receita_usd_b']}/{v['otimista']['receita_usd_b']} · "
        f"lucro {v['pessimista']['lucro_liquido_usd_b']}/{v['base']['lucro_liquido_usd_b']}/{v['otimista']['lucro_liquido_usd_b']} (US$ bi)"
        for y, v in f["por_ano"].items()))
    b = payload["backtest"]["summary"]
    print("[Backtest 2025] " + ", ".join(
        f"{k}: prev {b[k]['previsto']:.2f} vs real {b[k]['real']:.2f} ({b[k]['erro_pct']:+.1f}%)"
        for k in ("clientes", "arpac", "receita", "lucro") if k in b))
    st = payload["stock_fan"]["summary"]["ativos"]
    cov = payload["backtest"]["summary"]["acao_cobertura"]
    print("[Bloco 4] " + " | ".join(
        f"{t}: vol {v['vol_anualizada_pct']}% · 6m p5/p50/p95 = {v['dia_final']['p05']}/{v['dia_final']['p50']}/{v['dia_final']['p95']} US$"
        for t, v in st.items()))
    print("[Cobertura p5–p95] " + ", ".join(f"{t}: {v['taxa_acerto_pct']}% ({v['acertos']}/{v['janelas']})"
                                             for t, v in {**cov["por_ativo"], "TOTAL": cov["total"]}.items()))
    print(f"Projeções gravadas em {PROCESSED}")


if __name__ == "__main__":
    main()
