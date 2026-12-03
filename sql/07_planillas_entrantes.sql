-- ============================================================
-- Plan B de la carga automática: sin programa en la PC.
--
-- Un script de PowerShell en la PC de logística (cargador/SubirPlanillas.ps1) sube el Excel TAL CUAL,
-- con el usuario de la persona, a la carpeta privada «planillas-entrantes». La app (y GitHub cada
-- 10 minutos) lo procesa con la misma lógica de siempre (database/planillas_entrantes.py) y lo borra.
-- ============================================================

-- 1. Carpeta privada (solo Excel, hasta 25 MB)
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('planillas-entrantes', 'planillas-entrantes', false, 26214400,
        array['application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'application/octet-stream'])
on conflict (id) do update set public = false, file_size_limit = excluded.file_size_limit,
                               allowed_mime_types = excluded.allowed_mime_types;

-- 2. Solo pueden SUBIR usuarios con el rol de esa planilla (o admin), y solo en su carpeta.
--    No pueden leer, cambiar ni borrar nada: eso lo hace la app con la clave secreta.
drop policy if exists planillas_entrantes_suben on storage.objects;
create policy planillas_entrantes_suben on storage.objects for insert to authenticated
with check (
  bucket_id = 'planillas-entrantes'
  and (storage.foldername(name))[1] in ('planificacion', 'productividad')
  and public.planillas_puede(case (storage.foldername(name))[1]
                               when 'planificacion' then array['planificacion'] else array['logistica'] end)
);

-- 3. Qué hay para procesar, con quién lo subió (solo la app)
create or replace function public.planillas_pendientes()
returns jsonb
language plpgsql stable security definer
set search_path = public, storage
as $$
begin
  if not planillas_puede(array['__solo_la_app__']) or auth.uid() is not null then
    raise exception 'Solo la app puede ver las planillas recibidas.';
  end if;
  return coalesce((
    select jsonb_agg(jsonb_build_object(
             'ruta', o.name, 'planilla', (storage.foldername(o.name))[1], 'creado_en', o.created_at,
             'cargado_por', coalesce(u.nombre, 'Desconocido')) order by o.name)
      from storage.objects o
      left join public.usuarios u on u.id = o.owner
     where o.bucket_id = 'planillas-entrantes'), '[]'::jsonb);
end $$;

-- 4. El registro de cargas acepta quién subió el archivo (cuando procesa la app)
drop function if exists public.planillas_registrar_carga(text, text, text, jsonb, text, boolean);
create or replace function public.planillas_registrar_carga(p_planilla text, p_archivo text, p_hash text,
                                                            p_resultado jsonb, p_equipo text default null,
                                                            p_automatica boolean default true,
                                                            p_cargado_por text default null)
returns bigint
language plpgsql security definer
set search_path = public
as $$
declare v_id bigint;
begin
  if not planillas_puede(case p_planilla when 'planificacion' then array['planificacion'] else array['logistica'] end) then
    raise exception 'Tu usuario no tiene permiso para registrar cargas de esta planilla.';
  end if;
  insert into cargas_automaticas (planilla, archivo, hash, cargado_por, equipo, automatica, resultado)
  values (p_planilla, p_archivo, p_hash,
          -- un usuario con sesión queda registrado con su nombre; solo la app puede indicar otro
          case when auth.uid() is null then coalesce(p_cargado_por, planillas_quien()) else planillas_quien() end,
          p_equipo, p_automatica, p_resultado)
  returning id into v_id;
  return v_id;
end $$;

revoke execute on function public.planillas_registrar_carga(text, text, text, jsonb, text, boolean, text) from public, anon;
grant execute on function public.planillas_registrar_carga(text, text, text, jsonb, text, boolean, text) to authenticated, service_role;
revoke execute on function public.planillas_pendientes() from public, anon, authenticated;
grant execute on function public.planillas_pendientes() to service_role;
