"""Serviço da página pública do professor -- perfil (bio, CREF,
especialidades, foto, Instagram) e o slug estável da URL. A avaliação
por estrelas fica em AvaliacaoProfessorService (services/avaliacao_professor_service.py)."""
import logging
import os
import re
import time

from models import db, User
from services.storage_service import StorageService
from utils.slug_utils import slugify
from utils.validators import validar_cep
from .base_service import BaseService

logger = logging.getLogger(__name__)

# Vocabulário fixo de especialidades (chips na tela "Minha Página") --
# valores livres não são aceitos, pra manter a página pública
# consistente entre professores. Cada item é (chave, rótulo, descrição):
# a descrição aparece no tooltip ao clicar na especialidade e também
# nas caixas de destaque da página pública, então precisa ser curta.
# As chaves já gravadas no banco (emagrecimento, hipertrofia,
# reabilitacao, terceira_idade) NÃO podem mudar. A ordem daqui define
# quais especialidades entram nas 3 caixas de destaque (as 3 primeiras
# marcadas), por isso as mais procuradas vêm primeiro.
ESPECIALIDADES_GRUPOS = [
    ('Objetivos', [
        ('emagrecimento', 'Emagrecimento', 'Foco em queima de gordura e composição corporal.'),
        ('hipertrofia', 'Hipertrofia', 'Treino direcionado para ganho de massa muscular.'),
        ('definicao', 'Definição muscular', 'Redução de gordura preservando a massa muscular.'),
        ('forca', 'Força', 'Ganho de força com progressão de cargas e técnica segura.'),
        ('condicionamento_fisico', 'Condicionamento físico', 'Mais fôlego, energia e disposição para o dia a dia.'),
        ('saude_bem_estar', 'Saúde e bem-estar', 'Hábitos ativos e treino para mais qualidade de vida.'),
    ]),
    ('Modalidades', [
        ('funcional', 'Treino funcional', 'Movimentos do dia a dia para coordenação, equilíbrio e agilidade.'),
        ('calistenia', 'Calistenia', 'Treino com o peso do corpo para força e controle motor.'),
        ('corrida', 'Corrida', 'Plano para começar a correr ou melhorar ritmo e resistência.'),
        ('performance_esportiva', 'Performance esportiva', 'Preparação física para render mais no seu esporte.'),
        ('treino_em_casa', 'Treino em casa', 'Rotinas eficientes com pouco ou nenhum equipamento.'),
        ('mobilidade_flexibilidade', 'Mobilidade e flexibilidade', 'Amplitude de movimento e alongamento para se mover melhor.'),
        ('postura', 'Postura', 'Exercícios para melhorar a postura e aliviar tensões do dia a dia.'),
    ]),
    ('Públicos e cuidados', [
        ('reabilitacao', 'Reabilitação', 'Fortalecimento seguro no pós-lesão, junto ao seu tratamento.'),
        ('terceira_idade', 'Terceira idade', 'Treino adaptado, com foco em mobilidade e autonomia.'),
        ('gestantes', 'Gestantes e pós-parto', 'Treino seguro durante a gravidez e na volta após o parto.'),
        ('criancas_adolescentes', 'Crianças e adolescentes', 'Atividade física lúdica e adequada a cada fase do crescimento.'),
        ('pcd', 'Pessoas com deficiência', 'Treino adaptado às necessidades e possibilidades de cada aluno.'),
    ]),
]

ESPECIALIDADES_VALIDAS = {
    chave: rotulo
    for _, itens in ESPECIALIDADES_GRUPOS
    for chave, rotulo, _descricao in itens
}

EXTENSOES_FOTO_PERMITIDAS = {'.jpg', '.jpeg', '.png', '.webp'}
FOTO_TAMANHO_MAXIMO_BYTES = 4 * 1024 * 1024  # 4MB


def _detectar_imagem(cabecalho: bytes):
    """Identifica o formato REAL pelos primeiros bytes (magic bytes), em vez
    de confiar na extensão/Content-Type enviados pelo cliente -- que um
    atacante controla. Devolve (extensão canônica, content-type) ou None."""
    if cabecalho.startswith(b'\xff\xd8\xff'):
        return '.jpg', 'image/jpeg'
    if cabecalho.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png', 'image/png'
    if cabecalho[:4] == b'RIFF' and cabecalho[8:12] == b'WEBP':
        return '.webp', 'image/webp'
    return None

TAGLINE_TAMANHO_MAXIMO = 200
BIO_TAMANHO_MAXIMO = 300
CREF_TAMANHO_MAXIMO = 30
INSTAGRAM_TAMANHO_MAXIMO = 120

# Estilos visuais da página pública -- o professor escolhe um na tela
# "Editar minha página". Cada estilo tem o próprio CSS e o próprio
# partial de HTML (os dois usam as mesmas classes .pp-*, por isso a
# página carrega SÓ o CSS do estilo escolhido). Os caminhos vêm daqui,
# nunca do formulário: o valor recebido só é aceito se for uma chave
# deste dicionário. Pra criar um estilo novo: adicionar o CSS em
# static/css/professor-estilos/, o partial em
# templates/professor/estilos/ e uma entrada abaixo.
# As chaves internas ('diagonal', 'textura', 'moderno', 'esportivo', 'glow')
# já estão gravadas no banco e NÃO mudam; só o nome exibido ao professor
# (rotulo) é trocado. 'diagonal' = Dedicação, o estilo padrão.
ESTILO_PAGINA_PADRAO = 'diagonal'
ESTILOS_PAGINA = {
    'diagonal': {
        'rotulo': 'Dedicação',
        'descricao': 'Escuro e limpo, com pontilhado diagonal nos cantos.',
        'base': 'css/professor-estilos/base.css',
        'css': 'css/professor-estilos/diagonal.css',
        'template': 'professor/estilos/_poster_diagonal.html',
    },
    'textura': {
        'rotulo': 'Disciplina',
        'descricao': 'Fundo escuro com textura riscada e linhas laranja.',
        'base': 'css/professor-estilos/base.css',
        'css': 'css/professor-estilos/textura.css',
        'template': 'professor/estilos/_poster_textura.html',
    },
    # Dedicação, Textura, Moderno, Esportivo e Glow só definem a identidade visual
    # (cores, fundos, decoração): o layout vem do CSS estrutural em
    # 'base', carregado antes do CSS do estilo.
    'moderno': {
        'rotulo': 'Equilíbrio',
        'descricao': 'Cartão claro e limpo, com detalhes em laranja.',
        'base': 'css/professor-estilos/base.css',
        'css': 'css/professor-estilos/moderno.css',
        'template': 'professor/estilos/_poster_moderno.html',
    },
    'esportivo': {
        'rotulo': 'Superação',
        'descricao': 'Escuro e intenso, com pinceladas laranja.',
        'base': 'css/professor-estilos/base.css',
        'css': 'css/professor-estilos/esportivo.css',
        'template': 'professor/estilos/_poster_esportivo.html',
    },
    'glow': {
        'rotulo': 'Vitalidade',
        'descricao': 'Cartão claro em rosa e champanhe, com brilhos suaves.',
        'base': 'css/professor-estilos/base.css',
        'css': 'css/professor-estilos/glow.css',
        'template': 'professor/estilos/_poster_glow.html',
    },
}

# Descrição curta de cada especialidade, usada nas 3 caixas de destaque
# da página pública (ver ProfessorPerfilService.servicos_destaque) e no
# tooltip da tela "Minha Página". Vem de ESPECIALIDADES_GRUPOS.
_DESCRICOES_ESPECIALIDADES = {
    chave: descricao
    for _, itens in ESPECIALIDADES_GRUPOS
    for chave, _rotulo, descricao in itens
}

# Itens genéricos usados só pra completar as 3 caixas quando o
# professor marcou menos de 3 especialidades (ou nenhuma).
_SERVICOS_GENERICOS_PADRAO = [
    {'chave': 'presencial', 'titulo': 'Presencial', 'descricao': 'Acompanhamento na academia, treino a treino.'},
    {'chave': 'online', 'titulo': 'Online', 'descricao': 'Consultoria à distância, com suporte por mensagem.'},
    {'chave': 'avaliacao', 'titulo': 'Avaliação', 'descricao': 'Medidas e composição corporal pro seu ponto de partida.'},
]


class ProfessorPerfilService(BaseService):

    @staticmethod
    def garantir_slug(professor: User) -> str:
        """Gera e grava o slug na primeira vez que a página pública é
        acessada/editada (nunca muda depois, pra não quebrar link já
        compartilhado -- ver comentário no campo em models.py)."""
        if professor.professor_slug:
            return professor.professor_slug

        base = slugify(professor.nome_completo or professor.username) or f'professor-{professor.id}'
        candidato = base
        sufixo = 2
        # Colisão é rara (dois professores com nome igual), mas trata
        # mesmo assim -- tenta "-2", "-3"... até achar um livre.
        while User.query.filter_by(professor_slug=candidato).first() is not None:
            candidato = f'{base}-{sufixo}'
            sufixo += 1

        professor.professor_slug = candidato
        db.session.commit()
        return candidato

    @staticmethod
    def get_por_slug(slug: str):
        """Busca o professor pela slug pública. Só retorna professores
        ativos -- se a conta foi desativada, a página pública some
        (404), nunca vaza dado de conta inativa."""
        if not slug:
            return None
        professor = User.query.filter_by(professor_slug=slug, tipo_usuario='professor', ativo=True).first()
        return professor

    @staticmethod
    def atualizar_perfil(professor: User, form) -> tuple[bool, str]:
        """Atualiza os campos editáveis da página pública a partir de
        `request.form` (MultiDict) da rota de edição -- validação de
        tamanho/vocabulário acontece aqui. Retorna (ok, mensagem)."""
        if not professor.is_professor():
            return False, 'Apenas professores têm página pública.'

        # A frase de impacto é uma linha só (o campo tem 2 linhas visuais, mas
        # sem quebra manual): colapsa quebras/espaços repetidos.
        tagline = ' '.join((form.get('tagline') or '').split())
        bio = (form.get('bio') or '').strip()
        cref = (form.get('cref') or '').strip()
        instagram = (form.get('instagram') or '').strip().lstrip('@')
        # Cola de link completo (ex: "https://instagram.com/fulano") --
        # o professor só precisa digitar o handle, mas aceitamos colado.
        if 'instagram.com/' in instagram:
            instagram = instagram.split('instagram.com/')[-1].split('/')[0].split('?')[0]

        cep_bruto = (form.get('endereco_cep') or '').strip()
        visivel_no_mapa = 'visivel_no_mapa' in form

        if len(tagline) > TAGLINE_TAMANHO_MAXIMO:
            return False, f'A frase de impacto pode ter no máximo {TAGLINE_TAMANHO_MAXIMO} caracteres.'
        if len(bio) > BIO_TAMANHO_MAXIMO:
            return False, f'O texto "Sobre mim" pode ter no máximo {BIO_TAMANHO_MAXIMO} caracteres.'
        if len(cref) > CREF_TAMANHO_MAXIMO:
            return False, 'CREF inválido.'
        if len(instagram) > INSTAGRAM_TAMANHO_MAXIMO:
            return False, 'Instagram inválido.'
        if instagram and not re.fullmatch(r'[A-Za-z0-9._]{1,30}', instagram):
            return False, 'Confira o Instagram: só o nome do perfil, sem espaços (ex.: fulano.personal).'
        # CEP errado virava vazio, com "Página atualizada": o anterior sumia
        # e o professor saía do mapa sem saber.
        if cep_bruto and not validar_cep(cep_bruto):
            return False, 'Confira o CEP: são 8 números.'

        especialidades = [e for e in form.getlist('especialidades') if e in ESPECIALIDADES_VALIDAS]

        # Estilo da página: campo ausente = mantém o atual (formulários
        # antigos/outras telas não zeram a escolha); presente mas fora
        # do registro = erro.
        estilo_pagina = form.get('estilo_pagina')
        if estilo_pagina is not None and estilo_pagina not in ESTILOS_PAGINA:
            return False, 'Estilo de página inválido.'

        try:
            professor.professor_tagline = tagline or None
            professor.professor_bio = bio or None
            professor.professor_cref = cref or None
            professor.professor_instagram = instagram or None
            professor.professor_especialidades = especialidades or None
            # Checkbox desmarcado não vem no POST -- ausência = False
            # (mesmo padrão de auth_routes.update_profile).
            professor.professor_mostrar_avaliacoes = 'mostrar_avaliacoes' in form
            if estilo_pagina is not None:
                professor.professor_estilo_pagina = estilo_pagina

            from services.geolocalizacao_service import GeolocalizacaoService
            cep_normalizado = GeolocalizacaoService.normalizar_cep(cep_bruto)
            cep_mudou = cep_normalizado != professor.endereco_cep
            professor.endereco_cep = cep_normalizado
            professor.professor_visivel_no_mapa = visivel_no_mapa

            ProfessorPerfilService.garantir_slug(professor)
            db.session.commit()

            if cep_mudou and cep_normalizado:
                GeolocalizacaoService.atualizar_geolocalizacao_professor(professor)

            return True, 'Página atualizada com sucesso!'
        except Exception:
            db.session.rollback()
            logger.exception('Erro ao atualizar perfil público do professor %s', professor.id)
            return False, 'Erro ao salvar. Tente novamente.'

    @staticmethod
    def salvar_foto(professor: User, arquivo) -> tuple[bool, str]:
        """Recebe um FileStorage (request.files['foto']), valida e
        sobe pro bucket S3-compatível (services/storage_service.py) --
        mesmo bucket "fitlog-media" já usado pela mídia dos exercícios,
        numa pasta separada ("professores/"). Cada upload usa uma chave
        nova (com timestamp) para poder cachear a URL como imutável no
        navegador, e a chave antiga é removida do bucket em seguida."""
        if not professor.is_professor():
            return False, 'Apenas professores têm página pública.'
        if not arquivo or not arquivo.filename:
            return False, 'Nenhum arquivo selecionado.'

        ext = os.path.splitext(arquivo.filename)[1].lower()
        if ext not in EXTENSOES_FOTO_PERMITIDAS:
            return False, 'Formato inválido -- use JPG, PNG ou WEBP.'

        arquivo.seek(0, os.SEEK_END)
        tamanho = arquivo.tell()
        arquivo.seek(0)
        if tamanho > FOTO_TAMANHO_MAXIMO_BYTES:
            return False, 'Arquivo muito grande -- o limite é 4MB.'

        # O conteúdo manda, não o nome nem o Content-Type do cliente: um
        # HTML renomeado para .jpg era gravado com "text/html" e servido
        # na mesma origem do site (XSS armazenado).
        formato = _detectar_imagem(arquivo.read(12))
        arquivo.seek(0)
        if formato is None:
            return False, 'Arquivo inválido -- envie uma imagem JPG, PNG ou WEBP de verdade.'
        ext, content_type = formato
        chave_antiga = professor.professor_foto_chave
        chave_nova = f'professores/{professor.id}-{int(time.time())}{ext}'

        if not StorageService.is_configured():
            logger.warning(
                'ProfessorPerfilService.salvar_foto: bucket S3 não configurado neste '
                'ambiente -- upload de foto indisponível (funciona normalmente em produção).'
            )
            return False, 'Upload de foto indisponível neste ambiente no momento.'

        if not StorageService.upload_fileobj(arquivo, chave_nova, content_type=content_type):
            return False, 'Falha ao enviar a foto. Tente novamente.'

        try:
            professor.professor_foto_chave = chave_nova
            # Foto nova começa centralizada.
            professor.professor_foto_pos_x = 50
            professor.professor_foto_pos_y = 50
            ProfessorPerfilService.garantir_slug(professor)
            db.session.commit()
        except Exception:
            db.session.rollback()
            logger.exception('Erro ao salvar chave da foto do professor %s', professor.id)
            StorageService.delete_object(chave_nova)
            return False, 'Erro ao salvar. Tente novamente.'

        if chave_antiga:
            StorageService.delete_object(chave_antiga)

        return True, 'Foto atualizada com sucesso!'

    @staticmethod
    def salvar_posicao_foto(professor: User, x_bruto, y_bruto) -> tuple[bool, str]:
        """Salva a posição (0-100, em %) da foto dentro do círculo da
        página pública. Valores fora da faixa ou não numéricos são
        rejeitados."""
        if not professor.is_professor():
            return False, 'Apenas professores têm página pública.'
        if not professor.professor_foto_chave:
            return False, 'Envie uma foto antes de ajustar a posição.'
        try:
            x = int(round(float(x_bruto)))
            y = int(round(float(y_bruto)))
        except (TypeError, ValueError):
            return False, 'Posição inválida.'
        if not (0 <= x <= 100 and 0 <= y <= 100):
            return False, 'Posição inválida.'

        try:
            professor.professor_foto_pos_x = x
            professor.professor_foto_pos_y = y
            db.session.commit()
            return True, 'Posição da foto atualizada!'
        except Exception:
            db.session.rollback()
            logger.exception('Erro ao salvar posição da foto do professor %s', professor.id)
            return False, 'Erro ao salvar. Tente novamente.'

    @staticmethod
    def resolver_estilo(chave: str | None) -> tuple[str, dict]:
        """Devolve (chave, info) do estilo pedido; se a chave for
        vazia ou desconhecida (ex.: estilo removido depois de alguém
        já ter escolhido), cai no estilo padrão em vez de quebrar a
        página pública."""
        if chave not in ESTILOS_PAGINA:
            chave = ESTILO_PAGINA_PADRAO
        return chave, ESTILOS_PAGINA[chave]

    @staticmethod
    def especialidades_selecionadas(professor: User) -> list[str]:
        """Nomes de exibição das especialidades marcadas, na ordem
        fixa do vocabulário (não na ordem que foram salvas)."""
        selecionadas = set(professor.professor_especialidades or [])
        return [label for chave, label in ESPECIALIDADES_VALIDAS.items() if chave in selecionadas]

    @staticmethod
    def servicos_destaque(professor: User) -> list[dict]:
        """As 3 caixas de destaque (chave + título + descrição) da página
        pública. Usa as especialidades reais que o professor marcou
        (na ordem fixa do vocabulário) e só completa com os itens
        genéricos (Presencial/Online/Avaliação) se sobrar espaço --
        quem marcou 3 ou mais especialidades vê só conteúdo real."""
        selecionadas = set(professor.professor_especialidades or [])
        servicos = [
            {'chave': chave, 'titulo': label, 'descricao': _DESCRICOES_ESPECIALIDADES[chave]}
            for chave, label in ESPECIALIDADES_VALIDAS.items()
            if chave in selecionadas
        ]
        for generico in _SERVICOS_GENERICOS_PADRAO:
            if len(servicos) >= 3:
                break
            servicos.append(generico)
        return servicos[:3]