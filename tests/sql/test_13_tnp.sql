-- Pruebas de sql/13_tnp.sql (correr después de esquema_base, 08, 08b, 09, 10, 11, 12 y 13).
-- Tiene que terminar con «PRUEBAS DE TNP OK» y «PERMISOS DE TNP OK».
do $$
declare
    v_r9     bigint := (select id from maquinas where codigo = 'R9');
    v_ext    bigint := (select id from maquinas where codigo = 'R9-PB-EXT');
    v_motor  bigint;
    v        jsonb;
    v_acc    bigint;
    v_ot     bigint;
    v_falla  boolean;
    filas    jsonb := '[
      {"codigo_evento": 10891947, "maquina": "R9", "inicio": "2026-11-14 14:45", "fin": "2026-11-14 15:45", "minutos": 60,
       "usuario": "APERALTA", "turno": "C", "grupo": "Mantenimiento", "codigo": "Extrusor Principal A", "subcodigo": "Motor",
       "motivo": "Parada de Máquina", "observaciones": "MTO CAMBIA CARBONES DEL MOTOR DEL EXT PPAL"},
      {"codigo_evento": 10891948, "maquina": "R9", "inicio": "2026-11-15 08:00", "fin": "2026-11-15 08:30",
       "grupo": "Comercialización", "codigo": "Cambio de pedido", "subcodigo": "Formato", "motivo": "Setup"},
      {"codigo_evento": 10891949, "maquina": "R9", "inicio": "2026-11-20 10:00", "minutos": 45,
       "grupo": "Mantenimiento", "codigo": "Bobinadora", "subcodigo": "Cuchilla", "observaciones": "Cambio de cuchilla"}
    ]';
begin
    v_motor := (rpc_crear_nodo(v_ext, 'Motor extrusor principal A') ->> 'id')::bigint;

    -- 1) Importar y volver a importar: no duplica
    v := rpc_tnp_importar(filas, 'paradas_nov.xlsx', 'Logística');
    if (v ->> 'nuevos')::int <> 3 then raise exception 'primera carga: %', v; end if;
    v := rpc_tnp_importar(filas, 'paradas_nov.xlsx', 'Logística');
    if (v ->> 'nuevos')::int <> 0 or (v ->> 'actualizados')::int <> 3 then raise exception 'segunda carga: %', v; end if;
    if (select count(*) from registro_paradas) <> 3 then raise exception 'se duplicaron eventos'; end if;
    -- minutos calculados desde inicio/fin cuando no vienen
    if (select minutos from registro_paradas where codigo_evento = 10891948) <> 30 then
        raise exception 'no calculó los minutos';
    end if;
    -- sin mapeo, sin nodo
    if exists (select 1 from registro_paradas where activo_id is not null) then raise exception 'nodo sin mapeo'; end if;

    -- 2) Mapear: la máquina sola -> raíz; código+subcódigo -> el motor
    perform rpc_tnp_guardar_mapeo('R9', null, null, v_r9, 'Javier');
    if (select count(*) from registro_paradas where activo_id = v_r9) <> 3 then raise exception 'mapeo de la máquina'; end if;
    v := rpc_tnp_guardar_mapeo('r9', 'Extrusor Principal A', 'Motor', v_motor, 'Javier');
    if (v ->> 'reubicados')::int <> 1 then raise exception 'reubicados: %', v; end if;
    if (select activo_id from registro_paradas where codigo_evento = 10891947) <> v_motor then
        raise exception 'el evento del motor no quedó en el nodo del motor';
    end if;
    -- mapeo solo por código
    perform rpc_tnp_guardar_mapeo('R9', 'Bobinadora', null, (select id from maquinas where codigo = 'R9-BOB'), 'Javier');
    if (select activo_id from registro_paradas where codigo_evento = 10891949) <> (select id from maquinas where codigo = 'R9-BOB') then
        raise exception 'mapeo por código';
    end if;
    -- un evento nuevo ya entra mapeado
    perform rpc_tnp_importar('[{"codigo_evento": 10891950, "maquina": "R9", "inicio": "2026-11-21 10:00", "minutos": 20,
                               "grupo": "Mantenimiento", "codigo": "Extrusor Principal A", "subcodigo": "Motor",
                               "observaciones": "Motor recalienta"}]'::jsonb);
    if (select activo_id from registro_paradas where codigo_evento = 10891950) <> v_motor then
        raise exception 'evento nuevo sin mapear';
    end if;
    -- quitar un mapeo devuelve el evento a la raíz; volver a ponerlo
    perform rpc_tnp_guardar_mapeo('R9', 'Extrusor Principal A', 'Motor', null);
    if (select activo_id from registro_paradas where codigo_evento = 10891947) <> v_r9 then raise exception 'no volvió a la raíz'; end if;
    perform rpc_tnp_guardar_mapeo('R9', 'Extrusor Principal A', 'Motor', v_motor);
    -- validaciones
    v_falla := false;
    begin perform rpc_tnp_guardar_mapeo('R9', null, 'Motor', v_motor); exception when others then v_falla := true; end;
    if not v_falla then raise exception 'aceptó subcódigo sin código'; end if;
    v_falla := false;
    begin perform rpc_tnp_importar('[{"maquina": "R9", "inicio": "2026-11-21 10:00"}]'::jsonb); exception when others then v_falla := true; end;
    if not v_falla then raise exception 'aceptó una fila sin código de evento'; end if;

    -- 3) Plan de acción -> OT vinculada
    insert into acciones_tnp (linea, anio, mes, codigo, subcodigo, issue, accion, responsable)
    values ('R9', 2026, 11, 'Extrusor Principal A', 'Motor', 'Carbones del motor gastados', 'Revisar colector', 'Javier')
    returning id into v_acc;
    v := rpc_tnp_accion_crear_ot(v_acc, 'Javier');
    v_ot := (v ->> 'ot_id')::bigint;
    if (select maquina_id from ots where id = v_ot) <> v_motor then raise exception 'la OT no quedó en el motor'; end if;
    if (select ot_id from acciones_tnp where id = v_acc) <> v_ot then raise exception 'la acción no quedó vinculada'; end if;
    if (select estado from acciones_tnp where id = v_acc) <> 'En proceso' then raise exception 'estado de la acción'; end if;
    if not exists (select 1 from ot_eventos where ot_id = v_ot) then raise exception 'sin evento en la bitácora'; end if;
    v_falla := false;
    begin perform rpc_tnp_accion_crear_ot(v_acc, 'Javier'); exception when others then v_falla := true; end;
    if not v_falla then raise exception 'creó dos OTs para la misma acción'; end if;
    -- acción de una causa sin mapear: hay que elegir el equipo
    insert into acciones_tnp (linea, anio, mes, codigo, issue) values ('LB3', 2026, 11, 'Otra', 'x') returning id into v_acc;
    v_falla := false;
    begin perform rpc_tnp_accion_crear_ot(v_acc, 'Javier'); exception when others then v_falla := true; end;
    if not v_falla then raise exception 'creó una OT sin equipo'; end if;
    v := rpc_tnp_accion_crear_ot(v_acc, 'Javier', v_ext);
    if (select maquina_id from ots where id = (v ->> 'ot_id')::bigint) <> v_ext then raise exception 'equipo elegido'; end if;

    -- 4) La búsqueda de fallas similares incluye las paradas de Mantenimiento (no las de otros grupos)
    if not exists (select 1 from rpc_buscar_fallas_similares('cambia carbones motor', v_motor, 5) where origen = 'tnp') then
        raise exception 'la búsqueda no encontró la parada de mantenimiento';
    end if;
    if exists (select 1 from rpc_buscar_fallas_similares('cambio de pedido formato', null, 5) where origen = 'tnp') then
        raise exception 'la búsqueda trajo una parada que no es de mantenimiento';
    end if;

    -- 5) Objetivos únicos por línea y mes
    insert into objetivos_tnp (linea, anio, mes, horas) values ('R9', 2026, 11, 20);
    v_falla := false;
    begin insert into objetivos_tnp (linea, anio, mes, horas) values ('r9', 2026, 11, 30); exception when others then v_falla := true; end;
    if not v_falla then raise exception 'objetivo duplicado'; end if;

    raise notice 'PRUEBAS DE TNP OK';
end $$;

do $$
declare t text;
begin
    foreach t in array array['registro_paradas', 'mapeo_causas_tnp', 'objetivos_tnp', 'tnp_anios_anteriores', 'acciones_tnp'] loop
        if has_table_privilege('anon', 'public.' || t, 'select') then raise exception 'anon lee %', t; end if;
        if not (select relrowsecurity from pg_class where oid = ('public.' || t)::regclass) then raise exception '% sin RLS', t; end if;
    end loop;
    if has_function_privilege('anon', 'public.rpc_tnp_importar(jsonb, text, text)', 'execute')
       or has_function_privilege('anon', 'public.rpc_tnp_accion_crear_ot(bigint, text, bigint)', 'execute')
       or has_function_privilege('anon', 'public.rpc_buscar_fallas_similares(text, bigint, integer, bigint, numeric)', 'execute') then
        raise exception 'anon puede ejecutar funciones de TNP';
    end if;
    raise notice 'PERMISOS DE TNP OK';
end $$;
\i sql/13_tnp.sql
