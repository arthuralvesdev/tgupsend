# 📡 Telegram Media Uploader (`tgupsend`)

Monitoramento automatizado de diretórios locais com upload de fotos e vídeos em alta performance para grupos e canais do Telegram, utilizando o protocolo MTProto via **Telethon**, compressão acelerada por hardware (**FFmpeg / GPU**) e persistência transacional em **SQLite**.

---

<p align="center">
  🌐 <b>Idiomas / Languages:</b>
  <a href="README.md">English</a> |
  <b>Português</b> |
  <a href="README.es.md">Español</a>
</p>

---

## 📑 Sumário

- [Visão Geral](#-visão-geral)
- [Funcionalidades Principais](#-funcionalidades-principais)
- [Pré-requisitos](#-pré-requisitos)
- [Instalação](#-instalação)
- [Obtenção de Credenciais do Telegram](#-obtenção-de-credenciais-do-telegram)
- [Configuração (`config.json`)](#-configuração-configjson)
  - [Exemplo de Arquivo](#exemplo-de-configjson)
  - [Tabela de Parâmetros](#tabela-de-parâmetros)
- [Como Executar](#-como-executar)
  - [Interface Gráfica Desktop (GUI)](#1-interface-gráfica-desktop-gui)
  - [Linha de Comando (CLI)](#2-linha-de-comando-cli)
  - [Instalador e Executável Windows (`.exe`)](#3-gerando-executável-e-instalador-para-windows-exe--setup-wizard)
  - [Atualização, migração e reversão no Windows](#atualização-migração-e-reversão-no-windows)
  - [Execução como Serviço no Linux (systemd)](#4-execução-como-serviço-no-linux-systemd)
- [Estrutura de Pastas e Comportamento](#-estrutura-de-pastas-e-comportamento)
  - [Exemplo de Árvore de Diretórios](#exemplo-de-árvore-de-diretórios)
  - [Estados por pasta e mensagens no Telegram](#estados-por-pasta-e-mensagens-no-telegram)
  - [Regra de Pastas Ignoradas](#regra-de-pastas-ignoradas)
- [Mecanismo de Compressão de Vídeo & GPU](#-mecanismo-de-compressão-de-vídeo--gpu)
- [Verificação de Integridade de Arquivos](#-verificação-de-integridade-de-arquivos)
- [Banco de Dados e Histórico (`sent_files.db`)](#-banco-de-dados-e-histórico-sent_filesdb)
- [Logs e Monitoramento](#-logs-e-monitoramento)
- [Resolução de Problemas (FAQ)](#-resolução-de-problemas-faq)
- [Arquitetura do Projeto](#-arquitetura-do-projeto)

---

## 🔎 Visão Geral

O **Telegram Media Uploader** (`tgupsend`) foi projetado para automação contínua de bibliotecas de mídia locais. Em vez de depender da API HTTP de bots tradicional (limitada a uploads lentos e arquivos de até 50 MB), o projeto utiliza uma sessão **MTProto nativa** via biblioteca **Telethon**. Isso permite:

- Upload de arquivos de até 2.000 MiB, sujeito ao teto configurado.
- Envio sequencial com o cliente oficial Telethon e criptografia acelerada via `cryptg`.
- Compressão de vídeos acima do teto com fallback de GPU para CPU. A divisão em partes reproduzíveis é opcional.
- Monitoramento de múltiplos diretórios em tempo real e varredura recursiva completa de subdiretórios.
- Rastreamento robusto em SQLite que sobrevive a reinicializações e falhas de conexão.
- Aplicativo desktop com interface gráfica moderna em PySide6 (Qt) com bandeja do sistema, autoinicialização e instalador Windows completo.

---

## ⚡ Funcionalidades Principais

- 🚀 **Protocolo MTProto Nativo (Telethon):** Os blocos de cada arquivo são enviados em série; `cryptg` acelera a criptografia, não cria conexões paralelas.
- 🖥️ **Interface Gráfica Desktop Moderna (PySide6):** Telemetria em tempo real, velocidade de upload (MB/s), barra de progresso, console de logs coloridos e histórico pesquisável.
- 🛎️ **Bandeja do Sistema & Notificações:** Minimiza para o system tray, continua operando em segundo plano e exibe notificações nativas de conclusão/falha.
- 📂 **Suporte a Múltiplos Diretórios (`watch_folders`):** Monitore pastas independentes simultaneamente no mesmo processo.
- 👁️ **Monitoramento em Tempo Real:** Detecção imediata de arquivos criados, movidos ou modificados utilizando `watchdog`.
- 🔍 **Varredura Recursiva em Segundo Plano:** Escaneia recursivamente todos os diretórios e subdiretórios ao iniciar, enfileirando arquivos pendentes sem travar o app.
- 🎬 **Compressão Inteligente de Vídeo:**
  - Entradas acima do teto passam por tentativas limitadas de compressão, calculadas a partir da duração, das faixas de áudio e da margem do contêiner.
  - Suporte a NVIDIA NVENC, AMD AMF e Intel QuickSync, com fallback para `libx264`.
  - Um arquivo de saída só é enviado se o tamanho real em bytes e a validação de vídeo e áudio forem aprovados.
  - Metadados de vídeo para reprodução, quando disponíveis.
- 🛡️ **Verificação de Estabilidade de Arquivos:**
  - Checagem de tamanho, tempo de modificação e estabilidade da origem antes do envio.
  - Verificação de contêiner e mídia com `ffprobe` e FFmpeg para vídeos.
- 🗃️ **Persistência Transacional em SQLite:**
  - O SQLite em modo WAL registra a fila, o histórico, as tentativas e os recibos confirmados.
  - Uma entrega sem confirmação fica ambígua, sem reenvio automático.
- 📁 **Organização por Pasta:** O painel distingue trabalhos pendentes, em processamento, concluídos, com falhas ou com entrega não confirmada.
- 🚫 **Regras de Exclusão Configuráveis (`ignored_folders`):**
  - Ignora pastas indesejadas (como `Screens`, `temp`, `.git`, etc.) de forma configurável.
- 📦 **Instalador Completo & Binários Standalone:**
  - Assistente de instalação Inno Setup para Windows com atalhos e desinstalador.
  - Executável independente sem dependência de Python pré-instalado.

---

## 📋 Pré-requisitos

1. **Python 3.12** para compilar ou executar a partir do código-fonte. O executável standalone não exige uma instalação do Python.
2. **FFmpeg** e **ffprobe** acessíveis no `PATH` para processamento e validação de vídeo. Não acompanham o instalador ou o portátil.
3. O pacote **`cryptg`** habilita a aceleração criptográfica; a instalação a partir do fonte pode exigir um compilador se não houver wheel para a plataforma.

### Instalando o FFmpeg

- **Ubuntu / Debian:**
  ```bash
  sudo apt update && sudo apt install -y ffmpeg python3-pip
  ```

- **Arch Linux / Manjaro / CachyOS:**
  ```bash
  sudo pacman -S ffmpeg python
  ```

- **macOS (Homebrew):**
  ```bash
  brew install ffmpeg
  ```

- **Windows:**
  - Via `winget`:
    ```powershell
    winget install Gyan.FFmpeg
    ```
  - Ou baixe os binários em [ffmpeg.org](https://ffmpeg.org/download.html) e adicione a pasta `bin` ao `PATH`.

---

## 🔧 Instalação

1. **Clone o repositório:**
   ```bash
   git clone https://github.com/arthuralvesdev/tgupsend.git
   cd tgupsend
   ```

2. **Crie e ative um ambiente virtual:**
   ```bash
   python -m venv .venv

   # No Linux/macOS:
   source .venv/bin/activate

   # No Windows (PowerShell):
   .\.venv\Scripts\Activate.ps1
   # No Windows (CMD):
   .\.venv\Scripts\activate.bat
   ```

3. **Instale as dependências:**
   ```bash
   pip install -r requirements.txt
   ```

---

## 🔑 Obtenção de Credenciais do Telegram

O `tgupsend` conecta sua conta de bot via MTProto. Você precisará de 3 informações:

### 1. Bot Token
1. No Telegram, converse com [@BotFather](https://t.me/BotFather).
2. Envie o comando `/newbot` e siga as instruções para escolher nome e username.
3. Guarde o token gerado (ex: `123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ`).

### 2. Telegram API ID e API Hash
1. Acesse [https://my.telegram.org](https://my.telegram.org) e faça login com seu número de telefone.
2. Acesse a seção **API development tools**.
3. Crie uma nova aplicação (o título e o short name podem ser arbitrários, ex: `tgupsend`).
4. Anote o número **`api_id`** e a string hexadecimal **`api_hash`**.

### 3. ID do Chat ou Canal de Destino
- Adicione o seu bot como **Administrador** no canal ou grupo de destino.
- Para obter o Chat ID:
  - Adicione o bot [@userinfobot](https://t.me/userinfobot) ou [@RawDataBot](https://t.me/RawDataBot) ao grupo, ou:
  - Acesse no navegador: `https://api.telegram.org/bot<SEU_BOT_TOKEN>/getUpdates` e procure por `"chat":{"id": -100xxxxxxxxxx}`.

---

## ⚙️ Configuração (`config.json`)

Você pode configurar a aplicação pelo diálogo gráfico de **Settings** da GUI ou criando um arquivo `config.json`:

```bash
cp config.example.json config.json
```

No portátil, o arquivo padrão fica ao lado do executável; no código-fonte, fica no diretório de trabalho. Os atalhos do instalador selecionam `%LOCALAPPDATA%\tgupsend\config.json`. Um arquivo de configuração explícito pode ser fornecido como argumento posicional. Caminhos relativos para pastas monitoradas, banco, sessão e log são resolvidos em relação a esse arquivo.

### Exemplo de `config.json`

```json
{
    "bot_token": "123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ",
    "chat_id": "-1001234567890",
    "telegram_api_id": 12345678,
    "telegram_api_hash": "0123456789abcdef0123456789abcdef",
    "telegram_session_name": "telegram_uploader",
    "watch_folders": [
        "C:\\Midias\\Pasta1",
        "C:\\Midias\\Pasta2"
    ],
    "max_file_size_mb": 2000,
    "target_size_mb": 1900,
    "split_oversize": false,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "folder_idle_seconds": 0,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "upload_order": "priority",
    "excluded_paths": [],
    "enable_notifications": true,
    "ignored_folders": ["Screens", "temp", ".git"],
    "autostart_on_boot": false,
    "start_minimized": false
}
```

### Tabela de Parâmetros

| Campo | Tipo | Padrão | Descrição |
|---|---|---|---|
| `bot_token` | `string` | *(obrigatório)* | Token de autenticação gerado pelo `@BotFather`. |
| `chat_id` | `string` / `int` | *(obrigatório)* | ID do chat, grupo ou canal de destino (ex: `"-1001234567890"`). |
| `telegram_api_id` | `int` | *(obrigatório)* | API ID numérico obtido em `my.telegram.org`. |
| `telegram_api_hash` | `string` | *(obrigatório)* | API Hash alfanumérico obtido em `my.telegram.org`. |
| `telegram_session_name` | `string` | `"telegram_uploader"` | Nome base do arquivo de sessão do Telethon (`.session`). |
| `watch_folder` / `watch_folders` | `string` / `array` | *(obrigatório)* | Caminho único ou lista de caminhos de pastas a serem monitoradas. |
| `max_file_size_mb` | `float` | `2000` | Teto em MiB, limitado a 2.000 MiB. Vídeos maiores que o teto passam por compressão. |
| `target_size_mb` | `float` | `1900` | Alvo em MiB para calcular a taxa de bits; deve ser menor que o teto efetivo. |
| `split_oversize` | `bool` | `false` | Permite dividir vídeos que não couberam em um único arquivo em MP4s reproduzíveis separadamente. Cada parte é uma mensagem. |
| `encoder` | `string` | `"auto"` | Mecanismo de codificação de vídeo: `"auto"`, `"nvenc"`, `"amf"`, `"qsv"` ou `"cpu"`. |
| `db_file` | `string` | `"sent_files.db"` | Caminho do SQLite com fila, recibos e histórico. |
| `log_file` | `string` | `"uploader.log"` | Caminho do log JSON Lines rotativo. |
| `folder_idle_seconds` | `float` | `0` | Tempo mínimo de inatividade (em segundos) de uma pasta antes de iniciar o upload. |
| `file_stable_seconds` | `float` | `10` | Tempo mínimo em que o arquivo deve permanecer sem modificação de data/tamanho. |
| `file_stable_checks` | `int` | `3` | Número de medições consecutivas para confirmar que o tamanho do arquivo não está variando. |
| `delay_between_uploads` | `float` | `1` | Intervalo em segundos entre envios sucessivos para evitar limites de flood. |
| `upload_order` | `string` | `"priority"` | `"priority"` prioriza a pasta sem bloquear outros envios, `"folder"` mantém a ordem estrita e `"productive"` seleciona itens elegíveis entre todas as pastas. O valor antigo `"random"` passa a usar `"productive"`. |
| `excluded_paths` | `array` | `[]` | Arquivos ou pastas excluídos na prévia. Excluir uma pasta inclui suas subpastas; isso não remove conteúdo do disco. |
| `enable_notifications` | `bool` | `true` | Habilita notificações nativas do sistema operacional via bandeja. |
| `ignored_folders` | `array` | `["Screens"]` | Lista de nomes de pastas ignoradas automaticamente. |
| `autostart_on_boot` | `bool` | `false` | Inicia o aplicativo automaticamente com o login do sistema operacional. |
| `start_minimized` | `bool` | `false` | Inicia o aplicativo diretamente minimizado na bandeja do sistema. |
| `theme` | `string` | `"dark"` | Aparência do perfil: `"light"`, `"dark"` ou `"dark_oled"`. |

Perfis antigos podem manter `upload_workers`, mas o valor é ignorado e pode ser removido.

Altere o modo de envio no painel ou nas configurações. A mudança vale para a próxima seleção e não interrompe o envio atual:

- **Priorizar pasta** (padrão): envia itens prontos da pasta prioritária, recorre a outras durante a espera e volta quando houver trabalho elegível.
- **Sequencial estrito**: termina uma pasta antes de avançar; não pula o primeiro item por causa de conversão, pausa, falha ou espera. Prioridades manuais não alteram essa ordem.
- **Máxima produtividade**: escolhe determinísticamente entre os itens prontos de todas as pastas, respeitando prioridades manuais. Nos dois modos flexíveis, a cada oito seleções normais a vez é do item elegível há mais tempo, mesmo que ele não esteja na pasta prioritária.

Na **Fila**, ajuste prioridades ou marque **Enviar a seguir**. Um vídeo que ainda não pode ser enviado passa na frente na fila de conversão, quando elegível. A marca não contorna pausas, tentativas agendadas ou limites do Telegram. Na aba **Pastas**, pause, retome ou fixe uma pasta. Pausar impede novas tarefas, não cancela o envio em curso. As pausas e prioridades sobrevivem à reinicialização.

A **Prévia da biblioteca**, ao lado de **Iniciar**, mostra os totais por pasta sem conectar ao Telegram e permite aplicar exclusões antes de monitorar. Ela identifica duplicatas já conhecidas e arquivos vazios ou inacessíveis; a validação completa ocorre no processamento. O painel estima os tempos de conversão e envio a partir de amostras reais, considerando a sobreposição das etapas. Sem dados suficientes ou diante de impedimentos sem prazo conhecido, a estimativa fica indisponível.

Em **Settings → Appearance → Theme**, escolha **Light**, **Dark** ou **Dark OLED**. A mudança é aplicada e salva na hora, sem reiniciar o aplicativo ou interromper os envios. As notificações da bandeja seguem a aparência definida pelo sistema operacional.

Use a **Central de Erros** para filtrar falhas por categoria, consultar tentativas e copiar o diagnóstico com os logs correlacionados. Selecione um ou vários arquivos para tentar novamente, reencodar, reprocessar ou ignorar; a ação só se aplica aos itens compatíveis. **Ignorar** não apaga o original. Uma entrega incerta só permite **Verificar entrega**; partes já confirmadas não são reenviadas. Se a falha for resolvida, o item sai das pendências, mas permanece disponível em **Incluir histórico**.

---

## ▶️ Como Executar

### 1. Interface Gráfica Desktop (GUI)

Para iniciar a interface gráfica nativa:

```bash
python gui_uploader.py
# ou
python -m tgupsend
```

**Recursos da GUI:**
- 📊 **Dashboard em Tempo Real:** Telemetria de upload (progresso, MB/s, ETA) e transcodificação FFmpeg.
- ⚙️ **Diálogo de Configuração:** Gerenciamento visual de credenciais, seletor de pastas e botão para testar a conexão com o Telegram.
- 🛎️ **Bandeja do Sistema (System Tray):** Minimiza para a bandeja e continua operando em background; menu de contexto com opções para pausar, retomar ou restaurar.
- 📜 **Histórico & Logs:** Consulta em tempo real aos registros de envio no banco SQLite e console de logs coloridos.

---

### 2. Linha de Comando (CLI)

Para iniciar o monitoramento em modo terminal / servidor:

```bash
python telegram_uploader.py
# ou
python -m tgupsend --cli
```

O modo CLI usa a mesma fila persistente da GUI. A varredura inicial e periódica complementa os eventos do observador. Use `Ctrl+C` para encerrar e aguarde a finalização antes de iniciar outro monitor para o mesmo perfil.

---

### 3. Gerando Executável e Instalador para Windows (`.exe` & Setup Wizard)

**Para usuários:** escolha o portátil `tgupsend.exe` ou o instalador `tgupsend-setup-v3.4.0.exe`. O instalador é por usuário. Não execute os dois sobre o mesmo banco ou sessão.

**Para compilar no Windows:** use `build_windows.bat` no CMD ou `.\build_windows.ps1` no PowerShell. O script cria uma área temporária nova, usa PyInstaller 6.22.3 e publica em `dist\tgupsend.exe` somente depois de concluir a compilação. Com Inno Setup 6 instalado, também publica o instalador da versão compilada. Use `-RequireInstaller` no PowerShell para falhar se o compilador não estiver disponível. Um build com falha não confirma os arquivos de um build anterior que ainda estejam em `dist`. O script não encerra instâncias do aplicativo nem instala ou copia o resultado para a pasta em uso.

**Para compilar no Linux:** `./build_linux.sh` gera `dist/tgupsend`.

- **Via GitHub Actions (Compilação Multi-plataforma na Nuvem):**
  O workflow `.github/workflows/build-binaries.yml` compila e verifica a opção `--version` dos executáveis sem carregar um perfil. As tags `v*` publicam os binários Windows e Linux e o instalador Windows.

#### Atualização, migração e reversão no Windows

1. **Prepare a versão nova fora da instalação em uso.** Confira `ProductVersion` em Propriedades → Detalhes, ou pelo PowerShell abaixo. Compare o SHA-256 com o valor de uma fonte confiável, se publicado. Com um executável de teste separado, `--version` retorna sem carregar perfil nem autenticar; o binário Windows é gráfico e não exibe a versão no console. Para verificar a interface, abra a cópia em uma pasta vazia, sem reutilizar credenciais ou sessão de produção, e feche-a pelo menu da bandeja ao terminar.

   ```powershell
   $staged = 'C:\Temp\tgupsend-stage\tgupsend.exe'
   (Get-Item -LiteralPath $staged).VersionInfo.ProductVersion
   Get-FileHash -LiteralPath $staged -Algorithm SHA256
   (Start-Process -FilePath $staged -ArgumentList '--version' -Wait -PassThru).ExitCode
   ```

2. **Pare o monitor antes de copiar arquivos ou instalar.** Desative temporariamente a inicialização automática e use a opção de sair da bandeja; fechar a janela pode apenas ocultá-la. Pare também qualquer CLI ou serviço que use o perfil. Aguarde e confira a lista abaixo. Nenhum processo pai ou filho da instalação que será alterada deve permanecer; se não puder identificar o caminho de um processo, não prossiga até esclarecê-lo.

   ```powershell
   Get-CimInstance Win32_Process -Filter "Name = 'tgupsend.exe'" |
       Select-Object ProcessId, ParentProcessId, ExecutablePath
   ```

3. **Faça backup com o perfil parado.** Guarde o executável ou instalador anterior, o `config.json`, o banco configurado e a sessão do Telethon (`.session`). Inclua os arquivos SQLite auxiliares existentes da mesma cópia (`-wal`, `-shm`, `-journal`), os logs e `.tgupsend-parts` ao lado do banco, se existir. Verifique os caminhos efetivamente usados pela versão anterior, inclusive caminhos absolutos ou dependentes do antigo diretório de trabalho. Guarde o backup em local privado: a configuração e a sessão permitem acesso à conta do bot.
4. **Escolha um único destino de migração.** Para portátil no mesmo local, substitua manualmente apenas o executável depois do backup. Para migrar ao instalador, copie deliberadamente a configuração para `%LOCALAPPDATA%\tgupsend\config.json` e ajuste os caminhos relativos ou absolutos para apontarem para o banco, a sessão e as pastas monitoradas que pretende usar. O instalador não migra o perfil anterior. Se houver partes pendentes, preserve o banco e os arquivos em seus caminhos registrados: o manifesto usa caminhos absolutos. Não mova as mídias originais durante a migração; alterar caminhos pode afetar o histórico legado. Não reative atalhos, serviços ou autostart da instalação anterior em paralelo.
5. **Confirme antes de retomar.** Depois da troca deliberada, confira a configuração, o histórico, os estados da fila e o log da versão nova. Um item ambíguo exige conferir o destino, não reenviar às cegas.
6. **Para reverter**, pare e verifique os processos novamente. Guarde também uma cópia separada do perfil após a atualização. Restaure o executável anterior e o backup correspondente da configuração, banco e sessão, com os caminhos originais, sem misturar arquivos SQLite auxiliares de cópias diferentes. Antes de retomar o monitor, confira no Telegram o que foi enviado após o backup: a versão antiga não entende os recibos novos e restaurar o banco anterior pode causar duplicatas. Mantenha o monitor parado até decidir como tratar esses itens.

---

### 4. Execução como Serviço no Linux (systemd)

Para manter o serviço em execução permanente em servidores ou estações Linux:

1. Crie o arquivo de serviço `/etc/systemd/system/telegram-uploader.service`:

```ini
[Unit]
Description=Telegram Media Uploader (tgupsend)
After=network.target

[Service]
Type=simple
User=arthur
WorkingDirectory=/home/arthur/tgupsend
ExecStart=/home/arthur/tgupsend/.venv/bin/python /home/arthur/tgupsend/telegram_uploader.py
Restart=on-failure
RestartSec=10
StandardOutput=journal
StandardError=journal
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

> ⚠️ Substitua `User`, `WorkingDirectory` e o caminho do interpretador Python para os valores reais da sua máquina.

2. Ative e inicie o serviço:
```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-uploader
sudo systemctl start telegram-uploader
```

---

## 📁 Estrutura de Pastas e Comportamento

O uploader varre recursivamente todas as pastas configuradas em `watch_folders`. Os arquivos na raiz da pasta e em qualquer subpasta são agrupados e enviados de forma organizada.

### Exemplo de Árvore de Diretórios

```
monitorar/
├── Viagem_2026/
│   ├── praia.jpg
│   ├── drone_4k.mp4
│   └── Screens/                <-- IGNORADO AUTOMATICAMENTE
│       ├── screenshot_01.png
│       └── screenshot_02.png
├── Documentos/
│   ├── comprovante.png
│   └── aula.mkv
└── foto_avulsa.jpg
```

### Estados por pasta e mensagens no Telegram

O andamento por pasta aparece na GUI. Itens com falha ou entrega ambígua não equivalem a uma pasta concluída. O Telegram recebe uma mensagem por mídia enviada ou por parte de vídeo; a legenda inclui um identificador usado para conferir entregas ambíguas. Uma mídia já confirmada para o mesmo destino pode ser deduplicada sem nova mensagem.

### Regra de Pastas Ignoradas

Por padrão, a aplicação inclui exclusão automática de pastas listadas em `ignored_folders` (por exemplo, `Screens`, `temp`, etc.). Qualquer diretório cujo nome coincida (sem distinção de maiúsculas e minúsculas), bem como quaisquer arquivos contidos dentro dele ou de suas subpastas, são **completamente ignorados** durante a varredura e no monitoramento em tempo real.

---

## 🎬 Mecanismo de Compressão de Vídeo & GPU

Os nomes `max_file_size_mb` e `target_size_mb` foram mantidos por compatibilidade, mas os valores são MiB (`1 MiB = 1.048.576 bytes`). O teto efetivo é o menor entre o configurado e 2.000 MiB (2.097.152.000 bytes). O alvo padrão de 1.900 MiB serve para planejar a taxa de bits; ele não descreve o tamanho exato da saída.

Para um vídeo acima do teto, o compressor inspeciona duração e faixas, reserva espaço para áudio e contêiner e codifica a partir do original. O modo `auto` considera NVENC, AMF e QuickSync; a falha de GPU pode levar a uma nova tentativa com `libx264` na CPU. A decisão de enviar depende do tamanho **medido** e da validade do vídeo e do áudio, não da taxa nominal do codificador. As tentativas são limitadas; o original nunca é truncado para caber.

Com `split_oversize: true`, se um único vídeo não couber, o compressor pode gerar MP4s reproduzíveis separadamente. As partes aceitas são registradas e enviadas uma por vez, cada uma com seu próprio recibo. Após reiniciar, as partes confirmadas não são reenviadas. O envio das partes não é atômico: o chat pode conter algumas delas enquanto o restante aguarda ou falha. Não apague `.tgupsend-parts` ao lado do banco enquanto houver trabalhos pendentes.

---

## 🛡️ Verificação de Integridade de Arquivos

O monitor confere tamanho, tempo de modificação e estabilidade da origem (`file_stable_checks`, `file_stable_seconds`). A varredura periódica recupera eventos perdidos e redescobre arquivos que mudaram. Para vídeos, `ffprobe` confere o contêiner e o FFmpeg detecta erros na decodificação, inclusive nas saídas transcodificadas. A falha de validação fica visível na fila em vez de contar como envio concluído.

---

## 🗄️ Banco de Dados e Histórico (`sent_files.db`)

O SQLite preserva o histórico de caminhos já existente em `sent_files` e acrescenta trabalhos e recibos persistentes. Os trabalhos são associados à revisão do arquivo e ao destino. O histórico antigo não contém prova de entrega no Telegram, nem substitui os recibos da fila nova.

Transferir 100% dos bytes não significa que a mensagem foi criada. A fila registra um ponto de controle antes da chamada final e só conclui o envio após guardar um ID positivo de mensagem. Se o aplicativo ou a conexão falhar nesse intervalo, o estado pode ficar `ambiguous`. Use **Check Delivery** para procurar evidência positiva sem reenviar. Bots podem não ter acesso ao histórico, e uma busca sem resultado não prova que nada foi enviado. Confira o chat diretamente e preserve os dados do trabalho.

O aplicativo não garante entrega exatamente uma vez. Não apague a fila nem edite o banco para forçar uma nova tentativa de um item ambíguo. Para copiar ou restaurar a instalação, siga o [procedimento de backup e reversão no Windows](#atualização-migração-e-reversão-no-windows).

---

## 📝 Logs e Monitoramento

- **GUI e console (quando disponível):** Mensagens operacionais legíveis, com estado da fila e motivo da falha.
- **`uploader.log`:** Log JSON Lines rotativo, com horário UTC e campos como ID da operação, estado, tentativa e bytes quando disponíveis.
- Ao relatar uma falha, inclua versão do `tgupsend`, versões de FFmpeg e ffprobe, ID da operação, estado, horário e mensagem de erro. Os logs ocultam credenciais configuradas, mas ainda podem expor nomes e caminhos locais. Revise-os antes de compartilhar; não envie `config.json`, sessão do Telethon, banco ou mídias de trabalho.

---

## ❓ Resolução de Problemas (FAQ)

### 1. Aceleração `cryptg` indisponível

Ao rodar do código-fonte, verifique se `cryptg` foi instalado no mesmo ambiente Python. Sem ele, Telethon pode usar criptografia em Python; isso não muda a ordem dos blocos de upload.

### 2. Telegram sinaliza `FloodWait`

O Telegram pediu uma pausa temporária. A fila conserva o adiamento para o destino e retoma quando o prazo permitir; não abra outra instância para contornar a espera.

### 3. Configuração inválida ou incompleta

Confira os campos obrigatórios em Configurações e confirme qual `config.json` está selecionado. Evite expor os valores reais de credenciais ao copiar a mensagem de erro.

### 4. Falha de conexão MTProto

Confira as credenciais, se o bot tem acesso ao destino e se a rede permite chegar aos servidores do Telegram. Uma falha de conexão após o ponto de controle não autoriza reenvio automático.

### 5. Arquivos grandes falham ao comprimir
- Em um terminal novo, confira `ffmpeg -version` e `ffprobe -version`. O aplicativo também procura executáveis externos no diretório de links do WinGet no Windows.
- Consulte o motivo na fila e o log: falta de espaço no diretório de trabalho, entrada inválida, codificador indisponível e teto impossível de atingir exigem ações diferentes. Não descarte arquivos pendentes para liberar espaço sem antes fazer backup.

---

## 🏛️ Arquitetura do Projeto

Para detalhes aprofundados sobre a arquitetura dos componentes internos, fluxo de dados assíncrono e diagramas conceituais, consulte o documento:
👉 **[docs/architecture.md](docs/architecture.md)**

---

<p align="center">
  Desenvolvido com foco em velocidade, estabilidade e automação resiliente de mídia.
</p>
