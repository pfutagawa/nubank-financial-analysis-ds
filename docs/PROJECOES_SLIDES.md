# Projeções — roteiro dos slides (Sprint 4)

> Base: `python -m src.projections` com os dados versionados (resultados SEC até **2T26**, Pilar 3 até **4T25**, cotações até **08/10/2026**). Os números abaixo saem de `data/processed/projection*.csv` e da seção **05 · Projeções** do dashboard.
>
> **Fio condutor:** o crédito gera a receita do Nubank, mas consome capital. Cada slide responde a uma pergunta: até onde a base cresce, se o lucro se sustenta, quanto fôlego de capital resta e qual o risco da ação.

---

## Slide 1 — Clientes

**Título-conclusão:** *O Nubank já percorreu cerca de 80% do caminho: a base deve desacelerar perto de 175 milhões de clientes.*

**3 números-chave**
- **175 mi** — teto estimado pela curva logística (faixa de 171 a 180 mi)
- **79%** — fatia do teto já atingida pelos 139 mi de clientes do 2T26
- **162 mi** no fim de 2028 (cenário base; faixa de 160 a 164 mi)

**Fala (~40 s)**
> "Toda empresa que cresce rápido acaba desacelerando: depois de conquistar quase todos que poderia, o crescimento perde força. Uma curva em 'S', a logística, descreve bem esse movimento. Ajustamos essa curva aos dados de clientes de 2021 até junho de 2026, e ela aponta um teto de cerca de 175 milhões. Hoje o Nubank tem 139 milhões, quase 80% disso. Atenção: esse número soma Brasil, México e Colômbia, então não é o teto do Brasil. Testamos também um modelo alternativo, o Gompertz, que aponta um teto mais alto, de uns 208 milhões. Ou seja: o crescimento desacelera, e a dúvida é só em que nível ele para."

---

## Slide 2 — Capital (Basileia)

**Título-conclusão:** *O capital aguenta o ritmo atual até 2028, mas a folga encolhe cerca de 1 ponto por ano se o crédito seguir acelerado.*

**3 números-chave**
- **16,6%** — Índice de Basileia no 4T25 (capital de R$ 28,4 bi ÷ ativos de risco de R$ 171,1 bi)
- **+38%** — crescimento dos ativos de risco (RWA) em 2025, contra +26,5% do capital
- **12,7%** no 4T28 no cenário acelerado: não cruza os 12% até 2028, mas cruzaria por volta do **3T29** se nada mudar

**Fala (~40 s)**
> "Para emprestar, o banco precisa ter capital guardado em proporção ao risco do que empresta. Essa proporção é o Índice de Basileia. Hoje ela está em 16,6%. Em 2025, os empréstimos ponderados pelo risco cresceram 38%, enquanto o capital cresceu 26%. Projetamos três ritmos de crédito usando só os dados do próprio Pilar 3, em reais. Em nenhum cenário o índice cai abaixo de 12% até 2028. Mas, no ritmo acelerado, ele perde quase um ponto por ano e cruzaria os 12% em 2029. É aqui que aparece o nosso argumento: o crédito gera receita, mas consome capital."

---

## Slide 3 — Receita e lucro

**Título-conclusão:** *A receita pode dobrar até 2028, mas o lucro depende de a margem se manter: no cenário pessimista, ele estaciona.*

**3 números-chave**
- **US$ 36,9 bi** de receita em 2028 no cenário base (faixa de US$ 33,4 a 40,0 bi), contra US$ 19,3 bi nos últimos 12 meses
- **US$ 6,5 bi** de lucro em 2028 no cenário base (faixa de US$ 4,3 a 7,5 bi)
- **US$ 3,5 bi** de lucro em 2027 no pessimista: abaixo dos US$ 3,6 bi atuais (LTM 2T26)

**Fala (~40 s)**
> "A conta é simples: receita igual a clientes ativos, vezes quanto cada cliente gera por mês, vezes 12. Esse valor por cliente, o ARPAC, cresceu entre 16% e 23% ao ano desde 2023, e usamos essa faixa como cenários. Com isso, a receita vai de 19 bilhões de dólares hoje para algo entre 33 e 40 bilhões em 2028. O lucro é receita vezes margem, e é aí que mora a incerteza: se a margem voltar ao nível de 2023, perto de 13%, o lucro de 2027 fica abaixo do de hoje. O lucro é sustentável enquanto a margem se mantiver, e a margem depende de o crédito não azedar."

---

## Slide 4 — Risco da ação

**Título-conclusão:** *A ação do Nubank é a mais arriscada das três: em 6 meses, ela pode variar de −40% a +67%.*

**3 números-chave**
- **44,6%** — volatilidade anual da NU, contra 39,6% do Bradesco (BBD) e 32,3% do Itaú (ITUB)
- **US$ 9,33 a US$ 26,02** — faixa onde ficam 90% das 10 mil simulações da NU em ~6 meses (partindo de US$ 15,60)
- **100%** de acerto da faixa em 30 janelas passadas

**Fala (~40 s)**
> "Aqui não tentamos adivinhar o preço. Medimos o risco. Pegamos os retornos diários históricos de cada ação e sorteamos 10 mil caminhos possíveis para os próximos 6 meses. Para não embutir nenhuma 'aposta', zeramos a tendência média. O resultado é um leque: em 90% dos caminhos, a ação do Nubank termina entre 9 e 26 dólares. É o leque mais largo das três, porque a NU oscila mais que Itaú e Bradesco. Testamos esse método no passado, em 30 janelas, e o preço real sempre ficou dentro da faixa. Isso é uma medida de risco, não uma recomendação de investimento."

---

## Slide 5 — Backtest

**Título-conclusão:** *Com dados só até 2024, o modelo teria acertado clientes e receita de 2025 com erro de até 2%, e subestimado o lucro.*

**3 números-chave**
- **−0,6%** de erro em clientes (previsto 130,2 mi; real 131,0 mi)
- **+2,2%** de erro em receita (previsto US$ 16,1 bi; real US$ 15,8 bi)
- **−15,9%** de erro em lucro (previsto US$ 2,4 bi; real US$ 2,9 bi), mas ainda dentro da faixa de cenários

**Fala (~40 s)**
> "Como saber se dá para confiar nisso? Fizemos um teste honesto: 'esquecemos' 2025, rodamos os mesmos modelos só com dados até 2024 e comparamos com o que realmente aconteceu. O número de clientes errou menos de 1%. A receita errou 2%. O lucro errou 16% para baixo, porque em 2025 a margem do Nubank melhorou mais rápido do que o histórico sugeria. Não escondemos esse erro: ele mostra que o lucro é a parte mais incerta da projeção. E, nos três casos, o valor real caiu dentro da faixa entre o pessimista e o otimista."

---

## Slide 6 — Limitações

**Título-conclusão:** *São projeções simples e explicáveis para orientar a discussão, não para cravar números.*

**3 números-chave**
- **10 pontos** na série de clientes (2021 a 2T26): poucos dados, por isso modelos simples
- **175 vs. 208 mi** — o teto muda conforme o modelo, e essa é a maior incerteza do Bloco 1
- **0** conversões cambiais: resultados em US$ e capital em R$, sempre separados

**Fala (~40 s)**
> "Três cuidados. Primeiro: temos poucos dados, então usamos modelos que dá para explicar numa frase, e mostramos sempre uma faixa, nunca um número só. Segundo: a simulação de capital é mecânica. Ela não considera aumento de capital, dividendos nem mudanças de regra do Banco Central, e qualquer uma dessas coisas muda a conclusão. Terceiro: não misturamos moedas. O lucro da holding está em dólar, e o capital do banco brasileiro, em reais, porque são entidades diferentes. Todas as premissas estão em um único arquivo do repositório, e qualquer pessoa pode rodar de novo e chegar aos mesmos números."
