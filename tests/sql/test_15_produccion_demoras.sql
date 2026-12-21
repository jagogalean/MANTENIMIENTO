-- Pruebas de sql/15_produccion_demoras.sql (correr después de esquema_base y la 15)
do $$
declare
    v_id bigint;
begin
    if (select count(*) from public.tipos_demora) < 5 then
        raise exception 'faltan los tipos de demora iniciales';
    end if;
    if (select horas from public.tipos_demora where nombre = 'Falta de materia prima') <> 120 then
        raise exception 'falta de MP tiene que sumar 5 días';
    end if;
    insert into public.demoras_produccion (maquina, causa, horas_estimadas, inicio)
    values ('RFH9', 'mantenimiento', 72, '2026-12-21 08:00') returning id into v_id;
    begin
        insert into public.demoras_produccion (maquina, causa, horas_estimadas) values ('RFH9', 'lluvia', 5);
        raise exception 'aceptó una causa inválida';
    exception when check_violation then null;
    end;
    begin
        update public.demoras_produccion set fin = '2026-12-20 00:00' where id = v_id;
        raise exception 'aceptó fin antes del inicio';
    exception when check_violation then null;
    end;
    insert into public.saldos_produccion (clave, decision, kg) values ('op:1791', 'baja', 12);
    begin
        insert into public.saldos_produccion (clave, decision, kg) values ('op:1792', 'regalar', 12);
        raise exception 'aceptó una decisión inválida';
    exception when check_violation then null;
    end;
    if (select valor from public.parametros_produccion where clave = 'alerta_saldo_dias') <> 2 then
        raise exception 'falta el parámetro de alerta';
    end if;
    raise notice 'PRUEBAS DE DEMORAS DE PRODUCCION OK';
end $$;

do $$
begin
    if has_table_privilege('anon', 'public.demoras_produccion', 'select')
       or has_table_privilege('authenticated', 'public.saldos_produccion', 'insert') then
        raise exception 'anon/authenticated no deberían tocar las tablas de producción';
    end if;
    raise notice 'PERMISOS DE DEMORAS DE PRODUCCION OK';
end $$;

-- idempotente
\i sql/15_produccion_demoras.sql
