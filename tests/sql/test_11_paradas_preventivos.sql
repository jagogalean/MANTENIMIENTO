-- Pruebas de sql/11_paradas_preventivos.sql (correr después de esquema_base, 08, 08b, 09, 10 y 11).
-- La precarga de tareas fijas se prueba volviendo a correr 11 después de cargar planes (es idempotente).
-- Tiene que terminar con «PRUEBAS DE PARADAS Y PREVENTIVOS OK» y «PERMISOS DE PARADAS Y PREVENTIVOS OK».
do $$
declare
    v_ext   bigint := (select id from maquinas where codigo = 'R9-PB-EXT');
    v_bob   bigint := (select id from maquinas where codigo = 'R9-BOB');
    v_trf   bigint := (select id from maquinas where codigo = 'PER-TRF');
    v_terc  bigint := (select id from terceros limit 1);
begin
    insert into planes_preventivos (maquina_id, nombre_plan, frecuencia_dias, tipo, horas_hombre, horas_parada, costo_estimado,
                                    tercero_id, proxima_ejecucion) values
        (v_ext, 'Preventivo Mensual',    30,  'Mantenimiento', 8.25, 3,  648000,  null,   current_date + 10),   -- vence: entra
        (v_ext, 'Preventivo Semestral',  180, 'Mantenimiento', 6.75, 4.5, 0,      null,   current_date + 150),  -- no le toca
        (v_ext, 'Preventivo Anual',      365, 'Mantenimiento', 60,   60, 42180000, null,  current_date + 20),
        (v_bob, 'Preventivo Semanal',    7,   'Mantenimiento', 0.5,  0.25, 0,     null,   current_date),        -- semanal: no es fija
        (v_bob, 'Preventivo Trimestral', 90,  'Mantenimiento', 0.75, 0,  0,       null,   current_date),        -- no para la línea
        (v_trf, 'Preventivo Anual — servicio tercerizado', 365, 'Tercerizado', 6.5, 6, 11500000, v_terc, current_date + 25),
        (v_trf, 'Preventivo Mensual',    30,  'Mantenimiento', 0.17, 0,  0,       null,   current_date);
    insert into plan_actividades (plan_id, actividad)
    select id, a from planes_preventivos, unnest(array['Revisar resistencias', 'Ajustar borneras']) a
     where nombre_plan = 'Preventivo Mensual' and maquina_id = v_ext;
end $$;

\i sql/11_paradas_preventivos.sql
\i sql/11_paradas_preventivos.sql

do $$
declare
    v_r9    bigint := (select id from maquinas where codigo = 'R9');
    v_ext   bigint := (select id from maquinas where codigo = 'R9-PB-EXT');
    v_mens  bigint := (select id from planes_preventivos where maquina_id = (select id from maquinas where codigo = 'R9-PB-EXT')
                                                         and nombre_plan = 'Preventivo Mensual');
    v_sem   bigint := (select id from planes_preventivos where nombre_plan = 'Preventivo Semestral');
    v_anual bigint := (select id from planes_preventivos where nombre_plan = 'Preventivo Anual');
    v_trf   bigint := (select id from planes_preventivos where nombre_plan like 'Preventivo Anual — servicio%');
    v_trim  bigint := (select id from planes_preventivos where nombre_plan = 'Preventivo Trimestral');
    v_p1    bigint;
    v_p2    bigint;
    v_p3    bigint;
    v_ot    bigint;
    v_ot2   bigint;
    v       jsonb;
    falla   boolean;
begin
    -- Precarga (corrió dos veces): sin duplicados
    assert (select count(*) from plantillas_parada where tipo_parada = 'Plan operativo – Preventivo de fin de año') = 2,
        'fin de año: los dos anuales que paran la máquina';
    assert (select count(*) from plantillas_parada where tipo_parada = 'Cambio de filtro / tareas fijas') = 2,
        'cambio de filtro: mensual y semestral de la R9 que paran la línea';
    assert (select linea_id from plantillas_parada where plan_id = v_mens) = v_r9, 'atadas a la R9';
    assert (select linea_id from plantillas_parada where plan_id = v_trf) is null, 'fin de año vale para cualquier línea';
    assert not exists (select 1 from plantillas_parada where plan_id = v_trim), 'el que no para la línea no es fija';

    -- Cambio de filtro: entra el mensual (vence), el semestral no (vence en 150 días)
    v := rpc_crear_parada('Filtro R9', 'Cambio de filtro / tareas fijas', current_date + 5, '06:00', 6, v_r9, null, null, 'Javier');
    v_p1 := (v ->> 'parada_id')::bigint;
    assert (v ->> 'preventivos')::int = 1, 'entra solo el preventivo que vence';
    assert (v ->> 'preventivos_no_vencen')::int = 1, 'avisa el que no le toca';
    assert (select origen_tipo from parada_items where parada_id = v_p1) = 'plan', 'origen plan';
    assert (select origen_id from parada_items where parada_id = v_p1) = v_mens, 'con su plan';
    assert (select duracion_h from parada_items where parada_id = v_p1) = 3, 'duración = horas de parada';
    assert (select costo_gs from parada_items where parada_id = v_p1) = 648000, 'costo del plan';

    -- Una segunda parada no lo vuelve a traer (ya está pendiente en otra)
    v := rpc_crear_parada('Filtro R9 bis', 'Cambio de filtro / tareas fijas', current_date + 6, '06:00', 6, v_r9, null, null, 'Javier');
    v_p2 := (v ->> 'parada_id')::bigint;
    assert (v ->> 'preventivos')::int = 0, 'no duplica un plan pendiente';

    -- Traer preventivos a mano: el semestral sí, el mensual (ya está) no
    assert rpc_parada_traer_planes(v_p2, array[v_sem, v_mens], 'Javier') = 1, 'trae solo lo que no está';
    falla := false;
    begin perform rpc_parada_traer_planes(v_p2, array[999999], 'Javier'); exception when others then falla := true; end;
    assert falla, 'plan inexistente';

    -- Fin de año: los dos anuales, el tercerizado con su tercero
    v := rpc_crear_parada('Fin de año', 'Plan operativo – Preventivo de fin de año', current_date + 30, '06:00', 72, v_r9, null, null, 'Javier');
    v_p3 := (v ->> 'parada_id')::bigint;
    assert (v ->> 'preventivos')::int = 2, 'los dos anuales';
    assert (select requiere_terceros from parada_items where parada_id = v_p3 and origen_id = v_trf), 'tercerizado';
    assert (select prioridad from parada_items where parada_id = v_p3 and origen_id = v_anual) = 'A', 'anual = prioridad A';

    -- Generar OTs: OT «Preventivo» con el plan y sus actividades
    assert rpc_parada_generar_ots(v_p1, 'Javier') = 1, 'una OT';
    v_ot := (select ot_generada_id from parada_items where parada_id = v_p1);
    assert (select tipo_mantenimiento from ots where id = v_ot) = 'Preventivo', 'OT preventiva';
    assert (select plan_id from ots where id = v_ot) = v_mens, 'con el plan: al completarla el plan avanza';
    assert (select descripcion from ots where id = v_ot) like '%- Revisar resistencias%', 'con las actividades';
    assert (select etapa from ots where id = v_ot) = 'programada', 'programada';

    -- Si el plan ya tenía una OT abierta, se usa esa
    insert into ots (codigo, maquina_id, tipo_mantenimiento, plan_id, descripcion, estado)
    values ('OT-PRUEBA-ANUAL', v_ext, 'Preventivo', v_anual, 'Anual', 'Pendiente') returning id into v_ot2;
    perform rpc_parada_generar_ots(v_p3, 'Javier');
    assert (select ot_generada_id from parada_items where parada_id = v_p3 and origen_id = v_anual) = v_ot2, 'reusa la OT del plan';
    assert (select count(*) from ots where plan_id = v_anual) = 1, 'sin OT duplicada';
    assert (select proveedor_id from ots o join parada_items i on i.ot_generada_id = o.id
             where i.parada_id = v_p3 and i.origen_id = v_trf) is not null, 'la OT tercerizada lleva el proveedor';

    -- Las paradas de antes siguen funcionando: tareas fijas a mano
    insert into plantillas_parada (tipo_parada, linea_id, bloque, descripcion) values ('Cambio de filtro / tareas fijas', null, 'Seguridad', 'LOTO');
    v := rpc_crear_parada('Filtro R9 tres', 'Cambio de filtro / tareas fijas', current_date + 7, '06:00', 6, v_r9, null, null, 'Javier');
    assert (v ->> 'tareas_fijas')::int = 1, 'la tarea a mano entra; los planes ya están en otras paradas';
    raise notice 'PRUEBAS DE PARADAS Y PREVENTIVOS OK';
end $$;

do $$ begin
    assert not has_function_privilege('anon', 'public.rpc_parada_traer_planes(bigint, bigint[], text)', 'execute'), 'anon no trae planes';
    assert not has_function_privilege('authenticated', 'public.rpc_crear_parada(text, text, date, time, numeric, bigint, text, text, text)', 'execute'), 'authenticated no crea';
    assert has_function_privilege('service_role', 'public.rpc_parada_traer_planes(bigint, bigint[], text)', 'execute'), 'la app sí';
    raise notice 'PERMISOS DE PARADAS Y PREVENTIVOS OK';
end $$;
