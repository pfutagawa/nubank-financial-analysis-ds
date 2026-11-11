"""Premissas da camada de projeções (Sprint 4) — arquivo ÚNICO de premissas.

Regras gerais
-------------
* Toda saída é PROJEÇÃO POR CENÁRIOS (pessimista / base / otimista) com faixa.
* Nenhum número é digitado à mão como resultado: este arquivo define JANELAS e REGRAS;
  os valores (taxas, margens, tetos) são calculados em runtime a partir dos CSVs de
  ``data/processed/`` por ``src/projections.py`` e exportados em
  ``docs/data/dashboard-data.json`` (chave ``projections.assumptions``) e nos CSVs.
* Os valores citados nos comentários abaixo (ex.: "≈19,8%") servem apenas de referência
  para a leitura humana e refletem os dados versionados em 11/11/2026.
* Moedas nunca se misturam: resultados da Nu Holdings em US$ (SEC); capital regulatório,
  Patrimônio de Referência (PR) e RWA em R$ (Pilar 3 do conglomerado prudencial brasileiro).
"""

from __future__ import annotations

# ---------------------------------------------------------------------------
# Reprodutibilidade e horizonte
# ---------------------------------------------------------------------------
SEED = 42  # semente fixa para bootstrap e Monte Carlo (resultados reprodutíveis)
HORIZON_END_YEAR = 2028  # projeções até o 4T28
BAND_PERCENTILES = (5, 50, 95)  # faixa p5–p95 e mediana em todas as saídas probabilísticas

SCENARIOS = ("pessimista", "base", "otimista")

# ---------------------------------------------------------------------------
# Bloco 1 — Teto de clientes (curva logística)
# ---------------------------------------------------------------------------
# Origem do eixo do tempo: estoques anuais são de fim de ano (31/12), então t = 0 em
# 31/12/2021 (53,9 mi) e t = 4,5 em 30/06/2026 (2T26, 139,0 mi).
CUSTOMERS_T0 = "2021-12-31"
# Limites do teto K (mi de clientes): no mínimo o último valor observado (o teto não pode
# estar abaixo do que já existe) e no máximo 3× esse valor (folga ampla, que não restringe
# o ajuste: o ótimo fica bem dentro do intervalo — ≈175 mi na logística).
CUSTOMERS_K_LOWER_MULT = 1.0
CUSTOMERS_K_UPPER_MULT = 3.0
# Faixa de incerteza: bootstrap dos resíduos do ajuste (reamostragem com reposição).
N_BOOT_CUSTOMERS = 1000
# Ressalva obrigatória exibida em todas as saídas do Bloco 1.
CUSTOMERS_SCOPE_NOTE = (
    "A base de clientes da Nu Holdings inclui Brasil, México e Colômbia: o teto estimado é "
    "da base TOTAL, não do Brasil."
)

# ---------------------------------------------------------------------------
# Bloco 2 — Receita e lucro por cenários (US$)
# ---------------------------------------------------------------------------
# Receita = clientes ativos médios × ARPAC mensal × meses. A identidade reproduz a receita
# anual de 2023 e 2024 com erro < 0,5% usando a média dos ativos de início e fim do ano.
#
# Taxa de atividade (ativos / total): 83,0% em 2023 e 2024 e 83,4% em 2025 — estável desde
# 2023. Usamos o último valor anual observado (2025) em todos os cenários.
ACTIVITY_RATE_SOURCE_YEAR = 2025
#
# Crescimento anual do ARPAC: janela 2023–2025 (≈+23,1%, +15,6%, +19,8%).
# 2022 (+73%) fica fora: foi o ano de rampa da monetização, não repetível em escala.
#   pessimista = menor crescimento da janela; base = mediana; otimista = maior.
ARPAC_GROWTH_YEARS = (2023, 2024, 2025)
#
# Margem líquida IFRS (lucro / receita): anos 2023, 2024, 2025 + LTM do último trimestre
# (≈12,8%, 17,1%, 18,2%, 18,7%). 2023 representa o cenário de estresse (custo de crédito
# mais alto, escala menor); a margem LTM é o patamar mais recente.
#   pessimista = mínimo; base = mediana; otimista = máximo.
MARGIN_YEARS = (2023, 2024, 2025)
MARGIN_INCLUDE_LTM = True

# Backtest (Blocos 1 e 2): reajuste só com dados até 2024 e projeção de 2025.
# Mesmas regras, com janelas truncadas no ano de corte:
BACKTEST_CUTOFF_YEAR = 2024
BACKTEST_ARPAC_GROWTH_YEARS = (2023, 2024)  # 2022 excluído pela mesma regra de rampa
BACKTEST_MARGIN_YEARS = (2023, 2024)  # anos com lucro positivo até o corte

# ---------------------------------------------------------------------------
# Bloco 3 — Fôlego de capital (Índice de Basileia, R$)
# ---------------------------------------------------------------------------
# Basileia = Patrimônio de Referência (PR) / RWA total, ambos do Pilar 3 (R$).
# NÃO convertemos o lucro em US$ da holding para R$: o conglomerado prudencial brasileiro
# não é a holding. O capital é projetado pela sua própria taxa histórica (R$).
#
# Perímetro: entre o 2T23 e o 3T23 o RWA salta de R$ 35 bi para R$ 97 bi (mudança do
# conglomerado prudencial). As taxas usam só o período de perímetro consistente:
CAPITAL_BASE_START = "2023-12-31"  # 4T23
CAPITAL_BASE_END = "2025-12-31"  # 4T25 (último Pilar 3 disponível localmente)
#
# PR: taxa de crescimento dos últimos 4 trimestres (4T24→4T25, ≈+26,5% a.a.) em TODOS os
# cenários. 2024 (+75%) inclui reforço extraordinário de capital e não é usado como
# tendência — escolha conservadora e documentada. Assim os cenários diferem apenas na
# velocidade do crédito (RWA), que é o argumento central do projeto.
CAPITAL_PR_GROWTH_RULE = "ultimos_4_trimestres"
#
# RWA (velocidade do crédito):
#   moderado  = crescimento de 2024 (4T23→4T24, ≈+32,4% a.a.)
#   base      = CAGR de 2 anos (4T23→4T25, ≈+35,2% a.a.)
#   acelerado = crescimento de 2025 (4T24→4T25, ≈+38,1% a.a.)
CAPITAL_SCENARIOS = ("acelerado", "base", "moderado")  # ordem do pior para o melhor Basileia
CAPITAL_SCENARIO_TO_GENERIC = {"acelerado": "pessimista", "base": "base", "moderado": "otimista"}
#
# Gatilhos analisados:
BASEL_INTERNAL_TRIGGER_PCT = 12.0  # gatilho interno ILUSTRATIVO
BASEL_REGULATORY_FLOOR_PCT = 10.5  # mínimo de 8% + colchão de conservação de 2,5% (BCB)
# Extensão apenas para informar "onde cruzaria" quando não cruza até 2028 (extrapolação).
CAPITAL_EXTRAPOLATION_END_YEAR = 2035
CAPITAL_NOTE = (
    "Simulação mecânica: não considera emissões ou aportes de capital, dividendos, mudanças "
    "regulatórias nem mudanças no mix de risco do crédito."
)

# ---------------------------------------------------------------------------
# Bloco 4 — Faixa de risco da ação (Monte Carlo por bootstrap)
# ---------------------------------------------------------------------------
STOCK_TICKERS = ("NU", "ITUB", "BBD")  # ADRs na NYSE, cotados em US$
N_SIMS = 10_000
N_DAYS = 126  # ≈ 6 meses de pregões
TRADING_DAYS_PER_YEAR = 252  # anualização da volatilidade: desvio diário × √252
# Deriva zero: os log-retornos são centrados (média subtraída) antes do bootstrap. O retorno
# médio passado (NU saiu de ≈US$ 3,5 para ≈US$ 15,6 no histórico) não é premissa razoável de
# tendência; com deriva zero a mediana fica no preço atual e a faixa mede só a volatilidade
# (risco), não um "alvo de preço". A variante com deriva histórica é reportada no backtest.
STOCK_ZERO_DRIFT = True
# Backtest de cobertura: a cada 63 pregões (≈3 meses), com no mínimo 252 pregões de
# histórico, simula 126 pregões só com dados até ali e verifica se o preço real ficou
# dentro da faixa p5–p95 (cobertura nominal de 90%).
BACKTEST_STEP_DAYS = 63
BACKTEST_MIN_HISTORY_DAYS = 252
BACKTEST_N_SIMS = 5_000
STOCK_DISCLAIMER = (
    "Medida de risco, não previsão de preço nem recomendação de investimento."
)
