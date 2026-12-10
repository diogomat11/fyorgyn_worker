"""
Helpers puros para normalização e preparo de anexos das guias do regulador IPASGO
(/File/GetAllFiles, /File/Delete, /Upload/Send).
"""
import re

TIPOS_ANEXO_GUIA = {
    1: "PEDIDO MEDICO",
    33: "RELATÓRIO CLÍNICO",
    72: "JUSTIFICATIVA CLINICA",
}

TIPOS_ANEXO_GUIA_IDS = frozenset(TIPOS_ANEXO_GUIA.keys())


def montar_url_download_anexo(nome_arquivo: str) -> str:
    """
    Monta a URL de download direto do portal IPASGO:
      https://novowebplanipasgo.facilinformatica.com.br/Download/File/<Nome com '.' da extensão trocado por '!'>
    Ex.: '27650781-...-PSI.pdf' -> '.../Download/File/27650781-...-PSI!pdf'
    """
    nome = str(nome_arquivo or "").strip()
    if not nome:
        return ""
    slug = re.sub(r"\.([^.]+)$", r"!\1", nome)
    return f"https://novowebplanipasgo.facilinformatica.com.br/Download/File/{slug}"


def normalizar_anexos_guia(raw_list) -> list:
    """
    Converte a lista retornada por GET /File/GetAllFiles no formato interno
    persistido em `solicitacoes.anexos_guia`.

    Filtra itens marcados com `Excluido=True` (já removidos no portal).
    """
    if not isinstance(raw_list, list):
        return []

    itens = []
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        if item.get("Excluido"):
            continue
        nome = str(item.get("Nome") or "").strip()
        if not nome:
            continue
        itens.append({
            "nome": nome,
            "desc_tipo_anexo": str(
                item.get("DescTipoAnexoGuia") or item.get("DescTipoAnexo") or ""
            ).strip(),
            "id_tipo_anexo": item.get("IdTipoAnexo"),
            "data": item.get("Data"),
            "tamanho": item.get("Tamanho"),
            "usuario": item.get("Usuario"),
            "url_portal": montar_url_download_anexo(nome),
        })
    return itens


def montar_upload_id(numero_guia_operadora: str, numero_guia_prestador: str, nome_arquivo: str) -> str:
    """
    Monta o campo `id` esperado por POST /Upload/Send no formato do portal:
      "{NumeroGuiaOperadora}-{NumeroGuiaPrestador}-{nome_arquivo}"
    Remove eventual prefixo UUID (32 hex + '_') gerado pelo storage interno.
    """
    guia = str(numero_guia_operadora or "").strip()
    prest = str(numero_guia_prestador or "").strip()
    nome = str(nome_arquivo or "").strip()

    if len(nome) > 33 and nome[32] == "_":
        try:
            int(nome[:32], 16)
            nome = nome[33:]
        except ValueError:
            pass

    nome = re.sub(r'[\\/*?:"<>|]', "_", nome)
    if not nome:
        nome = "anexo.pdf"

    prefixo = f"{guia}-{prest}-"
    if guia and prest and not nome.startswith(prefixo):
        return f"{prefixo}{nome}"
    return nome
