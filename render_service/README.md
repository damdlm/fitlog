# Serviço de imagens (render_service)

Transforma HTML em PNG com Chromium (Playwright). O web usa para as imagens de
compartilhar (`services/arte_compartilhar.py` → `POST /render`). Fica num
serviço separado porque o Chromium consome várias centenas de MB de memória.

## Railway

- Serviço novo no mesmo projeto, a partir deste repositório, com
  **Root Directory = `render_service`** (o `railway.json` daqui aponta o Dockerfile).
- Variáveis do serviço: `RENDER_TOKEN` (segredo longo) e, opcional,
  `RENDER_CONCORRENCIA` (padrão 2 imagens ao mesmo tempo).
- **Sem domínio público**: o web chama pela rede privada.
- Variáveis no serviço **web**:
  - `RENDER_URL=http://<nome-do-serviço>.railway.internal:8080`
  - `RENDER_TOKEN=` o mesmo segredo.

Sem `RENDER_URL`, o web em desenvolvimento usa o Playwright da própria máquina
(se instalado); em produção responde 503 ("tente de novo").

## Local

```bash
cd render_service
pip install -r requirements.txt && playwright install chromium
RENDER_TOKEN=teste python app.py   # porta 8080
```
