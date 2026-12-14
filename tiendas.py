"""
Lectores directos de tiendas que no siempre salen en Chollometro.

Cada lector devuelve ofertas (dicts, ver bot.py) de juegos de Switch / Switch 2
que la tienda marca como rebajados. La clave incluye el precio, asi que si una
oferta vuelve a bajar se publica otra vez.

Para anadir una tienda: escribe una funcion lector(fixtures=None) y anadela a
LECTORES; luego pon su nombre en "tiendas_directas" de config.json.
"""
import html
import json
import re
from pathlib import Path

from bot import descargar, parse_precio


# ------------------------------------------------------------- Impact Game
# WooCommerce: tiene una API publica de tienda que devuelve los productos en
# oferta en JSON, asi que no hay que leer HTML.
IMPACT_URL = ("https://impactgame.es/wp-json/wc/store/v1/products"
              "?on_sale=true&search=switch&per_page=100&page={page}")


def impactgame(fixtures=None):
    if fixtures:
        paginas = [json.loads((Path(fixtures) / "impactgame.json").read_text())]
    else:
        paginas = []
        for page in range(1, 4):
            datos = json.loads(descargar(IMPACT_URL.format(page=page), "application/json"))
            paginas.append(datos)
            if len(datos) < 100:
                break
    for datos in paginas:
        for p in datos:
            if not p.get("is_in_stock", True):
                continue
            pr = p.get("prices", {})
            div = 10 ** int(pr.get("currency_minor_unit", 2))
            try:
                precio = int(pr["price"]) / div
                antes = int(pr.get("regular_price") or 0) / div
            except (KeyError, ValueError):
                continue
            if not antes or precio >= antes:
                continue  # "on_sale" pero sin rebaja real
            cats = {c.get("slug", "") for c in p.get("categories", [])}
            plat = None
            if cats & {"switch2", "juegos-switch-2"}:
                plat = "Switch 2"
            elif cats & {"switch", "juegos-switch"}:
                plat = "Switch"
            imgs = p.get("images") or [{}]
            yield {
                "clave": f"impactgame:{p['id']}:{pr['price']}",
                "fuente": "impactgame",
                "titulo": html.unescape(p.get("name", "")),
                "tienda": "Impact Game",
                "precio": precio,
                "precio_antes": antes,
                "link": p.get("permalink", ""),
                "imagen": imgs[0].get("src"),
                "plataforma": plat,  # si es None, se deduce del titulo
            }


# ------------------------------------------------------------ TodoConsolas
# PrestaShop: leemos las paginas de /ofertas y nos quedamos con los productos
# de las categorias juegos-switch y juegos-switch-2.
TODOC_URL = "https://www.todoconsolas.com/ofertas?page={page}"
RE_ARTICULO = re.compile(r'<article[^>]*data-id-product="(\d+)".*?</article>', re.S)


def _campo(regex, texto):
    m = re.search(regex, texto, re.S)
    return html.unescape(m.group(1)).strip() if m else ""


def todoconsolas(fixtures=None):
    if fixtures:
        paginas = [(Path(fixtures) / "todoconsolas.html").read_text(encoding="utf-8")]
    else:
        paginas = []
        for page in range(1, 6):
            h = descargar(TODOC_URL.format(page=page), "text/html").decode("utf-8", "replace")
            if not RE_ARTICULO.search(h):
                break
            paginas.append(h)
    for h in paginas:
        for m in RE_ARTICULO.finditer(h):
            art, pid = m.group(0), m.group(1)
            link = (_campo(r'<a itemprop="item" href="([^"]+)"', art)
                    or _campo(r'<a href="([^"]+)"', art))
            if "/juegos-switch-2/" in link:
                plat = "Switch 2"
            elif "/juegos-switch/" in link:
                plat = "Switch"
            else:
                continue  # otras consolas o accesorios
            precio_txt = _campo(r'itemprop="price"[^>]*content="([^"]+)"', art)
            precio = parse_precio(precio_txt)
            antes = parse_precio(_campo(r'striketh">([^<]+)<', art))
            if precio is None:
                continue
            yield {
                "clave": f"todoconsolas:{pid}:{precio_txt}",
                "fuente": "todoconsolas",
                "titulo": re.sub(r"<[^>]+>", "", _campo(r'product-title[^>]*>(.*?)</h2>', art)),
                "tienda": "TodoConsolas",
                "precio": precio,
                "precio_antes": antes,
                "link": link,
                "imagen": _campo(r'data-full-size-image-url="([^"]+)"', art),
                "plataforma": plat,
                "estado": _campo(r'condition-label[^>]*>([^<]+)<', art),
            }


LECTORES = {
    "impactgame": impactgame,
    "todoconsolas": todoconsolas,
}
