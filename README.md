# 📡 Telegram Media Uploader (`tgupsend`)

Monitoramento automatizado de diretórios locais com upload de fotos e vídeos em alta performance para grupos e canais do Telegram, utilizando o protocolo MTProto via **Telethon**, compressão acelerada por hardware (**FFmpeg / GPU**) e persistência transacional em **SQLite**.

---

<p align="center">
  🌐 <b>Idiomas / Languages:</b>
  <a href="README.md">Português</a> |
  <a href="README.en.md">English</a>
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
  - [Execução Direta](#execução-direta)
  - [Execução como Serviço no Linux (systemd)](#execução-como-serviço-no-linux-systemd)
- [Estrutura de Pastas e Comportamento](#-estrutura-de-pastas-e-comportamento)
  - [Exemplo de Árvore de Diretórios](#exemplo-de-árvore-de-diretórios)
  - [Mensagens Enviadas no Telegram](#mensagens-enviadas-no-telegram)
  - [Regra de Pastas Ignoradas (`Screens`)](#regra-de-pastas-ignoradas-screens)
- [Mecanismo de Compressão de Vídeo & GPU](#-mecanismo-de-compressão-de-vídeo--gpu)
- [Verificação de Integridade de Arquivos](#-verificação-de-integridade-de-arquivos)
- [Banco de Dados e Histórico (`sent_files.db`)](#-banco-de-dados-e-histórico-sent_filesdb)
- [Logs e Monitoramento](#-logs-e-monitoramento)
- [Resolução de Problemas (FAQ)](#-resolução-de-problemas-faq)
- [Arquitetura do Projeto](#-arquitetura-do-projeto)

---

## 🔎 Visão Geral

O **Telegram Media Uploader v3.2** foi projetado para automação contínua de bibliotecas de mídia locais. Em vez de depender da API HTTP de bots tradicional (limitada a uploads lentos e arquivos menores), o projeto utiliza uma sessão **MTProto nativa** via biblioteca **Telethon**. Isso permite:

- Upload de arquivos de até **2 GB** (limite oficial de bots no MTProto).
- Upload acelerado com múltiplas conexões paralelas simultâneas (`workers`).
- Compressão automática em dois estágios para vídeos que excedam 2 GB.
- Rastreamento robusto em SQLite que sobrevive a reinicializações e falhas de conexão.

---

## ⚡ Funcionalidades Principais

- 🚀 **Protocolo MTProto com Telethon:** Upload rápido com suporte a chunks paralelos (`upload_workers=4`) e criptografia acelerada em C com `cryptg`.
- 👁️ **Monitoramento em Tempo Real:** Escuta contínua de eventos do sistema de arquivos (`create`, `modify`, `move`) via `watchdog`.
- 🔍 **Varredura Inicial Inteligente:** Escaneia a pasta monitorada na inicialização em background, processando arquivos pendentes sem travar o início da escuta.
- 🎬 **Compressão Inteligente de Vídeo:**
  - Acionamento automático para arquivos que excedem `max_file_size_mb` (2000 MB).
  - Cálculo dinâmico de bitrate baseado na duração do vídeo para atingir `target_size_mb` (1900 MB).
  - Aceleração por hardware via GPU: **NVIDIA NVENC** (`h264_nvenc`), **AMD AMF** (`h264_amf`) ou **Intel QuickSync** (`h264_qsv`), com fallback automático para CPU (`libx264`).
  - Segundo estágio de compressão agressiva (720p) se o primeiro passe ainda exceder o limite.
  - Geração automática de miniatura/thumbnail e metadados de vídeo (`width`, `height`, `duration`, streaming flag).
- 🛡️ **Verificação de Prontidão e Integridade (`FileReadinessChecker`):**
  - Checagem de tamanho estático em múltiplos intervalos (`file_stable_checks`).
  - Verificação de idade do arquivo (`file_stable_seconds`).
  - Inspeção de container via `ffprobe` para garantir que o vídeo não esteja incompleto ou com atom `moov` ausente durante cópias/downloads.
- 🗃️ **Persistência SQLite Confiável:**
  - Banco `sent_files.db` com modo WAL (`Write-Ahead Logging`) e threads sincronizadas.
  - Chave primária SHA-1 do caminho absoluto para garantir idempotência e evitar reenvios.
- 📁 **Organização e Notificações por Subpasta:**
  - Envia cabeçalho informando a pasta e a quantidade de arquivos (`📁 Uploading: <nome> | 📊 N file(s)`).
  - Upload ordenado com intervalo anti-flood configurável (`delay_between_uploads`).
  - Notificação de encerramento da pasta (`✅ Completed: <nome>`).
- 🚫 **Regra de Exclusão Automática:**
  - Ignora automaticamente qualquer pasta com o nome `Screens` (case-insensitive) e todo o seu conteúdo.
- 📊 **Progresso Balanceado:**
  - Exibe porcentagem, taxa de transferência em MB/s e barra visual no terminal e logs a cada 10% ou a cada 60 segundos, evitando poluição de logs.
- 🔄 **Resiliência e Recuperação:**
  - Tratamento automático de `FloodWaitError` do Telegram com pausa dinâmica.
  - Até 3 tentativas de reenvio em caso de falhas transitórias de rede ou RPC.

---

## 📋 Pré-requisitos

1. **Python 3.9+** instalado.
2. **FFmpeg** e **ffprobe** instalados e acessíveis no `PATH` do sistema.
3. Compilador C (opcional, recomendado para instalar a biblioteca `cryptg`).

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
  - Baixe o pacote executável no site oficial [ffmpeg.org](https://ffmpeg.org/download.html) ou instale via `winget`:
    ```powershell
    winget install Gyan.FFmpeg
    ```
  - Certifique-se de que `ffmpeg` e `ffprobe` estejam nas variáveis de ambiente do sistema (`PATH`).

---

## 🔧 Instalação

1. **Clone o repositório:**
   ```bash
   git clone https://github.com/arthuralvesdev/tgupsend.git
   cd tgupsend
   ```

2. **Crie e ative um ambiente virtual:**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   # No Windows:
   # .venv\Scripts\activate
   ```

3. **Instale as dependências do projeto:**
   ```bash
   pip install -r requirements.txt
   ```

4. *(Opcional, altamente recomendado)* **Instale o `cryptg` para aceleração C do Telethon:**
   ```bash
   pip install cryptg
   ```
   > ℹ️ O `cryptg` acelera a criptografia e descriptografia do protocolo MTProto utilizando rotinas nativas em C. Quando presente, a velocidade de upload pode aumentar consideravelmente.

---

## 🔑 Obtenção de Credenciais do Telegram

O `tgupsend` utiliza a autenticação de bot conectada à infraestrutura MTProto do Telegram. Para isso, você precisará de três informações essenciais:

### 1. Bot Token
1. No Telegram, converse com o [@BotFather](https://t.me/BotFather).
2. Envie o comando `/newbot` e siga os passos fornecidos.
3. Guarde o **Token de Acesso HTTP** fornecido (formato: `123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ`).

### 2. Telegram API ID e API Hash
1. Acesse o portal oficial de desenvolvedores do Telegram: [https://my.telegram.org](https://my.telegram.org).
2. Faça login com o número de telefone da sua conta do Telegram.
3. Vá para a seção **API development tools**.
4. Crie uma aplicação (o nome e a descrição podem ser qualquer texto simples, ex: `tgupsend`).
5. Anote o valor numérico do **`api_id`** e a string hexadecimal do **`api_hash`**.

### 3. Chat ID do Grupo ou Canal de Destino
- Adicione seu bot como **Administrador** no grupo ou canal de destino (com permissões para enviar mensagens e mídias).
- Para obter o Chat ID numérico:
  - **Opção A:** Adicione temporariamente o bot [@userinfobot](https://t.me/userinfobot) ou [@RawDataBot](https://t.me/RawDataBot) ao grupo e copie o ID exibido (geralmente começa com `-100`).
  - **Opção B:** Acesse a URL `https://api.telegram.org/bot<SEU_BOT_TOKEN>/getUpdates` no navegador e busque por `"chat":{"id": -100xxxxxxxxxx}` após enviar uma mensagem no grupo.

---

## ⚙️ Configuração (`config.json`)

Crie seu arquivo de configuração copiando o modelo de exemplo:

```bash
cp config.example.json config.json
```

### Exemplo de `config.json`

```json
{
    "bot_token": "123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ",
    "chat_id": "-1001234567890",
    "telegram_api_id": 12345678,
    "telegram_api_hash": "0123456789abcdef0123456789abcdef",
    "telegram_session_name": "telegram_uploader",
    "watch_folder": "/caminho/para/pasta/monitorar",
    "max_file_size_mb": 2000,
    "target_size_mb": 1900,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "folder_idle_seconds": 0,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "upload_workers": 4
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
| `watch_folder` | `string` | *(obrigatório)* | Caminho absoluto ou relativo da pasta a ser monitorada. |
| `max_file_size_mb` | `float` | `2000` | Tamanho limite em MB. Vídeos acima deste tamanho serão comprimidos automaticamente. |
| `target_size_mb` | `float` | `1900` | Tamanho alvo em MB para o qual o compressor ajustará o bitrate. |
| `encoder` | `string` | `"auto"` | Mecanismo de codificação de vídeo: `"auto"`, `"nvenc"`, `"amf"`, `"qsv"` ou `"cpu"`. |
| `db_file` | `string` | `"sent_files.db"` | Caminho do arquivo de banco de dados SQLite para registro de arquivos enviados. |
| `folder_idle_seconds` | `float` | `0` | Tempo mínimo de inatividade (em segundos) de uma pasta antes de iniciar o upload. |
| `file_stable_seconds` | `float` | `10` | Tempo mínimo em que o arquivo deve permanecer sem modificação de data/tamanho. |
| `file_stable_checks` | `int` | `3` | Número de medições consecutivas para confirmar que o tamanho do arquivo não está variando. |
| `delay_between_uploads` | `float` | `1` | Intervalo em segundos entre envios sucessivos para evitar limites de flood. |
| `upload_workers` | `int` | `4` | Conexões paralelas simultâneas para upload de partes dos arquivos no Telegram. |

---

## ▶️ Como Executar

### 1. Interface Gráfica Desktop (GUI)

Para iniciar a interface gráfica nativa (Windows, macOS e Linux):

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

O ciclo de inicialização executará os seguintes passos:
1. Validação das configurações e diretórios.
2. Conexão MTProto com os servidores do Telegram.
3. Carregamento do histórico a partir do SQLite (`sent_files.db`) exibindo quantos arquivos já foram enviados no passado.
4. Inicialização da **varredura inicial** em background para identificar arquivos pendentes.
5. Início do observador de eventos do sistema de arquivos (`watchdog`).
6. Encerramento gracioso ao pressionar `Ctrl+C`.
---
### 3. Gerando Executável para Windows (`.exe` Standalone)

Você pode compilar o `tgupsend` em um arquivo executável único para Windows, sem necessidade de instalar o Python na máquina final:

- **Via Script Automático:**
  ```cmd
  :: No Prompt de Comando (CMD):
  build_windows.bat

  :: Ou no PowerShell:
  .\build_windows.ps1
  ```
  O executável standalone será gerado em `dist\tgupsend.exe`.

- **Via PyInstaller Manual:**
  ```cmd
  pip install pyinstaller
  pyinstaller --clean tgupsend.spec
  ```

- **Via Script Linux:**
  ```bash
  ./build_linux.sh
  ```
  O executável standalone Linux será gerado em `dist/tgupsend`.

- **Via GitHub Actions (Compilação Multi-plataforma na Nuvem):**
  O repositório inclui o workflow `.github/workflows/build-binaries.yml`, que compila os binários `dist/tgupsend.exe` (Windows) e `dist/tgupsend` (Linux) automaticamente em runners da nuvem a cada release tag ou disparo manual (aba *Actions* do GitHub).
---

### Execução como Serviço no Linux (systemd)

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

# Variáveis opcionais
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

> ⚠️ **Atenção:** Substitua `User`, `WorkingDirectory` e o caminho do interpretador Python para os valores reais da sua máquina.

2. Ative e inicie o serviço:

```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-uploader
sudo systemctl start telegram-uploader
```

3. Para visualizar os logs em tempo real:

```bash
journalctl -u telegram-uploader -f
```

---

## 📁 Estrutura de Pastas e Comportamento

O uploader varre recursivamente a pasta configurada em `watch_folder`. Os arquivos na raiz da pasta e em qualquer subpasta são agrupados e enviados de forma organizada.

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

### Mensagens Enviadas no Telegram

Ao processar a pasta `Viagem_2026`:

1. **Mensagem de Abertura:**
   ```
   📁 Uploading: Viagem_2026
   📊 2 file(s)
   ```
2. **Arquivos Enviados:**
   - `praia.jpg` (enviado como foto de alta resolução).
   - `drone_4k.mp4` (enviado como vídeo com suporte a streaming, miniatura automática e metadados).
3. **Mensagem de Conclusão:**
   ```
   ✅ Completed: Viagem_2026
   ```

### Regra de Pastas Ignoradas (`Screens`)

Por padrão, a aplicação inclui a constante:
```python
IGNORED_FOLDER_NAMES = {"screens"}
```

Qualquer pasta cujo nome seja exatamente `Screens` (sem distinção de maiúsculas e minúsculas), bem como quaisquer arquivos contidos dentro dela ou de suas subpastas, são **completamente ignorados** durante a varredura inicial e em tempo real.

---

## 🎬 Mecanismo de Compressão de Vídeo & GPU

Quando um vídeo tem tamanho igual ou superior a `max_file_size_mb` (2000 MB):

1. **Detecção de Duração e Bitrate:**
   O sistema executa `ffprobe` para extrair a duração exata do arquivo. O bitrate do vídeo é calculado pela fórmula:
   $$\text{bitrate (kbps)} = \max\left(400, \frac{\text{target\_bits} - \text{audio\_bits}}{\text{duration}}\right)$$
   garantindo que o arquivo final fique próximo a `target_size_mb` (1900 MB).

2. **Seleção de Codificador:**
   - `"auto"`: Testa a disponibilidade de codificadores na seguinte ordem:
     1. **NVIDIA NVENC** (`h264_nvenc` com preset `p4`)
     2. **AMD AMF** (`h264_amf` com qualidade `speed`)
     3. **Intel QuickSync** (`h264_qsv` com preset `veryfast`)
     4. Fallback para **CPU** (`libx264` com preset `veryfast`)
   - Caso a codificação por GPU falhe durante a execução, o sistema automaticamente tenta uma segunda vez utilizando a CPU.

3. **Segundo Estágio de Compressão (Agressivo):**
   Se após o primeiro passe o arquivo gerado ainda estiver acima de `target_size_mb`, é aplicado um segundo passe reduzindo a resolução para **720p** (`scale=1280:-2`) e áudio em 96 kbps.

4. **Limpeza Automática:**
   Arquivos temporários criados em `temp_compressed/` são excluídos automaticamente assim que o upload for finalizado.

---

## 🛡️ Verificação de Integridade de Arquivos

Para evitar o upload de arquivos corrompidos ou que ainda estejam sendo gravados (por download, renderização ou cópia de rede), o componente `FileReadinessChecker` realiza três validações antes de liberar qualquer arquivo:

1. **Estabilidade de Tamanho:** Realiza leituras consecutivas (`file_stable_checks`) com intervalos fracionados para certificar que os bytes não estão aumentando.
2. **Tempo de Modificação (`mtime`):** O arquivo precisa ter sua última data de modificação anterior ao limite estipulado em `file_stable_seconds`.
3. **Validação de Container (`ffprobe`):** Em vídeos, o `ffprobe` inspeciona os streams de vídeo. Se o container estiver corrompido ou o atom `moov` ainda não foi gravado no final do arquivo MP4, o uploader aguarda até que a gravação termine (com timeout configurável de até 120 minutos).

---

## 🗄️ Banco de Dados e Histórico (`sent_files.db`)

O rastreamento de envios utiliza SQLite local com a seguinte estrutura de tabela:

```sql
CREATE TABLE sent_files (
    file_hash TEXT PRIMARY KEY,
    file_path TEXT,
    sent_at   TEXT DEFAULT (datetime('now','localtime'))
);
```

- O `file_hash` é gerado pelo hash SHA-1 do caminho absoluto normalizado do arquivo:
  ```python
  hashlib.sha1(os.path.abspath(path).encode()).hexdigest()
  ```
- Ao reiniciar a aplicação, a lista é preservada integralmente. Se você mover arquivos ou desejar reenviar itens específicos, você pode inspecionar ou limpar registros via `sqlite3`:

```bash
# Ver quantidade de arquivos enviados:
sqlite3 sent_files.db "SELECT count(*) FROM sent_files;"

# Ver os últimos 10 arquivos enviados:
sqlite3 sent_files.db "SELECT file_path, sent_at FROM sent_files ORDER BY sent_at DESC LIMIT 10;"

# Limpar todo o histórico para forçar reenvio:
sqlite3 sent_files.db "DELETE FROM sent_files;"
```

---

## 📝 Logs e Monitoramento

- **Console / stdout:** Mensagens formatadas em nível `INFO`.
- **Arquivo de Log (`uploader.log`):** Registros detalhados em nível `DEBUG`, com timestamps precisos no formato:
  ```
  [2026-10-11 14:32:01] INFO     Uploading video: drone_4k.mp4 (1450 MB)
  [2026-10-11 14:32:30] INFO     Upload drone_4k.mp4: [##########----------]  50.0% (725/1450 MB | 24.2 MB/s)
  [2026-10-11 14:33:02] INFO     Upload finished: drone_4k.mp4 [####################] 100.0% | avg 23.8 MB/s
  ```

---

## ❓ Resolução de Problemas (FAQ)

### 1. `cryptg NOT installed. Run: pip install cryptg`
- **Causa:** O pacote C de aceleração não está instalado no ambiente Python.
- **Solução:** Execute `pip install cryptg`. Se falhar por falta de compilador C, instale `gcc` / `build-essential` no Linux ou as ferramentas de compilação do Visual Studio no Windows. O sistema continuará funcionando normalmente sem ele, apenas com throughput de upload menor.

### 2. `FloodWaitError: waiting X seconds...`
- **Causa:** O Telegram aplicou uma taxa de limitação temporária por excesso de requisições na API.
- **Comportamento:** O uploader pausa automaticamente a execução pelo tempo estipulado (`e.seconds + 5`) e retoma o envio em seguida sem perder o estado.

### 3. `Required field not configured: 'key' in config.json`
- **Causa:** Um dos campos obrigatórios (`bot_token`, `chat_id`, `telegram_api_id`, `telegram_api_hash`, `watch_folder`) ainda possui o valor padrão ou está em branco.
- **Solução:** Preencha suas credenciais reais no `config.json`.

### 4. `No MTProto connection`
- **Causa:** Falha ao autenticar com o Telegram ou credenciais de API inválidas.
- **Solução:**
  - Verifique se o `bot_token` é válido com o `@BotFather`.
  - Verifique se o `telegram_api_id` é um número inteiro válido e `telegram_api_hash` corresponde exatamente ao registrado em `my.telegram.org`.
  - Verifique se há conectividade com os IPs do Telegram (portas 443 e 80).

### 5. Arquivos grandes falham ao comprimir
- **Causa:** FFmpeg não encontrado ou sem espaço em disco no diretório temporário.
- **Solução:**
  - Teste a execução do FFmpeg no terminal: `ffmpeg -version`.
  - Certifique-se de haver espaço livre suficiente para salvar o arquivo intermediário em `temp_compressed/`.

---

## 🏛️ Arquitetura do Projeto

Para detalhes aprofundados sobre a arquitetura dos componentes internos, fluxo de dados assíncrono e diagramas conceituais, consulte o documento:
👉 **[docs/architecture.md](docs/architecture.md)**

---

<p align="center">
  Desenvolvido com foco em velocidade, estabilidade e automação resiliente de mídia.
</p>
