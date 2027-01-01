"""Convite para trocar a senha criada pelo professor, e nota do professor só
de quem já registrou um treino (01/01/2027)."""
import pytest

from models import AlunoProfessor, AvaliacaoProfessor, User, db
from services.avaliacao_professor_service import AvaliacaoProfessorService
from services.billing_service import BillingService
from tests.unit.test_services.test_avaliacao_professor_service import registrar_treino

SENHA = 'SenhaForte123!'
CONVITE = 'id="iniSenha"'


def _usuario(nome, tipo='aluno', **extra):
    u = User(username=nome, email=f'{nome}@teste.com', tipo_usuario=tipo, **extra)
    u.set_password(SENHA)
    db.session.add(u)
    db.session.commit()
    BillingService.iniciar_trial(u)
    return u


def _entrar(client, nome, senha=SENHA):
    client.get('/auth/logout')
    return client.post('/auth/login', data={'username': nome, 'password': senha})


def _inicio(client):
    return client.get('/aluno/dashboard').get_data(as_text=True)


class TestConviteParaTrocarASenha:
    @pytest.fixture
    def cadastrado(self, client, app):
        """Aluno cadastrado pela tela do professor."""
        _usuario('si_prof', 'professor')
        _entrar(client, 'si_prof')
        client.post('/professor/aluno/novo', data={
            'username': 'si_aluno', 'email': 'si_aluno@teste.com', 'password': SENHA, 'nome_completo': 'Aluno Novo'})
        assert CONVITE not in _inicio(client)  # o professor não vê
        _entrar(client, 'si_aluno')
        return User.query.filter_by(username='si_aluno').one().id

    def test_aparece_e_some_ao_trocar(self, client, cadastrado):
        assert CONVITE in _inicio(client)
        client.post('/auth/change-password', data={'current_password': 'errada', 'new_password': 'MinhaNova456!',
                                                   'confirm_password': 'MinhaNova456!'})
        assert CONVITE in _inicio(client)
        client.post('/auth/change-password', data={'current_password': SENHA, 'new_password': 'MinhaNova456!',
                                                   'confirm_password': 'MinhaNova456!'})
        assert CONVITE not in _inicio(client)

    def test_agora_nao_nao_volta(self, client, cadastrado):
        assert client.post('/aluno/senha-inicial/agora-nao').status_code == 302
        assert CONVITE not in _inicio(client)
        _entrar(client, 'si_aluno')
        assert CONVITE not in _inicio(client)
        assert db.session.get(User, cadastrado).check_password(SENHA)

    def test_quem_se_cadastrou_sozinho_nao_ve(self, client, app):
        _usuario('si_sozinho')
        _entrar(client, 'si_sozinho')
        assert CONVITE not in _inicio(client)

    def test_admin_redefiniu_a_senha(self, client, app):
        aluno_id = _usuario('si_redef').id
        _usuario('si_admin', 'professor', is_admin=True)
        _entrar(client, 'si_admin')
        client.post(f'/professor/aluno/editar/{aluno_id}',
                    data={'nome_completo': 'X', 'email': 'si_redef@teste.com', 'nova_senha': 'OutraSenha789!'})
        _entrar(client, 'si_redef', 'OutraSenha789!')
        assert CONVITE in _inicio(client)


class TestNotaExigeTreino:
    @pytest.fixture
    def par(self, client, app):
        aluno, prof = _usuario('nt_aluno').id, _usuario('nt_prof', 'professor').id
        db.session.add(AlunoProfessor(aluno_id=aluno, professor_id=prof, ativo=True))
        db.session.commit()
        _entrar(client, 'nt_aluno')
        return aluno, prof

    def test_sem_treino_nao_avalia(self, client, par):
        tela = client.get('/aluno/meu-professor').get_data(as_text=True)
        assert 'Registre o seu primeiro treino para avaliar o professor.' in tela and 'name="nota"' not in tela
        client.post('/aluno/avaliar-professor', data={'nota': '5'})
        assert AvaliacaoProfessor.query.count() == 0

    def test_com_um_treino_avalia(self, client, par):
        registrar_treino(par[0])
        assert 'name="nota"' in client.get('/aluno/meu-professor').get_data(as_text=True)
        client.post('/aluno/avaliar-professor', data={'nota': '4'})
        assert AvaliacaoProfessorService.resumo(par[1]) == {'media': 4.0, 'total': 1}

    def test_quem_ja_deu_nota_pode_mudar(self, client, par):
        db.session.add(AvaliacaoProfessor(aluno_id=par[0], professor_id=par[1], nota=2))
        db.session.commit()
        client.post('/aluno/avaliar-professor', data={'nota': '3'})
        assert AvaliacaoProfessorService.nota_do_aluno(*par) == 3
