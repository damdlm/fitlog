"""Meta do exercício da ficha com Carga, Repetições e Séries (como no
registro do treino): coluna versao_exercicios.meta_carga, campo único de
repetições no cadastro, texto da meta com a carga e "Meta" no registrar
treino usando a carga da meta."""
import importlib.util
import json
import re
from datetime import date

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect

from models import db, AlunoProfessor, ExercicioSistema, TreinoVersao, VersaoExercicio, VersaoGlobal
from services.versao_service import VersaoService
from tests.integration.test_routes.test_lote5 import _professor
from tests.integration.test_routes.test_observacao_exercicio_treino import (
    _criar_usuario, _login, _montar_versao_com_treino_e_exercicio,
)
from utils.meta_treino import formatar_carga, formatar_meta, normalizar_carga, parse_meta_form

MIGRACAO = 'migrations/versions/c5e8a2f4b6d1_meta_carga_ficha.py'


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read()


class TestUtil:
    @pytest.mark.parametrize('entrada, esperado', [
        ('14', 14.0), ('14,5', 14.5), ('14.5', 14.5), (' 22.25 ', 22.3), ('9999.9', 9999.9),
        ('0', None), ('-3', None), ('10000', None), ('abc', None), ('nan', None), ('', None), (None, None),
    ])
    def test_normalizar_carga(self, entrada, esperado):
        assert normalizar_carga(entrada) == esperado

    def test_form_novo_carga_repeticoes_e_series(self):
        form = {'meta_carga_b_1': '14,5', 'meta_reps_b_1': '12', 'meta_series_b_1': '4',
                'meta_carga_u_2': '', 'meta_reps_u_2': '', 'meta_series_u_2': '',
                'meta_carga_b_3': '20', 'meta_reps_b_3': '', 'meta_series_b_3': ''}
        # repetições é um número só: grava mínimo = máximo
        assert parse_meta_form(form, ['b_1', 'u_2', 'b_3']) == {
            'b_1': (4, 12, 12, 14.5),
            'b_3': (None, None, None, 20.0),  # só a carga também é meta
        }

    @pytest.mark.parametrize('meta, texto', [
        ((4, 12, 12, 14.0), '4 × 12 · 14 kg'),
        ((4, 12, 12, 14.5), '4 × 12 · 14,5 kg'),
        ((None, None, None, 20), '20 kg'),
        ((3, None, None, 10), '3 séries · 10 kg'),
        ((4, 10, 12, None), '4 × 10–12'),  # meta antiga com faixa continua igual
    ])
    def test_texto_da_meta(self, meta, texto):
        assert formatar_meta(*meta) == texto

    def test_formatar_carga(self):
        assert formatar_carga(None) == '' and formatar_carga(0) == '' and formatar_carga(7.5) == '7,5 kg'


def test_migracao_meta_carga(app):
    spec = importlib.util.spec_from_file_location('mig_meta_carga', MIGRACAO)
    mig = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mig)
    assert mig.down_revision == 'a7c3e9f1b5d2'
    with app.app_context():
        def colunas():
            return {c['name'] for c in inspect(db.engine).get_columns('versao_exercicios')}

        def rodar(f):
            with db.engine.begin() as conn:
                with Operations.context(MigrationContext.configure(conn)):
                    f()
        assert 'meta_carga' in colunas()
        rodar(mig.downgrade)
        assert 'meta_carga' not in colunas()
        rodar(mig.upgrade)
        assert 'meta_carga' in colunas()


class TestSalvar:
    def test_aluno_salva_carga_repeticoes_e_series(self, client, app):
        with app.app_context():
            user = _criar_usuario('meta_carga_aluno')
            ex, versao, tv = _montar_versao_com_treino_e_exercicio(user)
            chave, vid, tid = f'u_{ex.id}', versao.id, tv.id
        _login(client, 'meta_carga_aluno')
        resp = client.post(f'/aluno/cadastrar-treinos/{vid}/treino/{tid}', data={
            'nome_treino': 'Treino A', 'descricao_treino': '', 'exercicios[]': [chave],
            f'meta_carga_{chave}': '14,5', f'meta_reps_{chave}': '12', f'meta_series_{chave}': '4'})
        assert resp.status_code == 302
        with app.app_context():
            ve = VersaoExercicio.query.filter_by(treino_versao_id=tid).one()
            assert (ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, float(ve.meta_carga)) == (4, 12, 12, 14.5)
            assert ve.meta_texto == '4 × 12 · 14,5 kg'
        html = client.get('/aluno/cadastrar-treinos').get_data(as_text=True)
        assert '<span class="ct-ex-meta" title="Meta">4 × 12 · 14,5 kg</span>' in html
        assert f'"{chave}": {{"c": 14.5, "max": 12, "min": 12, "s": 4}}' in html  # window.CT_TREINO_METAS

    def test_professor_salva_carga_na_ficha_do_aluno(self, client, app):
        with app.app_context():
            prof = _professor('meta_carga_prof')
            aluno = _criar_usuario('meta_carga_prof_aluno')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id, ativo=True))
            db.session.commit()
            ex, versao, tv = _montar_versao_com_treino_e_exercicio(aluno)
            chave, vid, tid, aid = f'u_{ex.id}', versao.id, tv.id, aluno.id
        _login(client, 'meta_carga_prof')
        resp = client.post(f'/professor/aluno/{aid}/versao/{vid}/treino/{tid}', data={
            'nome_treino': 'Treino A', 'descricao_treino': '', 'exercicios[]': [chave],
            f'meta_carga_{chave}': '60', f'meta_reps_{chave}': '8', f'meta_series_{chave}': '5'})
        assert resp.status_code == 302
        with app.app_context():
            ve = VersaoExercicio.query.filter_by(treino_versao_id=tid).one()
            assert (ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, float(ve.meta_carga)) == (5, 8, 8, 60.0)

    def test_salvar_sem_meta_limpa_a_carga(self, client, app):
        with app.app_context():
            user = _criar_usuario('meta_carga_limpa')
            ex, versao, tv = _montar_versao_com_treino_e_exercicio(user)
            chave, vid, tid = f'u_{ex.id}', versao.id, tv.id
        _login(client, 'meta_carga_limpa')
        url = f'/aluno/cadastrar-treinos/{vid}/treino/{tid}'
        base = {'nome_treino': 'Treino A', 'descricao_treino': '', 'exercicios[]': [chave]}
        client.post(url, data={**base, f'meta_carga_{chave}': '30', f'meta_reps_{chave}': '10',
                               f'meta_series_{chave}': '3'})
        client.post(url, data={**base, f'meta_carga_{chave}': '', f'meta_reps_{chave}': '',
                               f'meta_series_{chave}': ''})
        with app.app_context():
            ve = VersaoExercicio.query.filter_by(treino_versao_id=tid).one()
            assert (ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, ve.meta_carga) == (None, None, None, None)

    def test_clonar_ficha_leva_a_carga(self, app):
        with app.app_context():
            prof = _professor('meta_carga_clone_prof')
            aluno = _criar_usuario('meta_carga_clone_aluno')
            db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id, ativo=True))
            base = ExercicioSistema(nome='Supino', id_original='meta-carga-clone-1')
            origem = VersaoGlobal(numero_versao=1, descricao='Modelo', divisao='LIVRE',
                                  data_inicio=date(2026, 1, 1), user_id=prof.id)
            db.session.add_all([base, origem])
            db.session.flush()
            tv = TreinoVersao(versao_id=origem.id, codigo='A', nome_treino='A')
            db.session.add(tv)
            db.session.flush()
            db.session.add(VersaoExercicio(treino_versao_id=tv.id, exercicio_base_id=base.id, ordem=0,
                                           meta_series=4, meta_reps_min=12, meta_reps_max=12, meta_carga=40))
            db.session.commit()

            def carga_da(versao):
                ve = VersaoExercicio.query.join(TreinoVersao).filter(TreinoVersao.versao_id == versao.id).one()
                return float(ve.meta_carga)

            assert carga_da(VersaoService.clonar_versao_de_professor(origem.id, prof.id, aluno.id)) == 40.0
            origem.data_fim = date(2026, 2, 1)
            db.session.commit()
            assert carga_da(VersaoService.clonar_versao(origem.id, user_id=prof.id)) == 40.0


class TestRegistro:
    def test_card_leva_a_carga_da_meta(self, client, app):
        with app.app_context():
            user = _criar_usuario('meta_carga_reg')
            ex, versao, tv = _montar_versao_com_treino_e_exercicio(user)
            ve = VersaoExercicio.query.filter_by(treino_versao_id=tv.id).one()
            ve.meta_series, ve.meta_reps_min, ve.meta_reps_max, ve.meta_carga = 4, 12, 12, 14.5
            db.session.commit()
            tid = tv.id
        _login(client, 'meta_carga_reg')
        html = client.get(f'/registrar/registrar-treino?treino={tid}').get_data(as_text=True)
        m = re.search(r"data-meta='([^']*)'", html)
        assert m and json.loads(m.group(1)) == [4, 12, 12, 14.5]
        assert '4 × 12 · 14,5 kg' in html


class TestEditor:
    def test_campos_na_ordem_do_registro(self):
        js = _ler('static/js/editar-treino-versao.js')
        bloco = js.split('function etvGarantirMeta(card) {')[1].split('window.FitLogEtvMeta')[0]
        i_carga = bloco.index("caixa('Carga', numero('etv-meta-carga', 'meta_carga_'")
        i_reps = bloco.index("caixa('Repetições', numero('etv-meta-reps', 'meta_reps_'")
        i_series = bloco.index("caixa('Séries', series)")
        assert i_carga < i_reps < i_series
        assert "series.name = 'meta_series_' + valor;" in bloco
        assert "inputmode: 'decimal'" in bloco                 # carga aceita decimal, como no registro
        assert 'meta_reps_min_' not in bloco and 'meta_reps_max_' not in bloco  # repetições: campo único

    def test_meta_salva_preenche_os_tres_campos(self):
        js = _ler('static/js/cadastrar-treinos.js')
        assert "[['.etv-meta-carga', 'c'], ['.etv-meta-reps', 'max'], ['.etv-meta-series', 's']]" in js
        # meta antiga com faixa: mostra o topo (o alvo)
        assert "if (cfg[1] === 'max' && meta && (v === null || v === undefined)) v = meta.min;" in js

    def test_estilo_dos_campos(self):
        css = _ler('static/css/editar-treino-versao.css')
        assert '.etv-meta-campos {' in css and '.etv-meta-lbl {' in css
        assert '.etv-meta-x' not in css


class TestAbrirFecharMeta:
    def test_meta_vem_fechada_ao_abrir_o_editar_treino(self):
        js = _ler('static/js/cadastrar-treinos.js')
        assert "if (card) card.classList.remove('etv-obs-open');" in js
        assert "card.classList.toggle('etv-obs-open', deveEstarMarcado" not in js

    def test_toque_tratado_na_captura_da_janela(self):
        # o Bootstrap escuta todo clique na captura do document e varre o DOM
        # inteiro; o toggle para o evento antes, na captura da janela
        js = _ler('static/js/editar-treino-versao.js')
        bloco = js.split("window.addEventListener('click', function (e) {")[1].split('}, true);')[0]
        assert "closest('.etv-obs-toggle')" in bloco
        assert 'e.stopPropagation();' in bloco and "card.classList.toggle('etv-obs-open');" in bloco
        # sem o onclick embutido (o evento nem chega ao botão)
        assert "onclick=\"event.preventDefault(); event.stopPropagation(); this.closest(\\'.etv-card\\')" not in js
        assert 'onclick=' not in _ler('templates/aluno/_etv_cards.html').split('etv-obs-toggle')[1].split('</button>')[0]