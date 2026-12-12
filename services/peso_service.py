"""Peso corporal: pesagens (uma por dia), tendência e usos.

Regras:
- Uma pesagem por usuário por dia (data local do Brasil); pesar de novo
  no mesmo dia substitui. Faixa válida: 30 a 300 kg, uma casa decimal --
  a mesma do perfil desde sempre.
- User.peso_kg é sempre o peso da pesagem mais recente (por data). Quem
  já lia o peso do perfil (nível de força do mapa muscular, perfil) não
  muda nada.
- O peso do dia a dia varia 1 a 2 kg com água, comida e sal (e cai depois
  do treino, com o suor). Por isso tudo o que compara peso usa a MÉDIA
  DOS ÚLTIMOS 7 DIAS (as pesagens com data entre d-6 e d), nunca uma
  pesagem isolada.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy.exc import IntegrityError

from models import db, PesoCorporal, User

PESO_MIN = 30
PESO_MAX = 300
ORIGENS = ('treino', 'manual', 'perfil', 'professor')

JANELA_MEDIA_DIAS = 7
# Alerta do professor: variação da média em 3 a 5 semanas.
ALERTA_DIAS_MIN = 21
ALERTA_DIAS_MAX = 35
ALERTA_PCT = 3.0            # >= 3% do peso
ALERTA_PESAGEM_RECENTE = 14  # última pesagem com no máximo 14 dias
DIAS_MAXIMO_PASSADO = 3660   # pesagem com até ~10 anos (o formulário oferece 10 anos; folga dos bissextos)


class PesoInvalido(ValueError):
    """Peso fora da faixa ou texto que não é número."""


def normalizar_peso(valor):
    """'82,45' / 82.4504 -> Decimal('82.450') (3 casas). PesoInvalido se
    não for número ou estiver fora de 30–300 kg."""
    txt = str(valor if valor is not None else '').strip().replace(',', '.')
    try:
        peso = Decimal(txt).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise PesoInvalido('Informe o peso em kg, por exemplo 80,5.')
    # "NaN"/"Infinity" viram Decimal sem erro, e comparar NaN com a faixa
    # levanta InvalidOperation (500). Recusa antes de comparar.
    if not peso.is_finite() or not (PESO_MIN <= peso <= PESO_MAX):
        raise PesoInvalido(f'O peso deve estar entre {PESO_MIN} e {PESO_MAX} kg.')
    return peso


def hoje_brasil():
    from services.estatistica_service import EstatisticaService
    return EstatisticaService.hoje_brasil()


def _media(valores):
    return round(sum(valores) / len(valores), 3) if valores else None


class PesoService:

    # ------------------------------------------------------------------
    # Escrita
    # ------------------------------------------------------------------
    @staticmethod
    def registrar(usuario_id, peso, data=None, origem='manual', registrado_por_id=None, commit=True):
        """Grava (ou substitui) a pesagem do dia e atualiza User.peso_kg.
        Devolve a PesoCorporal. PesoInvalido se o peso não servir;
        ValueError se a data for no futuro."""
        peso = normalizar_peso(peso)
        hoje = hoje_brasil()
        data = data or hoje
        if data > hoje:
            raise ValueError('A data da pesagem não pode ser no futuro.')
        if (hoje - data).days > DIAS_MAXIMO_PASSADO:
            raise ValueError('A data da pesagem é antiga demais.')
        if origem not in ORIGENS:
            origem = 'manual'
        valores = {'peso_kg': peso, 'origem': origem, 'registrado_por_id': registrado_por_id,
                   'criado_em': datetime.now(timezone.utc)}
        p = PesoCorporal.query.filter_by(usuario_id=usuario_id, data=data).first()
        if p is None:
            # Savepoint: se outra requisição gravou a pesagem do mesmo dia
            # entre a consulta e o INSERT (toque duplo, dois aparelhos), a
            # restrição única dispara e esta vira uma atualização -- sem
            # derrubar o resto da transação (o perfil grava com commit=False).
            try:
                with db.session.begin_nested():
                    p = PesoCorporal(usuario_id=usuario_id, data=data, **valores)
                    db.session.add(p)
            except IntegrityError:
                p = PesoCorporal.query.filter_by(usuario_id=usuario_id, data=data).one()
        for campo, valor in valores.items():
            setattr(p, campo, valor)
        db.session.flush()
        PesoService._sincronizar_perfil(usuario_id)
        if commit:
            db.session.commit()
        PesoService._invalidar_caches(usuario_id)
        return p

    @staticmethod
    def remover(usuario_id, data, commit=True):
        """Apaga a pesagem do dia. Devolve True se havia uma."""
        p = PesoCorporal.query.filter_by(usuario_id=usuario_id, data=data).first()
        if p is None:
            return False
        db.session.delete(p)
        db.session.flush()
        PesoService._sincronizar_perfil(usuario_id)
        if commit:
            db.session.commit()
        PesoService._invalidar_caches(usuario_id)
        return True

    @staticmethod
    def limpar_peso_atual(usuario_id, commit=True):
        """Campo de peso esvaziado (perfil, aba Força): desfaz a pesagem de
        HOJE -- o peso volta a ser o da anterior -- sem apagar o histórico.
        Sem nenhuma pesagem (peso antigo, de antes do histórico), limpa o
        peso do perfil como sempre."""
        if PesoService.remover(usuario_id, hoje_brasil(), commit=False):
            pass
        elif not PesoCorporal.query.filter_by(usuario_id=usuario_id).count():
            user = db.session.get(User, usuario_id)
            if user is not None:
                user.peso_kg = None
        if commit:
            db.session.commit()

    @staticmethod
    def remover_todas(usuario_id):
        """Exclusão de conta (LGPD): apaga o histórico. Sem commit."""
        PesoCorporal.query.filter_by(usuario_id=usuario_id).delete(synchronize_session=False)

    @staticmethod
    def _sincronizar_perfil(usuario_id):
        """User.peso_kg = peso da pesagem mais recente (None sem pesagens)."""
        ultima = (PesoCorporal.query.filter_by(usuario_id=usuario_id)
                  .order_by(PesoCorporal.data.desc()).first())
        user = db.session.get(User, usuario_id)
        if user is not None:
            user.peso_kg = ultima.peso_kg if ultima else None

    @staticmethod
    def _invalidar_caches(usuario_id):
        try:
            from services.base_service import CacheService
            CacheService.invalidate(f"fitbot_context:{usuario_id}:resumo")
            from models import AlunoProfessor
            vinculo = AlunoProfessor.query.filter_by(aluno_id=usuario_id, ativo=True).first()
            if vinculo:
                CacheService.invalidate(f"dashboard_professor:{vinculo.professor_id}")
        except Exception:
            pass  # cache é otimização; nunca derruba a gravação

    # ------------------------------------------------------------------
    # Leitura
    # ------------------------------------------------------------------
    @staticmethod
    def pesagens(usuario_id, inicio=None, fim=None):
        """[(data, peso float)] em ordem de data."""
        q = PesoCorporal.query.filter_by(usuario_id=usuario_id)
        if inicio is not None:
            q = q.filter(PesoCorporal.data >= inicio)
        if fim is not None:
            q = q.filter(PesoCorporal.data <= fim)
        return [(p.data, float(p.peso_kg)) for p in q.order_by(PesoCorporal.data.asc()).all()]

    @staticmethod
    def media_movel(pontos, dia):
        """Média das pesagens com data entre dia-6 e dia (None sem nenhuma)."""
        ini = dia - timedelta(days=JANELA_MEDIA_DIAS - 1)
        return _media([p for d, p in pontos if ini <= d <= dia])

    @staticmethod
    def historico(usuario_id, inicio=None, fim=None):
        """Pontos para o gráfico: cada pesagem do período com a média de 7
        dias daquele dia (que pode usar pesagens de até 6 dias antes do
        início do período)."""
        busca_ini = inicio - timedelta(days=JANELA_MEDIA_DIAS - 1) if inicio else None
        todos = PesoService.pesagens(usuario_id, busca_ini, fim)
        pontos = []
        for d, p in todos:
            if inicio is not None and d < inicio:
                continue
            pontos.append({
                'data': d.isoformat(),
                'peso': p,
                'media7': PesoService.media_movel(todos, d),
            })
        return pontos

    @staticmethod
    def tendencia(usuario_id, pontos=None, minimo_dias=JANELA_MEDIA_DIAS, maximo_dias=None):
        """Resumo do peso atual: última pesagem, média de 7 dias e a
        variação dessa média em relação à de `minimo_dias` (ou mais) antes.

        Funciona com quem pesa todo dia e com quem pesa uma vez por semana:
        a comparação é com a média do dia da pesagem mais recente que tenha
        pelo menos `minimo_dias` (e no máximo `maximo_dias`) de diferença.
        """
        if pontos is None:
            pontos = PesoService.pesagens(usuario_id)
        if not pontos:
            return None
        ultima_data, ultimo_peso = pontos[-1]
        atual = PesoService.media_movel(pontos, ultima_data)
        anterior = anterior_data = None
        for d, _p in reversed(pontos):
            dif = (ultima_data - d).days
            if dif < minimo_dias:
                continue
            if maximo_dias is not None and dif > maximo_dias:
                break
            anterior, anterior_data = PesoService.media_movel(pontos, d), d
            break
        return {
            'ultima_data': ultima_data.isoformat(),
            'ultimo_peso': ultimo_peso,
            'media7': atual,
            'variacao': round(atual - anterior, 3) if anterior is not None else None,
            'comparado_com': anterior_data.isoformat() if anterior_data else None,
            'dias_comparados': (ultima_data - anterior_data).days if anterior_data else None,
            'total_pesagens': len(pontos),
        }

    @staticmethod
    def resumo_para_registro(usuario_id):
        """O que o card do resumo pós-treino precisa: a pesagem de hoje (se
        já houver), a última (para vir preenchido) e a tendência."""
        pontos = PesoService.pesagens(usuario_id)
        hoje = hoje_brasil()
        peso_hoje = next((p for d, p in pontos if d == hoje), None)
        ultima = pontos[-1] if pontos else None
        return {
            'hoje': hoje.isoformat(),
            'peso_hoje': peso_hoje,
            'ultimo': {'data': ultima[0].isoformat(), 'peso': ultima[1]} if ultima else None,
            'tendencia': PesoService.tendencia(usuario_id, pontos),
        }

    @staticmethod
    def peso_na_data(pontos, dia, tolerancia_dias=30):
        """Peso de referência num dia (força relativa): a média de 7 dias
        se houver pesagem na janela; senão a última pesagem até `dia` com
        no máximo `tolerancia_dias`; senão None."""
        m = PesoService.media_movel(pontos, dia)
        if m is not None:
            return m
        antes = [(d, p) for d, p in pontos if d <= dia and (dia - d).days <= tolerancia_dias]
        return antes[-1][1] if antes else None

    # ------------------------------------------------------------------
    # Força relativa
    # ------------------------------------------------------------------
    @staticmethod
    def forca_relativa(usuario_id, data_inicio=None, data_fim=None, limite=4):
        """Para os exercícios com mais sessões no período (só carga, sem
        cardio): o 1RM estimado de cada sessão dividido pelo peso corporal
        daquele dia. Sessão sem peso de referência fica de fora."""
        from models import RegistroTreino, HistoricoTreino, ExercicioUsuario, ExercicioSistema
        from services.estatistica_service import EstatisticaService

        pontos_peso = PesoService.pesagens(usuario_id)
        if not pontos_peso:
            return {'exercicios': [], 'sem_peso': True}

        filtros = [RegistroTreino.user_id == usuario_id,
                   HistoricoTreino.carga > 0, HistoricoTreino.repeticoes > 0]
        if data_inicio is not None:
            filtros.append(RegistroTreino.data_registro >= data_inicio)
        if data_fim is not None:
            filtros.append(RegistroTreino.data_registro <= data_fim)
        contagem = (db.session.query(RegistroTreino.exercicio_usuario_id, RegistroTreino.exercicio_base_id,
                                     db.func.count(db.distinct(RegistroTreino.id)).label('n'))
                    .join(HistoricoTreino, HistoricoTreino.registro_id == RegistroTreino.id)
                    .filter(*filtros)
                    .group_by(RegistroTreino.exercicio_usuario_id, RegistroTreino.exercicio_base_id)
                    .order_by(db.text('n DESC'))
                    .limit(limite).all())

        ids_u = [u for u, b, n in contagem if u]
        ids_b = [b for u, b, n in contagem if not u and b]
        nomes_u = dict(db.session.query(ExercicioUsuario.id, ExercicioUsuario.nome)
                       .filter(ExercicioUsuario.id.in_(ids_u)).all()) if ids_u else {}
        nomes_b = dict(db.session.query(ExercicioSistema.id, ExercicioSistema.nome)
                       .filter(ExercicioSistema.id.in_(ids_b)).all()) if ids_b else {}

        exercicios = []
        for u_id, b_id, _n in contagem:
            tipo, ex_id = ('usuario', u_id) if u_id else ('base', b_id)
            rms = EstatisticaService.progressao_forca_exercicio(
                tipo, ex_id, user_id=usuario_id, data_inicio=data_inicio, data_fim=data_fim)
            pontos = []
            for r in rms:
                dia = r['data'].date() if isinstance(r['data'], datetime) else r['data']
                peso = PesoService.peso_na_data(pontos_peso, dia)
                if not peso:
                    continue
                pontos.append({
                    'data': dia.isoformat(),
                    'rm': r['rm_estimado'],
                    'peso': peso,
                    'relativa': round(r['rm_estimado'] / peso, 2),
                })
            if pontos:
                exercicios.append({
                    'chave': f'{tipo}_{ex_id}',
                    'nome': nomes_u.get(u_id) if u_id else nomes_b.get(b_id),
                    'pontos': pontos,
                })
        return {'exercicios': exercicios, 'sem_peso': False}

    # ------------------------------------------------------------------
    # Alerta do painel do professor
    # ------------------------------------------------------------------
    @staticmethod
    def variacoes_relevantes(aluno_ids, hoje=None):
        """Alunos cuja média de 7 dias mudou >= 3% em 3 a 5 semanas, com
        pesagem nos últimos 14 dias. Uma query para todos os alunos."""
        if not aluno_ids:
            return []
        hoje = hoje or hoje_brasil()
        inicio = hoje - timedelta(days=ALERTA_DIAS_MAX + ALERTA_PESAGEM_RECENTE + JANELA_MEDIA_DIAS)
        linhas = (db.session.query(PesoCorporal.usuario_id, PesoCorporal.data, PesoCorporal.peso_kg)
                  .filter(PesoCorporal.usuario_id.in_(aluno_ids), PesoCorporal.data >= inicio,
                          PesoCorporal.data <= hoje)
                  .order_by(PesoCorporal.usuario_id, PesoCorporal.data).all())
        por_aluno = {}
        for uid, d, p in linhas:
            por_aluno.setdefault(uid, []).append((d, float(p)))

        itens = []
        for uid, pontos in por_aluno.items():
            if (hoje - pontos[-1][0]).days > ALERTA_PESAGEM_RECENTE:
                continue
            t = PesoService.tendencia(uid, pontos, minimo_dias=ALERTA_DIAS_MIN, maximo_dias=ALERTA_DIAS_MAX)
            if not t or t['variacao'] is None or not t['media7']:
                continue
            base = t['media7'] - t['variacao']
            pct = abs(t['variacao']) / base * 100 if base else 0
            if pct >= ALERTA_PCT:
                itens.append({'aluno_id': uid, 'variacao': t['variacao'], 'pct': round(pct, 1),
                              'semanas': max(1, round(t['dias_comparados'] / 7)),
                              'media7': t['media7'], 'ultima_data': t['ultima_data']})
        return itens
