"""Todo aviso de confirmação precisa de cor para o botão "Sim": com o estilo
"primary" sem regra no CSS, "Sim, clonar" ficava branco sobre branco."""
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]


def test_toda_variante_usada_tem_cor():
    usadas = {'danger', 'warning'}   # padrões de fl-confirm.js
    for pasta, padrao in (('templates', '*.html'), ('static/js', '*.js')):
        for arquivo in (RAIZ / pasta).rglob(padrao):
            if arquivo.name.endswith('.min.js'):
                continue
            texto = arquivo.read_text(encoding='utf-8')
            usadas |= set(re.findall(r'data-confirm-variant="([a-z]+)"', texto))
    css = (RAIZ / 'static/css/base.css').read_text(encoding='utf-8')
    for parte in ('content', 'icon', 'btn-primary'):
        com_cor = set(re.findall(rf'\.fl-confirm-{parte}\.variant-([a-z]+) \{{', css))
        assert usadas <= com_cor, f'{parte}: sem cor para {sorted(usadas - com_cor)}'
