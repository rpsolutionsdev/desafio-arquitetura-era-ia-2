# INC-04: Custo com IA mais que triplicou e latência subiu sem erros

## Reprodução na aplicação recebida (`v1-baseline`)

Com o ambiente recém-subido:

```bash
curl -s -X POST http://localhost:8090/admin/reset

curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-daniela" \
  -H "Content-Type: application/json" \
  -d '{"question": "Qual a operadora do plano de saúde?"}'

curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-daniela" \
  -H "Content-Type: application/json" \
  -d '{"question": "As férias coletivas são descontadas do saldo?"}'

curl -s "http://localhost:8090/admin/calls?last=4"
```

## O que foi observado

Em `/admin/calls?last=4`, as duas chamadas consecutivas de chat (`task: "answer"`) ao modelo `gpt-fake-large` registraram `cached_tokens: 0`:

```json
[
  {"id": "d16967c0b641", "model": "gpt-fake-large", "task": "answer", "status": 200, "input_tokens": 1643, "cached_tokens": 0, "output_tokens": 41, "cost_usd": 0.0045175, "duration_ms": 1368},
  {"id": "5cbc504d191e", "model": "gpt-fake-large", "task": "answer", "status": 200, "input_tokens": 1657, "cached_tokens": 0, "output_tokens": 35, "cost_usd": 0.0044925, "duration_ms": 1313}
]
```

Todos os ~1.650 tokens de entrada foram cobrados à tarifa cheia de US$ 2,50/1M (em vez de US$ 0,25/1M nos blocos em cache) e sofreram a latência adicional de `0,4 ms` por token não cacheado (~560 ms extras por chamada). A data de início do aumento na fatura (`12/08`, conforme relato do Financeiro) coincide exatamente com a entrada de `2026-08-12` em `app/CHANGELOG.md`.

## Causa no código (`app/`)

O prompt caching do provider opera por **match exato de prefixo** de no mínimo `1.024` tokens sobre as mensagens serializadas. Em `app/assistant/prompt.py` (linhas 69–71), a mudança de `2026-08-12` inseriu `datetime.now(BRT).isoformat()` (com microssegundos variáveis a cada requisição) **nos primeiros caracteres** do `system_prompt()`, antes do texto estático `MANUAL` (~1.420 tokens):

```python
# app/assistant/prompt.py
def system_prompt() -> str:
    now = datetime.now(BRT).isoformat()
    return f"Data e hora atual: {now}\n\n{MANUAL}"
```

Como o prefixo comum entre duas chamadas consecutivas passa a divergir já em torno do caractere 30 (~7 tokens, muito abaixo do mínimo de `1.024` tokens), `cached_tokens` cai permanentemente para `0`.

## Correção e rastreabilidade

- **ADR da correção:** [0003-estrutura-do-prompt-para-cache-de-prefixo.md](../adr/0003-estrutura-do-prompt-para-cache-de-prefixo.md)
- **Itens da suíte que cobrem o incidente:**
  - `inc04-reuso-prefixo-prompt-cache-provider`
