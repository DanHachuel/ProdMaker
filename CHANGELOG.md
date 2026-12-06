# Changelog — ProdMaker

Todas as versões seguem a etiqueta visual `MAJOR.MINOR.PATCH` com patch de dois dígitos
(o registry NPM normaliza `0.1.00` → `0.1.0`).

## 0.1.64 — 2026-12-06

- **BLINDAGEM NO CI — o guard das 4 camadas anti "database is locked" agora
  roda no pipeline.** A `0.1.63` implementou as 4 camadas
  (`tests/test_state_concurrency.py`), mas o workflow `Publish npm package` só
  rodava os guards do launcher e do runtime — a trava não protegia a publicação.
- `.github/workflows/publish-npm.yml`: novo step **`State concurrency guard
  (anti database-is-locked)`** (`python3 tests/test_state_concurrency.py`) antes
  do `Publish to npm` — se qualquer uma das 4 camadas quebrar, o job ABORTA e o
  npm NÃO é publicado (equivalente aos outros dois guards).
- **Correção de pipeline (a 0.1.64 teve o primeiro publish ABORTADO pelo próprio
  guard — o comportamento esperado da trava):** os guards de concorrência
  IMPORTAM o backend (`app.services.database -> dbengine -> store -> fastapi`) e
  o CI não instalava dependências Python, então o import falhava por motivo
  errado. Novo step **`Install Python dependencies for guards`**
  (`pip install fastapi "uvicorn[standard]"`) antes dos guards.
- Escopo do código: idêntico ao da 0.1.63 (PRAGMAs WAL/busy_timeout/
  synchronous/foreign_keys, `write_db` com BEGIN IMMEDIATE, `with_db_retry` com
  backoff e I/O externo fora da transação) — só o bump de versão.
- Testes: 27/27 (launcher) + 5/5 (runtime) + 9/9 (concorrência, agora também no
  CI antes do publish).
- Bump: `0.1.64` (`package.json`, `scripts/cli.mjs`, `app/main.py` + canonical).

## 0.1.63 — 2026-12-05

- **HOTFIX CRÍTICO — fim do `sqlite3.OperationalError: database is locked`**
  (registrado em `app/api/dashboard.py:35` sob escrita concorrente). O SQLite
  rodava no modo padrão (`rollback-journal`), onde um escritor bloqueia todos os
  leitores, e sem `busy_timeout` — em um SaaS com requisições concorrentes, a
  leitura falhava na hora.
- **4 camadas de defesa, todas travadas por teste (`tests/test_state_concurrency.py`,
  9 verificações — antes era só um placeholder):**
  1. **PRAGMAs por conexão** (`dbengine.aplicar_pragmas_sqlite`, chamada pelo
     `connect()`): `journal_mode=WAL` (leitores não bloqueiam escritor e
     vice-versa), `busy_timeout=5000` (espera antes de falhar),
     `synchronous=NORMAL` (seguro em WAL, muito menos fsync) e `foreign_keys=ON`
     (o SQLite é OFF por padrão). Teste FUNCIONAL cria o banco e pergunta os
     PRAGMAs (não é checagem de texto).
  2. **`write_db()` com `BEGIN IMMEDIATE`** (`app/services/database.py`): toda
     rota que INSERT/UPDATE/DELETE agora usa `with write_db() as conn:` —
     `isolation_level=None` + BEGIN/COMMIT/ROLLBACK explícitos. Evita a promoção
     leitura→escrita, que falha com "locked" e para a qual o busy_timeout NÃO
     ajuda. Aplicado em `paginas.py`, `dominios.py` e `infoprodutos.py`.
  3. **`with_db_retry()`** (backoff 0.1→1.6s, 5 tentativas): decorator nas rotas
     de escrita e na leitura crítica do `dashboard` (onde o erro apareceu). Só
     "locked"/"busy" são reintentados — qualquer outro `OperationalError`
     propaga na hora (testado).
  4. **I/O externo FORA da transação**: já era o padrão do código
     (`publicar_pagina`/`gerar_pagina`/`clonar_url`/`notify_event` rodam fora do
     `with`) — agora fica TRAVADO por um teste estrutural que falha se qualquer
     chamada de I/O entrar dentro de um bloco `with`.
- **`.agents/skills/state-concurrency-guard/SKILL.md`** reescita com as 4
  camadas obrigatórias e a proibição de I/O dentro de transação.
- Validado ponta a ponta: PRAGMAs conferidos no banco real (`journal_mode=wal`,
  `busy_timeout=5000`, `foreign_keys=1`); `write_db` grava e commita; retry
  recupera de lock e propaga erro real; app no ar com `/api/health`,
  `/api/version`, `/api/dashboard` (a rota que estourava) e `/api/paginas` em
  **200**. Testes: 27/27 (launcher) + 5/5 (runtime) + 9/9 (concorrência).
- Bump: `0.1.63` (`package.json`, `scripts/cli.mjs`, `app/main.py` + canonical).

## 0.1.62 — 2026-12-05

- **FIM DO MODELO DAEMON + Ctrl+C OBRIGATÓRIO (regra do dono do produto).**
  Regressão grave nas versões 0.1.5x: o terminal voltava sozinho ao
  `PS C:\...>` e o Ctrl+C não encerrava — causados pelo modelo "daemon"
  (`detached: true` + `child.unref()`). O ProdMaker é um SaaS de **terminal**:
  o terminal FICA TRAVADO e o Ctrl+C (ou fechar a janela) encerra Node **E**
  Python juntos, limpo.
- **`scripts/cli.mjs` — morte casada:**
  - `spawnDaemon`: **removidos `detached: true` e `child.unref()`** — o Python é
    filho direto. Mantidas as proteções que não conflitam: `windowsHide: true`
    (CREATE_NO_WINDOW — nada de janela preta), `creationFlags:
    CREATE_NEW_PROCESS_GROUP` (o Python não recebe o `CTRL_C_EVENT` bruto; quem
    encerra é o handler explícito, então o Ctrl+C é LIMPO, sem 0xC000013A) e
    `stdio: ['ignore', logFd, logFd]` em `storage/logs/app.log`;
  - **trava do terminal**: `readline.createInterface({ input: process.stdin,
    output: process.stdout })` + a ÂNCORA global (`setInterval` sem unref +
    `stdin.resume()`) — os DOIS holds juntos;
  - **Ctrl+C encerra limpo**: `process.on('SIGINT')` **e** `rl.on('SIGINT')`
    chamam `encerrarSessao` → `taskkill /PID /F /T` no filho + lock limpo +
    `process.exit(0)` (volta ao prompt). `encerrarSessao` ficou IDEMPOTENTE
    (Ctrl+C pode chegar por dois caminhos);
  - **fechar a janela** (close do readline com `stdin.isTTY`) encerra os dois
    juntos; em stdin **não-tty** (pipe/redirecionamento/CI) o EOF precoce NÃO
    derruba nada;
  - `process.on('exit', derrubarJunto)`: qualquer saída do Node leva o filho
    junto;
  - **removido o watchdog de restart** (comportamento previsível: subiu →
    servindo; morreu → os dois juntos) e o código morto associado
    (`backendJaRodando`, `MAX_REINICIOS`/`FALHAS_PARA_REINICIAR`);
  - mantidos o espelho `[daemon]` do app.log no terminal e o alarme
    `[ERRO FATAL] O servidor Python morreu.` (+ últimas linhas do log), agora
    encerrando o launcher junto.
- **`app/main.py` — vigia do pai (morte casada real):** no Windows, uma thread
  abre um handle de sincronização do processo pai (o Node) e o aguarda; quando o
  pai morre — inclusive por `taskkill /F`, que NÃO roda handlers de exit — o
  servidor encerra junto, sem órfão. Falha ao abrir o handle nunca bloqueia o boot.
- **`.agents/skills/launcher-architecture-guard/SKILL.md` reescrita**:
  PROÍBE EXPRESSAMENTE `detached: true`/`child.unref()` no spawn do Python e
  EXIGE readline travando o terminal + SIGINT → taskkill + `process.exit(0)`.
- **`tests/test_launcher_keepalive.py` reescito (27 verificações)** — o teste
  FALHA se encontrar `detached: true` ou `.unref()` (verificado no código sem
  comentários), se o `readline.createInterface` não existir, se o SIGINT não
  estiver mapeado para o encerramento, se a morte casada/alarme desaparecerem
  ou se o watchdog de restart voltar.
- **AGENTS.md** (regras 1, 2, 4b, 5 e REGRA ZERO TERMINAL) reescritas para o
  modelo morte casada.
- Testado ponta a ponta: run → terminal PRESO (Node vivo) + API 200 + versão
  0.1.62 + espelho `[daemon]` ao vivo; `taskkill /F` no Node → **Python morreu
  junto** (vigia do pai); matar o Python → `[ERRO FATAL] O servidor Python
  morreu.` + últimas linhas + launcher encerra junto; `stop` limpa tudo.
  Testes 27/27 e 5/5.
- Observação honesta (fora do escopo deste hotfix): o `app.log` registrou
  `sqlite3.OperationalError: database is locked` em `app/api/dashboard.py:35` —
  contenção de concorrência do SQLite que merece investigação própria.
- Bump: `0.1.62` (`package.json`, `scripts/cli.mjs`, `app/main.py` + canonical).

## 0.1.61 — 2026-11-26

- **BUG REAL CORRIGIDO — o watchdog NUNCA reergueu o daemon (ReferenceError
  silencioso).** Diagnóstico pelos logs (crash.log/launcher-debug.log/app.log,
  conforme o diagnostics-guard): o caminho de falha do watchdog referenciava
  `FALHAS_PARA_REINICIAR`/`MAX_REINICIOS` sem as constantes existirem — cada
  batida estourava `ReferenceError` que caía no `unhandledRejection` e morria em
  silêncio no arquivo. Resultado: daemon morto = `ERR_CONNECTION_REFUSED`
  permanente até o próximo `run` (o sintoma relatado pelo usuário). Corrigido e
  **provado ponta a ponta**: morte do daemon → `[WATCHDOG] falha 3/3` →
  `reiniciando daemon (tentativa 1/3)` → daemon novo → API 200 de novo (~40s).
- **Terminal deixa de ficar cego — o launcher agora ACOMPANHA o Python:**
  - espelho ao vivo: linhas novas de `storage/logs/app.log` ecoadas no terminal
    com prefixo `[daemon]` (leitura por offset; **nunca** `stdio: 'pipe'` — pipe
    fechado na morte do launcher derrubaria o daemon com BrokenPipe);
  - alarme imediato: `[ERRO FATAL] O servidor Python morreu.` + código/sinal +
    últimas linhas do app.log no `exit` do daemon (também no daemon reerguido
    pelo watchdog);
  - `launcher-debug.log` passa a fazer APPEND com rotação por tamanho — a prova
    do que aconteceu entre sessões (morte silenciosa) vivia no rodapé do log
    anterior e era destruída a cada start.
- **Prova de boot no app.log (`app/main.py`):** linha `ProdMaker <versão> ouvindo
  em http://127.0.0.1:<porta> (frontend: <dist>)` — sem ela, morte silenciosa do
  daemon não deixava rastro (só o bootstrap do launcher, que não distingue
  "subiu" de "matou"). + cache headers: `index.html` no-store, `/assets/*` com
  max-age (atualização de versão aparece na hora).
- **Sobre o `StaticFiles` pedido:** analisado e **não aplicado** com evidência —
  o sintoma era CONNECTION_REFUSED (nada ouvindo), não 404, e o catch-all do SPA
  já serve `dist/`, `/` e deep links (validado: 200 em `/` e `/produtos`).
  Montar `StaticFiles("/")` antes do catch-all REGREDIRIA os deep links do React
  Router (404 em rota sem arquivo). Mantida a serving atual, com cache headers.
- **Diagnóstico da morte externa (honestidade):** o app.log não tinha traceback e
  o crash.log não tinha entrada → o daemon foi morto por kill externo
  (SIGKILL/taskkill), não crashou. Não foi possível provar o autor daqui (o
  sandbox não reproduz o PTY do MobaXterm); com o watchdog corrigido, qualquer
  morte externa agora reergue o servidor sozinha em ~40s. Testado também: o
  daemon sobrevive ao `taskkill` do launcher (DETACHED_PROCESS).
- `tests/test_launcher_keepalive.py` (27 verificações): novas travas para o
  espelho `[daemon]`, o alarme FATAL, o debug log em APPEND e a prova de boot —
  e o teste do watchdog agora exige a DECLARAÇÃO das constantes (a string de uso
  existia; a constante não — falha que o teste antigo não pegava).
- Bump: `0.1.61` (`package.json`, `scripts/cli.mjs`, `app/main.py` + canonical).

## 0.1.60 — 2026-11-24

- **HOTFIX DEFINITIVO — réplica do PandaNews: o servidor sobrevive à morte do
  launcher (fim do "encerra sozinho" no MobaXterm).**
- **Análise (read-only) do repositório irmão** `DanHachuel/PandaNews`
  (`scripts/start.js`, hotfix 0.6.01/0.6.02) identificou 3 padrões que o
  ProdMaker não tinha:
  1. **ÂNCora `manterLauncherVivo()`**: timer com o MAIOR valor que o Node aceita
     (`KEEPALIVE_INTERVAL_MS = 2147483647` ≈ 24,8 dias — handle ativo que nunca
     dispara, em variável de módulo) + `process.stdin.resume()` mantendo o TTY
     ligado. Com handle ativo o Event Loop **não pode drenar**.
  2. **PORTA PÚBLICA ÚNICA**: o daemon Python serve a UI (frontend/dist com SPA)
     E a API na MESMA porta — quem serve é o app, não um proxy Node. O launcher
     Node fica só como supervisor (âncora + watchdog).
  3. **SINAIS de encerramento limpo** (`encerrarSessao`): SIGINT/SIGTERM matam o
     daemon pela árvore (`taskkill /PID /F /T`), limpam o lock e saem com código
     0. SIGHUP (perda de foco do MobaXterm) é absorvido.
- **A linha que resolveu o critério do usuário:** a UI deixou de ser servida
  pelo Node. Antes, o `http.createServer().listen(8188)` do launcher era a única
  âncora — e também o ÚNICO servidor da UI: se o Node caísse (terminal, npx ou
  kill externo), a porta 8188 morria com ele. Agora o **daemon responde na 8188**:
  mesmo que o launcher morra, o servidor continua no ar.
- **Código morto removido:** todo o proxy/servidor de UI do Node
  (`proxyApi`, `criarUiServer`, `listenUi`, `logarFalhaRede`, `PROXY_PREFIXES`,
  `MIME_TYPES`, import `httpRequest`) saiu do launcher — um processo a menos no
  caminho crítico e nada de código que possa ser re-ligado por engano.
- Teste de fogo (pelo `prodmaker.cmd`, sem npx): run sobe; **matar o launcher
  Node → o servidor SEGUE respondendo** (`/api/health` OK, `/api-keys` 200);
  `stop` encerra tudo e libera as portas. Travas de CI: 23/23 + 5/5.
- Bump: `0.1.60` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.59 — 2026-11-21

- **UI — menu lateral reordenado e "Seus Produtos" renomeado para "Meus Produtos".**
- `frontend/src/components/Sidebar.jsx`: **AdsDashboard agora é o primeiro item**
  do menu e **Meus Produtos** vem logo abaixo (antes era o inverso); o rótulo
  "Seus Produtos" passou a ser **"Meus Produtos"**.
- `frontend/src/pages/Produtos.jsx`: título interno da página alterado para
  **"Meus Produtos"** (a legenda "Analise, aprove e anuncie seus produtos." é
  texto corrido e foi mantida).
- `frontend/src/pages/AdsBot.jsx`: CTA "Ir para Seus Produtos" → "Ir para Meus
  Produtos" (aponta para a mesma tela).
- `frontend/dist` **rebuildado** (o pacote npm serve o build — o usuário não
  precisa rodar build). Sonda SSR (`render-smoke.mjs`): 59/59 verificações
  passaram nos dois perfis antes do build.
- `.gitignore`: ignora o `prodmaker.cmd` gerado pelo install (artefato local,
  não vai mais sujar o repositório).
- Bump: `0.1.59` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.58 — 2026-11-20

- **HOTFIX DEFINITIVO — o npx sai da execução do dia a dia (`prodmaker.cmd`).**
- **Causa provável do "volta ao PS C:\...>":** o `npx` é um script Node que
  encaminha a execução pelo cache e, ao decidir encerrar, leva a árvoreinteira
  — com `http.listen` ativo e sem `exit` no código (auditado), a morte só
  podia vir de fora. A solução é não passar por ele.
- **`prodmaker.cmd` (novo):** o `install` gera, na RAÍZ do `PRODMAKER_HOME`, um
  atalho que chama o Node DIRETO no launcher que vive dentro do `.runtime`:
  `node "<home>\.runtime\scripts\cli.mjs" %*`. Para isso o `install` agora copia
  também `scripts/cli.mjs` para o `.runtime`. Uso:
  `prodmaker.cmd run` / `stop` / `install` / `doctor`.
- **Cinto de segurança no `cli.mjs`:**
  - `global.meuKeepAlive = setInterval(...)` — referência **global** do
    keep-alive (impossível de coletar; nunca com `.unref()`);
  - `server.on('close')` no servidor de UI: alerta no crash.log quando o socket
    fechar — **sem** `process.exit()`;
  - absorção de sinais (SIGINT/SIGHUP/SIGTERM) movida para o **topo do arquivo**:
    vale para todos os comandos, apenas registra no crash.log, nunca chama exit.
- `doctor` passou a reportar o caminho do atalho.
- Verificado ponta a ponta: install copia o launcher e gera o `.cmd`;
  `prodmaker.cmd run` **sobe e permanece** (launcher vivo 25s+, servidor
  servindo, sem npx nenhum); `prodmaker.cmd stop` encerra tudo e libera as
  portas; npx continua funcionando para quem preferir.
- Teste de CI ampliado para **25 verificações** (atalho sem npx, keepalive
  global, sinais no topo, alerta de fechamento do socket).
- Bump: `0.1.58` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.57 — 2026-11-16

- **HOTFIX — auditoria de `stdin` e `exit` no launcher (fim do encerramento no
  MobaXterm/npx).**
- **Auditoria completa de `scripts/cli.mjs` (resultado documentado):**
  - **stdin: ZERO dependência.** Nenhum `readline.createInterface`, nenhum
    `rl.on('close')`, nenhum `process.stdin.resume()`, nenhum listener de dados
    — o falso EOF do PTY (MobaXterm/npx fechando o pipe de entrada) não tem
    como virar evento de encerramento. Adicionado `process.stdin.pause()`
    explícito: o teclado fica dormente para sempre.
  - **Trava global do Event Loop:** `setInterval(() => {}, 60000)` no topo do
    arquivo, **sem `.unref()`** — confirmado em teste de CI (inclusive a
    exigência de estar no escopo global, antes da primeira função).
  - **http.listen intacto:** nenhum `server.close()` no servidor de UI (o único
    `close()` do arquivo é do helper de teste de porta); nenhum `process.exit()`
    depois do box — as únicas saídas são os comandos terminais
    (install/doctor/stop) e os caminhos de falha com diagnóstico.
  - **Sinais:** SIGINT/SIGHUP/SIGTERM 100% absorvidos (apenas log) — nenhum
    chama `process.exit()` (travado por teste de CI).
- **Novo:** falha de porta da UI agora grava no `crash.log` antes de qualquer
  saída (`logarFalhaRede`) — se o listen falhar, a prova existe mesmo com o
  terminal morto.
- **Teste de CI ampliado para 21 verificações** (auditoria de stdin, falha de
  porta no crash.log, mais as 19 já existentes). Verificado ponta a ponta:
  launcher sobe com **stdin fechado (NUL)**, sobrevive 40s em EOF, servidor
  servindo, heartbeat no ar, `stop` encerrando tudo e liberando as portas.
- Bump: `0.1.57` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.56 — 2026-11-15

- **HOTFIX CRÍTICO — auto-sabotagem no start (launcher morto pela própria
  rotina de "encerrar instância anterior").**
- **Diagnóstico (skills `runtime-diagnostics-guard` + `launcher-architecture-guard`):**
  o `crash.log` NÃO tinha entrada para a morte do `run` — só para `install`.
  Um `process.exit()` nosso sempre grava lá; a ausência provou que a morte foi
  um **kill externo** (taskkill /F /T), não um caminho de exit do código.
- **As linhas que podiam matar o processo errado (todas corrigidas):**
  1. `matarProcessosDoRuntime` (install) fazia varredura CIM com
     `CommandLine LIKE '%${rt}%' OR CommandLine LIKE '%-m app.main%'` — o
     segundo filtro pegava o entry point de **qualquer** projeto da máquina
     (o usuário roda PandaNews e Thunderbolt, mesma família de código):
     cross-fire entre projetos. Agora o sweep só casa o **nosso** `.runtime`.
  2. `pidDaPorta`/`killPortProcess` usavam `findstr :8188` — **substring**:
     `:8188` casa com `:81880`, `:18188`, `:81889`. Match agora é **exato**
     (`:8188` + fronteira de campo); `killPortProcess` (match frouxo, sem
     prova de posse) foi removido.
  3. `matarArvore` não tinha travas: um PID velho/lock sujo que por acaso fosse
     um **ancestral** (shell/npx/node pai) derrubava a árvore inteira — inclusive
     o launcher recém-iniciado. Agora ninguém morre sem: (a) não ser o próprio
     processo, (b) não ser ancestral, (c) ter prova de posse (linha de comando
     com nosso home/.runtime/pacote, ou `-m app.main` cujo pai/lock seja nosso).
     Cada decisão é registrada (`[KILL]` / `[KILL-BLOQUEADO]` com motivo).
  4. O daemon subia com **cross-spawn**, que embrulha o comando em
     `cmd.exe /d /s /c` no Windows — pode rasgar `detached`/`windowsHide`/
     `creationFlags`/`stdio` (a tríade inteira) e deixa um wrapper na árvore.
     Agora usa spawn **nativo** (`nodeSpawn`).
- **Novo heartbeat** (`storage/logs/launcher-heartbeat`, gravado a cada 10s e
  lido pelo `doctor`): uma morte por kill externo — que não roda o handler de
  exit — fica **datável** ("morreu entre 16:54:05 e 16:54:15"), não é mais
  mistério. Todas as outras proteções seguem intactas (setInterval global sem
  unref, sinais 100% absorvidos, UI≠API, lock, watchdog com teto).
- Teste de CI ampliado para **19 verificações** (heartbeat, sem cross-spawn no
  caminho crítico, travas anti-auto-sabotagem, match exato de porta, sweep CIM
  sem cross-fire). Verificado ponta a ponta: 1º run, 2º run substituindo o 1º
  (o novo sobrevive), 30s de vigília, heartbeat no doctor, stop limpo.
- Bump: `0.1.56` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.55 — 2026-11-13

- Docs: Adicionadas Skills de prevenção de regressões (launcher, estado,
  frontend, sessões paralelas) e estrutura de testes.
- Nova pasta `.agents/skills/` com 6 skills de leitura obrigatória:
  `launcher-architecture-guard` (tríade do launcher: http.listen real, binário
  base + PYTHONPATH, spawn detached/windowsHide/CREATE_NEW_PROCESS_GROUP/stdio
  em arquivo; sinais absorvidos; runtime permanente; UI ≠ API nas portas),
  `state-concurrency-guard` (SQLite WAL; JSON atômico .tmp+rename; lock no home),
  `frontend-render-guard` (sonda SSR obrigatória em dois perfis, ErrorBoundary na
  raiz e por rota, optional chaining, 401/403 tratados),
  `parallel-session-guard` (git hygiene, versão do registry como verdade, rebase
  obrigatório, proibição de sessões simultâneas sem branch),
  `surgical-scope-guard` (diff mínimo, proibição de refatoração não solicitada,
  lista de arquivos sensíveis) e `runtime-diagnostics-guard` (crash.log com
  stack, app.log, SetConsoleCtrlHandler, timeout em spawnSync, procedimento de
  diagnóstico antes de qualquer chute).
- `AGENTS.md`: instrução no topo tornando a leitura das skills obrigatória antes
  de qualquer tarefa.
- Estrutura de testes preparada: `tests/test_state_concurrency.py` (placeholder
  documentado) e `tests/test_frontend_render.js` (entrada Node que delega à sonda
  `frontend/scripts/render-smoke.mjs`).
- Nenhum código funcional alterado (launcher, backend e frontend intactos) —
  apenas documentação, testes-estrutura e bump de versão.
- Bump: `0.1.55` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.54 — 2026-11-12

- **HOTFIX DEFINITIVO — o launcher não morre mais com `process.exit(0)` no
  MobaXterm mesmo com o `http.listen` ativo.**
- **Causa raiz (por que o http.listen não bastava):** o `readline` causava
  **FALSO EOF** no PTY do MobaXterm. Sendo um terminal real, `stdin.isTTY` é
  true — qualquer EOF espúrio disparava `rl.on('close')`, que chamava
  `process.exit(0)` e derrubava a stack inteira (UI + daemon).
- **Correções em `scripts/cli.mjs`:**
  1. **`readline` removido do fluxo** (criação + handler `close`) — o FALSO EOF
     não tem mais quem o traduza em encerramento;
  2. **Trava global inquebrável:** `setInterval(() => {}, 60000)` no **escopo
     global** do arquivo (fora de funções), **sem `.unref()`** — o Event Loop
     NUNCA esvazia, em qualquer cenário (PTY, perda de foco, stdin fechado);
  3. **Zero `process.exit` por sinal:** SIGINT/SIGHUP/SIGTERM agora são 100%
     absorvidos (apenas registram) em todas as plataformas — encerrar é sempre
     via `prodmaker stop` ou taskkill nos PIDs do lock;
  4. **Comandos terminais encerram explícito:** com o timer global no ar,
     `install`, `doctor` e `stop` chamam `process.exit(0)` no fim do trabalho
     (sem isso ficariam pendurados para sempre);
  5. **Prova de quem matou o processo:** interceptor global no `exit` grava
     código + stack em `storage/logs/crash.log` (funciona mesmo com o terminal
     já morto — EPIPE).
- **Regra do AGENTS.md reescrita** (trava global + zero exit por sinal) e
  **teste de CI ampliado para 15 verificações** (trava global sem unref,
  readline ausente, handlers sem exit, comandos terminais com exit explícito,
  crash.log) — regressão aborta o publish.
- Verificado ponta a ponta: install (exit 0 em 2,4s) e doctor (0,2s) encerram
  apesar do timer global; `run` sobe e **permanece**; EOF precoce no stdin NÃO
  derruba; proxy UI→daemon responde em ambas as portas; `stop` encerra tudo e
  libera as portas; crash.log registrou a stack exata de cada saída.
- Bump: `0.1.54` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.53 — 2026-11-11

- **HOTFIX CRÍTICO — UI e API escolhiam a MESMA porta (rodar o `run` duas
  vezes quebrava o sistema).**
- **Causa raiz:** `pickPort()` TESTA a porta mas não a RESERVA. Com uma
  instância anterior ainda morrendo (porta em TIME_WAIT), a UI varria
  8188→8189→8190 e a API varria 8189→8190 — as duas chamadas seguidas
  devolviam **8190 para as duas**: o daemon e a UI colidiam, o box nunca
  aparecia e o lock ficava inconsistente.
- **Correção:** a API é alocada PRIMEIRO (`pickPort(API_PORT_DEFAULT)`) e a UI
  depois com `pickPort(preferred, [apiPort])` — a faixa da UI pula a porta da
  API. `pickPort` ganhou o parâmetro `excluir`; `listenUi` também salta a porta
  da API nas suas retentativas (EADDRINUSE). Garantia estrutural: UI ≠ API,
  sempre.
- **Robustez:** `fetchMasterCode` agora tem `timeout: 7000` — um `spawnSync`
  sem limite pendurava o launcher para sempre (redirector do python que não
  devolve o controle); estourando o tempo, segue com o código padrão do box.
- `matarInstanciasAntigas` chamado com `API_PORT_DEFAULT` (a referencia a
  `apiBase` local não existia mais no fluxo novo).
- Verificado ponta a ponta: 1ª execução (UI 8188/API 8189) e 2ª execução
  substituindo a anterior (matou 2 processos, UI 8191/API 8189→8190 distintos,
  box com a URL correta, holds `http.listen + readline` ativos) e `stop`
  encerrando tudo.
- Bump: `0.1.53` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.52 — 2026-11-10

- **HOTFIX DEFINITIVO (2ª parte) — o "casamento perfeito": `http.listen` + `readline`
  juntos seguram o terminal no MobaXterm (PTY).**
- **Sintoma da 0.1.51:** com o modelo PandaNews aplicado, o Python subia como daemon
  (pid no ar) mas o **Node ainda encerrava o terminal** logo após imprimir o box,
  voltando ao prompt `PS C:\...>`. O `http.createServer().listen(8188)` sozinho NÃO
  é suficiente: o MobaXterm (PTY) encerra o Node se ele não estiver escutando o
  teclado ativamente.
- **Solução:** `scripts/cli.mjs` (`commandRun`), depois do listen da UI, cria a
  interface `readline.createInterface({ input: process.stdin, output: process.stdout })`
  — o readline mantém o `stdin` ativo e o Node **só** sai quando o terminal é
  realmente fechado, por `prodmaker stop` ou por taskkill. Os DOIS handles
  (listen HTTP + readline) ficam no ar juntos; nenhum `process.exit(0)` é chamado
  após subir servidor + readline.
- **Fechamento do terminal (robusto):** no `rl.on('close')`:
  - terminal **REAL** (`process.stdin.isTTY` — MobaXterm/PowerShell/CMD) →
    `[LAUNCHER] Terminal fechado. Encerrando...`, mata o daemon Python
    (`matarArvore(backendPid)`), limpa o lock e sai — **sem órfão** segurando a
    porta (o UI morre com o launcher, então o daemon headless não tem serventia);
  - stdin **NÃO-tty** (pipe/redirecionamento/CI) → **NÃO** encerra: um EOF precoce
    não derruba o launcher (ele segue no ar; parar só com `prodmaker stop`).
- Mantido TUDO da 0.1.51: daemon isolado (binário base + `PYTHONPATH` no Windows,
  `detached` + `windowsHide` + `CREATE_NEW_PROCESS_GROUP` + `stdio` em
  `storage/logs/app.log` + `unref`), UI em 8188 servindo `.runtime/frontend/dist`
  com proxy `/api`, `/legal`, `/pages`, `/track` para o daemon (8189), lock
  `storage/prodmaker.pid` + `stop` silencioso (`taskkill /PID /F /T`), kill de
  instâncias antigas no `run`, watchdog com teto, absorção de SIGINT/SIGHUP no
  Windows e `guardConsoleStream` (anti-EPIPE).
- **Regra 1 do AGENTS.md** agora exige os DOIS holds (listen + readline) e o teste
  de CI `tests/test_launcher_keepalive.py` ganhou 2 verificações novas (12 no
  total): readline escutando o teclado + fechamento resiliente (guard `isTTY`).
- Testado: run → Node VIVO (sandbox, stdin não-tty) com UI 200 em 8188, `/api`
  200 via proxy, SPA fallback 200 e EOF do stdin NÃO derrubando nada; daemon
  isolado; `stop` derruba tudo. Testes 12/12 e 5/5.
- Bump: `0.1.52` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.51 — 2026-11-10

- **HOTFIX DEFINITIVO DE ARQUITETURA — portado o modelo do PandaNews (que nunca
  morre no MobaXterm): launcher e servidor têm ciclos de vida SEPARADOS.**
- **Causa raiz (dupla, medida no PandaNews):**
  1. no MobaXterm (PTY do Windows) o terminal desanexa ou mata o processo Node —
     `setInterval`, `Promise` infinita e `readline` falharam justamente porque
     tentavam "lutar" contra o terminal (nenhum handle real para segurar);
  2. o `venv/Scripts/python.exe` é um **redirecionador**: ele re-executa o
     interpretador real e o processo **neto** nasce SEM as flags de ocultação do
     pai — o Windows aloca um **console novo** (a janela preta de CMD).
- **Solução (arquitetura PandaNews, agora no ProdMaker):**
  1. **Daemon Python isolado:** `spawn` com `detached: true` +
     `creationFlags: CREATE_NEW_PROCESS_GROUP (0x00000200)` + `windowsHide: true`
     + `stdio: ['ignore', logFd, logFd]` (logs em `storage/logs/app.log`) +
     `child.unref()`. Fechar/minimizar/perder o foco **não** derruba o servidor.
  2. **Binário base + PYTHONPATH (Windows):** o Python base é lido do
     `venv/pyvenv.cfg` e o `site-packages` do venv entra no `PYTHONPATH` — um
     único processo, zero console novo (fim da janela preta).
  3. **Launcher seguro por socket HTTP REAL:** `http.createServer().listen(8188)`
     serve `.runtime/frontend/dist` (com SPA fallback para as rotas do React
     Router) e encaminha `/api`, `/legal`, `/pages` e `/track` para o daemon
     Python (porta 8189, com fallback automático). Nenhum timer/promise/readline.
  4. **Lock global `storage/prodmaker.pid`** (JSON: launcher + backend + portas):
     o `stop` mata os PIDs registrados **e** quem estiver dono das portas
     (netstat), sempre com `taskkill /PID /F /T` silencioso (`windowsHide` +
     `stdio: ignore`); o `run` mata instâncias antigas antes de subir a nova.
  5. **Watchdog com teto:** 3 leituras ruins consecutivas reerguem o daemon
     (máximo 3 vezes; reaproveita instância viva do lock antes de subir outra) —
     sem loop infinito de spawns.
- **API em porta própria (8189):** a UI (8188) faz proxy — a URL que o usuário
  abre não muda; rotas profundas do SPA e assets continuam servidos normalmente.
- Mantidas todas as proteções invioláveis: absorção de SIGINT/SIGHUP no Windows,
  `guardConsoleStream` (anti-EPIPE), Runtime Permanente (`.runtime`, com
  `storage/` na raiz do home), `install` sem rodar servidor. Compatibilidade:
  PID files antigos (`state/python.pid`, `state/launcher.pid`) ainda são mortos e
  removidos pelo `stop`/`run`/`install`.
- **Regra 1 e REGRA ZERO TERMINAL do AGENTS.md reescritas** (arquitetura
  PandaNews + binário base) e **teste de CI `tests/test_launcher_keepalive.py`
  reescrito** (10 verificações: listen HTTP como trava, daemon
  detached/unref/stdio-em-arquivo, binário base + PYTHONPATH, lock + stop
  silencioso, kill de instâncias antigas, watchdog com teto) — quebrar o modelo
  aborta o job e o npm não publica.
- Testado ponta a ponta no sandbox (stdin não-tty, como o CI): run → box + Node
  VIVO segurando o terminal pelo `http.listen` + UI 200 em 8188 + `/api/health`
  200 via proxy + SPA fallback 200 → matar o launcher (simulando fechar a janela)
  mantém o daemon NO AR (8189 responde) → segundo `run` mata a instância antiga
  pelo lock/varredura → `stop` derruba launcher e daemon, libera as portas e
 remove o lock → doctor ok.
- Bump: `0.1.51` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.50 — 2026-11-10

- **HOTFIX DEFINITIVO — trava do launcher via `readline` (fim do "encerra sozinho" no MobaXterm/PTY).**
- Diagnóstico: o MobaXterm é um pseudo-terminal (PTY) que encerra o Node se ele não estiver
  escutando ativamente o `stdin`; `setInterval`/`Promise` não leem o stdin.
- `scripts/cli.mjs` (`commandRun`): no fim do `run`, um
  `readline.createInterface({ input: process.stdin, output: process.stdout })` segura o terminal.
  `rl.on('close')`:
  - **terminal real** (`process.stdin.isTTY`, ex.: MobaXterm/PowerShell) fechado → mata o Python
    (`killChild`) e encerra (`[LAUNCHER] Terminal fechado. Encerrando...`), sem órfão;
  - **stdin não-tty** (pipe/redirecionamento/CI) → **não** encerra: um EOF precoce não derruba o
    launcher (o handle do filho Python o mantém vivo).
  - Removidos os timers/`await new Promise`/rearme do fluxo de sucesso (conflitavam com o PTY).
  - Mantidos: absorção de SIGINT/SIGHUP no Windows, `guardConsoleStream` (anti-EPIPE),
    `CREATE_NEW_PROCESS_GROUP`, `killPortProcess`, auto-restart, `prodmaker stop`.
- `tests/test_launcher_keepalive.py` e a regra do `AGENTS.md` atualizados para a trava readline.
- `.gitignore`: `+.runtime/` (runtime gerado pelo install; nunca versionar).
- Bump 0.1.49 → 0.1.50 (package.json, cli.mjs, app/main.py + canonical) + CHANGELOG.
- Testado: Node permanece VIVO + servindo (`health 200`) após o EOF do stdin (não-tty); testes 4/4.

## 0.1.49 — 2026-11-09

- **HOTFIX — o `install` não aborta mais a cópia do `.runtime` silenciosamente.**
- `prepararRuntime` (`scripts/cli.mjs`) reforçado:
  - `fs.rmSync(..., { maxRetries: 8, retryDelay: 400 })` — espera o handle liberar no
    Windows (EBUSY) em vez de busy-wait que trava o event loop;
  - **try/catch** em limpar/criar/copiar — qualquer falha sobe com mensagem clara
    (nunca encerra em silêncio);
  - item de origem obrigatório ausente (`app/`, `frontend/dist/`, ...) agora **falha
    alto** em vez de ser pulado em silêncio (.runtime deixava de nascer completo e o
    `run` quebrava depois).
- `commandInstall`: `try/catch` com `[ERRO FATAL] Falha ao copiar arquivos para o
  .runtime:` + exit(1); sucesso com `[✓] Runtime isolado com sucesso` e
  `[✓] Instalação e isolamento do runtime concluídos com sucesso.`
- Interceptor de `exit` só imprime `[LAUNCHER] ... Código: X` no comando `run`
  (install/stop/doctor têm mensagens próprias — sem o ruído "Código: 0" no fim do install).
- Bump 0.1.48 → 0.1.49 (package.json, cli.mjs, app/main.py + canonical) + CHANGELOG.
- Testado: `.runtime` limpo → install com `[✓]` e sem "Código: 0"; `run` do `.runtime`
  sobe com o box + `health 200`; testes `test_launcher_keepalive` e `test_runtime_architecture` 5/5.

## 0.1.48 — 2026-11-09

- **HOTFIX DE ARQUITETURA — RUNTIME PERMANENTE (fim do EBUSY do npx).**
- **Problema:** o ProdMaker rodava direto da pasta temporária do `npx`
  (`.npm/_npx/...`). Com o Node e o Python executando de lá, os arquivos do
  cache ficavam travados e qualquer atualização falha com `EBUSY`.
- **Solução (regra inviolável em `AGENTS.md`):** o servidor agora roda de
  `PRODMAKER_HOME/.runtime` — pasta fixa no disco do usuário, fora do cache.
- **`install` = apenas cópia:** mata processos antigos do runtime (PID file do
  launcher + varredura da porta + processos com o `.runtime` na linha de
  comando), limpa e copia `app/`, `frontend/dist/`, `seed/`, `legal/`,
  `requirements.txt` e `package.json` para `.runtime`. **Não roda o servidor** —
  prepara o ambiente e encerra, liberando o npx imediatamente.
- **`run` = execução do runtime:** o Python soge com `cwd` no `.runtime`
  (`python -m app.main`), o frontend é servido de `.runtime/frontend/dist` e o
  `fetchMasterCode` lê do runtime. Sem `.runtime` preparado, o `run` explica o
  que fazer (`npx ... install`).
- **Dados preservados:** o `storage/` (banco, logs, chaves) continua na **RAIZ**
  do `PRODMAKER_HOME` — nada do usuário vive dentro do `.runtime`; atualizações
  de código não tocam nos dados.
- `doctor` passa a diagnosticar o `.runtime` (backend/frontend que o `run` vai
  usar) em vez do cache do npx.
- **Trava de regressão:** novo `tests/test_runtime_architecture.py` (5
  verificações) + novo passo **"Runtime architecture guard (anti-EBUSY)"** no
  workflow — instalar/rodar do cache de novo aborta o job e o npm não publica.
- Bump: `0.1.48` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.47 — 2026-11-08

- **HOTFIX DEFINITIVO — o launcher NÃO encerra mais sozinho com Código: 0 no MobaXterm.**
- Causa raiz: no MobaXterm o event loop ESVASIAVA (stdio/handles sumindo) e o Node saía
  natural com código 0 logo após o box (a mensagem `[LAUNCHER] O Node está encerrando.
  Código: 0`). Não era `process.exit()` nem `child.on('exit')` — era o loop esvaziando sem trava.
- `scripts/cli.mjs` — TRAVA ABSOLUTA (3 mecanismos independentes) + watchdog:
  1. `keepAliveTimer` **+** `rearme`: `setInterval(() => {}, 1000)` (unref neutralizado) — loop nunca esvasia;
  2. `await new Promise(() => {})` no fim do `commandRun` — nunca retorna;
  3. rearme no `beforeExit`: se o loop esvair de todo, REAGENDA e continua.
  + `readline`: EOF/close do stdin só encerra se o filho Python TAMBÉM morreu (`childVivo()`);
  + no Windows `SIGINT`/`SIGHUP` são ABSORVIDOS (sinal espúrio do MobaXterm ao perder foco) — só logam;
  + `guardConsoleStream` (absorve EPIPE) e `CREATE_NEW_PROCESS_GROUP` no filho.
  Encerramento real: `prodmaker stop`, fechar a janela ou `taskkill`.
- `tests/test_launcher_keepalive.py` (roda no CI antes do publish) falha se qualquer proteção for removida.
- Bump 0.1.46 → 0.1.47 (package.json, cli.mjs, app/main.py + canonical) + CHANGELOG.

## 0.1.46 — 2026-11-08

- **HOTFIX CRÍTICO — o app NÃO morre mais sozinho no MobaXterm/Windows.**
- **Causa raiz:** o launcher tratava `SIGINT` como "encerrar" — o MobaXterm
  envia `SIGINT`/`SIGHUP` espúrios quando a janela perde o foco ou é
  minimizada, e qualquer um deles derrubava a stack inteira.
- **As 4 correções em `scripts/cli.mjs`:**
  1. **Keep-alive:** `setInterval(() => {}, 1000)` — o Event Loop do Node nunca
     esvazia, independentemente do console (substitui o timer de 1h).
  2. **Absorção de sinais:** no Windows, `SIGINT` e `SIGHUP` agora são
     **absorvidos** (apenas log em `launcher-debug.log`) — perder o foco ou
     minimizar **não** derruba nada. Em Linux/macOS, CTRL+C encerra normalmente.
  3. **Guarda da consola (anti-EPIPE):** `guardConsoleStream(process.stdout/
     stderr)` — absorve erro de escrita em console fechado e espelha TUDO em
     `storage/logs/launcher_console.log`. Escrever em terminal morto não mata
     mais o processo.
  4. **Isolamento de workers:** o Python sobe com `creationFlags:
     CREATE_NEW_PROCESS_GROUP (0x00000200)` explícito — filhos não herdam os
     sinais do terminal.
- **Novo comando `prodmaker stop`** (o encerramento real no Windows): mata o
  launcher pelo PID file (`storage/state/launcher.pid`) e o servidor Python pela
  porta. Mensagens de boot atualizadas explicam que CTRL+C não encerra no
  Windows e apontam o `stop`.
- **Regra inviolável no `AGENTS.md`** (arquitetura do launcher) + **teste de CI**
  `tests/test_launcher_keepalive.py` (3 verificações) e novo passo
  **"Launcher architecture guard"** no workflow — se qualquer proteção for
  removida, o job aborta e o npm NÃO publica.
- Testado ponta a ponta: start → health OK → 20s de sobra (keep-alive) →
  `prodmaker stop` encerra launcher E servidor (porta liberada) → doctor OK;
  trava validada por prova de fogo (keep-alive quebrado ⇒ 2/3, exit 1).
- Bump: `0.1.46` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.45 — 2026-11-08

- **ENCERRAMENTO — teste anti-tela-preta agora roda no CI (porta obrigatória antes
  de publicar).**
- `.github/workflows/publish-npm.yml`: novo passo **"Frontend render smoke test
  (anti-tela-preta)"** entre a validação do launcher e o publish — `cd frontend &&
  npm ci && npm test`. Se qualquer página crashar no render, o job **aborta e o
  npm NÃO é publicado** (e a promoção a `latest` pela tag também não roda). O
  passo vale para os dois gatilhos (dispatch com dist-tag `next` e push de tag).
- **Conformidade com a nova REGRA ZERO — TERMINAL (AGENTS.md):** auditado o
  `scripts/cli.mjs` — o spawn do servidor já usa `detached: true` +
  `windowsHide: true` + `stdio: ["inherit","pipe","pipe"]` e troca para
  **`pythonw.exe`** (subsistema GUI, sem console) no Windows; todos os
  `spawnSync` (netstat, taskkill, doctor) têm `windowsHide: true`. Nenhum
  caminho abre janela nativa de CMD.
- Bump: `0.1.45` (`app/main.py`, `package.json`, `scripts/cli.mjs`) + registro
  da regra nova no `AGENTS.md`.

## 0.1.44 — 2026-11-08

- **TESTE AUTOMATIZADO contra a "tela preta" — roda em todo build do frontend.**
- Novo `frontend/scripts/render-smoke.mjs` (`npm test` em `frontend/`): bundla o
  app com esbuild (Node, CJS, JSX automático — mesmo setup do Vite) e renderiza
  **todas as páginas** com `react-dom/server` dentro do contexto real
  (`AppCtx` + `ToastProvider` + `MemoryRouter`), nos **dois perfis** (admin e
  usuário comum). Qualquer crash de render = build abortado.
- Descoberta de páginas é **dinâmica** (`src/pages/*.jsx`): página nova entra no
  teste automaticamente, sem manutenção.
- Também verifica: (a) o `ErrorBoundary` — `getDerivedStateFromError` captura o
  crash e a tela amigável renderiza com os botões; (b) o mapeamento de rotas
  (`/`, `/api-keys`, `/configuracoes/plano`, `/tracking/vendas`,
  `/hosting/paginas`); (c) a guarda RBAC (`role !== "admin"` no App.jsx); (d) o
  boundary na raiz (`main.jsx`).
- **`frontend/package.json`:** `build` agora é
  `node scripts/render-smoke.mjs && vite build` — o teste passa a ser
  **obrigatório antes de cada build** (e `npm test` rodа isolado).
- Não abre navegador (REGRA ZERO): renderização server-side em Node.
- Prova de fogo: com o bug da 0.1.32 reintroduzido (import `useApp` removido),
  o teste falha (`ApiKeys/default — useApp is not defined`) e aborta o build;
  com o código correto, 59/59 verificações passam. Build completo validado
  (teste → vite build em 7s) sem churn no `frontend/dist`.
- Bump: `0.1.44` (`app/main.py`, `package.json`, `scripts/cli.mjs`).

## 0.1.43 — 2026-11-08

- **HOTFIX DEFINITIVO — processo imune ao STATUS_CONTROL_C_EXIT (0xC000013A) do MobaXterm.**
- Causa raiz: o MobaXterm envia CTRL_C_EVENT (0xC000013A) ao grupo do console; com o Python no
  mesmo grupo, o Windows o matava junto ao Node (o falso "encerramento espontâneo").
- `scripts/cli.mjs` (`commandRun`): o Python sobe em **grupo de processos PRÓPRIO**
  (`detached:true` + `windowsHide:true` = CREATE_NEW_PROCESS_GROUP + CREATE_NO_WINDOW) + **`pythonw.exe`**
  (subsistema GUI, sem janela de CMD), com `stdio ['inherit','pipe','pipe']` (logs via proxy do Node).
  O Node fica vivo (readline + timer), **ignora SIGHUP** (perda de foco) e, no **CTRL+C real (SIGINT)/SIGTERM**,
  mata o Python via `taskkill /F /T`. Auto-restart (até 3×) e `killPortProcess` mantidos.
- `app/main.py`: `SetConsoleCtrlHandler` (ctypes) ignora CTRL_C/CTRL_BREAK/CTRL_CLOSE no Python — dupla proteção.
- Bump 0.1.42 → 0.1.43 (package.json, cli.mjs, app/main.py APP_VERSION + canonical) + CHANGELOG.

## 0.1.42 — 2026-11-08

- **HOTFIX — launcher robusto no MobaXterm: death hooks + limpeza de porta + readline + auto-restart.**
- `scripts/cli.mjs` (`commandRun`):
  1. **Hooks de morte VISÍVEIS no terminal:** `process.on('exit'|'uncaughtException'|'unhandledRejection')`
     e `child.on('exit')` imprimem o motivo (`[LAUNCHER] O Node está encerrando. Código: X`,
     `[PYTHON MORREU] Codigo/Sinal: …`) antes de fechar.
  2. **`killPortProcess(port)`:** mata qualquer processo fantasma escutando na porta antes de subir (Windows).
  3. **`readline`** (`createInterface` no `stdin`) segura o Node — só fecha quando o terminal fecha
     (`rl.on('close')` → `matarAgora`); guard `isTTY` evita saída falsa em pipe/redirect; timer 1h
     (`unref` neutralizado) como rede de segurança.
  4. **Auto-restart:** se o Python cair, o Node o reinicia (até 3×, backoff 2s) em vez de morrer; só
     encerra após 3 falhas (com o traceback apontando para `npm run debug`/`storage/logs/app.log`).
  - Mantidos: filho console-attached (morte casada), `exit`→`killChild` (sem órfão),
    `SIGINT`/`SIGHUP`/`SIGTERM`→`matarAgora`.
- Bump 0.1.41 → 0.1.42 (package.json, cli.mjs, app/main.py + canonical) + CHANGELOG.
- Testado: boot => Node vivo + filho servindo (health 200); matar o filho => Node **reinicia**
  (novo filho + 200) e imprime `[PYTHON MORREU]`.

## 0.1.41 — 2026-11-07

- **HOTFIX — login com código mestre (1234/admin) não avançava para o painel.**
- Causa raiz (frontend): `Login.jsx` chamava `api.login()` direto e depois `navigate("/")`,
  **sem atualizar a sessão do `App`** — o `session` ficava obsoleto (`authenticated:false`
  vindo do fetch inicial em `/login`) e o `App` redirecionava de volta a `/login` (a tela
  "não avança"). O backend estava correto (`POST /api/auth/login` => 200 + cookie, e
  `read_token`/`auth_session` validavam o cookie).
- Fix: `Login.jsx` passa a usar o `login()` do contexto (o `login` do `App` faz
  `api.login` **+ `refreshSession`**), então o `App` já fica autenticado antes do redirect.
- `frontend/dist` rebuildado (bundle com o fix). Bump 0.1.40 → 0.1.41 (package.json, cli.mjs,
  app/main.py + canonical) + CHANGELOG.
- Testado (E2E no browser): login => avança para "/", `session.authenticated=true` com
  `role=admin`, sem erros no console.

## 0.1.40 — 2026-11-07

- **HOTFIX — morte casada: fechar o terminal derruba o servidor (sem processo fantasma).**
- Reverte o modelo daemon (0.1.38/0.1.39) que deixava o servidor "fantasma" rodando após
  fechar a janela — comportamento inaceitável.
- `scripts/cli.mjs` (`commandRun`):
  - Filho **NÃO-detached** + **console-attached** (`python.exe`, `stdio: 'inherit'`): fechar o
    terminal (CTRL_CLOSE/pty) derruba o grupo do console — **não há órfão**.
  - **Sinais:** SIGINT (Ctrl+C), SIGHUP e SIGTERM => `matarAgora(0)` (mata o filho via
    `taskkill /F /T` ou SIGKILL e encerra o Node).
  - **`process.on('exit', killChild)`:** qualquer saída do Node mata o filho — nada fica
    rodando sozinho.
  - **Filho morreu (crash) => o Node morre também** (`child.on('close')` -> exit).
  - **Keep-alive** (timer 1h com unref neutralizado + stdin.resume) impede o Node fechar
    sozinho no MobaXterm (mantido como rede de segurança).
  - Removidos: daemon/PID/`commandStop`/rota `stop`/script `npm run stop`/`daemonPython`.
- `package.json`: remove o script `stop`; bump 0.1.39 → 0.1.40. `app/main.py` + CHANGELOG.

## 0.1.39 — 2026-11-07

- **HOTFIX CRÍTICO — SEM janela preta de CMD no daemon (Windows).**
- Regressão da 0.1.38: `detached: true` reabriu a janela do CMD — `python.exe` é
  aplicativo de CONSOLE e o `windowsHide` sozinho não bastava com `detached` em alguns
  Windows (o sistema alocava um console novo para o filho).
- Fix DEFINITIVO: o daemon agora usa **`pythonw.exe`** (subsistema *GUI*), que **nunca**
  aloca console/janela — independente de flags. `daemonPython(py)` escolhe o `pythonw.exe`
  ao lado do `python.exe` do venv (fallback: `python.exe`). Mantidos `detached:true`,
  `windowsHide:true`, `stdio:'ignore'`, `child.unref()`.
- Bump 0.1.38 → 0.1.39 (package.json, cli.mjs, app/main.py + canonical) + CHANGELOG.

## 0.1.38 — 2026-11-07

- **MUDANÇA DE ARQUITETURA — servidor como DAEMON ISOLADO (o MobaXterm não o mata mais).**
- Diagnóstico: manter o Node "vivo" no terminal do MobaXterm era insustentável (loop
  esvaziando e/ou hard-kill quando ocioso). Solução definitiva: isolar o servidor do
  terminal, como o AdsX faz.
- `scripts/cli.mjs` (`commandRun`):
  - O Python sobe **DETACHED** (grupo de processos próprio) + **`windowsHide: true`**
    (sem janela de CMD) + **`stdio: 'ignore'`** (não depende do terminal) + `child.unref()`.
  - O Node só ORQUESTRA: sobe → espera `/api/health` responder → imprime o box → **salva
    o PID em `storage/python.pid`** → `process.exit(0)`. O terminal volta ao prompt e o
    **servidor continua em `http://localhost:8188`** (o MobaXterm não o derruba).
  - Removidos: supervisor/restart, proxy de logs, keep-alive e handlers de sinal do launcher.
  - **`commandStop` (novo):** `prodmaker stop` / `npm run stop` lê `storage/python.pid` e roda
    `taskkill /F /T /PID` (Windows) ou `kill -9` (Unix); remove o arquivo de PID.
  - Logs do servidor ficam em `storage/logs/app.log` (stdio do daemon é `ignore`).
- `package.json`: + script **`stop`**; bump 0.1.37 → 0.1.38. `app/main.py` APP_VERSION + canonical.
- Testado: `node --check` ok.

## 0.1.37 — 2026-11-06

- **HOTFIX DEFINITIVO — event loop NÃO esvazia mais: o terminal trava no box (não volta ao prompt).**
- Prova do diagnóstico: o terminal capturou `[LAUNCHER] beforeExit — event loop VAZIO (code=0)`
  — **não foi hard-kill**; o Node fechou porque o loop esvaziou. O `setInterval(…, 1<<30)`
  (~12 dias) estava sendo **descartado** no ambiente MobaXterm.
- Correção (`scripts/cli.mjs`):
  - **Trava brutal do event loop:** `keepAlive = setInterval(() => {}, 60*60*1000)` (timer de 1h —
    atraso "normal" que qualquer timer honra) com **`keepAlive.unref = function(){return this}`**
    (NEUTRALIZA o unref — nada pode desreferenciar/limpar o timer). Reforçado por `stdin.resume()`.
  - **`stdio: 'inherit'`** no spawn do servidor: o Python escreve direto no terminal do MobaXterm;
    o Node depende do handle do filho + do timer para permanecer vivo.
  - Confirmado: **nenhum `unref()` no filho** (nada a remover). `windowsHide: true` mantido (sem
    janela de CMD); filho não-`detached`.
  - SIGHUP/SIGTERM seguem IMPRIMIDOS e IGNORADOS; interceptores `[LAUNCHER]` de morte mantidos.
- Bump 0.1.36 → 0.1.37 (package.json, cli.mjs, app/main.py + canonical) + CHANGELOG.

## 0.1.36 — 2026-11-06

- **HOTFIX — o launcher NUNCA mais fecha sem imprimir o motivo no terminal.**
- `scripts/cli.mjs`:
  - **Interceptor global VISÍVEL no terminal:** `exit`/`uncaughtException`/`unhandledRejection`/
    `beforeExit` agora imprimem no console (além do `storage/logs/launcher-debug.log`). Saída
    inesperada → `[LAUNCHER] O Node está encerrando. Código: X`; Ctrl+C → `[LAUNCHER] Encerrado (Ctrl+C).`.
    Regra de leitura: se o terminal voltar ao prompt **SEM** essa linha, foi **hard-kill do
    Windows** (Node morto à força) — aí o passo seguinte é isolar o processo (windowsHide/detached).
  - **SIGHUP e SIGTERM: imprimir e IGNORAR** (não chamam `matarAgora`). O MobaXterm (pty) pode
    enviá-los como **fantasma** (perda de foco/fechamento) e estava derrubando o launcher. Agora o
    Node **permanece vivo**; encerrar continua sendo só pelo Ctrl+C (SIGINT).
  - **Morte do Python:** `child.on('exit')` imprime `[ERRO FATAL] O servidor Python morreu...` no
    terminal e **não** fecha o Node — o supervisor (`close` → auto-restart até 3×) assume.
  - Mantidos: keep-alive definitivo (`setInterval`) e `cross-spawn` (com fallback nativo).
- Bump 0.1.35 → 0.1.36 (package.json, cli.mjs, app/main.py APP_VERSION + canonical) + CHANGELOG.

## 0.1.35 — 2026-11-05

- **HOTFIX DEFINITIVO — o launcher (Node) não morre mais sozinho, em QUALQUER
  terminal (incluindo MobaXterm/Windows).**
- Causa raiz: com o `heartbeat` (`setInterval`) removido, o event loop do Node podia
  esvaziar — um `await`/Promise **não** é "handle" ativo, e os pipes/`stdin` variam por
  terminal (num stdin não-tty o `resume()` não segura) — então o Node fechava e devolvia
  o `PS C:\…>` mesmo com o Python no ar.
- Correções (`scripts/cli.mjs`):
  - **Keep-alive à prova de falhas:** `keepAlive = setInterval(() => {}, 1 << 30)` — timer
    REFERENCIADO que impede o loop de esvaziar. O launcher só sai por saída EXPLÍCITA
    (Ctrl+C/sinal ou fim do filho), independente de `stdin`/`isTTY`. Reforçado por
    `stdin.resume()`.
  - **Sinais do MobaXterm:** `SIGHUP` (fechar terminal) e `SIGTERM` passam a encerrar
    LIMPO — `matarAgora(0)` (mata o filho Python via `taskkill`/SIGKILL e sai com 0) —
    em vez de morrer abruptamente ou deixar órfãos. `SIGINT` (Ctrl+C) segue silencioso.
  - **`cross-spawn`:** o spawn do servidor usa `cross-spawn` (padrão da indústria para
    Windows/cmd/PowerShell) quando instalado, com **fallback silencioso** para o `spawn`
    nativo do Node caso não esteja — o launcher nunca quebra por isso.
- `package.json`: + `dependencies: { cross-spawn: ^7.0.5 }`; bump 0.1.34 → 0.1.35.
- Instrumentação `storage/logs/launcher-debug.log` (gitignored) mantida — diagnóstico
  passivo, sem exigir qualquer ação do usuário.

## 0.1.34 — 2026-11-05

- **HOTFIX CRÍTICO — launcher Node.js não encerra mais silenciosamente (terminal
  fica parado no prompt).**
- Causa raiz: ao remover o `heartbeat` (`setInterval`), o Event Loop do Node podia
  ficar sem nenhum "handle" ativo — um `await` pendente **sozinho** não segura o
  loop (Promise não é handle do event loop) — então o Node fechava e devolvia o
  `PS C:\…>` logo após o box, mesmo com o Python rodando. Mais visível no MobaXterm.
- Correção (`scripts/cli.mjs`), logo após o box/"O servidor está rodando":
  - **`process.stdin.resume()`** — referencia um handle ativo (o console); o Node
    continua VIVO enquanto o servidor está no ar. Não imprime nada; o Ctrl+C segue
    chegando como SIGINT → `matarAgora` (taskkill silencioso + `process.exit(0)`).
  - **`process.stdin.on("end"/"close")` → `matarAgora(0)`** — fechar o terminal encerra
    limpo (mata o filho e sai), sem o supervisor tentar reiniciar sobre um terminal morto.
- **Sem `child.unref()`**: confirmado que não existe nenhuma chamada `unref()` no launcher
  (nada a remover) — o filho Python é direto (não-`detached`), então morre junto com o
  terminal; o supervisor (`close` → auto-restart até 3×) e a propagação de código na
  saída permanecem intactos.
- Bump 0.1.33 → 0.1.34 (package.json, cli.mjs, app/main.py APP_VERSION + canonical) + CHANGELOG.

## 0.1.33 — 2026-11-05

- **Release da correção da tela preta em `/api-keys` (publicada por este pipeline).**
- Esta versão leva a correção da tela preta — causa raiz `useApp()` sem import em
  `ApiKeys.jsx`, mais as proteções `ErrorBoundary` (raiz e por rota), `loading`,
  `try/catch`, tratamento de 401/403 e o fix `{produto}/{dominio}` em
  `PaginasCriadas` — como uma **nova versão publicada pelo workflow padrão**
  (dispatch `dist-tag=next` → tag `v0.1.33` → promote `latest`), para que o NPM
  registre a correção com a assinatura de publicação desta sessão.
- Alteração: bump de patch 0.1.32 → 0.1.33 (`package.json`, `scripts/cli.mjs`,
  `app/main.py` APP_VERSION + canonical). O `frontend/dist` já contém o bundle
  corrigido (`index-Cn9TlyKh.js`), então o pacote publicado inclui o fix em `/api-keys`.

## 0.1.32 — 2026-11-04

- **HOTFIX CRÍTICO — tela preta em `/api-keys` (e `/hosting/paginas`) eliminada.**
- **Causa raiz 1 (a tela preta):** `pages/ApiKeys.jsx` usava `useApp()` (RBAC,
  desde a 0.1.22) **sem o import correspondente** — `ReferenceError` em todo
  render derrubava a árvore inteira do React: clique no menu ou URL direta
  resultavam em página vazia (fundo escuro = "tela preta"). Corrigido com
  `import { useApp } from "../App"`.
- **Causa raiz 2:** `pages/PaginasCriadas.jsx` tinha `{produto}`/`{dominio}` como
  **expressões JSX** dentro de texto explicativo (`{produto}/index.html` não
  estava em string) — mesma queda de árvore na rota `/hosting/paginas`.
  Agora tudo em `<code>{`...`}</code>`.
- **ErrorBoundary (fim da tela preta como classe de bug):** novo
  `components/ErrorBoundary.jsx`; cada rota é renderizada dentro dele
  (`<Pagina>` no `App.jsx`) e a raiz também é protegida (`main.jsx`). Um crash
  em qualquer página passa a mostrar mensagem amigável + erro + botões
  ("Tentar novamente", "Recarregar", "Voltar ao Painel"), sem apagar o app.
- **ApiKeys endurecido:** estado de `loading` (esqueletos enquanto carrega),
  `try/catch` com status HTTP (401 = sessão expirada → aviso + "Sair e entrar
  novamente"; 403 = RBAC → "Acesso restrito ao Super Admin") e *optional chaining*
  (`settings?.api_keys`) para dado ausente não quebrar a renderização.
- `api.js` agora anexa `status` ao `Error` das respostas não-OK — permite à UI
  distinguir 401/403 de falhas de rede.
- Frontend rebuildado (`frontend/dist` versionado) — o pacote npm serve o build
  corrigido sem o usuário precisar rodar build.
- Verificação: sonda SSR (render de todas as 24 páginas em Node, sem navegador)
  — 100% das páginas renderizam sem crash (antes: ApiKeys e PaginasCriadas
  quebravam).

## 0.1.31 — 2026-11-04

- **HOTFIX — startup do uvicorn silenciado (terminal 100% estático ao subir).**
- `app/services/logging_setup.py` (`uvicorn_log_config()`): loggers `uvicorn` e
  `uvicorn.error` passam a `WARNING`. As 4 linhas INFO de ciclo de vida —
  "Started server process", "Waiting for application startup.",
  "Application startup complete." e "Uvicorn running on http://127.0.0.1:8188"
  — **não aparecem mais**. Erros REAIS (nível ERROR, ex.: porta em uso) continuam
  saindo no terminal e em `storage/logs/app.log`.
- Resultado: o terminal exibe apenas o box do ProdMaker (a URL já é impressa pelo
  launcher `scripts/cli.mjs` depois de o servidor começar a ouvir) e eventuais erros
  reais — o restante do boot fica limpo. Testado: boot + rajada de requisições →
  zero linhas de startup do uvicorn no terminal, exit 0 em Ctrl+C, sem traceback.
- `AccessFormatter` mantido como rede de segurança (inerte com `access_log=False`).
- Bump 0.1.31 (package.json, cli.mjs, main.py APP_VERSION + canonical) + CHANGELOG.
  (0.1.30 já havia sido publicada pela sessão concorrente — renumera por colisão.)

## 0.1.30 — 2026-11-04

- **HOTFIX — terminal 100% silencioso ao navegar + formatação + morte do filho
  explícita.**
- **Access log do uvicorn desligado no terminal** (`app/main.py`):
  `uvicorn.Config(..., access_log=False)` — navegar pelas telas (CSS/JS/SPA/API)
  não imprime mais nenhuma linha `INFO: 127.0.0.1... "GET /api/..." 200 OK`.
  Ciclo de vida (startup/shutdown) e erros reais (500/traceback) continuam
  saindo — só o ruído de acesso sai. O handler de arquivo do
  `logging_setup.py` passa a escutar apenas os loggers da aplicação (`app.*`),
  isolando o formatter (sem `KeyError: client_addr`). *(O `access_log=False` em
  si entrou no `0.1.29`; aqui ficam as correções restantes do mesmo pedido.)*
- **Formatação do launcher (`scripts/cli.mjs`)**: `Aguardando o servidor ficar
  pronto` agora é impresso com `console.log` (`\n` garantido) — o banner do
  Python (`[ProdMaker] Iniciando em...`, que chega pelo proxy de stdout) não
  nasce mais colado na mensagem. Resultado: "Aguardando o servidor ficar
  pronto..." → ciclo de vida do Python em linhas próprias → "Servidor pronto."
  → caixa de URL.
- **Morte do filho explícita**: `child.on("exit", (code, signal))` imprime
  código **e** sinal do processo Python quando ele morre sozinho, com o caminho
  de `storage/logs/app.log` — um retorno misterioso ao prompt do PowerShell
  agora tem causa registrada no terminal (o supervisor continua reiniciando até
  3 vezes em quedas reais).
- Spawn do servidor confirmado: `windowsHide: true` + `stdio: ['inherit',
  'pipe', 'pipe']` (sem janela de CMD, com proxy de logs pelo Node).
- Bump: `0.1.30` (a `0.1.29` já estava publicada no registry).

## 0.1.29 — 2026-11-04

- **HOTFIX — terminal 100% estável após subir (nada de spam ao navegar).**
- `app/main.py`: `uvicorn.Config` agora passa **`access_log=False`** — cada acesso
  HTTP (CSS/JS/SPA/API) **não imprime mais** uma linha de access log no terminal. O
  ciclo de vida e os erros reais continuam saindo; o terminal fica limpo enquanto o
  usuário navega pelo sistema.
- `app/services/logging_setup.py` (`configure()`): o handler de arquivo passa a ser
  anexado **apenas aos loggers da aplicação (`app.*`)** — não mais aos loggers do
  uvicorn. Um `logging.Formatter` global nos loggers do uvicorn referenciava campos
  (`client_addr`...) ausentes no record do access log, gerando `--- Logging error ---`
  a cada requisição. O uvicorn é configurado à parte por `uvicorn_log_config()`.
- Nota: o **heartbeat periódico** já havia sido removido no `0.1.28` (terminal estático
  após subir) e o `KeyError: 'client_addr'` no access log já fora corrigido no `0.1.27`
  (via `uvicorn.logging.AccessFormatter`). Este hotfix fecha o ciclo desligando o
  access log no terminal e isolando o formatter em `app.*`.

## 0.1.28 — 2026-11-03

- **HOTFIX — terminal limpo: removido o heartbeat periódico.**
- A mensagem `[ProdMaker] servidor ativo em http://localhost:8188 — HH:MM:SS`
  era impressa a cada 60s pelo `setInterval` do launcher (`scripts/cli.mjs`),
  poluindo visualmente o terminal. Removida por completo (intervalo e os dois
  `clearInterval` associados).
- O terminal fica **estático** após subir o servidor — nenhuma mensagem
  periódica. O monitoramento de vida continua existindo, silencioso, em
  `storage/logs/app.log` (uvicorn registra startup, cada requisição e o
  encerramento) e pelo supervisor: se o processo cair de verdade, o launcher
  ainda reinicia sozinho (até 3 vezes) e avisa no terminal.
- Bump duplo 0.1.28 (`app/main.py` APP_VERSION + canonical, `package.json`,
  `scripts/cli.mjs`).

## 0.1.27 — 2026-11-03

- **HOTFIX CRÍTICO — "Failed to fetch"/ERR_CONNECTION_REFUSED na primeira abertura
  + 500 em `GET /api/vendas`.**
- **Launcher (`scripts/cli.mjs`): a URL só é impressa quando o servidor está
  ouvindo.** Antes a caixa de URL era impressa antes do spawn — o boot do Python
  (import do FastAPI + abertura do SQLite, 2-5s) fazia o navegador receber
  conexão recusada, e a UI do React mostrava "Failed to fetch" (tela Seus
  Produtos) ou `ERR_CONNECTION_REFUSED` ao abrir rota SPA (`/api-keys`) direto.
  Agora: spawn → `waitReady()` (poll de `/api/health` a cada 250ms, timeout 30s)
  → caixa de URL. Em timeout, alerta com dica de debug (`npm run debug`,
  `storage/logs/app.log`).
- **`GET /api/vendas` voltava 500 sempre:** `vendas.list_vendas(user["user_id"])`
  passava o `user_id` no parâmetro **`limit`** (a assinatura é
  `(limit=300, user_id="")`) e o SQLite estourava `datatype mismatch` no `LIMIT`.
  Corrigido para chamada por nome (`user_id=...`) + defesa no serviço: `limit`
  não-inteiro volta ao padrão em vez de quebrar.
- **Roteamento SPA verificado (já estava correto):** `@app.get("/{full_path:path}")`
  serve `index.html` para qualquer rota não-API (`/api-keys`, `/dashboard`,
  `/produtos`, `/configuracoes/plano` — reload e acesso direto OK) e devolve 404
  JSON para `/api/*` inexistentes. Rotas de API são declaradas antes do fallback.
- **Interceptor do frontend verificado:** `api.js` já envia `credentials: "include"`
  (cookie de sessão) e o Bearer do `localStorage` quando existe; o role vem de
  `/api/auth/session` (`dan.hachuel@gmail.com` → `admin` em qualquer modo).
- Varredura de 30 endpoints autenticados: só `/api/vendas` quebrava — os demais
  (produtos, dashboard, settings, paginas, campanhas, investimentos, vendas/resumo,
  billing, email, pins, etc.) respondem 200.
- **`storage/logs/app.log` — ruído eliminado:** o formatador do access log do
  console era um `logging.Formatter` puro com `%(client_addr)s`, mas o uvicorn
  passa os dados em `record.args` — cada requisição gerava um
  "--- Logging error --- KeyError: 'client_addr'" no terminal. Agora usa o
  `uvicorn.logging.AccessFormatter` (extrai args → atributos). O arquivo
  app.log continua íntegro (linhas de acesso corretas).

## 0.1.26 — 2026-11-03

- **HOTFIX CRÍTICO — janela NATIVA do `cmd.exe` não abre mais no Windows (MobaXterm).**
- Causa raiz (dois fatores): (1) `detached: true` no `spawn` cria o Python com
  `DETACHED_PROCESS` — ele não herda o console, e o Windows **aloca um novo console**
  (a janela preta). (2) `stdio: 'inherit'` no Windows força o filho a usar um console
  **físico** herdado, que o **MobaXterm não consegue herdar** corretamente (usa pty).
- Correção (refatoração do spawn do servidor em `scripts/cli.mjs`):
  - **removido `detached: true`** — o Python fica como **filho direto** do Node (se o
    MobaXterm fechar, o servidor cai junto — comportamento normal de filho de terminal);
  - **`stdio: ['inherit', 'pipe', 'pipe']`** — o Python não herda console de saída, então
    o Windows **não aloca janela de CMD**; `stdin` segue `inherit` (teclado preservado);
  - **Node virou proxy dos logs**: `child.stdout`/`child.stderr` são repassados a
    `process.stdout`/`process.stderr` — os logs do Uvicorn aparecem **só no MobaXterm**.
    Durante o `stopping` os chunks são drenados mas **não** repassados (Ctrl+C silencioso);
  - `windowsHide: true` + `shell: false` preservados; **supervisor** (`on('close')` →
    auto-restart até 3x) e o `taskkill /F /T /PID` no SIGINT mantidos.
- Ctrl+C permanece 100% silencioso (trava `app/core/shutdown.py` + `os._exit` no
  `_SilentServer`), sem traceback de `KeyboardInterrupt`/`CancelledError`.

## 0.1.25 — 2026-11-03

- **HOTFIX CRÍTICO — janela preta de CMD não abre mais no Windows.**
- Causa raiz: `detached: true` no `spawn` do launcher faz o libuv criar o processo
  filho com `DETACHED_PROCESS` no Windows — sem console herdado, o Windows
  alocava um **novo console** para o Python (`python.exe` é app de console),
  surgindo uma janela de CMD sem autorização do usuário (mais visível no
  MobaXterm, que usa pty em vez de console Windows).
- Correção: **`windowsHide: true`** (`CREATE_NO_WINDOW`) em todos os spawns do
  launcher — spawn principal do servidor, `runCommand` (pip/venv), `taskkill` do
  Ctrl+C e nos `spawnSync` de detecção de Python/código mestre/doctor.
- `stdio: 'inherit'` preservado: os logs continuam saindo **no terminal atual**
  (MobaXterm/CMD) — a flag só impede a criação da janela, não redireciona saída.
- `package.json` revisado: nenhum script chama `.bat`/`.cmd` — `npm run debug`
  chama o executável Python direto (`venv\Scripts\python.exe -m app.main`).
- **Backend ainda mais à prova de Ctrl+C (defesa em profundidade):** `app/main.py`
  passa a rodar um `uvicorn.Server` próprio (`_SilentServer`) cujo `shutdown()`
  chama `os._exit(0)` **depois** de fechar conexões + lifespan — impedindo que o
  uvicorn reemitir o sinal capturado (KeyboardInterrupt) e que o asyncio desmonte
  tarefas pendentes (a origem real do `CancelledError`). Lifespan tolerante
  (`_prodmaker_lifespan`) engole `KeyboardInterrupt`/`CancelledError` e a
  telemetria OpenTelemetry é desligada explicitamente (env `OTEL_*` +
  `telemetry={tracing,metrics,logs,operation_spans: False}`), removendo a camada
  `fastapi.telemetry._runtime` do ciclo de encerramento.

## 0.1.24 — 2026-11-07

- **HOTFIX DEFINITIVO — trava de shutdown (sem traceback no Ctrl+C).**
- Novo `app/core/shutdown.py` (instalado no import do `app/main.py`): `sys.excepthook`
  e `threading.excepthook` globais tratam `KeyboardInterrupt` e
  `asyncio.CancelledError` como encerramento imediato (`os._exit(0)`) — sem traceback,
  mesmo que rotas/módulos futuros alterem o comportamento; telemetria do FastAPI
  desligada por variável de ambiente.
- `uvicorn.run()` protegido pelo mesmo `try/except` (encerramento silencioso com
  código 0).
- Launcher: Ctrl+C/SIGTERM agora **mata o processo Python à força**
  (`taskkill /F /T /PID` no Windows, `SIGKILL` em Unix) e retorna ao prompt
  instantaneamente, sem dar tempo de impressão de traceback.

## 0.1.23 — 2026-11-06

- **HOTFIX — servidor encerrando silenciosamente no Windows + log persistente.**
- **Log persistente:** `services/logging_setup.py` — Uvicorn passa a gravar em
  `storage/logs/app.log` (além do terminal) e exceções não tratadas
  (`sys.excepthook`) são registradas no arquivo; o launcher informa o caminho.
- **Launcher:** spawn agora usa `python -m app.main` (entry point próprio com
  log_config); processo **detached** (grupo próprio — imune a sinais de fechamento
  do terminal); **SIGHUP ignorado** (terminal que fecha/detacha não derruba mais o
  supervisor); nenhuma morte proativa por health check (heartbeat é apenas
  informativo); auto-restart real (até 3 tentativas com backoff de 2s) mantido e
  testado.
- **`npm run debug`:** novo script que sobe o Python diretamente
  (`.\venv\Scripts\python.exe -m app.main`), sem o wrapper Node — traceback fatal
  aparece na tela.
- Manual/README: comando manual agora é `python -m app.main`.

## 0.1.22 — 2026-11-05

- **HOTFIX — RBAC (roles) + Painel Super Admin.**
- Banco: nova tabela `usuarios` (user_id, email, role); role `'admin'`/`'user'`.
- **Regra de Ouro:** o e-mail `dan.hachuel@gmail.com` é **sempre admin** em qualquer
  autenticação; no **modo DEV** (código 1234) o usuário padrão é admin; demais
  e-mails (Supabase) entram como `user` — com upsert automático a cada login.
- Backend: `get_current_user` passa a retornar `role`; nova dependência
  `get_admin_user` (403 se não for admin). `PUT /api/settings`, rotas do Stripe
  (`/api/billing/assinatura|historico|checkout`), TikTok (`/api/tiktok/token`) e
  OAuth Google (`/api/google/oauth/url`) são **admin-only**. `GET /api/settings`
  filtra chaves de infraestrutura (Supabase, Stripe, GitHub, Cloudflare, Redis)
  para não-admin. `/api/auth/session` devolve o role.
- Frontend: role salvo no estado global; **Sidebar** esconde "Chaves de API" e
  "Plano & Assinatura" para não-admin; guard de rota redireciona usuário comum
  ao Painel (403 implícito); Chaves de API mostra só chaves de trabalho
  (LLM/Meta/Google/TikTok/Pinterest/Telegram/Gamma) para user; novos cards
  **Supabase** (SUPABASE_URL/ANON_KEY) e **Stripe** (SECRET_KEY/WEBHOOK_SECRET)
  visíveis só para o Super Admin.

## 0.1.21 — 2026-11-04

- **Fase 13 — Autenticação Multi-tenant com Supabase Auth.**
- Backend: dependência `supabase` (import preguiçoso — o servidor sobe sem ela);
  `services/auth_supabase.py` com validação do JWT via SDK (`auth.get_user`, cache de
  5 min por token); `deps.py` com `get_current_user` lendo `Authorization: Bearer`;
  `GET /api/auth/config` expõe modo cloud/dev + chaves públicas para o frontend;
  `GET /api/auth/session` aceita token Supabase (prioridade) ou cookie local.
- **Fallback DEV:** sem `SUPABASE_URL`/`SUPABASE_ANON_KEY` (ou com `DEV_MODE=true`)
  o login local por código mestre (1234/admin) continua funcionando com o user_id
  padrão `00000000-0000-0000-0000-000000000000`.
- Banco: default `user_id` agora é o UUID de DEV em todas as tabelas (novas instalações)
  e migração automática atualiza registros antigos (`''` → UUID de DEV) — dados
  existentes continuam visíveis no modo local.
- CRUD multi-tenant: produtos, páginas, vendas (lista/resumo/criação), campanhas,
  palavras (AdsWords), domínios, pins, infoprodutos e investimentos filtram por
  `user_id` na listagem, carimbam na criação e validam posse em update/delete.
- Frontend: login com abas **Criar Conta / Entrar** via `@supabase/supabase-js`
  (e-mail + senha), token JWT salvo em `localStorage` e enviado no header
  `Authorization` de todas as requisições; Sair limpa o token e chama `signOut`;
  guard de rota existente redireciona para /login sem sessão.
- dependência frontend: @supabase/supabase-js.
- Webhooks de venda (públicos, sem usuário autenticado) permanecem registrando com
  o UUID de DEV — atribuição por página/usuário fica como refinamento da próxima etapa.

## 0.1.20 — 2026-11-03

- **HOTFIX 3 — install inteligente (verificação real de dependências).**
- Antes de chamar o pip, o launcher executa `pip list --format=freeze` no venv, compara com o
  `requirements.txt` e, se tudo estiver instalado nas versões corretas (ou superiores),
  **não roda pip install**: imprime apenas `[✓] Dependências já instaladas e atualizadas.
  Ignorando pip install.`
- Se algo faltar (versão ausente/desatualizada), instala **apenas os pacotes em falta** e em
  modo silencioso (`-q --no-input --disable-pip-version-check`), com retry após atualizar
  o pip em caso de falha.
- Cache `storage/venv_state.json` (sha256 do requirements.txt + contagem de pacotes no venv):
  quando nada mudou, a verificação é feita por leitura de diretório (milissegundos). Cache
  invalida automaticamente quando o requirements.txt muda ou pacotes são removidos do venv.

## 0.1.19 — 2026-11-02

- **HOTFIX 2 — launcher em modo SUPERVISOR (servidor encerrando sozinho).**
- Se o processo do servidor morrer (sinal do terminal, quirk de MobaXterm/Cygwin,
  crash), o launcher **reinicia automaticamente** (até 3 tentativas, backoff 2s) em
  vez de fechar o terminal; só desiste depois de 3 mortes consecutivas — e ainda
  assim imprime o comando manual para ver o traceback.
- Heartbeat no terminal a cada 60s ("servidor ativo...") para o usuário ver que
  está vivo; tratamento explícito de SIGINT/SIGTERM/**SIGHUP**; `shell: true` no
  Windows mantido (terminal anexado); `cli.mjs` reescrito sem mojibake.

## 0.1.18 — 2026-11-02

- **HOTFIX — Motor de Publicação: 1 repositório por domínio + 1 pasta por produto.**
- `publish.py` reescrito: resolve o dono via `GET /user`; verifica `GET /repos/{owner}/{dominio}`
  e **cria o repositório automaticamente** (`POST /user/repos`, público, auto_init) quando não
  existe; commit em `{product_slug}/index.html` (atualizando sha quando o arquivo já existe);
  retorno com `repo`, `repo_criado`, `path`, `pages_url` = `https://{dominio}/{slug}/`.
- `POST /api/paginas/{id}/publicar` agora recebe `{dominio_id}`, **valida que o domínio existe
  e está online**, deriva o slug do produto vinculado e grava `dominio_id` + URL final em
  `paginas` (nova coluna `dominio_id`, migração automática).
- Frontend: **modal "Publicar" com dropdown de domínios cadastrados** (pendentes desabilitados),
  aviso "Se o repositório para este domínio ainda não existir, ele será criado automaticamente",
  resultado com repo/caminho/link final; Builder passa a publicar no primeiro domínio online.
- Sem token GitHub: erro amigável com instrução (PAT com escopo repo em Chaves de API).

## 0.1.17 — 2026-11-01

- **HOTFIX — servidor encerrando sozinho no Windows (CMD/MobaXterm/PowerShell).**
- Launcher: no Windows o processo Python é iniciado com `shell: true` além de
  `stdio: 'inherit'`, mantendo o terminal anexado; nova mensagem explícita
  "O servidor está rodando. Mantenha esta janela aberta. Pressione CTRL+C para encerrar.";
  se o filho morrer em menos de 3 segundos com código ≠ 0, o launcher imprime o
  traceback hint e o comando manual em vez de sair em silêncio; `child.on("error")`
  também diagnosticado.
- **database.py à prova de crash:** `ensure_db()` recriado com try/except por
  instrução (CREATE TABLE IF NOT EXISTS + ALTERs de migração) e recuperação de
  arquivo SQLite corrompido — o banco ruim é movido para
  `prodmaker.db.corrupt-AAAAMMDD-HHMMSS` e um novo é criado; o Uvicorn nunca cai
  na inicialização por causa do banco.
- **Fallback manual:** `app/main.py` agora tem entry point (`python -m app.main`
  sobe o uvicorn na porta 8188) para ver o traceback completo no terminal.
- README/MANual: seção "Se o servidor fechar sozinho" com o comando manual
  `.\venv\Scripts\python.exe -m app.main` (na pasta do ProdMaker).

## 0.1.16 — 2026-10-31

- **Fase 12 — Billing Stripe + E-mail Marketing (AdsAcademy) + Supabase multi-tenant pronto.**
- **Billing:** `seed/planos.json` (Local grátis / Lançador PRO R$97 / Escala AGENCY R$297),
  página **Plano & Assinatura** com cards, e-mail de conta e botão Assinar (abre o
  Checkout do Stripe em nova aba); `POST /api/billing/checkout`, `/api/billing/assinatura`,
  `/api/billing/historico` e **webhook público** `/api/billing/webhook` com verificação
  de assinatura HMAC-SHA256 (t=...,v1=...) processando checkout.session.completed,
  invoice.paid e customer.subscription.deleted. Sem chaves Stripe o app segue 100%
  liberado em modo local (nenhuma trava de pré-registo).
- **E-mail Marketing (AdsAcademy):** sequências com gatilho (`venda_recebida` dispara
  automaticamente a cada webhook de venda, `produto_salvo`, `manual`), variáveis
  {{nome}}/{{produto}}/{{valor}}/{{link}}, envio pelo apprise já integrado (mailtos://,
  tgram://...), editor de sequências, envio manual e histórico com status/erro. A
  plataforma completa emareach fica como backlog da nuvem.
- **Supabase multi-tenant:** `DATABASE_URL` agora também aceita o alias **`SUPABASE_DB_URL`**
  (connection string do Supabase) mantendo SQLite como fallback — user_id já cobre as
  15 tabelas; a ativação do multi-tenant depende apenas do Supabase Auth (backlog).
- Novas tabelas: `assinaturas`, `email_sequencias`, `email_envios`.

## 0.1.15 — 2026-10-31

- **Fase 11 — TikTok Ads real + Anti-Fraude AdsPixel (Redis).**
- **TikTok Ads (publicação automática):** `publish_tiktok.py` — troca do auth_code por
  access_token/refresh_token (`POST /api/tiktok/token`) e criação de campanha + grupo
  PAUSADOS via Marketing API v1.3 (objective CONVERSIONS, budget diário US$,
  placement automático); passo final do criativo com instrução honesta quando não há
  mídia. Erros da API atribuídos. Card TikTok em Chaves de API ganhou auth_code +
  botão "Trocar auth_code por token". AdsCreator passa a publicar TikTok de verdade.
- **Anti-Fraude (AdsPixel):** `fraude.py` seguindo o padrão do redis-datasets/fraud-detection —
  **IP blacklist (Redis Cuckoo Filter)** + **click spamming (Sorted Set com janela de 60s e
  limite de 10 cliques)**; **fallback SQLite automático sem Redis**; página **Anti-Fraude**
  (/tracking/fraude) com status do motor, bloqueio/desbloqueio manual, cópia da lista e
  métricas de spam 24h. O `/track` agora avalia IP bloqueado antes de gravar e o pixel
  nunca quebra a página do visitante. Card **Redis** em Chaves de API (REDIS_URL).
- OAuth Google Ads (item 1 da Fase 11) já estava entregue na 0.1.12.

## 0.1.14 — 2026-10-31

- **Fase 10 — REVISÃO (fechamento das lacunas apontadas na criação de produto/PDF).**
- **`POST /api/builder/generate-product`:** gera o **conteúdo completo** do produto em
  Markdown conforme o agente low-ticket — 1. Capa (≤6 palavras); 2. Diagnóstico (5 motivos);
  3. Solução (5–7 passos); 4. Exemplos (3 casos); 5. Checklist; 6. Bônus.
- **`POST /api/builder/generate-assets`:** 3 Order Bumps (checkout +R$21,90 · upsell +R$197 ·
  parceiro 50/50) + **Quiz com IA** (5 perguntas) — rota própria conforme imagem 4.
- **`POST /api/builder/generate-landing`:** landing page de vendas com as **12 seções
  validadas**, salva em `paginas` com preview em `/pages/{id}`.
- **Wizard com 4 passos:** (1) mineração + parceiro; (2) **seleção de formato** (E-book/
  Planilha/Mini-curso/Desafio/Workshop) + estrutura + assets + preço R$27–97; (3) conteúdo
  completo + **PDF** + landing page; (4) **12 anúncios + 10 pins** + **Publicar no GitHub +
  Cloudflare** (reaproveita o motor da Fase 4).
- `generate-ads` agora devolve também os 10 pins; `generate-pdf` usa o conteúdo completo
  quando disponível (antes renderia só o esqueleto).
- **Salvamento completo:** `salvar` grava anúncios + pins e **cria o registro em `produtos`**
  (status aprovado, vinculado via `infoprodutos.produto_id`) — AdsPages e AdsCreator passam
  a consumir o produto do builder automaticamente.

## 0.1.13 — 2026-10-31

- **Fase 10 — Product Builder Wizard (motor de criação de ofertas).**
- Studio substituído pelo **Wizard de 3 passos**: (1) mineração de **5 ofertas validadas**
  a partir do nicho (promessa, dores, entregáveis, bônus, preço R$27–97) + registro do
  **Parceiro 50/50**; (2) **estrutura** (módulos com aulas, e-books, ferramentas, **Quiz
  com IA** e **3 Order Bumps** — checkout +R$21,90, upsell +R$197, parceiro 50/50) +
  precificação com trava de faixa; (3) **12 anúncios** (Prova social/material/lógica,
  Desafio-garantia, Comparação isso-vs-aquilo) com cópia por anúncio + **exportação de PDF**
  (Markdown → HTML A4 → PDF) e **prompts de imagem** para Gamma/Canva.
- Backend: `services/builder.py` + `api/builder.py` (`POST /api/builder/generate-offers`,
  `/generate-structure`, `/generate-ads`, `/generate-pdf`, `/salvar`). Tudo é salvo em
  `infoprodutos` (novas colunas `oferta_json`, `estrutura_json`, `anuncios_json`, `preco`,
  `parceiro` com migração automática) para AdsPages/AdsCreator consumirem.
- Novos prompts no seed: `builder-ofertas.md`, `builder-estrutura.md`, `builder-anuncios.md`.
- Rota `/studio` agora abre o Wizard; barra de progresso com "passo X de 3".

## 0.1.12 — 2026-10-31

- **Parte 10 — Polish E2E + OAuth Google 1 clique + radar Supabase + ROAS real.**
- **OAuth Google (Contas do Google real):** `GET /api/google/oauth/url` monta o consentimento
  (scope adwords, access_type=offline, prompt=consent) e `GET /api/google/callback` troca o
  código e **salva o refresh_token automaticamente** em Chaves de API. Página "Contas do
  Google" com status de conexão, botão conectar/reconectar (popup) e instruções do redirect
  `http://localhost:8188/api/google/callback`. Basta colar Client ID/Secret uma vez.
- **Radar Supabase (camada pronta, multi-tenant NÃO ativado):** `dbengine.py` abstrai o banco —
  SQLite continua o padrão; definindo `DATABASE_URL` (PostgreSQL/Supabase) o sistema conecta
  via psycopg (dependência declarada, import preguiçoso), com tradução de placeholders `?`→`%s`
  e linhas dict (mesmo acesso por coluna nos serviços). Todas as 12 tabelas passaram a ter
  `user_id` (migração ALTER aplicada automaticamente nos bancos existentes) — base para o
  isolamento multi-tenant via Supabase Auth na próxima etapa.
- **ROAS real:** tabela `investimentos` (gasto diário em tráfego) + registro/remoção no
  Dashboard; cards **Investimento**, **ROAS** (Receita ÷ Investimento) e **Lucro Líquido**
  (Receita − Investimento) calculados com dados reais — sem investimento registrado, ROAS
  mostra "—" (nunca inventado).
- **Contas do Google** saiu do placeholder — menu 100% implementado.

## 0.1.11 — 2026-10-30

- **Parte 9 — Pinterest (orgânico), Logs unificado e FAQ/Documentação** — fecha o menu do AdsX.
- **Pinterest funcional:** geração de 10 ideias de pins por IA (título ≤100 chars, descrição ≤500,
  texto na imagem, sugestão de imagem), board/link por produto, estados (ideia → pronto →
  agendado → publicado), exportação CSV (selecionados ou todos) e agendamento via py3-pinterest
  (import preguiçoso; erros honestos quando sem credenciais/sessão manual).
- **Logs unificado:** tabela com Operação, Estado, Data/Hora, Origem e Detalhes agregando
  campanhas, páginas, infoprodutos, vendas, notificações e visitas — com filtros por operação,
  estado e busca livre + cópia da linha.
- **FAQ & Documentação:** FAQ em accordion (login/REGRA ZERO/chaves/publicação/tracking/etc.)
  + guias de referência servidos do `seed/references` (pixel-e-tuneis.md, webhooks-de-venda.md)
  + link para /legal (verificação de aplicação LGPD).
- requirements.txt: + apprise, py3-pinterest (imports preguiçosos — boot preservado).
- Nova tabela `pins`. Único módulo restante como placeholder: **Contas do Google** (OAuth
  multi-conta — backlog da parte de contas).
- **Conjunto AdsX completo:** Seus Produtos · AdsDashboard · AdsHosting · Infoprodutos ·
  AdsPages · AdsWords · AdsCreator · AdsTracking (Visitas/Vendas/GCLID) · AdsBot · Pinterest ·
  Chaves de API · Notificações · Logs · FAQ.

## 0.1.10 — 2026-10-30

- **Parte 8 — AdsBot (Lançamento Assistido) + Dashboard real + Notificações (adsNotify).**
- **AdsBot:** wizard de 6 etapas (Produto → Página → Publicar → Campanhas → Tracking →
  Conclusão) com progresso salvo no banco e retomável; marcação de etapas concluídas;
  **Relatório de Lançamento** (produto + resumo da análise IA, páginas vinculadas com URLs
  públicas, campanhas com CPA/orçamento e o checklist final do seed).
- **Dashboard com dados reais:** conversões, receita, comissão, visitas, produtos, páginas,
  campanhas e infoprodutos; banner do lançamento em andamento ("faltam X passos" — efeito
  meta); últimas vendas e últimas páginas. ROAS explicitamente ausente até haver registro
  de investimento (nunca inventado).
- **Notificações (adsNotify):** toggles por evento (venda recebida, campanha publicada,
  página publicada, infoproduto gerado), canais apprise por URL (Telegram entra
  automaticamente quando Bot Token + Chat ID estão em Chaves de API), teste de envio e
  histórico local com status/erro. Hooks disparados nos fluxos reais — falha de envio
  nunca quebra a operação principal.
- Novas tabelas: `lancamentos`, `notificacoes`. Novos endpoints: `/api/lancamentos/*`,
  `/api/notificacoes/*`, `/api/dashboard`.

## 0.1.09 — 2026-10-30

- **Parte 7 — AdsWords & AdsCreator (palavras-chave e campanhas).**
- **AdsWords funcional:** geração de palavras-chave + negativas por IA (prompt do seed,
  negativas padrão aplicadas automaticamente), listas por produto (positivas/negativas com
  origem IA/manual), adição manual, remoção e cópia.
- **Gerador de criativos por IA** (fórmula gancho 3s + promessa + prova + CTA) reutilizado
  pelo AdsCreator (Google/Meta/TikTok).
- **AdsCreator — construtor de campanhas:** cards por plataforma, formulário que puxa
  produto vinculado (comissão → **CPA alvo 70%** no Google; regra criativos × ½ ticket no
  Meta; teste US$10–20 no TikTok), defaults do seed versionados, salva **rascunho** com
  plano completo (review modal com JSON do plano + palavras + criativos).
- **Publicação real (best-effort):** Google Ads via cadeia de mutates REST (orçamento →
  campanha PAUSADA → grupo → keywords frase + negativas → anúncio RSA), Meta Ads via
  Marketing API (campanha → conjunto → criativo → anúncio, POSTs simples) e TikTok como
  plano manual guiado. Tudo criado **PAUSADO para revisão**; erros por etapa com attribution;
  status por campanha (rascunho/publicada/erro).
- Novas tabelas: `palavras`, `campanhas`.

## 0.1.08 — 2026-10-30

- **Parte 6 — Minhas Vendas & Conversões GCLID.**
- **Vendas funcionais:** tabela com cards (vendas aprovadas, receita, comissão, conversões
  pendentes), adição manual, **importação CSV** (colunas em ordem livre + upload de arquivo),
  exclusão e filtro por status de conversão.
- **Webhooks de venda públicos:** `POST /api/webhook/sale/{hotmart|clickbank|digistore24|
  kiify|cakto}` com parser **tolerante** (percorre o JSON procurando valor, comissão, e-mail,
  transação, GCLID, produto e status — cada plataforma usa nomes diferentes; aceita JSON e form).
  Página lista as URLs prontas para copiar no postback de cada plataforma.
- **Matching por GCLID:** ao registrar venda com GCLID, o sistema cruza com a visita
  correspondente na tabela `visitas` (página, IP, origem) e marca 🎯 no GCLID rastreado.
- **Conversões offline (GCLID):** enxuta implementação REST `uploadClickConversions`
  (`services/gads.py`): refresh token OAuth → POST Google Ads API (versão configurável,
  default v22); upload individual ou **em lote** das pendentes; status por venda
  (pendente/enviada/erro) com erro atribuído; exige Google Ads completo em Chaves de API
  (developer token, client, refresh token, customer_id e **conversion_action**).
- Nova tabela `vendas` (com índices em gclid/created_at). Sem novas dependências Python
  (upload via httpx já incluso).

## 0.1.07 — 2026-10-27

- **Código de Ativação Mestre:** o login local agora valida o código de verdade.
  O backend define `MASTER_CODE` (`get_master_code()` — default `1234`, sobrescrevível
  via variável `PRODMAKER_MASTER_CODE`) e o alias **`admin`** também é sempre aceito;
  qualquer e-mail + código mestre entram. Códigos comuns deixam de ser aceitos
  (antes qualquer código ≥ 4 caracteres passava na validação simulada).
- **Launcher imprime o código ao iniciar:** o box de inicialização agora mostra
  `CODIGO DE ATIVACAO: <código>` (buscado direto do backend — fonte única de verdade,
  com fallback para env/default). Sessões já autenticadas continuam válidas (JWT 30 dias).
- **Robustez de boot:** imports de dependências de serviço (markdown, xhtml2pdf, httpx,
  bs4, dns) tornados preguiçosos — o servidor sobe com qualquer Python que tenha
  fastapi/uvicorn, e o erro claro (com instrução `prodmaker install`) aparece apenas na
  ação que precisa da dependência.
- Docs: MANUAL-INSTALACAO e README atualizados com o fluxo de login pelo código mestre.

## 0.1.06 — 2026-10-26

- **Parte 5 — AdsTracking: Minhas Visitas (AdsPixel) funcional, layout AdsX 1:1.**
- Página completa sobre a tabela `visitas`: barra superior com período (90 dias) e contagens;
  **alerta de POSSÍVEL DRENAGEM DE ORÇAMENTO** (IPs com ≥ 4 cliques repetidos) com botão
  "Copiar Todos (N IPs)"; cards de visitantes (IP, ID, cliques, dispositivo, último acesso) com
  **modal do visitante** (badge Humano, detalhes, abas IDs de Rastreamento / Payload JSON com
  copiar, e últimos eventos).
- Métricas: Visitas Humanas, Cliques/CTR, Checkouts, Vendas (zerados até chegarem webhooks —
  nunca inventados); 3 donuts CSS (Origem do Tráfego, Dispositivos, Sistemas Operacionais —
  parser de User-Agent local, sem serviços externos); **Fluxo de Tráfego ao Vivo** (SVG por
  hora) e **Funil de Conversão** (Visitas → Cliques → Checkouts → Vendas).
- Backend: `services/tracking.py` (agregações + parser UA + visitor_id por hash de IP) e
  `api/tracking.py` (`GET /api/tracking/dashboard`, `GET /api/tracking/visitante/{ip}`).
- Estado vazio honesto com instruções (configurar URL do `/track` via túnel + publicar páginas).

## 0.1.05 — 2026-10-26

- **Parte 4 — AdsPages & AdsHosting (geração de páginas, clonagem, pixel, domínios e publicação).**
- **AdsPages funcional:** pre-sell de afiliado e página de vendas (12 seções) geradas por LLM
  (templates do seed, idioma selecionável, dados preenchidos a partir do produto vinculado);
  **clonagem de páginas com higienização** (BeautifulSoup remove scripts, iframes, noscript e
  pixels/analytics do original); pré-visualização local em `/pages/{id}`, editor de HTML
  integrado e download.
- **Pixel próprio (AdsPixel) embutido** nas páginas geradas quando a URL pública do `/track`
  está configurada (card "Pixel de Rastreamento" em Chaves de API): pageview, clique em CTA e
  tempo na página, capturando gclid/utm/ref — endpoint `/track` (GET/POST + CORS) grava na
  tabela `visitas` (a UI de Minhas Visitas vem na sequência). Sem URL configurada, nenhuma
  tag é embutida (a UI não inventa dados).
- **AdsHosting — Domínios:** cards no layout AdsX com status pendente/online; verificação por
  DNS público (NS/A via dnspython) e, com API Token Cloudflare configurado, status da zona
  via API; name servers exibidos com botão copiar; "+ Tags, Pixels and Scripts (Opcional)"
  por domínio; adicionar/remover domínios.
- **Páginas Criadas:** tabela com preview, download, edição de HTML, status rascunho/publicada
  e **Publicar 🚀 via GitHub Contents API** (commit do HTML no repositório configurado em
  Chaves de API; Cloudflare Pages deploy automaticamente quando o repositório está conectado) —
  com link do commit e URL pública.
- Novas tabelas: `paginas`, `dominios`, `visitas`. requirements.txt: + beautifulsoup4, dnspython.

## 0.1.04 — 2026-10-25

- Favicon 🚀 (SVG) nas guias do navegador: app (SPA), login e páginas `/legal`.

## 0.1.03 — 2026-10-25

- **Parte 3 — Motor LLM + Chaves de API + Análise de Produto por IA + Studio de PDF.**
- **Motor LLM (`app/services/llm.py`):** pool NVIDIA NIM (compatível OpenAI) + Google Gemini
  com prioridade (1 = primeiro) e failover apenas em erros transitórios (quota, timeout,
  transporte, 429/5xx); erro de credencial/payload registrado com attribution e nunca
  mascarado. Importações preguiçosas — o servidor sobe mesmo sem deps de LLM instaladas.
- **Chaves de API funcional:** página com cards (AdsX api-grid) para NVIDIA, Gemini, Gamma,
  GitHub, Cloudflare, Telegram, Pinterest, Google Ads, Meta, TikTok e Canva (em breve);
  modais por card; LLMs com modelo/prioridade/ativo + **Testar chamada** (read-only, mostra
  latência e modelo); demais integrações com campos por serviço salvos no storage local.
- **Análise de produto por IA:** ao **✓ Aprovar**, se houver LLM ativo o produto recebe o
  plano de ataque (resumo, ângulos de copy, palavras-chave, negativas, brief da presell,
  público) via `seed/prompts/analise-produto.md`; modal 🧠 na listagem e regeneração via 🔬.
  Sem LLM configurado a aprovação funciona normalmente (sem travas).
- **Studio (Criar Infoproduto):** formulário completo (modo, formato, título, nicho, dor,
  avatar, resultado, prompt) → Modo Rápido (LLM → Markdown → HTML A4 → PDF via xhtml2pdf,
  sem dependências de sistema) e Modo Premium (Gamma AI: `POST /v1.0/generations` com
  `exportAs: "pdf"`, polling e download); resultado com download direto do PDF.
- **Biblioteca de Infoprodutos:** tabela (criado, título, formato, modo) com download de PDF,
  visualização do Markdown e exclusão.
- Backend reorganizado em módulos: `services/store.py` (settings), `services/database.py`
  (SQLite + migração: coluna `analysis` em produtos + tabela `infoprodutos`),
  `services/llm.py`, `services/pdf.py`, `services/gamma.py`, `api/llm.py`, `api/infoprodutos.py`.
- requirements.txt: + openai, google-genai, markdown, xhtml2pdf.

## 0.1.02 — 2026-10-25

- Launcher: caixa da URL em ASCII puro (evita mojibake de caracteres Unicode no CMD/Windows).
- Documentação (README/MANUAL): ressalva obrigatória — os comandos npx devem ser executados
  **fora da pasta do repositório** (dentro dela o npx prioriza o projeto local sem
  `node_modules/.bin`); para desenvolvimento local usar `node scripts\cli.mjs`.
- Validado ponta a ponta com o pacote publicado no registry (install com venv + deps,
  auto-migração de porta 8188→8189, health e SPA servidos).

## 0.1.01 — 2026-10-25

- **Parte 2 — Frontend React + Vite + Tailwind (base AdsX 1:1).**
- Tela de login 1:1: split-screen com lado escuro (`#0A0A0A`) — título com highlight violeta,
  4 etapas numeradas (Adicione o produto → Crie a Presell → Crie a Campanha → Receba Vendas)
  com setas rosa, orbs flutuantes violeta/rosa, partículas animadas — e lado claro com
  formulário (e-mail + código de ativação com olho mostrar/ocultar), seletor de idioma
  (PT/EN/ES), links de suporte e rodapé com Termos/Privacidade (`/legal`). **Sem marcas terceiras.**
- Painel AdsX 1:1: sidebar 260px com menu completo (Seus Produtos, AdsDashboard, AdsHosting,
  Infoprodutos, AdsPages, AdsWords, AdsCreator, AdsTracking, AdsBot, Pinterest, Contas do
  Google, Chaves de API, Notificações, Logs, FAQ), submenus expansíveis, badge de versão,
  botão Sair (gradiente); top bar com pill de contexto, avatar do usuário e **tema claro/escuro**
  via `data-theme` (variáveis CSS do protótipo).
- **Seus Produtos funcional:** busca, abas 🔍 Em Análise / ✓ Aprovados, tabela com ações
  (✏️ Editar, ✈️ AdsWord, ✓ Aprovar · 🛡️ AdsPages, 🎯 AdsCreator, ✈️ AdsWord, 🗑️), modal de
  adicionar/editar (nome, plataforma, nicho, link de afiliado, comissão, preço), estados vazios
  sem dados inventados.
- **AdsDashboard:** cards Conversões, Lucro Líquido, ROAS, Investimento (zerados até houver
  tracking real — a UI nunca inventa dados).
- Módulos restantes como placeholders documentados (o que vem em cada um).
- Backend: CRUD completo de produtos em SQLite (`/api/produtos` GET/POST/PUT/DELETE +
  `/aprovar`), versão 0.1.01.
- Auth: guard de sessão no frontend (cookie HMAC httpOnly), logout via sidebar.
- Workflow `publish-npm`: normalização canônica da versão solicitada antes do `npm version`
  (corrige `npm error Version not changed` no npm 11 / Node 24 quando o package.json já
  está na versão canônica da etiqueta visual pedida).

## 0.1.00 — 2026-10-25

- **Parte 1 — Fundação do repositório.**
- Monorepo npm `@danhachuel/prodmaker` (bin `prodmaker`) com launcher `scripts/cli.mjs`
  (comandos `install`, `run`, `doctor`) — REGRA ZERO: nunca abre o navegador, apenas
  imprime a URL `http://localhost:8188` no terminal.
- Backend FastAPI mínimo (`app/main.py`): auth local simulada (e-mail + código de
  ativação, cookie HMAC httpOnly, licença local 31/12/2099), `/api/health`,
  `/api/version`, `/api/settings` (GET/PUT com leitura protegida de JSON corrompido),
  SPA fallback para `frontend/dist` (Parte 2) e pasta `/legal`.
- Storage persistente em `PRODMAKER_HOME` (env → `C:\Users\danha\Documents\REPOSITORIO\ProdMaker`
  → `%USERPROFILE%\ProdMaker`): `storage/{state,pages,produtos,artifacts,downloads,logs}`
  + `settings.json` com defaults.
- Seeds versionados em `seed/`: prompts (infoproduto, página de vendas 12 seções,
  pre-sell, keywords, criativos, pins), negativas padrão Google Ads, defaults de
  campanha (Google/Meta/TikTok/Pinterest), árvore de decisão de otimização e
  checklist de lançamento.
- Pasta `legal/` servida em `/legal` (index, privacy LGPD, terms) para verificação
  de aplicação junto às plataformas.
- Workflow `publish-npm` adaptado (validação de metadados, smoke test do launcher,
  publicação com dist-tag `next`, verificação de tarball e promoção a `latest` via
  tag `vX.Y.ZZ`).
- Documentos: AGENTS.md (regras permanentes), README, MANUAL-INSTALACAO,
  THIRD-PARTY-NOTICES e Planejamento Único (v2.0).
