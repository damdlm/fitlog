"""Nomes de alunos fora da IA do FitBot.

Quando o professor pergunta sobre os alunos dele, quem autorizou o envio à
IA foi o professor, não os alunos. Por isso o nome de cada aluno vira
"Aluno #1", "Aluno #2"... em tudo que sai do servidor (dados, pergunta e
histórico) e volta a ser o nome só na resposta mostrada na tela.
"""
import re
import unicodedata

# Primeiros "nomes" que são palavras do próprio chat (ex.: conta "Aluno Teste").
_PALAVRAS_COMUNS = {'aluno', 'aluna', 'alunos', 'alunas', 'professor', 'professora', 'treino', 'teste', 'ficha'}

AVISO = (
    "Por privacidade, os alunos aparecem como 'Aluno #1', 'Aluno #2' etc. Ao "
    "citar um aluno, escreva exatamente assim, com o '#', repetindo para cada um. "
    "Não peça nem tente adivinhar os nomes."
)

# "Aluno #3", "Alunos #1, #2 e #3" ou, quando a IA esquece o "#", "Aluno 3".
# "Aluno 7 dias parado" não é o aluno 7.
_CITADOS = re.compile(
    r'(?P<lista>(?i:\balun[oa]s?\s+#\d+(?:(?:\s*,\s*|\s+e\s+|\s+ou\s+)(?:alun[oa]\s+)?#\d+)*))'
    r'|\bAluno (?P<so>\d{1,4})\b(?!\s*(?:%|dias?|semanas?|m[eê]s|vezes|treinos?))')


def _dobrar(texto):
    """Sem acento e minúsculo, com o MESMO tamanho (as posições valem no original)."""
    return ''.join((unicodedata.normalize('NFD', c)[0].lower() or c)[0] for c in texto)


class ApelidosDosAlunos:
    """Troca nomes por apelidos e de volta. `alunos`: lista de User."""

    def __init__(self, alunos, professor=None):
        self._nomes = [unicodedata.normalize('NFC', (a.nome_completo or a.username).strip()) for a in alunos]
        self._exatos = {}
        formas = {}
        primeiro_do_professor = _dobrar(unicodedata.normalize(
            'NFC', (professor.nome_completo or professor.username) if professor else '')).split()[:1]
        for n, nome in enumerate(self._nomes, 1):
            self._exatos.setdefault(nome, f'Aluno #{n}')
            partes = _dobrar(nome).split()
            if not partes:
                continue
            variantes = {' '.join(partes), f'{partes[0]} {partes[-1]}'}
            # Só o primeiro nome: não quando é também o do professor, que a
            # conversa cita o tempo todo ("Oi, Marcos").
            if partes[:1] != primeiro_do_professor:
                variantes.add(partes[0])
            for v in variantes:
                if len(v) >= 3 and v not in _PALAVRAS_COMUNS:
                    formas.setdefault(v, []).append(n)
        self._formas = formas
        self._busca = re.compile(r'(?<!\w)(?:' + '|'.join(
            re.escape(f).replace(r'\ ', r'\s+') for f in sorted(formas, key=len, reverse=True)
        ) + r')(?!\w)') if formas else None

    def __bool__(self):
        return bool(self._nomes)

    @classmethod
    def do_professor(cls, usuario, alvo_id=None):
        """Os alunos com vínculo ativo. `alvo_id`: aluno consultado (o admin
        pode consultar quem não é aluno dele)."""
        from models import db, AlunoProfessor, User

        alunos = []
        if usuario is not None and usuario.is_professor():
            alunos = (User.query.join(AlunoProfessor, AlunoProfessor.aluno_id == User.id)
                      .filter(AlunoProfessor.professor_id == usuario.id, AlunoProfessor.ativo.is_(True))
                      .order_by(User.id).all())
        if usuario is not None and alvo_id and alvo_id != usuario.id and all(a.id != alvo_id for a in alunos):
            alvo = db.session.get(User, alvo_id)
            if alvo is not None:
                alunos.append(alvo)
        return cls(alunos, usuario)

    def esconder(self, texto):
        """Pergunta ou histórico: nome completo, primeiro + último ou só o
        primeiro, com ou sem acento. Nome repetido vira 'Aluno #1 ou Aluno #2'."""
        if not texto or self._busca is None:
            return texto
        texto = unicodedata.normalize('NFC', texto)
        saida, fim = [], 0
        for m in self._busca.finditer(_dobrar(texto)):
            numeros = self._formas[' '.join(m.group().split())]
            saida += [texto[fim:m.start()], ' ou '.join(f'Aluno #{n}' for n in numeros)]
            fim = m.end()
        return ''.join(saida) + texto[fim:]

    def esconder_dados(self, valor):
        """Cópia dos dados reais com todo campo que é um nome de aluno trocado."""
        if isinstance(valor, dict):
            return {k: self.esconder_dados(v) for k, v in valor.items()}
        if isinstance(valor, (list, tuple)):
            return [self.esconder_dados(v) for v in valor]
        if isinstance(valor, str):
            return self._exatos.get(unicodedata.normalize('NFC', valor.strip()), valor)
        return valor

    def mostrar(self, texto):
        """Resposta da IA com os nomes de volta."""
        if not texto or not self._nomes:
            return texto

        def nome(numero, original):
            n = int(numero)
            return self._nomes[n - 1] if 1 <= n <= len(self._nomes) else original

        def trocar(m):
            if m.group('so'):
                return nome(m.group('so'), m.group())
            sem_rotulo = re.sub(r'(?i)\balun[oa]s?\s+(?=#)', '', m.group())
            return re.sub(r'#(\d+)', lambda x: nome(x.group(1), 'Aluno ' + x.group()), sem_rotulo)

        # Uma passada só: um nome já devolvido não é lido de novo.
        return _CITADOS.sub(trocar, texto)
