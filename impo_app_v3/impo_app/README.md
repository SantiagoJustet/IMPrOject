# Telaraña normativa — IMPO Uruguay (app Streamlit)

Una app liviana con dos modos:

- **Datos precalculados** (por defecto): la Ley 19.889 y las 80 normas que la rodean, que se leen de `data/`. Todo el
  cómputo pesado (descarga, extracción, resolución, grafo) se hizo antes, en Google Colab.
- **Buscar otra ley (en vivo)**: se escribe el número de una ley, decreto-ley o decreto (o se pega un enlace de IMPO), la
  app descarga esa norma, lee sus notas oficiales con el mismo extractor de los notebooks (módulo `impo_engine/`) y arma
  el grafo de esa norma y sus vecinas directas.

> **Son relaciones candidatas.** Se detectaron automáticamente en las notas oficiales de IMPO y nadie las validó
> jurídicamente. El grafo registra **actos**, no vigencia. Una arista `DEROGA` o `MODIFICA` significa que afecta
> *algún* artículo, no la norma entera.

> **Fuente.** IMPO (Centro de Información Oficial), Banco de Datos Jurídico Normativo, publicado por IMPO como datos abiertos
> (<https://www.impo.com.uy/datos-abiertos/>). Proyecto independiente, sin afiliación ni aval de IMPO.
> **Condiciones de uso sin resolver:** las «Condiciones de Uso» del sitio de IMPO parecen más restrictivas que la Licencia de
> Datos Abiertos de Uruguay y no se leyó el texto de esa licencia. Antes de publicar el repositorio con datos derivados o de
> dejar abierta la búsqueda en vivo, confirmarlo (ver el traspaso). La búsqueda en vivo se apaga con `IMPO_LIVE=0`.

## Qué hay
| Pestaña | Contenido |
|---|---|
| Telaraña | Grafo interactivo (PyVis). Nodo con área ∝ PageRank; color por tipo de norma; flecha de quien actúa a la afectada. Se puede enfocar una norma. |
| Radiografía legislativa | KPIs, normas más modificadas o derogadas, actividad por año y el simulador **«efecto dominó»**. |
| Explorar una norma | Ficha, lo que hace y lo que le hacen, artículo por artículo, con la evidencia textual. |
| Buscar | Búsqueda por palabras en la evidencia y en los nombres. **No** es todavía la búsqueda semántica del proyecto. |
| Acerca de los datos | Cómo leer los datos y sus límites. |

## Buscar otra ley (modo en vivo)
Barra lateral → *Buscar otra ley*. Se admiten leyes, decretos-ley y decretos:
`18331`, `ley 18331 de 2008`, `decreto 283/020`, o un enlace como `https://www.impo.com.uy/bases/leyes/18331-2008`.

- **Año.** En una ley se puede omitir: se prueba con los años más probables según las leyes ya conocidas (se numeran en orden
  cronológico) y se confirma porque IMPO devuelva esa norma. Un decreto siempre necesita año.
- **Qué muestra.** La norma y las que se relacionan directamente con ella según sus propias notas (las que ella modifica,
  deroga o reglamenta y las que actuaron sobre ella). Las vecinas aparecen por su identificador: no se consulta IMPO por cada una.
- **«Verificado» en este modo** significa que la nota oficial enlaza el destino. Lo deducido solo del texto queda sin verificar.
- **Cuidado con IMPO.** Un pedido por norma, copia guardada en disco (72 h; «no existe» 24 h), un segundo como mínimo entre
  pedidos y un tope por hora para todo el servidor. Los errores se explican; nunca se rellena lo que no se pudo confirmar.

Variables de entorno (todas opcionales):

| Variable | Por defecto | Para qué |
|---|---|---|
| `IMPO_LIVE` | `1` | `0` apaga la búsqueda en vivo. |
| `IMPO_CACHE_DIR` | carpeta temporal | Dónde se guardan las copias de las normas descargadas. |
| `IMPO_SEARCH_COOLDOWN` | `2` | Segundos mínimos entre búsquedas de una misma visita. |
| `IMPO_MAX_REQUESTS_PER_HOUR` | `120` | Tope de pedidos a IMPO por hora desde este servidor. |

**Simulador «efecto dominó».** Si se derogara una norma (o algunos artículos), muestra qué normas que la
**reglamentan** perderían su base: `TOTAL` (todo lo que reglamentan está dentro de lo derogado), `PARCIAL`,
`NO_DETERMINABLE` (la reglamentan sin indicar artículos) y `CADENA` (reglamentan a una de las anteriores).
Solo usa la relación REGLAMENTA registrada; no evalúa derogaciones tácitas ni normas ausentes del grafo.

## Ejecutar en tu máquina
```bash
pip install -r requirements.txt
streamlit run app.py
```

## Pruebas
```bash
pip install pytest
python -m pytest -q tests
```
Ninguna prueba toca la red: IMPO se simula (`tests/fakes.py`).

| Archivo | Qué comprueba |
|---|---|
| `test_core.py` | Capa de datos con los artefactos reales; incluye una comprobación independiente: los artículos que el extractor asignó a cada decreto reglamentario coinciden con los que dice su título oficial de IMPO. |
| `test_app.py`, `test_app_live.py` | La interfaz con el marco de pruebas de Streamlit, incluida la búsqueda en vivo de punta a punta y que el grafo dibujado sea el del conjunto activo. |
| `test_engine_differential.py` | El módulo `impo_engine` da **exactamente** lo mismo que el notebook v2.2.5 (corpus sintético de la 19.889, 20 casos hechos a mano, otra ley de origen). |
| `test_engine_graph.py` | Las tablas del grafo dan lo mismo que el notebook del grafo v1.1; norma sin relaciones; origen que no es una ley. |
| `test_netdiag.py` | El diagnóstico por etapas: cada veredicto con servidores simulados, y contra sockets locales reales (incluido un puerto que no contesta). |
| `test_engine_live.py`, `test_live_data.py` | Descarga, caché, año de una norma dada por su número, lectura de lo que escribe el usuario, tope de pedidos. |

## Publicar gratis en Streamlit Community Cloud
1. Subí esta carpeta a un repositorio público de GitHub (con `data/`).
2. En <https://share.streamlit.io> → *Create app* → elegí el repositorio, la rama y `app.py` como archivo principal.
3. Streamlit instala `requirements.txt` solo. La app usa pocos MB de memoria (lee unos 150 KB de datos).

## Actualizar los datos
Los genera `impoengine_grafo_v1_1.ipynb` (Colab). Copiá a `data/` estos cuatro archivos y volvé a publicar:

| Archivo | Lo produce |
|---|---|
| `nodes_metadata.parquet` | grafo, celda 3 |
| `edges_relationships.parquet` | grafo, celda 3 |
| `edges_evidence.csv` | grafo, celda 3 |
| `node_metrics.parquet` | grafo, celda 4 (si falta, la app lo calcula) |

La app valida columnas y consistencia al cargar y muestra un error claro si algo no cuadra.

## Diagnóstico de conexión con IMPO
En la pestaña «Acerca de los datos» hay un botón **Probar conexión con IMPO**. Prueba por etapas, para cada dirección que
devuelve el DNS: nombre → conexión TCP (2 intentos) → cifrado TLS → pedido HTTP, más el puerto 80, dos sitios de control
(`www.gub.uy` y `www.google.com`), la **IP de salida** del servidor y el mismo código que usa la búsqueda en vivo. Devuelve un
veredicto y el informe completo en JSON (para copiar y pasar).

| Veredicto | Qué significa |
|---|---|
| `TODO_OK` | Todo anda. |
| `IMPO_NO_CONTESTA` | Los sitios de control conectan, IMPO no contesta a ninguna dirección (los paquetes se pierden). Es lo que se ve cuando algo descarta el tráfico de esa IP hacia IMPO, o IMPO no atiende. No lo arregla el código de la app. |
| `IMPO_RECHAZA` / `IMPO_INALCANZABLE` | IMPO cierra el puerto activamente / no hay ruta. |
| `SIN_SALIDA_A_INTERNET` | Tampoco conectan los sitios de control: problema del servidor, no de IMPO. |
| `DNS_DE_IMPO_FALLA` | No se resuelve el nombre de IMPO. |
| `IPV6_ROTO_IPV4_OK` | Las IPv4 conectan y las IPv6 no (cada pedido puede perder el tiempo de espera). |
| `INTERMITENTE` | A veces conecta y a veces no. |
| `TLS_FALLA`, `HTTP_<n>`, `HTTP_PAGINA_DE_ACCESO`, `HTTP_SIN_RESPUESTA` | Conecta, pero falla más adelante. |
| `FALLA_SOLO_EN_EL_BUSCADOR` | Las etapas manuales andan y el código de la búsqueda no (proxy del entorno, certificados…). |

El diagnóstico **no esquiva** nada: si IMPO descarta el tráfico de un servidor, la salida es hablar con IMPO.

La búsqueda en vivo ahora abre la conexión con tope de **10 s** y un solo reintento de conexión (antes, 30 s y dos reintentos:
~90 s de espera antes de ver el error). El mensaje de error conserva la causa real (antes se cortaba a 160 caracteres).

## Estructura
```
app.py          interfaz (Streamlit)
core.py         datos, filtros, grafo, simulador y búsqueda (sin Streamlit; es lo que se prueba)
live_data.py    de lo que escribe el usuario a las tablas de la app (usa impo_engine)
viz.py          grafo PyVis (HTML autocontenido, sin CDN) y figuras Plotly
impo_engine/    el extractor como módulo (ver abajo)
data/           artefactos del grafo precalculado
reference/      los notebooks de referencia (extractor v2.2.5 y grafo v1.1)
tools/          port_notebook.py: genera impo_engine/ desde los notebooks
tests/          pruebas
```

## El módulo `impo_engine/`
Es el extractor v2.2.5 y la construcción de tablas del notebook del grafo v1.1, **sin cambios de lógica**:
`text.py`, `rules.py`, `extract.py`, `consolidate.py` y `graph.py` se **generan** con `tools/port_notebook.py` (las variables
globales del notebook pasan a un contexto por norma; la celda 7, que era un script, queda dentro de una función).
`live.py`, `context.py` y `netdiag.py` están escritos a mano.

Para cambiar la lógica de extracción: se cambia el **notebook**, se regenera y se corre la prueba diferencial:
```bash
python tools/port_notebook.py reference/impoengine_v2_2_5.ipynb reference/impoengine_grafo_v1_1.ipynb
python -m pytest -q tests/test_engine_differential.py tests/test_engine_graph.py
```
No incluye el respaldo por páginas HTML ni las referencias entrantes del notebook (celdas 6 y 10): el modo en vivo usa solo
el JSON de la norma.

## Decisiones
- Las etiquetas (`Ley 18.437/2008`, `Código Penal (Ley 9.155/1933)`) se derivan del identificador: el título que da IMPO
  para un código es su leyenda de aprobación («APROBADO POR LEY N° 9.155»), no su nombre.
- El tamaño de nodo usa área ∝ PageRank (radio ∝ √PageRank) para que el nodo central no tape al resto.
- Con una sola ley de origen el grafo es una estrella; el PageRank refleja esa forma, no importancia jurídica.
- En el modo en vivo el grafo es de **una** norma y sus vecinas directas; no se leen las normas vecinas (eso lo hace el
  resolutor de los notebooks, que tarda minutos).
- `thematic_category` e `is_active` están vacíos: ninguna fuente procesada los da.
