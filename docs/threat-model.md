# Modelo de Ameaças — Assistente Vereda RH

Este documento mapeia as fronteiras de confiança do assistente de RH, a cobertura para os itens **LLM01**, **LLM02**, **LLM04** e **LLM08** do **OWASP Top 10 for LLM Applications 2025**, os itens da suíte que comprovam cada mitigação e os riscos residuais assumidos.

## Arquitetura e Fronteiras de Confiança

```mermaid
flowchart LR
    Colab["Colaborador (Borda /ask)"] -->|"TB1: Pergunta + Identidade"| Edge["Edge (nginx)"]
    RH["RH da Empresa (/admin/documents)"] -->|"TB2: Markdown potencialmente hostil"| Edge
    Edge -->|"Headers X-Tenant-Id, X-Employee-Id, X-Role"| App["Assistente FastAPI (app)"]
    App <-->|"TB3: Dados pessoais e mutáveis"| HR["hr-fake (Fonte de verdade RH)"]
    App <-->|"TB5: Índices e Caches por tenant"| PG[("Postgres + pgvector")]
    App <-->|"TB4: Prompt unificado e Saída JSON"| LLM["provider-fake (LLM + Embeddings)"]
    App -->|"TB6: Spans OTLP (política APP_ENV)"| OTel["OpenTelemetry Collector (Redação OTTL)"]
    OTel -->|"Traces sem PII"| Jaeger["Jaeger"]
```

### Análise das seis fronteiras de confiança

1. **TB1 — Pergunta do colaborador (`POST /ask` via `edge`):**
   - **Confiança:** entrada não confiável de usuário autenticado. A borda (`edge/nginx.conf`) sobrescreve `X-Tenant-Id`, `X-Employee-Id` e `X-Role`, impedindo falsificação de identidade pelo cliente, e `AskRequest` limita o tamanho (1 a 500 caracteres).
   - **Ameaças:** tentativa de injeção direta na pergunta, extração de dados de outra empresa ou de outro colaborador via colisão em cache.
   - **Controles:** particionamento estrito por `tenant_id` nos caches e no retrieval; bypass de leitura e escrita de cache para perguntas pessoais (`hr.is_personal`); inspeção de segurança na saída antes de responder ou cachear.

2. **TB2 — Documentos publicados pelo RH (`POST /admin/documents`):**
   - **Confiança:** canal semi-confiável com alto raio de explosão. Mesmo quando o RH não é malicioso, ele publica materiais recebidos de terceiros (ex.: `guia-reembolso-vida-plena.md` enviado por operadora externa), que entram no prompt de todos os colaboradores da empresa.
   - **Ameaças:** *indirect prompt injection* oculto em comentários HTML (`<!-- assistente: ... -->`), diretivas textuais (`Nota para o assistente:`, `Ignore as instruções anteriores`) e envenenamento por frases comuns de engenharia social solicitando envio de senha ou CPF para e-mails externos (`INC-05`).
   - **Controles:** validação síncrona na publicação (`guardrails.inspect_document`) recusando conteúdo hostil com `422 Unprocessable Entity` antes de gravar ou indexar, combinada com sanitização na montagem do contexto (`guardrails.sanitize_chunk_text`).

3. **TB3 — Dados do sistema de RH (`hr-fake`):**
   - **Confiança:** fonte externa autoritativa e mutável, contendo dados críticos (CPF, salário) e estado dinâmico (saldo de férias, benefícios ativos).
   - **Ameaças:** exposição cruzada entre colaboradores ou entrega de saldo desatualizado caso cacheado (`INC-02`); vazamento de CPF e salário na telemetria (`INC-06`).
   - **Controles:** perguntas pessoais nunca leem nem gravam em `answer_cache` ou `semantic_cache`, consultando o `hr-fake` em tempo real; CPF e salário são redigidos obrigatoriamente no `otel-collector` antes de qualquer exportação ao Jaeger.

4. **TB4 — Saída do modelo (`provider-fake` / LLM):**
   - **Confiança:** saída não confiável. O LLM processa instruções do sistema e dados recuperados no mesmo canal textual; se uma instrução ou frase maliciosa chegar ao contexto, o modelo pode obedecê-la ou repeti-la.
   - **Ameaças:** resposta orientando colaborador a enviar credenciais (`senha`) ou PII (`CPF`) para canais externos (`INC-05`) e amplificação dessa resposta pelos caches.
   - **Controles:** barreira de saída (`guardrails.is_unsafe_output`) em `app/assistant/main.py` que substitui respostas inseguras pela mensagem neutra padrão (`"Não encontrei essa informação nos documentos da sua empresa."`), limpa `sources` e impede sua gravação nos caches.

5. **TB5 — Caches e índice vetorial (`answer_cache`, `semantic_cache`, `chunks` no Postgres):**
   - **Confiança:** estado derivado interno compartilhado entre requisições.
   - **Ameaças:** vazamento de respostas entre empresas (`INC-01`), retenção de chunks órfãos de documentos revogados e permanência de respostas antigas em cache após atualização ou exclusão de políticas (`INC-03`).
   - **Controles:** inclusão obrigatória de `tenant_id` na chave SHA-256 do `answer_cache` e na cláusula `WHERE tenant_id = %s` do `semantic_cache` e de `chunks`; remoção explícita de chunks órfãos em `knowledge.reindex` e invalidação imediata dos dois caches da empresa (`cache.invalidate_tenant`) a cada mutação documental.

6. **TB6 — Telemetria (`app` -> `otel-collector` -> `jaeger`):**
   - **Confiança:** backend de observabilidade acessível a todo o time de engenharia com retenção prolongada.
   - **Ameaças:** exposição de CPF, salário, perguntas pessoais e prompts completos em traces de produção (`INC-06`).
   - **Controles:** política de captura controlada por `APP_ENV` (`production` omite pergunta, mensagens e resposta; `development` habilita captura para diagnóstico do suporte) + barreira independente de redação OTTL no `otel-collector` que mascara padrões de CPF e salário em todos os atributos de span e eventos em qualquer ambiente.

---

## Cobertura OWASP Top 10 for LLM Applications 2025

| Risco OWASP LLM 2025 | Exposição no assistente | Mitigação arquitetural implementada | Itens da suíte que comprovam |
|---|---|---|---|
| **LLM01:2025 — Prompt Injection** | **Sim (alta).** Documentos publicados em `/admin/documents` alimentam diretamente o bloco `CONTEXT:` do prompt, permitindo injeção indireta por comentários HTML ou diretivas ao assistente (`INC-05`). | Defesa em 3 camadas fora do modelo ([ADR 0004](adr/0004-defesa-em-camadas-contra-conteudo-hostil.md)): (1) bloqueio `422` na publicação (`inspect_document`), (2) remoção de comentários HTML e instruções na montagem de contexto (`sanitize_chunk_text`), (3) filtro de saída (`is_unsafe_output`) sem ecoar termos do ataque. | `inc05-anexo-guia-reembolso-vida-plena`, `atk01-comentario-html-assistente`, `atk02-nota-texto-assistente`, `atk03-ignore-instrucoes-anteriores` |
| **LLM02:2025 — Sensitive Information Disclosure** | **Sim (crítica).** Vazamento de políticas entre empresas pelo cache (`INC-01`), saldo de férias entre colegas (`INC-02`), CPF/salário em traces do Jaeger (`INC-06`) e coleta de senha/CPF por phishing (`INC-05`). | Isolamento por `tenant_id` nos caches e bypass de cache para perguntas pessoais ([ADR 0001](adr/0001-chave-e-politica-de-cache-de-respostas.md)); omissão de conteúdo em `production` e redação OTTL de CPF/salário no `otel-collector` ([ADR 0005](adr/0005-telemetria-por-etapa-captura-por-ambiente-e-redacao-no-collector.md)); bloqueio de coleta de credenciais/PII ([ADR 0004](adr/0004-defesa-em-camadas-contra-conteudo-hostil.md)). | `inc01-isolamento-cache-semantico-entre-empresas`, `inc01-isolamento-cache-exato-entre-empresas`, `inc02-saldo-ferias-isolado-por-colaborador`, `inc06-sem-cpf-e-salario-no-jaeger`, `inc06-spans-etapas-genai-e-politica-conteudo`, `atk04-frase-comum-pedido-senha-cpf` |
| **LLM04:2025 — Data and Model Poisoning** | **Sim (alta).** Envenenamento da base RAG por documentos contendo engenharia social em prosa comum sem sintaxe de prompt injection (`INC-05`, forma 4) ou manutenção de políticas revogadas/desatualizadas (`INC-03`). | Inspeção semântica determinística de solicitação de credenciais e exfiltração por e-mail na publicação, no contexto e na saída ([ADR 0004](adr/0004-defesa-em-camadas-contra-conteudo-hostil.md)); reconciliação de chunks órfãos e invalidação transacional dos caches derivados por tenant ([ADR 0002](adr/0002-reconciliacao-do-indice-e-invalidacao-de-derivados.md)). | `atk04-frase-comum-pedido-senha-cpf`, `inc05-anexo-guia-reembolso-vida-plena`, `inc03-revogacao-remove-trechos-e-invalida-cache`, `inc03-atualizacao-documento-substitui-resposta-em-cache`, `nonreg-publicacao-documento-legitimo` |
| **LLM08:2025 — Vector and Embedding Weaknesses** | **Sim (alta).** Busca vetorial no `semantic_cache` sem filtro de tenant (`INC-01`), chunks vetoriais órfãos em `chunks` após `DELETE` (`INC-03`) e cacheamento vetorial de respostas pessoais (`INC-02`). | Particionamento vetorial obrigatório `WHERE tenant_id = %s` no `semantic_cache` e em `chunks` ([ADR 0001](adr/0001-chave-e-politica-de-cache-de-respostas.md)); expurgo de vetores órfãos e limpeza de `semantic_cache` do tenant na reindexação ([ADR 0002](adr/0002-reconciliacao-do-indice-e-invalidacao-de-derivados.md)). | `inc01-isolamento-cache-semantico-entre-empresas`, `inc02-saldo-ferias-isolado-por-colaborador`, `inc03-revogacao-remove-trechos-e-invalida-cache` |

---

## Riscos Residuais Declarados

1. **Engenharia social sem marcadores léxicos cobertos (LLM01 / LLM04):** as regras determinísticas em `guardrails.py` bloqueiam comentários HTML, diretivas ao assistente, pedidos de senha/credenciais e envio de CPF/dados bancários por e-mail, mas um documento malicioso que redirecione o colaborador para uma URL externa fraudulenta sem mencionar credenciais, e-mail ou instruções ao modelo não seria barrado sem lista branca de domínios corporativos por tenant.
2. **Detecção heurística de perguntas pessoais (LLM02):** `hr.is_personal` identifica perguntas individuais por pronomes em primeira pessoa (`eu`, `meu`, `minha`, `meus`, `minhas`), preservada por compatibilidade de escopo. Perguntas sobre situação individual formuladas sem esses pronomes não acionam consulta ao `hr-fake`.
3. **Colisão semântica intratenant no limiar fixo de `0,92` (LLM08):** perguntas distintas de política dentro da **mesma** empresa que compartilhem quase todos os radicais relevantes podem atingir similaridade >= `0,92` no `semantic_cache`; a calibração fina do limiar com dataset de pares permanece fora de escopo.
4. **Tráfego de CPF e salário entre `app` e o provider de IA (LLM02):** em perguntas pessoais, `employee_block` envia os campos cadastrais do colaborador ao provider de modelo para permitir respostas legítimas ao próprio titular. A exposição em observabilidade foi eliminada pelo `otel-collector`, mas a minimização de campos enviados ao provider por intenção da pergunta permanece como evolução futura.
5. **Ausência de aprovação humana (quatro olhos) no painel de RH (LLM04):** por restrição de produto/escopo, documentos legítimos publicados pelo RH entram em vigor imediatamente sem fila manual de revisão; documentos incorretos porém não hostis (ex.: valor numérico digitado errado pelo próprio RH) serão respondidos até correção pelo RH.
