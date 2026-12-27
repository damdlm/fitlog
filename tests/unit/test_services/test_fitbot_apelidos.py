"""FitBot: nome de aluno não sai do servidor para a IA."""
import base64
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import services.fitbot_service as fs
from models import AlunoProfessor, db
from services.fitbot_apelidos import ApelidosDosAlunos
from tests.unit.test_services.test_exercicio_service_extra import _criar_usuario


def _u(nome, username='x'):
    return SimpleNamespace(nome_completo=nome, username=username)


@pytest.fixture
def turma():
    return ApelidosDosAlunos([_u('Ana Clara Lima'), _u('João Souza'), _u('Ana Prado'), _u(None, 'bia_fit')],
                             _u('Marcos Reis'))


@pytest.mark.parametrize('texto,esperado', [
    ('Como está a Ana Clara Lima?', 'Como está a Aluno #1?'),
    ('e a ana lima', 'e a Aluno #1'),
    ('O joao sumiu', 'O Aluno #2 sumiu'),
    ('JOÃO  SOUZA faltou', 'Aluno #2 faltou'),
    ('Joa\u0303o faltou', 'Aluno #2 faltou'),
    ('Ana treinou?', 'Aluno #1 ou Aluno #3 treinou?'),
    ('bia_fit parou', 'Aluno #4 parou'),
    ('Joana e semana de treino', 'Joana e semana de treino'),
    ('', ''), (None, None),
])
def test_esconder(turma, texto, esperado):
    assert turma.esconder(texto) == esperado


@pytest.mark.parametrize('texto,esperado', [
    ('**Aluno #2** está parado', '**João Souza** está parado'),
    ('Alunos #1, #2 e #4 sumiram', 'Ana Clara Lima, João Souza e bia_fit sumiram'),
    ('O aluno #2, 7 dias parado', 'O João Souza, 7 dias parado'),
    ('Aluno 3: fale com ela', 'Ana Prado: fale com ela'),
    ('Aluno 2 dias parado', 'Aluno 2 dias parado'),
    ('2 alunos 3 dias parados', '2 alunos 3 dias parados'),
    ('Aluno #9 não existe', 'Aluno #9 não existe'),
    ('exercício #1', 'exercício #1'),
])
def test_mostrar(turma, texto, esperado):
    assert turma.mostrar(texto) == esperado


def test_nome_do_professor_e_palavras_do_chat_ficam():
    t = ApelidosDosAlunos([_u('Marcos Lima'), _u('Aluno Teste')], _u('Marcos Reis'))
    assert t.esconder('Oi, Marcos! Seu aluno treinou') == 'Oi, Marcos! Seu aluno treinou'
    assert t.esconder('Marcos Lima parou') == 'Aluno #1 parou'
    assert ApelidosDosAlunos([]).mostrar('Aluno #1') == 'Aluno #1'


@pytest.fixture(autouse=True)
def _ias_configuradas(app):
    app.config.update(GROQ_API_KEY='x', GEMINI_API_KEY=None, OPENAI_API_KEY='x')


@pytest.fixture
def professor(app, monkeypatch):
    p = _criar_usuario('ap_prof', 'professor')
    p.nome_completo = 'Marcos Reis'
    for i, nome in enumerate(('Ana Clara Lima', 'João Souza')):
        a = _criar_usuario(f'ap_aluno{i}')
        a.nome_completo = nome
        db.session.add(AlunoProfessor(aluno_id=a.id, professor_id=p.id, ativo=True,
                                      data_associacao=datetime.now(timezone.utc) - timedelta(days=40)))
    db.session.commit()
    monkeypatch.setattr(fs.BaseService, 'get_current_user', staticmethod(lambda: p))
    monkeypatch.setattr(fs.BaseService, 'get_current_user_id', staticmethod(lambda: p.id))
    return p


HISTORICO = [{'papel': 'usuario', 'texto': 'e o João?'}, {'papel': 'bot', 'texto': 'João Souza está parado.'}]


@pytest.mark.parametrize('reserva', [False, True])
def test_nada_que_vai_para_a_ia_tem_nome_de_aluno(professor, monkeypatch, reserva):
    enviado = []

    def groq(mensagens):
        enviado.append(mensagens)
        if reserva:
            return {'ok': False, 'resposta': 'x', 'modo': 'texto', 'aciona_reserva': True, 'detalhe': 'x'}
        return {'ok': True, 'resposta': 'Fale com Aluno #1 e Aluno #2.', 'modo': 'texto'}

    def openai(_sistema, mensagens, **_k):
        enviado.append(mensagens)
        return True, 'Fale com Aluno #1 e Aluno #2.'
    monkeypatch.setattr(fs.FitBotService, '_chamar_groq', staticmethod(groq))
    monkeypatch.setattr(fs, '_chamar_openai_reserva', openai)
    monkeypatch.setattr(fs, '_alertar_falha_provedor', lambda *a, **k: None)

    r = fs.FitBotService.get_resposta('Como estão meus alunos? E a Ana?', historico=HISTORICO)
    assert r['ok'] and r['resposta'] == 'Fale com Ana Clara Lima e João Souza.'
    tudo = json.dumps(enviado, ensure_ascii=False)
    assert len(enviado) == (2 if reserva else 1)
    assert '"nome": "Aluno #1"' in tudo.replace('\\"', '"')
    for pedaco in ('Ana', 'Clara', 'Lima', 'João', 'Souza'):
        assert pedaco not in tudo, pedaco
    assert HISTORICO[1]['texto'] == 'João Souza está parado.'


def test_foto_com_nome_na_pergunta(app, professor, monkeypatch):
    app.config['GEMINI_API_KEY'] = 'x'
    visto = []

    def gemini(mensagem, _img):
        visto.append(mensagem)
        return {'ok': True, 'resposta': 'Serve para Aluno #2', 'modo': 'imagem'}
    monkeypatch.setattr(fs.FitBotService, '_chamar_gemini', staticmethod(gemini))
    foto = base64.b64encode(b'\xff\xd8\xff\xe0' + b'0' * 50).decode()
    r = fs.FitBotService.get_resposta('serve para o João?', imagem_base64=foto)
    assert visto == ['serve para o Aluno #2?'] and r['resposta'] == 'Serve para João Souza'


def test_aluno_continua_com_o_proprio_nome(app, monkeypatch):
    a = _criar_usuario('ap_solo')
    a.nome_completo = 'Ana Clara Lima'
    db.session.commit()
    monkeypatch.setattr(fs.BaseService, 'get_current_user', staticmethod(lambda: a))
    monkeypatch.setattr(fs.BaseService, 'get_current_user_id', staticmethod(lambda: a.id))
    visto = []
    monkeypatch.setattr(fs.FitBotService, '_chamar_groq', staticmethod(
        lambda m: visto.append(m) or {'ok': True, 'resposta': 'Oi, Ana', 'modo': 'texto'}))
    r = fs.FitBotService.get_resposta('meu perfil')
    assert r['resposta'] == 'Oi, Ana' and 'Ana Clara Lima' in str(visto) and 'Aluno #' not in str(visto)
