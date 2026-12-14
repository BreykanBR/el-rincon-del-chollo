#!/usr/bin/env python3
"""
Asistente de configuracion: detecta el grupo, crea los temas por precio y
guarda chat_id + thread_id en config.json.

Antes de ejecutarlo:
  1. config.json existe y tiene el token del bot.
  2. El bot esta en el grupo como administrador con permiso "Gestionar temas".
  3. Has escrito cualquier mensaje en el grupo (p.ej. "hola") DESPUES de anadir el bot.
"""
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bot import CONFIG_PATH, Telegram  # noqa: E402

COLORES = [9367192, 16766590, 16749490, 16478047, 7322096, 13338331]

if not CONFIG_PATH.exists():
    shutil.copy(CONFIG_PATH.with_name("config.example.json"), CONFIG_PATH)
    sys.exit("He creado config.json. Pega el token de BotFather en \"token\" y vuelve a ejecutar.")

cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
tg = Telegram(cfg["token"])
yo = tg.call("getMe")
print(f"Bot conectado: @{yo['username']}")

if not cfg.get("chat_id"):
    grupos = {}
    for u in tg.call("getUpdates", allowed_updates=["message", "my_chat_member"]):
        m = u.get("message") or u.get("my_chat_member") or {}
        chat = m.get("chat", {})
        if chat.get("type") == "supergroup":
            grupos[chat["id"]] = chat.get("title")
    if not grupos:
        sys.exit("No veo ningun supergrupo. Escribe un mensaje en el grupo y vuelve a ejecutar.\n"
                 "(Si sigue sin salir: en BotFather > /mybots > Bot Settings > Group Privacy > Turn off)")
    if len(grupos) > 1:
        for i, (cid, t) in enumerate(grupos.items()):
            print(f"  {i}) {t} ({cid})")
        cid = list(grupos)[int(input("Numero del grupo: "))]
    else:
        cid = next(iter(grupos))
    cfg["chat_id"] = cid
    print(f"Grupo: {grupos[cid]} ({cid})")

chat = tg.call("getChat", chat_id=cfg["chat_id"])
if not chat.get("is_forum"):
    sys.exit("El grupo no tiene los Temas activados. Ajustes del grupo > Temas > activar, y repite.")

for i, r in enumerate(cfg["rangos"]):
    if r.get("thread_id"):
        print(f"Ya existe el tema '{r['nombre']}' ({r['thread_id']})")
        continue
    t = tg.call("createForumTopic", chat_id=cfg["chat_id"], name=r["nombre"],
                icon_color=COLORES[i % len(COLORES)])
    r["thread_id"] = t["message_thread_id"]
    print(f"Creado tema '{r['nombre']}' ({r['thread_id']})")

CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
print("\nListo. Ahora ejecuta:  python bot.py")
