-- ============================================================
-- Carga automática de las planillas de producción (CargaPlanillas.exe en la PC de logística).
--
-- El programa entra con el usuario de Luis (clave pública + su contraseña), NUNCA con la clave secreta.
-- Las tablas siguen cerradas (RLS sin políticas): solo se escribe a través de estas funciones, que
-- verifican el rol del usuario en la tabla `usuarios`. La app (clave secreta) también puede usarlas.
-- ============================================================

-- 1. Registro de cada carga (para no repetir y para mostrar «Última carga automática» en la app)
create table if not exists public.cargas_automaticas (
    id bigint generated always as identity primary key,
    planilla text not null check (planilla in ('planificacion', 'productividad')),
    archivo text,
    hash text,
    cargado_por text,
    equipo text,                    -- nombre de la PC que subió
    automatica boolean not null default true,
    resultado jsonb,
    creado_en timestamptz not null default now()
);
create index if not exists cargas_automaticas_planilla_idx on public.cargas_automaticas (planilla, creado_en desc);
alter table public.cargas_automaticas enable row level security;

-- 2. Turnos: huella del Excel (si no cambió, no se reescribe) y clave única fecha + hora + operador
alter table public.prod_turnos add column if not exists excel_hash text;
create unique index if not exists prod_turnos_clave_unica on public.prod_turnos (fecha, hora_inicio, lower(operador));

-- 3. ¿Quién llama? La app (clave secreta) o un usuario con alguno de estos roles (o admin).
create or replace function public.planillas_puede(p_roles text[])
returns boolean
language sql stable security definer
set search_path = public
as $$
  select coalesce(auth.role(), '') = 'service_role'
      or coalesce(current_setting('role', true), '') = 'service_role'
      or exists (select 1 from usuarios u
                 where u.id = auth.uid()
                   and string_to_array(replace(coalesce(u.rol, ''), ' ', ''), ',') && (p_roles || array['admin']));
$$;

create or replace function public.planillas_quien()
returns text
language sql stable security definer
set search_path = public
as $$
  select coalesce((select nombre from usuarios where id = auth.uid()), 'App');
$$;

-- 4. Productividad
create or replace function public.planillas_turnos_existentes(p_desde date, p_hasta date)
returns jsonb
language plpgsql stable security definer
set search_path = public
as $$
begin
  if not planillas_puede(array['logistica']) then
    raise exception 'Tu usuario no tiene permiso para cargar la planilla de productividad.';
  end if;
  return coalesce((select jsonb_agg(jsonb_build_object(
            'id', id, 'fecha', fecha, 'hora_inicio', hora_inicio, 'hora_fin', hora_fin, 'operador', operador,
            'maquina', maquina, 'observaciones', observaciones, 'excel_hash', excel_hash))
          from prod_turnos where fecha between p_desde and p_hasta), '[]'::jsonb);
end $$;

create or replace function public.planillas_guardar_turno(p jsonb)
returns bigint
language plpgsql security definer
set search_path = public
as $$
declare v_id bigint;
begin
  if not planillas_puede(array['logistica']) then
    raise exception 'Tu usuario no tiene permiso para cargar la planilla de productividad.';
  end if;
  v_id := prod_guardar_turno(p || jsonb_build_object('usuario', coalesce(p->>'usuario', planillas_quien())));
  update prod_turnos
     set horas_planificadas = nullif(p->>'horas_planificadas', '')::numeric,
         excel_hash = nullif(p->>'excel_hash', '')
   where id = v_id;
  return v_id;
end $$;

create or replace function public.planillas_categorias_falla()
returns jsonb
language plpgsql stable security definer
set search_path = public
as $$
begin
  if not planillas_puede(array['logistica']) then
    raise exception 'Tu usuario no tiene permiso para cargar la planilla de productividad.';
  end if;
  return coalesce((select jsonb_object_agg(nombre, categoria) from prod_catalogos where tipo = 'tipo_falla'), '{}'::jsonb);
end $$;

-- 5. Planificación de la Producción
create or replace function public.planillas_publicar_planificacion(p jsonb)
returns bigint
language plpgsql security definer
set search_path = public
as $$
declare v_id bigint;
begin
  if not planillas_puede(array['planificacion']) then
    raise exception 'Tu usuario no tiene permiso para publicar la planilla de planificación.';
  end if;
  insert into produccion_planillas (archivo, cargado_por, pedidos, desarrollos, resumen)
  values (p->>'archivo', coalesce(nullif(p->>'cargado_por', ''), planillas_quien()), p->'pedidos', p->'desarrollos', p->'resumen')
  returning id into v_id;
  return v_id;
end $$;

-- 6. Registro de cargas
create or replace function public.planillas_registrar_carga(p_planilla text, p_archivo text, p_hash text,
                                                            p_resultado jsonb, p_equipo text default null,
                                                            p_automatica boolean default true)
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
  values (p_planilla, p_archivo, p_hash, planillas_quien(), p_equipo, p_automatica, p_resultado)
  returning id into v_id;
  return v_id;
end $$;

create or replace function public.planillas_ultima_carga(p_planilla text)
returns jsonb
language plpgsql stable security definer
set search_path = public
as $$
begin
  if not planillas_puede(array['logistica', 'planificacion', 'gerente', 'ventas']) then
    raise exception 'Sin permiso.';
  end if;
  return (select to_jsonb(c) from cargas_automaticas c
           where planilla = p_planilla and automatica order by creado_en desc limit 1);
end $$;

-- 7. Permisos: solo usuarios con sesión (y la app). El público no puede llamar a nada de esto.
do $$
declare f text;
begin
  foreach f in array array[
    'planillas_puede(text[])', 'planillas_quien()', 'planillas_turnos_existentes(date,date)',
    'planillas_guardar_turno(jsonb)', 'planillas_categorias_falla()', 'planillas_publicar_planificacion(jsonb)',
    'planillas_registrar_carga(text,text,text,jsonb,text,boolean)', 'planillas_ultima_carga(text)']
  loop
    execute format('revoke execute on function public.%s from public, anon', f);
    execute format('grant execute on function public.%s to authenticated, service_role', f);
  end loop;
end $$;
