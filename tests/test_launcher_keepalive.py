"""Teste de CI — regra inviolável da arquitetura do launcher (Windows/MobaXterm).

Modelo "MORTE CASADA" (hotfix 0.1.62 — regra do usuário, dono do produto):
o ProdMaker é um SaaS de TERMINAL. O terminal FICA TRAVADO e o Ctrl+C (ou fechar
a janela) encerra Node E Python juntos, de forma limpa.

Este teste falha se qualquer uma dessas regras quebrar:

1. PROIBIDO `detached: true` e `child.unref()` no spawn do Python — o modelo
   daemon causou terminal "solto" e Ctrl+C morto. O Python é FILHO DIRETO.
2. OBRIGATÓRIO travar o terminal com `readline` (mais a ÂNCORA global).
3. OBRIGATÓRIO mapear SIGINT para o encerramento limpo (encerrarSessao ->
   taskkill /F /T no filho + process.exit(0)).
4. OBRIGATÓRIA a morte casada: saída do Node leva o filho junto; morte do filho
   avisa ([ERRO FATAL]) e encerra o launcher junto. Sem watchdog de restart.
5. PROIBIDO o proxy Node de UI: quem serve a porta pública é o PYTHON.

Proteções permanentes verificadas: binário base + PYTHONPATH (janela preta),
CREATE_NEW_PROCESS_GROUP (Ctrl+C limpo), windowsHide, stdio em arquivo, guarda
anti-EPIPE, SIGHUP absorvido, crash.log/heartbeat/debug.log em APPEND, lock
global com stop silencioso e kill de instâncias antigas no run.

Roda sozinho:  python tests/test_launcher_keepalive.py
Roda no pytest: pytest tests/test_launcher_keepalive.py
"""
import os
import re
import sys

LAUNCHER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts", "cli.mjs")
MAIN_PY = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "app", "main.py")


def _conteudo() -> str:
    with open(LAUNCHER, "r", encoding="utf-8") as handle:
        return handle.read()


def _codigo_sem_comentario() -> str:
    """O cli.mjs sem comentários — usado nas proibições (a flag proibida não pode
    existir nem escondida em documentação do próprio arquivo)."""
    c = _conteudo()
    c = re.sub(r"/\*.*?\*/", "", c, flags=re.S)
    c = re.sub(r"^\s*//.*$", "", c, flags=re.M)
    return c


# ---------------------------------------------------------------------------
# 1) PROIBIÇÕES EXPRESSAS (o teste TEM DE FALHAR se violadas)
# ---------------------------------------------------------------------------

def test_proibido_detached_no_spawn_do_python():
    codigo = _codigo_sem_comentario()
    assert "detached: true" not in codigo, \
        "PROIBIDO detached: true no launcher — o modelo daemon causou terminal solto e Ctrl+C morto!"


def test_proibido_unref_no_spawn_do_python():
    codigo = _codigo_sem_comentario()
    assert ".unref()" not in codigo, \
        "PROIBIDO .unref() no launcher — o Python é FILHO DIRETO e morre junto com o Node!"


def test_readline_trava_o_terminal():
    """Sem readline o PTY do MobaXterm devolve o prompt (o listen/ÂNCORA sozinhos
    não seguravam). O readline É obrigatório."""
    content = _conteudo()
    assert 'import readline from "node:readline"' in content, "Import do readline removido!"
    assert "readline.createInterface" in content, "readline.createInterface removido — o terminal volta sozinho ao prompt!"
    assert "input: process.stdin" in content, "Readline não escuta o stdin!"
    assert "output: process.stdout" in content, "Readline não escreve no terminal!"


def test_sigint_mapeado_para_exit():
    """O Ctrl+C DEVE encerrar: handler de SIGINT -> encerrarSessao (taskkill no
    filho) -> process.exit(0). Pelo processo E pelo readline (que pode interceptar)."""
    content = _conteudo()
    assert 'process.on("SIGINT", () => encerrarSessao' in content, \
        "SIGINT (Ctrl+C) não está mapeado para o encerramento!"
    assert 'rl.on("SIGINT"' in content, "Ctrl+C do readline não está mapeado!"
    assert "encerrarSessao" in content, "Função de encerramento limpo removida!"
    assert 'process.exit(0)' in content, "Saída limpa (exit 0) removida do encerramento!"
    assert '["/PID", String(pid), "/F", "/T"]' in content, "taskkill /PID /F /T removido (filho ficaria órfão)!"


# ---------------------------------------------------------------------------
# 2) MORTE CASADA
# ---------------------------------------------------------------------------

def test_filho_direto_morre_junto():
    """Spawn NATIVO, com cwd no runtime, windowsHide, grupo próprio e stdio em
    arquivo — e SEM daemon: qualquer saída do Node leva o filho junto."""
    content = _conteudo()
    assert "nodeSpawn(bin, pythonArgsFor(bin)" in content, "Spawn nativo do Python removido!"
    assert "cwd: rt" in content, "Python não executa do .runtime!"
    assert "windowsHide: true" in content, "windowsHide removido — voltam as janelas de CMD!"
    assert 'stdio: ["ignore", logFd, logFd]' in content, "stdio em arquivo (app.log) removido!"
    assert "0x00000200" in content or "CREATE_NEW_PROCESS_GROUP" in content, "Grupo de processos próprio removido!"
    assert 'process.on("exit", derrubarJunto)' in content, "Morte casada no exit do launcher removida!"


def test_sem_watchdog_de_restart():
    """No modelo morte casada NÃO existe watchdog de restart: subiu -> servindo;
    morreu -> os dois juntos (comportamento previsível)."""
    codigo = _codigo_sem_comentario()
    assert "MAX_REINICIOS" not in codigo, "Watchdog de restart reintroduzido — o modelo daemon voltou!"
    assert "FALHAS_PARA_REINICIAR" not in codigo, "Gatilho do watchdog reintroduzido — o modelo daemon voltou!"
    assert "backendJaRodando" not in codigo, "Reaproveitamento de daemon reintroduzido!"


def test_alarme_quando_filho_morre():
    """Morte do filho NÃO passa em silêncio: [ERRO FATAL] imediato + últimas
    linhas do app.log, e o launcher encerra JUNTO."""
    content = _conteudo()
    assert "[ERRO FATAL] O servidor Python morreu" in content, "Alarme de morte do filho removido!"
    assert 'filhoAtual.on("exit"' in content or 'filho.on("exit"' in content, "Vigia do exit do filho removida!"
    assert "morte casada" in content.lower(), "Comportamento de morte casada (encerrar junto) removido!"


def test_sem_proxy_node_de_ui():
    """Quem serve a UI na porta pública é o PYTHON. O proxy Node de UI (que morria
    com o launcher e complicava o ciclo de vida) NÃO pode voltar."""
    codigo = _codigo_sem_comentario()
    content = _conteudo()
    assert "listenUi(" not in codigo, "Proxy Node de UI reintroduzido (a UI morreria com o launcher)!"
    assert "proxyApi" not in codigo, "Proxy de API reintroduzido!"
    assert "spawnDaemon(home, rt, port)" in content, "O Python não está subindo na porta pública!"


def test_terminal_fechado_encerra_os_dois():
    """Fechamento REAL da janela (close do readline com stdin.isTTY) encerra os
    dois juntos; em stdin NÃO-tty (pipe/CI) o EOF precoce NÃO derruba nada."""
    content = _conteudo()
    assert "Terminal fechado. Encerrando" in content, "Mensagem de encerramento no close removida!"
    assert "process.stdin.isTTY" in content, "Guard isTTY removido — EOF de pipe derrubaria o launcher!"
    assert "launcher mantido" in content, "Ramo não-tty (EOF precoce não encerra) removido!"


# ---------------------------------------------------------------------------
# 3) Proteções permanentes
# ---------------------------------------------------------------------------

def test_ancora_keepalive_timer_maximo():
    content = _conteudo()
    assert "KEEPALIVE_INTERVAL_MS = 2147483647" in content, "Âncora com o timer máximo removida!"
    assert "manterLauncherVivo" in content, "Função da âncora removida!"


def test_ancora_nao_usa_unref():
    content = _conteudo()
    linha = next((l for l in content.split("\n") if "setInterval(() => {}, KEEPALIVE_INTERVAL_MS)" in l), "")
    assert linha.strip(), "Linha da âncora não encontrada!"
    assert ".unref()" not in linha, "A âncora levou .unref() — o Event Loop pode drenar!"


def test_stdin_resume_mantem_tty():
    content = _conteudo()
    assert "process.stdin.resume()" in content, "stdin.resume() removido!"


def test_python_base_com_pythonpath():
    content = _conteudo()
    assert "pyvenv.cfg" in content, "Leitura do Python base (pyvenv.cfg) removida!"
    assert "PYTHONPATH" in content, "PYTHONPATH do venv removido — o base não acha as dependências!"
    assert "pythonBaseBin" in content, "Função do binário base removida!"


def test_sem_cross_spawn_no_caminho_critico():
    content = _conteudo()
    assert "nodeSpawn(bin" in content, "Python voltou a usar cross-spawn (wrapper cmd.exe)!"
    assert "LIKE '%-m app.main%'" not in content, "Varredura CIM genérica (cross-fire entre projetos) reintroduzida!"


def test_guarda_da_consola_e_isolamento():
    content = _conteudo()
    assert "guardConsoleStream(process.stdout)" in content, "Guarda do stdout removida!"
    assert "guardConsoleStream(process.stderr)" in content, "Guarda do stderr removida!"


def test_sighup_absorvido_sigint_sigtermin_encerram():
    content = _conteudo()
    assert 'process.on("SIGHUP", () => launcherDbg' in content, "SIGHUP deixou de ser absorvido (perder foco derruba o app)!"
    assert 'process.on("SIGTERM", () => encerrarSessao' in content, "SIGTERM não encerra via encerrarSessao!"
    assert "ABSORVIDO" in content, "Absorção de sinal (log-only) removida!"


def test_sinais_encerramento_limpo():
    content = _conteudo()
    assert "encerrarSessao" in content, "Encerramento gracioso removido!"


def test_comandos_terminais_encerram_explicito():
    """install/doctor/stop PRECISAM encerrar com process.exit(0) explícito —
    senão ficariam pendurados com a ÂNCORA global no ar."""
    content = _conteudo()
    for cmd in ("commandInstall", "commandDoctor", "commandStop"):
        i = content.find(f"async function {cmd}")
        assert i > 0, f"{cmd} removido!"
        bloco = content[i : content.find("\n}\n", i)]
        assert "process.exit(0)" in bloco, f"{cmd} não encerra explicitamente!"


def test_interceptor_de_saida_crash_log():
    content = _conteudo()
    assert "crash.log" in content, "Interceptor de saída (crash.log) removido!"
    assert "rastro de saida" in content, "Stack da saída não está sendo gravado!"


def test_heartbeat_datavel():
    content = _conteudo()
    assert "launcher-heartbeat" in content, "Heartbeat removido — morte por kill externo fica sem data!"


def test_debug_log_append_nao_sobrescreve():
    content = _conteudo()
    assert "appendFileSync(LAUNCHER_DEBUG_LOG" in content, "Debug log voltou a sobrescrever!"
    assert "1024 * 1024" in content, "Rotação por tamanho do debug log removida!"


def test_lock_global_prodmaker_pid():
    content = _conteudo()
    assert "prodmaker.pid" in content, "Lock global storage/prodmaker.pid removido!"
    assert "escreverPidGlobal" in content, "Escrita do lock removida!"
    assert "lerPidGlobal" in content, "Leitura do lock removida!"


def test_stop_mata_com_taskkill_silencioso():
    content = _conteudo()
    assert "taskkill" in content, "taskkill removido do stop!"
    assert "commandStop" in content, "Comando stop removido!"


def test_run_mata_instancias_antigas():
    content = _conteudo()
    assert "matarInstanciasAntigas" in content, "Kill preventivo de instâncias antigas removido!"
    assert "pidDaPorta" in content, "Varredura de portas removida!"


def test_matar_tem_travas_anti_auto_sabotagem():
    content = _conteudo()
    assert "pidsAncestrais" in content, "Proteção de ancestrais removida!"
    assert "processoEhNosso" in content, "Prova de posse antes de matar removida!"
    assert "KILL-BLOQUEADO" in content, "Log de kill bloqueado removido!"


def test_espelho_de_logs_do_filho():
    """O terminal ACOMPANHA o Python: linhas novas de app.log ecoadas com o
    prefixo [daemon]. Proibido stdio 'pipe' para isso."""
    content = _conteudo()
    assert "espelharLogsDoDaemon" in content, "Espelho do log do filho removido — terminal cego!"
    assert "[daemon] " in content, "Prefixo [daemon] do espelho removido!"


def test_app_registra_prova_de_boot():
    with open(MAIN_PY, "r", encoding="utf-8") as handle:
        content = handle.read()
    assert "ouvindo em http://127.0.0.1" in content, "Prova de boot no app.log removida!"
    assert "app.log" in content, "Escrita da prova de boot no app.log removida!"


if __name__ == "__main__":
    testes = [
        test_proibido_detached_no_spawn_do_python,
        test_proibido_unref_no_spawn_do_python,
        test_readline_trava_o_terminal,
        test_sigint_mapeado_para_exit,
        test_filho_direto_morre_junto,
        test_sem_watchdog_de_restart,
        test_alarme_quando_filho_morre,
        test_sem_proxy_node_de_ui,
        test_terminal_fechado_encerra_os_dois,
        test_ancora_keepalive_timer_maximo,
        test_ancora_nao_usa_unref,
        test_stdin_resume_mantem_tty,
        test_python_base_com_pythonpath,
        test_sem_cross_spawn_no_caminho_critico,
        test_guarda_da_consola_e_isolamento,
        test_sighup_absorvido_sigint_sigtermin_encerram,
        test_sinais_encerramento_limpo,
        test_comandos_terminais_encerram_explicito,
        test_interceptor_de_saida_crash_log,
        test_heartbeat_datavel,
        test_debug_log_append_nao_sobrescreve,
        test_lock_global_prodmaker_pid,
        test_stop_mata_com_taskkill_silencioso,
        test_run_mata_instancias_antigas,
        test_matar_tem_travas_anti_auto_sabotagem,
        test_espelho_de_logs_do_filho,
        test_app_registra_prova_de_boot,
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