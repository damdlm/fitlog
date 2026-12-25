"""Módulo de validações para a aplicação"""

import math
import re

# Limites do registro de treino (carga em kg). A tela usa os mesmos
# (static/js/modules/valida-treino.js).
CARGA_TREINO_MAX = 1000
REPS_TREINO_MAX = 100
SERIES_TREINO_MAX = 10


def ler_numero(texto):
    """'12,5' / '12.5' / ' 20 ' -> float. None se vazio, se não for número
    ou se não for finito ('nan', 'inf', '1e400')."""
    if texto is None or len(str(texto)) > 30:
        return None
    try:
        n = float(str(texto).strip().replace(',', '.'))
    except ValueError:
        return None
    return n if math.isfinite(n) else None


def ler_carga_e_reps(carga, reps):
    """(carga, reps, erro) de uma série de força já preenchida. `erro` é o
    texto para a pessoa, ou None quando os dois valores servem."""
    c, r = ler_numero(carga), ler_numero(reps)
    if c is None or not 0 <= c <= CARGA_TREINO_MAX:
        return None, None, f'carga "{str(carga).strip()[:12]}" inválida (use de 0 a {CARGA_TREINO_MAX} kg)'
    if r is None or r != int(r) or not 0 <= r <= REPS_TREINO_MAX:
        return None, None, f'repetições "{str(reps).strip()[:12]}" inválidas (use um número inteiro até {REPS_TREINO_MAX})'
    return round(c, 1), int(r), None


def validar_treino_id(treino_id):
    """
    Valida se o ID do treino é uma letra maiúscula única
    Retorna (bool, mensagem_erro ou valor validado)
    """
    if not treino_id:
        return False, "ID do treino é obrigatório"
    
    treino_id = treino_id.strip().upper()
    
    if len(treino_id) != 1:
        return False, "ID deve ter exatamente 1 caractere"
    
    if not treino_id.isalpha():
        return False, "ID deve ser uma letra"
    
    return True, treino_id

def validar_semana(semana):
    """
    Valida se o número da semana é válido (1-52)
    Retorna (bool, mensagem_erro ou valor validado)
    """
    try:
        semana_int = int(semana)
        if semana_int < 1 or semana_int > 52:
            return False, "Semana deve estar entre 1 e 52"
        return True, semana_int
    except (ValueError, TypeError):
        return False, "Semana deve ser um número válido"

def validar_carga(carga):
    """
    Valida se a carga é um número positivo
    Retorna (bool, mensagem_erro ou valor validado)
    """
    try:
        carga_float = float(carga)
        if carga_float < 0:
            return False, "Carga não pode ser negativa"
        if carga_float > 999:
            return False, "Carga muito alta (máx 999kg)"
        return True, carga_float
    except (ValueError, TypeError):
        return False, "Carga deve ser um número válido"

def validar_repeticoes(repeticoes):
    """
    Valida se o número de repetições é um inteiro positivo
    Retorna (bool, mensagem_erro ou valor validado)
    """
    try:
        reps_int = int(repeticoes)
        if reps_int < 0:
            return False, "Repetições não podem ser negativas"
        if reps_int > 100:
            return False, "Número de repetições muito alto (máx 100)"
        return True, reps_int
    except (ValueError, TypeError):
        return False, "Repetições devem ser um número válido"

def validar_num_series(num_series):
    """
    Valida se o número de séries é um inteiro entre 1 e 10
    Retorna (bool, mensagem_erro ou valor validado)
    """
    try:
        series_int = int(num_series)
        if series_int < 1 or series_int > 10:
            return False, "Número de séries deve estar entre 1 e 10"
        return True, series_int
    except (ValueError, TypeError):
        return False, "Número de séries deve ser um número válido"

def validar_periodo(periodo):
    """
    Valida se o período está no formato correto (ex: Janeiro/2024)
    Retorna (bool, mensagem_erro ou valor validado)
    """
    if not periodo:
        return False, "Período é obrigatório"
    
    # Padrão: Mês/Ano ou Mês Ano
    padrao = re.match(r'^([A-Za-zçãõáéíóú]+)[/\s]+(\d{4})$', periodo.strip())
    if not padrao:
        return False, "Formato inválido. Use: Mês/Ano (ex: Janeiro/2024)"
    
    return True, periodo.strip()

def validar_email(email):
    """
    Valida formato de email
    Retorna (bool, mensagem_erro ou valor validado)
    """
    if not email:
        return False, "Email é obrigatório"
    
    if len(email) > TAMANHO_MAX['email']:
        return False, f"E-mail muito longo (máximo {TAMANHO_MAX['email']} caracteres)"

    padrao = re.match(r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$', email)
    if not padrao:
        return False, "Email inválido"
    
    return True, email


# Tamanho das colunas de users (models.py). O SQLite dos testes não aplica
# esse limite, mas o Postgres de produção sim: sem checar antes, um valor
# maior virava erro 500 (DataError) em vez de mensagem no formulário.
TAMANHO_MAX = {'email': 120, 'nome_completo': 200, 'telefone': 20}
_ROTULOS = {'nome_completo': 'Nome', 'telefone': 'Telefone', 'email': 'E-mail'}


def erro_tamanho_campos(**campos):
    """Mensagem para o primeiro campo acima do tamanho da coluna, ou None.
    Ex.: erro_tamanho_campos(nome_completo=nome, telefone=tel)."""
    for campo, valor in campos.items():
        limite = TAMANHO_MAX.get(campo)
        if limite and valor and len(valor) > limite:
            return f"{_ROTULOS.get(campo, campo)} muito longo (máximo {limite} caracteres)"
    return None

# Senhas mais usadas (pt-BR e globais) que passariam nas regras de
# tamanho/letra/número. Comparação em minúsculas.
SENHAS_COMUNS = frozenset({
    'senha123', 'senha1234', 'senha12345', 'senha@123', 'senha#123', 'mudar123', 'mudar@123',
    'abc12345', 'abcd1234', 'abc123456', 'qwerty123', 'qwerty1234', 'qwer1234', 'asdf1234',
    'password1', 'password12', 'password123', 'passw0rd', 'p@ssw0rd', 'p@ssword1', 'admin123',
    'admin1234', 'teste123', 'teste1234', 'usuario123', 'brasil123', 'brasil2020', 'brasil2024',
    'brasil2025', 'brasil2026', 'fitlog123', 'fitlog1234', 'treino123', 'treino1234', 'academia1',
    'academia123', 'flamengo1', 'flamengo123', 'corinthians1', 'palmeiras1', 'saopaulo1',
    'gremio123', 'vasco1898', 'iloveyou1', 'iloveyou123', 'welcome1', 'welcome123', 'letmein123',
    'monkey123', 'dragon123', 'master123', 'football1', 'baseball1', 'superman1', 'princesa1',
    'princesa123', 'amor12345', 'meuamor123', 'minhasenha1', 'minhasenha123', 'trocar123',
    'a1b2c3d4', 'a1234567', 'a12345678', 'aa123456', '1q2w3e4r', '1qaz2wsx', '123456789a',
    'a123456789', 'abcdefg1', 'qwertyui1', '12345678a', '1234567a', 'senha2020', 'senha2021',
    'senha2022', 'senha2023', 'senha2024', 'senha2025', 'senha2026',
})


# Senhas sem número que também são óbvias (agora que letra + número não é
# mais exigido para contas comuns). Comparação em minúsculas.
SENHAS_COMUNS_SEM_NUMERO = frozenset({
    'password', 'senhasenha', 'minhasenha', 'senhaforte', 'iloveyou', 'princesa',
    'flamengo', 'corinthians', 'palmeiras', 'saopaulo', 'academia', 'treinando',
    'qwertyui', 'qwertyuiop', 'asdfghjk', 'asdfghjkl', 'zxcvbnm', 'abcdefgh',
    'abcdefghij', 'fitlogfitlog', 'brasilbrasil', 'trocarsenha', 'mudarsenha',
    'bemvindo', 'welcome', 'sunshine', 'football', 'baseball', 'superman',
    'batman', 'starwars', 'pokemon', 'dragonball', 'naruto', 'futebol', 'jesuscristo',
    'deusefiel', 'amorzinho', 'meuamor', 'teamo', 'teamomuito', 'gabriela', 'fernanda',
})

# Sequências de teclado/alfabeto/números: qualquer trecho de 8+ delas
# (ex.: 12345678, 87654321, abcdefgh, qwertyui) é previsível.
_SEQUENCIAS = ('0123456789', 'abcdefghijklmnopqrstuvwxyz', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm')


def _senha_previsivel(senha):
    sl = senha.lower()
    if sl in SENHAS_COMUNS or sl in SENHAS_COMUNS_SEM_NUMERO:
        return True
    if len(set(sl)) <= 2:
        return True
    # Repetição de um bloco curto: 12341234, abcabcab, haha haha...
    for tam in range(1, 5):
        bloco = sl[:tam]
        if bloco and (bloco * (len(sl) // tam + 1))[:len(sl)] == sl:
            return True
    for seq in _SEQUENCIAS:
        if sl in seq or sl in seq[::-1]:
            return True
    return False


# Texto exibido ao usuário (cadastro, troca e recuperação de senha).
REQUISITOS_SENHA = (
    "Pelo menos 8 caracteres",
    "Não ser uma senha óbvia (ex.: 12345678, senha123)",
    "Não conter a parte do e-mail antes do @",
)


def erros_senha(senha, username=None, email=None, rigida=False):
    """Lista TODOS os motivos pelos quais a senha é recusada ([] = válida).

    Regra comum (alunos e professores) segue a recomendação atual (NIST
    SP 800-63B): tamanho mínimo + bloquear senhas óbvias, sem exigir
    "letra e número" (regra de composição que irrita e pouco protege).
    rigida=True (contas admin) mantém as exigências antigas: letra,
    número e não conter o nome de usuário.
    """
    if not senha:
        return ["Senha é obrigatória"]

    erros = []
    if len(senha) < 8:
        erros.append("Senha deve ter pelo menos 8 caracteres")
    if rigida:
        if not re.search(r'[A-Za-z]', senha):
            erros.append("Senha deve conter pelo menos uma letra")
        if not re.search(r'[0-9]', senha):
            erros.append("Senha deve conter pelo menos um número")
    if _senha_previsivel(senha):
        erros.append("Essa senha é muito comum ou previsível. Escolha outra.")
    if rigida and username and len(username) >= 3 and username.lower() in senha.lower():
        erros.append("A senha não pode conter o seu nome de usuário")
    if email and len(email.split('@')[0]) >= 4 and email.split('@')[0].lower() in senha.lower():
        erros.append("A senha não pode conter o seu e-mail")
    return erros


def validar_senha(senha, username=None, email=None, rigida=False):
    """
    Valida se a senha atende aos requisitos mínimos.
    Retorna (bool, mensagem_erro ou valor validado). Em caso de vários
    problemas devolve o primeiro; use erros_senha() para obter todos.
    """
    erros = erros_senha(senha, username=username, email=email, rigida=rigida)
    if erros:
        return False, erros[0]
    return True, senha


# Nome de usuário escolhido/editado pela pessoa: minúsculas, números,
# ponto e sublinhado. Nunca "@" -- o login trata "@" como e-mail.
USERNAME_REGEX = re.compile(r'^[a-z0-9._]{3,30}$')


def validar_username(username):
    """(ok, mensagem) para um nome de usuário novo ou editado."""
    if not username:
        return False, 'Informe um nome de usuário.'
    if not USERNAME_REGEX.match(username):
        return False, ('O nome de usuário deve ter de 3 a 30 caracteres: letras '
                       'minúsculas sem acento, números, ponto ou sublinhado.')
    return True, username


def gerar_username(nome, email, existe):
    """Gera um nome de usuário a partir do NOME (não do e-mail: o usuário
    aparece para outras pessoas, ex.: no ranking, quando não há nome).
    "Maria José Souza" -> "maria.souza"; se ocupado, "maria.souza2", ...
    `existe(candidato) -> bool` consulta a unicidade."""
    import unicodedata

    def limpar(texto):
        texto = unicodedata.normalize('NFKD', texto or '')
        texto = ''.join(c for c in texto if not unicodedata.combining(c)).lower()
        return re.sub(r'[^a-z0-9]+', ' ', texto).split()

    partes = limpar(nome)
    if len(partes) >= 2:
        base = f'{partes[0]}.{partes[-1]}'
    elif partes:
        base = partes[0]
    else:
        base = ''.join(limpar((email or '').split('@')[0])) or 'usuario'
    base = base[:24].strip('.') or 'usuario'
    if len(base) < 3:
        base = (base + 'fit')[:24]

    if not existe(base):
        return base
    for sufixo in range(2, 10000):
        candidato = f'{base}{sufixo}'
        if not existe(candidato):
            return candidato
    import secrets
    return f'{base}{secrets.randbelow(10**6)}'


# Texto que o Postgres recusa: o caractere nulo e metades soltas de emoji.
_TEXTO_PROIBIDO = re.compile('[\x00\ud800-\udfff]')


def _limpar_textos(valor):
    if isinstance(valor, str):
        return _TEXTO_PROIBIDO.sub('', valor)
    if isinstance(valor, list):
        return [_limpar_textos(v) for v in valor]
    if isinstance(valor, dict):
        return {_limpar_textos(k): _limpar_textos(v) for k, v in valor.items()}
    return valor


def corpo_json_objeto():
    """Corpo JSON da requisição como dict -- {} quando ausente, inválido ou
    de outro tipo (ex.: uma lista). Evita 500 (AttributeError em .get) com
    requisições malformadas; a rota responde 400 pela validação normal.
    Textos vêm sem os caracteres que o banco recusa."""
    from flask import request
    try:
        dados = request.get_json(silent=True)
        return _limpar_textos(dados) if isinstance(dados, dict) else {}
    except RecursionError:  # JSON com milhares de níveis: "[[[[..."
        return {}


def texto_de(dados, campo):
    """dados[campo] como texto sem espaços nas pontas; '' se faltar ou se
    vier outro tipo (número, lista...)."""
    valor = dados.get(campo)
    return valor.strip() if isinstance(valor, str) else ''


# ---------------------------------------------------------------------------
# Dados de cobrança e contato
# ---------------------------------------------------------------------------

def _so_digitos(valor):
    return re.sub(r'[^0-9]', '', valor or '')


def validar_cpf_cnpj(valor):
    """Só os dígitos do CPF (11) ou CNPJ (14), ou None se o tamanho ou os
    dígitos verificadores não baterem. Um número digitado errado era salvo,
    o Asaas recusava e a tela não pedia o campo de novo."""
    d = _so_digitos(valor)
    if len(d) not in (11, 14) or len(set(d)) == 1:
        return None
    for fim in (len(d) - 2, len(d) - 1):
        # CPF: pesos 2, 3, 4... da direita para a esquerda; CNPJ volta ao 2 depois do 9.
        soma = sum(int(n) * (2 + (i if len(d) == 11 else i % 8)) for i, n in enumerate(reversed(d[:fim])))
        if int(d[fim]) != (soma * 10 % 11) % 10:
            return None
    return d


def validar_telefone_br(valor):
    """DDD + número (10 ou 11 dígitos), sem pontuação nem o 55 do país, ou
    None. Celular começa com 9; fixo, de 2 a 5."""
    d = _so_digitos(valor)
    if len(d) in (12, 13) and d.startswith('55'):
        d = d[2:]
    return d if re.fullmatch(r'[1-9][1-9](9[0-9]{8}|[2-5][0-9]{7})', d) and len(set(d[2:])) > 1 else None


def validar_cep(valor):
    """8 dígitos, sem hífen, ou None. Os CEPs começam em 01000-000."""
    d = _so_digitos(valor)
    return d if len(d) == 8 and int(d) >= 1_000_000 else None


def erro_telefone(valor):
    """Mensagem se o telefone (opcional) não parece um telefone. Aceita
    número de fora do Brasil; por isso só confere a quantidade de dígitos."""
    if not (valor or '').strip():
        return None
    if re.search(r'[^0-9()+.\s-]', valor) or not 10 <= len(_so_digitos(valor)) <= 15:
        return 'Confira o telefone: use o DDD e o número, por exemplo (11) 99999-9999.'
    return None
