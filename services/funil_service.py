"""Funil de uso (Admin > Funil): das contas criadas num período, quantas
chegaram a cada passo, até pagar. Aluno e professor têm passos diferentes.

- Só contagens; nada é gravado e ninguém é identificado.
- Ficam de fora: admin e contas excluídas (elas não guardam mais o histórico).
- "3 treinos em 7 dias": três dias diferentes de treino numa janela de 7 dias.
- "Pagou": tem pagamento confirmado. Cortesia e teste grátis não contam.
"""
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func

from models import db, AlunoProfessor, PagamentoRecebido, RegistroTreino, User, VersaoGlobal
from services.peso_service import hoje_brasil
from services.privacidade_service import MARCADOR_REMOVIDO

PERIODOS = (30, 90, 0)  # 0 = desde o começo


def _data(valor):
    """func.date() volta date no Postgres e texto no SQLite."""
    return valor if isinstance(valor, date) else date.fromisoformat(str(valor)[:10])


def treinou_3_em_7(dias):
    dias = sorted(set(dias))
    return any((dias[i + 2] - dias[i]).days <= 6 for i in range(len(dias) - 2))


class FunilService:

    @staticmethod
    def _contas(tipo, dias):
        consulta = db.session.query(User.id).filter(
            User.tipo_usuario == tipo, User.is_admin.isnot(True),
            ~User.username.startswith(MARCADOR_REMOVIDO, autoescape=True))
        if dias:
            inicio = datetime.combine(hoje_brasil() - timedelta(days=dias - 1), time.min,
                                      tzinfo=ZoneInfo('America/Sao_Paulo'))
            consulta = consulta.filter(User.created_at >= inicio)
        return consulta

    @staticmethod
    def _montar(passos):
        """[(nome, explicação, quantos)] -> com % do cadastro e quantos
        ficaram entre o passo anterior e este."""
        total, saida, anterior = passos[0][2], [], None
        for nome, dica, n in passos:
            saida.append({'nome': nome, 'dica': dica, 'n': n,
                          'pct': round(100 * n / total) if total else 0,
                          'pararam': max(0, anterior - n) if anterior is not None else 0})
            anterior = n
        maior = max(saida[1:], key=lambda p: p['pararam'])
        maior['maior_queda'] = maior['pararam'] > 0
        return saida

    @staticmethod
    def _pagaram(contas):
        return db.session.query(func.count(func.distinct(PagamentoRecebido.usuario_id))).filter(
            PagamentoRecebido.usuario_id.in_(contas)).scalar()

    @staticmethod
    def alunos(dias=30):
        contas = FunilService._contas('aluno', dias)
        com_ficha = db.session.query(func.count(func.distinct(VersaoGlobal.user_id))).filter(
            VersaoGlobal.user_id.in_(contas)).scalar()
        treinos = defaultdict(list)
        for uid, dia in db.session.query(RegistroTreino.user_id, func.date(RegistroTreino.data_registro)).filter(
                RegistroTreino.user_id.in_(contas)).distinct():
            treinos[uid].append(_data(dia))
        return FunilService._montar([
            ('Criou a conta', 'Alunos cadastrados no período', contas.count()),
            ('Tem ficha', 'Montou, copiou ou recebeu do professor', com_ficha),
            ('Registrou o 1º treino', 'Salvou pelo menos um treino', len(treinos)),
            ('3 treinos em 7 dias', 'Treinou 3 dias diferentes numa semana', sum(map(treinou_3_em_7, treinos.values()))),
            ('Pagou', 'Tem pagamento confirmado', FunilService._pagaram(contas)),
        ])

    @staticmethod
    def professores(dias=30):
        contas = FunilService._contas('professor', dias)

        def com_aluno(*filtros):
            return db.session.query(func.count(func.distinct(AlunoProfessor.professor_id))).filter(
                AlunoProfessor.professor_id.in_(contas), *filtros).scalar()
        return FunilService._montar([
            ('Criou a conta', 'Professores cadastrados no período', contas.count()),
            ('Tem aluno', 'Pelo menos um aluno vinculado', com_aluno()),
            ('Aluno com ficha', 'Algum aluno dele tem ficha', com_aluno(
                AlunoProfessor.aluno_id.in_(db.session.query(VersaoGlobal.user_id)))),
            ('Aluno treinou', 'Algum aluno dele registrou treino', com_aluno(
                AlunoProfessor.aluno_id.in_(db.session.query(RegistroTreino.user_id)))),
            ('Pagou', 'Tem pagamento confirmado', FunilService._pagaram(contas)),
        ])
