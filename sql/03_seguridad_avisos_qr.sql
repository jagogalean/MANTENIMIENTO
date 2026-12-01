-- ============================================================
-- Seguridad de los avisos por QR (solicitudes_falla).
-- Correr DESPUÉS de publicar el código que inserta el aviso sin leerlo de vuelta
-- (database/conection_publica.py: returning="minimal").
--
-- El público (clave anon) solo puede crear avisos en estado «Pendiente»;
-- no puede leer, cambiar ni borrar avisos.
-- ============================================================

alter table public.solicitudes_falla enable row level security;

-- Esta regla permitía insertar con cualquier estado y anulaba a la de abajo.
drop policy if exists "Permitir_insert_anon_solicitudes" on public.solicitudes_falla;
-- Se mantienen: insertar_reportes_publicos (solo estado Pendiente) y
-- usuarios_logueados_gestionan_reportes.
