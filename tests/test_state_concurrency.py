"""Teste de CI — State Concurrency Guard (SQLite "database is locked").

Regra (ver `.agents/skills/state-concurrency-guard/SKILL.md`) — 4 camadas de
defesa contra `sqlite3.OperationalError: database is locked`, travadas por este
teste (roda sozinho e no CI):

1. **PRAGMAs por conexão** (`dbengine.aplicar_pragmas_sqlite`):
   `journal_mode=WAL`, `busy_timeout=5000`, `synchronous=NORMAL`,
   `foreign_keys=ON` — leitores não bloqueiam escritor e vice-versa.
2. **Escrita com BEGIN IMMEDIATE** (`database.write_db`): evita a promoção
   leitura→escrita, que falha com "locked" mesmo com busy_timeout.
3. **Retry com backoff exponencial** (`database.with_db_retry`) nas rotas de
   escrita (e na leitura crítica do dashboard, onde o erro apareceu).
4. **I/O externo FORA da transação**: chamadas de LLM/HTTP/publicação nunca
   acontecem dentro de um `with get_db()/write_db()` (o lock é segurado até o
   COMMIT — I/O dentro dele é a receita do "database is locked").

Roda sozinho:  python tests/test_state_concurrency.py
Roda no pytest: pytest tests/test_state_concurrency.py
"""
import os
import sqlite3
import sys
import tempfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RAIZ)

DBENGINE = os.path.join(RAIZ, "app", "services", "dbengine.py")
DATABASE = os.path.join(RAIZ, "app", "services", "database.py")
ROTAS = {
    nome: os.path.join(RAIZ, "app", "api", nome)
    for nome in ("paginas.py", "dominios.py", "infoprodutos.py", "dashboard.py")
}

# chamadas de I/O externo que NUNCA podem rodar dentro de uma transação
IO_EXTERNO = ("publicar_pagina(", "gerar_pagina(", "clonar_url(", "verificar_dominio(", "notify_event(")


def _ler(caminho):
    with open(caminho, "r", encoding="utf-8") as handle:
        return handle.read()


def _banco_limpo():
    """Aponta PRODMAKER_HOME para um banco temporário e recarrega os módulos."""
    home = tempfile.mkdtemp()
    os.environ["PRODMAKER_HOME"] = home
    for mod in [m for m in list(sys.modules) if m.startswith("app.services") or m == "app"]:
        del sys.modules[mod]
    from app.services.database import ensure_db

    ensure_db()


def _bloco_with_que_contem(linhas, indice):
    """Indentação do `with` que contém a linha (None se não estiver dentro de um)."""
    indent = len(linhas[indice]) - len(linhas[indice].lstrip())
    for i in range(indice - 1, -1, -1):
        linha = linhas[i]
        if not linha.strip():
            continue
        indent_linha = len(linha) - len(linha.lstrip())
        if indent_linha >= indent:
            continue
        if linha.lstrip().startswith("with "):
            return indent_linha
        return None
    return None


# ---------------------------------------------------------------------------
# CAMADA 1 — PRAGMAs (teste FUNCIONAL: cria o banco e pergunta)
# ---------------------------------------------------------------------------

def test_pragmas_de_concorrencia_na_conexao():
    _banco_limpo()
    from app.services.database import get_db

    with get_db() as conn:
        modo = conn.execute("PRAGMA journal_mode").fetchone()[0]
        busy = conn.execute("PRAGMA busy_timeout").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    assert str(modo).lower() == "wal", f"journal_mode={modo} — sem WAL, escritor bloqueia leitores!"
    assert int(busy) >= 5000, f"busy_timeout={busy} (<5000) — lock falha rápido demais!"
    assert int(fk) == 1, "foreign_keys desligado — integridade referencial não protegida!"


def test_dbengine_aplica_pragmas():
    conteudo = _ler(DBENGINE)
    assert "aplicar_pragmas_sqlite" in conteudo, "Helper de PRAGMAs removido do dbengine!"
    for pragma in ("journal_mode=WAL", "busy_timeout", "synchronous=NORMAL", "foreign_keys=ON"):
        assert pragma in conteudo, f"PRAGMA obrigatorio removido: {pragma}"


# ---------------------------------------------------------------------------
# CAMADA 2 — BEGIN IMMEDIATE nas escritas (funcional)
# ---------------------------------------------------------------------------

def test_write_db_existe_e_usa_begin_immediate():
    from app.services.database import write_db

    assert callable(write_db), "write_db() removido!"
    conteudo = _ler(DATABASE)
    assert "BEGIN IMMEDIATE" in conteudo, "BEGIN IMMEDIATE removido — a promoção leitura->escrita volta a falhar!"
    assert "isolation_level = None" in conteudo, "write_db precisa de isolation_level=None para controlar a transação!"


def test_write_db_escreve_e_commita():
    _banco_limpo()
    from app.services.database import get_db, write_db

    with write_db() as conn:
        conn.execute(
            "INSERT INTO produtos (user_id, nome, created_at, updated_at) VALUES (?, ?, ?, ?)",
            ("u-conc", "teste-begin-immediate", "2026-12-05", "2026-12-05"),
        )
    with get_db() as conn:
        total = conn.execute("SELECT COUNT(*) FROM produtos WHERE nome = ?", ("teste-begin-immediate",)).fetchone()[0]
    assert total == 1, "write_db não commitou a escrita!"


# ---------------------------------------------------------------------------
# CAMADA 3 — retry com backoff (funcional)
# ---------------------------------------------------------------------------

def test_with_db_retry_reintenta_em_lock():
    from app.services.database import with_db_retry

    chamadas = {"n": 0}

    @with_db_retry(max_retries=4, base_delay=0.01)
    def falha_duas_vezes():
        chamadas["n"] += 1
        if chamadas["n"] <= 2:
            raise sqlite3.OperationalError("database is locked")
        return "ok"

    assert falha_duas_vezes() == "ok", "O retry não recuperou do 'database is locked'!"
    assert chamadas["n"] == 3, f"Retry fez {chamadas['n']} chamadas (esperado 3)!"


def test_with_db_retry_propaga_erro_que_nao_e_lock():
    from app.services.database import with_db_retry

    @with_db_retry(max_retries=3, base_delay=0.01)
    def erro_real():
        raise sqlite3.OperationalError("no such column: x")

    try:
        erro_real()
    except sqlite3.OperationalError as exc:
        assert "no such column" in str(exc), "Erro real foi mascarado pelo retry!"
        return
    raise AssertionError("Erro que NÃO é lock foi silenciosamente engolido!")


# ---------------------------------------------------------------------------
# CAMADA 4 — I/O externo FORA da transação (estrutural)
# ---------------------------------------------------------------------------

def test_io_externo_nunca_dentro_de_transacao():
    ofensores = []
    for nome, caminho in ROTAS.items():
        linhas = _ler(caminho).split("\n")
        for i, linha in enumerate(linhas):
            if not any(chamada in linha for chamada in IO_EXTERNO):
                continue
            if _bloco_with_que_contem(linhas, i) is not None:
                ofensores.append(f"{nome}:{i + 1}: {linha.strip()[:70]}")
    assert not ofensores, "I/O externo DENTRO de transação (lock segurado até o COMMIT): " + "; ".join(ofensores)


# ---------------------------------------------------------------------------
# Estrutura: rotas de escrita usam write_db + retry
# ---------------------------------------------------------------------------

def test_rotas_de_escrita_usam_write_db_e_retry():
    for nome in ("paginas.py", "dominios.py", "infoprodutos.py"):
        conteudo = _ler(ROTAS[nome])
        assert "with write_db() as conn:" in conteudo, f"{nome}: escrita sem BEGIN IMMEDIATE (with write_db)!"
        assert "with_db_retry" in conteudo, f"{nome}: rotas de escrita sem retry!"


def test_dashboard_tem_retry():
    """Onde o 'database is locked' apareceu (leitura agrega tudo): precisa de retry."""
    conteudo = _ler(ROTAS["dashboard.py"])
    assert "with_db_retry" in conteudo, "dashboard sem retry — a leitura volta a estourar 500 sob escrita!"


if __name__ == "__main__":
    testes = [
        test_pragmas_de_concorrencia_na_conexao,
        test_dbengine_aplica_pragmas,
        test_write_db_existe_e_usa_begin_immediate,
        test_write_db_escreve_e_commita,
        test_with_db_retry_reintenta_em_lock,
        test_with_db_retry_propaga_erro_que_nao_e_lock,
        test_io_externo_nunca_dentro_de_transacao,
        test_rotas_de_escrita_usam_write_db_e_retry,
        test_dashboard_tem_retry,
    ]
    falhas = 0
    for teste in testes:
        try:
            teste()
            print(f"[OK] {teste.__name__}")
        except AssertionError as exc:
            falhas += 1
            print(f"[FALHOU] {teste.__name__}: {exc}")
    print(f"\n{len(testes) - falhas}/{len(testes)} verificacoes passaram")
    sys.exit(1 if falhas else 0)