import asyncio
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError, FloodWaitError
from telethon.tl.functions.messages import SearchGlobalRequest
from telethon.tl.types import Channel, Chat, InputMessagesFilterEmpty, InputPeerEmpty, InputPeerChannel, InputPeerChat

from filters import is_client_lead

SESSIONS_DIR = Path("sessions")
SESSIONS_DIR.mkdir(exist_ok=True)


class TelegramManager:
    def __init__(self):
        self._client = None
        self._running = False
        self._progress = {"forwarded": 0, "scanned": 0, "current_keyword": "", "error": "", "phase": ""}
        self._found_messages = []   # [{key, text, chat, forwarded}]
        self._key_to_idx = {}       # key -> index in _found_messages

    async def send_code(self, api_id: int, api_hash: str, phone: str) -> str:
        if self._client:
            await self._client.disconnect()
        self._client = TelegramClient(str(SESSIONS_DIR / "user"), api_id, api_hash)
        await self._client.connect()
        result = await self._client.send_code_request(phone)
        return result.phone_code_hash

    async def sign_in(self, api_id, api_hash, phone, code, phone_code_hash) -> str:
        if not self._client:
            self._client = TelegramClient(str(SESSIONS_DIR / "user"), int(api_id), api_hash)
            await self._client.connect()
        try:
            await self._client.sign_in(phone, code, phone_code_hash=phone_code_hash)
            return "authenticated"
        except SessionPasswordNeededError:
            return "2fa_required"

    async def verify_2fa(self, password: str):
        await self._client.sign_in(password=password)

    async def try_restore(self, api_id, api_hash):
        session_file = SESSIONS_DIR / "user.session"
        if not session_file.exists():
            return
        try:
            self._client = TelegramClient(str(SESSIONS_DIR / "user"), int(api_id), api_hash)
            await self._client.connect()
            if not await self._client.is_user_authorized():
                await self._client.disconnect()
                self._client = None
        except Exception:
            self._client = None

    async def is_authorized(self) -> bool:
        if not self._client:
            return False
        try:
            return await self._client.is_user_authorized()
        except Exception:
            return False

    async def disconnect(self):
        self._running = False
        if self._client:
            await self._client.disconnect()
            self._client = None

    async def get_groups(self) -> list:
        result = []
        async for dialog in self._client.iter_dialogs():
            ent = dialog.entity
            if isinstance(ent, (Channel, Chat)):
                result.append({
                    "id": str(dialog.id),
                    "name": dialog.name or "Без названия",
                    "type": "channel" if isinstance(ent, Channel) else "group",
                })
        return result

    def reset_progress(self):
        self._progress = {"forwarded": 0, "scanned": 0, "current_keyword": "", "error": "", "phase": ""}
        self._found_messages = []
        self._key_to_idx = {}

    def get_progress(self) -> dict:
        return dict(self._progress)

    def get_found_messages(self) -> list:
        return list(self._found_messages)

    def _register_found(self, key: str, text: str, chat: str):
        entry = {"key": key, "text": text[:300], "chat": chat, "forwarded": False}
        self._key_to_idx[key] = len(self._found_messages)
        self._found_messages.append(entry)

    def _mark_forwarded(self, key: str):
        idx = self._key_to_idx.get(key)
        if idx is not None:
            self._found_messages[idx]["forwarded"] = True

    def stop_scan(self):
        self._running = False

    async def run_scan(self, keywords: list, target_group_id: str, limit: int, skip_duplicates: bool, db, chat_list: list = None, date_from=None):
        self._running = True
        # collected: (msg_id, key, entity)  — entity хранится для пересылки
        collected = []
        seen = set()

        if skip_duplicates:
            seen = await db.get_forwarded_ids()

        print(f"[scan] date_from = {date_from!r}")

        def _date_ok(msg):
            if date_from is None:
                return True
            msg_date = getattr(msg, 'date', None)
            if msg_date is None:
                return True
            # Telethon может вернуть naive datetime — приводим к UTC
            if msg_date.tzinfo is None:
                from datetime import timezone as _tz
                msg_date = msg_date.replace(tzinfo=_tz.utc)
            return msg_date >= date_from

        def _add(msg, key, entity, chat_name):
            self._register_found(key, msg.text, chat_name)
            collected.append((msg.id, key, entity))
            seen.add(key)
            self._progress["scanned"] += 1

        try:
            # ── Фаза 1: Глобальный поиск ──────────────────────────────────
            self._progress["phase"] = "🌐 Глобальный поиск"
            for keyword in keywords:
                if not self._running or len(collected) >= limit:
                    break
                self._progress["current_keyword"] = keyword
                try:
                    result = await self._client(SearchGlobalRequest(
                        q=keyword,
                        filter=InputMessagesFilterEmpty(),
                        min_date=None,
                        max_date=None,
                        offset_rate=0,
                        offset_peer=InputPeerEmpty(),
                        offset_id=0,
                        limit=min(100, limit * 2),
                    ))
                    # Строим словари id→имя и id→entity из объектов результата
                    name_map = {}
                    entity_map = {}
                    for c in result.chats:
                        name_map[c.id] = getattr(c, 'title', None) or getattr(c, 'username', str(c.id))
                        entity_map[c.id] = c
                    for u in result.users:
                        name_map[u.id] = ' '.join(filter(None, [u.first_name, u.last_name])) or getattr(u, 'username', str(u.id))
                        entity_map[u.id] = u

                    for msg in result.messages:
                        if not self._running or len(collected) >= limit:
                            break
                        if not getattr(msg, 'text', None):
                            continue
                        if not _date_ok(msg):
                            continue
                        if not is_client_lead(msg.text):
                            continue
                        peer = msg.peer_id
                        peer_id_val = getattr(peer, 'channel_id', None) or getattr(peer, 'chat_id', None) or getattr(peer, 'user_id', None)
                        ent = entity_map.get(peer_id_val)
                        if ent is None:
                            continue
                        key = f"g_{peer_id_val}_{msg.id}"
                        if skip_duplicates and key in seen:
                            continue
                        _add(msg, key, ent, name_map.get(peer_id_val, str(peer_id_val)))
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 5)
                except Exception as e:
                    print(f"[global] '{keyword}': {e}")
                await asyncio.sleep(1.5)

            # ── Фаза 2: Загруженный список чатов ──────────────────────────
            if self._running and len(collected) < limit and chat_list:
                self._progress["phase"] = "📋 Список чатов"
                for chat_id in chat_list:
                    if not self._running or len(collected) >= limit:
                        break
                    try:
                        entity = await self._client.get_entity(chat_id)
                        chat_name = getattr(entity, 'title', None) or getattr(entity, 'username', str(chat_id))
                        for keyword in keywords:
                            if not self._running or len(collected) >= limit:
                                break
                            self._progress["current_keyword"] = f"{keyword} → {chat_name}"
                            try:
                                async for msg in self._client.iter_messages(entity, search=keyword, limit=20):
                                    if not getattr(msg, 'text', None):
                                        continue
                                    if not _date_ok(msg):
                                        continue
                                    if not is_client_lead(msg.text):
                                        continue
                                    key = f"cl_{chat_id}_{msg.id}"
                                    if skip_duplicates and key in seen:
                                        continue
                                    _add(msg, key, entity, chat_name)
                                    if len(collected) >= limit:
                                        break
                            except FloodWaitError as e:
                                await asyncio.sleep(e.seconds + 5)
                            except Exception as e:
                                print(f"[chatlist] {chat_id} '{keyword}': {e}")
                            await asyncio.sleep(0.5)
                    except Exception as e:
                        print(f"[chatlist] get_entity '{chat_id}': {e}")

            # ── Фаза 3: Подписанные чаты (top 30) ─────────────────────────
            if self._running and len(collected) < limit:
                self._progress["phase"] = "💬 Подписанные чаты"
                dialogs = []
                async for d in self._client.iter_dialogs(limit=30):
                    dialogs.append(d)

                for dialog in dialogs:
                    if not self._running or len(collected) >= limit:
                        break
                    dname = dialog.name or str(dialog.id)
                    for keyword in keywords:
                        if not self._running or len(collected) >= limit:
                            break
                        self._progress["current_keyword"] = f"{keyword} → {dname}"
                        try:
                            async for msg in self._client.iter_messages(dialog.entity, search=keyword, limit=5):
                                if not getattr(msg, 'text', None):
                                    continue
                                if not _date_ok(msg):
                                    continue
                                if not is_client_lead(msg.text):
                                    continue
                                key = f"c_{dialog.id}_{msg.id}"
                                if skip_duplicates and key in seen:
                                    continue
                                _add(msg, key, dialog.entity, dname)
                                if len(collected) >= limit:
                                    break
                        except Exception as e:
                            print(f"[chat] {dname} '{keyword}': {e}")
                        await asyncio.sleep(0.5)

            # ── Фаза 4: Пересылка ─────────────────────────────────────────
            self._progress["phase"] = "📤 Пересылка сообщений"

            # Ищем целевую группу в диалогах и явно строим InputPeer
            target = None
            async for dialog in self._client.iter_dialogs():
                if str(dialog.id) == str(target_group_id):
                    ent = dialog.entity
                    print(f"[TARGET] найдена: type={type(ent).__name__} id={getattr(ent,'id','?')} access_hash={getattr(ent,'access_hash','нет')} dialog.id={dialog.id}")
                    if isinstance(ent, Channel):
                        target = InputPeerChannel(ent.id, ent.access_hash)
                    elif isinstance(ent, Chat):
                        migrated = getattr(ent, 'migrated_to', None)
                        if migrated and getattr(migrated, 'channel_id', None):
                            # Группа мигрировала в суперчат — используем новый Channel
                            target = InputPeerChannel(migrated.channel_id, migrated.access_hash)
                            print(f"[TARGET] Chat мигрирован → Channel {migrated.channel_id}")
                        else:
                            target = InputPeerChat(ent.id)
                    else:
                        print(f"[TARGET] неизвестный тип: {type(ent)}")
                    break

            if target is None:
                print(f"[TARGET] группа {target_group_id} не найдена в диалогах!")
                self._progress["error"] = "Целевая группа не найдена. Нажмите ↻ Обновить и попробуйте снова."
                return

            print(f"[TARGET] InputPeer = {repr(target)}")

            for msg_id, key, from_entity in collected:
                if not self._running:
                    break
                # Шаг 1: получаем сообщение
                fresh = None
                try:
                    fresh = await self._client.get_messages(from_entity, ids=msg_id)
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 5)
                    continue
                except Exception as e:
                    print(f"[getmsg FAIL] {key}: {e}")
                    continue

                if not fresh or not getattr(fresh, 'text', None):
                    continue

                # Шаг 2: пересылаем (нативно — автор и время видны в шапке)
                chat_name = (getattr(from_entity, 'title', None)
                             or getattr(from_entity, 'username', None)
                             or str(getattr(from_entity, 'id', '?')))
                username = getattr(from_entity, 'username', None)
                entity_id = getattr(from_entity, 'id', None)
                date_str = fresh.date.strftime('%d.%m.%Y %H:%M') if fresh.date else '—'
                if username:
                    source_link = f"https://t.me/{username}/{msg_id}"
                elif isinstance(from_entity, Channel) and entity_id:
                    source_link = f"https://t.me/c/{entity_id}/{msg_id}"
                else:
                    source_link = None
                meta = f"🕐 {date_str} (UTC)\n📌 {chat_name}"
                if source_link:
                    meta += f"\n🔗 {source_link}"

                try:
                    await self._client.send_message(target, meta)
                    self._progress["forwarded"] += 1
                    self._mark_forwarded(key)
                    await db.record_forwarded(key, target_group_id)
                    await asyncio.sleep(0.5)
                except FloodWaitError as e:
                    await asyncio.sleep(e.seconds + 5)
                except Exception as e:
                    print(f"[sendmsg FAIL] {key}: {e}")

        except asyncio.CancelledError:
            pass
        except Exception as e:
            self._progress["error"] = str(e)
        finally:
            self._running = False
