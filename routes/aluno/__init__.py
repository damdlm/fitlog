from flask import Blueprint

aluno_bp = Blueprint('aluno', __name__, url_prefix='/aluno')

# Importar as rotas para registrá-las no blueprint
from . import main  # noqa: F401 (registra as rotas)
from . import exercicio  # noqa: F401 (registra as rotas)
from . import cadastro_treinos  # noqa: F401 (registra as rotas)
from . import versao  # noqa: F401 (registra as rotas)
from . import stats  # noqa: F401 (registra as rotas)
from . import ranking  # noqa: F401 (registra as rotas)
from . import mapa  # noqa: F401 (registra as rotas)
from . import avaliacao_fisica  # noqa: F401 (registra as rotas)
