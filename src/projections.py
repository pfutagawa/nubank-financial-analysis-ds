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
# Orquestração
# ---------------------------------------------------------------------------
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
    payload["customers"] = {"summary": customers_summary, "series": customers_df.to_dict(orient="records")}
    if write:
        _write(customers_df, "customers", out_dir)

    capital_df, capital_summary = project_capital()
    payload["capital"] = {"summary": capital_summary, "series": capital_df.to_dict(orient="records")}
    if write:
        _write(capital_df, "capital", out_dir)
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
    print(f"Projeções gravadas em {PROCESSED}")


if __name__ == "__main__":
    main()
