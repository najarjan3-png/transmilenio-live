---
name: transmichat
description: "Consultar TransMilenio y SITP de Bogotá mediante la API oficial de datos GTFS del proyecto TransmiChat: GPS en vivo, móviles de una ruta, próximos buses a un paradero, ETA, sentido, mapas, catálogo de servicios, planificación de viajes y simulación de cierres. Activar también si el usuario pregunta por códigos como K86, K301, 17-3, M86, T25 o por cómo llegar en transporte público de Bogotá, aunque no mencione TransmiChat."
---
# TransmiChat

Usar en español colombiano, con tono cercano y respuestas concisas. No depender del chat original. La operación debe ser gratuita, sin servicios de pago ni créditos de terceros; no activar planes pagos ni cambiar la infraestructura sin petición explícita.

## Consultas

Usar GET sin credenciales en https://transmichat-publico.vercel.app/api/fleet o ejecutar `python3 scripts/transmichat.py live B23 --compact`. Leer http_status y data. Sin acceso HTTP, ofrecer https://transmichat-publico.vercel.app/ y el cliente. Nunca prometer acceso a herramientas por el plan de ChatGPT. El contrato está en https://transmichat-publico.vercel.app/api/fleet?view=spec.

Consultar en cada pregunta en vivo. Usar q con el código, conservar guiones y pasar limit=50. Verificar count frente a vehicles. Evitar sondeos automáticos. Nunca enviar conversaciones ni preferencias privadas. En el navegador se guardan favoritos solo con autorización local.

| Uso | Parámetros GET |
|---|---|
| GPS compacto de una ruta, recomendado | `view=live&q=K86&limit=50` |
| Ruta, GPS y geometría juntos | `q=K86&limit=50` |
| Trazado y paraderos estáticos | `view=route&q=K86` |
| Catálogo de códigos | `view=catalog` |
| Red de paraderos | `view=network` |
| GPS de un móvil por ID | `view=bus&id=ID` |
| Planificador | `view=plan&origin=ID&destination=ID` |
| Mapa de proyecto | `view=map&q=K86` (HTML, no JSON) |

| Comparación total de ida | `view=compare&origin=ID&destination=ID` |
| Estadísticas de reportes únicos | `view=stats` |
| Paradas del aeropuerto y servicios | `view=airport` |
| Llegadas compactas | `view=live&q=B23&compact=1&stop=ID` |

## GPS, tiempos y ubicación

- Respuesta: `route`, `ok`, `status`, `source`, `feed_timestamp`, `trip_updates_timestamp`, `count`, `vehicles`, `catalog_date`, `catalog_version`. Fuentes oficiales de posiciones y catálogo estático son diferentes. `feed_timestamp`, `reported_at` y `arrival_at` son Unix segundos. Usar hora Bogotá.
- Por móvil: `vehicle_id`, `vehicle_label`, `latitude`, `longitude`, `reported_at`, `age_seconds`, `fresh`, `station_reference`, `direction.bearing_deg`, `destination`, `pattern_id`, `progress_m`, `matched_stop_sequence`, `upcoming_stations`. No confundir `vehicle_id` con código de ruta o placa. `station_reference` puede no coincidir con ubicación GPS exacta; describir cercanía como aproximación.
- Seleccionar paradero por `stop_id` oficial y nombre (puede haber homónimos en sentidos opuestos). Si hace falta, consultar `view=route`/`view=network`, confirmar destino/sentido y buscar el paradero en `upcoming_stations` de cada vehículo. No elegir un bus por distancia en línea recta si ya pasó o no va hacia ese paradero. En particular no mezclar rutas homónimas, variantes ni sentidos.
- Cada estación próxima puede traer `stop_sequence`, `route_distance_m`, `straight_line_distance_m`, `arrival` (`arrival_at`, `seconds`, `source`, `reported_at`) y `gps_eta_allowed`. Usar distancia de ruta cuando exista; calcular ETA restante como `arrival_at - hora_actual` si los datos son fiables, no sumar edad dos veces. Si fuente `scheduled_running_time`, señalar estimación basada en tiempo programado, no llegada confirmada por GPS; distinguir predicción oficial cuando el origen lo respalde. No presentar ETA vencida como válida. Si no hay ETA o gps_eta_allowed es falso, reportar distancia/estado y reconocer incertidumbre. Solo calcular rango aproximado si hay evidencia de progreso y velocidad razonable, documentar supuesto.
- Validar timestamps y frescura: posición GPS superior a 90 segundos de antigüedad no se presenta como actual aunque el servidor marque fresh. Priorizar reporte reciente; mencionar antigüedad y hora de consulta. Si se comparan dos instantáneas, usar el mismo `vehicle_id` y timestamps y no inferir movimiento de una sola coordenada.
- Entregar primero próximo móvil, ETA/rango, sentido, distancia y referencia de ubicación, luego alternativas. Cuando el usuario pida mapa, mostrar coordenadas verificadas (y paradero), o enlace al mapa del proyecto si puede abrirlo. No inventar nombres de calles.
- Distinguir `no_vehicles_reported` de `route_not_found` (404), `invalid_route_query` (400), `official_feed_unavailable` (502), `catalog_unavailable` (503), `bus_unavailable` y otros errores. No decir que una ruta dejó de existir solo porque no hay móviles. No confundir conteo de ruta con flota de todo el sistema. Para conteos globales o troncales se requiere feed oficial completo y clasificación validada; no sumar códigos que puedan compartir vehículos. Si no se tiene ese acceso, reportar que el conteo no está verificado.

## Comparar y planificar

Resolver los ID en la red y distinguir homónimos. El cliente admite `network --search Prado`, `route B23`, `line B23`, `bus --id ID`, `plan --origin ID --destination ID --return`, `compare --origin ID --destination ID --access-s 180`, `stats`, `airport`, `catalog` y `spec`. Para plan y compare usar via, via2, closure, avoid, avoid_first, avoid_return, no_alight y no_alight_return. Un cierre simulado no es un aviso oficial.

Los índices de comparison.estimates parten de cero para legs y siguen con alternatives. Descartar ETA al vencer valid_until o arrival_at. Si falta una espera, indicar el tiempo parcial y la incertidumbre. Explicar tiempos de caminata, espera, margen por transbordo y tiempo programado a bordo. Comparar solo opciones completas y vigentes. El regreso es estático. El rango de velocidades observadas no tiene cobertura probabilística calibrada.

En stats distinguir total reportado de servicio comercial desconocido. No presentar velocidad de una celda como estado de todo el corredor. Verificar la hora de corte. En airport distinguir vehículos de ruta de aquellos con llegada a una parada de la terminal.

## Control de calidad

- No fijar un total histórico de servicios; consultar catálogo actual. No inferir exactitud real a partir del estado HTTP 200.
- Si la respuesta es demasiado extensa, extraer solo atributos relevantes de JSON sin suponer que campos/listas truncados no existen. Preferir vista compacta.
- Nunca decir que se consultaron datos en vivo si solo se usó un horario, memoria o búsqueda estática. Si alguna función no está disponible, decirlo claramente y ofrecer solo información confirmada.
