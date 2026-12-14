#!/usr/bin/env python3
"""
Bot de ofertas de juegos de Nintendo Switch / Switch 2 para Telegram.

Fuentes:
  - Chollometro (RSS de chollos nuevos): cubre las tiendas grandes.
  - Lectura directa de tiendas (ver tiendas.py): Impact Game y TodoConsolas.

Cada oferta de un juego de Switch o Switch 2 se publica en el tema (topic)
del grupo que corresponde a su precio. Solo usa la libreria estandar de
Python 3.9+ (no hace falta pip install).

Uso:
    python bot.py            # bucle infinito, revisa cada N minutos
    python bot.py --once     # una sola pasada (para cron / tareas programadas)
    python bot.py --dry-run  # no envia nada, imprime lo que publicaria
    python bot.py --prueba   # publica ya 3 ofertas actuales, para comprobar que va
    python bot.py --fixtures carpeta --dry-run   # prueba con ficheros locales
"""
import argparse
import html
import json
import os
import re
import sqlite3
import sys
import time
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

# Si esta instalado "truststore" (py -m pip install truststore), se usan los
# certificados del sistema (Windows/macOS). Arregla el error
# CERTIFICATE_VERIFY_FAILED cuando un antivirus o proxy revisa el trafico HTTPS.
try:
    import truststore
    truststore.inject_into_ssl()
except ImportError:
    pass

BASE = Path(__file__).resolve().parent
CONFIG_PATH = BASE / "config.json"
DB_PATH = BASE / "vistos.sqlite3"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
PEPPER_NS = "{http://www.pepper.com/rss}"


# ---------------------------------------------------------------- utilidades
def norm(texto):
    """minusculas, sin tildes, sin espacios ni signos."""
    t = unicodedata.normalize("NFKD", texto or "").encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", t.lower())


def parse_precio(txt):
    """'55,29€' -> 55.29 ; '1.234,50€' -> 1234.5 ; 'GRATIS' -> 0.0"""
    if not txt:
        return None
    t = html.unescape(txt).strip().lower()
    if "gratis" in t or "free" in t:
        return 0.0
    t = re.sub(r"[^\d,\.]", "", t)
    if not t:
        return None
    if "," in t:  # formato espanol
        t = t.replace(".", "").replace(",", ".")
    try:
        return float(t)
    except ValueError:
        return None


def limpiar_html(s):
    s = re.sub(r"<[^>]+>", " ", s or "")
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def descargar(url, accept="*/*"):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept,
                                               "Accept-Language": "es-ES,es;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def cargar_config():
    if not CONFIG_PATH.exists():
        sys.exit("Falta config.json. Copia config.example.json a config.json y rellenalo "
                 "(o ejecuta setup.py).")
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


# Una "oferta" es un dict con:
#   clave      id unico para no repetir (si cambia el precio, cambia la clave)
#   fuente     nombre de la fuente (chollometro, impactgame...)
#   titulo, tienda, precio (float), precio_antes (float o None), link
#   texto      texto extra para detectar plataforma (opcional)
#   plataforma "Switch"/"Switch 2" si la fuente ya lo sabe (opcional)
#   estado     "Nuevo"/"Usado"/... (opcional)


# ---------------------------------------------------------- fuente: Chollometro
def ofertas_chollometro(xml_bytes):
    root = ET.fromstring(xml_bytes)
    for it in root.iter("item"):
        merch = it.find(PEPPER_NS + "merchant")
        guid = (it.findtext("guid") or it.findtext("link") or "").strip()
        yield {
            "clave": guid,
            "fuente": "chollometro",
            "titulo": (it.findtext("title") or "").strip(),
            "texto": limpiar_html(it.findtext("description"))[:400],
            "link": (it.findtext("link") or "").strip(),
            "tienda": merch.get("name", "").strip() if merch is not None else "",
            "precio": parse_precio(merch.get("price", "") if merch is not None else ""),
            "precio_antes": None,
            "imagen": (it.find("{http://search.yahoo.com/mrss/}content").get("url")
                       if it.find("{http://search.yahoo.com/mrss/}content") is not None else None),
        }


# ------------------------------------------------------------ clasificacion
RE_SWITCH2 = re.compile(r"switch\s*-?\s*2(?!\d)", re.I)
RE_SWITCH = re.compile(r"\bswitch\b|\bnsw\b", re.I)
RE_OTRAS = re.compile(r"\b(ps5|ps4|playstation|xbox|series x|pc\b|steam)", re.I)


def tienda_canonica(nombre, tiendas):
    n = norm(nombre)
    for canon, alias in tiendas.items():
        for a in [canon] + alias:
            if n == norm(a):  # exacto, para que "GameStop" no cuente como "GAME"
                return canon
    return None


def plataforma(of):
    """'Switch 2', 'Switch' o None."""
    if of.get("plataforma"):
        return of["plataforma"]
    titulo = of["titulo"]
    texto = titulo + " " + of.get("texto", "")
    if RE_SWITCH2.search(titulo):
        return "Switch 2"
    if RE_SWITCH.search(titulo):
        return "Switch"
    # El titulo no dice plataforma: miramos la descripcion, pero solo si el
    # titulo no nombra otra consola (evita "PS5 juego X ... tambien en Switch").
    if RE_OTRAS.search(titulo):
        return None
    if RE_SWITCH2.search(texto):
        return "Switch 2"
    if RE_SWITCH.search(texto):
        return "Switch"
    return None


def es_hardware(of, palabras):
    t = norm(of["titulo"])
    return any(norm(p) in t for p in palabras)


def rango_para(precio, rangos):
    for r in rangos:
        if precio < r["hasta"]:
            return r
    return rangos[-1]


# ------------------------------------------------------------------ Telegram
class Telegram:
    def __init__(self, token):
        self.base = f"https://api.telegram.org/bot{token}/"

    def call(self, metodo, **params):
        data = json.dumps(params).encode()
        for _ in range(5):
            req = urllib.request.Request(self.base + metodo, data=data,
                                         headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    return json.loads(r.read())["result"]
            except urllib.error.HTTPError as e:
                cuerpo = json.loads(e.read() or b"{}")
                espera = cuerpo.get("parameters", {}).get("retry_after")
                if e.code == 429 and espera:
                    time.sleep(espera + 1)
                    continue
                raise RuntimeError(f"Telegram {metodo}: {e.code} {cuerpo.get('description')}")
        raise RuntimeError(f"Telegram {metodo}: demasiados reintentos")


def euros(x):
    return "GRATIS" if x == 0 else f"{x:.2f}".replace(".", ",") + " €"


def formatear(of, plat):
    etiqueta = "🆕 Switch 2" if plat == "Switch 2" else "🎮 Switch"
    linea_precio = f"💶 <b>{euros(of['precio'])}</b>"
    antes = of.get("precio_antes")
    if antes and antes > of["precio"]:
        dto = round(100 * (1 - of["precio"] / antes))
        linea_precio += f"  <s>{euros(antes)}</s>  (-{dto}%)"
    linea_precio += f" en <b>{html.escape(of['tienda'])}</b>"
    extra = f"  · {html.escape(of['estado'])}" if of.get("estado") else ""
    return (
        f"<b>{html.escape(of['titulo'])}</b>\n"
        f"{linea_precio}\n"
        f"{etiqueta}{extra}  #{norm(of['tienda'])}\n\n"
        f"<a href=\"{html.escape(of['link'])}\">👉 Ver oferta</a>"
    )


# ------------------------------------------------------------------- Discord
COLORES_DISCORD = [0x2ECC71, 0xF1C40F, 0xE67E22, 0xE74C3C, 0x3498DB, 0x9B59B6]


def webhook_para(cfg, rango):
    """Webhook de Discord del canal de ese rango (o None si no hay Discord)."""
    hooks = cfg.get("discord_webhooks") or []
    i = cfg["rangos"].index(rango)
    return hooks[i] if i < len(hooks) and hooks[i] else None


DOMINIOS_TIENDA = {
    "GAME": "game.es", "Xtralife": "xtralife.com", "TodoConsolas": "todoconsolas.com",
    "Wakkap": "wakkap.com", "MediaMarkt": "mediamarkt.es", "Carrefour": "carrefour.es",
    "Fnac": "fnac.es", "Amazon": "amazon.es", "AliExpress": "aliexpress.com",
    "El Corte Inglés": "elcorteingles.es", "PcComponentes": "pccomponentes.com",
    "Impact Game": "impactgame.es", "Epic Games Store": "epicgames.com",
    "Steam": "store.steampowered.com", "GOG": "gog.com", "Itch.io": "itch.io",
    "Ubisoft": "ubisoft.com", "EA": "ea.com", "Prime Gaming": "gaming.amazon.com",
}
NOMBRE_SERVIDOR = "El Rincón del Chollo"


def logo_tienda(tienda):
    dom = DOMINIOS_TIENDA.get(tienda)
    return f"https://www.google.com/s2/favicons?domain={dom}&sz=128" if dom else None


def imagen_grande(url):
    """Chollometro da miniaturas de 150x150: pedimos una version grande."""
    if url and "static.chollometro.com" in url:
        return re.sub(r"/re/\d+x\d+/qt/\d+/", "/re/768x768/qt/80/", url)
    return url


ALTO_CARATULA = 170  # px; mas pequeno = mensajes mas compactos


def recortar_bordes(url):
    """Descarga la imagen y quita el marco blanco (o de color liso) que traen muchas
    caratulas. Devuelve bytes PNG/JPEG, o None si no se puede (sin Pillow, error...)."""
    try:
        from io import BytesIO
        from PIL import Image, ImageChops
    except ImportError:
        return None
    try:
        img = Image.open(BytesIO(descargar(url, "image/*"))).convert("RGB")
        fondo = Image.new("RGB", img.size, img.getpixel((0, 0)))
        diff = ImageChops.difference(img, fondo).convert("L").point(lambda v: 255 if v > 18 else 0)
        caja = diff.getbbox()
        if caja:
            img = img.crop(caja)
        if img.width < 40 or img.height < 40:
            return None
        img.thumbnail((ALTO_CARATULA * 2, ALTO_CARATULA))  # Discord no la agranda
        out = BytesIO()
        img.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:
        return None


def enviar_discord(webhook, of, plat, i_rango):
    precio = euros(of["precio"])
    desc = f"## 💶 {precio}"
    antes = of.get("precio_antes")
    if antes and antes > of["precio"]:
        dto = round(100 * (1 - of["precio"] / antes))
        desc += f"\n~~{euros(antes)}~~  **· -{dto}% de descuento**"
    consola = "🆕 Nintendo Switch 2" if plat == "Switch 2" else "🎮 Nintendo Switch"
    detalles = [consola]
    if of.get("estado"):
        detalles.append("📦 " + of["estado"])
    desc += "\n\n" + "   ·   ".join(detalles)
    desc += f"\n\n**[🛒 Ir a la oferta]({of['link']})**"
    autor = {"name": of["tienda"]}
    if logo_tienda(of["tienda"]):
        autor["icon_url"] = logo_tienda(of["tienda"])
    embed = {"author": autor, "title": of["titulo"][:256], "url": of["link"],
             "description": desc,
             "color": COLORES_DISCORD[i_rango % len(COLORES_DISCORD)],
             "footer": {"text": f"{NOMBRE_SERVIDOR} · Precios y stock pueden cambiar"},
             "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    imagen = None
    if of.get("imagen"):
        url = imagen_grande(of["imagen"])
        imagen = recortar_bordes(url)
        embed["image"] = {"url": "attachment://caratula.jpg" if imagen else url}
    enviar_webhook(webhook, embed, imagen)


def enviar_webhook(webhook, embed, imagen=None):
    payload = json.dumps({"username": NOMBRE_SERVIDOR, "embeds": [embed]})
    if imagen:
        limite = "----chollo" + str(int(time.time() * 1000))
        data = (f"--{limite}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
                f"Content-Type: application/json\r\n\r\n{payload}\r\n"
                f"--{limite}\r\nContent-Disposition: form-data; name=\"files[0]\"; "
                f"filename=\"caratula.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n").encode()
        data += imagen + f"\r\n--{limite}--\r\n".encode()
        tipo = f"multipart/form-data; boundary={limite}"
    else:
        data, tipo = payload.encode(), "application/json"
    for _ in range(5):
        req = urllib.request.Request(webhook, data=data, headers={
            "Content-Type": tipo,
            "User-Agent": "DiscordBot (https://github.com/BreykanBR/el-rincon-del-chollo, 1.0)"})
        try:
            with urllib.request.urlopen(req, timeout=30):
                return
        except urllib.error.HTTPError as e:
            cuerpo = json.loads(e.read() or b"{}")
            if e.code == 429:
                time.sleep(float(cuerpo.get("retry_after", 2)) + 0.5)
                continue
            raise RuntimeError(f"Discord: {e.code} {cuerpo.get('message')}")
    raise RuntimeError("Discord: demasiados reintentos")


# --------------------------------------------------------------------- core
def abrir_db(ruta=DB_PATH):
    db = sqlite3.connect(ruta)
    db.execute("CREATE TABLE IF NOT EXISTS vistos (guid TEXT PRIMARY KEY, ts INTEGER)")
    db.execute("CREATE TABLE IF NOT EXISTS fuentes (nombre TEXT PRIMARY KEY)")
    return db


def procesar(cfg, tg, db, ofertas, dry_run=False, silenciar=frozenset(), limite=None,
             ignorar_vistos=False):
    """silenciar: fuentes que se leen por primera vez; se memorizan sin publicar."""
    publicados = 0
    for of in ofertas:
        if limite is not None and publicados >= limite:
            break
        clave = of["clave"]
        if not clave or (not ignorar_vistos and
                         db.execute("SELECT 1 FROM vistos WHERE guid=?", (clave,)).fetchone()):
            continue
        db.execute("INSERT OR IGNORE INTO vistos VALUES (?, ?)", (clave, int(time.time())))

        tienda = tienda_canonica(of["tienda"], cfg["tiendas"])
        if cfg.get("solo_tiendas_de_la_lista", True) and not tienda:
            continue
        of["tienda"] = tienda or of["tienda"] or "Otra tienda"
        plat = plataforma(of)
        if not plat or es_hardware(of, cfg["excluir_si_titulo_contiene"]):
            continue
        if of["precio"] is None:
            continue
        if of["fuente"] in silenciar:
            continue  # primera lectura de esta fuente: no inundar el grupo

        rango = rango_para(of["precio"], cfg["rangos"])
        if dry_run:
            antes = f" (antes {of['precio_antes']:.2f})" if of.get("precio_antes") else ""
            print(f"[{rango['nombre']}] {plat} | {of['tienda']} | "
                  f"{of['precio']:.2f}€{antes} | {of['titulo']}")
        else:
            errores = []
            if tg:
                params = dict(chat_id=cfg["chat_id"], text=formatear(of, plat), parse_mode="HTML",
                              link_preview_options={"url": of["link"], "prefer_large_media": True})
                if rango.get("thread_id"):
                    params["message_thread_id"] = rango["thread_id"]
                try:
                    tg.call("sendMessage", **params)
                except Exception as e:
                    errores.append(e)
            webhook = webhook_para(cfg, rango)
            if webhook:
                try:
                    enviar_discord(webhook, of, plat, cfg["rangos"].index(rango))
                except Exception as e:
                    errores.append(e)
            if errores and len(errores) == bool(tg) + bool(webhook):
                raise errores[0]  # fallaron todos los destinos
            for e in errores:
                print("ERROR enviando:", e, file=sys.stderr, flush=True)
            time.sleep(3)
        publicados += 1
    db.commit()
    return publicados


# ------------------------------------------------- juegos gratis de PC (extra)
GAMERPOWER_URL = "https://www.gamerpower.com/api/giveaways?platform=pc&type=game"


def gratis_pc(fixtures=None):
    """Juegos de PC gratis para quedartelos (Epic, Steam, GOG...) via GamerPower."""
    if fixtures:
        f = Path(fixtures) / "gamerpower.json"
        datos = json.loads(f.read_text()) if f.exists() else []
    else:
        datos = json.loads(descargar(GAMERPOWER_URL, "application/json"))
    for g in datos if isinstance(datos, list) else []:
        if g.get("status", "Active") != "Active":
            continue
        yield {
            "clave": f"gamerpower:{g['id']}",
            "titulo": html.unescape(g.get("title", "")),
            "plataformas": g.get("platforms", ""),
            "valor": g.get("worth", ""),
            "fin": g.get("end_date", ""),
            "link": g.get("open_giveaway_url") or g.get("gamerpower_url", ""),
            "imagen": g.get("image") or g.get("thumbnail"),
        }


def tienda_gratis(plataformas):
    for nombre, clave in [("Epic Games Store", "epic"), ("Steam", "steam"), ("GOG", "gog"),
                          ("Itch.io", "itch"), ("Ubisoft", "ubisoft"), ("EA", "ea app"),
                          ("Prime Gaming", "prime")]:
        if clave in plataformas.lower():
            return nombre
    return "PC"


def embed_gratis(g):
    titulo = re.sub(r"\s*\((Epic Games|Steam|GOG|Itch\.io|Ubisoft|Prime Gaming)\)", "",
                    g["titulo"])
    titulo = re.sub(r"\s*Giveaway\s*$", "", titulo, flags=re.I).strip()
    tienda = tienda_gratis(g["plataformas"])
    desc = "## 🎁 GRATIS"
    if g["valor"] not in ("", "N/A"):
        desc += f"  ~~{g['valor']}~~"
    desc += "\nEs tuyo para siempre si lo reclamas a tiempo."
    try:
        fin = time.mktime(time.strptime(g["fin"], "%Y-%m-%d %H:%M:%S"))
        desc += f"\n\n⏳ **Termina <t:{int(fin)}:R>** (<t:{int(fin)}:f>)"
    except (ValueError, TypeError):
        pass
    desc += f"\n\n**[🕹️ Conseguirlo gratis]({g['link']})**"
    autor = {"name": f"🖥️ PC · {tienda}"}
    if logo_tienda(tienda):
        autor["icon_url"] = logo_tienda(tienda)
    embed = {"author": autor, "title": titulo[:256], "url": g["link"], "description": desc,
             "color": 0x9B59B6,
             "footer": {"text": f"{NOMBRE_SERVIDOR} · Juegos gratis de PC"},
             "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    if g.get("imagen"):
        embed["image"] = {"url": g["imagen"]}
    return embed


def gratis_activo(cfg, dry_run):
    conf = cfg.get("gratis_pc") or {}
    return bool(dry_run or os.environ.get("DISCORD_WEBHOOK_GRATIS")
                or conf.get("discord_webhook") or conf.get("telegram_thread_id"))


def publicar_gratis(cfg, tg, db, items, dry_run=False, silenciar=False, limite=None,
                    ignorar_vistos=False):
    conf = cfg.get("gratis_pc") or {}
    hook = os.environ.get("DISCORD_WEBHOOK_GRATIS") or conf.get("discord_webhook")
    hilo = conf.get("telegram_thread_id")
    n = 0
    for g in items:
        if limite is not None and n >= limite:
            break
        if not ignorar_vistos and \
                db.execute("SELECT 1 FROM vistos WHERE guid=?", (g["clave"],)).fetchone():
            continue
        db.execute("INSERT OR IGNORE INTO vistos VALUES (?, ?)", (g["clave"], int(time.time())))
        if silenciar:
            continue
        fin = g["fin"] if g["fin"] and g["fin"] != "N/A" else "sin fecha"
        valor = f"~~{g['valor']}~~ → **GRATIS**" if g["valor"] not in ("", "N/A") else "**GRATIS**"
        if dry_run:
            print(f"[Gratis PC] {g['titulo']} | {g['plataformas']} | hasta {fin}")
        else:
            if hook:
                enviar_webhook(hook, embed_gratis(g))
            if tg and hilo:
                tg.call("sendMessage", chat_id=cfg["chat_id"], message_thread_id=hilo,
                        parse_mode="HTML",
                        text=(f"🎁 <b>{html.escape(g['titulo'])}</b>\n"
                              f"GRATIS para PC · {html.escape(g['plataformas'])}\n"
                              f"⏳ Hasta: {html.escape(fin)}\n\n"
                              f"<a href=\"{html.escape(g['link'])}\">👉 Conseguirlo</a>"),
                        link_preview_options={"url": g["link"], "prefer_large_media": True})
            time.sleep(2)
        n += 1
    db.commit()
    return n


def recoger(cfg, fixtures=None):
    """Devuelve {fuente: [ofertas]} de todas las fuentes activas."""
    import tiendas  # lectores de tiendas directas
    resultado = {}
    try:
        if fixtures:
            f = Path(fixtures) / "chollometro.xml"
            xmls = [f.read_bytes()] if f.exists() else []
        else:
            xmls = [descargar(u) for u in cfg["feeds"]]
        resultado["chollometro"] = [o for x in xmls for o in ofertas_chollometro(x)]
    except Exception as e:
        print("ERROR leyendo Chollometro:", e, file=sys.stderr, flush=True)
    for nombre in cfg.get("tiendas_directas", []):
        lector = tiendas.LECTORES.get(nombre)
        if not lector:
            print(f"Aviso: no hay lector para '{nombre}'", file=sys.stderr)
            continue
        try:
            resultado[nombre] = list(lector(fixtures))
        except Exception as e:  # una tienda caida no para al resto
            print(f"ERROR leyendo {nombre}:", e, file=sys.stderr, flush=True)
    return resultado


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fixtures", help="carpeta con ficheros locales para pruebas")
    ap.add_argument("--prueba", action="store_true",
                    help="publica ahora 3 ofertas actuales (aunque ya se hayan visto) y sale")
    ap.add_argument("--todas", action="store_true",
                    help="publica TODAS las ofertas actuales (aunque ya se hayan visto) y sale")
    args = ap.parse_args()

    cfg = cargar_config()
    # En GitHub Actions el token llega como secreto, no en config.json
    cfg["token"] = os.environ.get("TELEGRAM_TOKEN") or cfg.get("token", "")
    if os.environ.get("TELEGRAM_CHAT_ID"):
        cfg["chat_id"] = int(os.environ["TELEGRAM_CHAT_ID"])
    # Discord: en GitHub llegan como secreto DISCORD_WEBHOOKS (una URL por linea,
    # en el mismo orden que los rangos)
    if os.environ.get("DISCORD_WEBHOOKS", "").strip():
        cfg["discord_webhooks"] = os.environ["DISCORD_WEBHOOKS"].split()
    tg = None if args.dry_run or not cfg["token"] else Telegram(cfg["token"])
    if not args.dry_run and not tg and not cfg.get("discord_webhooks"):
        sys.exit("No hay destino: pon el token de Telegram o los webhooks de Discord.")

    if args.prueba:
        if tg:
            yo = tg.call("getMe")
            print(f"Bot: @{yo['username']}  |  grupo (chat_id): {cfg['chat_id']}", flush=True)
        print("Modo prueba: buscando ofertas actuales...", flush=True)
        n = 0
        for fuente, ofertas in recoger(cfg, args.fixtures).items():
            n += procesar(cfg, tg, abrir_db(":memory:"), ofertas, args.dry_run, limite=3 - n)
            if n >= 3:
                break
        if gratis_activo(cfg, args.dry_run):
            n += publicar_gratis(cfg, tg, abrir_db(":memory:"), gratis_pc(args.fixtures),
                                 args.dry_run, limite=1)
        print(f"Publicadas {n} ofertas de prueba. Mira Telegram / Discord." if n else
              "No he encontrado ofertas de Switch ahora mismo en ninguna fuente.")
        return

    db = abrir_db()

    if args.todas:
        n = 0
        for fuente, ofertas in recoger(cfg, args.fixtures).items():
            n += procesar(cfg, tg, db, ofertas, args.dry_run, ignorar_vistos=True)
            db.execute("INSERT OR IGNORE INTO fuentes VALUES (?)", (fuente,))
        if gratis_activo(cfg, args.dry_run):
            n += publicar_gratis(cfg, tg, db, gratis_pc(args.fixtures), args.dry_run,
                                 ignorar_vistos=True)
            db.execute("INSERT OR IGNORE INTO fuentes VALUES ('gamerpower')")
        db.commit()
        print(f"Publicadas {n} ofertas actuales.", flush=True)
        return

    while True:
        por_fuente = recoger(cfg, args.fixtures)
        iniciadas = {r[0] for r in db.execute("SELECT nombre FROM fuentes")}
        silenciar = set()
        if not cfg.get("publicar_en_primer_arranque", False) and not args.fixtures:
            silenciar = {f for f in por_fuente if f not in iniciadas}
        total = 0
        for fuente, ofertas in por_fuente.items():
            try:
                total += procesar(cfg, tg, db, ofertas, args.dry_run, silenciar)
            except Exception as e:
                print(time.strftime("%H:%M:%S"), f"ERROR publicando {fuente}:", e,
                      file=sys.stderr, flush=True)
                continue
            db.execute("INSERT OR IGNORE INTO fuentes VALUES (?)", (fuente,))
        if gratis_activo(cfg, args.dry_run):
            try:
                primera = "gamerpower" not in iniciadas and not args.fixtures and \
                    not cfg.get("publicar_en_primer_arranque", False)
                total += publicar_gratis(cfg, tg, db, gratis_pc(args.fixtures),
                                         args.dry_run, primera)
                db.execute("INSERT OR IGNORE INTO fuentes VALUES ('gamerpower')")
                if primera:
                    silenciar.add("gamerpower")
            except Exception as e:
                print(time.strftime("%H:%M:%S"), "ERROR juegos gratis PC:", e,
                      file=sys.stderr, flush=True)
        db.commit()
        msg = f"ofertas publicadas: {total}"
        if silenciar:
            msg += f" (primera lectura de {', '.join(sorted(silenciar))}: memorizadas sin publicar)"
        print(time.strftime("%H:%M:%S"), msg, flush=True)
        if args.once or args.fixtures:
            break
        time.sleep(cfg.get("intervalo_minutos", 5) * 60)


if __name__ == "__main__":
    main()
