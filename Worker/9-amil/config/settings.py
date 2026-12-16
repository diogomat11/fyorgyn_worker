import os
from dotenv import find_dotenv, load_dotenv

# ENV_FILE permite alternar o arquivo de configuração (ex.: .env_local) sem
# alterar o comportamento padrão de produção (.env).
load_dotenv(find_dotenv(os.getenv("ENV_FILE", ".env")) or None)

# Portal do prestador AMIL (fonte de verdade das URLs: config/constants.py)
PORTAL_URL = "https://credenciado.amil.com.br/login"

# Credenciais de fallback via env (o padrão do projeto é user_convenios no banco)
USUARIO = os.getenv("AMIL_USER", "")
SENHA = os.getenv("AMIL_PASS", "")


def get_runtime_settings():
    return {
        "BROWSER": os.getenv("BROWSER", "chrome"),
        "HEADLESS": os.getenv("HEADLESS", "false"),
        "TIMEOUT": int(os.getenv("TIMEOUT", "20")),
    }
