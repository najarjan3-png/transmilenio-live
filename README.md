# TransmiChat 2.0 Universal y Predictivo

[Aplicación pública](https://transmichat-publico.vercel.app/) · [Contrato OpenAPI](https://transmichat-publico.vercel.app/api/fleet?view=spec)

Esta rama aislada conserva el motor Python GTFS y el mapa SVG anteriores. La carpeta de despliegue es `official-api`. El dominio público sirve únicamente información pública de transporte mediante GET. El proyecto privado es independiente y requiere autenticación. Nunca desplegar este manejador público en el proyecto privado.

## Uso

Con Python 3.9 o posterior, sin bibliotecas adicionales ni credenciales, desde la raíz de esta rama se puede ejecutar lo siguiente.

```sh
python3 skills/transmichat/scripts/transmichat.py live B23 --compact
python3 skills/transmichat/scripts/transmichat.py network --search Prado
python3 skills/transmichat/scripts/transmichat.py compare --origin 52340 --destination 50426
python3 skills/transmichat/scripts/transmichat.py stats
python3 skills/transmichat/scripts/transmichat.py airport
```

Para consultar un recorrido se usa `q`. Los ID son del catálogo vigente. El mapa de corredores usa `q=CORREDORES`. Para comparar llegadas a distintas paradas hay una lista temporal de hasta tres pares en la interfaz. Un servicio sin móviles reportados puede seguir existiendo.

## Límites de interpretación

- Las fechas y versiones se toman de la rama `official-gtfs-data`. La actualización automática existente en main comprueba el archivo oficial cada cuatro horas. Si cambia el formato, comprobar nuevamente los nombres de agencia. Los ID de agency.txt verificados son 1 troncal, 2 alimentador, 3 urbano, 4 complementario, 5 especial, 6 dual y 7 cable. Los ID 3 a 5 se cuentan como zonales. Un vehículo se cuenta por su ID y su informe más reciente. Los conteos por corredor y la cuadrícula usan GPS recientes. La presencia en el feed no confirma servicio comercial.
- Las llegadas vencen al alcanzar `valid_until` o `arrival_at`. Tras 90 s se descarta el GPS como actual. La dirección de un trazado es distinta del movimiento observado. Se da prioridad a actualizaciones oficiales compatibles. Si faltan, se usa avance sobre la geometría con informes sucesivos del mismo viaje o tiempos programados. Un rango de velocidades recientes es orientativo y no está calibrado estadísticamente.
- El comparador usa las alternativas del planificador, los tiempos del patrón GTFS y esperas en paradas compatibles con la secuencia del móvil. Para estimar esperas programadas exige una referencia a menos de 120 m. Si falta evidencia devuelve tiempos parciales. Se comparan solo las opciones de ida completas. No se garantiza el óptimo de toda la red. El regreso se calcula estáticamente. Las caminatas entre plataformas usan distancia recta, con velocidad y márgenes editables. Revisar accesos peatonales y operación.
- El aeropuerto se identifica por las paradas de la terminal en la red. Los vehículos de una línea pueden circular en ambos sentidos. Los tiempos hacia la terminal requieren una parada futura identificada.
- El mapa de circulación agrupa desplazamientos GPS por corredor y celdas de 0,01 grados. Requiere al menos tres móviles con observaciones sucesivas sobre la misma instancia. Excluye paradas declaradas por el feed. Los periodos quietos pueden incluir semáforos o ascensos de pasajeros. No confirma incidentes ni cierres. Los arranques en frío y los GPS tardíos reducen la cobertura.
- El navegador guarda por orden explícita favoritos y preferencias en almacenamiento local del perfil. No hay sincronización, geolocalización ni historial persistente de vehículos. Las consultas GET envían sus parámetros al servidor. El proveedor puede conservar registros técnicos. En dispositivos compartidos, borrar los favoritos desde el panel.
- Los avisos se emiten una vez por activación. En modo manual requieren actualizar. Se pausan con la página oculta y dejan de operar al cerrarla. El service worker permite avisos del sistema si el navegador los admite y se autoriza. No se usa push remoto ni se promete funcionamiento sin conexión.
- Las fuentes son oficiales y el servicio usa caché por instancia, límites de consulta y hasta dos operaciones simultáneas de planificación por instancia. No hay una cuota global distribuida. Revisar el consumo del alojamiento. No se requiere un proveedor nuevo.

## Verificación y publicación

Instalar los requisitos de la API y ejecutar las pruebas con un catálogo generado o un checkout de la rama de datos.

```sh
python3 -m pip install -r official-api/requirements.txt
export PYTHONPATH="$PWD/official-api"
export TRANSIT_CATALOG_DIRECTORY=/ruta/al/catalogo
python3 -m unittest discover -s tests
python3 tests/live.py
node --check official-api/tools.js
node --check official-api/sw.js
```

Las pruebas de navegador usan Playwright, Chromium y dos archivos GTFS-RT oficiales en un directorio de pruebas externo. Definir GTFS_SAMPLES con esa carpeta y ejecutar `python3 tests/browser.py`. Las pruebas de despliegue aceptan la URL base como argumento en `tests/deployed.py` y `tests/web_live.py`. No incluir muestras en el despliegue. El navegador simula el despacho de notificaciones, no el sistema operativo.

Publicar exclusivamente los archivos de aplicación de `official-api`, sin cachés locales. Primero verificar una vista previa y comparar las huellas de los archivos. Para revertir, volver a promover el despliegue público anterior desde el mismo proyecto. Mantener las generaciones previas del catálogo y la autenticación privada.
