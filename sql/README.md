# Esquema de la base (Supabase)

Esta carpeta guarda la estructura de la base de datos para que el proyecto se pueda
reconstruir si algún día se pierde el proyecto de Supabase.

## Paso pendiente: exportar el esquema actual

La app usa tablas, funciones (RPC) y vistas que hoy existen solo en Supabase:
`consumir_repuesto`, `tomar_ot_backlog`, `rut_*`, `prod_guardar_turno`,
`equipos_publico`, `planes_publico`, las políticas RLS, etc.

Para guardarlas acá (una sola vez):

1. Supabase → Project Settings → Database → copiar la *Connection string* (URI).
2. En una computadora con PostgreSQL instalado:

   ```
   pg_dump "postgresql://..." --schema-only --schema=public --no-owner --no-privileges > sql/00_esquema_actual.sql
   ```

3. Subir el archivo al repositorio.

## Migraciones aplicadas

| Archivo | Qué hace | Aplicada |
|---|---|---|
| `01_ot_expediente.sql` | Etapas de la OT, parada con fechas reales, bitácora (`ot_eventos`), cotizaciones con aprobación de gerencia (`ot_cotizaciones`), código de OT sin duplicados (`siguiente_codigo_ot`) y carpeta privada `ots` | Sí, 30/11/2026 |
| `02_seguridad_rls.sql` | Activa RLS en las 26 tablas que estaban abiertas al público; cierra la lectura pública de `usuarios` y `maquinas` (las páginas QR usan las vistas `*_publico`) | Sí, 01/12/2026 |
| `03_seguridad_avisos_qr.sql` | RLS en `solicitudes_falla`: el público solo puede crear avisos «Pendiente» | Sí, 01/12/2026 (aplicada después de reiniciar la app; antes de eso los avisos QR fallaban) |
| `04_comparativo_ot.sql` | Vincula el Comparativo de cotizaciones con la OT (`ot_id`, `comparativo_id`, `recomendada`) | Sí, 01/12/2026 |
| `05_seguridad_funciones.sql` | Las funciones de stock, OTs y PIN solo se pueden llamar desde la app (clave secreta); las de las rondas QR siguen públicas | Sí, 01/12/2026 |
| `06_carga_automatica_planillas.sql` | Carga automática de planillas: funciones `planillas_*` que verifican el rol del usuario, tabla `cargas_automaticas`, `prod_turnos.excel_hash` e índice único (fecha, hora de inicio, operador) | Sí, 03/12/2026 |
| `07_planillas_entrantes.sql` | Plan B sin programa: carpeta privada `planillas-entrantes` (solo suben logística/planificación), `planillas_pendientes()` para la app y `planillas_registrar_carga` con quién subió el archivo | Sí, 03/12/2026 |
| `08_arbol_activos.sql` | Árbol de activos sobre `maquinas` (sin tabla nueva): `parent_id`, `codigo_jerarquico` (001 / 001A / 001A01 / 001A01a…), `nivel`, `tipo_nodo`, `orden`, `activo`; RPC `rpc_crear_nodo`, `rpc_mover_nodo` (con `historial_codigos_activos`) y `rpc_baja_nodo` (baja lógica, no se borra); vista `v_arbol_activos`, `fn_descendientes`; tareas preventivas por nodo en `plan_actividades`; `codigos_respuesta` y `ot_pasos` | Sí, 16/12/2026 |
| `08b_arbol_inicial_planta.sql` | Árbol inicial confirmado por Javier: R9 (001) con Planta baja, Piso 1, Piso 2, Piso 3 y Bobinadora, cada parte R9-* debajo de su piso; periféricos agrupados en 002 Aire comprimido, 003 Energía eléctrica, 004 Climatización, 005 Montacargas, 006 Cortadoras de conos | Sí, 16/12/2026 |
| `09_stock.sql` | Fase 1B: movimientos de stock (Entrada, Salida, Devolución, Ajuste, Reserva, Liberación) por funciones atómicas; el stock ya no se edita a mano; físico / reservado / disponible; salida siempre a una OT o a un destino; `activo_repuestos` (repuestos por nodo); `lead_time_dias`, `critico`, `deposito`; búsqueda de parecidos con pg_trgm; el stock actual entra como «Inventario físico inicial» | Sí, 16/12/2026 |
| `10_paradas.sql` | Fase 2: paradas programadas (`tipos_parada`, `paradas`, `parada_items`, `parada_item_repuestos`, `plantillas_parada`); OT en «Diferida a parada» y aviso QR en «Diferido a parada»; funciones atómicas para diferir (reserva lo que hay en stock), generar las OTs en bloque (las reservas pasan a cada OT), cancelar, cerrar y pasar lo no realizado a otra parada; FK de `movimientos_stock.parada_id` | Sí, 16/12/2026 |
| `11_paradas_preventivos.sql` | Paradas ↔ plan preventivo: `plantillas_parada.plan_id` y precarga de tareas fijas (anuales que paran la máquina → fin de año; mensuales, trimestrales y semestrales de la R9 que paran la línea → cambio de filtro); un preventivo entra en la parada solo si vence para esa fecha; «Traer preventivos» (`rpc_parada_traer_planes`); al generar las OTs, OT «Preventivo» con su plan (al completarla, el plan avanza) | Sí, 16/12/2026 |
| `11b_fechas_preventivos_2027.sql` | Datos: primera fecha de cada preventivo para 2027 (enero libre, todo arranca en febrero; anuales que paran la máquina el 13/12/2027). Solo completa los planes sin fecha | Sí, 16/12/2026 |
| `12_fallas_similares.sql` | Fase 3: catálogo de modos de falla, síntoma/modo/especialidad en la OT, la base no deja cerrar una correctiva sin equipo, síntoma, causa, solución y modo; búsqueda de fallas parecidas sin IA (`pg_trgm` + `unaccent`, índices GIN) con `rpc_buscar_fallas_similares`; umbral en `configuracion_empresa.umbral_fallas_similares` (0,25). El QR público no tiene acceso | Sí, 16/12/2026 |
| `13_tnp.sql` | Fase 4: registro de paradas de producción (`registro_paradas`, upsert por código de evento con `rpc_tnp_importar`), mapeo de causas al árbol (`mapeo_causas_tnp`, `rpc_tnp_guardar_mapeo` reubica las paradas), objetivos mensuales y años anteriores, plan de acción (`acciones_tnp`) con OT vinculada (`rpc_tnp_accion_crear_ot`) o parada; las paradas de Mantenimiento entran en la búsqueda de fallas similares. El QR público no tiene acceso | Sí, 16/12/2026 |
| `14_vista_campo.sql` | Vista de campo (celular): sesión persistente del dispositivo (`sesiones_app`, solo el hash del token), tiempos de trabajo por técnico (`ot_tiempos`, `rpc_ot_tiempo` iniciar/pausar/terminar recalcula `ots.horas_trabajadas`), `ots.creado_por`, y quién y cuándo dio el OK de un trabajo de parada (`parada_items.ok_usuario`, `ok_en`, `foto_path`). RLS activado, solo el servidor | Sí, 17/12/2026 |
| `15_produccion_demoras.sql` | Producción para Ventas: catálogo `tipos_demora` (se repara en planta 8 h, falta repuesto 3 días, repuesto importado 15 días, falta de materia prima 5 días, otro), `demoras_produccion` por máquina o pedido (corre la fecha estimada), `saldos_produccion` (saldo al siguiente pedido o de baja) y `parametros_produccion` (saldo grande y aviso de saldo sin retirar). RLS activado, solo el servidor | No (pendiente) |

Pruebas del SQL en un Postgres local: `tests/sql/esquema_base.sql`, después `08`, `08b_arbol_inicial_planta.sql`, `09_stock.sql`, `10_paradas.sql`, `11_paradas_preventivos.sql`, `12_fallas_similares.sql`, `13_tnp.sql`, `14_vista_campo.sql`, `15_produccion_demoras.sql`, `tests/sql/test_08_arbol.sql`, `tests/sql/test_09_stock.sql`, `tests/sql/test_10_paradas.sql`, `tests/sql/test_11_paradas_preventivos.sql`, `tests/sql/test_12_fallas_similares.sql`, `tests/sql/test_13_tnp.sql`, `tests/sql/test_14_vista_campo.sql` y `tests/sql/test_15_produccion_demoras.sql`
(tienen que terminar con «PRUEBAS DEL ÁRBOL OK», «PERMISOS OK», «PRUEBAS DE STOCK OK», «PERMISOS DE STOCK OK», «PRUEBAS DE PARADAS OK», «PERMISOS DE PARADAS OK», «PRUEBAS DE PARADAS Y PREVENTIVOS OK», «PERMISOS DE PARADAS Y PREVENTIVOS OK», «PRUEBAS DE FALLAS SIMILARES OK», «PERMISOS DE FALLAS SIMILARES OK», «PRUEBAS DE TNP OK» y «PERMISOS DE TNP OK»).

## Regla a partir de ahora

Cada cambio de estructura va en un archivo nuevo numerado (`01_...sql`, `02_...sql`),
que se corre en Supabase → SQL Editor y se sube al repositorio en el mismo cambio de código.
