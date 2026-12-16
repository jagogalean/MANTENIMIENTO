-- ============================================================
-- 11 · Paradas y plan preventivo
--
-- * Las tareas fijas de cada tipo de parada pueden venir del plan preventivo (plantillas_parada.plan_id).
--   Al crear la parada, cada preventivo entra solo si le toca: si está vencido o vence antes de la
--   parada más un margen (la mitad de su frecuencia, como mucho 30 días).
-- * «Traer preventivos» (rpc_parada_traer_planes): suma a una parada los planes que se elijan.
-- * Al generar las OTs de la parada, un preventivo usa su OT abierta si ya tiene una; si no, crea una
--   OT «Preventivo» con el plan: al completarla, el plan avanza solo (igual que siempre).
-- * Precarga de tareas fijas desde el plan:
--     - Plan operativo – Preventivo de fin de año: los planes anuales que paran la máquina.
--     - Cambio de filtro / tareas fijas: los mensuales, trimestrales y semestrales de la COEX (R9)
--       que paran la línea.
--
-- Requiere 10_paradas.sql. Idempotente: se puede correr más de una vez.
-- ============================================================

-- ------------------------------------------------------------
-- 1. Estructura
-- ------------------------------------------------------------
alter table public.plantillas_parada
    add column if not exists plan_id bigint references public.planes_preventivos(id) on delete cascade;

create unique index if not exists plantillas_parada_plan_uq on public.plantillas_parada (tipo_parada, plan_id)
    where plan_id is not null;

-- Nuevo origen de un trabajo de parada: 'plan' (un plan preventivo entero; origen_id = id del plan)
alter table public.parada_items drop constraint if exists parada_items_origen_tipo_check;
alter table public.parada_items add constraint parada_items_origen_tipo_check
    check (origen_tipo in ('aviso', 'ot', 'preventivo', 'plan', 'tarjeta', 'plan_accion', 'manual'));

-- Un mismo plan no puede estar pendiente en dos paradas a la vez
drop index if exists public.parada_items_origen_activo_uq;
create unique index parada_items_origen_activo_uq on public.parada_items (origen_tipo, origen_id)
    where origen_id is not null and origen_tipo in ('aviso', 'ot', 'preventivo', 'plan')
      and estado in ('Pendiente', 'Planificado', 'Repuestos OK');

-- ------------------------------------------------------------
-- 2. Funciones internas
-- ------------------------------------------------------------
-- ¿Le toca a este plan entrar en una parada de esta fecha?
create or replace function public._parada_plan_toca(p_plan public.planes_preventivos, p_fecha date)
returns boolean language sql immutable set search_path = public as $$
    select p_plan.proxima_ejecucion is null
        or p_plan.proxima_ejecucion <= p_fecha + least(greatest(coalesce(p_plan.frecuencia_dias, 30) / 2, 1), 30);
$$;

-- Agrega un plan a la parada (si no está ya pendiente en alguna). Devuelve el id del trabajo o null.
create or replace function public._parada_agregar_plan(p_parada_id bigint, p_plan_id bigint, p_usuario text,
                                                       p_motivo text, p_bloque text default 'Planificado',
                                                       p_prioridad text default null, p_orden integer default 0,
                                                       p_responsable text default null, p_especialidad text default null)
returns bigint language plpgsql set search_path = public as $$
declare
    pl    public.planes_preventivos;
    v_id  bigint;
begin
    select * into pl from public.planes_preventivos where id = p_plan_id;
    if not found then
        raise exception 'No existe el plan preventivo %.', p_plan_id;
    end if;
    if exists (select 1 from public.parada_items
                where origen_tipo = 'plan' and origen_id = p_plan_id
                  and estado in ('Pendiente', 'Planificado', 'Repuestos OK')) then
        return null;                                               -- ya está en una parada abierta
    end if;
    insert into public.parada_items (parada_id, origen_tipo, origen_id, bloque, activo_id, descripcion, motivo, prioridad,
                                     duracion_h, especialidad, responsable, requiere_terceros, tercero_id, costo_gs,
                                     orden, creado_por)
    values (p_parada_id, 'plan', pl.id, coalesce(p_bloque, 'Planificado'), pl.maquina_id, pl.nombre_plan,
            coalesce(p_motivo, 'Preventivo') || coalesce(' · vence ' || to_char(pl.proxima_ejecucion, 'DD/MM/YYYY'), ''),
            coalesce(p_prioridad, case when coalesce(pl.horas_parada, 0) >= 4 or pl.frecuencia_dias >= 365 then 'A' else 'B' end),
            nullif(coalesce(pl.horas_parada, pl.horas_hombre, 0), 0), p_especialidad, p_responsable,
            coalesce(pl.tipo = 'Tercerizado' or pl.tercero_id is not null, false), pl.tercero_id,
            coalesce(pl.costo_estimado, 0), coalesce(p_orden, 0), p_usuario)
    returning id into v_id;
    return v_id;
end $$;

-- ------------------------------------------------------------
-- 3. Crear la parada: tareas fijas a mano + preventivos que vencen
-- ------------------------------------------------------------
create or replace function public.rpc_crear_parada(
    p_nombre      text,
    p_tipo        text,
    p_fecha       date,
    p_hora_inicio time    default '06:00',
    p_duracion_h  numeric default null,
    p_linea_id    bigint  default null,
    p_aclaracion  text    default null,
    p_notas       text    default null,
    p_usuario     text    default null
) returns jsonb language plpgsql set search_path = public as $$
declare
    v_id    bigint;
    v_n     integer;
    v_prev  integer := 0;
    v_fuera integer := 0;
    f       record;
begin
    insert into public.paradas (nombre, tipo_parada, aclaracion, linea_id, fecha, hora_inicio, duracion_h, notas, creado_por)
    values (trim(p_nombre), p_tipo, nullif(trim(coalesce(p_aclaracion, '')), ''), p_linea_id, p_fecha,
            coalesce(p_hora_inicio, '06:00'), p_duracion_h, nullif(trim(coalesce(p_notas, '')), ''), p_usuario)
    returning id into v_id;
    -- tareas fijas escritas a mano
    insert into public.parada_items (parada_id, origen_tipo, bloque, activo_id, descripcion, prioridad, duracion_h,
                                     especialidad, responsable, orden, creado_por, motivo)
    select v_id, 'manual', t.bloque, coalesce(t.activo_id, p_linea_id), t.descripcion, t.prioridad, t.duracion_h,
           t.especialidad, t.responsable, t.orden, p_usuario, 'Tarea fija de la parada'
      from public.plantillas_parada t
     where t.activo and t.plan_id is null and t.tipo_parada = p_tipo and (t.linea_id is null or t.linea_id = p_linea_id)
     order by t.orden, t.id;
    get diagnostics v_n = row_count;
    -- tareas fijas que son un plan preventivo: solo si le toca
    for f in select tp.*, pl as plan
               from public.plantillas_parada tp join public.planes_preventivos pl on pl.id = tp.plan_id
              where tp.activo and tp.tipo_parada = p_tipo and (tp.linea_id is null or tp.linea_id = p_linea_id)
              order by tp.orden, tp.id loop
        if not public._parada_plan_toca(f.plan, p_fecha) then
            v_fuera := v_fuera + 1;
            continue;
        end if;
        if public._parada_agregar_plan(v_id, f.plan_id, p_usuario, 'Preventivo (tarea fija)', f.bloque, f.prioridad,
                                       f.orden, f.responsable, f.especialidad) is not null then
            v_prev := v_prev + 1;
        end if;
    end loop;
    return jsonb_build_object('parada_id', v_id, 'tareas_fijas', v_n + v_prev, 'preventivos', v_prev,
                              'preventivos_no_vencen', v_fuera);
end $$;

-- ------------------------------------------------------------
-- 4. Traer preventivos a una parada abierta
-- ------------------------------------------------------------
create or replace function public.rpc_parada_traer_planes(p_parada_id bigint, p_plan_ids bigint[],
                                                          p_usuario text default null)
returns integer language plpgsql set search_path = public as $$
declare
    p     public.paradas;
    v_pid bigint;
    v_n   integer := 0;
begin
    p := public._parada_abierta(p_parada_id);
    foreach v_pid in array coalesce(p_plan_ids, '{}'::bigint[]) loop
        if public._parada_agregar_plan(p.id, v_pid, p_usuario, 'Preventivo') is not null then
            v_n := v_n + 1;
        end if;
    end loop;
    return v_n;
end $$;

-- ------------------------------------------------------------
-- 5. Generar en bloque las OTs (ahora también de los preventivos)
-- ------------------------------------------------------------
create or replace function public.rpc_parada_generar_ots(p_parada_id bigint, p_usuario text default null)
returns integer language plpgsql set search_path = public as $$
declare
    p       public.paradas;
    it      record;
    ir      record;
    pl      public.planes_preventivos;
    v_ot    bigint;
    v_cod   text;
    v_n     integer := 0;
    v_res   integer;
    v_terc  text;
    v_acts  text;
begin
    p := public._parada_abierta(p_parada_id);
    for it in select * from public.parada_items
               where parada_id = p.id and bloque = 'Planificado' and ot_generada_id is null
                 and estado in ('Pendiente', 'Planificado', 'Repuestos OK')
               order by prioridad, orden, id for update loop
        select nombre into v_terc from public.terceros where id = it.tercero_id;
        v_ot := null;
        if it.origen_tipo = 'ot' and exists (select 1 from public.ots where id = it.origen_id and estado <> 'Completada') then
            v_ot := it.origen_id;                                  -- la OT diferida vuelve al trabajo
        elsif it.origen_tipo = 'plan' then
            select id into v_ot from public.ots                    -- el plan ya tiene una OT abierta: se usa esa
             where plan_id = it.origen_id and estado <> 'Completada' order by id limit 1;
        end if;
        if v_ot is not null then
            update public.ots
               set etapa = 'programada', estado = 'Pendiente', etapa_desde = now(), esperando_a = v_terc,
                   fecha_prometida = p.fecha
             where id = v_ot;
            perform public._parada_evento_ot(v_ot, format('Pasó a «Programada» para la parada %s', p.nombre),
                                             p_usuario, 'programada');
        elsif it.origen_tipo = 'plan' then
            select * into pl from public.planes_preventivos where id = it.origen_id;
            if not found or coalesce(it.activo_id, pl.maquina_id) is null then
                continue;
            end if;
            select string_agg('- ' || a.actividad, E'\n' order by a.id) into v_acts
              from public.plan_actividades a where a.plan_id = pl.id;
            v_cod := public.siguiente_codigo_ot();
            insert into public.ots (codigo, maquina_id, tipo_mantenimiento, plan_id, descripcion, estado, etapa, etapa_desde,
                                    fecha_inicio, origen, prioridad, responsable, tipo_ejecucion, proveedor_id,
                                    esperando_a, fecha_prometida)
            values (v_cod, coalesce(it.activo_id, pl.maquina_id), 'Preventivo', pl.id,
                    trim(format('[Parada %s] %s', p.nombre, pl.nombre_plan) || coalesce(E'\n' || v_acts, '')),
                    'Pendiente', 'programada', now(), now(), 'parada', public._parada_prioridad_ot(it.prioridad),
                    case when it.requiere_terceros then 'tercero' else 'yo' end,
                    case when it.requiere_terceros then 'tercerizado' else 'interno' end,
                    it.tercero_id, v_terc, p.fecha)
            returning id into v_ot;
            perform public._parada_evento_ot(v_ot, format('OT del preventivo generada para la parada %s (%s).', p.nombre,
                                             to_char(p.fecha, 'DD/MM/YYYY')), p_usuario, 'programada');
        else
            if it.activo_id is null then
                continue;                                          -- sin equipo no hay OT posible
            end if;
            v_cod := public.siguiente_codigo_ot();
            insert into public.ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado, etapa, etapa_desde,
                                    fecha_inicio, origen, prioridad, responsable, tipo_ejecucion, proveedor_id,
                                    esperando_a, fecha_prometida)
            values (v_cod, it.activo_id, 'Correctivo', format('[Parada %s] %s', p.nombre, it.descripcion), 'Pendiente',
                    'programada', now(), now(), 'parada', public._parada_prioridad_ot(it.prioridad),
                    case when it.requiere_terceros then 'tercero' else 'yo' end,
                    case when it.requiere_terceros then 'tercerizado' else 'interno' end,
                    it.tercero_id, v_terc, p.fecha)
            returning id into v_ot;
            perform public._parada_evento_ot(v_ot, format('OT generada para la parada %s (%s).', p.nombre,
                                             to_char(p.fecha, 'DD/MM/YYYY')), p_usuario, 'programada');
            if it.origen_tipo = 'aviso' then
                update public.solicitudes_falla set estado = 'Convertido a OT', ot_id = v_ot where id = it.origen_id;
            elsif it.origen_tipo = 'preventivo' then
                update public.ot_pasos set ot_correctiva_id = v_ot where id = it.origen_id and ot_correctiva_id is null;
            end if;
        end if;
        -- las reservas de la parada pasan a la OT
        for ir in select * from public.parada_item_repuestos
                   where item_id = it.id and repuesto_id is not null and cantidad_reservada > 0 loop
            v_res := least(ir.cantidad_reservada, public.stock_reservado_para(ir.repuesto_id, null, p.id));
            if v_res > 0 then
                perform public.rpc_movimiento_stock(ir.repuesto_id, 'Liberación de reserva', v_res, p_usuario, null,
                                                    it.activo_id, null, null, null, 'PYG', 'Pasa a la OT de la parada', p.id);
                perform public.rpc_movimiento_stock(ir.repuesto_id, 'Reserva', v_res, p_usuario, v_ot, it.activo_id,
                                                    null, null, null, 'PYG', 'Reserva de la parada', null);
            end if;
            update public.parada_item_repuestos set cantidad_reservada = v_res where id = ir.id;
        end loop;
        update public.parada_items set ot_generada_id = v_ot,
               estado = case when estado = 'Pendiente' then 'Planificado' else estado end
         where id = it.id;
        v_n := v_n + 1;
    end loop;
    return v_n;
end $$;

-- ------------------------------------------------------------
-- 6. Precarga de tareas fijas desde el plan preventivo
-- ------------------------------------------------------------
-- Fin de año: todos los planes anuales que paran la máquina (de cualquier línea)
insert into public.plantillas_parada (tipo_parada, linea_id, bloque, activo_id, descripcion, prioridad, duracion_h, orden, plan_id)
select 'Plan operativo – Preventivo de fin de año', null, 'Planificado', pl.maquina_id,
       pl.nombre_plan || ' · ' || m.nombre, 'A', pl.horas_parada, row_number() over (order by m.codigo, pl.id), pl.id
  from public.planes_preventivos pl join public.maquinas m on m.id = pl.maquina_id
 where pl.frecuencia_dias >= 365 and coalesce(pl.horas_parada, 0) > 0
   and coalesce(pl.tipo, 'Mantenimiento') in ('Mantenimiento', 'Tercerizado')
on conflict (tipo_parada, plan_id) where plan_id is not null do nothing;

-- Cambio de filtro: mensuales, trimestrales y semestrales de la COEX (R9) que paran la línea
insert into public.plantillas_parada (tipo_parada, linea_id, bloque, activo_id, descripcion, prioridad, duracion_h, orden, plan_id)
select 'Cambio de filtro / tareas fijas', r.id, 'Planificado', pl.maquina_id,
       pl.nombre_plan || ' · ' || m.nombre, case when pl.horas_parada >= 4 then 'A' else 'B' end, pl.horas_parada,
       row_number() over (order by pl.frecuencia_dias, m.codigo, pl.id), pl.id
  from public.planes_preventivos pl
  join public.maquinas m on m.id = pl.maquina_id
  join public.maquinas r on r.codigo = 'R9' and r.parent_id is null
 where pl.frecuencia_dias between 30 and 180 and coalesce(pl.horas_parada, 0) > 0
   and coalesce(pl.tipo, 'Mantenimiento') in ('Mantenimiento', 'Tercerizado')
   and m.linea = 'R9'
on conflict (tipo_parada, plan_id) where plan_id is not null do nothing;

-- ------------------------------------------------------------
-- 7. Seguridad: solo la app (clave secreta)
-- ------------------------------------------------------------
do $$
declare f text;
begin
    foreach f in array array[
        'public._parada_plan_toca(public.planes_preventivos, date)',
        'public._parada_agregar_plan(bigint, bigint, text, text, text, text, integer, text, text)',
        'public.rpc_crear_parada(text, text, date, time, numeric, bigint, text, text, text)',
        'public.rpc_parada_traer_planes(bigint, bigint[], text)',
        'public.rpc_parada_generar_ots(bigint, text)'
    ] loop
        execute format('revoke execute on function %s from public, anon, authenticated', f);
        execute format('grant execute on function %s to service_role', f);
    end loop;
end $$;
