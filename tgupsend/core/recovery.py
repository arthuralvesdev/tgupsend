"""Structured diagnoses shared by the queue and recovery UI."""
from contextvars import ContextVar

operation_context: ContextVar[str | None] = ContextVar("operation_id", default=None)

DIAGNOSES = {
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
}


def recovery_options(state: str, stage: str, category: str, encoding: str, committed_parts: int) -> tuple[str, ...]:
    if state == "ambiguous":
        return ("reconcile",)
    if state not in {"retry", "recoverable_failure", "permanent_failure"}:
        return ()
    if committed_parts:
        return ("retry",) if encoding == "staged" else ()
    if stage == "scan":
        return ("retry", "ignore")
    actions = ["retry", "ignore"]
    if encoding != "direct" and (stage == "encoding" or category == "staging"):
        actions.append("reencode")
    if stage in {"validation", "encoding"} or category == "staging":
        actions.append("reprocess")
    return tuple(actions)
