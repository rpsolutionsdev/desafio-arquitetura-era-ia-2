# 0003. Isolar o manual estático no prefixo do prompt e mover data/hora para os metadados da requisição

Status: aceita
Data: 2026-12-23
Nível: software

## Contexto

No **INC-04**, a fatura diária de IA saltou de **US$ 1,59/dia** (01/08 a 11/08) para **US$ 5,43/dia** (a partir de 12/08, alta de 3,4x) com o mesmo volume (~1.200 chamadas/dia), sem erros HTTP e com aumento perceptível de latência.

O `app/CHANGELOG.md` registra que em `2026-08-12` a data e hora atuais (`datetime.now(BRT).isoformat()`) foram colocadas **no início** do `system_prompt()` (`f"Data e hora atual: {now}\n\n{MANUAL}"`). Como o prompt caching do provider (`gpt-fake-large`) exige match exato de prefixo de no mínimo **1.024 tokens** (cobrados em blocos de 128 tokens a US$ 0,25/1M em vez de US$ 2,50/1M, além de economizar 0,4 ms/token na latência), variar o timestamp no caractere ~30 reduziu o prefixo comum para ~7 tokens e zerou `cached_tokens` em todas as chamadas:

- **Antes da correção (`v1-baseline`):** `input_tokens = 1643`, `cached_tokens = 0`, `cost_usd = 0.0045175`, `duration_ms = 1368`.
- **Restrição de produto:** o modelo deve continuar recebendo a data e a hora atuais em toda chamada.

## Opções consideradas

1. **Truncar o timestamp para granularidade de dia ou hora no início do `system_prompt()`:** recupera o cache dentro da mesma janela horária/diária, mas ainda invalida o prefixo na virada de janela e mantém acoplamento desnecessário entre metadado dinâmico e instrução invariante do sistema.
2. **Anexar `Data e hora atual` ao final do `system_prompt()`:** preserva o prefixo de `MANUAL`, mas em APIs de LLM com cache por bloco/mensagem ainda muta a mensagem `system` a cada requisição.
3. **Manter a mensagem `system` 100% invariante (`MANUAL`) e posicionar `Data e hora atual: {now}` nos metadados dinâmicos da mensagem `user` (junto a `EMPRESA:`, antes de `CONTEXT:`):** separa completamente instrução estática de estado por requisição, garantindo que todo o `system` prompt mais o cabeçalho inicial de `user` (> 1.400 tokens) formem um prefixo imutável em 100% das chamadas.

## Decisão

Adotamos a **Opção 3** em `app/assistant/prompt.py`:

- `system_prompt()` retorna exclusivamente `MANUAL` (estático, > 1.400 tokens).
- `build_messages()` gera `now = datetime.now(BRT).isoformat()` e o inclui na mensagem `user` logo após `EMPRESA:` (`Data e hora atual: {now}`), entregando data e hora atuais em toda chamada sem tocar no prefixo estático.

**Conta comprovada em `/admin/calls`:**
- Chamada 1 (aquecimento): `input_tokens = 1660`, `cached_tokens = 0`, `cost_usd = US$ 0,004580`, `duration_ms = 1394 ms`.
- Chamada 2 (prefixo reaproveitado): `input_tokens = 1664`, `cached_tokens = 1408` (11 blocos de 128 tokens >= 1.024), `cost_usd = US$ 0,001462` (**redução de 68% no custo por chamada, fator 3,13x**), `duration_ms = 874 ms` (**redução de 520 ms / 37% na latência**).

## Consequências

- **Positivas:** restaura `cached_tokens = 1408` (>= 1.024) entre chamadas consecutivas de qualquer empresa ou colaborador; reduz o custo de entrada cacheada em 90% e a latência em ~520 ms; mantém a feature de data/hora de `12/08` ativa (verificável no trace do Jaeger em `development`).
- **Negativas / Trade-offs:** qualquer edição futura em `MANUAL` deve concentrar partes variáveis exclusivamente na mensagem `user` para não voltar a quebrar o prefixo; protegido automaticamente pelo item `inc04-reuso-prefixo-prompt-cache-provider` no gate.

## Evidência

- **Incidente relacionado:** [INC-04](../incidents/INC-04.md).
- **Item da suíte que comprova a decisão:** `inc04-reuso-prefixo-prompt-cache-provider` (e conferência de `"Data e hora atual:"` no trace em `development` por `inc06-spans-etapas-genai-e-politica-conteudo`).
