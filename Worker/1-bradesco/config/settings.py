import os
from dotenv import find_dotenv, load_dotenv

# ENV_FILE permite alternar o arquivo de configuração (ex.: .env_local) sem
# alterar o comportamento padrão de produção (.env).
load_dotenv(find_dotenv(os.getenv("ENV_FILE", ".env")) or None)

# Portal de Autorização (Polimed/Orizon)
PORTAL_URL = "https://www.polimed.com.br/autenticadorOrizon/loginAutenticador"

# URL da OP1 - Solicitar Autorização SADT
OP1_URL = "https://www.polimed.com.br/autorize/prestadores/iframe/senha/solicitacao_senha_externa"

def get_runtime_settings():
    return {
        "BROWSER": os.getenv("BROWSER", "chrome"),
        "HEADLESS": os.getenv("HEADLESS", "false"),
        "TIMEOUT": int(os.getenv("TIMEOUT", "20")),
    }
