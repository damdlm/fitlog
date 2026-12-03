"""Compartilhar treino (nov/2026): o resumo do treino já gerava a imagem
(Compartilhar, Baixar, WhatsApp). Agora também:

- a imagem é a mesma arte das estatísticas e do calendário (dez/2026):
  carrossel com os temas Light, Tech e Rock (abre no último usado; na
  primeira vez, no Light), gerada
  pelo FitLogShare (POST /compartilhar/arte/treino);
- "Copiar texto do treino", pronto para colar no WhatsApp (também usado
  no link do WhatsApp quando o celular não compartilha arquivo);
- marca "Recorde" no exercício cuja carga passou do maior já registrado
  (data-recorde-carga, calculado antes do treino);
- leitura das séries individuais (modo série a série): carga máxima,
  faixa de repetições e volume somado série por série.
"""
import re

from tests.integration.test_routes.test_valor_suspeito import (
    _criar_exercicio_base, _criar_usuario, _criar_versao_com_treino, _registro,
)
from models import db, VersaoExercicio


def _html(client, app, username):
    with app.app_context():
        user = _criar_usuario(username)
        base = _criar_exercicio_base(f'Supino {username}')
        v, tv = _criar_versao_com_treino(user.id)
        db.session.add(VersaoExercicio(treino_versao_id=tv.id, exercicio_base_id=base.id, ordem=0))
        db.session.commit()
        _registro(user, v, tv, [{'carga': 40, 'repeticoes': 10}], base_id=base.id, dias_atras=3)
        tid = tv.id
    client.post('/auth/login', data={'username': username, 'password': 'SenhaForte123!'})
    return client.get(f'/registrar/registrar-treino?treino={tid}').get_data(as_text=True).replace('\r\n', '\n')


def _script_resumo(html):
    ini = html.index('/* ====== Modal de resumo do treino: montagem do card + compartilhamento ====== */')
    return html[ini:html.index('window.FitLogResumoTreino = { abrir: abrir };', ini)]


class TestImagem:
    def test_temas_rock_tech_light_no_modal(self, client, app):
        html = _html(client, app, 'sh_temas')
        bloco = html.split('class="share-estilos" role="radiogroup" aria-label="Tema da imagem"')[1].split('class="resumo-modal-actions"')[0]
        ordem = [m.group(1) for m in re.finditer(r'aria-checked="(?:true|false)" data-share-estilo="(\w+)"', bloco)]
        assert ordem == ['claro', 'tech', 'rock']                    # Light primeiro
        assert 'aria-checked="true" data-share-estilo="claro"' in bloco
        assert '</span>Light' in bloco
        assert 'id="resumoCarrossel"' in html                    # carrossel (um slide por tema)
        # o card antigo (html2canvas) saiu
        assert 'html2canvas' not in html and 'id="shareCard"' not in html

    def test_usa_o_motor_de_compartilhar(self, client, app):
        html = _html(client, app, 'sh_motor')
        assert '/static/js/fitlog-share.js' in html and 'data-recursos="' in html
        js = _script_resumo(html)
        assert "const NOME_ARQUIVO = 'fitlog-treino.jpg';" in js
        # o carrossel nasce ao abrir: gera já (o iOS só compartilha logo após o
        # toque) e o tema escolhido vale para o app todo (fitlog-share.js)
        abrir = js[js.index('    function abrir() {'):js.index('    // Imagem (Blob JPEG) do tema na tela')]
        assert "window.FitLogShare.criarCarrossel(raiz, 'treino', dados, {" in abrir
        assert 'carrossel.imagem().then(function (imagem) { return imagem.blob; });' in js
        # tocar no tema leva o carrossel até ele
        assert 'if (carrossel) carrossel.irPara(b.dataset.shareEstilo);' in js

    def test_carrossel_com_atomo(self):
        with open('static/js/fitlog-share.js', encoding='utf-8') as f:
            js = f.read()
        assert '<div class="fl-atom" aria-hidden="true">' in js        # mesmo átomo da transição de página
        assert 'scroll-snap-type: x mandatory' in js                    # arrastar troca o tema
        assert 'new ResizeObserver(posicionar)' in js and 'observador.observe(trilho);' in js   # abre no tema salvo
        assert 'criarCarrossel: criarCarrossel' in js
        # prévia na hora (a própria arte encolhida no slide, sem roubar o
        # arrastar) e o JPEG por trás: o do tema na tela quando ele assenta,
        # os outros só com o carrossel parado
        assert 'transform: scale(var(--fl-share-escala, .26)); transform-origin: 0 0; pointer-events: none;' in js
        assert 'estado.previas[tema] = buscarHtml(tipo, dados, tema).then(function (html) {' in js
        assert 'estado.pendentes[tema] = previa(tema).then(capturar).then(function (imagem) {' in js
        assert 'const ASSENTAR_MS = 700;' in js and 'const OCIOSO_MS = 2500;' in js
        assert 'if (!proximo && parado >= OCIOSO_MS)' in js and 'if (tocando || parado < ASSENTAR_MS)' in js
        # carrossel infinito: cópia do último antes do primeiro e do primeiro
        # depois do último; ao parar numa cópia, pula para o slide de verdade
        assert 'htmlSlide(TEMAS[TEMAS.length - 1], true) + TEMAS.map(t => htmlSlide(t, false)).join(\'\') + htmlSlide(TEMAS[0], true)' in js
        assert 'if (i <= 0) pular(chaves.length);' in js and 'else if (i > chaves.length) pular(1);' in js
        # iPhone: o pulo desliga o encaixe (scroll-snap) e religa no quadro
        # seguinte, e nunca acontece com o dedo na tela
        assert "trilho.style.scrollSnapType = 'none';" in js
        assert "requestAnimationFrame(function () { trilho.style.scrollSnapType = ''; });" in js
        assert 'if (tocando) return;' in js and "trilho.addEventListener('touchend', soltar, { passive: true });" in js
        # tema que falhou (ex.: limite de pedidos) não é repetido sozinho --
        # nem o da tela; só no toque do aviso
        assert 'let proximo = (estado.cache[estado.tema] || falhou(estado.tema)) ? null : estado.tema;' in js
        assert 'if (estado.vivo && !falhou(t)) previa(t)' in js
        # fechar descarta os quadros e desliga observador e temporizadores
        encerrar = js[js.index('            encerrar: function () {'):]
        assert 'observador.disconnect()' in encerrar and "raiz.innerHTML = '';" in encerrar
        # o tema acompanha o dedo (a cada quadro), sem esperar o carrossel parar
        assert 'quadroPendente = requestAnimationFrame(function () {' in js
        # botão do tema ativo em laranja (não o amarelo do Bootstrap)
        assert "#fitlogShareTemas .fl-share-tema-ativo { background: #F28C33;" in js and 'btn-warning' not in js
        # ordem Light, Tech, Rock; abre no último tema usado e, na primeira vez, no Light
        assert "const TEMAS = [['claro', 'Light'], ['tech', 'Tech'], ['rock', 'Rock']];" in js
        assert 'const estado = { tema: temaSalvo(),' in js
        assert 'return TEMAS[0][0];   // primeira vez: Light' in js
        assert 'if (tema !== estado.tema) salvarTema(tema);' in js

    def test_erro_ao_compartilhar(self, client, app):
        js = _script_resumo(_html(client, app, 'sh_erro'))
        # fechar o menu não é erro; iPhone recusando (imagem demorou) pede outro toque
        assert "if (err && err.name === 'AbortError') return;" in js
        assert "if (err && err.name === 'NotAllowedError') {" in js
        assert js.count("avisarFalhaCompartilhar(err, '") == 2             # Compartilhar e WhatsApp

    def test_dados_da_arte(self, client, app):
        js = _script_resumo(_html(client, app, 'sh_dados'))
        assert 'tempoSegundos: tempoSegundos,' in js
        assert 'cargaVaria: !!ex.cargaVaria, recorde: !!ex.recorde' in js

    def test_rota_da_arte_do_treino(self, client, app):
        with app.app_context():
            _criar_usuario('sh_rota')
        client.post('/auth/login', data={'username': 'sh_rota', 'password': 'SenhaForte123!'})
        r = client.post('/compartilhar/arte/treino?tema=tech', json={
            'treino': 'Treino A', 'data': 'quinta-feira, 03/12/2026', 'tempo': '10:00', 'tempoSegundos': 600, 'volume': 400,
            'exercicios': [{'nome': 'Supino', 'series': '4', 'reps': '10', 'carga': '10', 'recorde': True}]})
        corpo = r.get_data(as_text=True)
        assert r.status_code == 200 and 'class="arte tech"' in corpo
        assert '#RECORDE' in corpo and '4 × 10 · 10 kg' in corpo and '▲ recorde' in corpo


class TestTextoERecorde:
    def test_botao_e_texto_para_whatsapp(self, client, app):
        html = _html(client, app, 'sh_texto')
        assert 'id="btnCopiarTextoResumo"' in html and 'Copiar texto do treino' in html
        js = _script_resumo(html)
        assert 'function textoDoTreino(resumo) {' in js
        assert "FitLogUtils.copyToClipboard(texto)" in js
        assert "' 🏆 recorde'" in js
        # o link do WhatsApp (sem compartilhar arquivo) usa o mesmo texto
        assert 'const texto = encodeURIComponent(textoDoTreino(montarResumoTreino()));' in js

    def test_recorde_compara_com_o_historico_anterior(self, client, app):
        html = _html(client, app, 'sh_recorde')
        assert 'data-recorde-carga="40.0"' in html
        js = _script_resumo(html)
        assert "const rec = parseFloat(row.dataset.recordeCarga);" in js
        assert "return !isNaN(rec) && rec > 0 && typeof carga === 'number' && !isNaN(carga) && carga > rec;" in js
        assert 'recorde: ehRecorde(row, cMax)' in js and 'recorde: !!ex.recorde' in js

    def test_series_individuais_entram_no_volume(self, client, app):
        js = _script_resumo(_html(client, app, 'sh_series'))
        assert "if (flag && flag.value === 'individual' && box && nSeries) {" in js
        assert 'volumeEx += (isNaN(c) ? 0 : c) * (isNaN(r) ? 0 : r);' in js
        assert "reps: rMin === '' ? '' : (rMin === rMax ? String(rMin) : `${rMin}–${rMax}`)," in js