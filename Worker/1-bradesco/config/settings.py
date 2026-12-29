import os
from dotenv import find_dotenv, load_dotenv

# ENV_FILE permite alternar o arquivo de configuração (ex.: .env_local) sem
# alterar o comportamento padrão de produção (.env).
load_dotenv(find_dotenv(os.getenv("ENV_FILE", ".env")) or None)

# Portal de Autorização (Polimed/Orizon) — DOMÍNIO APEX, SEM www.
# Causa raiz (HAR 28/12/2026 + diag ao vivo): os cookies de sessão são
# HOST-ONLY (JSESSIONID@polimed.com.br) e o redirect do POST identificarUsuario
# manda para o APEX (302 -> polimed.com.br/authSSO). Navegar pelo www setava a
# sessão em www.polimed.com.br — a authSSO no apex chegava SEM sessão e era
# servida em "modo identificação" (sem a tela de senha). Pelo apex o fluxo
# 2 etapas funciona de primeira (validado ao vivo 2026-12-28).
PORTAL_URL = "https://polimed.com.br/autenticadorOrizon/loginAutenticador"

# URL da OP1 - Solicitar Autorização SADT
# (mesma correção de domínio: sessão do login vive no apex — ver PORTAL_URL)
OP1_URL = "https://polimed.com.br/autorize/prestadores/iframe/senha/solicitacao_senha_externa"

def get_runtime_settings():
    return {
        "BROWSER": os.getenv("BROWSER", "chrome"),
        "HEADLESS": os.getenv("HEADLESS", "false"),
        "TIMEOUT": int(os.getenv("TIMEOUT", "20")),
    }
