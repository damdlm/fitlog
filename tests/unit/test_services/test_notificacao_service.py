"""Testes de services/notificacao_service.py: criação, agrupamento em
rajada, filtros, marcação como lida e limpeza -- incluindo os caminhos de
falha do banco, que nunca podem derrubar a ação que gerou a notificação."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from models import db, Notificacao, User, AlunoProfessor
from services.notificacao_service import NotificacaoService


def _usuario(username, tipo='aluno', nome=None):
    u = User(username=username, email=f'{username}@teste.com', tipo_usuario=tipo, nome_completo=nome)
    u.set_password('123456')
    db.session.add(u)
    db.session.commit()
    return u


def _notif(dest, tipo='treino_finalizado', remetente=None, lida=False, criada=None, titulo='t'):
    n = Notificacao(destinatario_id=dest, remetente_id=remetente, tipo=tipo,
                    titulo=titulo, mensagem='m', lida=lida)
    if criada:
        n.created_at = criada
    db.session.add(n)
    db.session.commit()
    return n


class TestNome:
    def test_sem_usuario(self):
        assert NotificacaoService._nome(None) == 'Alguém'

    def test_nome_completo_ou_username(self, app):
        assert NotificacaoService._nome(_usuario('n1', nome='Ana Souza')) == 'Ana Souza'
        assert NotificacaoService._nome(_usuario('n2')) == 'n2'


class TestMontarDiff:
    def test_mais_de_tres_adicionados_resume(self):
        texto = NotificacaoService.montar_diff_exercicios([], ['A', 'B', 'C', 'D', 'E'])
        assert texto == 'adicionou "A", "B", "C" e mais 2'

    def test_adicionou_e_removeu(self):
        texto = NotificacaoService.montar_diff_exercicios(['A', 'B'], ['C'])
        assert texto == 'adicionou "C"; removeu "A", "B"'


class TestCriar:
    def test_sem_destinatario(self, app):
        assert NotificacaoService._criar(None, None, 'x', 't', 'm') is None

    def test_cria_e_corta_textos_longos(self, app):
        u = _usuario('c1')
        n = NotificacaoService._criar(u.id, None, 'treino_finalizado', 'T' * 200, 'M' * 400, url='/a')
        assert len(n.titulo) == 150 and len(n.mensagem) == 300 and n.url == '/a'

    def test_falha_do_banco_devolve_none(self, app):
        u = _usuario('c2')
        with patch.object(db.session, 'commit', side_effect=RuntimeError('banco')):
            assert NotificacaoService._criar(u.id, None, 'x', 't', 'm') is None


class TestCriarOuAgrupar:
    def test_sem_destinatario(self, app):
        assert NotificacaoService.criar_ou_agrupar(None, None, 'x', 't', 'm') is None

    def test_agrupa_e_troca_url(self, app):
        u = _usuario('g1')
        a = NotificacaoService.criar_ou_agrupar(u.id, None, 'treino_editado', 't1', 'm1', url='/1', chave_agrupamento='k')
        b = NotificacaoService.criar_ou_agrupar(u.id, None, 'treino_editado', 't2', 'm2', url='/2', chave_agrupamento='k')
        assert a.id == b.id
        assert b.ocorrencias == 2 and b.url == '/2' and b.mensagem == 'm2'

    def test_limpeza_preguicosa_dispara_quando_sorteada(self, app):
        u = _usuario('g2')
        with patch('services.notificacao_service.random.randint', return_value=1), \
                patch.object(NotificacaoService, 'limpar_antigas') as limpar:
            NotificacaoService.criar_ou_agrupar(u.id, None, 'x', 't', 'm')
        limpar.assert_called_once()

    def test_falha_do_banco_devolve_none(self, app):
        u = _usuario('g3')
        with patch.object(db.session, 'commit', side_effect=RuntimeError('banco')):
            assert NotificacaoService.criar_ou_agrupar(u.id, None, 'x', 't', 'm') is None


class TestNotificarProfessorEAluno:
    def test_aluno_sem_professor_nao_notifica(self, app):
        aluno = _usuario('p1')
        assert NotificacaoService.notificar_professor(aluno, 'x', 't', 'm') is None

    def test_notifica_professor_vinculado(self, app):
        prof = _usuario('p2', tipo='professor')
        aluno = _usuario('p3')
        db.session.add(AlunoProfessor(aluno_id=aluno.id, professor_id=prof.id, ativo=True))
        db.session.commit()
        n = NotificacaoService.notificar_professor(aluno, 'treino_finalizado', 't', 'm')
        assert n.destinatario_id == prof.id and n.remetente_id == aluno.id

    def test_notificar_aluno_sem_professor(self, app):
        aluno = _usuario('p4')
        n = NotificacaoService.notificar_aluno(aluno.id, None, 'versao_editada', 't', 'm')
        assert n.remetente_id is None


class TestListarEFiltros:
    def test_filtros(self, app):
        u = _usuario('l1')
        r1 = _usuario('l2', nome='Bruno')
        r2 = _usuario('l3', nome='ana')
        _notif(u.id, 'treino_finalizado', remetente=r1.id)
        _notif(u.id, 'versao_editada', remetente=r2.id, lida=True)
        assert len(NotificacaoService.listar(u.id)) == 2
        assert len(NotificacaoService.listar(u.id, apenas_nao_lidas=True)) == 1
        assert [n.tipo for n in NotificacaoService.listar(u.id, categoria='treinos')] == ['treino_finalizado']
        assert [n.tipo for n in NotificacaoService.listar(u.id, categoria='versoes')] == ['versao_editada']
        assert [n.remetente_id for n in NotificacaoService.listar(u.id, remetente_id=r2.id)] == [r2.id]
        # ordem alfabética sem diferenciar maiúsculas
        assert NotificacaoService.remetentes_disponiveis(u.id) == [(r2.id, 'ana'), (r1.id, 'Bruno')]
        assert NotificacaoService.contar_nao_lidas(u.id) == 1

    def test_sem_remetentes(self, app):
        u = _usuario('l4')
        _notif(u.id)
        assert NotificacaoService.remetentes_disponiveis(u.id) == []


class TestMarcarComoLida:
    def test_de_outro_usuario_nao_marca(self, app):
        dono = _usuario('m1')
        outro = _usuario('m2')
        n = _notif(dono.id)
        assert NotificacaoService.marcar_como_lida(n.id, outro.id) is False
        assert db.session.get(Notificacao, n.id).lida is False

    def test_marca(self, app):
        u = _usuario('m3')
        n = _notif(u.id)
        assert NotificacaoService.marcar_como_lida(n.id, u.id) is True
        assert db.session.get(Notificacao, n.id).lida is True

    def test_falha_do_banco(self, app):
        u = _usuario('m4')
        n = _notif(u.id)
        with patch.object(db.session, 'commit', side_effect=RuntimeError('banco')):
            assert NotificacaoService.marcar_como_lida(n.id, u.id) is False

    def test_marcar_todas(self, app):
        u = _usuario('m5')
        _notif(u.id)
        _notif(u.id)
        assert NotificacaoService.marcar_todas_como_lidas(u.id) is True
        assert NotificacaoService.contar_nao_lidas(u.id) == 0

    def test_marcar_todas_falha_do_banco(self, app):
        u = _usuario('m6')
        with patch.object(db.session, 'commit', side_effect=RuntimeError('banco')):
            assert NotificacaoService.marcar_todas_como_lidas(u.id) is False


class TestLimparAntigas:
    def test_apaga_so_lidas_antigas(self, app):
        u = _usuario('x1')
        velha = datetime.now(timezone.utc) - timedelta(days=200)
        _notif(u.id, lida=True, criada=velha, titulo='lida velha')
        _notif(u.id, lida=False, criada=velha, titulo='nao lida velha')
        _notif(u.id, lida=True, titulo='lida nova')
        assert NotificacaoService.limpar_antigas() == 1
        assert sorted(n.titulo for n in Notificacao.query.all()) == ['lida nova', 'nao lida velha']

    def test_falha_do_banco(self, app):
        with patch.object(db.session, 'commit', side_effect=RuntimeError('banco')):
            assert NotificacaoService.limpar_antigas() is None
