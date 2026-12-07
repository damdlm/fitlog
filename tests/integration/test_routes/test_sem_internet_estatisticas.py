"""Achados da varredura de telas (tests/ux/varredura.py), dez/2026: sem
internet, os filtros das estatísticas rejeitavam o fetch sem tratamento
("Promise rejeitada" no relatório de erros do site)."""


def _ler(caminho):
    with open(caminho, encoding='utf-8') as f:
        return f.read().replace('\r\n', '\n')


def test_estatisticas_do_aluno_tratam_a_falha():
    html = _ler('templates/aluno/estatisticas.html')
    musculo = html.split('function carregarMusculoStats(params) {')[1].split('\n    }\n')[0]
    assert '.catch(() => {});' in musculo
    evolucao = html.split("fetch(comAluno(`/api/progresso?${params.toString()}`))")[1].split('\n    }\n')[0]
    assert "if (!r.ok) throw new Error('HTTP ' + r.status);" in evolucao
    assert ".catch(() => {\n                if (meu !== reqEvolucao) return;" in evolucao
    assert "document.getElementById('evolucaoVazio').style.display = 'flex';" in evolucao.split('.catch(')[-1]


def test_estatisticas_antiga_trata_a_falha():
    html = _ler('templates/stats/estatisticas.html')
    assert '.catch(() => {});' in html.split('function carregarEvolucao(treinoId) {')[1].split('\n    }\n')[0]


def test_preferencia_do_alarme_protegida():
    html = _ler('templates/register/registrar_treino.html')
    assert "try { alarmeAtivo = localStorage.getItem(ALARME_STORAGE_KEY) !== '0'; } catch (e)" in html
    assert "try { localStorage.setItem(ALARME_STORAGE_KEY, alarmeAtivo ? '1' : '0'); } catch (e)" in html


def test_varredura_no_ci():
    ci = _ler('.github/workflows/ci.yml')
    assert 'python -m tests.ux.varredura --cenarios cel' in ci
    for nome in ('aluno', 'professor', 'admin', 'fluxos'):
        assert f'- nome: {nome}\n' in ci
