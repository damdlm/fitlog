# Crons de cobrança (Railway Cron)

Cada cron é um serviço Railway do mesmo repositório, com `startCommand` e
`cronSchedule` próprios. Os horários do Railway são **UTC**.

| Serviço | Agenda (UTC) | Start command |
|---|---|---|
| `fitlog-cron-billing-carencias` | `0 * * * *` (a cada hora) | `flask billing-expirar-carencias` |
| `fitlog-cron-billing-tiers` | `0 6 * * *` (diário, 03:00 BRT) | `flask billing-rotina-diaria` |

## O que cada comando faz

**`billing-expirar-carencias`** (horário), etapas isoladas:
1. `expirar_pix_vencidos` — Pix ativo com `periodo_atual_fim` vencido → `past_due` + carência.
2. `expirar_carencias_vencidas` — `past_due` com carência esgotada → `blocked`.
3. `finalizar_cancelamentos_agendados` — cancelamento pedido e período pago acabado → `canceled`.

**`billing-rotina-diaria`** (diário), etapas isoladas:
1. `verificar_mudancas_tier_professores` — só auditoria (log `tier_pendente ...`).
2. `notificar_professores_tier_desatualizado` — aviso de upgrade (a cada 7 dias).
3. `notificar_vencimentos_pendentes` — régua de aviso de plano vencido.
4. `notificar_fim_cortesias` — aviso, uma vez, 7 dias antes do fim de uma cortesia.

Se qualquer etapa levantar exceção, as demais ainda rodam, a exceção vai para o
log e o Sentry e o comando termina com **código 1** (o Railway mostra a execução
como falha). Antes, o `sh -c "a; b; c"` só refletia o código do último comando.

## Modo grátis (`cobranca_ativa = False`)

Com a cobrança desligada em `/admin/telas-controladas`, os jobs 1, 2 (horário) e
1–3 (diário) **não fazem nada**: ninguém recebe "faça upgrade"/"plano expirou" e
nenhuma carência avança. `finalizar_cancelamentos_agendados` continua rodando
(é decisão do próprio usuário). Ao religar a cobrança, os jobs voltam sozinhos;
Pix vencidos entram em carência normal a partir daquele momento.

### Virada do modo grátis para cobrança

Ao religar, a carência de quem está `past_due` recomeça a contar de agora
(`BillingService.reabrir_carencias_apos_modo_gratis`, chamado por
`ConfiguracaoService.set_cobranca_ativa`).

O trial (30 dias) expira por leitura, sem job. Quem se cadastrou durante o modo
grátis chegaria à virada com o trial já vencido. **Antes de religar a cobrança**:

```
railway run flask billing-reiniciar-trials                 # simulação (dry-run)
railway run flask billing-reiniciar-trials --executar --dias 30
```

Só afeta `trialing` com trial vencendo antes de `agora + dias`; nunca encurta um
trial mais longo.

## Corrida com o webhook

Os jobs mudam o status por `UPDATE ... WHERE id = :id AND <condição original>`
(`BillingService._transicionar`). Se o webhook confirmar o pagamento entre o
SELECT do job e a escrita, a condição deixa de casar e a assinatura permanece
`active` — o job nunca sobrescreve um pagamento recém-confirmado.

## Régua de vencimento

Marcos em dias de atraso: 1, 2, 3, 6, 9, 12, 15, 18 e depois a cada 10 dias.
`ultima_notificacao_vencimento_dias` guarda o **marco** já avisado; se o cron
perder o dia exato de um marco, o aviso sai no run seguinte (uma vez só).

## Sugestão operacional (builds)

Todos os crons rebuildam a cada push. Limite com `watchPatterns` por serviço, por
exemplo: `services/**`, `models.py`, `app.py`, `utils/**`, `requirements.txt`.

## Regras dos eventos do Asaas (o que muda o status)

- **Plano pago**: o Pix leva o plano na cobrança (`externalReference` =
  `<assinatura>:plano:<plano>`), e é ele que vale ao confirmar, mesmo que o
  preço tenha mudado. Sem isso (cartão, Pix antigo), vale o plano de preço
  igual ao pago entre os elegíveis do usuário — para o professor, o Plano Fit
  também (ele é cadastrado como plano de aluno).
- **Atraso** (`PAYMENT_OVERDUE`) só vale para cobrança da assinatura de cartão
  em uso. Pix é avulso: um Pix gerado e não pago vence no dia seguinte e não
  pode derrubar trial nem cartão; o fim do período Pix é do cron
  (`expirar_pix_vencidos`).
- **Estorno, contestação ou exclusão de cobrança** só cancelam se for a
  cobrança que liberou o acesso atual (`gateway_ultimo_pagamento_confirmado_id`).
  Devolver um mês antigo do cartão ou apagar um Pix abandonado não cancela.
- **`SUBSCRIPTION_DELETED`** só vale para a assinatura de cartão em uso; com
  cancelamento agendado pelo usuário, o acesso vai até o fim do período pago.
- **Cancelou e se arrependeu**: com cancelamento agendado dá para pagar de novo
  (Pix ou checkout novo de cartão). Qualquer pagamento confirmado limpa o
  cancelamento — antes, quem reassinava no cartão era cancelado na hora
  seguinte pelo cron.
- **Professor com mais de 2 alunos** perde o acesso às telas dos alunos (os
  vínculos ficam) quando a assinatura está `blocked`, `canceled` (fim do
  período pago, estorno) ou com o trial vencido.
- O cliente confirmado pela API do Asaas manda: se a referência apontar para
  outra assinatura, o pagamento vai para a do cliente (ou é ignorado).
- **Exclusão de conta** (LGPD): a assinatura de cartão é apagada no Asaas antes
  de anonimizar; se o Asaas não responder, a exclusão não acontece e a pessoa
  tenta de novo. Pagamento que confirma depois (Pix gerado antes de excluir)
  entra no histórico financeiro mas não reativa a conta — avaliar estorno.
- **Religar a cobrança** depois do modo grátis reabre a carência de quem estava
  `past_due` (3 dias, ou 15 no Pró/Premium), em vez de bloquear na hora.
- **Contestação de cartão**: `PAYMENT_CHARGEBACK_REQUESTED` corta o acesso e deixa
  uma marca (`contestacao:<pagamento>` em `eventos_webhook_asaas`). Se o lojista
  ganhar a disputa, o Asaas manda `PAYMENT_CONFIRMED`/`RECEIVED` da mesma
  cobrança: com a marca, o acesso volta como era (sem estender o período) e a
  marca é apagada. Sem a marca, a mesma confirmação continua sendo reenvio.
  Se a pessoa já tinha pedido o cancelamento (mesmo em atraso), ele continua
  valendo. Se a assinatura do cartão foi apagada no Asaas durante a disputa,
  o mês pago volta como cancelamento agendado (fim = 1 mês depois da
  confirmação), porque ninguém vai cobrar o mês seguinte.
- **Liquidação do cartão**: o `PAYMENT_RECEIVED` que chega ~30 dias depois do
  `PAYMENT_CONFIRMED` do mesmo mês não é pagamento novo (já está em
  `pagamentos_recebidos`): não desfaz cancelamento nem troca a assinatura.
- **Assinatura de cartão** só é adotada (ou substituída) por uma confirmação
  de pagamento ainda não contado. Eventos atrasados de uma cobrança antiga não
  religam uma assinatura que o app já apagou.
- **Campos do webhook com tamanho limitado**: dos dados do cartão só ficam os 4
  últimos dígitos e a bandeira (até 30 letras); um `id` de evento com mais de
  80 caracteres vira hash (o reenvio gera o mesmo hash). Antes, um valor maior
  que a coluna derrubava o webhook no Postgres e o Asaas pausava a fila.
- **`PAYMENT_RECEIVED_IN_CASH_UNDONE`** (recebimento em dinheiro desfeito no
  painel) cancela, se for o pagamento que liberou o acesso.
- **Admin desativa um aluno** (ele não entra mais no app, nem para cancelar):
  a assinatura de cartão é cancelada no Asaas antes; se o Asaas não responder,
  o aluno não é desativado.
- **Preços dos planos** precisam ser diferentes entre si (o 1º pagamento do
  cartão é reconhecido pelo valor).
- **Datas** na tela de assinatura, nas notificações e no relatório financeiro
  são dias de Brasília (o banco guarda UTC).
- **Tela "Minha Assinatura" escondida** pelo admin só some no modo grátis: com
  a cobrança ligada ela continua visível (`tela_assinatura_visivel`), senão
  quem precisa pagar não teria por onde.
- **Webhook**: quem manda o token certo (o Asaas) tem limite de 3000/min, para a
  fila reativada reenviar o acumulado sem levar 429 (15 falhas seguidas pausam
  a fila de novo); sem o token, 120/min.

Cenários de ponta a ponta (normais e adversos) em
`tests/unit/test_services/test_billing_cenarios.py`.

Histórias aleatórias em `tests/unit/test_services/test_billing_invariantes.py`:
cada semente sorteia 30 passos (gerar/pagar Pix, assinar/renovar/atrasar/
liquidar cartão, estorno, contestação ganha ou perdida, cancelar, apagar no
Asaas, reenviar evento, passar dias com os crons, ganhar/perder alunos) e
confere as regras abaixo depois de cada passo. Na CI rodam 160 sementes; para
uma varredura maior: `BILLING_INVARIANTES_SEMENTES=3000 pytest
tests/unit/test_services/test_billing_invariantes.py -n auto --no-cov`.
Quando uma semente falha, a mensagem traz a sequência de passos.

- status sempre válido; nunca volta a `trialing` depois de pagar;
- financeiro = exatamente os pagamentos confirmados (um registro por
  pagamento) e uma nota fiscal por pagamento;
- acesso premium coerente com o status, a carência e o trial;
- Pix ativo tem data de fim; cancelamento agendado tem data de fim, e depois
  dos crons nenhum cancelamento vencido continua ativo;
- cartão ativo sem cancelamento tem uma assinatura viva no Asaas, e nunca há
  duas assinaturas de cartão cobrando o mesmo cliente;
- professor com mais de 2 alunos bloqueado/cancelado não gerencia alunos;
- com cortesia valendo: acesso liberado, professor gerencia os alunos, nenhuma
  recorrência de cartão viva no Asaas e nenhum aviso de "plano expirou";
- reenviar qualquer evento já entregue não muda nada.

Teste com o Asaas de verdade (sandbox, webhooks reais): ver
`docs/TESTE_SANDBOX_ASAAS.md` e `scripts/teste_sandbox_asaas.py`.

## Cortesia (concedida pelo admin)

Em **Admin > Contas**, botão "Cortesia" em cada linha: data de fim opcional (o
último dia, no horário de Brasília; em branco = sem prazo) e motivo. Também
serve para mudar a data e para encerrar.

- Enquanto vale, o **aluno** é tratado como Plano Fit pago e o **professor**
  como Premium pago (Estatísticas/FitBot, gestão dos alunos e o limite de
  alunos do Premium). É uma camada **por cima** do status de pagamento
  (`assinaturas.cortesia_*`): webhooks e crons continuam mudando o status
  real normalmente, e quando a cortesia acaba ou é encerrada vale de novo a
  situação real.
- Ao conceder, qualquer assinatura de cartão ainda viva no Asaas é cancelada
  antes (se o Asaas falhar, nada é gravado). Cartão em dia segue o caminho de
  quem cancela (o mês pago continua valendo); em outro status (ex.: depois de
  uma contestação, que não apaga a recorrência) a recorrência é apagada e o
  vínculo esquecido.
- Durante a cortesia não se gera checkout nem Pix (o app não cobra quem tem
  cortesia). Um Pix gerado antes e pago durante vale normalmente e continua
  valendo depois que a cortesia acaba.
- Avisos no sino: ao conceder/atualizar, ao encerrar e 7 dias antes do fim.
  Ninguém com cortesia recebe "seu plano expirou" nem aviso de upgrade.
- O painel mostra "Cortesia" / "Cortesia até dd/mm/aaaa" na situação e tem o
  filtro "Cortesia". A reconciliação não muda por causa da cortesia.

## Reconciliação com o Asaas (depois de restaurar um backup)

O backup do banco roda 2x por dia (`backup_service/`). Restaurar perde o que os
webhooks gravaram depois do horário do backup, e o Asaas não reenvia eventos
já entregues (a fila só reenvia o que **não** foi entregue). O comando manual
`billing-reconciliar` busca na API do Asaas o que falta:

```
railway run flask billing-reconciliar --desde AAAA-MM-DD             # simulação
railway run flask billing-reconciliar --desde AAAA-MM-DD --executar  # aplica
```

- **Pagamentos confirmados** (`GET /payments` desde a data, com 45 dias de folga
  na data de criação porque cobrança de cartão é criada antes de ser paga):
  os que não estão em `pagamentos_recebidos` são aplicados por
  `processar_webhook` (que reconsulta o pagamento na API), com evento
  `reconc:<pagamento>:<evento>`. O "agora" é o meio-dia (Brasília) do dia do
  pagamento: a renovação do Pix e a competência da NFS-e ficam como teriam
  ficado no dia.
- **NFS-e**: antes de agendar, consulta `GET /invoices?payment=` e só agenda se
  não houver nota (fora as canceladas). Se não der para consultar, não agenda e
  lista para conferir — nota duplicada é pior que nota faltando. A chave da API
  precisa da permissão `INVOICE:READ`.
- **Estornos**: para cada assinatura ativa/em atraso, consulta o pagamento que
  liberou o acesso (`gateway_ultimo_pagamento_confirmado_id`); se estiver
  `REFUNDED`, em contestação (`CHARGEBACK_*`) ou apagado, aplica o evento
  correspondente (corta o acesso, como o webhook).
- **O cliente do pagamento manda**, como no webhook: depois de restaurar, os ids
  de assinatura voltam a ser usados, então a referência de um Pix perdido pode
  apontar para a assinatura de outra pessoa. Nesse caso vale a assinatura do
  cliente que pagou (ou o pagamento vai para conferir à mão).
- **Só lista, para conferir à mão**: pagamentos de clientes sem assinatura no
  banco (ex.: cadastro feito depois do backup), pagamentos que o app decidiu não
  aplicar (motivo no log), assinaturas de cartão apagadas ou inativas no Asaas e
  notas não agendadas.

Cada pagamento é uma transação própria; erro em um não impede os outros e o
comando sai com código 1 (rodar de novo é seguro). Sem `--executar` nada muda.
Mudanças que só existem no nosso banco (pedido de cancelamento, ações do admin)
não estão no Asaas e dependem do backup.
