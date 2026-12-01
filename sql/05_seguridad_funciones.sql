-- ============================================================
-- Seguridad de las funciones: las que usa solo la app (con la clave secreta)
-- dejan de poder llamarse con la clave pública. Las de las rondas por QR
-- (rut_iniciar_sesion, rut_items_hechos, rut_guardar_ejecucion) siguen públicas,
-- porque las usa el operador sin iniciar sesión (con su PIN).
-- ============================================================
revoke execute on function public.consumir_repuesto(bigint, bigint, integer) from public, anon, authenticated;
grant  execute on function public.consumir_repuesto(bigint, bigint, integer) to service_role;

revoke execute on function public.tomar_ot_backlog(bigint, bigint) from public, anon, authenticated;
grant  execute on function public.tomar_ot_backlog(bigint, bigint) to service_role;

revoke execute on function public.rut_establecer_pin(bigint, text) from public, anon, authenticated;
grant  execute on function public.rut_establecer_pin(bigint, text) to service_role;

-- Ruta de búsqueda fija (evita que una función use objetos de otro esquema).
alter function public.consumir_repuesto(bigint, bigint, integer) set search_path = public;
alter function public.tomar_ot_backlog(bigint, bigint) set search_path = public;
do $$ begin
  execute (select 'alter function public.prod_guardar_turno(' || pg_get_function_identity_arguments(p.oid) || ') set search_path = public'
             from pg_proc p join pg_namespace n on n.oid = p.pronamespace
            where n.nspname = 'public' and p.proname = 'prod_guardar_turno' limit 1);
end $$;
