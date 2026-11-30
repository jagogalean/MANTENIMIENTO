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

## Regla a partir de ahora

Cada cambio de estructura va en un archivo nuevo numerado (`01_...sql`, `02_...sql`),
que se corre en Supabase → SQL Editor y se sube al repositorio en el mismo cambio de código.
