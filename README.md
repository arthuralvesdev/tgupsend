# 📡 Telegram Media Uploader

Monitora uma pasta e envia automaticamente fotos e vídeos para um grupo do Telegram.

---

## ✅ Funcionalidades

- Monitoramento contínuo de pasta com `watchdog`
- Envio separado por subpasta (com nome da pasta como mensagem)
- Suporte a imagens: `jpg`, `jpeg`, `png`, `webp`, `gif`, `bmp`
- Suporte a vídeos: `mp4`, `mov`, `avi`, `mkv`, `webm`, `flv`, `wmv`, `m4v`
- Compressão automática de vídeos acima de 2 GB via **FFmpeg**
- Vídeos otimizados para streaming no Telegram (H.264 + AAC + faststart)
- Rastreamento de arquivos enviados (sem reenvio)
- Logs completos em terminal e arquivo
- Configuração via `config.json`

---

## 🔧 Instalação

### 1. Pré-requisitos

- Python 3.9 ou superior
- FFmpeg (para compressão de vídeos grandes)

```bash
# Ubuntu/Debian
sudo apt install ffmpeg python3-pip

# macOS
brew install ffmpeg

# Windows
# Baixe em https://ffmpeg.org/download.html e adicione ao PATH
```

### 2. Instale as dependências Python

```bash
pip install -r requirements.txt
```

---

## ⚙️ Configuração

### 1. Crie o Bot no Telegram

1. Abra o Telegram e procure por **@BotFather**
2. Envie `/newbot` e siga as instruções
3. Anote o **token** gerado (ex: `123456:ABC-DEF...`)

### 2. Descubra o Chat ID do grupo

**Opção A (mais fácil):**
1. Adicione o bot `@userinfobot` ao grupo
2. Ele responderá automaticamente com o Chat ID (começa com `-`)

**Opção B:**
1. Adicione seu bot ao grupo
2. Acesse: `https://api.telegram.org/bot<SEU_TOKEN>/getUpdates`
3. Procure o campo `"chat": {"id": ...}`

### 3. Configure o arquivo

```bash
cp config.example.json config.json
```

Edite `config.json`:

```json
{
  "bot_token": "123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ",
  "chat_id": "-1001234567890",
  "watch_folder": "./monitorar",
  "delay_between_uploads": 2,
  "request_timeout": 120,
  "state_file": "sent_files.json"
}
```

| Campo | Descrição |
|-------|-----------|
| `bot_token` | Token do seu bot (obtido no BotFather) |
| `chat_id` | ID do grupo (negativo para grupos) |
| `watch_folder` | Pasta a ser monitorada |
| `delay_between_uploads` | Segundos entre cada envio (evita flood) |
| `request_timeout` | Timeout de upload em segundos |
| `state_file` | Arquivo que rastreia o que já foi enviado |

---

## ▶️ Como Executar

```bash
python telegram_uploader.py
```

O programa irá:
1. Fazer uma **varredura inicial** e enviar arquivos já existentes
2. Ficar em **modo de escuta** aguardando novos arquivos
3. Pressione `Ctrl+C` para encerrar

---

## 📁 Estrutura de Pastas Esperada

```
monitorar/
├── Viagem_Paris/
│   ├── foto1.jpg
│   ├── foto2.png
│   └── video_torre.mp4
├── Aniversario_2024/
│   ├── IMG_001.jpeg
│   └── gravacao.mp4
└── foto_avulsa.jpg
```

O bot enviará:
```
📁 Viagem_Paris
[foto1.jpg]
[foto2.png]
[video_torre.mp4]

📁 Aniversario_2024
[IMG_001.jpeg]
[gravacao.mp4]
```

---

## 🎬 Vídeos Grandes (>2 GB)

Quando um vídeo acima de 2 GB é detectado:

1. O FFmpeg calcula automaticamente o bitrate ideal
2. Converte para **MP4 H.264 + AAC com faststart**
3. Se ainda acima de 2 GB, aplica compressão mais agressiva (720p, CRF 28)
4. O arquivo comprimido é salvo em `temp_compressed/`

---

## 🔄 Executar como Serviço (Linux)

Crie o arquivo `/etc/systemd/system/telegram-uploader.service`:

```ini
[Unit]
Description=Telegram Media Uploader
After=network.target

[Service]
Type=simple
User=SEU_USUARIO
WorkingDirectory=/caminho/para/o/projeto
ExecStart=/usr/bin/python3 /caminho/para/o/projeto/telegram_uploader.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-uploader
sudo systemctl start telegram-uploader
sudo systemctl status telegram-uploader
```

---

## 📋 Arquivos Gerados

| Arquivo | Descrição |
|---------|-----------|
| `telegram_uploader.log` | Log completo de todas as operações |
| `sent_files.json` | Lista de arquivos já enviados (evita reenvio) |
| `temp_compressed/` | Vídeos comprimidos temporariamente |

---

## ❓ Problemas Comuns

**"Chat not found" ou "Forbidden"**
→ Certifique-se de que o bot foi adicionado ao grupo com permissão para enviar mensagens.

**Upload falha em vídeos grandes**
→ Verifique se o FFmpeg está instalado: `ffmpeg -version`

**Arquivo enviado duas vezes**
→ Apague o `sent_files.json` para forçar o reenvio de todos os arquivos.
