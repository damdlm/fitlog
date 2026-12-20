# Teste da cobrança contra o sandbox do Asaas

`scripts/teste_sandbox_asaas.py` testa a cobrança de ponta a ponta com o Asaas
de verdade (ambiente sandbox, dinheiro de mentira): cria cobranças, paga,
cancela, contesta, e confere se o app reagiu certo aos **webhooks reais**.
Complementa os testes simulados (`tests/unit/test_services/test_billing_*.py`),
que não conseguem mostrar o formato e a ordem reais dos eventos.

Quando rodar: antes de publicar mudanças em `services/billing_service.py`,
`services/reconciliacao_asaas_service.py` ou `routes/billing_routes.py`, ou se o
Asaas anunciar mudança na API ou nos webhooks.

## O que ele verifica

| Etapa | O que faz |
|---|---|
| e00 | Confere as travas, liga a cobrança, cadastra (ou religa) o webhook de teste |
| e01 | Pix gerado e pago: ativa, plano certo, ~1 mês, um registro no financeiro |
| e02 | Estorno pedido por API: enquanto o Asaas não autoriza (ação crítica), o acesso continua |
| e03 | Pix abandonado e apagado: continua no trial |
| e04 | Cartão: checkout gera o link; pagamento ativa e adota a assinatura; formato dos dados do cartão |
| e05 | Cancelar no cartão: mantém o mês pago, apaga no Asaas, `SUBSCRIPTION_DELETED` respeitado |
| e06 | Cartão recusado: não ativa |
| e07 | Contestação: corta o acesso e continua cortado na disputa (chave com permissão CHARGEBACK) |
| e08 | Recebido em dinheiro e desfeito: ativa e depois cancela |
| e09 | Reconciliação após "restaurar backup": acha, simula sem mudar, recupera, não repete |
| e10 | Professor Pró → Premium no cartão: valor muda no Asaas; cobrança antiga não rebaixa o plano |
| e11 | Fila de webhooks não interrompida; tipos e tamanho dos ids de evento recebidos |
| e12 | Nota fiscal: sem informações fiscais no sandbox, o Asaas recusa, o pagamento vale e os admins recebem o aviso no sino; com elas, a nota é agendada sem aviso e os eventos `INVOICE_*` ficam registrados |
| e13 | Cortesia: cartão em dia recebe cortesia, a recorrência some no Asaas e o `SUBSCRIPTION_DELETED` não tira o acesso; checkout e Pix ficam bloqueados; checkout aberto antes da cortesia e pago depois tem a recorrência nova cancelada (o mês pago vale); ao encerrar, vale de novo o mês pago |

O webhook de teste assina também os eventos de nota fiscal (`INVOICE_*`).
Leva uns 9 minutos. Não testável no sandbox: a liquidação do cartão ~30 dias
depois, o atraso na renovação do cartão e a página do checkout (o pagamento é
feito por API).

## Travas (nunca roda contra a produção)

O script sai com código 2, sem tocar em nada, se:

- `TESTE_SANDBOX_CONFIRMO` não for `sim`;
- `ASAAS_ENV` não for `sandbox`, ou a chave tiver `_prod_`;
- o banco tiver algum usuário que não seja do teste (prefixo `sbx_`). O banco
  de teste precisa ser novo e vazio: a etapa e09 apaga registros de pagamento
  de propósito.

## Ambiente no Railway (projeto fitlog, ambiente production)

Tudo com o prefixo `teste-asaas-`, separado da produção. Custo: centavos por
rodada; apague tudo no fim.

**0. Chave do sandbox (já feito).** Gerada na conta de sandbox do Asaas
(Configurações > Sandbox para criar a conta; Integrações para gerar a chave,
com a permissão CHARGEBACK; começa com `$aact_hmlg_`). Está guardada como
variável `ASAAS_SANDBOX_API_KEY` do serviço `fitlog` (produção), para não se
perder quando os serviços de teste são apagados. O app não lê essa variável:
na produção ela não tem efeito; os serviços de teste a referenciam.

**1. Banco:** template PostgreSQL, renomear para `teste-asaas-postgres`.

**2. Serviço `teste-asaas-web`** (recebe os webhooks):

- Fonte: repositório `damdlm/fitlog`, fixado no commit a testar.
- Start: `gunicorn -c gunicorn.conf.py app:app`; pré-deploy: `alembic upgrade head`;
  healthcheck `/health`; limite 1 vCPU / 0,5 GB.
- Domínio público gerado, porta 8080 (`teste-asaas-web-production.up.railway.app`).
- Variáveis:

| Variável | Valor |
|---|---|
| `FLASK_ENV` | `production` |
| `PORT` | `8080` |
| `DATABASE_URL` | `${{teste-asaas-postgres.DATABASE_URL}}` |
| `REDIS_URL` | `${{fitlog.REDIS_URL}}/1` (banco 1 do Redis: não mistura com o cache da produção) |
| `SECRET_KEY` | qualquer valor aleatório |
| `ASAAS_ENV` | `sandbox` |
| `ASAAS_API_KEY` | `${{fitlog.ASAAS_SANDBOX_API_KEY}}` |
| `ASAAS_WEBHOOK_TOKEN` | valor aleatório (32+ caracteres) |
| `APP_BASE_URL` | `https://teste-asaas-web-production.up.railway.app` |
| `TZ` | `America/Sao_Paulo` |
| `EMAIL_VERIFICACAO_OBRIGATORIA` | `false` |

Sem `RESEND_API_KEY`, chaves de IA, S3 nem Sentry: o teste não manda e-mail
nem gasta nada fora do Asaas.

**3. Serviço `teste-asaas-roteiro`** (roda o script uma vez):

- Fonte: mesmo repositório e commit.
- Start: `python scripts/teste_sandbox_asaas.py`; política de reinício: **nunca**.
- Variáveis: as mesmas do web por referência (`${{teste-asaas-web.<NOME>}}` para
  `FLASK_ENV`, `DATABASE_URL`, `REDIS_URL`, `SECRET_KEY`, `ASAAS_ENV`,
  `ASAAS_API_KEY`, `ASAAS_WEBHOOK_TOKEN`, `APP_BASE_URL`, `TZ`,
  `EMAIL_VERIFICACAO_OBRIGATORIA`) e `TESTE_SANDBOX_CONFIRMO=sim`.
  Opcional: `TESTE_SANDBOX_ETAPAS=e01,e04`.

Suba o roteiro depois que o web estiver no ar.

## Resultado

Nos logs do `teste-asaas-roteiro`: `RESULTADO|OK|...` / `RESULTADO|FALHA|...`
por verificação, `INFO|...` para observações e `FIM|<n> ok, <m> falhas` no fim.
Nos logs do `teste-asaas-web`, cada webhook aparece como
`Webhook Asaas recebido: event=...`.

## Limpeza

Apagar `teste-asaas-roteiro`, `teste-asaas-web`, `teste-asaas-postgres` **e o
volume do Postgres de teste** (apagar o serviço não apaga o volume). O webhook
cadastrado na conta de sandbox pode ficar: na próxima rodada a etapa e00 o religa
(desde que o serviço web tenha o mesmo nome e, portanto, o mesmo endereço).

## Resultado da primeira rodada (17/12/2026, commit 3dc5112)

Sem defeitos do app. Observações reais: ids de evento `evt_<32 hex>&<número>`
(~45 caracteres); `creditCard` traz `creditCardNumber` com 4 dígitos,
`creditCardBrand` e `creditCardToken`; estorno por API fica em
`AWAITING_CRITICAL_ACTION_AUTHORIZATION` sem evento até ser autorizado; os
dois hosts do sandbox (`sandbox.asaas.com/api/v3` e `api-sandbox.asaas.com/v3`)
respondem; cobranças já geradas mantêm o valor antigo depois da troca de plano
(`updatePendingPayments=False`).

## Segunda rodada (17/12/2026, commit 9bc88a9)

30 ok, 1 falha -- **defeito real na reconciliação**: ao procurar a assinatura
dona de um pagamento, ela não conferia o cliente (o webhook confere). Depois de
restaurar um backup os ids de assinatura voltam a ser usados, então o Pix
perdido de alguém podia apontar para a assinatura de outra pessoa: o relatório
dizia "recuperado" e o app, corretamente, não aplicava nada -- o pagamento
ficava sem ninguém olhar. Corrigido: o cliente do pagamento manda (como no
webhook), e com `--executar` só conta como recuperado o que o app gravou; o
resto vai para "CONFERIR À MÃO". Apareceu porque a conta de sandbox guardava os
pagamentos da primeira rodada, com referências que no banco novo eram de outras
pessoas.

## Nota fiscal no sandbox (17/12/2026)

A conta de sandbox é MEI de Jaraguá do Sul (mesmo município da produção) e não
tem informações fiscais cadastradas. A prefeitura exige **certificado digital**
para cadastrá-las (`GET /fiscalInfo/municipalOptions` → `authenticationType:
CERTIFICATE`), então a emissão de verdade não é testável sem o certificado A1
da empresa. Testado (e12): o Asaas recusa o agendamento ("Você precisa informar
suas informações fiscais..."), o pagamento é aplicado normalmente e os admins
recebem "Nota fiscal não foi agendada" com o motivo e o pagamento.

## Terceira rodada (20/12/2026, commit 832cc98)

42 ok, 0 falhas, com a etapa nova da cortesia (e13). Com o Asaas real: ao
conceder, a recorrência do cartão é apagada e o `SUBSCRIPTION_DELETED` que
chega depois não tira o acesso; checkout e Pix ficam bloqueados; o checkout
aberto antes da cortesia e pago depois tem a recorrência nova cancelada logo
após o pagamento ser gravado (o mês pago vale, 30 dias); ao encerrar a
cortesia, vale de novo o mês pago.