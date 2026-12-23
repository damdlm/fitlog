# Avaliação Física: tela e corpo 3D

Fonte de `static/js/avaliacao-fisica.min.js`, usado em
`templates/aluno/avaliacao_fisica.html`. Não edite o `.min.js`: mude aqui e gere de novo.

```bash
cd frontend/avaliacao3d
npm ci
npm run build
```

O deploy não roda isso: o arquivo gerado vai no commit. O `package.json` fica nesta
pasta (e não na raiz) para a Railway continuar vendo só um projeto Python.

| Arquivo | O que faz |
|---|---|
| `tela.js` | Tela: medidas, composição, evolução, formulário e chamadas à API |
| `calc.js` | IMC, % de gordura (Jackson e Pollock 3 dobras; Deurenberg sem dobras) e faixas |
| `valida.js` | Erros de digitação: o que recusar, o que sugerir e o que pedir para conferir |
| `corpo.js` | Lê a malha e ajusta o corpo às circunferências digitadas |
| `pose.js` | Esqueleto, poses e respiração |
| `fina.js` | Malha fina e roupas (as posições das peças ficam em `PECAS`) |
| `relevo.js` | Músculos e dobras de gordura esculpidos no corpo; a intensidade vem do % de gordura e da musculatura |
| `danca.js` | Macarena: 16 tempos por volta, alvos das mãos presos ao corpo |
| `rosto.js` | Expressão e traços do rosto (a pintura de olhos, sobrancelha e boca fica em `cena.js`) |
| `cabelo.js` | Linha do cabelo e penteados |
| `cena.js` | Cena three.js: luz, câmera, tecido, fitas de medida |

As faixas aceitas em cada medida existem em `valida.js` (`FAIXAS`) e em
`services/avaliacao_fisica_service.py` (`FAIXAS`). Mudou uma, mude a outra (há teste).

## Testes

```bash
node --test frontend/avaliacao3d/testes/*.mjs     # regras, fórmulas e centenas de corpos
python -m tests.ux.avaliacao_fisica               # a tela no navegador, em 19 situações
pytest tests/integration/test_routes/test_avaliacao_fisica.py
```

O CI roda os três e confere se o `.min.js` do commit está em dia com a fonte.

## Dados e licenças

- `static/data/avaliacao3d/corpo-f.json` e `corpo-m.json`: malha e formas geradas a
  partir dos assets do **MakeHuman (CC0)**. Nenhum código do MakeHuman (AGPL) é usado.
- **three.js** (MIT): o aviso de licença vai dentro do arquivo gerado.
