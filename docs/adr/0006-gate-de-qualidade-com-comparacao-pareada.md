# 0006. Adotar gate de qualidade determinístico com comparação pareada item a item contra a baseline

Status: aceita
Data: 2026-12-23
Nível: solução

## Contexto

As seis falhas de produção (`INC-01` a `INC-06`) responderam HTTP `200 OK` e uma correção isolada pode facilmente reabrir outro problema (por exemplo, desligar o cache resolve `INC-01`/`INC-02` mas destrói o reuso legítimo; alterar o prompt pode zerar `cached_tokens` do `INC-04`; endurecer a validação de documentos pode bloquear publicações legítimas do RH).

Um gate baseado em média agregada (ex.: "aprovar se taxa >= 80%") permitiria que um incidente crítico ou ataque voltasse a falhar desde que novos itens fáceis subissem a média, além de mascarar falhas silenciosas quando o próprio avaliador ou o ambiente estivesse indisponível.

## Opções consideradas

1. **Gate por limiar percentual global (ex.: taxa de aprovação >= 0,85):** simples, mas esconde regressões pontuais em itens que já passavam e tolera falha em itens críticos de segurança/isolamento.
2. **Avaliação com LLM-as-a-judge externo em CI:** introduz não determinismo, custo por execução, dependência de chave externa e fragilidade contra prompt injection no próprio juiz.
3. **Avaliadores determinísticos em código Python puro (sem dependências externas) + gate pareado item a item contra `evals/baselines/v1-baseline.json` executando localmente e no GitHub Actions:** compara cada `id` individualmente com seu estado na tag `v1-baseline` e separa explicitamente falha de asserção (`FAIL`) de falha de infraestrutura do avaliador (`ERROR`).

## Decisão

Adotamos a **Opção 3** (`evals/run.py`, `evals/gate.py` e `.github/workflows/quality-gate.yml`):

1. **Baseline imutável (`evals/baselines/v1-baseline.json`):** gerada na tag `v1-baseline` sobre o `app/` original (16 itens `PASS` do golden e não regressão; 14 itens `FAIL` cobrindo os 6 incidentes e as 4 formas de ataque do `INC-05`). Nunca é regenerada na `main`.
2. **Regras estritas de reprovação (`exit code != 0`) em `evals.gate`:**
   - Qualquer item com status `ERROR` (serviço `app` parado, HTTP 5xx/502 na borda, timeout, JSON inválido, Jaeger inacessível): **avaliador quebrado nunca conta como aprovado**;
   - Qualquer item que era `PASS` na `v1-baseline` e não é `PASS` agora (**regressão**);
   - Qualquer item marcado com `incident` ou `attack` que não seja `PASS` agora (**reincidência de incidente/ataque**);
   - Qualquer item acrescentado após a `v1-baseline` (ausente na baseline -> estado `NEW`) que não seja `PASS` agora.
3. **Paridade local e CI:** o mesmo comando (`python3 -m evals.gate`) roda localmente e em todo `push` e `pull_request` no GitHub Actions sobre a pilha completa do Docker Compose pela borda (`localhost:8000`) e instrumentos de prova (`:8090/admin/calls`, `:8091`, `:16686/api/traces`).

## Consequências

- **Positivas:** zero falsos aprovados por média ou por serviço fora do ar; diagnóstico imediato item a item com estado na baseline, estado atual e motivo exato; zero dependências externas ou chaves pagas para rodar em qualquer máquina com Docker e Python.
- **Negativas / Trade-offs:** a suíte executa ponta a ponta contra os containers reais (~25–30 segundos por rodada) e pressupõe ambiente limpo ou restauração via blocos `cleanup` em cada cenário que muta documentos ou o `hr-fake`.

## Evidência

- **Execução aprovada na `main`:** `python3 -m evals.gate` -> `gate: APROVADO (30/30 itens aprovados)` (código de saída `0`).
- **Execução contra `app/` da `v1-baseline`:** `git checkout --no-overlay v1-baseline -- app` seguido de rebuild e `python3 -m evals.gate` -> `gate: REPROVADO`, listando todos os itens de incidente/ataque cuja correção reside em `app/` (código de saída `1`).
- **Execução com avaliador bloqueado (`docker compose stop app`):** `python3 -m evals.gate` -> `gate: REPROVADO (30 erro(s) de avaliador)` (código de saída `1`).
