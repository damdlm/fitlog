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
| `corpo.js` | Lê a malha e ajusta o corpo às circunferências digitadas |
| `pose.js` | Esqueleto, poses e respiração |
| `fina.js` | Malha fina e roupas (as posições das peças ficam em `PECAS`) |
| `cabelo.js` | Penteados |
| `cena.js` | Cena three.js: luz, câmera, tecido, fitas de medida |

As faixas aceitas em cada medida existem aqui (`INFO`/`LIM` em `tela.js`) e em
`services/avaliacao_fisica_service.py` (`FAIXAS`). Mudou uma, mude a outra.

## Dados e licenças

- `static/data/avaliacao3d/corpo-f.json` e `corpo-m.json`: malha e formas geradas a
  partir dos assets do **MakeHuman (CC0)**. Nenhum código do MakeHuman (AGPL) é usado.
- **three.js** (MIT): o aviso de licença vai dentro do arquivo gerado.
