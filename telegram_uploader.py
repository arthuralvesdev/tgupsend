#!/usr/bin/env python3
"""
Telegram Media Uploader v3.2
=============================
Correções v3.2:
  - count() retornava tupla (709,) em vez de int → corrigido
  - get_video_metadata() acessava lista como dict → corrigido
  - Progresso de upload: atualiza a cada 10% ou a cada 5s, mostrando MB/s
  - Confirmação visual no início: mostra quantos arquivos estão no banco
"""

import os
import sys
import json
import time
import sqlite3
import hashlib
import logging
import subprocess
import importlib.util
from pathlib import Path
from typing import Optional, List
from threading import Lock, Thread

from telethon.sync import TelegramClient
from telethon.errors import RPCError, FloodWaitError
from telethon.tl.types import DocumentAttributeVideo
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler


# ─────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────
def setup_logging(log_file: str = "uploader.log") -> logging.Logger:
    logger = logging.getLogger("TelegramUploader")
    logger.setLevel(logging.DEBUG)
    fmt = logging.Formatter(
        "[%(asctime)s] %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S"
    )
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(ch)
    logger.addHandler(fh)
    return logger


logger = setup_logging()


def has_cryptg() -> bool:
    return importlib.util.find_spec("cryptg") is not None


def format_bar(current: float, total: float, width: int = 20) -> str:
    """Barra de progresso simples: [####----] 40.0%"""
    ratio  = max(0.0, min(float(current) / max(float(total), 1), 1.0))
    filled = int(round(ratio * width))
    bar    = "#" * filled + "-" * (width - filled)
    return f"[{bar}] {ratio * 100:5.1f}%"


# ─────────────────────────────────────────────
# CONFIGURAÇÃO
# ─────────────────────────────────────────────
def load_config(path: str = "config.json") -> dict:
    if not os.path.exists(path):
        default = {
            "bot_token": "SEU_TOKEN_AQUI",
            "chat_id": "SEU_CHAT_ID_AQUI",
            "telegram_api_id": "SEU_API_ID",
            "telegram_api_hash": "SEU_API_HASH",
            "telegram_session_name": "telegram_uploader",
            "watch_folder": "E:\\Downloads\\Media",
            "max_file_size_mb": 2000,
            "target_size_mb": 1900,
            "db_file": "sent_files.db",
            "folder_idle_seconds": 0,
            "file_stable_seconds": 10,
            "file_stable_checks": 3,
            "delay_between_uploads": 1,
            "upload_workers": 4,
            "encoder": "auto"
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(default, f, indent=4, ensure_ascii=False)
        logger.warning("'config.json' criado. Preencha as credenciais e rode novamente.")
        sys.exit(0)

    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    for key in ("bot_token", "chat_id", "telegram_api_id", "telegram_api_hash", "watch_folder"):
        if not cfg.get(key) or str(cfg[key]).startswith("SEU_"):
            logger.error(f"Campo obrigatorio nao configurado: '{key}' em config.json")
            sys.exit(1)

    return cfg


# ─────────────────────────────────────────────
# BANCO DE DADOS
# ─────────────────────────────────────────────
class SentFilesDB:
    """
    Rastreia arquivos enviados com SQLite.
    Chave: SHA1 do caminho absoluto — idêntico ao código anterior,
    garantindo que o histórico seja reconhecido ao reiniciar.
    """

    def __init__(self, db_file: str = "sent_files.db"):
        self.db_file = db_file
        self._lock   = Lock()
        self._init_db()

    def _connect(self):
        conn = sqlite3.connect(self.db_file, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _init_db(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS sent_files (
                    file_hash TEXT PRIMARY KEY,
                    file_path TEXT,
                    sent_at   TEXT DEFAULT (datetime('now','localtime'))
                )
            """)
            cols = {row[1] for row in conn.execute("PRAGMA table_info(sent_files)")}
            if "file_hash" not in cols:
                logger.warning("Banco antigo detectado. Recriando tabela...")
                conn.execute("DROP TABLE IF EXISTS sent_files")
                conn.execute("""
                    CREATE TABLE sent_files (
                        file_hash TEXT PRIMARY KEY,
                        file_path TEXT,
                        sent_at   TEXT DEFAULT (datetime('now','localtime'))
                    )
                """)

    def _hash(self, path: str) -> str:
        return hashlib.sha1(os.path.abspath(path).encode()).hexdigest()

    def is_sent(self, path: str) -> bool:
        with self._lock:
            with self._connect() as conn:
                return conn.execute(
                    "SELECT 1 FROM sent_files WHERE file_hash=?",
                    (self._hash(path),)
                ).fetchone() is not None

    def mark_sent(self, path: str):
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "INSERT OR IGNORE INTO sent_files (file_hash, file_path) VALUES (?,?)",
                    (self._hash(path), os.path.abspath(path))
                )

    def count(self) -> int:
        """Retorna o número de arquivos já enviados. CORRIGIDO: retorna int, não tupla."""
        with self._lock:
            with self._connect() as conn:
                # fetchone() retorna (N,) — pegar [0] para obter o int
                row = conn.execute("SELECT COUNT(*) FROM sent_files").fetchone()
                return int(row[0]) if row else 0

    def list_sent_paths(self) -> List[str]:
        """Lista todos os caminhos já enviados (para diagnóstico)."""
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT file_path FROM sent_files ORDER BY sent_at DESC"
                ).fetchall()
                return [r[0] for r in rows if r[0]]


# ─────────────────────────────────────────────
# VERIFICAÇÃO DE ARQUIVO COMPLETO
# ─────────────────────────────────────────────
class FileReadinessChecker:
    """
    Garante que o arquivo está 100% gravado antes de processar/enviar.

    Verificações em sequência:
      1. Tamanho estável entre N leituras
      2. mtime não recente
      3. ffprobe consegue ler o container (detecta 'moov atom not found')
    """

    FFPROBE         = "ffprobe"
    SUPPORTED_VIDEO = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}

    def __init__(self, stable_secs: float = 10, checks: int = 3):
        self.stable_secs = stable_secs
        self.checks      = checks

    def is_ready(self, path: str) -> bool:
        if not os.path.exists(path):
            return False
        if not self._size_stable(path):
            return False
        if not self._mtime_stable(path):
            return False
        if Path(path).suffix.lower() in self.SUPPORTED_VIDEO:
            if not self._ffprobe_ok(path):
                return False
        return True

    def wait_until_ready(self, path: str, max_wait_minutes: int = 120) -> bool:
        deadline = time.time() + (max_wait_minutes * 60)
        attempt  = 0
        while time.time() < deadline:
            attempt += 1
            if self.is_ready(path):
                if attempt > 1:
                    logger.info(f"Arquivo pronto apos {attempt} verificacoes: {Path(path).name}")
                return True
            size_mb = os.path.getsize(path) / 1024 / 1024 if os.path.exists(path) else 0
            logger.info(f"Aguardando [{attempt}]: {Path(path).name} ({size_mb:.0f} MB) ...")
            time.sleep(self.stable_secs)
        logger.error(f"Timeout aguardando arquivo: {Path(path).name}")
        return False

    def _size_stable(self, path: str) -> bool:
        try:
            prev = os.path.getsize(path)
            if prev == 0:
                return False
            interval = self.stable_secs / max(self.checks, 1)
            for _ in range(self.checks - 1):
                time.sleep(interval)
                curr = os.path.getsize(path)
                if curr != prev:
                    return False
                prev = curr
            return True
        except OSError:
            return False

    def _mtime_stable(self, path: str) -> bool:
        try:
            return (time.time() - os.path.getmtime(path)) >= self.stable_secs
        except OSError:
            return False

    def _ffprobe_ok(self, path: str) -> bool:
        try:
            r = subprocess.run(
                [self.FFPROBE, "-v", "error",
                 "-select_streams", "v:0",
                 "-show_entries", "stream=codec_name",
                 "-of", "json", path],
                capture_output=True, text=True, timeout=30
            )
            if r.returncode != 0:
                return False
            data = json.loads(r.stdout or "{}")
            return len(data.get("streams", [])) > 0
        except Exception:
            return False


# ─────────────────────────────────────────────
# COMPRESSÃO DE VÍDEO
# ─────────────────────────────────────────────
class VideoCompressor:
    FFMPEG   = "ffmpeg"
    FFPROBE  = "ffprobe"
    TEMP_DIR = "temp_compressed"

    GPU_ENCODERS = {
        "nvenc": {"codec": "h264_nvenc", "extra_before": ["-rc", "vbr"],
                  "preset_flag": "-preset", "preset_val": "p4", "label": "NVIDIA NVENC"},
        "amf":   {"codec": "h264_amf",   "extra_before": [],
                  "preset_flag": "-quality", "preset_val": "speed", "label": "AMD AMF"},
        "qsv":   {"codec": "h264_qsv",   "extra_before": [],
                  "preset_flag": "-preset", "preset_val": "veryfast", "label": "Intel QuickSync"},
    }

    @staticmethod
    def is_available() -> bool:
        try:
            subprocess.run([VideoCompressor.FFMPEG, "-version"], capture_output=True, check=True)
            return True
        except (FileNotFoundError, subprocess.CalledProcessError):
            return False

    @staticmethod
    def detect_gpu_encoder(preferred: str = "auto") -> Optional[str]:
        if preferred == "cpu":
            return None
        try:
            r = subprocess.run([VideoCompressor.FFMPEG, "-encoders"],
                               capture_output=True, text=True, timeout=10)
            available = r.stdout + r.stderr
        except Exception:
            available = ""
        candidates = [preferred] if preferred in VideoCompressor.GPU_ENCODERS else ["nvenc", "amf", "qsv"]
        for key in candidates:
            enc = VideoCompressor.GPU_ENCODERS[key]
            if enc["codec"] in available:
                logger.info(f"GPU selecionada: {enc['label']} ({enc['codec']})")
                return key
        logger.info("Nenhuma GPU disponivel. Usando CPU (libx264).")
        return None

    @staticmethod
    def get_duration(path: str) -> Optional[float]:
        try:
            r = subprocess.run(
                [VideoCompressor.FFPROBE, "-v", "error",
                 "-show_entries", "format=duration", "-of", "json", path],
                capture_output=True, text=True, timeout=60
            )
            return float(json.loads(r.stdout)["format"]["duration"])
        except Exception:
            return None

    @staticmethod
    def get_video_metadata(path: str) -> Optional[dict]:
        """
        CORRIGIDO: stream era tratado como dict mas é uma lista.
        Agora acessa corretamente stream[0].
        """
        try:
            r = subprocess.run(
                [VideoCompressor.FFPROBE, "-v", "error",
                 "-select_streams", "v:0",
                 "-show_entries", "stream=width,height:format=duration",
                 "-of", "json", path],
                capture_output=True, text=True, timeout=60
            )
            data    = json.loads(r.stdout)
            streams = data.get("streams") or []
            if not streams:
                return None
            stream = streams[0]   # ← CORREÇÃO: era data.get("streams") tratado como dict
            dur    = float(data.get("format", {}).get("duration", 0) or 0)
            w      = int(stream.get("width") or 0)
            h      = int(stream.get("height") or 0)
            if dur <= 0 or w <= 0 or h <= 0:
                return None
            return {"duration": dur, "width": w, "height": h}
        except Exception as e:
            logger.debug(f"ffprobe metadata falhou: {e}")
            return None

    @classmethod
    def create_thumbnail(cls, input_path: str, output_dir: str = None) -> Optional[str]:
        if not cls.is_available():
            return None
        out_dir    = output_dir or cls.TEMP_DIR
        os.makedirs(out_dir, exist_ok=True)
        thumb_path = os.path.join(out_dir, f"{Path(input_path).stem}_thumb.jpg")
        duration   = cls.get_duration(input_path) or 0
        capture_at = min(max(duration * 0.1, 1.0), 30.0)
        cmd = [cls.FFMPEG, "-y", "-ss", f"{capture_at:.2f}", "-i", input_path,
               "-frames:v", "1", "-vf", "scale=320:-2:force_original_aspect_ratio=decrease",
               "-q:v", "5", thumb_path]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            return thumb_path if r.returncode == 0 and os.path.exists(thumb_path) else None
        except Exception:
            return None

    @staticmethod
    def _build_video_args(gpu_key: Optional[str], video_kbps: int) -> list:
        if gpu_key:
            enc = VideoCompressor.GPU_ENCODERS[gpu_key]
            return (enc["extra_before"] +
                    ["-c:v", enc["codec"], enc["preset_flag"], enc["preset_val"],
                     "-b:v", f"{video_kbps}k",
                     "-maxrate", f"{video_kbps * 2}k",
                     "-bufsize", f"{video_kbps * 4}k"])
        return ["-c:v", "libx264", "-preset", "veryfast", "-threads", "0",
                "-b:v", f"{video_kbps}k",
                "-maxrate", f"{video_kbps * 2}k",
                "-bufsize", f"{video_kbps * 4}k"]

    @staticmethod
    def _run_ffmpeg(cmd: list, duration_secs: float = None) -> bool:
        import re
        try:
            proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                    text=True, encoding="utf-8", errors="replace")
            last_log   = time.time()
            last_pct   = -1
            err_lines  = []
            speed_re   = re.compile(
                r"frame=\s*(\d+).*?fps=\s*([\d.]+).*?time=([\d:.]+).*?speed=\s*([\d.]+)x"
            )
            for line in proc.stderr:
                line = line.rstrip()
                err_lines.append(line)
                if len(err_lines) > 50:
                    err_lines.pop(0)
                m = speed_re.search(line)
                if m:
                    ts, speed = m.group(3), m.group(4)
                    now = time.time()
                    pct = 0
                    eta_str = ""
                    if duration_secs:
                        parts = ts.split(":")
                        try:
                            elapsed = int(parts[0])*3600 + int(parts[1])*60 + float(parts[2])
                            pct = int((elapsed / duration_secs) * 100)
                            remaining = (duration_secs - elapsed) / max(float(speed), 0.01)
                            mm, ss = divmod(int(remaining), 60)
                            eta_str = f" | ETA: {mm}m{ss:02d}s"
                        except Exception:
                            pass

                    # Loga a cada 10% de progresso OU a cada 30s
                    if pct >= last_pct + 10 or (now - last_log) >= 30:
                        bar = format_bar(pct, 100)
                        logger.info(f"FFmpeg: {bar} {speed}x{eta_str}")
                        last_log = now
                        last_pct = pct

            proc.wait(timeout=10_800)
            if proc.returncode != 0:
                logger.error("FFmpeg erro:\n" + "\n".join(err_lines[-20:]))
                return False
            return True
        except subprocess.TimeoutExpired:
            proc.kill()
            logger.error("Timeout na compressao (>3h).")
        except Exception as e:
            logger.error(f"Erro no FFmpeg: {e}")
        return False

    @classmethod
    def compress(cls, input_path: str, target_mb: float = 1900,
                 output_dir: str = None, encoder: str = "auto") -> Optional[str]:
        if not cls.is_available():
            logger.error("FFmpeg nao encontrado.")
            return None

        os.makedirs(cls.TEMP_DIR, exist_ok=True)
        out_dir     = output_dir or cls.TEMP_DIR
        output_path = os.path.join(out_dir, f"{Path(input_path).stem}_compressed.mp4")
        size_mb     = os.path.getsize(input_path) / (1024 ** 2)

        logger.info(f"Compressao: {size_mb:.0f} MB → alvo {target_mb:.0f} MB")

        gpu_key  = cls.detect_gpu_encoder(encoder)
        duration = cls.get_duration(input_path)

        if duration and duration > 0:
            target_bits = target_mb * 8 * (1024 ** 2)
            video_kbps  = max(400, int(((target_bits / duration) - 128_000) / 1000))
            logger.info(f"Duracao: {duration:.0f}s | Bitrate: {video_kbps} kbps")
        else:
            video_kbps = 1500
            logger.warning("Duracao desconhecida. Bitrate padrao: 1500 kbps")

        cmd = ([cls.FFMPEG, "-y", "-i", input_path]
               + cls._build_video_args(gpu_key, video_kbps)
               + ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", output_path])
        success = cls._run_ffmpeg(cmd, duration_secs=duration)

        if not success and gpu_key:
            logger.warning("GPU falhou. Tentando CPU...")
            cmd = ([cls.FFMPEG, "-y", "-i", input_path]
                   + cls._build_video_args(None, video_kbps)
                   + ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", output_path])
            success = cls._run_ffmpeg(cmd, duration_secs=duration)

        if not success:
            return None

        out_mb = os.path.getsize(output_path) / (1024 ** 2)
        logger.info(f"Compressao concluida: {out_mb:.0f} MB")

        if out_mb >= target_mb:
            logger.warning("Ainda acima do limite. Compressao agressiva (720p)...")
            return cls._compress_aggressive(output_path, out_dir, target_mb, gpu_key)

        return output_path

    @classmethod
    def _compress_aggressive(cls, input_path: str, out_dir: str,
                              target_mb: float, gpu_key=None) -> Optional[str]:
        stem        = Path(input_path).stem.replace("_compressed", "")
        output_path = os.path.join(out_dir, f"{stem}_compressed_v2.mp4")
        duration    = cls.get_duration(input_path)
        if duration and duration > 0:
            target_bits = target_mb * 8 * (1024 ** 2)
            video_kbps  = max(300, int(((target_bits / duration) - 96_000) / 1000))
        else:
            video_kbps = 800
        cmd = ([cls.FFMPEG, "-y", "-i", input_path, "-vf", "scale=1280:-2"]
               + cls._build_video_args(gpu_key, video_kbps)
               + ["-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", output_path])
        if cls._run_ffmpeg(cmd, duration_secs=duration):
            out_mb = os.path.getsize(output_path) / (1024 ** 2)
            logger.info(f"Compressao agressiva: {out_mb:.0f} MB")
            return output_path
        return None


# ─────────────────────────────────────────────
# CLIENTE TELEGRAM
# ─────────────────────────────────────────────
class TelegramMTProtoBot:
    SUPPORTED_IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
    SUPPORTED_VIDEOS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv", ".m4v"}
    MAX_VIDEO_BYTES  = 2_000 * 1024 * 1024
    MAX_PHOTO_BYTES  = 10 * 1024 * 1024

    def __init__(self, token, chat_id, api_id, api_hash,
                 session_name="telegram_uploader", upload_workers=4):
        self.token          = token
        self.chat_id        = self._norm(chat_id)
        self.api_id         = int(str(api_id).strip())
        self.api_hash       = str(api_hash).strip()
        self.upload_workers = upload_workers
        self._connected     = False
        self.client         = TelegramClient(session_name, self.api_id, self.api_hash)

    @staticmethod
    def _norm(chat_id):
        try:
            return int(str(chat_id))
        except ValueError:
            return str(chat_id)

    def check_connection(self) -> bool:
        try:
            self.client.start(bot_token=self.token)
            me = self.client.get_me()
            logger.info(f"Bot conectado: @{getattr(me, 'username', '?')}")
            if has_cryptg():
                logger.info("cryptg ativo — upload acelerado (C nativo)")
            else:
                logger.warning("cryptg NAO instalado. Execute: pipenv install cryptg")
            logger.info(f"Upload workers: {self.upload_workers} conexoes paralelas")
            self._connected = True
            return True
        except Exception as e:
            logger.error(f"Sem conexao MTProto: {e}")
            return False

    def send_message(self, text: str) -> bool:
        try:
            self.client.send_message(self.chat_id, text)
            return True
        except Exception as e:
            logger.error(f"Erro mensagem: {e}")
            return False

    def send_photo(self, path: str, caption: str = "") -> bool:
        return self._send(path, caption=caption, force_document=False)

    def send_video(self, path: str, caption: str = "",
                   thumb_path: str = None, video_meta: dict = None) -> bool:
        size_mb = os.path.getsize(path) / (1024 ** 2)
        logger.info(f"Enviando video: {os.path.basename(path)} ({size_mb:.0f} MB)")
        return self._send(path, caption=caption, force_document=False,
                          supports_streaming=True, thumb_path=thumb_path, video_meta=video_meta)

    def send_document(self, path: str, caption: str = "") -> bool:
        size_mb = os.path.getsize(path) / (1024 ** 2)
        logger.info(f"Enviando documento: {os.path.basename(path)} ({size_mb:.0f} MB)")
        return self._send(path, caption=caption, force_document=True)

    def _send(self, path, caption, force_document,
              supports_streaming=False, thumb_path=None, video_meta=None) -> bool:
        attributes = None
        if video_meta and not force_document:
            attributes = [DocumentAttributeVideo(
                duration=max(1, int(round(video_meta["duration"]))),
                w=int(video_meta["width"]),
                h=int(video_meta["height"]),
                supports_streaming=supports_streaming,
            )]

        total_bytes = max(os.path.getsize(path), 1)
        basename    = os.path.basename(path)

        # Estado do progresso — atualiza a cada 10% ou 60 segundos
        prog = {"last_pct": -1, "last_time": time.time(), "start_time": time.time()}

        def progress_callback(sent: int, total: int):
            now   = time.time()
            total = total or total_bytes
            pct   = int((max(sent, 0) / max(total, 1)) * 100)
            # Só loga se avançou >= 10% ou passaram >= 60s
            if pct < prog["last_pct"] + 10 and (now - prog["last_time"]) < 60:
                return
            elapsed = max(now - prog["start_time"], 0.001)
            speed   = sent / elapsed / (1024 * 1024)  # MB/s
            bar     = format_bar(sent, total)
            logger.info(
                f"Upload {basename}: {bar} "
                f"({sent/(1024**2):.0f}/{total/(1024**2):.0f} MB | {speed:.1f} MB/s)"
            )
            prog["last_pct"]  = pct
            prog["last_time"] = now

        for attempt in range(1, 4):
            try:
                prog["start_time"] = time.time()
                prog["last_pct"]   = -1
                self.client.send_file(
                    self.chat_id,
                    file=path,
                    caption=caption[:1024],
                    force_document=force_document,
                    supports_streaming=supports_streaming,
                    thumb=thumb_path,
                    attributes=attributes,
                    progress_callback=progress_callback,
                    workers=self.upload_workers,
                )
                elapsed = time.time() - prog["start_time"]
                speed   = total_bytes / max(elapsed, 0.001) / (1024 * 1024)
                logger.info(
                    f"Upload concluido: {basename} "
                    f"{format_bar(total_bytes, total_bytes)} "
                    f"| media {speed:.1f} MB/s"
                )
                return True

            except FloodWaitError as e:
                logger.warning(f"FloodWait: aguardando {e.seconds}s...")
                time.sleep(e.seconds + 5)
            except RPCError as e:
                logger.error(f"Erro RPC '{basename}': {e}")
                if attempt < 3:
                    time.sleep(15 * attempt)
            except Exception as e:
                logger.error(f"Falha '{basename}': {e}")
                if attempt < 3:
                    time.sleep(15 * attempt)

        return False

    def file_type(self, path: str) -> str:
        ext = Path(path).suffix.lower()
        if ext in self.SUPPORTED_IMAGES: return "image"
        if ext in self.SUPPORTED_VIDEOS: return "video"
        return "unknown"

    def close(self):
        if self._connected:
            try:
                self.client.disconnect()
            except Exception:
                pass


# ─────────────────────────────────────────────
# MOTOR DE UPLOAD
# ─────────────────────────────────────────────
class MediaUploader:
    def __init__(self, cfg: dict):
        self.bot = TelegramMTProtoBot(
            token=cfg["bot_token"],
            chat_id=cfg["chat_id"],
            api_id=cfg["telegram_api_id"],
            api_hash=cfg["telegram_api_hash"],
            session_name=cfg.get("telegram_session_name", "telegram_uploader"),
            upload_workers=int(cfg.get("upload_workers", 4)),
        )
        self.db      = SentFilesDB(cfg.get("db_file", "sent_files.db"))
        self.checker = FileReadinessChecker(
            stable_secs=float(cfg.get("file_stable_seconds", 10)),
            checks=int(cfg.get("file_stable_checks", 3)),
        )
        self.delay     = float(cfg.get("delay_between_uploads", 1))
        self.max_mb    = float(cfg.get("max_file_size_mb", 2000))
        self.target_mb = float(cfg.get("target_size_mb", 1900))
        self.encoder   = cfg.get("encoder", "auto")

    def upload_folder(self, folder_path: str, relative_name: str = None):
        name    = relative_name or os.path.basename(folder_path)
        files   = self._list_media(folder_path)
        # Filtra já enviados AQUI, logo antes de enviar
        pending = [f for f in files if not self.db.is_sent(f)]

        if not pending:
            logger.info(f"Pasta '{name}': todos ja enviados, pulando.")
            return

        n_done = len(files) - len(pending)
        logger.info(
            f"=== Pasta '{name}' | {len(pending)} pendente(s)"
            + (f" | {n_done} ja enviado(s)" if n_done else "")
            + " ==="
        )
        self.bot.send_message(
            f"📁 Enviando: {name}\n"
            f"📊 {len(pending)} arquivo(s)"
            + (f" ({n_done} ja enviado(s))" if n_done else "")
        )
        time.sleep(self.delay)

        for fp in pending:
            # Verifica novamente logo antes de enviar (pode ter sido enviado
            # por outra pasta se arquivo estiver em mais de um lugar)
            if self.db.is_sent(fp):
                logger.debug(f"Ja enviado (verificacao dupla): {os.path.basename(fp)}")
                continue
            self.upload_file(fp)
            time.sleep(self.delay)

        logger.info(f"=== Pasta '{name}' concluida ===")
        self.bot.send_message(f"✅ Concluida: {name}")

    def upload_file(self, path: str) -> bool:
        if self.db.is_sent(path):
            logger.debug(f"Ja enviado: {os.path.basename(path)}")
            return True

        ftype = self.bot.file_type(path)
        if ftype == "unknown":
            return False

        logger.info(f"Verificando integridade: {os.path.basename(path)}")
        if not self.checker.wait_until_ready(path, max_wait_minutes=120):
            logger.error(f"Arquivo nunca ficou pronto: {os.path.basename(path)}")
            return False

        logger.info(f"Enviando {ftype}: {os.path.basename(path)}")
        success = (self._send_image(path, os.path.basename(path))
                   if ftype == "image"
                   else self._send_video(path, os.path.basename(path)))

        if success:
            self.db.mark_sent(path)
            logger.info(f"Enviado: {os.path.basename(path)}")
        else:
            logger.error(f"Falha: {os.path.basename(path)}")
        return success

    def _send_image(self, path: str, caption: str) -> bool:
        if os.path.getsize(path) > self.bot.MAX_PHOTO_BYTES:
            return self.bot.send_document(path, caption=caption)
        return self.bot.send_photo(path, caption=caption)

    def _send_video(self, path: str, caption: str) -> bool:
        size_mb     = os.path.getsize(path) / (1024 ** 2)
        actual_path = path
        temp_file   = None
        thumb_file  = None

        if size_mb >= self.max_mb:
            logger.warning(f"Grande: {size_mb:.0f} MB >= {self.max_mb:.0f} MB. Comprimindo...")
            compressed = VideoCompressor.compress(
                path, target_mb=self.target_mb, encoder=self.encoder
            )
            if compressed:
                actual_path = compressed
                temp_file   = compressed
            else:
                logger.error(f"Compressao falhou: {os.path.basename(path)}")
                return False

        final_mb = os.path.getsize(actual_path) / (1024 ** 2)
        if final_mb >= self.max_mb:
            logger.error(f"Ainda grande apos compressao: {final_mb:.0f} MB. Nao enviado.")
            return False

        video_meta = VideoCompressor.get_video_metadata(actual_path)
        thumb_file = VideoCompressor.create_thumbnail(actual_path, VideoCompressor.TEMP_DIR)

        result = self.bot.send_video(actual_path, caption=caption,
                                     thumb_path=thumb_file, video_meta=video_meta)
        if not result:
            logger.info("send_video falhou. Tentando send_document...")
            result = self.bot.send_document(actual_path, caption=caption)

        for tmp in (temp_file, thumb_file):
            if tmp and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except Exception:
                    pass
        return result

    def _list_media(self, folder: str) -> List[str]:
        supported = self.bot.SUPPORTED_IMAGES | self.bot.SUPPORTED_VIDEOS
        files = []
        try:
            for entry in sorted(os.scandir(folder), key=lambda e: e.name.lower()):
                if entry.is_file() and Path(entry.name).suffix.lower() in supported:
                    if entry.stat().st_size == 0:
                        logger.warning(f"Vazio, ignorado: {entry.name}")
                        continue
                    files.append(entry.path)
        except PermissionError as e:
            logger.error(f"Sem permissao: {folder}: {e}")
        return files


# ─────────────────────────────────────────────
# WATCHDOG
# ─────────────────────────────────────────────
class FolderTracker:
    def __init__(self, uploader: MediaUploader, watch_root: str,
                 idle_secs: float = 0, stable_secs: float = 10):
        self.uploader    = uploader
        self.watch_root  = os.path.abspath(watch_root)
        self.idle_secs   = idle_secs
        self.stable_secs = stable_secs
        self._lock       = Lock()
        self._pending    = {}

    def notify(self, path: str):
        folder = os.path.dirname(path)
        with self._lock:
            self._pending[folder] = time.time()

    def tick(self):
        now   = time.time()
        ready = []
        with self._lock:
            for folder, ts in list(self._pending.items()):
                if now - ts >= self.idle_secs:
                    if self._files_stable(folder):
                        ready.append(folder)
                        del self._pending[folder]
                    else:
                        self._pending[folder] = now
        for folder in ready:
            if not os.path.isdir(folder):
                continue
            rel = os.path.relpath(folder, self.watch_root)
            if rel == ".":
                rel = os.path.basename(folder)
            logger.info(f"Pasta pronta: '{rel}'")
            self.uploader.upload_folder(folder, relative_name=rel)

    def _files_stable(self, folder: str) -> bool:
        supported = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS
        cutoff    = time.time() - self.stable_secs
        try:
            for entry in os.scandir(folder):
                if entry.is_file() and Path(entry.name).suffix.lower() in supported:
                    st = entry.stat()
                    if st.st_size == 0 or st.st_mtime > cutoff:
                        return False
        except OSError:
            pass
        return True


class FolderEventHandler(FileSystemEventHandler):
    SUPPORTED = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS

    def __init__(self, tracker: FolderTracker):
        super().__init__()
        self.tracker = tracker

    def on_created(self, event):
        if not event.is_directory:
            self._handle(event.src_path)

    def on_moved(self, event):
        if not event.is_directory:
            self._handle(event.dest_path)

    def on_modified(self, event):
        if not event.is_directory:
            self._handle(event.src_path)

    def _handle(self, path: str):
        if Path(path).suffix.lower() in self.SUPPORTED:
            self.tracker.notify(path)


# ─────────────────────────────────────────────
# VARREDURA INICIAL
# ─────────────────────────────────────────────
def initial_scan(uploader: MediaUploader, watch_folder: str, tracker: FolderTracker):
    logger.info("Iniciando varredura inicial...")
    supported = TelegramMTProtoBot.SUPPORTED_IMAGES | TelegramMTProtoBot.SUPPORTED_VIDEOS
    total = skipped = 0

    for root, dirs, files in os.walk(watch_folder):
        dirs.sort()
        for fname in sorted(files):
            if Path(fname).suffix.lower() in supported:
                full = os.path.join(root, fname)
                total += 1
                if uploader.db.is_sent(full):
                    skipped += 1
                else:
                    tracker.notify(full)

    pending = total - skipped
    logger.info(
        f"Varredura: {total} encontrado(s) | "
        f"{skipped} ja enviado(s) | {pending} pendente(s)."
    )


# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────
def main():
    logger.info("=" * 60)
    logger.info("  Telegram Media Uploader v3.2")
    logger.info("=" * 60)

    cfg          = load_config("config.json")
    watch_folder = os.path.abspath(cfg["watch_folder"])
    os.makedirs(watch_folder, exist_ok=True)

    logger.info(f"Pasta monitorada: {watch_folder}")
    logger.info(f"Chat ID         : {cfg['chat_id']}")

    uploader = MediaUploader(cfg)

    if not uploader.bot.check_connection():
        logger.error("Sem conexao com Telegram.")
        sys.exit(1)

    # Mostra quantos arquivos já estão no banco — confirma que o histórico foi lido
    n_sent = uploader.db.count()
    logger.info(f"Banco de dados: {n_sent} arquivo(s) ja registrado(s). Upload retoma de onde parou.")

    tracker = FolderTracker(
        uploader=uploader,
        watch_root=watch_folder,
        idle_secs=float(cfg.get("folder_idle_seconds", 0)),
        stable_secs=float(cfg.get("file_stable_seconds", 10)),
    )

    Thread(target=initial_scan, args=(uploader, watch_folder, tracker), daemon=True).start()

    handler  = FolderEventHandler(tracker)
    observer = Observer()
    observer.schedule(handler, watch_folder, recursive=True)
    observer.start()

    logger.info("Monitoramento ativo. Ctrl+C para sair.")

    try:
        while True:
            tracker.tick()
            time.sleep(1)
            if not observer.is_alive():
                logger.warning("Observer parou. Reiniciando...")
                observer.start()
    except KeyboardInterrupt:
        logger.info("Encerrando...")
    finally:
        observer.stop()
        observer.join()
        uploader.bot.close()
        logger.info("Encerrado.")


if __name__ == "__main__":
    main()