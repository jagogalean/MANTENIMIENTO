-- Pruebas de sql/09_stock.sql (correr después de esquema_base, 08, 08b y 09).
-- Tiene que terminar con «PRUEBAS DE STOCK OK» y «PERMISOS DE STOCK OK».
do $$
declare
    v_rod   bigint := (select id from repuestos where codigo_interno = 'REP-0123');
    v_cor   bigint := (select id from repuestos where codigo_interno = 'REP-0200');
    v_ext   bigint := (select id from maquinas where codigo = 'R9-PB-EXT');
    v_ot    bigint;
    v       jsonb;
    falla   boolean;
begin
    -- Inventario físico inicial: un ajuste por cada repuesto con stock, una sola vez
    assert (select count(*) from movimientos_stock where repuesto_id = v_rod and observacion = 'Inventario físico inicial') = 1, 'ajuste inicial';
    assert not exists (select 1 from movimientos_stock where repuesto_id = v_cor), 'sin stock no hay ajuste inicial';

    -- El stock no se edita a mano
    falla := false;
    begin update repuestos set stock_actual = 99 where id = v_rod; exception when others then falla := true; end;
    assert falla, 'editar el stock a mano tiene que fallar';
    update repuestos set ubicacion = 'Estante 1 - Casillero 27' where id = v_rod;     -- lo demás sí se edita

    -- Salida a una OT: descuenta, queda en ot_repuestos con costo y equipo, y en el historial
    insert into ots (codigo, maquina_id) values ('OT-0100', v_ext) returning id into v_ot;
    v := rpc_movimiento_stock(v_rod, 'Salida', 3, 'Javier', v_ot);
    assert (v ->> 'stock_actual')::int = 7, 'salida descuenta';
    assert (select activo_id from ot_repuestos where ot_id = v_ot) = v_ext, 'consumo en el equipo de la OT';
    assert (select costo_unitario from ot_repuestos where ot_id = v_ot) = 50000, 'costo del momento';
    assert (select activo_id from movimientos_stock where ot_id = v_ot and tipo = 'Salida') = v_ext, 'movimiento con equipo';

    -- Salida sin OT ni destino: no
    falla := false;
    begin perform rpc_movimiento_stock(v_rod, 'Salida', 1); exception when others then falla := true; end;
    assert falla, 'salida sin destino';
    v := rpc_movimiento_stock(v_rod, 'Salida', 1, 'Javier', null, null, 'Uso general de planta');
    assert (v ->> 'stock_actual')::int = 6, 'salida con destino';

    -- Devolución: vuelve al stock y resta del consumo de la OT
    v := rpc_movimiento_stock(v_rod, 'Devolución', 1, 'Javier', v_ot);
    assert (v ->> 'stock_actual')::int = 7, 'devolución suma';
    assert (select sum(cantidad_usada) from ot_repuestos where ot_id = v_ot) = 2, 'consumo neto de la OT';
    falla := false;
    begin perform rpc_movimiento_stock(v_rod, 'Devolución', 5, 'Javier', v_ot); exception when others then falla := true; end;
    assert falla, 'no se devuelve más de lo usado';

    -- Reserva: baja el disponible pero no el físico
    v := rpc_movimiento_stock(v_rod, 'Reserva', 4, 'Javier', v_ot);
    assert (v ->> 'stock_actual')::int = 7 and (v ->> 'stock_reservado')::int = 4 and (v ->> 'disponible')::int = 3, 'reserva';
    falla := false;
    begin perform rpc_movimiento_stock(v_rod, 'Salida', 4, 'Javier', null, null, 'Otro uso'); exception when others then falla := true; end;
    assert falla, 'lo reservado no lo usa otro';
    -- la OT que reservó sí lo usa, y se libera su reserva
    v := rpc_movimiento_stock(v_rod, 'Salida', 3, 'Javier', v_ot);
    assert (v ->> 'stock_actual')::int = 4 and (v ->> 'stock_reservado')::int = 1, 'usa lo reservado';
    v := rpc_movimiento_stock(v_rod, 'Liberación de reserva', 1, 'Javier', v_ot);
    assert (v ->> 'stock_reservado')::int = 0, 'liberación';

    -- Entrada con costo nuevo
    v := rpc_movimiento_stock(v_cor, 'Entrada', 5, 'Javier', null, null, null, null, 32000);
    assert (select stock_actual from repuestos where id = v_cor) = 5 and (select costo_unitario from repuestos where id = v_cor) = 32000, 'entrada';

    -- Ajuste por conteo físico: queda la diferencia
    v := rpc_ajuste_stock(v_cor, 3, 'Javier');
    assert (select cantidad from movimientos_stock where repuesto_id = v_cor and tipo = 'Ajuste') = -2, 'ajuste guarda la diferencia';

    -- La función vieja de la app también deja movimiento
    perform consumir_repuesto(v_ot, v_cor, 1);
    assert (select count(*) from movimientos_stock where repuesto_id = v_cor and tipo = 'Salida') = 1, 'consumir_repuesto registra';
    falla := false;
    begin perform consumir_repuesto(v_ot, v_cor, 50); exception when others then falla := sqlerrm like 'STOCK_INSUFICIENTE%'; end;
    assert falla, 'stock insuficiente con el mensaje de siempre';

    -- Alta de un repuesto con stock: deja su movimiento
    insert into repuestos (nombre, codigo_interno, stock_actual) values ('Rodamiento 6206', 'REP-0300', 2);
    assert exists (select 1 from movimientos_stock m join repuestos r on r.id = m.repuesto_id
                    where r.codigo_interno = 'REP-0300' and m.cantidad = 2), 'alta con stock';

    -- Parecidos: «rodamiento 6205» encuentra «Rodamiento 6205 2RS»
    assert (select codigo_interno from rpc_repuestos_parecidos('rodamiento 6205') limit 1) = 'REP-0123', 'duplicado';
    assert not exists (select 1 from rpc_repuestos_parecidos('ab')), 'texto corto';

    -- Repuestos instalados en un nodo
    insert into activo_repuestos (activo_id, repuesto_id, cantidad_instalada) values (v_ext, v_rod, 2);
    assert (select count(*) from activo_repuestos where repuesto_id = v_rod) = 1, 'dónde se usa';
    raise notice 'PRUEBAS DE STOCK OK';
end $$;

do $$ begin
    assert not has_function_privilege('anon', 'public.rpc_movimiento_stock(bigint, text, integer, text, bigint, bigint, text, bigint, numeric, text, text, bigint)', 'execute'), 'anon no mueve stock';
    assert not has_function_privilege('authenticated', 'public.rpc_ajuste_stock(bigint, integer, text, text)', 'execute'), 'authenticated no ajusta';
    assert not has_function_privilege('anon', 'public.consumir_repuesto(bigint, bigint, integer)', 'execute'), 'anon no consume';
    assert has_function_privilege('service_role', 'public.rpc_movimiento_stock(bigint, text, integer, text, bigint, bigint, text, bigint, numeric, text, text, bigint)', 'execute'), 'la app sí';
    raise notice 'PERMISOS DE STOCK OK';
end $$;
