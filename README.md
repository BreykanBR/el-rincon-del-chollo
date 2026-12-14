# Bot de ofertas Switch / Switch 2 para Telegram

Publica automáticamente ofertas de juegos de Nintendo Switch y Switch 2 en un grupo de Telegram con un tema (chat) por rango de precio:

| Tema | Precio |
|---|---|
| 🟢 Menos de 10 € | 0 – 9,99 € |
| 🟡 10 a 20 € | 10 – 19,99 € |
| 🟠 20 a 40 € | 20 – 39,99 € |
| 🔴 Más de 40 € | 40 € o más |

Tiendas: GAME, Xtralife, TodoConsolas, Wakkap, MediaMarkt, Carrefour, Fnac, Amazon, AliExpress, El Corte Inglés, PcComponentes e Impact Game.

## Cómo funciona

Cada 5 minutos el bot revisa dos tipos de fuentes:

1. **Chollometro** (RSS de chollos nuevos). Cada oferta trae la tienda y el precio. Cubre bien las tiendas grandes: GAME, Xtralife, MediaMarkt, Carrefour, Fnac, Amazon, AliExpress, El Corte Inglés y PcComponentes.
2. **Lectura directa de tiendas** (`tiendas.py`), para las que casi nunca salen en Chollometro:
   - **Impact Game**: su API pública de productos en oferta.
   - **TodoConsolas**: su página de ofertas (`/ofertas`), solo las categorías de juegos de Switch y Switch 2. Indica si el juego es nuevo o usado.

Se queda solo con juegos de Switch o Switch 2 (descarta consolas, mandos, fundas y juegos de PS5/Xbox, entre otros) y publica cada uno en el tema de su precio. Las ofertas de lectura directa solo cuentan si tienen rebaja real (precio actual menor que el anterior) y stock, y se vuelven a publicar si el precio baja otra vez. Lo ya publicado se guarda en `vistos.sqlite3` para no repetir.

La primera vez que lee cada fuente solo memoriza las ofertas que ya había, para no llenar el grupo de golpe. A partir de ahí publica lo nuevo.

**Wakkap** no se puede leer directamente: estrenó web hace poco, es un mercado de segunda mano entre usuarios y no publica un listado de ofertas que se pueda consultar. Sus ofertas solo llegan si alguien las sube a Chollometro.

Cada mensaje sale así:

> **Just Dance Decades of Hits CODE Switch (SP)**
> 💶 **29,95 €** ~~39,95 €~~ (-25%) en **TodoConsolas**
> 🎮 Switch · Nuevo #todoconsolas
> 👉 Ver oferta (con la imagen de la oferta debajo)

## Montaje paso a paso

### 1. Crear el bot (2 minutos)
1. En Telegram abre **@BotFather** y escribe `/newbot`.
2. Ponle un nombre (p.ej. `Ofertas Switch`) y un usuario que acabe en `bot` (p.ej. `ofertas_switch_david_bot`).
3. BotFather te da un **token** (`123456:ABC...`). Guárdalo, es la contraseña del bot.
4. En BotFather: `/mybots` → tu bot → **Bot Settings** → **Group Privacy** → **Turn off**.

### 2. Crear el grupo con temas
1. Nuevo grupo en Telegram (puedes añadir al bot como primer miembro).
2. Ajustes del grupo → **Temas** → activar. Esto lo convierte en supergrupo con chats separados.
3. Ajustes → **Administradores** → añadir al bot, con permisos **Gestionar temas** y **Enviar mensajes**.
4. Escribe "hola" en el grupo (sirve para que el bot lo detecte).
5. Opcional: en **Permisos**, quita "Enviar mensajes" a los miembros si quieres que solo publique el bot.

### 3. Instalar y configurar
Necesitas Python 3.9 o superior (no hace falta instalar nada más).

```
cd bot-ofertas-switch
python setup.py        # crea config.json
```
Abre `config.json`, pega el token en `"token"` y vuelve a ejecutar:
```
python setup.py
```
Detecta el grupo, crea los 4 temas y guarda todo en `config.json`.

Si sale el error `CERTIFICATE_VERIFY_FAILED` (suele pasar con antivirus que revisan HTTPS, como Avast, AVG, Kaspersky o ESET), instala esto una vez y repite:
```
py -m pip install truststore
```

### 4. Arrancar
```
python bot.py              # se queda funcionando, revisa cada 5 minutos
python bot.py --dry-run    # prueba: muestra lo que publicaría sin enviar nada
```

Para que funcione 24/7 tiene que estar encendido en algún sitio: tu PC (mientras esté encendido), una Raspberry Pi o un servidor gratuito tipo Oracle Cloud Free Tier. En Linux puedes usar `cron` con `python bot.py --once` cada 5 minutos; en Windows, el Programador de tareas.

## Publicar en Discord (opcional, a la vez o en lugar de Telegram)
1. Crea un servidor de Discord y 4 canales de texto, uno por rango de precio (en el mismo orden que `rangos`).
2. En cada canal: ⚙️ Editar canal → **Integraciones** → **Webhooks** → **Nuevo webhook** → **Copiar URL del webhook**.
3. Pega las 4 URLs, en orden, en `"discord_webhooks"` de `config.json` (en GitHub: un secreto `DISCORD_WEBHOOKS` con las 4 URLs, una por línea).
4. Si quieres solo Discord, deja el token de Telegram vacío.

### Canal de juegos gratis de PC
El bot también puede avisar de juegos de PC que se regalan para quedártelos (Epic, Steam, GOG...), usando GamerPower. Crea un canal más, su webhook, y pégalo en `"gratis_pc": {"discord_webhook": "..."}` (en GitHub: secreto `DISCORD_WEBHOOK_GRATIS`). En Telegram puedes usar un tema más poniendo su número en `telegram_thread_id`.

Las URLs de webhook permiten publicar en tu canal: no las compartas.

## Personalizar (`config.json`)
- **rangos**: cambia nombres o límites (`hasta` es el precio máximo, sin incluir). Si añades un rango, borra los `thread_id` a 0 de los nuevos y repite `setup.py`.
- **tiendas**: añade o quita tiendas. Los alias sirven si Chollometro escribe el nombre distinto.
- **solo_tiendas_de_la_lista**: ponlo a `false` para publicar también ofertas de otras tiendas (Eneba, Instant Gaming...).
- **excluir_si_titulo_contiene**: palabras que descartan una oferta (para dejar fuera accesorios y consolas).
- **tiendas_directas**: tiendas que se leen directamente (`impactgame`, `todoconsolas`). Quita una si da problemas.
- **intervalo_minutos**: cada cuánto revisa.

## Limitaciones
- Las tiendas grandes dependen de que alguien suba la oferta a Chollometro. Las ofertas buenas casi siempre salen, pero alguna pequeña se puede escapar.
- La lectura directa depende de cómo está hecha la web de cada tienda. Si Impact Game o TodoConsolas cambian su web, ese lector puede dejar de funcionar (el bot sigue con el resto y lo avisa como ERROR en pantalla).
- En las ofertas de Chollometro el enlace lleva a la ficha de Chollometro, donde está el botón para ir a la tienda. En las de lectura directa lleva a la tienda.
- La detección de "es un juego de Switch" va por palabras clave. Si se cuela algún accesorio, añade la palabra a `excluir_si_titulo_contiene`.
