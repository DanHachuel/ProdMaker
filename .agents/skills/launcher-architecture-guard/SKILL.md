# Skill: Launcher Architecture Guard (Windows/MobaXterm)

**Propósito:** garantir o comportamento de terminal-servidor que o dono do
produto definiu: **o terminal FICA TRAVADO e o Ctrl+C (ou fechar a janela)
encerra Node E Python juntos, de forma limpa**. Esta skill existe porque cada
desvio desse modelo já derrubou o ProdMaker em produção — as regras abaixo são
**arquiteturais**, não cosméticas.

**Leia antes de:** qualquer alteração em `scripts/cli.mjs`, `app/main.py`
(spawn/sinais/telemetria), no workflow de publish ou em qualquer coisa que
suba processo filho.

---

## 🚫 PROIBIÇÃO EXPRESSA — MODELO DAEMON (hotfix 0.1.62)

> **É TERMINANTEMENTE PROIBIDO o uso de `detached: true` ou `child.unref()` no
> spawn do Python.**

O modelo daemon (Python sobrevivendo ao terminal) foi testado em produção e
**causou regressão gravíssima**: o terminal voltava sozinho ao `PS C:\...>` e o
Ctrl+C não encerrava o app. O ProdMaker é um SaaS de terminal, não um serviço
de sistema. **O daemon não deve ser usado.** Qualquer `run`/patch que reintroduza
essas flags quebra o contrato com o usuário e o teste de CI falha.

## ✅ OBRIGATÓRIO — Morte casada

1. **O Python é FILHO DIRETO do Node** (`nodeSpawn` com `cwd` no `.runtime`,
   `windowsHide: true`, `stdio: ['ignore', logFd, logFd]` em
   `storage/logs/app.log`, `creationFlags: CREATE_NEW_PROCESS_GROUP` — **sem
   `detached` e sem `unref`**). Se o Node morre, o Python morre junto
   (`process.on('exit')` → taskkill na árvore). Se o Python morre, o launcher
   imprime `[ERRO FATAL] O servidor Python morreu.` + últimas linhas do log e
   encerra junto — **nada morre em silêncio**.
2. **O terminal DEVE ser travado com `readline`**
   (`readline.createInterface({ input: process.stdin, output: process.stdout })`)
   **E** pela ÂNCORA global (`setInterval` sem `.unref()` + `stdin.resume()`).
   Os dois holds juntos são o que segura o PTY do MobaXterm.
3. **O Ctrl+C DEVE encerrar limpo**: `process.on('SIGINT')` (e `rl.on('SIGINT')`,
   porque o readline pode interceptar antes) executam `encerrarSessao` →
   `taskkill /PID /F /T` no filho + lock limpo + `process.exit(0)`.
   **O handler de SIGINT TEM de estar mapeado para o encerramento.**
4. **Fechar a janela** (close do readline com `stdin.isTTY`) encerra os dois
   juntos. Em stdin NÃO-tty (pipe/redirecionamento/CI) o EOF precoce **não**
   derruba nada — senão um pipe qualquer fecharia o app sozinho.

## Outras proteções (permanentes)

- **Binário BASE do venv + `PYTHONPATH`** (Windows): nunca `venv/Scripts/python.exe`
  direto — o redirector abre console novo (janela preta).
- **Janela preta é BUG CRÍTICO**: todo `spawnSync` (`taskkill`, `netstat`,
  `powershell`) usa `windowsHide: true` + `stdio: 'ignore'`.
- **Sem `cross-spawn`** no caminho crítico: ele embrulha em `cmd.exe /d /s /c` e
  rasga as flags.
- **Lock global** `storage/prodmaker.pid`; `run` mata instâncias antigas antes de
  subir; `stop` mata a árvore em silêncio.
- **Runtime Permanente**: `install` copia para `.runtime` e não roda o servidor;
  `run` executa sempre de `.runtime`; `storage/` fica na raiz do home.
- **Diagnóstico**: `crash.log` (código + stack de cada saída),
  `launcher-debug.log` (APPEND com rotação), `app.log` (logs do filho) e o
  espelho `[daemon]` no terminal.
- **Watchdog de restart NÃO EXISTE** no modelo morte casada: comportamento
  previsível (subiu → servindo; morreu → os dois juntos).

## Verificação obrigatória

```bash
node --check scripts/cli.mjs               # sintaxe
python tests/test_launcher_keepalive.py    # travas da arquitetura (inclusive as proibições)
python tests/test_runtime_architecture.py  # separação install=cópia / run=runtime
```

O workflow `Publish npm package` roda os testes antes do publish: se falharem,
**o npm não publica**. Falha local = falha no CI.