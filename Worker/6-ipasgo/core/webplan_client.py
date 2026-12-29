import requests
import time
import json
import logging

from core.historico_observacoes import build_historico_param

BASE_PORTAL = "https://novowebplanipasgo.facilinformatica.com.br"


def _eh_pdf(data_bytes):
    """True se o corpo começa com o marcador de PDF (%PDF, tolerando BOM/espaços)."""
    return bool(data_bytes) and data_bytes.lstrip()[:4] == b"%PDF"


class WebPlanClient:
    def __init__(self, driver, referer_url=None):
        """
        Inicia o client HTTP baseado em requisições a partir de um driver Selenium logado na OP0.
        referer_url: URL de Referer a usar nos headers (deve corresponder à página que o Selenium navegou).
        """
        self.driver = driver
        self.referer_url = referer_url or "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/FaturamentoAtendimentos"
        self.session = self.get_authenticated_session()

    def get_authenticated_session(self):
        """
        Captura os cookies do Selenium e converte num objeto requests.Session().
        """
        # Extrai User-Agent e cookies da sessão ativa atual
        selenium_cookies = self.driver.get_cookies()
        try:
            user_agent = self.driver.execute_script("return navigator.userAgent;")
        except:
            user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        
        session = requests.Session()
        
        # Mimetiza perfeitamente o request de um navegador legítimo
        session.headers.update({
            "User-Agent": user_agent,
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Accept-Language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
            "Origin": "https://novowebplanipasgo.facilinformatica.com.br",
            "Referer": self.referer_url
        })
        
        for cookie in selenium_cookies:
            # We explicitly set the domain parameter to prevent requests from ignoring it
            domain = cookie.get('domain', 'novowebplanipasgo.facilinformatica.com.br')
            # remove starting dot if present for standard requests behavior although requests handles it
            session.cookies.set(cookie['name'], cookie['value'], domain=domain)
            
        return session

    def refresh_session(self):
        """
        Recaptura os cookies do Selenium e atualiza a sessão HTTP.
        Deve ser chamado após qualquer navegação relevante para garantir que
        os cookies do FacPlan (sessão autenticada) estejam presentes.
        """
        self.session = self.get_authenticated_session()

    def post_consultar_guias(self, page=1, codigo_prestador="", guia="", data_ini="", data_fim="", carteira="", codigo_beneficiario="", situacao=""):
        """
        OP11 - POST para busca de guias no endpoint LocalizarProcedimentos/Localizar
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/LocalizarProcedimentos/Localizar"
        
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos"
        }
        
        payload = {
            "CodigoPrestador": str(codigo_prestador) if codigo_prestador else "",
            "NumeroGuia": str(guia) if guia else None,
            "NumeroGuiaPrestador": None,
            "DtLiberacaoInicial": str(data_ini) if data_ini else "",
            "DtLiberacaoFinal": str(data_fim) if data_fim else "",
            "Page": page,
            "Ordenacao": "DataLiberacao",
            "DestacarOPME": False,
            "PesquisarTotalItens": True,
            "DtAlteracaoInicial": "",
            "DtAlteracaoFinal": "",
            "CodigoEmpresaMedica": "",
            "NumeroCarteira": str(carteira) if carteira else "",
            "CodigoBeneficiario": str(codigo_beneficiario) if codigo_beneficiario else "",
            "Situacao": str(situacao) if situacao else ""
        }
        
        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, json=payload, timeout=60)
                
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(f"Sessão Rejeitada na OP11 (Retornou HTML). Status: {resp.status_code}. URL: {resp.url}")
                    
                resp.raise_for_status()
                data = resp.json()
                
                if isinstance(data, str):
                    try:
                        import json
                        data = json.loads(data)
                    except:
                        pass
                        
                return data
            except Exception as e:
                logging.error(f"Erro na OP11 (Consultar Guias - Página {page}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def post_load_detalhes(self, lote_id, page=0, status=[67, 78, 82], codigo_prestador=""):
        """
        Faz a consulta da página solicitada e retorna o dicionário JSON
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/FaturamentoAtendimentos/LoadDetalhes"
        
        headers = {
            "Content-Type": "application/json;charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest"
        }
        
        payload = {
            "loteId": lote_id,
            "status": status,
            "page": page,
            "quantidadePorPagina": "100",
            "filtroDetalhesBeneficiario": "",
            "filtroDetalhesSenhaGuia": "",
            "filtroDetalhesMedExec": "",
            "filtroExibirNaoConfirmados": False,
            "ordenaPor": "DataLiberacao",
            "codigoPrestador": str(codigo_prestador)
        }
        
        for attempt in range(3):
            try:
                # Add timeout para fallback caso o portal trave
                resp = self.session.post(url, headers=headers, json=payload, timeout=60)
                
                # Facil generally redirects to login if unauth
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(f"Sessão Rejeitada (Retornou HTML). Status: {resp.status_code}. URL: {resp.url}")
                    
                resp.raise_for_status()
                data = resp.json()
                
                # Unwrap double-serialized JSON strings (common in .NET WebPlan)
                if isinstance(data, str):
                    try:
                        import json
                        data = json.loads(data)
                    except:
                        pass
                
                # Check HasError rule
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error: {data.get('ErrorMessage')}")
                    
                return data
            except Exception as e:
                logging.error(f"Erro no LoadDetalhes (Lote {lote_id}, Página {page}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def modificar_detalhe(self, detalhe_id, status, data_realizacao, valor_procedimento=""):
        """
        POST para a modificação e fechamento (OP7)
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/FaturamentoAtendimentos/ModificarDetalhe"
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
        }
        
        payload = {
            "detalheId": detalhe_id,
            "status": status,
            "dataRealizacao": data_realizacao,
            "valorOutrasDespesas": 0,
            "atualizarValorProcedimento": "false",
            "valorProcedimento": valor_procedimento
        }
        
        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=60)
                
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        # Session likely expired — refresh cookies and retry
                        logging.warning(f"ModificarDetalhe retornou HTML (sessão expirada?). Refrescando sessão e retentando...")
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(f"OP7 Sessão Rejeitada (Retornou HTML). Status: {resp.status_code}. URL: {resp.url}")
                    
                resp.raise_for_status()
                data = resp.json()
                
                # Unwrap double-serialized JSON strings
                if isinstance(data, str):
                    try:
                        import json
                        data = json.loads(data)
                    except:
                        pass
                
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error OP7 ModificarDetalhe: {data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no ModificarDetalhe (Detalhe {detalhe_id}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def gerar_lote(self, codigo_prestador, data_fim):
        """
        OP13 - POST para criar um novo lote de faturamento.
        Endpoint: /FaturamentoAtendimentos/GerarLote
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/FaturamentoAtendimentos/GerarLote"
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
        }
        
        payload = {
            "codigoPrestador": codigo_prestador,
            "dataFinal": data_fim
        }
        
        # O GerarLote pode demorar bastante e dar timeout. Aumentamos o timeout ou lidamos com o polling
        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=600)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(f"Sessão Rejeitada (Retornou HTML). Status: {resp.status_code}. URL: {resp.url}")
                
                resp.raise_for_status()
                data = resp.json()
                
                if isinstance(data, str):
                    try:
                        import json
                        data = json.loads(data)
                    except:
                        pass
                        
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error GerarLote: {data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no GerarLote: {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def load_lotes(self, codigo_prestador, page=0, quantidade=10):
        """
        Load Lotes para verificar o status e capturar o ID recém gerado.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/FaturamentoAtendimentos/LoadLotes"
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
        }
        
        payload = {
            "page": page,
            "quantidadePorPagina": quantidade,
            "codigoPrestador": codigo_prestador,
            "login": ""
        }
        
        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(f"Sessão Rejeitada (Retornou HTML). Status: {resp.status_code}")
                
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    import json
                    data = json.loads(data)
                return data
            except Exception as e:
                logging.error(f"Erro no LoadLotes: {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)
                
    def cancelar_lote(self, numero_lote, codigo_prestador):
        """
        OP14 - POST para cancelar um lote
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/FaturamentoAtendimentos/CancelarLote"
        
        headers = {
            "Content-Type": "application/x-www-form-urlencoded",
        }
        
        payload = {
            "loteId": numero_lote
        }
        
        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(f"Sessão Rejeitada (Retornou HTML). Status: {resp.status_code}. URL: {resp.url}")
                
                resp.raise_for_status()
                data = resp.json()
                
                if isinstance(data, str):
                    try:
                        import json
                        data = json.loads(data)
                    except:
                        pass
                        
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error CancelarLote: {data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no CancelarLote: {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    # ── Histórico de Observações do regulador (OP11 leitura / OP15 justificativa) ──

    def _localizar_headers(self):
        return {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos"
        }

    def get_historico_observacao(self, numero_guia_operadora, numero_guia_prestador):
        """
        OP11 - GET do histórico de observações da guia no regulador.

        O endpoint recebe os números da guia embutidos em Base64 no query param
        `param` (padding '=' é URL-encoded pelo requests) e um cache-buster `_`.
        Retorna a lista crua do portal (parse/normalização em core.historico_observacoes).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/LocalizarProcedimentos/GetHistoricoObservacao"
        params = {
            "param": build_historico_param(numero_guia_operadora, numero_guia_prestador),
            "_": int(time.time() * 1000),
        }

        for attempt in range(3):
            try:
                resp = self.session.get(
                    url, params=params, headers=self._localizar_headers(), timeout=60
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(
                        f"Sessão Rejeitada no GetHistoricoObservacao (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                return data if isinstance(data, list) else []
            except Exception as e:
                logging.error(
                    f"Erro no GetHistoricoObservacao (guia {numero_guia_operadora}): {e}"
                )
                if attempt == 2:
                    raise e
                time.sleep(3)

    def post_guia_etapa_final_regulacao(self, numero_guia_operadora, numero_guia_prestador):
        """
        OP15 - POST que verifica se a guia está na etapa final do regulamento.
        Chamada prévia ao AddHistoricoObservacao (mesma sequência do portal).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/LocalizarProcedimentos/GetGuiaEstaNaEtapaFinalDoRegulacao"

        headers = self._localizar_headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded"

        payload = {
            "numeroGuiaOperadora": str(numero_guia_operadora),
            "numeroGuiaPrestador": str(numero_guia_prestador),
        }

        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(
                        f"Sessão Rejeitada no GetGuiaEstaNaEtapaFinalDoRegulacao (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error GetGuiaEstaNaEtapaFinalDoRegulacao: {data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no GetGuiaEstaNaEtapaFinalDoRegulacao (guia {numero_guia_operadora}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def post_add_historico_observacao(
        self, numero_guia_operadora, numero_guia_prestador, observacao,
        libera_pendente_doc=True, libera_auditoria_operadora=False,
        libera_aguardando_beneficiario=False,
    ):
        """
        OP15 - POST que inclui uma observação/justificativa na guia no regulador.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/LocalizarProcedimentos/AddHistoricoObservacao"

        headers = self._localizar_headers()
        headers["Content-Type"] = "application/json;charset=UTF-8"

        payload = {
            "NumeroGuiaOperadora": str(numero_guia_operadora),
            "NumeroGuiaPrestador": str(numero_guia_prestador),
            "Observacao": str(observacao),
            "LiberaPendenteDoc": bool(libera_pendente_doc),
            "LiberaAuditoriaOperadora": bool(libera_auditoria_operadora),
            "LiberaAguardandoBeneficiario": bool(libera_aguardando_beneficiario),
        }

        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, json=payload, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    raise ValueError(
                        f"Sessão Rejeitada no AddHistoricoObservacao (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error AddHistoricoObservacao: {data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no AddHistoricoObservacao (guia {numero_guia_operadora}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    # ── Anexos da guia no regulador (OP11 leitura / OP22 excluir & anexar) ──

    def get_all_files(self, numero_guia_operadora, numero_guia_prestador):
        """
        OP11/OP22 - GET /File/GetAllFiles?numeroGuiaOperadora=...&numeroGuiaPrestador=...

        Retorna a lista de anexos da guia no regulador (campo `Data` do JSON).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/File/GetAllFiles"
        params = {
            "numeroGuiaOperadora": str(numero_guia_operadora),
            "numeroGuiaPrestador": str(numero_guia_prestador),
        }

        for attempt in range(3):
            try:
                resp = self.session.get(
                    url, params=params, headers=self._localizar_headers(), timeout=60
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no GetAllFiles (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error GetAllFiles: {data.get('Message') or data.get('ErrorMessage')}")
                if isinstance(data, dict):
                    items = data.get("Data")
                    return items if isinstance(items, list) else []
                return data if isinstance(data, list) else []
            except Exception as e:
                logging.error(f"Erro no GetAllFiles (guia {numero_guia_operadora}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(2)

    def post_delete_file(self, file_id):
        """
        OP22 - POST /File/Delete (application/x-www-form-urlencoded)

        Remove um anexo da guia no regulador passando `id=<Nome do arquivo>`.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/File/Delete"
        headers = self._localizar_headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"

        payload = {"id": str(file_id)}

        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no File/Delete (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error File/Delete: {data.get('Message') or data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no File/Delete (id {file_id}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(2)

    def post_upload_file_guia(self, file_id, cod_tipo_anexo, bytes_arquivo):
        """
        OP22 - POST /Upload/Send (multipart/form-data)

        Envia um anexo para a guia no regulador:
          - Slice: binário (filename="blob", application/octet-stream)
          - codTipoAnexo: ID do tipo (1=PEDIDO MEDICO, 33=RELATÓRIO CLÍNICO, 72=JUSTIFICATIVA CLINICA)
          - id: "{NumeroGuiaOperadora}-{NumeroGuiaPrestador}-{nome_arquivo}"
        """
        from io import BytesIO

        url = "https://novowebplanipasgo.facilinformatica.com.br/Upload/Send"
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "*/*",
            "Referer": "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos",
        }
        data_fields = {
            "codTipoAnexo": str(cod_tipo_anexo),
            "id": str(file_id),
        }

        for attempt in range(2):
            try:
                resp = self.session.post(
                    url,
                    headers=headers,
                    data=data_fields,
                    files={"Slice": ("blob", BytesIO(bytes_arquivo), "application/octet-stream")},
                    timeout=120,
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt == 0:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no Upload/Send (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error Upload/Send: {data.get('Message') or data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no Upload/Send (id {file_id}): {e}")
                if attempt == 1:
                    raise e
                time.sleep(2)

    def download_file_guia(self, nome_arquivo):
        """
        GET /Download/File/<Nome com '!' no lugar do '.' da extensão>

        Retorna os bytes do arquivo no portal IPASGO.
        """
        from core.anexos_guia import montar_url_download_anexo

        url = montar_url_download_anexo(nome_arquivo)
        if not url:
            raise ValueError("Nome do arquivo não informado para download.")

        for attempt in range(2):
            try:
                resp = self.session.get(
                    url,
                    headers={"Referer": "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/LocalizarProcedimentos"},
                    timeout=60,
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt == 0:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no Download/File (Retornou HTML). Status: {resp.status_code}."
                    )
                resp.raise_for_status()
                return resp.content
            except Exception as e:
                logging.error(f"Erro no Download/File ({nome_arquivo}): {e}")
                if attempt == 1:
                    raise e
                time.sleep(2)

    def url_relatorio_guia_spsadt(self, guia, guia_prestador):
        """URL do relatório oficial (PDF) da guia SPSADT — a mesma que o portal
        abre no ícone de impressão e devolve no campo `Url` do Localizar."""
        from urllib.parse import urlencode
        return (
            f"{BASE_PORTAL}/Relatorios/NovaViewRelatorioGuiaSPSADT?"
            + urlencode({"NumGuiaOperadora": guia, "NumGuiaPrestador": guia_prestador})
        )

    def download_pdf_relatorio_guia(self, guia, guia_prestador, url=None, log=None):
        """
        GET do relatório oficial da guia. O portal responde o próprio arquivo
        PDF nessa URL (é o que o visualizador de PDF do navegador exibe) — não
        é página HTML nem "print" da tela.

        `url` só é aceita se apontar para o próprio portal (os cookies da
        sessão nunca saem para outro host); senão a URL é montada pela guia.
        Retorna os bytes do PDF. Resposta que não é PDF (ex.: HTML de sessão
        expirada ou de erro) renova a sessão e tenta mais uma vez; persistindo,
        lança ValueError descrevendo o que o portal devolveu.
        """
        alvo = url if (url or "").startswith(BASE_PORTAL + "/") else self.url_relatorio_guia_spsadt(guia, guia_prestador)
        recebido = ""
        for attempt in range(2):
            resp = self.session.get(
                alvo,
                headers={
                    "Referer": f"{BASE_PORTAL}/GuiasTISS/LocalizarProcedimentos",
                    "Accept": "application/pdf,*/*;q=0.8",
                },
                timeout=120,
            )
            if _eh_pdf(resp.content):
                return resp.content
            recebido = (
                f"Status {resp.status_code}, Content-Type "
                f"'{resp.headers.get('Content-Type', '?')}', {len(resp.content)} bytes"
            )
            if log:
                log(f"Relatório da guia {guia} não veio como PDF ({recebido}).", level="WARN")
            if attempt == 0:
                self.refresh_session()
                time.sleep(2)
        raise ValueError(
            f"Portal não devolveu o PDF do relatório da guia {guia} ({recebido})."
        )

    # ── Recurso de Glosa (OP10 importação / OP16 envio de justificativas) ──

    def _recurso_glosa_headers(self):
        return {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": "https://novowebplanipasgo.facilinformatica.com.br/GuiasTISS/RecursoGlosa"
        }

    def _recurso_glosa_request(self, method, url, **kwargs):
        """
        Executa uma requisição do módulo RecursoGlosa com o padrão da casa:
        retry x3, detecção de sessão expirada (Content-Type HTML) e unwrap
        de JSON duplamente serializado (.NET WebPlan).
        """
        kwargs.setdefault("headers", self._recurso_glosa_headers())
        kwargs.setdefault("timeout", 60)

        for attempt in range(3):
            try:
                resp = self.session.request(method, url, **kwargs)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        logging.warning("RecursoGlosa retornou HTML (sessão expirada?). Refrescando sessão e retentando...")
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no RecursoGlosa (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    msg = data.get("Message") or data.get("ErrorMessage") or str(data)
                    raise ValueError(f"API Error RecursoGlosa: {msg}")
                return data
            except Exception as e:
                logging.error(f"Erro no RecursoGlosa ({url}: {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def get_recurso_glosa_capa(self, protocolo):
        """
        OP10 - GET /RecursoGlosa/Carregar?id={protocolo}
        Valida o acesso ao lote (capa) e devolve o JSON inicial, de onde se
        extrai Servicos.NumeroDePaginas (total de páginas de itens do lote).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/RecursoGlosa/Carregar"
        return self._recurso_glosa_request(
            "GET", url, params={"id": str(protocolo), "_": int(time.time() * 1000)}
        )

    def get_recurso_glosa_servicos(self, protocolo, pagina=1,
                                   apenas_recursando=False, apenas_sem_justificativa=False):
        """
        OP10 - GET /RecursoGlosa/PesquisarServicosLote
        Retorna {QuantidadePorPagina, NumeroDePaginas, Pagina, MensagemDeAte, Servicos[]}.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/RecursoGlosa/PesquisarServicosLote"
        params = {
            "idCapa": str(protocolo),
            "pagina": int(pagina),
            "apenasRecursando": "true" if apenas_recursando else "false",
            "apenasSemJustificativa": "true" if apenas_sem_justificativa else "false",
            "_": int(time.time() * 1000),
        }
        return self._recurso_glosa_request("GET", url, params=params)

    def post_salvar_digitacao_parcialmente(self, capa, servicos, pesquisar_recursos_salvos=False):
        """
        OP16 - POST /RecursoGlosa/SalvarDigitacaoParcialmente
        Grava as justificativas de recurso dos serviços do lote (capa).

        servicos: lista de dicts com Chave, ChaveUtServ, QuantidadeGlosada,
        ValorRecurso e Justificativa (mesma forma do payload do portal).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/RecursoGlosa/SalvarDigitacaoParcialmente"

        headers = self._recurso_glosa_headers()
        headers["Content-Type"] = "application/json;charset=UTF-8"

        payload = {
            "Capa": int(capa),
            "Servicos": servicos,
            "PesquisarRecursosSalvos": bool(pesquisar_recursos_salvos),
        }
        return self._recurso_glosa_request("POST", url, headers=headers, json=payload)

    def post_upload_temp_recurso_glosa(self, nome_arquivo, bytes_arquivo):
        """
        OP21 - POST /Upload/SendFile (multipart/form-data)
        Faz o upload temporário do PDF para a pasta Temp do servidor WebPlan.
        Retorna o PathFileName gerado pelo servidor (ex.: 'C:\\inetpub\\...\\temp\\...pdf').
        """
        from io import BytesIO

        url = "https://novowebplanipasgo.facilinformatica.com.br/Upload/SendFile"
        headers = self._recurso_glosa_headers()

        try:
            resp = self.session.post(
                url,
                files={"file": (nome_arquivo, BytesIO(bytes_arquivo), "application/pdf")},
                data={"uniqueTempFolderId": ""},
                headers=headers,
                timeout=30,
            )
            if resp.status_code in (403, 429) or any(b in resp.text.lower() for b in ["bloquead", "bloqueio"]):
                raise ValueError(f"Bloqueio momentâneo do portal IPASGO (HTTP {resp.status_code}): {resp.text[:200]}")

            if resp.status_code in (502, 503):
                raise ValueError(f"Portal IPASGO indisponível (HTTP {resp.status_code}): {resp.text[:200]}")

            if 'text/html' in resp.headers.get('Content-Type', ''):
                raise ValueError(
                    f"Sessão Rejeitada no Upload/SendFile (Retornou HTML). "
                    f"Status: {resp.status_code}. URL: {resp.url}"
                )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, str):
                data = json.loads(data)
            if isinstance(data, dict) and data.get("HasError", False):
                msg = data.get("Message") or data.get("ErrorMessage") or ""
                if any(b in msg.lower() for b in ["bloqueio", "bloqueado", "limite", "excedid"]):
                    raise ValueError(f"Bloqueio momentâneo do portal IPASGO: {msg}")
                raise ValueError(f"API Error Upload/SendFile: {msg}")

            path_file_name = data.get("Data") if isinstance(data, dict) else None
            if not path_file_name:
                raise ValueError(f"Upload/SendFile não retornou caminho temporário do arquivo. Resposta: {data}")

            return str(path_file_name)
        except Exception as e:
            logging.error(f"Erro no Upload/SendFile do RecursoGlosa ({nome_arquivo}): {e}")
            raise e

    def post_save_file_recurso_glosa(self, protocolo, path_file_name, file_name):
        """
        OP21 - POST /RecursoGlosa/SaveFile
        Vincula o arquivo previamente enviado ao Temp ao protocolo de recurso de glosa.
        O payload é 'param' contendo o JSON em Base64 UTF-8 (mimetizando cryptography(model)).
        """
        import base64

        url = "https://novowebplanipasgo.facilinformatica.com.br/RecursoGlosa/SaveFile"
        headers = self._recurso_glosa_headers()
        headers["Content-Type"] = "application/json;charset=UTF-8"

        model = {
            "NumeroProtocolo": int(protocolo),
            "PathFileName": str(path_file_name),
            "FileName": str(file_name),
        }
        json_compacto = json.dumps(model, separators=(",", ":"), ensure_ascii=False)
        param_b64 = base64.b64encode(json_compacto.encode("utf-8")).decode("ascii")

        payload = {"param": param_b64}

        try:
            resp = self.session.post(
                url,
                json=payload,
                headers=headers,
                timeout=30,
            )
            if resp.status_code in (403, 429) or any(b in resp.text.lower() for b in ["bloquead", "bloqueio"]):
                raise ValueError(f"Bloqueio momentâneo do portal IPASGO (HTTP {resp.status_code}): {resp.text[:200]}")

            if resp.status_code in (502, 503):
                raise ValueError(f"Portal IPASGO indisponível (HTTP {resp.status_code}): {resp.text[:200]}")

            if 'text/html' in resp.headers.get('Content-Type', ''):
                raise ValueError(
                    f"Sessão Rejeitada no RecursoGlosa/SaveFile (Retornou HTML). "
                    f"Status: {resp.status_code}. URL: {resp.url}"
                )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, str):
                data = json.loads(data)
            if isinstance(data, dict) and data.get("HasError", False):
                msg = data.get("Message") or data.get("ErrorMessage") or ""
                if any(b in msg.lower() for b in ["bloqueio", "bloqueado", "limite", "excedid"]):
                    raise ValueError(f"Bloqueio momentâneo do portal IPASGO: {msg}")
                raise ValueError(f"API Error RecursoGlosa/SaveFile: {msg}")

            return data
        except Exception as e:
            logging.error(f"Erro no RecursoGlosa/SaveFile (protocolo {protocolo}, arquivo {file_name}): {e}")
            raise e

    def get_anexos_recurso_glosa(self, protocolo):
        """
        OP21 - GET /RecursoGlosa/GetAnexos?chaveCapa={protocolo}
        Retorna lista de anexos vinculados ao protocolo no portal.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/RecursoGlosa/GetAnexos"
        headers = self._recurso_glosa_headers()
        headers["Accept"] = "*/*"

        try:
            resp = self.session.get(
                url,
                params={"chaveCapa": str(protocolo)},
                headers=headers,
                timeout=30,
            )
            if resp.status_code in (403, 429) or any(b in resp.text.lower() for b in ["bloquead", "bloqueio"]):
                raise ValueError(f"Bloqueio momentâneo do portal IPASGO (HTTP {resp.status_code}): {resp.text[:200]}")

            if resp.status_code in (502, 503):
                raise ValueError(f"Portal IPASGO indisponível (HTTP {resp.status_code}): {resp.text[:200]}")

            if 'text/html' in resp.headers.get('Content-Type', ''):
                raise ValueError(
                    f"Sessão Rejeitada no RecursoGlosa/GetAnexos (Retornou HTML). "
                    f"Status: {resp.status_code}. URL: {resp.url}"
                )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, str):
                data = json.loads(data)
            return data if isinstance(data, list) else []
        except Exception as e:
            logging.error(f"Erro no RecursoGlosa/GetAnexos (protocolo {protocolo}): {e}")
            raise e


    # ── Conferência de Faturamento (OP17 importação / OP18 confirmação) ──

    def _conferencia_headers(self, form=False):
        headers = {
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": "https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/Index",
        }
        if form:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        return headers

    def get_conferencia_procedimentos(self, protocolo):
        """
        OP17 - GET /ConferenciaFaturamento/ObterProcedimentos?protocolo={p}&_={ms}

        Cache-buster `_` = timestamp no momento da requisição (mesma forma do
        portal). Retorna o JSON completo: {LimiteDiasFaturamento, Capa:{...
        Guias:[{... Itens:[...]}]}, HasError, Message}.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/ObterProcedimentos"
        params = {
            "protocolo": str(protocolo),
            "_": int(time.time() * 1000),
        }
        for attempt in range(3):
            try:
                resp = self.session.get(
                    url, params=params, headers=self._conferencia_headers(), timeout=120
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        logging.warning("ObterProcedimentos retornou HTML (sessão expirada?). Refrescando...")
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no ObterProcedimentos (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error ObterProcedimentos: {data.get('Message')}")
                return data
            except Exception as e:
                logging.error(f"Erro no ObterProcedimentos (protocolo {protocolo}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def post_conferir_item(self, id_servico, status, id_detalhe=None):
        """
        OP18 - POST /ConferenciaFaturamento/ConferirItem (form-urlencoded)

        status: 'Aceito' | 'Recusado' | 'Pendente' (domínio do novo portal).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/ConferirItem"
        payload = {
            "idServico": id_servico,
            "idDetalhe": id_detalhe if id_detalhe is not None else "",
            "status": status,
        }
        for attempt in range(3):
            try:
                resp = self.session.post(
                    url, data=payload, headers=self._conferencia_headers(form=True), timeout=60
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no ConferirItem (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error ConferirItem: {data.get('Message')}")
                return data
            except Exception as e:
                logging.error(f"Erro no ConferirItem (idServico {id_servico}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def post_editar_data_realizacao(self, codigo_prestador, id_servico, data_realizacao_br, id_detalhe=None):
        """
        OP18 - POST /ConferenciaFaturamento/EditarDataRealizacao (form-urlencoded)

        codigo_prestador: código SEM dígito verificador (ex.: '01889' de '01889-2').
        data_realizacao_br: 'dd/MM/yyyy' (URL-encoded pelo requests).
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/EditarDataRealizacao"
        payload = {
            "codigoPrestador": str(codigo_prestador),
            "idServico": id_servico,
            "idDetalhe": id_detalhe if id_detalhe is not None else "",
            "dataRealizacao": data_realizacao_br,
        }
        for attempt in range(3):
            try:
                resp = self.session.post(
                    url, data=payload, headers=self._conferencia_headers(form=True), timeout=60
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no EditarDataRealizacao (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error EditarDataRealizacao: {data.get('Message')}")
                return data
            except Exception as e:
                logging.error(f"Erro no EditarDataRealizacao (idServico {id_servico}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def get_listar_anexos_guia(self, capa_lote_id, numero_guia):
        """
        OP17 - GET /ConferenciaFaturamento/ListarAnexosGuia
          ?capaLoteId={protocolo}&numeroGuiaOperadora={guia}&_={ms}

        Retorna o JSON do portal: {Data: [{Id, Data, Excluido, Nome, Tamanho, ...}], HasError, Message}.
        """
        url = "https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/ListarAnexosGuia"
        params = {
            "capaLoteId": str(capa_lote_id),
            "numeroGuiaOperadora": str(numero_guia),
            "_": int(time.time() * 1000),
        }
        for attempt in range(3):
            try:
                resp = self.session.get(
                    url, params=params, headers=self._conferencia_headers(), timeout=60
                )
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no ListarAnexosGuia (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error ListarAnexosGuia: {data.get('Message')}")
                return data
            except Exception as e:
                logging.error(f"Erro no ListarAnexosGuia (guia {numero_guia}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(2)

    def post_anexar_arquivo_guia(self, capa_lote_id, numero_guia, nome_arquivo, bytes_arquivo):
        """
        OP19 - POST /ConferenciaFaturamento/AnexarArquivoGuia (multipart/form-data)

        Upload do PDF como campo 'arquivo' (filename original preservado), com a
        guia e a capa na query string — mesmo formato do envio feito pelo portal:
          POST AnexarArquivoGuia?capaLoteId={protocolo}&numeroGuiaOperadora={guia}

        Primeiro multipart do WebPlanClient: NÃO setar Content-Type manualmente
        (o requests gera o boundary). Bytes são re-envolvoltos em BytesIO a cada
        tentativa porque o stream se consome no POST.
        """
        from io import BytesIO

        url = "https://novowebplanipasgo.facilinformatica.com.br/ConferenciaFaturamento/AnexarArquivoGuia"
        params = {
            "capaLoteId": str(capa_lote_id),
            "numeroGuiaOperadora": str(numero_guia),
        }
        headers = self._conferencia_headers()  # sem form=True: sem Content-Type

        # Sem loop interno de retry: cada execução do job OP19 equivale a 1 tentativa
        # controlada pelo dispatcher (máx 3 tentativas antes de abortar).
        try:
            resp = self.session.post(
                url,
                params=params,
                files={"arquivo": (nome_arquivo, BytesIO(bytes_arquivo), "application/pdf")},
                headers=headers,
                timeout=30,
            )
            if resp.status_code in (403, 429) or ("bloquead" in resp.text.lower() or "bloqueio" in resp.text.lower()):
                raise ValueError(f"Bloqueio momentâneo do portal IPASGO (HTTP {resp.status_code}): {resp.text[:200]}")

            if resp.status_code in (502, 503):
                # Indisponibilidade (gateway) não é bloqueio, mas também justifica pausar a fila.
                raise ValueError(f"Portal IPASGO indisponível (HTTP {resp.status_code}): {resp.text[:200]}")

            if 'text/html' in resp.headers.get('Content-Type', ''):
                # 401/500 com HTML = sessão rejeitada ou erro do servidor — o rótulo
                # antigo ("Bloqueio momentâneo") induzia diagnóstico errado.
                raise ValueError(
                    f"Sessão Rejeitada no AnexarArquivoGuia (Retornou HTML). "
                    f"Status: {resp.status_code}. URL: {resp.url}"
                )
            resp.raise_for_status()
            data = resp.json()
            if isinstance(data, str):
                data = json.loads(data)
            if isinstance(data, dict) and data.get("HasError", False):
                msg = data.get("Message") or data.get("ErrorMessage") or ""
                if any(b in msg.lower() for b in ["bloqueio", "bloqueado", "limite", "excedid"]):
                    raise ValueError(f"Bloqueio momentâneo do portal IPASGO: {msg}")
                raise ValueError(f"API Error AnexarArquivoGuia: {msg}")
            return data
        except Exception as e:
            logging.error(
                f"Erro no AnexarArquivoGuia (guia {numero_guia}, arquivo {nome_arquivo}): {e}"
            )
            raise e

    # ── Nota Fiscal / Fatura (OP23) e Cancelamento de guia (OP24) ──

    def get_dados_nota_fatura(self, fatura, codigo_entidade, tipo_entidade, referer=None):
        """
        OP23 - POST /Relatorios/GetDadosNotaFatura (application/x-www-form-urlencoded)

        Dados da fatura/NF no WebPlan: chave = nº da fatura (ex. '1915273'),
        codigoEntidade = prefixo do CódigoPrestador (ex. '00631'), tipoEntidade
        = '2'. Validado ao vivo em 19/12/2026 (sem token anti-forgery; a
        proteção é a sessão). Leitura apenas — não emite nota.
        """
        url = f"{BASE_PORTAL}/Relatorios/GetDadosNotaFatura"
        headers = {
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "X-Requested-With": "XMLHttpRequest",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Referer": referer or f"{BASE_PORTAL}/GuiasTISS/Relatorios/ViewRelatorioServicos",
        }
        payload = {
            "chave": str(fatura),
            "codigoEntidade": str(codigo_entidade),
            "tipoEntidade": str(tipo_entidade),
        }

        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=payload, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no GetDadosNotaFatura (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error GetDadosNotaFatura: {data.get('Message') or data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no GetDadosNotaFatura (fatura {fatura}): {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)

    def cancelar_guia(self, campos, referer=None):
        """
        OP24 - POST /LocalizarProcedimentos/Cancelar (application/x-www-form-urlencoded)

        `campos` é uma LISTA de pares (chave, valor) na ordem do viewmodel da
        tela LocalizarProcedimentos (~489 pares no HAR de referência:
        escalares da guia + ChavesUtLib[]/Situacoes[]/Itens[i][campo] + flags
        de tela). Lista (e não dict) preserva ordem e chaves repetidas
        (ChavesUtLib[] etc.), como na serialização do jQuery. Sem token
        anti-forgery; a proteção é a sessão. Resposta de sucesso:
        {"Guias":[{"NumeroGuiaPrestador":…,"StatusCancelamentoGuia":0}],…}.
        """
        url = f"{BASE_PORTAL}/LocalizarProcedimentos/Cancelar"
        headers = self._localizar_headers()
        headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"
        if referer:
            headers["Referer"] = referer

        for attempt in range(3):
            try:
                resp = self.session.post(url, headers=headers, data=campos, timeout=60)
                if 'text/html' in resp.headers.get('Content-Type', ''):
                    if attempt < 2:
                        self.refresh_session()
                        time.sleep(2)
                        continue
                    raise ValueError(
                        f"Sessão Rejeitada no Cancelar (Retornou HTML). "
                        f"Status: {resp.status_code}. URL: {resp.url}"
                    )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, str):
                    data = json.loads(data)
                if isinstance(data, dict) and data.get("HasError", False):
                    raise ValueError(f"API Error Cancelar: {data.get('Message') or data.get('ErrorMessage')}")
                return data
            except Exception as e:
                logging.error(f"Erro no Cancelar de guia: {e}")
                if attempt == 2:
                    raise e
                time.sleep(3)
