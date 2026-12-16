-- Pruebas de sql/08_arbol_activos.sql y 08b (criterios de aceptación de la Fase 1, parte base de datos).
-- Correr sobre tests/sql/esquema_base.sql + 08 + 08b. Cada bloque falla con un mensaje si algo no da.
\set ON_ERROR_STOP 1

do $$
declare
    v_r9 bigint := (select id from maquinas where codigo = 'R9');
    v_ext bigint := (select id from maquinas where codigo = 'R9-PB-EXT');
    v jsonb; a bigint; b bigint; c bigint; d bigint; e bigint; f bigint;
begin
    -- 08b: la R9 con 4 pisos + Bobinadora, las partes debajo de su piso; periféricos agrupados
    assert (select count(*) from maquinas where parent_id = v_r9) = 5, 'la R9 tiene 4 pisos y la Bobinadora';
    assert (select count(*) from public.fn_descendientes(v_r9)) = 25, 'R9 + 4 pisos + 20 partes';
    assert (select codigo_jerarquico from maquinas where id = v_ext) = '001A01', 'Extrusoras = 001A01';
    assert (select codigo_jerarquico from maquinas where codigo = 'R9-P3-TAB') = '001D05', 'Tableros 3er piso = 001D05';
    assert (select codigo_jerarquico from maquinas where codigo = 'R9-BOB') = '001E', 'Bobinadora = 001E';
    assert (select codigo_jerarquico from maquinas where codigo = 'PER-CMP') = '002A', 'Compresor = 002A';
    assert (select codigo_jerarquico from maquinas where codigo = 'PER-CCO') = '006', 'Cortadoras = 006';
    assert (select count(*) from maquinas where parent_id is null) = 6, '6 máquinas raíz';
    assert (select nombre from maquinas where id = v_ext) = 'Extrusoras (cañones) A a I', 'sin prefijo COEX R9';
    assert (select codigo from maquinas where id = v_ext) = 'R9-PB-EXT', 'el código de siempre no cambia';
    assert (select tipo_nodo from maquinas where id = v_ext) = 'Subconjunto', 'tipo Subconjunto';
    assert (select ruta from v_arbol_activos where id = v_ext) = 'COEX Reifenhäuser Evolution 9 capas › Planta baja › Extrusoras (cañones) A a I', 'ruta';
    assert (select maquina_id from ots where codigo = 'OT-0001') = v_ext, 'la OT sigue en el mismo equipo';

    -- Crear una máquina y 4 niveles de hijos
    a := (public.rpc_crear_nodo(null, 'Extrusora de prueba', null, null, null) ->> 'id')::bigint;
    b := (public.rpc_crear_nodo(a, 'Extrusor principal', null, null, null) ->> 'id')::bigint;
    c := (public.rpc_crear_nodo(b, 'Reductor', null, null, null) ->> 'id')::bigint;
    d := (public.rpc_crear_nodo(c, 'Rodamiento lado motor', null, null, null) ->> 'id')::bigint;
    e := (public.rpc_crear_nodo(c, 'Retén de salida', null, null, null) ->> 'id')::bigint;
    f := (public.rpc_crear_nodo(d, 'Jaula', null, null, null) ->> 'id')::bigint;
    assert (select codigo_jerarquico from maquinas where id = a) ~ '^[0-9]{3}$', 'máquina: 3 dígitos';
    assert (select codigo_jerarquico from maquinas where id = d) = (select codigo_jerarquico from maquinas where id = a) || 'A01a', 'componente nivel 4';
    assert (select codigo_jerarquico from maquinas where id = e) = (select codigo_jerarquico from maquinas where id = a) || 'A01b', 'segundo componente';
    assert (select codigo_jerarquico from maquinas where id = f) = (select codigo_jerarquico from maquinas where id = a) || 'A01a01', 'nivel 5: 2 dígitos';
    assert (select tipo_nodo from maquinas where id = c) = 'Subconjunto' and (select tipo_nodo from maquinas where id = f) = 'Componente', 'tipos';
    assert (select codigo from maquinas where id = d) = (select codigo_jerarquico from maquinas where id = d), 'código de siempre = jerárquico';
    assert (select count(*) from public.fn_descendientes(a)) = 6, 'descendientes';

    -- Una OT sobre un componente aparece en el historial de la máquina raíz
    insert into ots (codigo, maquina_id) values ('OT-0002', f);
    assert exists (select 1 from ots where maquina_id in (select public.fn_descendientes(a)) and codigo = 'OT-0002'), 'OT en la raíz';

    -- Mover el conjunto a la R9: se recalcula el subárbol y la OT sigue apuntando al mismo id
    v := public.rpc_mover_nodo(b, v_r9);
    assert v ->> 'codigo_jerarquico' = '001F', 'nuevo código del conjunto: ' || (v ->> 'codigo_jerarquico');
    assert (select codigo_jerarquico from maquinas where id = f) = '001F01a01', 'subárbol recalculado';
    assert (select nivel from maquinas where id = f) = 5, 'nivel';
    assert (select maquina_id from ots where codigo = 'OT-0002') = f, 'la OT no se rompe';
    assert (select count(*) from historial_codigos_activos where activo_id = f) = 1, 'historial del código';

    -- Mover un subconjunto a nivel 2 (cambia letra/número en todo el subárbol)
    v := public.rpc_mover_nodo(c, a);
    assert v ->> 'codigo_jerarquico' = (select codigo_jerarquico from maquinas where id = a) || 'A', 'pasa a conjunto';
    assert (select codigo_jerarquico from maquinas where id = d) = (select codigo_jerarquico from maquinas where id = a) || 'A01', 'nivel 3 = dígitos';
    assert (select codigo_jerarquico from maquinas where id = f) = (select codigo_jerarquico from maquinas where id = a) || 'A01a', 'nivel 4 = minúscula';

    -- Ciclos y borrado
    begin
        perform public.rpc_mover_nodo(a, d);
        raise exception 'no debía permitir el ciclo';
    exception when raise_exception then
        assert sqlerrm like '%adentro de sí mismo%', sqlerrm;
    end;
    begin
        delete from maquinas where id = f;
        raise exception 'no debía borrar un nodo con OTs';
    exception when raise_exception then
        assert sqlerrm like '%dalo de baja%', sqlerrm;
    end;

    -- Baja lógica en cascada y reactivación
    assert public.rpc_baja_nodo(c, false) = 4, 'baja de 4 nodos';
    assert not (select activo from maquinas where id = f), 'componente dado de baja';
    begin
        perform public.rpc_crear_nodo(c, 'Otro', null, null, null);
        raise exception 'no debía colgar de un nodo dado de baja';
    exception when raise_exception then
        assert sqlerrm like '%dado de baja%', sqlerrm;
    end;
    assert public.rpc_baja_nodo(c, true) = 1, 'reactivar';
    begin
        perform public.rpc_baja_nodo(d, true);
    end;

    -- Código dado a mano (carga masiva): válido y no válido
    v := public.rpc_crear_nodo(a, 'Cabezal', null, null, (select codigo_jerarquico from maquinas where id = a) || 'C');
    assert v ->> 'codigo_jerarquico' like '%C', 'código manual';
    begin
        perform public.rpc_crear_nodo(a, 'Malo', null, null, (select codigo_jerarquico from maquinas where id = a) || '01');
        raise exception 'no debía aceptar un código fuera de la regla';
    exception when raise_exception then
        assert sqlerrm like '%no corresponde%', sqlerrm;
    end;

    -- Profundidad máxima
    update arbol_config set profundidad_maxima = 3;
    begin
        perform public.rpc_crear_nodo(d, 'Muy profundo', null, null, null);
        raise exception 'no debía pasar la profundidad';
    exception when raise_exception then
        assert sqlerrm like '%profundidad máxima%', sqlerrm;
    end;
    update arbol_config set profundidad_maxima = 6;

    -- Alta desde la pantalla vieja de «Nueva máquina» (sin código jerárquico): toma el siguiente libre
    insert into maquinas (nombre, codigo) values ('Máquina nueva', 'NUEVA-01');
    assert (select codigo_jerarquico from maquinas where codigo = 'NUEVA-01') ~ '^[0-9]{3}$', 'raíz nueva con código';

    -- Códigos de respuesta
    assert (select count(*) from codigos_respuesta) = 12, 'carga inicial de códigos';
    assert (select signo from codigos_respuesta where codigo = -61) = '-', 'signo';
    raise notice 'PRUEBAS DEL ÁRBOL OK';
end $$;

-- El público no ve el árbol ni puede llamar las funciones
do $$ begin
    assert not has_table_privilege('anon', 'public.v_arbol_activos', 'select'), 'anon no lee el árbol';
    assert not has_function_privilege('anon', 'public.rpc_mover_nodo(bigint, bigint)', 'execute'), 'anon no mueve';
    assert not has_function_privilege('authenticated', 'public.rpc_crear_nodo(bigint, text, text, text, text)', 'execute'), 'authenticated no crea';
    assert has_function_privilege('service_role', 'public.rpc_crear_nodo(bigint, text, text, text, text)', 'execute'), 'la app sí';
    raise notice 'PERMISOS OK';
end $$;
