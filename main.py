import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import uvicorn
from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from database import Database
from telegram_client import TelegramManager

db = Database()
tg = TelegramManager()
scan_task: asyncio.Task | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    await db.init()
    creds = await db.get_credentials()
    if creds:
        await tg.try_restore(creds["api_id"], creds["api_hash"])
    yield
    await tg.disconnect()


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


@app.get("/")
async def root(request: Request):
    if await tg.is_authorized():
        return RedirectResponse("/dashboard")
    return templates.TemplateResponse("index.html", {"request": request})


@app.get("/dashboard")
async def dashboard(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request})


# ── Auth ──────────────────────────────────────────────────────────────────────

@app.post("/api/auth/init")
async def auth_init(payload: dict):
    api_id = str(payload.get("api_id", "")).strip()
    api_hash = str(payload.get("api_hash", "")).strip()
    phone = str(payload.get("phone", "")).strip()
    if not all([api_id, api_hash, phone]):
        raise HTTPException(400, "Заполните все поля")
    try:
        phone_code_hash = await tg.send_code(int(api_id), api_hash, phone)
        await db.save_temp_auth(api_id, api_hash, phone, phone_code_hash)
        return {"status": "code_sent"}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/auth/verify")
async def auth_verify(payload: dict):
    code = str(payload.get("code", "")).strip()
    if not code:
        raise HTTPException(400, "Введите код")
    ta = await db.get_temp_auth()
    if not ta:
        raise HTTPException(400, "Сначала запросите код")
    try:
        result = await tg.sign_in(ta["api_id"], ta["api_hash"], ta["phone"], code, ta["phone_code_hash"])
        if result == "2fa_required":
            return {"status": "2fa_required"}
        await db.save_credentials(ta["api_id"], ta["api_hash"], ta["phone"])
        return {"status": "authenticated"}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/auth/2fa")
async def auth_2fa(payload: dict):
    password = payload.get("password", "")
    if not password:
        raise HTTPException(400, "Введите пароль")
    ta = await db.get_temp_auth()
    if not ta:
        raise HTTPException(400, "Нет активной сессии")
    try:
        await tg.verify_2fa(password)
        await db.save_credentials(ta["api_id"], ta["api_hash"], ta["phone"])
        return {"status": "authenticated"}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/auth/status")
async def auth_status():
    authorized = await tg.is_authorized()
    phone = None
    if authorized:
        creds = await db.get_credentials()
        phone = creds.get("phone") if creds else None
    return {"authenticated": authorized, "phone": phone}


@app.post("/api/auth/logout")
async def auth_logout():
    await tg.disconnect()
    await db.clear_credentials()
    Path("sessions/user.session").unlink(missing_ok=True)
    return {"status": "ok"}


# ── Groups ─────────────────────────────────────────────────────────────────────

@app.get("/api/groups")
async def get_groups():
    if not await tg.is_authorized():
        raise HTTPException(401, "Не авторизован")
    groups = await tg.get_groups()
    return {"groups": groups}


# ── Keywords ───────────────────────────────────────────────────────────────────

@app.get("/api/keywords")
async def get_keywords():
    return {"keywords": await db.get_keywords()}


@app.post("/api/keywords")
async def save_keywords(payload: dict):
    words = payload.get("keywords", [])
    await db.save_keywords(words)
    return {"status": "saved", "count": len(words)}


# ── Chat list ──────────────────────────────────────────────────────────────────

@app.get("/api/chats")
async def get_chats():
    chats = await db.get_chat_list()
    return {"chats": chats, "count": len(chats)}


@app.post("/api/chats/upload")
async def upload_chats(file: UploadFile = File(...)):
    content = await file.read()
    try:
        text = content.decode("utf-8")
    except Exception:
        text = content.decode("cp1251", errors="replace")
    # Нормализуем: убираем пустые строки и пробелы
    chats = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        # Поддерживаем форматы: @username, t.me/username, https://t.me/username, просто username
        if line.startswith("https://t.me/"):
            line = "@" + line[len("https://t.me/"):]
        elif line.startswith("t.me/"):
            line = "@" + line[len("t.me/"):]
        elif not line.startswith("@") and not line.lstrip("-").isdigit():
            line = "@" + line
        chats.append(line)
    await db.save_chat_list(chats)
    return {"status": "ok", "count": len(chats)}


@app.post("/api/chats/clear")
async def clear_chats():
    await db.clear_chat_list()
    return {"status": "ok"}


# ── Scan ───────────────────────────────────────────────────────────────────────

@app.post("/api/scan/start")
async def start_scan(payload: dict):
    global scan_task
    if not await tg.is_authorized():
        raise HTTPException(401, "Не авторизован")
    if scan_task and not scan_task.done():
        raise HTTPException(400, "Сканирование уже запущено")

    target_group = payload.get("target_group")
    limit = int(payload.get("limit", 50))
    skip_duplicates = bool(payload.get("skip_duplicates", True))
    date_from_str = payload.get("date_from", "")

    if not target_group:
        raise HTTPException(400, "Выберите группу")

    keywords = await db.get_keywords()
    if not keywords:
        raise HTTPException(400, "Добавьте ключевые слова")

    chat_list = await db.get_chat_list()

    date_from = None
    if date_from_str:
        try:
            date_from = datetime.strptime(date_from_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
        except ValueError:
            pass

    tg.reset_progress()
    scan_task = asyncio.create_task(
        tg.run_scan(keywords, target_group, limit, skip_duplicates, db, chat_list=chat_list, date_from=date_from)
    )
    return {"status": "started"}


@app.post("/api/scan/stop")
async def stop_scan():
    global scan_task
    tg.stop_scan()
    if scan_task and not scan_task.done():
        scan_task.cancel()
    return {"status": "stopped"}


@app.get("/api/scan/status")
async def scan_status():
    running = scan_task is not None and not scan_task.done()
    return {"running": running, **tg.get_progress()}


@app.get("/api/scan/messages")
async def scan_messages():
    return {"messages": tg.get_found_messages()}


# ── Analytics ──────────────────────────────────────────────────────────────────

@app.get("/api/analytics")
async def analytics():
    return await db.get_analytics()


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8002, reload=False)
