-- ============================================================
-- Árbol inicial de la planta (confirmado por Javier el 16/12/2026)
-- Requiere sql/08_arbol_activos.sql aplicado antes.
--
-- Antes: 32 equipos sueltos (la R9, sus 20 partes R9-* y 11 periféricos PER-*).
-- Después:
--
--   001  COEX Reifenhäuser Evolution 9 capas
--        001A Planta baja  · 001B Piso 1 · 001C Piso 2 · 001D Piso 3 · 001E Bobinadora
--        (cada parte R9-* queda debajo de su piso: 001A01 Extrusoras, 001A02 Cabezal, ...)
--   002  Aire comprimido        → Compresor a tornillo, Secador de aire
--   003  Energía eléctrica      → Generador, Transformador, Tableros de planta
--   004  Climatización          → Chiller de climatizadores, Climatizadores, Aires acondicionados, Extractores
--   005  Montacargas eléctrico
--   006  Cortadoras de conos
--
-- Las OTs, planes, fallas, rutinas y QR siguen apuntando al mismo equipo (mismo id).
-- El código de siempre (R9-PB-EXT, PER-CMP, ...) no cambia; los códigos de árbol anteriores
-- quedan en historial_codigos_activos. Los nombres de las partes pierden el prefijo «COEX R9 › ».
-- Si algo no coincide con lo esperado, el script se detiene sin cambiar nada.
-- Si ya se corrió (la R9 ya tiene pisos), no hace nada.
-- ============================================================

do $$
declare
    v_r9     bigint;
    v_grupo  bigint;
    v_cant   integer;
    r        record;
    g        record;
    v_cod    text;
    i        integer;
begin
    select id into v_r9 from public.maquinas where codigo = 'R9';
    if v_r9 is null then
        raise exception 'No encuentro la máquina con código R9.';
    end if;
    if exists (select 1 from public.maquinas where parent_id = v_r9) then
        raise notice 'La R9 ya tiene su árbol: no se hace nada.';
        return;
    end if;
    select count(*) into v_cant from public.maquinas where codigo like 'R9-%' and parent_id is null;
    if v_cant <> 20 then
        raise exception 'Esperaba 20 partes de la R9 sueltas y encontré %.', v_cant;
    end if;
    select count(*) into v_cant from public.maquinas
     where codigo in ('PER-CMP','PER-SEC','PER-GEN','PER-TRF','PER-TAB','PER-CHC','PER-CLI','PER-AAC',
                      'PER-EXT','PER-MTC','PER-CCO') and parent_id is null;
    if v_cant <> 11 then
        raise exception 'Esperaba los 11 periféricos sueltos y encontré %.', v_cant;
    end if;

    -- 1) R9: pisos y Bobinadora
    for g in select * from (values (1, 'Planta baja', 'R9-PB-%'), (2, 'Piso 1', 'R9-P1-%'),
                                   (3, 'Piso 2', 'R9-P2-%'), (4, 'Piso 3', 'R9-P3-%')) t(n, nombre, patron) order by n loop
        v_grupo := (public.rpc_crear_nodo(v_r9, g.nombre, 'Conjunto') ->> 'id')::bigint;
        for r in select id from public.maquinas where codigo like g.patron and parent_id is null order by id loop
            perform public.rpc_mover_nodo(r.id, v_grupo);
        end loop;
    end loop;
    perform public.rpc_mover_nodo((select id from public.maquinas where codigo = 'R9-BOB'), v_r9);
    update public.maquinas
       set nombre = regexp_replace(nombre, '^COEX R9 › ', '')
     where id in (select public.fn_descendientes(v_r9)) and nombre like 'COEX R9 › %';

    -- 2) Periféricos agrupados (los grupos toman los primeros códigos libres: 002, 003, 004)
    for g in select * from (values (1, 'Aire comprimido', array['PER-CMP','PER-SEC']),
                                   (2, 'Energía eléctrica', array['PER-GEN','PER-TRF','PER-TAB']),
                                   (3, 'Climatización', array['PER-CHC','PER-CLI','PER-AAC','PER-EXT'])) t(n, nombre, codigos)
             order by n loop
        v_grupo := (public.rpc_crear_nodo(null, g.nombre, 'Maquina') ->> 'id')::bigint;
        update public.maquinas
           set seccion = 'Periféricos',
               criticidad = (select min(criticidad) from public.maquinas where codigo = any(g.codigos))
         where id = v_grupo;
        i := 0;
        foreach v_cod in array g.codigos loop
            perform public.rpc_mover_nodo((select id from public.maquinas where codigo = v_cod), v_grupo);
        end loop;
    end loop;

    -- 3) Los que quedan solos pasan a los siguientes códigos libres (005, 006)
    for r in select id, codigo_jerarquico from public.maquinas where codigo in ('PER-MTC', 'PER-CCO') order by id loop
        select public.arbol_segmento(1, n) into v_cod
          from generate_series(1, 999) n
         where not exists (select 1 from public.maquinas where codigo_jerarquico = public.arbol_segmento(1, n))
         order by n limit 1;
        insert into public.historial_codigos_activos (activo_id, codigo_anterior, codigo_nuevo, motivo)
        values (r.id, r.codigo_jerarquico, v_cod, 'Renumerado al armar el árbol');
        update public.maquinas set codigo_jerarquico = v_cod where id = r.id;
    end loop;

    -- 4) Orden de la lista de máquinas = su código
    update public.maquinas set orden = codigo_jerarquico::integer where parent_id is null;
end $$;

-- Resultado
select codigo_jerarquico, codigo, nombre, tipo_nodo
  from public.maquinas
 order by codigo_jerarquico;
