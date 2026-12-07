# 📡 Telegram Media Uploader (`tgupsend`)

Monitoreo automatizado de directorios locales con subida de fotos y videos de alto rendimiento a canales y grupos de Telegram, impulsado por el protocolo nativo MTProto mediante **Telethon**, compresión de video acelerada por hardware (**FFmpeg / GPU**) y persistencia transaccional en **SQLite**.

---

<p align="center">
  🌐 <b>Idiomas / Languages:</b>
  <a href="README.md">English</a> |
  <a href="README.pt.md">Português</a> |
  <b>Español</b>
</p>

---

## 📑 Tabla de Contenidos

- [Visión General](#-visión-general)
- [Características Principales](#-características-principales)
- [Requisitos Previos](#-requisitos-previos)
- [Instalación](#-instalación)
- [Obtención de Credenciales de Telegram](#-obtención-de-credenciales-de-telegram)
- [Configuración (`config.json`)](#-configuración-configjson)
  - [Ejemplo de Configuración](#ejemplo-de-configjson)
  - [Tabla de Parámetros](#tabla-de-parámetros)
- [Cómo Ejecutar](#-cómo-ejecutar)
  - [1. Interfaz Gráfica de Escritorio (GUI)](#1-interfaz-gráfica-de-escritorio-gui)
  - [2. Línea de Comandos (CLI)](#2-línea-de-comandos-cli)
  - [3. Ejecutable Standalone e Instalador para Windows](#3-ejecutable-standalone-e-instalador-para-windows-exe--setup-wizard)
  - [4. Ejecución como Servicio en Linux (systemd)](#4-ejecución-como-servicio-en-linux-systemd)
- [Estructura de Carpetas y Comportamiento](#-estructura-de-carpetas-y-comportamiento)
  - [Ejemplo de Árbol de Directorios](#ejemplo-de-árbol-de-directorios)
  - [Estado de carpetas](#estado-de-carpetas)
  - [Regla de Carpetas Ignoradas](#regla-de-carpetas-ignoradas)
- [Compresión, integridad y almacenamiento](#compresión-integridad-y-almacenamiento)
- [Registros y Monitoreo](#-registros-y-monitoreo)
- [Preguntas Frecuentes y Solución de Problemas (FAQ)](#-preguntas-frecuentes-y-solución-de-problemas-faq)
- [Arquitectura del Proyecto](#-arquitectura-del-proyecto)

---

## 🔎 Visión General

**Telegram Media Uploader** (`tgupsend`) está diseñado para la automatización continua y desatendida de bibliotecas de medios locales. En lugar de depender de la API HTTP tradicional de bots (limitada a 50 MB y con transferencias lentas de un solo hilo), el proyecto se conecta a través de **MTProto nativo** mediante la biblioteca **Telethon**. Esto proporciona:

- Subidas hasta un límite conservador de **2.000 MiB** por bot MTProto, con bloques en serie y aceleración mediante `cryptg`.
- Compresión adaptativa de video y división opcional en partes reproducibles; aceleración por GPU con respaldo de CPU.
- Monitoreo en tiempo real de múltiples carpetas y escaneo recursivo completo de subcarpetas.
- Rastreo transaccional en SQLite que sobrevive a reinicios, desconexiones y caídas de red.
- Interfaz gráfica moderna de escritorio en PySide6 (Qt) con bandeja del sistema, inicio automático con el sistema operativo y asistente de instalación completo para Windows.

---

## ⚡ Características Principales

- **MTProto nativo (Telethon):** `cryptg` acelera el cifrado sin añadir conexiones de subida.
- 🖥️ **Interfaz Gráfica de Escritorio Moderna (PySide6):** Telemetría en tiempo real, velocidad de subida (MB/s), barra de progreso, registros coloreados en vivo e historial consultable.
- 🛎️ **Bandeja del Sistema y Notificaciones:** Se minimiza limpiamente a la bandeja del sistema continuando el monitoreo en segundo plano; notificaciones nativas de escritorio ante eventos de éxito o fallo.
- 📂 **Soporte para Múltiples Carpetas (`watch_folders`):** Monitorea varias rutas independientes de forma simultánea en el mismo proceso.
- 👁️ **Monitoreo en Tiempo Real:** Detección instantánea de creación, modificación o traslado de archivos con `watchdog`.
- 🔍 **Escaneo Recursivo en Segundo Plano:** Recorre recursivamente todas las carpetas y subcarpetas al iniciar, encolando archivos pendientes sin congelar la interfaz ni los observadores de eventos.
- 🎬 **Compresión Inteligente de Video:**
  - Se activa sobre el límite efectivo de subida. El objetivo guía el bitrate; el tamaño real en bytes determina la aceptación.
  - Aceleración por hardware: **NVIDIA NVENC** (`h264_nvenc`), **AMD AMF** (`h264_amf`) o **Intel QuickSync** (`h264_qsv`), con retorno automático a CPU (`libx264`).
  - Recalcula usando el resultado medido y vuelve a codificar desde el original, con intentos limitados.
  - Generación de miniaturas (thumbnails) e incrustación de metadatos (ancho, alto, duración, flag para streaming rápido).
- **Estabilidad e integridad:** Eventos con espera, reconciliación periódica, comprobación de cambios y decodificación estricta de medios.
- **Cola persistente en SQLite:** Trabajos por destino, deduplicación SHA-256, reintentos y recibos de Telegram.
- **Estado de carpetas:** Se muestra en el panel. Una carpeta con archivos fallidos no se declara completa.
- 🚫 **Reglas de Exclusión Configurables (`ignored_folders`):**
  - Omite automáticamente carpetas configuradas (como `Screens`, `temp`, `.git`) y todo su contenido anidado.
- 📦 **Binarios Standalone e Instalador Windows:**
  - Asistente de instalación Inno Setup para Windows con accesos directos en Inicio/Escritorio y desinstalador.
  - Ejecutable portátil independiente que no requiere Python preinstalado.

---

## 📋 Requisitos Previos

1. **Python 3.9+** instalado.
2. **FFmpeg** y **ffprobe** instalados y disponibles en el `PATH` del sistema.
3. *(Opcional)* Compilador C (recomendado para compilar `cryptg`).

### Instalación de FFmpeg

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
  - Mediante `winget`:
    ```powershell
    winget install Gyan.FFmpeg
    ```
  - O descargando los binarios oficiales en [ffmpeg.org](https://ffmpeg.org/download.html) y añadiendo la carpeta `bin` al `PATH`.

---

## 🔧 Instalación

1. **Clonar el repositorio:**
   ```bash
   git clone https://github.com/arthuralvesdev/tgupsend.git
   cd tgupsend
   ```

2. **Crear y activar un entorno virtual:**
   ```bash
   python -m venv .venv

   # En Linux/macOS:
   source .venv/bin/activate

   # En Windows (PowerShell):
   .\.venv\Scripts\Activate.ps1
   # En Windows (CMD):
   .\.venv\Scripts\activate.bat
   ```

3. **Instalar las dependencias del proyecto:**
   ```bash
   pip install -r requirements.txt
   ```

4. *(Opcional, altamente recomendado)* **Instalar `cryptg` para máxima aceleración de cifrado:**
   ```bash
   pip install cryptg
   ```

---

## 🔑 Obtención de Credenciales de Telegram

`tgupsend` conecta la cuenta del bot mediante MTProto. Se requieren 3 datos:

### 1. Token del Bot
1. En Telegram, abre una conversación con [@BotFather](https://t.me/BotFather).
2. Envía el comando `/newbot` y sigue las instrucciones para asignar nombre y usuario.
3. Guarda el token generado (ejemplo: `123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ`).

### 2. API ID y API Hash de Telegram
1. Inicia sesión en [https://my.telegram.org](https://my.telegram.org) con tu número de teléfono.
2. Ve a la sección **API development tools**.
3. Crea una nueva aplicación (el título y el nombre corto pueden ser arbitrarios, ej: `tgupsend`).
4. Anota el número **`api_id`** y la cadena hexadecimal **`api_hash`**.

### 3. ID del Chat o Canal de Destino
- Añade el bot como **Administrador** en el canal o grupo de destino.
- Para obtener el Chat ID:
  - Añade el bot [@userinfobot](https://t.me/userinfobot) o [@RawDataBot](https://t.me/RawDataBot) al grupo, o:
  - Visita en el navegador: `https://api.telegram.org/bot<TU_BOT_TOKEN>/getUpdates` y busca `"chat":{"id": -100xxxxxxxxxx}`.

---

## ⚙️ Configuración (`config.json`)

Puedes configurar las opciones desde el diálogo visual de **Settings** en la GUI o creando un archivo `config.json`:

```bash
cp config.example.json config.json
```

### Ejemplo de `config.json`

```json
{
    "bot_token": "123456789:ABCdefGHI-jklMNOpqrSTUvwxYZ",
    "chat_id": "-1001234567890",
    "telegram_api_id": 12345678,
    "telegram_api_hash": "0123456789abcdef0123456789abcdef",
    "telegram_session_name": "telegram_uploader",
    "watch_folders": [
        "C:\\Medios\\Carpeta1",
        "C:\\Medios\\Carpeta2"
    ],
    "max_file_size_mb": 2000,
    "target_size_mb": 1900,
    "encoder": "auto",
    "db_file": "sent_files.db",
    "folder_idle_seconds": 0,
    "file_stable_seconds": 10,
    "file_stable_checks": 3,
    "delay_between_uploads": 1,
    "split_oversize": false,
    "enable_notifications": true,
    "ignored_folders": ["Screens", "temp", ".git"],
    "autostart_on_boot": false,
    "start_minimized": false
}
```

### Tabla de Parámetros

| Parámetro | Tipo | Predeterminado | Descripción |
|---|---|---|---|
| `bot_token` | `string` | *(requerido)* | Token del Bot generado por `@BotFather`. |
| `chat_id` | `string` / `int` | *(requerido)* | ID del chat, grupo o canal de destino (ej: `"-1001234567890"`). |
| `telegram_api_id` | `int` | *(requerido)* | API ID numérico obtenido en `my.telegram.org`. |
| `telegram_api_hash` | `string` | *(requerido)* | API Hash alfanumérico obtenido en `my.telegram.org`. |
| `telegram_session_name` | `string` | `"telegram_uploader"` | Nombre base del archivo de sesión de Telethon (`.session`). |
| `watch_folder` / `watch_folders` | `string` / `array` | *(requerido)* | Ruta única o lista de rutas a carpetas monitoreadas. |
| `max_file_size_mb` | `float` | `2000` | Límite en MiB, acotado por el transporte. Se comprime un video solamente si lo supera. |
| `target_size_mb` | `float` | `1900` | Objetivo en MiB para planificar la compresión. |
| `encoder` | `string` | `"auto"` | Selector de codificador: `"auto"`, `"nvenc"`, `"amf"`, `"qsv"` o `"cpu"`. |
| `db_file` | `string` | `"sent_files.db"` | Ruta a la base de datos SQLite para registro de envíos. |
| `folder_idle_seconds` | `float` | `0` | Período de inactividad (en segundos) antes de procesar una carpeta. |
| `file_stable_seconds` | `float` | `10` | Tiempo mínimo sin modificaciones para considerar estable un archivo. |
| `file_stable_checks` | `int` | `3` | Número de comprobaciones sucesivas de tamaño invariable. |
| `delay_between_uploads` | `float` | `1` | Intervalo en segundos entre envíos sucesivos para evitar flood. |
| `upload_order` | `string` | `"priority"` | Prioriza una carpeta sin esperar a la conversión; `"folder"` conserva el orden estricto y `"productive"` selecciona entre todos los archivos listos. El valor anterior `"random"` se convierte en `"productive"`. |
| `excluded_paths` | `array` | `[]` | Archivos o árboles de directorios excluidos en la vista previa. No elimina los originales. |
| `split_oversize` | `bool` | `false` | Permite partes reproducibles si un video no cabe en un solo archivo. |
| `enable_notifications` | `bool` | `true` | Habilita notificaciones nativas del sistema operativo en la bandeja. |
| `ignored_folders` | `array` | `["Screens"]` | Lista de nombres de carpetas excluidas automáticamente del escaneo. |
| `autostart_on_boot` | `bool` | `false` | Inicia la aplicación automáticamente al iniciar sesión en el sistema. |
| `start_minimized` | `bool` | `false` | Inicia la aplicación directamente minimizada en la bandeja del sistema. |

---

## ▶️ Cómo Ejecutar

### 1. Interfaz Gráfica de Escritorio (GUI)

Para iniciar la interfaz gráfica nativa (Windows, macOS, Linux):

```bash
python gui_uploader.py
# o
python -m tgupsend
```

**Características de la GUI:**
- 📊 **Telemetría en Tiempo Real:** Velocidad de subida (MB/s), barra de progreso, tiempo estimado y transcodificación de FFmpeg.
- ⚙️ **Diálogo de Configuración:** Gestión visual de credenciales, selector de directorios y botón de prueba de conexión.
- 🛎️ **Integración en la Bandeja del Sistema:** Minimiza limpiamente continuando el monitoreo; menú contextual para pausar, reanudar o restaurar.
- **Gestión de la cola:** Cambia el orden sin interrumpir la subida actual, ajusta prioridades y pausa carpetas. El panel indica el motivo de la espera y estima la finalización con mediciones reales de subida y conversión.
- **Vista previa de la biblioteca:** Revisa y excluye archivos o carpetas antes de iniciar el monitoreo.
- 📜 **Historial de Actividad y Registros en Vivo:** Consulta directa a la base de datos SQLite y consola de logs coloreados en tiempo real.

---

### 2. Línea de Comandos (CLI)

Para ejecutar en modo servidor o terminal:

```bash
python telegram_uploader.py
# o
python -m tgupsend --cli
```

Secuencia de inicio:
1. Valida la configuración y comprueba los campos requeridos.
2. Conecta con los servidores MTProto y autentica el bot.
3. Carga el historial desde SQLite (`sent_files.db`).
4. Inicia el escaneo recursivo en segundo plano para encolar archivos pendientes.
5. Inicia el observador de eventos del sistema de archivos (`watchdog`).
6. Cierre controlado con `Ctrl+C`.

---

### 3. Ejecutable Standalone e Instalador para Windows (`.exe` & Setup Wizard)

Puedes compilar `tgupsend` como ejecutable portátil único o generar un instalador completo para Windows con accesos directos y desinstalador:

- **Mediante Scripts Automáticos:**
  ```cmd
  :: En Símbolo del Sistema (CMD):
  build_windows.bat

  :: En PowerShell:
  .\build_windows.ps1
  ```
  El ejecutable standalone se generará en `dist\tgupsend.exe`, y si Inno Setup está instalado, se compilará el instalador en `dist\tgupsend-setup-v3.3.0.exe`.

- **Directamente con Inno Setup (tras compilar con PyInstaller):**
  ```cmd
  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer\tgupsend.iss
  ```

- **Mediante Script para Linux:**
  ```bash
  ./build_linux.sh
  ```
  El binario standalone de Linux se generará en `dist/tgupsend`.

- **Mediante GitHub Actions (CI Multiplataforma en la Nube):**
  El repositorio incluye `.github/workflows/build-binaries.yml`, que compila automáticamente `dist/tgupsend.exe` y `dist/tgupsend-setup-*.exe` (Windows), junto con `dist/tgupsend` (Linux) en cada tag de lanzamiento o mediante ejecución manual (*Actions* en GitHub).

---

### 4. Ejecución como Servicio en Linux (systemd)

Para funcionamiento continuo e ininterrumpido en servidores Linux:

1. Crea `/etc/systemd/system/telegram-uploader.service`:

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

> ⚠️ Modifica `User`, `WorkingDirectory` y la ruta del ejecutable de Python según tu entorno.

2. Habilita e inicia el servicio:
```bash
sudo systemctl daemon-reload
sudo systemctl enable telegram-uploader
sudo systemctl start telegram-uploader
```

---

## 📁 Estructura de Carpetas y Comportamiento

El sistema recorre recursivamente todas las carpetas especificadas en `watch_folders`. Los archivos en la raíz y en subcarpetas se organizan y suben de manera estructurada.

### Ejemplo de Árbol de Directorios

```
monitorar/
├── Vacaciones_2026/
│   ├── playa.jpg
│   ├── drone_4k.mp4
│   └── Screens/                <-- IGNORADO AUTOMÁTICAMENTE
│       ├── screenshot_01.png
│       └── screenshot_02.png
├── Documentos/
│   ├── recibo.png
│   └── clase.mkv
└── foto_suelta.jpg
```

### Estado de carpetas

El panel distingue espera, procesamiento, reintento, pausa, finalización parcial, fallo y finalización confirmada. Telegram recibe mensajes de medios, no avisos incondicionales de finalización.

### Regra de Carpetas Ignoradas

Por defecto, cualquier directorio cuyo nombre coincida con las entradas de `ignored_folders` (sin distinción de mayúsculas/minúsculas, ej: `Screens`, `temp`, `.git`), así como todos los archivos contenidos en él o sus subdirectorios, son **completamente ignorados** en los escaneos y en el monitoreo en tiempo real.

---

## Compresión, integridad y almacenamiento

Consulta la [guía de arquitectura](docs/architecture.md) para conocer el límite en bytes, la compresión adaptativa, las validaciones y la reconciliación. Conserva la base de datos y el directorio `.tgupsend-parts` al actualizar. Borrar el historial visual no elimina los recibos persistentes.

En Windows, sigue el [procedimiento de copia y reversión](README.pt.md#atualização-migração-e-reversão-no-windows).

---

## 📝 Registros y Monitoreo

- **Consola / stdout:** Salida formateada a nivel `INFO`.
- **Archivo de Registro (`uploader.log`):** Entradas detalladas en nivel `DEBUG` con marcas de tiempo:
  ```
  [2026-10-11 14:32:01] INFO     Uploading video: drone_4k.mp4 (1450 MB)
  [2026-10-11 14:32:30] INFO     Upload drone_4k.mp4: [##########----------]  50.0% (725/1450 MB | 24.2 MB/s)
  [2026-10-11 14:33:02] INFO     Upload finished: drone_4k.mp4 [####################] 100.0% | avg 23.8 MB/s
  ```

---

## ❓ Preguntas Frecuentes y Solución de Problemas (FAQ)

### 1. `cryptg NOT installed. Run: pip install cryptg`
- **Causa:** La extensión en C no está instalada en el entorno de Python.
- **Solución:** Ejecuta `pip install cryptg`. Si falla por falta de compilador C, instala `gcc` / `build-essential` en Linux o las herramientas de compilación de Visual Studio en Windows. El uploader continuará funcionando sin ella, usando cifrado en Python puro a menor velocidad.

### 2. `FloodWaitError: waiting X seconds...`
- **Causa:** Límite de tasa de peticiones aplicado por la API de Telegram.
- **Comportamiento:** El uploader entra automáticamente en pausa durante el tiempo indicado (`e.seconds + 5`) y reanuda el trabajo sin perder estado.

### 3. `Required field not configured: 'key' in config.json`
- **Causa:** Un parámetro obligatorio (`bot_token`, `chat_id`, `telegram_api_id`, `telegram_api_hash`, `watch_folders`) conserva su valor por defecto o está en blanco.
- **Solución:** Introduce credenciales válidas en `config.json` o configúralas mediante el diálogo visual de la aplicación.

### 4. `No MTProto connection`
- **Causa:** Fallo de autenticación o credenciales de API incorrectas.
- **Solución:**
  - Comprueba que el `bot_token` sea válido con `@BotFather`.
  - Comprueba que el `telegram_api_id` numérico y el `telegram_api_hash` hexadecimal coincidan con `my.telegram.org`.
  - Asegura conectividad saliente hacia los puertos 443 y 80.

### 5. Fallo al comprimir archivos grandes
- **Causa:** FFmpeg ausente en el `PATH` o espacio en disco insuficiente.
- **Solución:**
  - Prueba `ffmpeg -version` en la terminal.
  - Asegura suficiente espacio disponible para archivos intermedios en `temp_compressed/`.

---

## 🏛️ Arquitectura del Proyecto

Para conocer en profundidad la arquitectura interna, ciclo de vida del bus de eventos y diagramas de componentes:
👉 **[docs/architecture.md](docs/architecture.md)**

---

<p align="center">
  Diseñado para máxima velocidad, estabilidad y automatización resiliente de medios.
</p>
