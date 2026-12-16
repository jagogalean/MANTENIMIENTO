-- Pruebas de sql/10_paradas.sql (correr después de esquema_base, 08, 08b, 09 y 10).
-- Tiene que terminar con «PRUEBAS DE PARADAS OK» y «PERMISOS DE PARADAS OK».
do $$
declare
    v_r9     bigint := (select id from maquinas where codigo = 'R9');
    v_ext    bigint := (select id from maquinas where codigo = 'R9-PB-EXT');
    v_cmp    bigint := (select id from maquinas where codigo = 'PER-CMP');
    v_sello  bigint;
    v_filtro bigint;
    v_p1     bigint;
    v_p2     bigint;
    v_ot     bigint;
    v_aviso  bigint;
    v_paso   bigint;
    v_item   bigint;
    v_item_av bigint;
    v_item_paso bigint;
    v_ot_gen bigint;
    v        jsonb;
    falla    boolean;
begin
    -- Repuestos de prueba: 3 sellos en stock, 0 filtros
    insert into repuestos (nombre, codigo_interno, stock_actual) values ('Sello mecánico 35', 'REP-0900', 3) returning id into v_sello;
    insert into repuestos (nombre, codigo_interno, stock_actual) values ('Filtro de aire', 'REP-0901', 0) returning id into v_filtro;

    -- Tareas fijas del TPM de la R9
    insert into plantillas_parada (tipo_parada, linea_id, bloque, descripcion, prioridad)
    values ('TPM', v_r9, 'Autónomo', 'Limpieza general de la canasta', 'B'),
           ('TPM', null, 'Seguridad', 'Bloqueo y etiquetado (LOTO) de tableros', 'A'),
           ('TPM', v_cmp, 'Autónomo', 'No corresponde a la R9', 'C');

    -- «Otros motivos» exige aclaración
    falla := false;
    begin perform rpc_crear_parada('Parada rara', 'Otros motivos', current_date + 10); exception when others then falla := true; end;
    assert falla, 'otros motivos sin aclaración';

    v := rpc_crear_parada('TPM R9 enero', 'TPM', current_date + 20, '06:00', 8, v_r9, null, null, 'Javier');
    v_p1 := (v ->> 'parada_id')::bigint;
    assert (v ->> 'tareas_fijas')::int = 2, 'carga las tareas fijas del tipo y la línea';
    assert (select count(*) from parada_items where parada_id = v_p1 and bloque = 'Seguridad') = 1, 'tarea de seguridad';
    v := rpc_crear_parada('TPM R9 marzo', 'TPM', current_date + 80, '06:00', 12, v_r9);
    v_p2 := (v ->> 'parada_id')::bigint;

    -- Diferir una OT: queda «Diferida a parada», con 2 sellos reservados y 1 filtro a comprar
    insert into ots (codigo, maquina_id, estado, etapa) values ('OT-0200', v_ext, 'Pendiente', 'nueva') returning id into v_ot;
    v := rpc_diferir_a_parada(null, 'ot', v_ot, 'Cambiar sello del cañón B', 'No se puede parar la línea', null, 'A',
                              'Planificado', 4, 'Mecánica',
                              ('[{"repuesto_id": ' || v_sello || ', "cantidad": 2}, {"repuesto_id": ' || v_filtro || ', "cantidad": 1}]')::jsonb,
                              'Javier');
    v_item := (v ->> 'item_id')::bigint;
    assert (v ->> 'parada_id')::bigint = v_p1, 'por defecto va a la próxima parada abierta';
    assert (v ->> 'reservados')::int = 2 and (v ->> 'faltan')::int = 1, 'reserva lo que hay, falta lo otro';
    assert (select estado || '/' || etapa from ots where id = v_ot) = 'Diferida a parada/diferida', 'OT diferida';
    assert (select activo_id from parada_items where id = v_item) = v_ext, 'equipo de la OT';
    assert (select stock_reservado from repuestos where id = v_sello) = 2, 'stock reservado';
    assert stock_reservado_para(v_sello, null, v_p1) = 2, 'reservado para la parada';
    assert exists (select 1 from ot_eventos where ot_id = v_ot and etapa = 'diferida'), 'bitácora';
    assert (select estado from parada_items where id = v_item) = 'Pendiente', 'falta un repuesto: no está listo';

    -- No se difiere dos veces lo mismo
    falla := false;
    begin perform rpc_diferir_a_parada(v_p2, 'ot', v_ot, 'Otra vez'); exception when others then falla := true; end;
    assert falla, 'doble diferimiento';

    -- Lo reservado para la parada no lo usa otro
    falla := false;
    begin perform rpc_movimiento_stock(v_sello, 'Salida', 2, 'Juan', null, null, 'Otro uso'); exception when others then falla := true; end;
    assert falla, 'reserva protegida';

    -- Llega el filtro: se reserva y el trabajo queda «Repuestos OK»
    perform rpc_movimiento_stock(v_filtro, 'Entrada', 1, 'Javier');
    assert rpc_parada_reservar(v_p1, 'Javier') = 1, 'reserva lo que llegó';
    assert (select estado from parada_items where id = v_item) = 'Repuestos OK', 'repuestos listos';

    -- Diferir un aviso QR
    insert into solicitudes_falla (equipo_id, descripcion) values (v_cmp, 'Pierde aceite') returning id into v_aviso;
    v := rpc_diferir_a_parada(v_p1, 'aviso', v_aviso, 'Pierde aceite el compresor', 'Esperar parada', null, 'C');
    v_item_av := (v ->> 'item_id')::bigint;
    assert (select estado from solicitudes_falla where id = v_aviso) = 'Diferido a parada', 'aviso diferido';
    assert (select activo_id from parada_items where id = v_item_av) = v_cmp, 'equipo del aviso';

    -- Diferir un paso negativo del preventivo
    insert into ot_pasos (ot_id, activo_id, descripcion, codigo_respuesta) values (v_ot, v_ext, 'Ruido en reductor', -61)
        returning id into v_paso;
    v := rpc_diferir_a_parada(v_p1, 'preventivo', v_paso, 'Revisar ruido en reductor', null, null, 'B', 'Planificado', 2, null,
                              '[{"texto": "Retén 40x62", "cantidad": 1}]'::jsonb);
    v_item_paso := (v ->> 'item_id')::bigint;
    assert (select count(*) from parada_item_repuestos where item_id = v_item_paso and repuesto_id is null) = 1, 'repuesto en texto libre';

    -- Cancelar y volver a diferir el aviso: vuelve a «Pendiente» y se puede diferir de nuevo
    perform rpc_parada_cancelar_item(v_item_av, 'Javier', 'Se resolvió en marcha');
    assert (select estado from solicitudes_falla where id = v_aviso) = 'Pendiente', 'aviso vuelve';
    v := rpc_diferir_a_parada(v_p1, 'aviso', v_aviso, 'Pierde aceite el compresor', null, null, 'C');
    v_item_av := (v ->> 'item_id')::bigint;

    -- OK desde el celular ⇄ Realizado
    update parada_items set ok = true where parada_id = v_p1 and bloque = 'Autónomo';
    assert (select estado from parada_items where parada_id = v_p1 and bloque = 'Autónomo') = 'Realizado', 'ok → realizado';

    -- Iniciar: OTs en bloque de lo planificado; la OT diferida vuelve; las reservas pasan a la OT
    v := rpc_parada_iniciar(v_p1, 'Javier');
    assert (v ->> 'ots_generadas')::int = 3, 'OTs generadas (OT diferida + aviso + paso del preventivo): ' || v::text;
    assert (select estado from paradas where id = v_p1) = 'En curso' and (select inicio_real from paradas where id = v_p1) is not null, 'en curso';
    assert (select ot_generada_id from parada_items where id = v_item) = v_ot, 'reusa la OT diferida';
    assert (select etapa || '/' || estado from ots where id = v_ot) = 'programada/Pendiente', 'OT vuelve al trabajo';
    assert stock_reservado_para(v_sello, v_ot, null) = 2 and stock_reservado_para(v_sello, null, v_p1) = 0, 'reserva pasó a la OT';
    v_ot_gen := (select ot_generada_id from parada_items where id = v_item_paso);
    assert (select origen || '/' || prioridad || '/' || etapa from ots where id = v_ot_gen) = 'parada/Media/programada', 'OT nueva';
    assert (select ot_correctiva_id from ot_pasos where id = v_paso) = v_ot_gen, 'el paso queda vinculado';
    assert (select estado || '/' || ot_id from solicitudes_falla where id = v_aviso)
        = 'Convertido a OT/' || (select ot_generada_id from parada_items where id = v_item_av), 'el aviso queda con su OT';
    assert not exists (select 1 from parada_items where parada_id = v_p1 and bloque <> 'Planificado' and ot_generada_id is not null),
        'autónomo y seguridad no generan OT';
    assert rpc_parada_generar_ots(v_p1, 'Javier') = 0, 'no duplica OTs';

    -- Se usa el sello en la OT: consume lo reservado
    perform rpc_movimiento_stock(v_sello, 'Salida', 2, 'Juan', v_ot);
    assert (select stock_actual || '/' || stock_reservado from repuestos where id = v_sello) = '1/0', 'consumo de lo reservado';

    -- Se cierra la OT de la parada; el paso del preventivo no se hizo
    update ots set estado = 'Completada', etapa = 'cerrada' where id = v_ot;
    v := rpc_parada_cerrar(v_p1, 'Javier', null, null);
    assert (select estado from parada_items where id = v_item) = 'Realizado', 'OT cerrada = realizado';
    assert (select estado from parada_items where id = v_item_paso) = 'No realizado', 'no realizado';
    assert (select estado from paradas where id = v_p1) = 'Cerrada', 'parada cerrada';
    assert stock_reservado_para(v_filtro, null, v_p1) = 0, 'sin reservas colgadas';

    -- Una parada cerrada no acepta trabajos
    falla := false;
    begin perform rpc_diferir_a_parada(v_p1, 'manual', null, 'Algo'); exception when others then falla := true; end;
    assert falla, 'parada cerrada';

    -- Pasar los no realizados a la próxima con un clic
    assert rpc_parada_mover_pendientes(v_p1, v_p2, 'Javier') >= 2, 'mueve los no realizados';
    assert exists (select 1 from parada_items where parada_id = v_p2 and origen_tipo = 'ot' and origen_id = v_ot_gen),
        'la OT abierta del paso pasa como OT';
    assert (select etapa from ots where id = v_ot_gen) = 'diferida', 'y queda diferida a la nueva parada';
    assert (select esperando_a from ots where id = v_ot_gen) = 'TPM R9 marzo', 'esperando la parada nueva';
    assert (select movido_a_item_id from parada_items where id = v_item_paso) is not null, 'queda el rastro';
    assert rpc_parada_mover_pendientes(v_p1, v_p2, 'Javier') = 0, 'no mueve dos veces';
    raise notice 'PRUEBAS DE PARADAS OK';
end $$;

do $$ begin
    assert not has_function_privilege('anon', 'public.rpc_diferir_a_parada(bigint, text, bigint, text, text, bigint, text, text, numeric, text, jsonb, text, text, boolean, bigint, numeric, numeric, text, text)', 'execute'), 'anon no difiere';
    assert not has_function_privilege('authenticated', 'public.rpc_parada_cerrar(bigint, text, timestamptz, bigint)', 'execute'), 'authenticated no cierra';
    assert not has_table_privilege('anon', 'public.parada_items', 'select'), 'anon no ve las paradas';
    assert has_function_privilege('service_role', 'public.rpc_parada_iniciar(bigint, text, timestamptz)', 'execute'), 'la app sí';
    raise notice 'PERMISOS DE PARADAS OK';
end $$;
