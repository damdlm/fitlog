"""Avaliação física: medidas do corpo (circunferências e dobras) por data.

Regras:
- Uma avaliação por usuário por dia (data local do Brasil). Salvar uma
  data que já existe só substitui com `substituir=True`; sem isso,
  AvaliacaoExistente (a tela avisa antes de trocar).
- Peso (30 a 300 kg) e altura (120 a 230 cm) são obrigatórios; o resto é
  opcional. As faixas são as mesmas da tela (frontend/avaliacao3d/valida.js),
  que ainda pede para conferir valores possíveis mas improváveis.
- O peso também vira a pesagem do dia (PesoService), na mesma transação.
  Editar sem mexer no peso não toca na pesagem (ela pode ter sido corrigida
  depois, no Início ou nas Estatísticas).
- É dado de saúde: só grava com o consentimento 'avaliacao_fisica' ativo.
  Revogar apaga as avaliações.
- O professor do aluno só vê (não lança nem apaga) com a permissão
  'avaliacao_fisica_professor', enquanto durar o vínculo. Quem autorizou
  antes de 31/12/2026 leu "Só eu vejo" e por isso precisa permitir à parte.
  Menor de 18 anos: o professor não vê.

As chaves curtas ('ci', 'dTr'...) são as que a tela e o corpo 3D usam;
COLUNAS liga cada uma à coluna do banco.
"""
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError

from models import db, AvaliacaoFisica, ConsentimentoLGPD, User
from services.peso_service import DIAS_MAXIMO_PASSADO, PesoService, hoje_brasil, normalizar_peso

COLUNAS = {
    'peso': 'peso_kg', 'alt': 'altura_cm',
    'tx': 'torax_cm', 'ci': 'cintura_cm', 'ba': 'abdomen_cm', 'qd': 'quadril_cm',
    'cx': 'coxa_cm', 'pt': 'panturrilha_cm', 'br': 'braco_cm', 'an': 'antebraco_cm',
    'dPe': 'dobra_peitoral_mm', 'dAb': 'dobra_abdominal_mm', 'dCx': 'dobra_coxa_mm',
    'dTr': 'dobra_triceps_mm', 'dSi': 'dobra_suprailiaca_mm',
}
# chave: (nome, mínimo, máximo, unidade)
FAIXAS = {
    'alt': ('A altura', 120, 230, 'cm'),
    'tx': ('O tórax', 50, 180, 'cm'), 'ci': ('A cintura', 40, 180, 'cm'),
    'ba': ('O abdômen', 45, 190, 'cm'), 'qd': ('O quadril', 55, 190, 'cm'),
    'cx': ('A coxa', 25, 110, 'cm'), 'pt': ('A panturrilha', 18, 70, 'cm'),
    'br': ('O braço', 14, 70, 'cm'), 'an': ('O antebraço', 12, 50, 'cm'),
    'dPe': ('A dobra peitoral', 2, 80, 'mm'), 'dAb': ('A dobra abdominal', 2, 80, 'mm'),
    'dCx': ('A dobra da coxa', 2, 80, 'mm'), 'dTr': ('A dobra do tríceps', 2, 80, 'mm'),
    'dSi': ('A dobra supra-ilíaca', 2, 80, 'mm'),
}


class AvaliacaoInvalida(ValueError):
    """Medida, data ou cadastro que não serve. `campo` é a chave curta."""

    def __init__(self, mensagem, campo=None):
        super().__init__(mensagem)
        self.campo = campo


class AvaliacaoExistente(Exception):
    """Já há avaliação nessa data e não foi pedido para substituir.
    `avaliacao` é a que está gravada."""

    def __init__(self, avaliacao=None):
        super().__init__('Já existe uma avaliação nessa data.')
        self.avaliacao = avaliacao


# Opções de aparência do corpo 3D. A tela ignora índice que não existe; aqui
# só se garante que é um número pequeno.
APARENCIA = ('pele', 'cab', 'tec', 'modo', 'estilo', 'seios')

# Fora disso, peso ou altura foi digitado errado (a tela avisa bem antes).
IMC_MIN, IMC_MAX = 9, 110


def _medida(chave, valor):
    nome, minimo, maximo, un = FAIXAS[chave]
    try:
        v = Decimal(str(valor).strip().replace(',', '.')).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        raise AvaliacaoInvalida(f'{nome}: digite só o número.', chave)
    if not v.is_finite() or not (minimo <= v <= maximo):
        raise AvaliacaoInvalida(f'{nome} deve ficar entre {minimo} e {maximo} {un}.', chave)
    return v


def _vazio(valor):
    return valor is None or str(valor).strip() == ''


# Contexto do registro que retira a permissão quando o vínculo termina.
VINCULO_ENCERRADO = 'vínculo encerrado'


class AvaliacaoFisicaService:

    # ------------------------------------------------------------------
    # Consentimento e cadastro
    # ------------------------------------------------------------------
    @staticmethod
    def consentiu(usuario_id):
        from services.privacidade_service import TIPO_AVALIACAO_FISICA
        return ConsentimentoLGPD.tem_consentimento_ativo(usuario_id, TIPO_AVALIACAO_FISICA)

    @staticmethod
    def pronto(user):
        """Pode usar a tela: autorizou, e o cadastro tem gênero (corpo e
        fórmulas) e nascimento (idade nas fórmulas)."""
        return bool(user.genero in ('M', 'F') and user.data_nascimento
                    and AvaliacaoFisicaService.consentiu(user.id))

    # ------------------------------------------------------------------
    # O professor do aluno
    # ------------------------------------------------------------------
    @staticmethod
    def idade(user):
        nasc, hoje = user.data_nascimento, hoje_brasil()
        if not nasc:
            return None
        return hoje.year - nasc.year - ((hoje.month, hoje.day) < (nasc.month, nasc.day))

    @staticmethod
    def professor_permitido(usuario_id):
        """True/False conforme a última escolha; None se nunca escolheu, ou
        se o vínculo em que ele permitiu já acabou."""
        from services.privacidade_service import TIPO_AVALIACAO_PROFESSOR
        ultimo = (ConsentimentoLGPD.query.filter_by(usuario_id=usuario_id, tipo=TIPO_AVALIACAO_PROFESSOR)
                  .order_by(ConsentimentoLGPD.criado_em.desc(), ConsentimentoLGPD.id.desc()).first())
        if ultimo is None or ultimo.contexto == VINCULO_ENCERRADO:
            return None
        return bool(ultimo.concedido)

    @staticmethod
    def encerrar_permissao(usuario_id):
        """O vínculo acabou: a permissão era para aquele professor. O próximo
        só vê se o aluno permitir de novo (a tela pergunta). Não dá commit."""
        if AvaliacaoFisicaService.professor_permitido(usuario_id):
            AvaliacaoFisicaService.permitir_professor(usuario_id, False, VINCULO_ENCERRADO, commit=False)

    @staticmethod
    def permitir_professor(usuario_id, permitir, contexto, commit=True):
        from services.privacidade_service import PrivacidadeService, TIPO_AVALIACAO_PROFESSOR
        if AvaliacaoFisicaService.professor_permitido(usuario_id) is not bool(permitir):
            PrivacidadeService.registrar_consentimento(
                usuario_id, TIPO_AVALIACAO_PROFESSOR, concedido=bool(permitir), contexto=contexto, commit=commit)

    @staticmethod
    def situacao_para_professor(aluno):
        """O que o professor pode ver (o vínculo é conferido na rota):
        'liberada'  -- vê;
        'menor'     -- menor de 18 anos;
        'sem_uso'   -- o aluno ainda não começou a usar a tela;
        'fechada'   -- usa, mas não permitiu."""
        if not AvaliacaoFisicaService.pronto(aluno):
            return 'sem_uso'
        if AvaliacaoFisicaService.idade(aluno) < 18:
            return 'menor'
        return 'liberada' if AvaliacaoFisicaService.professor_permitido(aluno.id) else 'fechada'

    @staticmethod
    def ler_nascimento(texto):
        """'1994-03-02' -> date. AvaliacaoInvalida se não for data ou se a
        idade não fizer sentido. Também usado em Meu Perfil."""
        try:
            nasc = date.fromisoformat(str(texto or ''))
        except ValueError:
            raise AvaliacaoInvalida('Informe a data de nascimento.', 'nascimento')
        hoje = hoje_brasil()
        idade = hoje.year - nasc.year - ((hoje.month, hoje.day) < (nasc.month, nasc.day))
        if not 10 <= idade <= 110:
            raise AvaliacaoInvalida('Confira a data de nascimento.', 'nascimento')
        return nasc

    @staticmethod
    def comecar(user, genero=None, nascimento=None):
        """Primeira visita: completa o que falta no cadastro e registra o
        consentimento. Não troca gênero ou nascimento já preenchidos."""
        from services.privacidade_service import PrivacidadeService, TIPO_AVALIACAO_FISICA
        if user.genero not in ('M', 'F'):
            if genero not in ('M', 'F'):
                raise AvaliacaoInvalida('Escolha o corpo.', 'genero')
            user.genero = genero
        if not user.data_nascimento:
            user.data_nascimento = AvaliacaoFisicaService.ler_nascimento(nascimento)
        if not AvaliacaoFisicaService.consentiu(user.id):
            PrivacidadeService.registrar_consentimento(
                user.id, TIPO_AVALIACAO_FISICA, concedido=True,
                contexto='tela Avaliação Física', commit=False)
            if user.is_aluno():
                # O texto da autorização do aluno inclui o professor.
                AvaliacaoFisicaService.permitir_professor(
                    user.id, True, 'tela Avaliação Física', commit=False)
        db.session.commit()

    @staticmethod
    def salvar_aparencia(user, dados):
        """Guarda a aparência do corpo 3D na conta. AvaliacaoInvalida se
        vier algo que não seja índice de opção."""
        escolha = {k: dados[k] for k in APARENCIA if k in dados}
        if not escolha or any(type(v) is not int or not 0 <= v <= 30 for v in escolha.values()):
            raise AvaliacaoInvalida('Aparência inválida.')
        user.avatar_aparencia = {**(user.avatar_aparencia or {}), **escolha}
        db.session.commit()
        return user.avatar_aparencia

    @staticmethod
    def revogar_e_apagar(usuario_id):
        """Retira o consentimento e apaga as avaliações, juntos."""
        from services.privacidade_service import PrivacidadeService, TIPO_AVALIACAO_FISICA
        AvaliacaoFisica.query.filter_by(usuario_id=usuario_id).delete(synchronize_session=False)
        db.session.get(User, usuario_id).avatar_aparencia = None
        PrivacidadeService.registrar_consentimento(
            usuario_id, TIPO_AVALIACAO_FISICA, concedido=False,
            contexto='revogado na Central de Privacidade', commit=False)
        if AvaliacaoFisicaService.professor_permitido(usuario_id):
            AvaliacaoFisicaService.permitir_professor(
                usuario_id, False, 'revogado na Central de Privacidade', commit=False)
        db.session.commit()

    # ------------------------------------------------------------------
    # Escrita
    # ------------------------------------------------------------------
    @staticmethod
    def registrar(usuario_id, dados, substituir=False, registrado_por_id=None):
        """Grava a avaliação de uma data (padrão: hoje) e a pesagem do dia.
        AvaliacaoInvalida se algum valor não servir."""
        hoje = hoje_brasil()
        try:
            dia = hoje if _vazio(dados.get('data')) else date.fromisoformat(str(dados['data']))
        except ValueError:
            raise AvaliacaoInvalida('Data inválida.', 'data')
        if dia > hoje:
            raise AvaliacaoInvalida('Escolha uma data até hoje.', 'data')
        if (hoje - dia).days > DIAS_MAXIMO_PASSADO:
            raise AvaliacaoInvalida('A data é antiga demais.', 'data')
        user = db.session.get(User, usuario_id)
        if user.data_nascimento and dia < user.data_nascimento:
            raise AvaliacaoInvalida('A data é anterior ao nascimento.', 'data')

        try:
            valores = {'peso_kg': normalizar_peso(dados.get('peso'))}
        except ValueError as e:
            raise AvaliacaoInvalida(str(e), 'peso')
        if _vazio(dados.get('alt')):
            raise AvaliacaoInvalida('Informe a altura em cm, por exemplo 170.', 'alt')
        for chave in FAIXAS:
            bruto = dados.get(chave)
            valores[COLUNAS[chave]] = None if _vazio(bruto) else _medida(chave, bruto)

        imc = float(valores['peso_kg']) / (float(valores['altura_cm']) / 100) ** 2
        if not IMC_MIN <= imc <= IMC_MAX:
            raise AvaliacaoInvalida('O peso e a altura não combinam. Confira os dois.', 'peso')

        a = AvaliacaoFisica.query.filter_by(usuario_id=usuario_id, data=dia).first()
        if a is not None and not substituir:
            raise AvaliacaoExistente(a)
        peso_mudou = a is None or a.peso_kg != valores['peso_kg']
        if a is None:
            # Savepoint: toque duplo ou dois aparelhos no mesmo dia.
            try:
                with db.session.begin_nested():
                    a = AvaliacaoFisica(usuario_id=usuario_id, data=dia, **valores)
                    db.session.add(a)
            except IntegrityError:
                a = AvaliacaoFisica.query.filter_by(usuario_id=usuario_id, data=dia).one()
                if not substituir:
                    raise AvaliacaoExistente(a)
        for coluna, valor in valores.items():
            setattr(a, coluna, valor)
        a.registrado_por_id = registrado_por_id
        a.criado_em = datetime.now(timezone.utc)
        if peso_mudou:
            PesoService.registrar(usuario_id, valores['peso_kg'], data=dia, origem='manual',
                                  registrado_por_id=registrado_por_id, commit=False)
        db.session.commit()
        return a

    @staticmethod
    def remover(usuario_id, avaliacao_id):
        """Apaga uma avaliação do usuário. A pesagem do dia fica."""
        a = AvaliacaoFisica.query.filter_by(id=avaliacao_id, usuario_id=usuario_id).first()
        if a is None:
            return False
        db.session.delete(a)
        db.session.commit()
        return True

    # ------------------------------------------------------------------
    # Leitura
    # ------------------------------------------------------------------
    @staticmethod
    def para_tela(a):
        d = {'id': a.id, 'data': a.data.isoformat()}
        for chave, coluna in COLUNAS.items():
            valor = getattr(a, coluna)
            if valor is not None:
                d[chave] = float(valor)
        return d

    @staticmethod
    def listar(usuario_id):
        """Da mais antiga para a mais nova."""
        return [AvaliacaoFisicaService.para_tela(a) for a in
                AvaliacaoFisica.query.filter_by(usuario_id=usuario_id).order_by(AvaliacaoFisica.data).all()]

    @staticmethod
    def data_da_ultima(usuario_id):
        return db.session.query(func.max(AvaliacaoFisica.data)).filter_by(usuario_id=usuario_id).scalar()
