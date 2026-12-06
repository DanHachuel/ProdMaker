"""Banco de dados — fachada sobre dbengine (SQLite padrao, PostgreSQL/Supabase via DATABASE_URL).

Esquema unico para os dois engines. Todas as tabelas carregam `user_id` (preparacao
multi-tenant — hoje vazio). `ensure_db()` cria o que falta e aplica ALTERs de migracao.
"""
import logging
import sqlite3
import time
from contextlib import contextmanager
from functools import wraps

from .dbengine import (
    DEV_USER_ID,
    add_column_if_missing,
    is_postgres,
    now_str,  # noqa: F401  (reexportado para os servicos)
    row_to_dict,  # noqa: F401  (reexportado para os servicos)
)

# ---------------------------------------------------------------------------
# Esquema — SQLite DDL; para PostgreSQL as mesmas definicoes sao traduzidas.
# ---------------------------------------------------------------------------

TABLES = {
    "produtos": """
        CREATE TABLE IF NOT EXISTS produtos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            nome TEXT NOT NULL,
            plataforma TEXT NOT NULL DEFAULT 'Outro',
            link_afiliado TEXT NOT NULL DEFAULT '',
            comissao REAL NOT NULL DEFAULT 0,
            preco REAL NOT NULL DEFAULT 0,
            nicho TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'em_analise',
            analysis TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    "infoprodutos": """
        CREATE TABLE IF NOT EXISTS infoprodutos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            titulo TEXT NOT NULL,
            formato TEXT NOT NULL DEFAULT 'E-book',
            nicho TEXT NOT NULL DEFAULT '',
            modo TEXT NOT NULL DEFAULT 'rapido',
            provider TEXT NOT NULL DEFAULT '',
            pdf_path TEXT NOT NULL DEFAULT '',
            md_path TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "paginas": """
        CREATE TABLE IF NOT EXISTS paginas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            titulo TEXT NOT NULL,
            tipo TEXT NOT NULL,
            produto_id INTEGER,
            dominio_id INTEGER,
            idioma TEXT NOT NULL DEFAULT 'Portugues',
            html_path TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'rascunho',
            published_url TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    "dominios": """
        CREATE TABLE IF NOT EXISTS dominios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            nome TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'pendente',
            cf_zone_id TEXT NOT NULL DEFAULT '',
            ns_data TEXT NOT NULL DEFAULT '',
            a_data TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    "visitas": """
        CREATE TABLE IF NOT EXISTS visitas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            event TEXT NOT NULL DEFAULT '',
            page TEXT NOT NULL DEFAULT '',
            gclid TEXT NOT NULL DEFAULT '',
            utm_source TEXT NOT NULL DEFAULT '',
            utm_medium TEXT NOT NULL DEFAULT '',
            utm_campaign TEXT NOT NULL DEFAULT '',
            ref TEXT NOT NULL DEFAULT '',
            ip TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT '',
            extra TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "vendas": """
        CREATE TABLE IF NOT EXISTS vendas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            fonte TEXT NOT NULL DEFAULT 'manual',
            produto_id INTEGER,
            produto_nome TEXT NOT NULL DEFAULT '',
            transacao_id TEXT NOT NULL DEFAULT '',
            comprador_email TEXT NOT NULL DEFAULT '',
            valor REAL NOT NULL DEFAULT 0,
            comissao REAL NOT NULL DEFAULT 0,
            gclid TEXT NOT NULL DEFAULT '',
            utm_source TEXT NOT NULL DEFAULT '',
            utm_medium TEXT NOT NULL DEFAULT '',
            utm_campaign TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'aprovada',
            conversao_status TEXT NOT NULL DEFAULT 'pendente',
            conversao_erro TEXT NOT NULL DEFAULT '',
            gclid_match TEXT NOT NULL DEFAULT '',
            raw TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "palavras": """
        CREATE TABLE IF NOT EXISTS palavras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            produto_id INTEGER,
            produto_nome TEXT NOT NULL DEFAULT '',
            tipo TEXT NOT NULL DEFAULT 'positiva',
            texto TEXT NOT NULL,
            correspondencia TEXT NOT NULL DEFAULT 'frase',
            origem TEXT NOT NULL DEFAULT 'ia',
            created_at TEXT NOT NULL
        )
    """,
    "campanhas": """
        CREATE TABLE IF NOT EXISTS campanhas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            produto_id INTEGER,
            plataforma TEXT NOT NULL DEFAULT 'google',
            nome TEXT NOT NULL,
            objetivo TEXT NOT NULL DEFAULT '',
            cpa_alvo REAL NOT NULL DEFAULT 0,
            orcamento_diario REAL NOT NULL DEFAULT 0,
            keywords_json TEXT NOT NULL DEFAULT '[]',
            negativas_json TEXT NOT NULL DEFAULT '[]',
            criativos_json TEXT NOT NULL DEFAULT '[]',
            plano_json TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'rascunho',
            resultado_json TEXT NOT NULL DEFAULT '',
            erro TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    "lancamentos": """
        CREATE TABLE IF NOT EXISTS lancamentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            produto_id INTEGER,
            etapa_atual INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'em_andamento',
            dados_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
    """,
    "notificacoes": """
        CREATE TABLE IF NOT EXISTS notificacoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            event TEXT NOT NULL DEFAULT '',
            titulo TEXT NOT NULL DEFAULT '',
            mensagem TEXT NOT NULL DEFAULT '',
            canal TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pendente',
            erro TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "pins": """
        CREATE TABLE IF NOT EXISTS pins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            produto_id INTEGER,
            titulo TEXT NOT NULL,
            descricao TEXT NOT NULL DEFAULT '',
            texto_imagem TEXT NOT NULL DEFAULT '',
            sugestao_imagem TEXT NOT NULL DEFAULT '',
            board TEXT NOT NULL DEFAULT '',
            link TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'ideia',
            provider TEXT NOT NULL DEFAULT '',
            erro TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "investimentos": """
        CREATE TABLE IF NOT EXISTS investimentos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            data TEXT NOT NULL DEFAULT '',
            valor REAL NOT NULL DEFAULT 0,
            fonte TEXT NOT NULL DEFAULT 'manual',
            observacao TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "ips_bloqueados": """
        CREATE TABLE IF NOT EXISTS ips_bloqueados (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            ip TEXT NOT NULL,
            motivo TEXT NOT NULL DEFAULT 'manual',
            origem TEXT NOT NULL DEFAULT 'sqlite',
            created_at TEXT NOT NULL
        )
    """,
    "fraude_eventos": """
        CREATE TABLE IF NOT EXISTS fraude_eventos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            ip TEXT NOT NULL,
            page TEXT NOT NULL DEFAULT '',
            created_epoch REAL NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
    """,
    "assinaturas": """
        CREATE TABLE IF NOT EXISTS assinaturas (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            plano TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            stripe_ref TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'checkout',
            current_period_end TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "email_sequencias": """
        CREATE TABLE IF NOT EXISTS email_sequencias (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            nome TEXT NOT NULL,
            gatilho TEXT NOT NULL DEFAULT 'manual',
            assunto TEXT NOT NULL,
            corpo TEXT NOT NULL,
            ativo INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL
        )
    """,
    "email_envios": """
        CREATE TABLE IF NOT EXISTS email_envios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL DEFAULT '00000000-0000-0000-0000-000000000000',
            sequencia_id INTEGER NOT NULL DEFAULT 0,
            destino TEXT NOT NULL DEFAULT '',
            assunto TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pendente',
            erro TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        )
    """,
    "usuarios": """
        CREATE TABLE IF NOT EXISTS usuarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT NOT NULL UNIQUE,
            email TEXT NOT NULL DEFAULT '',
            role TEXT NOT NULL DEFAULT 'user',
            created_at TEXT NOT NULL
        )
    """,
}

ALL_TABLES = list(TABLES.keys())


def _pg_ddl(sqlite_ddl: str) -> str:
    """Traduz o DDL SQLite para PostgreSQL."""
    return sqlite_ddl.replace("INTEGER PRIMARY KEY AUTOINCREMENT", "BIGSERIAL PRIMARY KEY")


def get_db():
    from .dbengine import connect

    return connect()


# ---------------------------------------------------------------------------
# CAMADA 2 — escrita com BEGIN IMMEDIATE (hotfix 0.1.63)
#
# No modo DEFERRED (padrão do sqlite3) a transação só começa no primeiro
# comando: se a rota LÊ e depois ESCREVE, o SQLite precisa PROMOVER o lock de
# leitura para escrita — e se outra conexão escreveu nesse intervalo, a promoção
# falha com "database is locked" (busy_timeout NÃO ajuda nesse caso).
# BEGIN IMMEDIATE pega o lock de escrita desde o início: a promoção não existe.
# isolation_level=None (autocommit do driver) é obrigatório para controlar a
# transação manualmente.
# ---------------------------------------------------------------------------
@contextmanager
def write_db():
    """Conexão de ESCRITA: BEGIN IMMEDIATE + COMMIT/ROLLBACK explícitos."""
    from .dbengine import connect

    conn = connect()
    anterior = conn.isolation_level
    conn.isolation_level = None  # controle manual da transação
    try:
        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
            conn.execute("COMMIT")
        except BaseException:
            try:
                conn.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise
    finally:
        try:
            conn.isolation_level = anterior
        except sqlite3.Error:
            pass
        conn.close()


# ---------------------------------------------------------------------------
# CAMADA 3 — retry com backoff exponencial (hotfix 0.1.63)
#
# Mesmo com WAL + BEGIN IMMEDIATE, em concorrência alta um lock pode passar do
# busy_timeout (commit lento). Sem retry a rota devolve 500; com retry o
# usuário não vê o erro. Só lock/busy são tentados — qualquer outro
# OperationalError propaga na hora (não é concorrência).
# ---------------------------------------------------------------------------
def with_db_retry(max_retries: int = 5, base_delay: float = 0.1):
    """Decorator: reexecuta a função em "database is locked"/"database is busy"."""

    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            ultimo = None
            for tentativa in range(max_retries):
                try:
                    return func(*args, **kwargs)
                except sqlite3.OperationalError as exc:
                    ultimo = exc
                    mensagem = str(exc).lower()
                    if "locked" not in mensagem and "busy" not in mensagem:
                        raise  # não é contenção: propaga o erro real
                    espera = base_delay * (2**tentativa)  # 0.1, 0.2, 0.4, 0.8, 1.6s
                    logging.getLogger("app").warning(
                        "DB locked/busy — nova tentativa em %.1fs (%d/%d)",
                        espera,
                        tentativa + 1,
                        max_retries,
                    )
                    time.sleep(espera)
            raise ultimo

        return wrapper

    return decorator


def _create_tables(conn) -> list[str]:
    """Cria todas as tabelas; erros por instrução são coletados, nunca abortam."""
    erros: list[str] = []
    if is_postgres():
        for nome, ddl in TABLES.items():
            try:
                conn.execute(_pg_ddl(ddl))
            except Exception as exc:  # noqa: BLE001
                erros.append(f"{nome}: {exc}")
        return erros
    for nome, ddl in TABLES.items():
        try:
            conn.execute(ddl)
        except sqlite3.DatabaseError as exc:
            erros.append(f"{nome}: {exc}")
    # Migracao: bancos criados antes da coluna user_id / das novas tabelas
    for table in ALL_TABLES:
        try:
            add_column_if_missing(conn, table, "user_id TEXT NOT NULL DEFAULT ''", "user_id")
        except Exception as exc:  # noqa: BLE001
            erros.append(f"user_id/{table}: {exc}")
    # Migracao especifica: dominio_id em paginas (hotfix 0.1.18)
    try:
        add_column_if_missing(conn, "paginas", "dominio_id INTEGER", "dominio_id")
    except Exception as exc:  # noqa: BLE001
        erros.append(f"dominio_id/paginas: {exc}")
    # Migracao multi-tenant (Fase 13): registros antigos sem user_id assumem o
    # UUID de DEV para continuar visíveis no modo local.
    for table in ALL_TABLES:
        if not table.isidentifier():
            continue  # nomes vêm do próprio esquema; evita SQL injection
        try:
            conn.execute(f"UPDATE {table} SET user_id = ? WHERE user_id = ?", (DEV_USER_ID, ""))
        except sqlite3.Error:
            pass
    for index in ("CREATE INDEX IF NOT EXISTS idx_vendas_gclid ON vendas (gclid)", "CREATE INDEX IF NOT EXISTS idx_visitas_gclid ON visitas (gclid)"):
        try:
            conn.execute(index)
        except sqlite3.DatabaseError:
            pass
    return erros


def _sqlite_file():
    from .dbengine import _sqlite_path

    return _sqlite_path()


_CORRUPCAO_MARCADORES = ("not a database", "malformed", "encrypted", "corrupt", "database disk image")


def _parece_corrupcao(exc: Exception) -> bool:
    texto = str(exc).lower()
    return any(marcador in texto for marcador in _CORRUPCAO_MARCADORES)


def _recriar_banco() -> None:
    arquivo = _sqlite_file()
    backup = arquivo.with_name(f"prodmaker.db.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        arquivo.rename(backup)
        print(f"[ProdMaker] Banco SQLite corrompido movido para: {backup.name} — recriando vazio.")
    except OSError:
        try:
            arquivo.unlink(missing_ok=True)
            print("[ProdMaker] Banco SQLite corrompido removido — recriando vazio.")
        except OSError:
            print("[ProdMaker] Banco SQLite corrompido e não pode ser removido.")
            return
    with get_db() as conn:
        _create_tables(conn)


def ensure_db() -> None:
    """Cria/migra o banco. Se o arquivo SQLite estiver CORROMPIDO, faz backup e recria
    (o Uvicorn nunca cai na inicialização por causa do banco)."""
    if is_postgres():
        with get_db() as conn:
            _create_tables(conn)
        return
    conn = get_db()
    try:
        try:
            _create_tables(conn)
            # Probe de integridade: leitura real detecta arquivo corrompido.
            conn.execute("SELECT COUNT(*) FROM produtos").fetchone()
            return
        except sqlite3.DatabaseError as exc:
            if not _parece_corrupcao(exc):
                # Erro de disco/permissão etc: não descarta o arquivo do usuário.
                print(f"[ProdMaker] Aviso na inicialização do banco: {exc}")
                return
            corrompido = True
    finally:
        # IMPORTANTE (Windows): o context manager do sqlite3 NÃO fecha a conexão;
        # sem close() o arquivo fica travado e o rename do recovery falha.
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass
    if not corrompido:
        return
    _recriar_banco()


ensure_db()
