"""Compartilhar treino (nov/2026): o resumo do treino já gerava a imagem
(Compartilhar, Baixar, WhatsApp). Agora também:

- a imagem é a mesma arte das estatísticas e do calendário (dez/2026):
  temas Rock, Tech e Light, gerada pelo FitLogShare (POST
  /compartilhar/arte/treino), com o tema lembrado no aparelho para todo o
  app (localStorage "fitlog:share:tema");
- "Copiar texto do treino", pronto para colar no WhatsApp (também usado
  no link do WhatsApp quando o celular não compartilha arquivo);
- marca "Recorde" no exercício cuja carga passou do maior já registrado
  (data-recorde-carga, calculado antes do treino);
- leitura das séries individuais (modo série a série): carga máxima,
  faixa de repetições e volume somado série por série.
"""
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
        for tema in ('rock', 'tech', 'claro'):
            assert f'aria-checked="{"true" if tema == "rock" else "false"}" data-share-estilo="{tema}"' in bloco
        assert '</span>Light' in bloco
        assert 'id="resumoPreviaImg"' in html and 'id="resumoPreviaCarregando"' in html
        # o card antigo (html2canvas) saiu
        assert 'html2canvas' not in html and 'id="shareCard"' not in html

    def test_usa_o_motor_de_compartilhar(self, client, app):
        html = _html(client, app, 'sh_motor')
        assert '/static/js/fitlog-share.js' in html and 'data-recursos="' in html
        js = _script_resumo(html)
        assert "window.FitLogShare.gerarImagem('treino', p.dados, tema)" in js
        assert 'window.FitLogShare.salvarTema(tema);' in js       # mesmo tema do app todo
        assert "const NOME_ARQUIVO = 'fitlog-treino.jpg';" in js
        # gera já ao abrir (o iOS só compartilha logo após o toque) e depois os outros temas
        abrir = js[js.index('    function abrir() {'):js.index('    // Imagem (Blob JPEG) do tema escolhido')]
        assert 'mostrarPrevia(p, tema);' in abrir and 'gerarRestantes(p);' in abrir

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