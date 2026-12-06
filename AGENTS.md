# Instruções do Repositório ProdMaker

> **⚠️ ATENÇÃO AGENTE:** Antes de iniciar qualquer tarefa, leia obrigatoriamente
> todos os arquivos em `.agents/skills/*/SKILL.md`. Eles contêm regras críticas
> para evitar regressões (morte do launcher, tela preta, EBUSY, corrupção de
> estado). Siga-as à risca. Na dúvida, não altere arquivos sensíveis.

## Nunca abrir o navegador (REGRA ZERO)
Ao iniciar, reiniciar ou atualizar a aplicação, é proibido abrir janela ou aba do
navegador por qualquer meio (Node, Python ou sistema). O launcher apenas imprime
a URL local (http://localhost:8188) no terminal; o usuário abre manualmente.
Violação = bug crítico, corrigir antes de qualquer publicação.

## Nunca abrir telas/janelas de CMD (REGRA ZERO — TERMINAL)
É PROIBIDO criar/publicar versões que abram qualquer janela/tela nativa de CMD
(cmd.exe/console) no computador do usuário. Todo processo filho (Python/worker)
deve subir sem alocar console novo: no Windows use `windowsHide: true`
(CREATE_NO_WINDOW) e, para o servidor, o **binário base do
venv com o `site-packages` no `PYTHONPATH`** — o `venv/Scripts/python.exe` é um
redirecionador cujo processo neto nasce sem as flags de ocultação e abriria um
console novo (a janela preta). O launcher só
imprime no terminal já existente (MobaXterm/CMD); o usuário nunca pode ver uma
janela preta piscar ao iniciar/rodar. Violação = bug crítico, corrigir antes de
qualquer publicação.

## 🚨 REGRA INVIOLÁVEL: ARQUITETURA DO LAUNCHER (WINDOWS/MOBAXTERM)
O launcher (`scripts/cli.mjs`) NÃO pode morrer sozinho. O MobaXterm envia sinais
espúrios (SIGINT/SIGHUP) quando a janela perde o foco ou é minimizada, e escrever
em console fechado gera EPIPE — ambos já derrubaram o app sem motivo. Por isso:
1. **MORTE CASADA (regra do dono do produto — hotfix 0.1.62):** o ProdMaker é um
   SaaS de TERMINAL: o terminal FICA TRAVADO e o Ctrl+C (ou fechar a janela)
   encerra Node E Python juntos, limpo. **TERMINANTEMENTE PROIBIDOS
   `detached: true` e `child.unref()` no spawn do Python** — o modelo daemon
   (sobreviver ao terminal) causou terminal "solto" e Ctrl+C que não encerrava.
   - o Python é **FILHO DIRETO**: `nodeSpawn` com `cwd` no `.runtime`,
     `windowsHide: true`, `creationFlags: CREATE_NEW_PROCESS_GROUP` (o Python não
     recebe o `CTRL_C_EVENT` bruto — quem encerra é o handler explícito, então o
     Ctrl+C é LIMPO) e `stdio: ['ignore', logFd, logFd]` em
     `storage/logs/app.log`. No Windows: binário **base** do venv + `PYTHONPATH`
     (evita o redirector, que abria console novo/janela preta);
   - o terminal é travado por **DOIS holds reais, juntos**: a ÂNCORA
     (`setInterval` global com o maior valor aceito, **sem `.unref()`**, +
     `stdin.resume()`) **E** o `readline.createInterface` ouvindo o `stdin`;
   - **Ctrl+C encerra limpo**: `process.on('SIGINT')` **e** `rl.on('SIGINT')`
     chamam `encerrarSessao` → `taskkill /PID /F /T` no filho + lock limpo +
     `process.exit(0)` (volta ao prompt). Fechar a janela (close do readline com
     `stdin.isTTY`) encerra os dois juntos; em stdin não-tty (pipe/CI) o EOF
     precoce NÃO derruba nada;
   - **morte casada**: qualquer saída do Node (`process.on('exit')`) leva o filho
     junto; se o filho morrer, o launcher imprime
     `[ERRO FATAL] O servidor Python morreu.` + últimas linhas do log e encerra
     também. Nada morre em silêncio. **NÃO existe watchdog de restart**;
   - quem serve a porta pública (UI + API) é o **PYTHON** — sem proxy Node no
     caminho;
   - `install`, `doctor` e `stop` (comandos terminais) encerram com
     `process.exit(0)` explícito no fim do trabalho;
   - o lock global `storage/prodmaker.pid` permite ao `stop` encerrar tudo com
     `taskkill /PID /F /T` **silencioso**, e ao `run` matar instâncias antigas
     (PIDs do lock + donos das portas via netstat) antes de subir a nova. Um
     interceptor global grava código + stack em `storage/logs/crash.log`; o
     `launcher-debug.log` é APPEND com rotação; o terminal espelha o `app.log`
     do filho com o prefixo `[daemon]`.
2. **Absorção de Sinais:** `SIGHUP` (perda de foco/minimizar do MobaXterm — sinal
   ESPÚRIO) DEVE ser absorvido (apenas logar). `SIGINT` (Ctrl+C) e `SIGTERM`
   DEVEM encerrar limpo via `encerrarSessao` (taskkill na árvore do filho + lock
   limpo + `process.exit(0)`). O encerramento real também está disponível via
   comando `prodmaker stop` ou taskkill manual nos PIDs do lock.
3. **Guarda da Consola:** a função `guardConsoleStream` NUNCA deve ser removida
   (absorve EPIPE e espelha os logs em `storage/logs/launcher_console.log`).
4. **Isolamento de Workers:** processos filhos DEVEM ser iniciados com
   `CREATE_NEW_PROCESS_GROUP` (0x00000200) — não herdam os sinais do terminal.
4b. **Terminal acompanha o Python (nada morre em silêncio):** o `run`
   espelha as linhas novas de `storage/logs/app.log` no terminal (prefixo
   `[daemon]`, por offset — NUNCA `stdio: 'pipe'`: no modelo MORTE CASADA o
   pipe precisa poder QUEBRAR na morte do launcher para o filho morrer junto,
   e um pipe herdado daria BrokenPipe em vez de morte limpa via taskkill); na
   morte do filho o launcher imprime `[ERRO FATAL] O servidor Python morreu.`
   + últimas linhas do log e encerra JUNTO. Não existe watchdog de restart
   (morte casada — hotfix 0.1.62).
5. **Trava de regressão:** `tests/test_launcher_keepalive.py` falha se
   qualquer uma das proteções acima for removida — INCLUDINDO as
   proibições: o teste FALHA se encontrar `detached: true` ou `.unref()`
   no código, se o `readline.createInterface` não estiver presente, se o
   `SIGINT` não estiver mapeado para o encerramento (`encerrarSessao` +
   `process.exit`), se a morte casada (`process.on('exit')` derrubando o filho)
   ou o alarme `[ERRO FATAL]` desaparecerem, ou se o watchdog de restart voltar.
   Também trava: binário base + `PYTHONPATH`, `windowsHide`, grupo próprio,
   stdio em arquivo, guarda anti-EPIPE, SIGHUP absorvido, lock `prodmaker.pid`
   + taskkill silencioso e kill de instâncias antigas no `run`; rodar antes
   de publicar (CI).

## 🚨 REGRA INVIOLÁVEL: RUNTIME PERMANENTE (fim do EBUSY)
O servidor **nunca** deve rodar do cache do `npx` (`.npm/_npx/...`). Com o Node e
o Python executando de lá, os arquivos do cache ficam travados e qualquer
atualização falha com `EBUSY`.
1. O diretório fixo de execução é `PRODMAKER_HOME/.runtime` — criado antes de
   qualquer execução.
2. O comando `install` **apenas copia** (`app/`, `frontend/dist/`, `seed/`,
   `legal/`, `requirements.txt`, `package.json`) para o `.runtime` — matando
   antes os processos antigos para evitar EBUSY — e **não** roda o servidor.
3. O comando `run` **sempre** lê/executa do `.runtime` (spawn do Python com
   `cwd` no runtime; frontend servido de `.runtime/frontend/dist`).
4. O `storage/` (banco, logs, chaves) continua na **RAIZ** do `PRODMAKER_HOME` —
   dados do usuário nunca vivem dentro do `.runtime` (sobrevivem a updates).
5. **Trava de regressão:** `tests/test_runtime_architecture.py` falha se a
   separação install=cópia / run=execução-do-runtime for quebrada; roda no CI.

## Versionamento NPM
Convenção visual MAJOR.MINOR.PATCH com dois dígitos no PATCH. Patch 99 → MINOR+1
e PATCH 00; MINOR 9 → MAJOR+1. Exemplos: 0.3.99 → 0.4.00; 0.9.99 → 1.0.00 (nunca
0.10.00). Nunca patch acima de 99 nem minor acima de 9.

O NPM normaliza zeros à esquerda: 0.4.00 é publicada no registry como 0.4.0.
Antes de publicar, confirmar a versão em package.json, no workflow e no registry.
Comandos Windows/MobaXterm usam a versão canônica do registry; interface e
comunicação usam a etiqueta visual de dois dígitos.

## Push obrigatório
Sempre que uma sessão criar commits, enviar de imediato para origin (main). Nunca
deixar trabalho apenas commitado no disco. Não perguntar: fazer sempre.

## Regras de release (permanentes)
1. Publicação imediata — toda atualização do repositório gera push + nova versão.
2. Publicar sempre via GitHub Actions (workflow Publish npm package), nunca npm
   publish local. Sequência: bump duplo (package.json + versão na UI) →
   commit/push → dispatch com dist-tag next → push da tag vX.Y.ZZ, que verifica o
   tarball e promove a latest.
3. Transparência — relatar explicitamente a versão e as áreas/arquivos alterados.
4. UX sem travas de pré-registo interno — credenciais validadas apenas no momento
   da ação que as exige; nunca bloquear navegação/criação.
5. Comandos de instalação — após cada versão: CMD/MobaXterm
   npx.cmd --yes --prefer-online @danhachuel/prodmaker@<VERSAO> install e
   npx.cmd --yes --prefer-online @danhachuel/prodmaker@<VERSAO>; normal:
   npx --yes @danhachuel/prodmaker@<VERSAO> install e
   npx --yes @danhachuel/prodmaker@<VERSAO>.
6. CHANGELOG obrigatório — toda alteração com push entra no CHANGELOG.md antes de
   publicar; nenhuma versão sai sem registro; documentar retroativamente trabalho
   de outra sessão sem entrada.
7. Sessões simultâneas — antes de commit/push, verificar o main remoto
   (git fetch origin + comparar) e rebase se avançou. Em colisão, a versão já
   publicada vence e a sessão renumera para o patch seguinte (confirmar registry).
8. A UI nunca inventa dados quando serviço/credencial não está disponível —
   mostrar estado vazio/aviso com o campo em falta.
9. O storage do usuário (PRODMAKER_HOME/storage) é preservado em toda
   atualização; nunca apagar dados sem confirmação explícita.
