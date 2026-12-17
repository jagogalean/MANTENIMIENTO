-- Pruebas de sql/14_vista_campo.sql (correr después de esquema_base, 08 … 13 y 14)
do $$
declare
    v_ot  bigint;
    r     jsonb;
    n     integer;
begin
    insert into public.ots (codigo, maquina_id, descripcion) values ('OT-CAMPO-1', 50000001, 'Prueba campo') returning id into v_ot;

    -- iniciar dos veces no abre dos tramos
    r := public.rpc_ot_tiempo(v_ot, 'iniciar', 'Juan', null, now() - interval '3 hours');
    assert (r ->> 'abierto')::boolean, 'tramo abierto';
    r := public.rpc_ot_tiempo(v_ot, 'iniciar', 'Juan', null, now() - interval '2 hours');
    select count(*) into n from public.ot_tiempos where ot_id = v_ot;
    assert n = 1, 'iniciar dos veces no duplica';

    -- pausar cierra el tramo y calcula horas
    r := public.rpc_ot_tiempo(v_ot, 'pausar', 'Juan', null, now() - interval '1 hour');
    assert not (r ->> 'abierto')::boolean, 'pausado';
    assert (r ->> 'horas')::numeric = 2, 'dos horas: ' || r::text;
    assert (select horas_trabajadas from public.ots where id = v_ot) = 2, 'horas en la OT';

    -- dos técnicos a la vez suman
    perform public.rpc_ot_tiempo(v_ot, 'iniciar', 'Juan', null, now() - interval '50 minutes');
    perform public.rpc_ot_tiempo(v_ot, 'iniciar', 'Pedro', null, now() - interval '50 minutes');
    perform public.rpc_ot_tiempo(v_ot, 'terminar', 'Juan', null, now() - interval '20 minutes');
    r := public.rpc_ot_tiempo(v_ot, 'terminar', 'Pedro', null, now() - interval '20 minutes');
    assert (r ->> 'horas')::numeric = 3, 'suma de tramos: ' || r::text;
    assert (r ->> 'tramos')::integer = 3, 'tres tramos';

    -- pausar sin tramo abierto no falla ni cambia nada
    r := public.rpc_ot_tiempo(v_ot, 'pausar', 'Juan');
    assert (r ->> 'horas')::numeric = 3, 'sin cambios';

    -- validaciones
    begin
        perform public.rpc_ot_tiempo(v_ot, 'bailar', 'Juan');
        assert false, 'acción inválida';
    exception when raise_exception then null;
    end;
    begin
        perform public.rpc_ot_tiempo(-1, 'iniciar', 'Juan');
        assert false, 'OT inexistente';
    exception when raise_exception then null;
    end;
    update public.ots set estado = 'Completada', tipo_mantenimiento = 'Preventivo' where id = v_ot;
    begin
        perform public.rpc_ot_tiempo(v_ot, 'iniciar', 'Juan');
        assert false, 'OT cerrada';
    exception when raise_exception then null;
    end;

    -- sesiones: hash de 64 caracteres
    insert into public.sesiones_app (token_hash, usuario_id, expira_en)
    values (repeat('a', 64), gen_random_uuid(), now() + interval '60 days');
    begin
        insert into public.sesiones_app (token_hash, usuario_id, expira_en) values ('corto', gen_random_uuid(), now());
        assert false, 'hash corto';
    exception when check_violation then null;
    end;
    delete from public.sesiones_app;

    -- columnas nuevas
    perform creado_por from public.ots limit 1;
    perform ok_usuario, ok_en, foto_path from public.parada_items limit 1;
    raise notice 'PRUEBAS DE VISTA DE CAMPO OK';
end $$;

do $$
begin
    assert not has_table_privilege('anon', 'public.sesiones_app', 'select'), 'anon no lee sesiones';
    assert not has_table_privilege('authenticated', 'public.ot_tiempos', 'select'), 'authenticated no lee tiempos';
    assert not has_function_privilege('anon', 'public.rpc_ot_tiempo(bigint, text, text, bigint, timestamptz)', 'execute'),
        'anon no registra tiempos';
    assert has_function_privilege('service_role', 'public.rpc_ot_tiempo(bigint, text, text, bigint, timestamptz)', 'execute'),
        'la app sí';
    raise notice 'PERMISOS DE VISTA DE CAMPO OK';
end $$;

-- idempotente
\i sql/14_vista_campo.sql
