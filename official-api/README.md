# TransMilenio Live · GTFS oficial

El proyecto Vercel aislado usa este directorio. El mapa protegido está en
`/api/fleet?view=map` y consulta `/api/fleet?q=B16&limit=50` cada 10 segundos
mientras la pestaña está visible. Rutas del catálogo: B16, K16, K23, K86 y M86.
El trazado y las estaciones se cargan por separado mediante
`/api/fleet?view=route&q=M86`, incluso si el feed en vivo falla o no trae buses.
El mapa M86 muestra Portal El Dorado → carrera 7 con calle 107A, incluida la
variante ciclovía. El mapa K86 incluye el sentido de regreso por la Séptima y
la calle 26, además del tramo del aeropuerto. El feed usa códigos combinados
como MK86 para ambos sentidos. El punto de giro y la secuencia de paradas del
GTFS permiten asignar sus reportes GPS al sentido correspondiente.

En Vercel, `TRANSIT_AUTH_MODE=vercel` requiere Vercel Authentication en **todos**
los despliegues. En otros entornos configura `TRANSIT_BRIDGE_TOKEN` y usa
`Authorization: Bearer <token>` en cada consulta. Nunca guardes el token en Git.

Las posiciones incluyen la hora original del GPS. El mapa omite reportes de más
de dos minutos. La referencia del feed puede corresponder a una parada recién
pasada. Las próximas estaciones se validan con la secuencia estática y la
posición sobre el trazado. La distancia en línea recta y la distancia a lo largo
del trazado se devuelven por separado.

`direction.source` distingue el rumbo informado, el observado con dos reportes
GPS y el rumbo geométrico del trazado. Cada llegada indica su fuente. Se prefieren
las llegadas oficiales y los horarios ajustados por retraso oficial para el mismo
viaje programado. En su ausencia puede estimarse la llegada a las próximas
estaciones con dos muestras GPS válidas del mismo viaje y hasta diez minutos de horizonte. La estimación supone que se
mantiene la velocidad observada y se omite si falta evidencia. La memoria de
muestras dura como máximo dos minutos por instancia y puede perderse entre
solicitudes.

El catálogo estático deriva del [GTFS oficial de TransMilenio S.A.](https://datosabiertos.bogota.gov.co/dataset/especificacion-gtfs-general-transport-feed-specification-sitp),
con licencia CC BY-SA 4.0. Distribuye solo el subconjunto de las cinco rutas.
Para refrescarlo, descarga el ZIP oficial y, desde la raíz, ejecuta:

```sh
python scripts/build-official-catalog.py GTFS_AAAAMMDD.zip URL_OFICIAL official-api/catalog.b64
```

Pruebas desde `official-api`:

```sh
python -m pip install -r requirements.txt
python -m unittest discover -s tests
```

El planificador de estaciones y distancias usa el catálogo oficial GTFS estático.
Los cierres son simulaciones que excluyen paradas próximas al corredor elegido.
Los ejes del mapa provienen de los [Trazados Troncales de TransMilenio](https://datosabiertos.bogota.gov.co/dataset/trazados-troncales-de-transmilenio),
publicados por TransMilenio S.A. bajo CC BY 4.0.

La Av. 68 muestra tramos viales de referencia de OpenStreetMap (© sus colaboradores, ODbL). Se dibujan como una capa de contexto y se excluyen del planificador y del filtro GPS.

## Full route catalog

The protected API reads the manifest and route shards published to the
`official-gtfs-data` branch. The scheduled GitHub Actions workflow checks the
official archive every four hours and publishes changes atomically. The map
loads route options through `/api/fleet?view=catalog`. The Vercel function
does not download or unpack the source GTFS archive on requests.

From an authorized ChatGPT Vercel connection, call `view=network&search=NAME`
to resolve station IDs and `view=plan&origin=ID&destination=ID` for alternatives.
For GPS and ETA use `q=CODE&view=live`. See the API contract in
`docs/assistant-openapi.yaml`. Protected requests use the existing Vercel
authentication. A route can exist with zero currently reported vehicles.

Set `TRANSIT_CATALOG_DIRECTORY` in local tests to use generated files from
`python scripts/build-official-catalog.py --zip GTFS_YYYYMMDD.zip --output DIR`.
