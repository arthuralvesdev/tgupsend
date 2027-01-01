"""Lightweight bilingual (pt_BR / en) translation catalog for tgupsend."""

from __future__ import annotations

from typing import Dict, Tuple

SUPPORTED_LANGUAGES = ("pt_BR", "en")
DEFAULT_LANGUAGE = "pt_BR"

_current_language: str = DEFAULT_LANGUAGE


def get_language() -> str:
    """Return the active UI language code ('pt_BR' or 'en')."""
    return _current_language


def set_language(language: str | None) -> str:
    """Set the active UI language code, falling back to DEFAULT_LANGUAGE if invalid."""
    global _current_language
    _current_language = language if language in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE
    return _current_language


STRINGS: Dict[str, Dict[str, str]] = {
    # Common / shared
    "common.ok": {"pt_BR": "OK", "en": "OK"},
    "common.unknown": {"pt_BR": "desconhecido", "en": "unknown"},
    "common.not_recorded": {"pt_BR": "Não registrado", "en": "Not recorded"},
    "common.previous": {"pt_BR": "Anterior", "en": "Previous"},
    "common.next": {"pt_BR": "Próxima", "en": "Next"},
    "common.refresh": {"pt_BR": "Atualizar", "en": "Refresh"},
    "common.available": {"pt_BR": "Disponível", "en": "Available"},
    "common.unavailable": {"pt_BR": "Indisponível", "en": "Unavailable"},

    # Languages & Themes
    "lang.pt_BR": {"pt_BR": "Português (Brasil)", "en": "Português (Brasil)"},
    "lang.en": {"pt_BR": "English", "en": "English"},
    "theme.light": {"pt_BR": "Claro", "en": "Light"},
    "theme.dark": {"pt_BR": "Escuro", "en": "Dark"},
    "theme.dark_oled": {"pt_BR": "Escuro OLED", "en": "Dark OLED"},
    "upload_order.priority": {"pt_BR": "Prioridade", "en": "Priority"},
    "upload_order.folder": {"pt_BR": "Sequencial por pasta", "en": "Sequential by folder"},
    "upload_order.productive": {"pt_BR": "Produtiva", "en": "Productive"},

    # States & Connections
    "state.idle": {"pt_BR": "ocioso", "en": "idle"},
    "state.running": {"pt_BR": "em execução", "en": "running"},
    "state.paused": {"pt_BR": "pausado", "en": "paused"},
    "state.stopped": {"pt_BR": "parado", "en": "stopped"},
    "state.waiting": {"pt_BR": "aguardando", "en": "waiting"},
    "state.validating": {"pt_BR": "validando", "en": "validating"},
    "state.compressing": {"pt_BR": "comprimindo", "en": "compressing"},
    "state.validating_compression": {"pt_BR": "validando compressão", "en": "validating compression"},
    "state.ready": {"pt_BR": "pronto", "en": "ready"},
    "state.transferring": {"pt_BR": "transferindo", "en": "transferring"},
    "state.uploading": {"pt_BR": "enviando", "en": "uploading"},
    "state.sent": {"pt_BR": "enviado", "en": "sent"},
    "state.cancelled": {"pt_BR": "cancelado", "en": "cancelled"},
    "state.retry": {"pt_BR": "tentar novamente", "en": "retry"},
    "state.recoverable_failure": {"pt_BR": "falha recuperável", "en": "recoverable failure"},
    "state.permanent_failure": {"pt_BR": "falha permanente", "en": "permanent failure"},
    "state.ambiguous": {"pt_BR": "incerto", "en": "ambiguous"},
    "state.partial": {"pt_BR": "parcial", "en": "partial"},
    "state.failed": {"pt_BR": "falhou", "en": "failed"},
    "state.connected": {"pt_BR": "conectado", "en": "connected"},
    "state.disconnected": {"pt_BR": "desconectado", "en": "disconnected"},
    "state.connecting": {"pt_BR": "conectando", "en": "connecting"},
    "state.reconnecting": {"pt_BR": "reconectando", "en": "reconnecting"},
    "state.not connected": {"pt_BR": "desconectado", "en": "not connected"},
    "state.watch_root": {"pt_BR": "monitorada", "en": "watch root"},
    "state.scanning": {"pt_BR": "escaneando", "en": "scanning"},
    "state.active": {"pt_BR": "ativo", "en": "active"},
    "state.completed": {"pt_BR": "concluído", "en": "completed"},

    # Tray
    "tray.tooltip": {
        "pt_BR": "tgupsend — Enviador de Mídia para o Telegram",
        "en": "tgupsend — Telegram Media Uploader",
    },
    "tray.open_dashboard": {"pt_BR": "Abrir Painel", "en": "Open Dashboard"},
    "tray.status_idle": {"pt_BR": "Status: Ocioso", "en": "Status: Idle"},
    "tray.status_stopped": {"pt_BR": "Status: Parado", "en": "Status: Stopped"},
    "tray.status_paused": {"pt_BR": "Status: Pausado", "en": "Status: Paused"},
    "tray.status_running": {"pt_BR": "Status: Em execução", "en": "Status: Running"},
    "tray.pause_uploads": {"pt_BR": "Pausar Envios", "en": "Pause Uploads"},
    "tray.resume_uploads": {"pt_BR": "Retomar Envios", "en": "Resume Uploads"},
    "tray.settings": {"pt_BR": "Configurações...", "en": "Settings..."},
    "tray.quit": {"pt_BR": "Sair do tgupsend", "en": "Quit tgupsend"},

    # Worker errors
    "worker.queue_read_error": {
        "pt_BR": "Não foi possível ler a fila. Veja os Logs ao Vivo.",
        "en": "Could not read the queue. See Live Logs.",
    },
    "worker.batch_retry_error": {
        "pt_BR": "Não foi possível reenviar os itens. Verifique o perfil e os Logs ao Vivo.",
        "en": "Could not retry jobs. Check profile ownership and Live Logs.",
    },
    "worker.stop_before_clear_history": {
        "pt_BR": "Pare o monitoramento antes de limpar o histórico",
        "en": "Stop monitoring before clearing history",
    },
    "worker.history_error": {
        "pt_BR": "Não foi possível ler ou atualizar o histórico. Veja os Logs ao Vivo.",
        "en": "Could not read or update history. See Live Logs.",
    },
    "worker.recovery_read_error": {
        "pt_BR": "Não foi possível ler a Central de Erros. Consulte os logs.",
        "en": "Could not read the Error Center. See Live Logs.",
    },
    "worker.recovery_detail_error": {
        "pt_BR": "Não foi possível ler os detalhes armazenados.",
        "en": "Could not read stored details.",
    },
    "worker.recovery_action_error": {
        "pt_BR": "Não foi possível registrar a ação. Consulte os logs.",
        "en": "Could not record the action. See Live Logs.",
    },

    # Health Panel
    "health.row.connection": {"pt_BR": "Conexão", "en": "Connection"},
    "health.row.state": {"pt_BR": "Estado", "en": "State"},
    "health.row.flood_wait_seconds": {"pt_BR": "Limite de taxa do Telegram", "en": "Telegram rate limit"},
    "health.row.next_retry_seconds": {"pt_BR": "Próxima tentativa", "en": "Next retry"},
    "health.row.monitor_folders": {"pt_BR": "Pastas monitoradas", "en": "Monitor folders"},
    "health.row.disk_available": {"pt_BR": "Espaço livre no disco", "en": "Free space on working drive"},
    "health.row.ffmpeg": {"pt_BR": "FFmpeg", "en": "FFmpeg"},
    "health.row.ffprobe": {"pt_BR": "FFprobe", "en": "FFprobe"},
    "health.row.nvenc_listed": {"pt_BR": "Suporte a NVENC listado", "en": "NVENC capability listed"},
    "health.row.nvenc_functional": {"pt_BR": "NVENC funcional", "en": "NVENC functional"},
    "health.row.checked_at": {"pt_BR": "Verificado em (UTC)", "en": "Checked at (UTC)"},
    "health.export_json": {"pt_BR": "Exportar JSON sem dados sensíveis", "en": "Export privacy-safe JSON"},
    "health.export_dialog_title": {"pt_BR": "Exportar diagnóstico de saúde", "en": "Export health diagnostics"},
    "health.export_dialog_filter": {"pt_BR": "Arquivos JSON (*.json)", "en": "JSON files (*.json)"},
    "health.export_failed_title": {"pt_BR": "Relatório não salvo", "en": "Report not saved"},
    "health.export_failed_body": {
        "pt_BR": "Verifique as permissões de escrita e o espaço em disco.",
        "en": "Check write permissions and available disk space.",
    },
    "health.folders_value": {
        "pt_BR": "{available} disponíveis / {configured} configuradas",
        "en": "{available} available / {configured} configured",
    },
    "health.folders_unavailable_suffix": {
        "pt_BR": " · {count} indisponíveis (passe o mouse)",
        "en": " · {count} unavailable (hover for paths)",
    },
    "health.flood_remaining": {"pt_BR": "{seconds} s restantes", "en": "{seconds} s remaining"},
    "health.flood_none": {"pt_BR": "Sem limite ativo", "en": "No active rate limit"},
    "health.retry_in": {"pt_BR": "Em {seconds} s", "en": "In {seconds} s"},
    "health.retry_due": {
        "pt_BR": "Pronta agora (sujeita ao monitoramento e conexão)",
        "en": "Due now (subject to monitoring and connection)",
    },

    # History Panel
    "history.search_placeholder": {
        "pt_BR": "Buscar nome do arquivo ou caminho",
        "en": "Search filename or path",
    },
    "history.folder_placeholder": {"pt_BR": "Caminho da pasta", "en": "Folder path"},
    "history.from_date_special": {"pt_BR": "Data inicial", "en": "From date"},
    "history.from_date_a11y": {"pt_BR": "Data inicial do histórico", "en": "History start date"},
    "history.to_date_special": {"pt_BR": "Data final", "en": "To date"},
    "history.to_date_a11y": {"pt_BR": "Data final do histórico", "en": "History end date"},
    "history.col.sent_at": {"pt_BR": "Enviado em", "en": "Sent at"},
    "history.col.file": {"pt_BR": "Arquivo", "en": "File"},
    "history.col.full_path": {"pt_BR": "Caminho Completo", "en": "Full Path"},
    "history.col.status": {"pt_BR": "Status", "en": "Status"},
    "history.col.message": {"pt_BR": "Mensagem", "en": "Message"},
    "history.clear_button": {"pt_BR": "Limpar Histórico", "en": "Clear History"},
    "history.count_zero": {"pt_BR": "0 registros", "en": "0 records"},
    "history.count_page": {
        "pt_BR": "{total} encontrados / {history_total} no total",
        "en": "{total} matching / {history_total} total",
    },
    "history.open_telegram_tip": {
        "pt_BR": "Abrir mensagem confirmada no Telegram",
        "en": "Open confirmed Telegram message",
    },
    "history.status.legacy": {"pt_BR": "legado", "en": "legacy"},
    "history.status.confirmed": {"pt_BR": "confirmado", "en": "confirmed"},
    "history.status.unmatched": {"pt_BR": "sem recibo correspondente", "en": "no matching receipt"},

    # Recovery Panel (Central de Erros / Error Center)
    "recovery.title": {"pt_BR": "Central de Erros", "en": "Error Center"},
    "recovery.summary": {
        "pt_BR": "Central de Erros · {count} arquivo(s)",
        "en": "Error Center · {count} file(s)",
    },
    "recovery.category_a11y": {"pt_BR": "Categoria da falha", "en": "Failure category"},
    "recovery.all_categories": {"pt_BR": "Todas as categorias", "en": "All categories"},
    "recovery.all_categories_count": {
        "pt_BR": "Todas as categorias ({count})",
        "en": "All categories ({count})",
    },
    "recovery.include_archive": {"pt_BR": "Incluir histórico", "en": "Include history"},
    "recovery.select_page": {"pt_BR": "Selecionar página", "en": "Select page"},
    "recovery.col.file": {"pt_BR": "Arquivo", "en": "File"},
    "recovery.col.folder": {"pt_BR": "Pasta", "en": "Folder"},
    "recovery.col.stage": {"pt_BR": "Etapa", "en": "Stage"},
    "recovery.col.category": {"pt_BR": "Categoria", "en": "Category"},
    "recovery.col.failed_at": {"pt_BR": "Falha em", "en": "Failed at"},
    "recovery.col.status": {"pt_BR": "Status", "en": "Status"},
    "recovery.detail_a11y": {"pt_BR": "Detalhes e histórico da falha", "en": "Failure details and history"},
    "recovery.detail_placeholder": {
        "pt_BR": "Selecione um arquivo para ver diagnóstico, histórico e logs.",
        "en": "Select a file to view diagnosis, history, and logs.",
    },
    "recovery.copy_details": {"pt_BR": "Copiar detalhes", "en": "Copy details"},
    "recovery.action.retry": {"pt_BR": "Tentar novamente", "en": "Retry"},
    "recovery.action.reencode": {"pt_BR": "Reencodar", "en": "Re-encode"},
    "recovery.action.reprocess": {"pt_BR": "Reprocessar", "en": "Reprocess"},
    "recovery.action.ignore": {"pt_BR": "Ignorar", "en": "Ignore"},
    "recovery.action.reconcile": {"pt_BR": "Verificar entrega", "en": "Verify delivery"},
    "recovery.stage.scan": {"pt_BR": "Scan", "en": "Scan"},
    "recovery.stage.validation": {"pt_BR": "Validação", "en": "Validation"},
    "recovery.stage.encoding": {"pt_BR": "Encoding", "en": "Encoding"},
    "recovery.stage.upload": {"pt_BR": "Envio", "en": "Upload"},
    "recovery.stage.unrecorded": {"pt_BR": "Não registrada", "en": "Not recorded"},
    "recovery.stage.unrecorded_long": {"pt_BR": "Etapa não registrada", "en": "Stage not recorded"},
    "recovery.status.retry": {"pt_BR": "Nova tentativa", "en": "Retry"},
    "recovery.status.recoverable_failure": {"pt_BR": "Intervenção necessária", "en": "Action required"},
    "recovery.status.permanent_failure": {"pt_BR": "Falha permanente", "en": "Permanent failure"},
    "recovery.status.ambiguous": {"pt_BR": "Entrega incerta", "en": "Uncertain delivery"},
    "recovery.status.cancelled": {"pt_BR": "Encerrado", "en": "Closed"},
    "recovery.status.sent": {"pt_BR": "Enviado", "en": "Sent"},
    "recovery.status.waiting": {"pt_BR": "Na fila", "en": "Queued"},
    "recovery.event.failure": {"pt_BR": "Falha", "en": "Failure"},
    "recovery.event.retry": {"pt_BR": "Nova tentativa", "en": "Retry"},
    "recovery.event.reencode": {"pt_BR": "Reencodar", "en": "Re-encode"},
    "recovery.event.reprocess": {"pt_BR": "Reprocessar", "en": "Reprocess"},
    "recovery.event.ignore": {"pt_BR": "Ignorado", "en": "Ignored"},
    "recovery.event.resolved": {"pt_BR": "Resolvido no scan", "en": "Resolved on scan"},
    "recovery.event.sent": {"pt_BR": "Enviado", "en": "Sent"},
    "recovery.event.reconcile": {"pt_BR": "Verificação", "en": "Verification"},
    "recovery.event.skipped": {"pt_BR": "Ação não aplicada", "en": "Action skipped"},
    "recovery.page_range": {"pt_BR": "{lo}–{hi} de {total}", "en": "{lo}–{hi} of {total}"},
    "recovery.eligible_tooltip": {
        "pt_BR": "{eligible} de {total} selecionado(s) compatíveis",
        "en": "{eligible} of {total} selected compatible",
    },
    "recovery.detail.operation": {
        "pt_BR": "Operação: {id} · Tentativas: {attempts}",
        "en": "Operation: {id} · Attempts: {attempts}",
    },
    "recovery.detail.type_unrecorded": {"pt_BR": "Tipo não registrado", "en": "Type not recorded"},
    "recovery.detail.no_receipt": {"pt_BR": "Não há recibo confirmado.", "en": "No confirmed receipt."},
    "recovery.detail.suggestion": {"pt_BR": "\nSugestão: {advice}", "en": "\nSuggestion: {advice}"},
    "recovery.detail.next_attempt": {
        "pt_BR": "Próxima tentativa: {stamp}",
        "en": "Next attempt: {stamp}",
    },
    "recovery.detail.committed_parts": {
        "pt_BR": "Partes confirmadas: {parts}. O manifesto não pode ser descartado.",
        "en": "Confirmed parts: {parts}. The manifest cannot be discarded.",
    },
    "recovery.detail.history_header": {
        "pt_BR": "\nHistórico de falhas e ações:",
        "en": "\nFailure and action history:",
    },
    "recovery.detail.history_line": {
        "pt_BR": "{stamp} · tentativa {attempt} · {event} · {stage} · {error_type} · {message}",
        "en": "{stamp} · attempt {attempt} · {event} · {stage} · {error_type} · {message}",
    },
    "recovery.detail.no_history": {
        "pt_BR": "Nenhum evento histórico disponível.",
        "en": "No historical events available.",
    },
    "recovery.detail.logs_header": {
        "pt_BR": "\nLogs correlacionados disponíveis:",
        "en": "\nAvailable correlated logs:",
    },
    "recovery.detail.no_logs": {
        "pt_BR": "Nenhuma entrada encontrada nos logs retidos.",
        "en": "No entries found in retained logs.",
    },
    "recovery.ignore_title": {"pt_BR": "Ignorar arquivos", "en": "Ignore files"},
    "recovery.ignore_prompt": {
        "pt_BR": "Ignorar as falhas compatíveis sem apagar os originais?",
        "en": "Ignore compatible failures without deleting the original files?",
    },
    "recovery.reconcile_title": {"pt_BR": "Verificar entrega", "en": "Verify delivery"},
    "recovery.reconcile_prompt": {
        "pt_BR": "ID da mensagem (opcional):",
        "en": "Message ID (optional):",
    },
    "recovery.invalid_id_title": {"pt_BR": "ID inválido", "en": "Invalid ID"},
    "recovery.invalid_id_message": {
        "pt_BR": "Informe um ID positivo de mensagem do Telegram.",
        "en": "Enter a positive Telegram message ID.",
    },
    "recovery.action_recorded": {
        "pt_BR": "Ação registrada para {applied} de {requested} arquivo(s).",
        "en": "Action recorded for {applied} of {requested} file(s).",
    },

    # Settings Dialog
    "settings.window_title": {"pt_BR": "tgupsend — Configurações", "en": "tgupsend — Settings"},
    "settings.heading": {"pt_BR": "Configurações", "en": "Settings & Configuration"},
    "settings.caption": {
        "pt_BR": "Configure o Telegram MTProto, FFmpeg e as regras de envio.",
        "en": "Configure Telegram MTProto, FFmpeg, and upload policy.",
    },
    "settings.back_to_queue": {"pt_BR": "←  Voltar para a Fila", "en": "←  Back to Queue"},
    "settings.discard": {"pt_BR": "Descartar", "en": "Discard"},
    "settings.save": {"pt_BR": "Salvar Configurações", "en": "Save Configuration"},
    "settings.appearance.title": {"pt_BR": "Aparência e Idioma", "en": "Appearance & Language"},
    "settings.appearance.subtitle": {
        "pt_BR": "As alterações de tema e idioma são aplicadas na hora e salvas neste perfil.",
        "en": "Theme and language changes apply immediately and are saved to this profile.",
    },
    "settings.appearance.theme": {"pt_BR": "Tema:", "en": "Theme:"},
    "settings.appearance.language": {"pt_BR": "Idioma:", "en": "Language:"},
    "settings.telegram.title": {"pt_BR": "Sessão Telegram MTProto", "en": "Telegram MTProto Session"},
    "settings.telegram.subtitle": {
        "pt_BR": "Credenciais do bot e destino padrão de envio.",
        "en": "Bot credentials and default upload destination.",
    },
    "settings.performance.title": {
        "pt_BR": "Compressão de Vídeo (FFmpeg)",
        "en": "Video Compression (FFmpeg)",
    },
    "settings.performance.subtitle": {
        "pt_BR": "Regras de transcodificação aplicadas antes do envio.",
        "en": "Transcoding rules applied before upload.",
    },
    "settings.upload.title": {
        "pt_BR": "Política de Envio e Tentativas",
        "en": "Upload & Retry Policy",
    },
    "settings.upload.subtitle": {
        "pt_BR": "Ordem de envio e estabilidade dos arquivos de origem.",
        "en": "Upload order and source file stability.",
    },
    "settings.storage.title": {"pt_BR": "Dados e Manutenção", "en": "Data & Maintenance"},
    "settings.storage.subtitle": {
        "pt_BR": "Pastas monitoradas, armazenamento local e comportamento na bandeja.",
        "en": "Watched folders, local storage, and tray behavior.",
    },
    "settings.show": {"pt_BR": "Mostrar", "en": "Show"},
    "settings.hide": {"pt_BR": "Ocultar", "en": "Hide"},
    "settings.bot_token": {"pt_BR": "TOKEN DO BOT", "en": "BOT TOKEN"},
    "settings.chat_id": {"pt_BR": "CHAT / CANAL PADRÃO", "en": "DEFAULT CHAT / CHANNEL"},
    "settings.topic_id": {"pt_BR": "TOPIC ID DO FÓRUM (OPCIONAL)", "en": "FORUM TOPIC ID (OPTIONAL)"},
    "settings.topic_id_placeholder": {"pt_BR": "Ex.: 42 (vazio = geral)", "en": "e.g. 42 (blank = general)"},
    "settings.folder_routes": {"pt_BR": "Rotas por Pasta:", "en": "Folder Routes:"},
    "settings.route_col_folder": {"pt_BR": "Pasta", "en": "Folder"},
    "settings.route_col_chat": {"pt_BR": "Chat ID", "en": "Chat ID"},
    "settings.route_col_topic": {"pt_BR": "Topic ID", "en": "Topic ID"},
    "settings.add_route": {"pt_BR": "Adicionar rota", "en": "Add route"},
    "settings.remove_route": {"pt_BR": "Remover rota", "en": "Remove route"},
    "settings.api_id_placeholder": {
        "pt_BR": "API ID numérico de my.telegram.org",
        "en": "Numeric API ID from my.telegram.org",
    },
    "settings.api_hash_placeholder": {
        "pt_BR": "API Hash alfanumérico",
        "en": "Alphanumeric API Hash",
    },
    "settings.session_name": {"pt_BR": "NOME DA SESSÃO", "en": "SESSION NAME"},
    "settings.proxy_row": {"pt_BR": "Proxy:", "en": "Proxy:"},
    "settings.proxy_enabled_chk": {"pt_BR": "Usar proxy SOCKS5 / HTTP para conexão Telegram", "en": "Use SOCKS5 / HTTP proxy for Telegram connection"},
    "settings.proxy_endpoint_row": {"pt_BR": "Servidor Proxy:", "en": "Proxy Server:"},
    "settings.proxy_host_placeholder": {"pt_BR": "127.0.0.1 ou proxy.exemplo.com", "en": "127.0.0.1 or proxy.example.com"},
    "settings.proxy_auth_row": {"pt_BR": "Autenticação Proxy:", "en": "Proxy Auth:"},
    "settings.proxy_user_placeholder": {"pt_BR": "Usuário (opcional)", "en": "Username (optional)"},
    "settings.proxy_pass_placeholder": {"pt_BR": "Senha (opcional)", "en": "Password (optional)"},
    "settings.test_conn": {"pt_BR": "Testar Conexão com o Telegram", "en": "Test Telegram Connection"},
    "settings.watch_folder_placeholder": {
        "pt_BR": "pasta1; pasta2 (relativas ao arquivo de configuração)",
        "en": "folder1; folder2 (relative to the config file)",
    },
    "settings.add_folder": {"pt_BR": "Adicionar Pasta...", "en": "Add Folder..."},
    "settings.remove_folder": {"pt_BR": "Remover", "en": "Remove"},
    "settings.folder_duplicate": {
        "pt_BR": "Esta pasta já está na lista de monitoramento.",
        "en": "This folder is already in the watch list.",
    },
    "settings.folder_missing": {
        "pt_BR": "A pasta informada não existe ou não é um diretório válido.",
        "en": "The specified folder does not exist or is not a valid directory.",
    },
    "settings.folder_empty": {
        "pt_BR": "Adicione pelo menos uma pasta para monitorar.",
        "en": "Add at least one folder to monitor.",
    },
    "settings.upload_workers": {"pt_BR": "Workers de Upload:", "en": "Upload Workers:"},
    "settings.upload_workers_tip": {
        "pt_BR": "Número de envios/conexões paralelas (1 a 16). Padrão: 4.",
        "en": "Number of parallel upload workers (1 to 16). Default: 4.",
    },
    "settings.caption_template": {"pt_BR": "Modelo de Legenda:", "en": "Caption Template:"},
    "settings.caption_template_placeholder": {
        "pt_BR": "Padrão: 📁 {main_folder} / {filename}",
        "en": "Default: 📁 {main_folder} / {filename}",
    },
    "settings.caption_template_tip": {
        "pt_BR": "Placeholders suportados: {main_folder}, {subfolder}, {filename}, {stem}, {size_mb}, {date}. Vazio usa o padrão.",
        "en": "Supported placeholders: {main_folder}, {subfolder}, {filename}, {stem}, {size_mb}, {date}. Blank uses the default.",
    },
    "settings.group_album_row": {"pt_BR": "Álbuns de Fotos:", "en": "Photo Albums:"},
    "settings.group_album_chk": {
        "pt_BR": "Agrupar até 10 fotos da mesma pasta em álbum",
        "en": "Group up to 10 photos from the same folder into an album",
    },
    "settings.max_upload_kbps": {"pt_BR": "Limite de Banda:", "en": "Bandwidth Limit:"},
    "settings.max_upload_kbps_unlimited": {"pt_BR": "0 (Ilimitado)", "en": "0 (Unlimited)"},
    "settings.max_upload_kbps_tip": {
        "pt_BR": "Limite máximo de upload em KB/s (0 = ilimitado).",
        "en": "Maximum upload speed in KB/s (0 = unlimited).",
    },
    "settings.schedule_row": {"pt_BR": "Agendamento:", "en": "Schedule:"},
    "settings.schedule_enabled_chk": {
        "pt_BR": "Enviar somente na janela de horário",
        "en": "Upload only during scheduled window",
    },
    "settings.schedule_window_row": {"pt_BR": "Janela (HH:MM):", "en": "Window (HH:MM):"},
    "settings.schedule_to": {"pt_BR": "até", "en": "to"},
    "settings.monitored_folders": {"pt_BR": "Pastas Monitoradas:", "en": "Monitored Folders:"},
    "settings.db_file": {"pt_BR": "Banco de Dados SQLite:", "en": "SQLite Database File:"},
    "settings.ignored_placeholder": {
        "pt_BR": "Screens, temp, .git, previews (separadas por vírgula)",
        "en": "Screens, temp, .git, previews (comma-separated)",
    },
    "settings.ignored_folders": {"pt_BR": "Pastas Ignoradas:", "en": "Ignored Folder Names:"},
    "settings.encoder": {"pt_BR": "Codificador de Vídeo:", "en": "Video Encoder:"},
    "settings.max_mb": {
        "pt_BR": "Limite Configurado (Inicia Compressão):",
        "en": "Configured Size Cap (Trigger Compression):",
    },
    "settings.target_mb": {"pt_BR": "Tamanho Alvo da Compressão:", "en": "Compression Target Size:"},
    "settings.split_oversize": {
        "pt_BR": "Dividir em partes reproduzíveis se a compressão não couber",
        "en": "Split into playable parts if compression cannot fit",
    },
    "settings.split_oversize_tip": {
        "pt_BR": "Desativado por padrão; permite enviar múltiplas mensagens para um vídeo grande.",
        "en": "Off by default; allows multiple messages for one oversized video.",
    },
    "settings.oversized_videos": {"pt_BR": "Vídeos Acima do Limite:", "en": "Oversized Videos:"},
    "settings.cap_note": {
        "pt_BR": "Limite efetivo de envio: {cap} MiB (máximo do Telegram: {telegram_cap} MiB). Vídeos acima do limite efetivo são comprimidos; o alvo deve ser menor que o limite.",
        "en": "Effective upload cap: {cap} MiB (Telegram maximum: {telegram_cap} MiB). Videos above the effective cap are compressed; the target must be lower than the cap.",
    },
    "settings.upload_order": {"pt_BR": "Ordem de Envio:", "en": "Upload Order:"},
    "settings.order_help": {
        "pt_BR": "Prioridade: atende à ordem das pastas e às prioridades manuais. Sequencial por pasta: conclui a pasta atual inteira antes de avançar para a próxima, enviando primeiro os arquivos diretos e deixando os de compressão por último na mesma pasta. Produtiva: usa outra pasta quando a preferida precisa esperar. Você pode mudar o modo durante o monitoramento.",
        "en": "Priority: follows folder order and manual priorities. Sequential by folder: finishes the current folder completely before moving to the next, sending direct files first and keeping files that need compression last within the same folder. Productive: uses another folder when the preferred folder has to wait. You can switch modes while monitoring.",
    },
    "settings.delay": {"pt_BR": "Intervalo Entre Envios:", "en": "Delay Between Uploads:"},
    "settings.stable_secs": {
        "pt_BR": "Tempo de Estabilidade do Arquivo:",
        "en": "File Stability Threshold:",
    },
    "settings.stable_checks": {
        "pt_BR": "Verificações de Estabilidade:",
        "en": "File Stability Checks:",
    },
    "settings.idle_secs": {"pt_BR": "Tempo Ocioso da Pasta:", "en": "Folder Idle Duration:"},
    "settings.notifications_chk": {
        "pt_BR": "Ativar notificações na área de trabalho",
        "en": "Enable Desktop Toast Notifications",
    },
    "settings.notifications_row": {"pt_BR": "Notificações:", "en": "Notifications:"},
    "settings.autostart_chk": {
        "pt_BR": "Iniciar automaticamente com o sistema",
        "en": "Start automatically on system login",
    },
    "settings.autostart_row": {"pt_BR": "Inicialização Automática:", "en": "System Autostart:"},
    "settings.start_minimized_chk": {
        "pt_BR": "Iniciar minimizado na bandeja do sistema",
        "en": "Start minimized to system tray",
    },
    "settings.start_minimized_row": {"pt_BR": "Bandeja do Sistema:", "en": "Tray Behavior:"},
    "settings.browse_title": {
        "pt_BR": "Selecionar Pasta para Monitorar",
        "en": "Select Folder to Monitor",
    },
    "settings.invalid_config": {"pt_BR": "Configuração inválida", "en": "Invalid configuration"},
    "settings.invalid_config_title": {"pt_BR": "Configuração Inválida", "en": "Invalid Configuration"},
    "settings.connecting": {"pt_BR": "Conectando...", "en": "Connecting..."},
    "settings.conn_success": {"pt_BR": "Conectado com sucesso.", "en": "Connected successfully."},
    "settings.conn_failed": {"pt_BR": "Falha na conexão.", "en": "Connection failed."},
    "settings.incomplete_title": {"pt_BR": "Configuração Incompleta", "en": "Incomplete Configuration"},
    "settings.incomplete_body": {
        "pt_BR": "Corrija os seguintes itens:\n\n{items}",
        "en": "Please fix the following items:\n\n{items}",
    },

    # Main Window
    "main.window_title": {
        "pt_BR": "tgupsend — Enviador de Mídia para o Telegram",
        "en": "tgupsend — Telegram Media Uploader",
    },
    "main.subtitle": {
        "pt_BR": "Enviador de Mídia para o Telegram",
        "en": "Telegram Media Uploader",
    },
    "main.folder_single": {"pt_BR": "Pasta: {folder}", "en": "Folder: {folder}"},
    "main.folders_multi": {"pt_BR": "Pastas ({count}): {names}", "en": "Folders ({count}): {names}"},
    "main.btn.start": {"pt_BR": "Iniciar", "en": "Start"},
    "main.btn.pause": {"pt_BR": "Pausar", "en": "Pause"},
    "main.btn.resume": {"pt_BR": "Retomar", "en": "Resume"},
    "main.btn.stop": {"pt_BR": "Parar", "en": "Stop"},
    "main.btn.settings": {"pt_BR": "Configurações", "en": "Settings"},
    "main.card.upload_title": {"pt_BR": "Envio Ativo", "en": "Active Upload"},
    "main.card.upload_empty": {"pt_BR": "Nenhum envio ativo", "en": "No active upload"},
    "main.card.comp_title": {"pt_BR": "Compressão de Vídeo (FFmpeg)", "en": "Video Compression (FFmpeg)"},
    "main.card.comp_empty": {"pt_BR": "Nenhuma compressão ativa", "en": "No compression active"},
    "main.readiness.idle": {"pt_BR": "Prontidão dos arquivos: ocioso", "en": "File readiness: idle"},
    "main.readiness.details": {"pt_BR": "Prontidão dos arquivos: {details}", "en": "File readiness: {details}"},
    "main.readiness.stable": {
        "pt_BR": "Prontidão dos arquivos: {filename} está estável",
        "en": "File readiness: {filename} is stable",
    },
    "main.readiness.skipped": {
        "pt_BR": "Prontidão dos arquivos: {filename} ignorado ({reason})",
        "en": "File readiness: {filename} skipped ({reason})",
    },
    "main.queue_total": {"pt_BR": "{count} {noun} na fila", "en": "{count} {noun} in queue"},
    "main.job_singular": {"pt_BR": "item", "en": "job"},
    "main.job_plural": {"pt_BR": "itens", "en": "jobs"},
    "main.tab.queue": {"pt_BR": "Fila", "en": "Queue"},
    "main.tab.queue_count": {"pt_BR": "Fila · {count}", "en": "Queue · {count}"},
    "main.tab.folders": {"pt_BR": "Pastas", "en": "Folders"},
    "main.tab.folders_count": {"pt_BR": "Pastas · {count}", "en": "Folders · {count}"},
    "main.tab.logs": {"pt_BR": "Logs ao Vivo", "en": "Live Logs"},
    "main.tab.history": {"pt_BR": "Histórico de Envios", "en": "Sent History"},
    "main.tab.health": {"pt_BR": "Saúde", "en": "Health"},
    "main.sidebar.operation": {"pt_BR": "OPERAÇÃO", "en": "OPERATION"},
    "main.sidebar.activity": {"pt_BR": "ACOMPANHAMENTO", "en": "ACTIVITY"},
    "main.btn.clear_logs": {"pt_BR": "Limpar Logs", "en": "Clear Logs"},
    "main.sb.connection": {"pt_BR": "● Telegram: {status}", "en": "● Telegram: {status}"},
    "main.sb.sent_count_single": {"pt_BR": "{count} arquivo enviado", "en": "{count} file(s) sent"},
    "main.sb.sent_count_plural": {"pt_BR": "{count} arquivos enviados", "en": "{count} file(s) sent"},
    "main.queue.search_placeholder": {"pt_BR": "Buscar nome do arquivo", "en": "Search filename"},
    "main.queue.search_a11y": {"pt_BR": "Buscar fila por nome do arquivo", "en": "Search queue by filename"},
    "main.queue.folder_placeholder": {"pt_BR": "Filtrar por pasta", "en": "Filter by folder"},
    "main.queue.folder_a11y": {"pt_BR": "Filtrar fila por pasta", "en": "Filter queue by folder"},
    "main.queue.state_a11y": {"pt_BR": "Filtrar fila por estado", "en": "Filter queue by state"},
    "main.queue.state_open": {"pt_BR": "Em aberto", "en": "Open jobs"},
    "main.queue.reading": {"pt_BR": "Lendo fila salva…", "en": "Reading saved queue…"},
    "main.queue.waiting_snapshot": {
        "pt_BR": "Aguardando leitura da fila.",
        "en": "Waiting for the queue snapshot.",
    },
    "main.queue.empty": {"pt_BR": "A fila está vazia.", "en": "Queue is empty."},
    "main.queue.col.file": {"pt_BR": "ARQUIVO", "en": "FILE"},
    "main.queue.col.state": {"pt_BR": "ESTADO", "en": "STATE"},
    "main.queue.col.attempts": {"pt_BR": "TENTATIVAS", "en": "ATTEMPTS"},
    "main.queue.col.size": {"pt_BR": "TAMANHO", "en": "SIZE"},
    "main.queue.col.next_retry": {"pt_BR": "PRÓXIMA TENTATIVA", "en": "NEXT RETRY"},
    "main.queue.page_range": {"pt_BR": "{lo}–{hi} de {total}", "en": "{lo}–{hi} of {total}"},
    "main.queue.retry_selected": {"pt_BR": "Tentar Selecionados", "en": "Retry Selected"},
    "main.queue.retry_selected_tip": {
        "pt_BR": "Tenta novamente apenas falhas elegíveis com o arquivo original presente. Nunca reenvia entregas incertas.",
        "en": "Only retries eligible failures with their original file present. Never resends uncertain deliveries.",
    },
    "main.job.details_title": {"pt_BR": "Detalhes do Item", "en": "Job Details"},
    "main.job.none_selected": {"pt_BR": "Nenhum item selecionado", "en": "No job selected"},
    "main.job.select_prompt": {
        "pt_BR": "Selecione um item para ver os detalhes.",
        "en": "Select a job to view details.",
    },
    "main.readiness.checking": {
        "pt_BR": "Verificando {filename} (tentativa {attempt}",
        "en": "Checking {filename} (attempt {attempt}",
    },
    "main.job.destination": {"pt_BR": "Destino: {target}", "en": "Destination: {target}"},
    "main.job.no_destination": {
        "pt_BR": "Nenhum destino do Telegram configurado",
        "en": "No Telegram destination configured",
    },
    "main.job.ambiguous_hint": {
        "pt_BR": "O Telegram pode ter aceitado este envio. Verifique a entrega sem reenviar.",
        "en": "Telegram may have accepted this upload. Diagnose delivery without resending.",
    },
    "main.job.diagnose_prompt": {
        "pt_BR": "ID da mensagem no Telegram (opcional; deixe vazio para verificação automática):",
        "en": "Telegram message ID (optional; leave blank for automatic check):",
    },
    "main.job.invalid_id_title": {"pt_BR": "ID de Mensagem Inválido", "en": "Invalid Message ID"},
    "main.job.invalid_id_body": {
        "pt_BR": "Informe um ID de mensagem positivo do Telegram.",
        "en": "Enter a positive Telegram message ID.",
    },
    "main.job.action_failed": {
        "pt_BR": "Não foi possível aplicar a ação. Verifique o estado atual ou os Logs ao Vivo.",
        "en": "Could not apply action. Check current state or Live Logs.",
    },
    "main.job.diagnose_requested": {
        "pt_BR": "Verificação de entrega solicitada; nada foi reenviado.",
        "en": "Delivery verification requested; nothing was resent.",
    },
    "main.job.source_label": {"pt_BR": "CAMINHO DE ORIGEM / ATIVIDADE", "en": "SOURCE PATH / ACTIVITY"},
    "main.job.state_label": {"pt_BR": "ESTADO ATUAL", "en": "CURRENT STATE"},
    "main.job.pause": {"pt_BR": "Pausar Item", "en": "Pause Job"},
    "main.job.resume": {"pt_BR": "Retomar Item", "en": "Resume Job"},
    "main.job.cancel": {"pt_BR": "Cancelar Item", "en": "Cancel Job"},
    "main.job.retry": {"pt_BR": "Tentar Novamente", "en": "Retry Job"},
    "main.job.diagnose": {"pt_BR": "Verificar Entrega…", "en": "Diagnose Delivery…"},
    "main.job.diagnose_tip": {
        "pt_BR": "Verifica no Telegram uma entrega incerta sem reenviar.",
        "en": "Check Telegram for an unconfirmed delivery without resending.",
    },
    "main.stage.awaiting_encoding": {"pt_BR": "Aguardando encoding", "en": "Awaiting encoding"},
    "main.stage.encoded_awaiting_upload": {
        "pt_BR": "Encodado · aguardando envio",
        "en": "Encoded · awaiting upload",
    },
    "main.stage.awaiting_upload": {"pt_BR": "Aguardando envio", "en": "Awaiting upload"},
    "main.stage.checking_encoding": {"pt_BR": "Verificando para encoding", "en": "Checking for encoding"},
    "main.stage.preparing_upload": {"pt_BR": "Preparando envio", "en": "Preparing upload"},
    "main.stage.encoding": {"pt_BR": "Encodando", "en": "Encoding"},
    "main.stage.sending": {"pt_BR": "Enviando", "en": "Sending"},
    "main.stage.error_encoding": {"pt_BR": "Encoding", "en": "Encoding"},
    "main.stage.error_upload": {"pt_BR": "Envio", "en": "Upload"},
    "main.stage.error_retry": {"pt_BR": "{stage}: nova tentativa", "en": "{stage} retry"},
    "main.stage.error_fail": {"pt_BR": "{stage}: erro", "en": "{stage} error"},
    "main.theme_not_saved": {"pt_BR": "Tema não salvo", "en": "Theme not saved"},
    "main.language_not_saved": {"pt_BR": "Idioma não salvo", "en": "Language not saved"},
    "main.settings_not_saved": {"pt_BR": "Configurações não salvas", "en": "Settings not saved"},
    "main.start_failed_msg": {
        "pt_BR": "Não foi possível iniciar o monitoramento. Veja os Logs ao Vivo.",
        "en": "Monitoring could not start. See Live Logs.",
    },
    "main.cmd.start": {"pt_BR": "Iniciando", "en": "Starting"},
    "main.cmd.pause": {"pt_BR": "Pausando", "en": "Pausing"},
    "main.cmd.resume": {"pt_BR": "Retomando", "en": "Resuming"},
    "main.cmd.stop": {"pt_BR": "Parando", "en": "Stopping"},
    "main.cmd.reload": {"pt_BR": "Aplicando configurações", "en": "Applying settings"},
    "main.cmd.monitoring": {"pt_BR": "Monitorando", "en": "Monitoring"},
    "main.cmd.shutting_down": {"pt_BR": "Encerrando", "en": "Shutting down"},
    "main.folders.no_jobs": {"pt_BR": "Nenhum item na fila", "en": "No queued jobs reported"},
    "main.retry_batch.title": {
        "pt_BR": "Tentar novamente os selecionados",
        "en": "Retry selected jobs",
    },
    "main.retry_batch.prompt": {
        "pt_BR": "Reenfileirar até {count} falhas selecionadas? Arquivos ausentes, alterados ou incertos serão ignorados.",
        "en": "Requeue up to {count} selected failures? Missing, changed, or unconfirmed files will be skipped.",
    },
    "main.retry_batch.result": {
        "pt_BR": "Reenfileirados {applied} de {requested} itens selecionados.",
        "en": "Requeued {applied} of {requested} selected failures.",
    },
    "main.job.source_stable": {"pt_BR": "Arquivo de origem estável", "en": "Source file is stable"},
    "main.upload.preparing": {"pt_BR": "Preparando transferência", "en": "Preparing transfer"},
    "main.upload.starting": {"pt_BR": "Iniciando envio ({ftype})", "en": "Starting {ftype} upload"},
    "main.upload.transferring": {"pt_BR": "Transferindo", "en": "Transferring"},
    "main.upload.transfer_activity": {
        "pt_BR": "Transferência: {pct}% · {transfer} · {text}",
        "en": "Transfer: {pct}% · {transfer} · {text}",
    },
    "main.upload.confirmed": {"pt_BR": "Confirmado pelo Telegram", "en": "Confirmed by Telegram"},
    "main.upload.completed": {"pt_BR": "Concluído", "en": "Completed"},
    "main.upload.complete_title": {"pt_BR": "Envio Concluído", "en": "Upload Complete"},
    "main.upload.complete_body": {
        "pt_BR": "{filename} enviado com sucesso.",
        "en": "{filename} uploaded successfully.",
    },
    "main.upload.needs_attention": {"pt_BR": "Requer atenção", "en": "Needs attention"},
    "main.upload.not_confirmed_stats": {
        "pt_BR": "Envio não confirmado; veja a Fila",
        "en": "Upload not confirmed; see Queue",
    },
    "main.upload.not_confirmed_title": {
        "pt_BR": "Envio Não Confirmado",
        "en": "Upload Not Confirmed",
    },
    "main.upload.failed_title": {
        "pt_BR": "Falha no Envio",
        "en": "Upload Failed",
    },
    "main.upload.retrying_title": {
        "pt_BR": "Falha no Envio — Tentando Novamente",
        "en": "Upload Failed — Retrying",
    },
    "main.upload.retry_in": {
        "pt_BR": "Nova tentativa em {duration}",
        "en": "Retrying in {duration}",
    },
    "main.upload.verify_hint": {
        "pt_BR": "Verifique a entrega na Central de Erros",
        "en": "Verify delivery in Error Center",
    },
    "main.comp.encoding": {"pt_BR": "Encodando", "en": "Encoding"},
    "main.comp.compressing": {"pt_BR": "Comprimindo", "en": "Compressing"},
    "main.comp.encoder_suffix": {"pt_BR": "{text} · Codificador: {encoder}", "en": "{text} · Encoder: {encoder}"},
    "main.comp.activity": {
        "pt_BR": "Compressão: {pct}% · {text}",
        "en": "Compression: {pct}% · {text}",
    },
    "main.comp.finished": {"pt_BR": "Encoding concluído", "en": "Encoding finished"},
    "main.comp.finished_stats": {"pt_BR": "Concluído: {mb:.1f} MB", "en": "Finished: {mb:.1f} MB"},
    "main.flood_wait": {
        "pt_BR": "O Telegram solicitou espera de {seconds}s.",
        "en": "Telegram requested a {seconds}s wait.",
    },
    "main.log.scan_started": {"pt_BR": "Escaneamento iniciado em {path}", "en": "Scan started on {path}"},
    "main.log.scan_finished": {
        "pt_BR": "Escaneamento concluído: {total} no total, {skipped} já enviados, {pending} pendentes.",
        "en": "Scan finished: {total} total, {skipped} already sent, {pending} pending.",
    },
    "main.log.folder_started": {
        "pt_BR": "Pasta iniciada: {name} ({pending} pendentes)",
        "en": "Folder started: {name} ({pending} pending)",
    },
    "main.log.folder_completed": {"pt_BR": "Pasta concluída: {name}", "en": "Folder completed: {name}"},
    "main.history_clear.title": {
        "pt_BR": "Limpar Histórico de Envios",
        "en": "Clear Sent History",
    },
    "main.history_clear.prompt": {
        "pt_BR": "Limpar a lista do histórico de envios? Entradas antigas sem recibo registrado podem se tornar elegíveis para envio novamente. Entregas confirmadas da fila não serão reenviadas.",
        "en": "Clear the sent-history list? Older entries without a recorded receipt may become eligible for upload again. Confirmed queue deliveries will not be resent.",
    },
    "main.tray_minimized.title": {
        "pt_BR": "tgupsend em Execução em Segundo Plano",
        "en": "tgupsend Running in Background",
    },
    "main.tray_minimized.body": {
        "pt_BR": "Abra ou encerre o aplicativo pela bandeja do sistema.",
        "en": "Open or quit the uploader from the system tray.",
    },
    "main.btn.preview": {"pt_BR": "Prévia da biblioteca", "en": "Library preview"},
    "main.cmd.order": {"pt_BR": "Alterando ordem…", "en": "Changing order…"},
    "main.upload_order.a11y": {"pt_BR": "Ordem de envio", "en": "Upload order"},
    "main.upload_order.strict_tip": {
        "pt_BR": "Sequencial por pasta conclui a pasta atual inteira (arquivos diretos primeiro e compressão por último na mesma pasta) e ignora prioridades manuais.",
        "en": "Sequential by folder finishes the current folder completely (direct files first, compression last within the same folder) and ignores manual priorities.",
    },
    "main.upload_order.failed": {
        "pt_BR": "Não foi possível mudar a ordem de envio para {mode}.",
        "en": "Could not switch the upload order to {mode}.",
    },
    "main.delivery.idle": {"pt_BR": "Envio ainda não iniciado", "en": "Delivery has not started"},
    "main.delivery.selecting": {"pt_BR": "Selecionando o próximo arquivo", "en": "Selecting the next file"},
    "main.delivery.scanning": {"pt_BR": "Verificando a biblioteca", "en": "Scanning the library"},
    "main.delivery.checking": {"pt_BR": "Verificando o arquivo de origem", "en": "Checking the source file"},
    "main.delivery.preparing": {"pt_BR": "Preparando para enviar", "en": "Preparing to upload"},
    "main.delivery.uploading": {"pt_BR": "Enviando ao Telegram", "en": "Uploading to Telegram"},
    "main.delivery.encoding": {"pt_BR": "Aguardando encoding", "en": "Waiting for encoding"},
    "main.delivery.encoding_progress": {"pt_BR": "Encoding: {percent}%", "en": "Encoding: {percent}%"},
    "main.delivery.availability": {"pt_BR": "Aguardando disponibilidade do arquivo", "en": "Waiting for the file to become available"},
    "main.delivery.delay": {"pt_BR": "Aguardando intervalo entre envios", "en": "Waiting between uploads"},
    "main.delivery.schedule": {"pt_BR": "Aguardando janela de envio agendada", "en": "Waiting for scheduled upload window"},
    "main.delivery.connection": {"pt_BR": "Conectando ao Telegram", "en": "Connecting to Telegram"},
    "main.delivery.reconnecting": {"pt_BR": "Reconectando ao Telegram", "en": "Reconnecting to Telegram"},
    "main.delivery.flood": {"pt_BR": "Aguardando limite do Telegram", "en": "Waiting for the Telegram rate limit"},
    "main.delivery.retry": {"pt_BR": "Aguardando nova tentativa", "en": "Waiting to retry"},
    "main.delivery.folder_paused": {"pt_BR": "Pasta pausada", "en": "Folder paused"},
    "main.delivery.queue_paused": {"pt_BR": "Fila pausada", "en": "Queue paused"},
    "main.delivery.blocked": {"pt_BR": "Envio bloqueado", "en": "Delivery blocked"},
    "main.delivery.completed": {"pt_BR": "Envio concluído", "en": "Delivery complete"},
    "main.delivery.empty": {"pt_BR": "Nenhum arquivo pendente", "en": "No pending files"},
    "main.delivery.stopped": {"pt_BR": "Monitoramento parado", "en": "Monitoring stopped"},
    "main.delivery.next": {"pt_BR": "Próximo: {name}", "en": "Next: {name}"},
    "main.delivery.preferred": {"pt_BR": "Pasta preferida: {name}", "en": "Preferred folder: {name}"},
    "main.delivery.fallback": {
        "pt_BR": "Usando outra pasta enquanto {name} aguarda",
        "en": "Using another folder while {name} waits",
    },
    "main.queue.encoding_metrics": {
        "pt_BR": "Encoding: {waiting} na fila · {active} em andamento · média na origem: {rate}",
        "en": "Encoding: {waiting} waiting · {active} active · average source rate: {rate}",
    },
    "main.queue.upload_metrics": {
        "pt_BR": "Envio: {ready} prontos · média: {rate}",
        "en": "Upload: {ready} ready · average: {rate}",
    },
    "main.queue.progress": {
        "pt_BR": "{sent}/{total} enviados · {failed} com falha · {paused} pausados",
        "en": "{sent}/{total} sent · {failed} failed · {paused} paused",
    },
    "main.queue.bytes": {
        "pt_BR": "Volume: {sent} enviados de {total} · {remaining} restantes",
        "en": "Volume: {sent} sent of {total} · {remaining} remaining",
    },
    "main.queue.eta": {
        "pt_BR": "Tempo estimado: encoding {encoding} · envio {upload} · total {total}",
        "en": "Estimated time: encoding {encoding} · upload {upload} · total {total}",
    },
    "main.queue.col.folder": {"pt_BR": "PASTA", "en": "FOLDER"},
    "main.queue.col.priority": {"pt_BR": "PRIORIDADE", "en": "PRIORITY"},
    "main.folders.pause": {"pt_BR": "Pausar pasta", "en": "Pause folder"},
    "main.folders.resume": {"pt_BR": "Retomar pasta", "en": "Resume folder"},
    "main.folders.prioritize": {"pt_BR": "Priorizar pasta", "en": "Prioritize folder"},
    "main.folders.reset_priority": {"pt_BR": "Limpar prioridade", "en": "Clear priority"},
    "main.folders.preferred_status": {"pt_BR": "{status} · Preferida", "en": "{status} · Preferred"},
    "main.folders.current_status": {"pt_BR": "{status} · Pasta atual", "en": "{status} · Current folder"},
    "main.folders.pinned_status": {"pt_BR": "{status} · Prioridade manual", "en": "{status} · Manually prioritized"},
    "main.folders.page_range": {"pt_BR": "Pastas {lo}–{hi} de {total}", "en": "Folders {lo}–{hi} of {total}"},
    "main.folders.action_failed": {
        "pt_BR": "Não foi possível alterar o agendamento da pasta.",
        "en": "Could not update the folder schedule.",
    },
    "main.job.priority": {"pt_BR": "Prioridade", "en": "Priority"},
    "main.job.set_priority": {"pt_BR": "Definir prioridade…", "en": "Set priority…"},
    "main.job.priority_prompt": {
        "pt_BR": "De -1 (baixa) a 9 (alta). Use 0 para restaurar a prioridade normal.",
        "en": "From −1 (low) to 9 (high). Use 0 to restore normal priority.",
    },
    "main.job.send_next": {"pt_BR": "Enviar a seguir", "en": "Send next"},
    "main.job.encode_next": {"pt_BR": "Priorizar encoding", "en": "Encode next"},
    "main.job.reset_priority": {"pt_BR": "Restaurar prioridade normal", "en": "Restore normal priority"},
    "main.job.next_priority": {"pt_BR": "Próximo", "en": "Next"},
    "worker.start_before_reconcile": {
        "pt_BR": "Inicie o monitoramento para verificar a entrega no Telegram.",
        "en": "Start monitoring before verifying delivery on Telegram.",
    },
    "worker.rescan_error": {
        "pt_BR": "Não foi possível reverificar as pastas. Veja os Logs ao Vivo.",
        "en": "Could not recheck folders. See Live Logs.",
    },
    "main.btn.rescan": {"pt_BR": "Reverificar pastas", "en": "Recheck folders"},
    "main.btn.rescanning": {"pt_BR": "Reverificando…", "en": "Rechecking…"},
    "main.btn.rescan_tip": {
        "pt_BR": "Reverifica as pastas monitoradas, remove da fila arquivos ou pastas apagadas e busca novos arquivos.",
        "en": "Recheck monitored folders, remove deleted files or folders from the queue, and scan for new files.",
    },
    "main.folders.new_badge": {"pt_BR": "Nova", "en": "New"},
    "main.rescan.started": {
        "pt_BR": "Reverificando pastas monitoradas…",
        "en": "Rechecking monitored folders…",
    },
    "main.rescan.finished": {
        "pt_BR": "Pastas reverificadas: {total} encontrados, {pending} pendentes.",
        "en": "Folders rechecked: {total} found, {pending} pending.",
    },
    "main.rescan.pruned": {
        "pt_BR": "Pastas reverificadas: {removed} item(ns) ausente(s) removido(s) da fila.",
        "en": "Folders rechecked: removed {removed} missing item(s) from the queue.",
    },
    "main.rescan.no_missing": {
        "pt_BR": "Pastas reverificadas: nenhum item ausente encontrado na fila.",
        "en": "Folders rechecked: no missing items found in the queue.",
    },
    "main.rescan.new_folders_single": {
        "pt_BR": "1 nova pasta encontrada",
        "en": "1 new folder found",
    },
    "main.rescan.new_folders_plural": {
        "pt_BR": "{count} novas pastas encontradas",
        "en": "{count} new folders found",
    },
    "main.rescan.no_new_folders": {
        "pt_BR": "Nenhuma pasta nova encontrada",
        "en": "No new folders found",
    },
    "main.rescan.detail.new_files_single": {
        "pt_BR": "1 arquivo novo",
        "en": "1 new file",
    },
    "main.rescan.detail.new_files_plural": {
        "pt_BR": "{count} arquivos novos",
        "en": "{count} new files",
    },
    "main.rescan.detail.pending_single": {
        "pt_BR": "1 pendente",
        "en": "1 pending",
    },
    "main.rescan.detail.pending_plural": {
        "pt_BR": "{count} pendentes",
        "en": "{count} pending",
    },
    "main.rescan.detail.removed_single": {
        "pt_BR": "1 item ausente removido",
        "en": "1 missing item removed",
    },
    "main.rescan.detail.removed_plural": {
        "pt_BR": "{count} itens ausentes removidos",
        "en": "{count} missing items removed",
    },
    "main.rescan.detail.removed_folders_single": {
        "pt_BR": "1 pasta removida",
        "en": "1 folder removed",
    },
    "main.rescan.detail.removed_folders_plural": {
        "pt_BR": "{count} pastas removidas",
        "en": "{count} folders removed",
    },
}


DIAGNOSES_TEXT: Dict[str, Dict[str, Tuple[str, str]]] = {
    "pt_BR": {
        "access": ("Acesso à origem", "Confira se o caminho existe, se você tem permissão de leitura e se o arquivo não está bloqueado. Depois, tente novamente."),
        "changed": ("Origem alterada", "Aguarde a gravação terminar. O monitoramento adiciona o arquivo modificado como uma nova versão."),
        "format": ("Formato incompatível", "Exporte a mídia em um formato aceito e aguarde a descoberta do novo arquivo."),
        "media": ("Mídia inválida", "Abra o original e confira se ele é reproduzível. Se estiver corrompido, repare ou exporte uma cópia válida; depois, reprocesse."),
        "limit": ("Limite de tamanho", "Confira o limite de envio. Para vídeos, reduza o tamanho-alvo ou habilite a divisão em partes."),
        "encoder": ("Encoding", "Consulte a saída do FFmpeg. Confira o encoder selecionado ou mude para CPU antes de reencodar."),
        "tools": ("Ferramentas ausentes", "Instale FFmpeg e ffprobe, confirme que ambos estão no PATH e tente novamente."),
        "storage": ("Armazenamento de trabalho", "Confira o espaço livre e as permissões da pasta de trabalho antes de tentar novamente."),
        "staging": ("Mídia preparada", "A saída preparada não está íntegra ou acessível. Se nenhuma parte foi enviada, reencodifique a partir do original."),
        "connection": ("Conexão", "Confira a conectividade com o Telegram e tente novamente."),
        "rate_limit": ("Limite de requisições", "Aguarde o horário indicado. Uma tentativa manual não antecipa o prazo imposto pelo Telegram."),
        "timeout": ("Tempo esgotado", "A transferência excedeu o tempo limite antes do envio final. Confira a conexão e tente novamente."),
        "auth": ("Autenticação", "Confira ou renove o token e as credenciais da API em Settings e teste a conexão."),
        "rejected": ("Rejeição pelo Telegram", "Leia a exceção e confira o destino, as permissões do bot e as restrições de mídia antes de repetir."),
        "unconfirmed": ("Entrega não confirmada", "Confira o destino ou use Verificar entrega. Não reenvie uma operação sem confirmação."),
        "interrupted": ("Interrupção", "Confira o estado da fila antes de retomar a operação. Se necessário, verifique a entrega."),
        "unknown": ("Desconhecido", "Consulte os detalhes técnicos e os logs correlacionados antes de escolher uma ação."),
    },
    "en": {
        "access": ("Source access", "Verify that the path exists, you have read permission, and the file is not locked. Then retry."),
        "changed": ("Source changed", "Wait for recording or writing to finish. Monitoring adds the modified file as a new version."),
        "format": ("Unsupported format", "Export the media in a supported format and wait for the new file to be discovered."),
        "media": ("Invalid media", "Open the original file and verify it plays cleanly. If corrupted, repair or export a valid copy, then reprocess."),
        "limit": ("Size limit", "Check the upload size cap. For videos, lower the target size or enable splitting into parts."),
        "encoder": ("Encoding", "Check the FFmpeg output. Verify the selected encoder or switch to CPU before re-encoding."),
        "tools": ("Missing tools", "Install FFmpeg and ffprobe, confirm both are in PATH, and retry."),
        "storage": ("Working storage", "Check free disk space and permissions in the working directory before retrying."),
        "staging": ("Staged media", "The prepared output is not intact or accessible. If no parts were sent, re-encode from the original."),
        "connection": ("Connection", "Check connectivity to Telegram and retry."),
        "rate_limit": ("Rate limit", "Wait until the indicated time. A manual retry does not override Telegram's cooldown."),
        "timeout": ("Timed out", "The transfer timed out before final delivery. Check your connection and retry."),
        "auth": ("Authentication", "Check or renew the bot token and API credentials in Settings and test the connection."),
        "rejected": ("Rejected by Telegram", "Read the exception and verify the destination, bot permissions, and media restrictions before retrying."),
        "unconfirmed": ("Unconfirmed delivery", "Check the destination or use Verify delivery. Do not resend an unconfirmed operation."),
        "interrupted": ("Interrupted", "Check the queue state before resuming the operation. Verify delivery if needed."),
        "unknown": ("Unknown", "Check the technical details and correlated logs before choosing an action."),
    },
}


def tr(key: str, *, lang: str | None = None, **kwargs: object) -> str:
    """Translate a key into the active (or specified) language."""
    target = lang if lang in SUPPORTED_LANGUAGES else _current_language
    entry = STRINGS[key]
    template = entry.get(target) or entry[DEFAULT_LANGUAGE]
    return template.format(**kwargs) if kwargs else template


def get_diagnoses(lang: str | None = None) -> Dict[str, Tuple[str, str]]:
    """Return the diagnosis label/advice mapping for the active (or specified) language."""
    target = lang if lang in SUPPORTED_LANGUAGES else _current_language
    return DIAGNOSES_TEXT[target]
