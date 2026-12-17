"""Запуск только фикстур. Не поднимает сервер и не читает пользовательскую БД."""
import argparse
import os
from pathlib import Path
import sys

HERE=Path(__file__).resolve().parent
parser=argparse.ArgumentParser()
parser.add_argument("--backend", type=Path, default=HERE.parent)
parser.add_argument("--trace",type=Path)
opts, pytest_opts=parser.parse_known_args()
backend=opts.backend.resolve()
if not (backend/"main.py").is_file():
    parser.error("Нужен каталог backend приложения")
if opts.trace:
    os.environ["BOTFLOW_QA_ROUTE_TRACE"]=str(opts.trace.resolve())
os.environ.update(
    ENVIRONMENT="test", ALLOW_INSECURE_DEV_AUTH="false", PYTHON_DOTENV_DISABLED="1",
    MAIN_BOT_TOKEN="123456:offline_fixtures_only", MAIN_BOT_TG_ID="123456",
    WEBAPP_URL="https://example.test/", TG_WEBHOOK_URL="https://example.test",
    WEBHOOK_URL="https://example.test", SECRET_KEY="offline-tests",
    DATABASE_URL="sqlite+aiosqlite://", ENCRYPTION_KEY="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    ADMIN_TELEGRAM_IDS="99103", BILLING_ENABLED="false",
)
os.chdir(backend)
sys.path.insert(0,str(backend))
import pytest
raise SystemExit(pytest.main(["-q","-p","no:cacheprovider","--tb=short",str(HERE),*pytest_opts]))