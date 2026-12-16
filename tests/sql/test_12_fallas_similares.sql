-- Pruebas de sql/12_fallas_similares.sql (correr después de esquema_base, 08, 08b, 09, 10, 11 y 12).
-- Tiene que terminar con «PRUEBAS DE FALLAS SIMILARES OK» y «PERMISOS DE FALLAS SIMILARES OK».
do $$
declare
    v_arr    bigint := (select id from maquinas where codigo = 'R9-P3-ARR');
    v_col    bigint := (select id from maquinas where codigo = 'R9-P2-COL');
    v_cmp    bigint := (select id from maquinas where codigo = 'PER-CMP');
    v_red    bigint;
    v_motor  bigint;
    v_modo   bigint := (select id from modos_falla where nombre = 'Fuga');
    v_ot     bigint;
    v_ot2    bigint;
    v_ot3    bigint;
    v_falla  boolean;
    r        record;
    n        integer;
begin
    -- normalización: minúsculas, sin tildes ni palabras vacías
    if f_normalizar('Pérdida de ACEITE en el Reductor!!') <> 'perdida aceite reductor' then
        raise exception 'f_normalizar devolvió «%»', f_normalizar('Pérdida de ACEITE en el Reductor!!');
    end if;
    if (select count(*) from modos_falla) < 10 then raise exception 'falta el catálogo de modos de falla'; end if;

    -- nodos: reductor y motor del tren de arrastre (hermanos)
    v_red   := (rpc_crear_nodo(v_arr, 'Reductor principal') ->> 'id')::bigint;
    v_motor := (rpc_crear_nodo(v_arr, 'Motor de arrastre') ->> 'id')::bigint;

    -- 1) No se puede cerrar una correctiva sin síntoma, causa, solución y modo
    insert into ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado)
    values ('OT-T-1', v_red, 'Correctivo', 'Perdida de aceite en reductor', 'Pendiente') returning id into v_ot;
    v_falla := false;
    begin
        update ots set estado = 'Completada', trabajo_realizado = 'Se cambió el retén' where id = v_ot;
    exception when others then
        v_falla := sqlerrm like '%síntoma%' and sqlerrm like '%causa%' and sqlerrm like '%modo de falla%'
                   and sqlerrm not like '%solución%';
    end;
    if not v_falla then raise exception 'cerró una correctiva sin síntoma/causa/modo'; end if;

    v_falla := false;
    begin
        insert into ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado)
        values ('OT-T-X', v_red, 'Correctivo', 'algo', 'Completada');
    exception when others then v_falla := true;
    end;
    if not v_falla then raise exception 'insertó una correctiva cerrada sin datos'; end if;

    update ots set estado = 'Completada', sintoma = 'Mancha de aceite debajo del reductor',
                   causa = 'Retén del eje de salida gastado', trabajo_realizado = 'Se cambió el retén 45x62x8 y se repuso aceite',
                   modo_falla_id = v_modo, fecha_fin = '2026-05-10'
     where id = v_ot;

    -- un preventivo se cierra sin esos datos
    insert into ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado)
    values ('OT-T-P', v_red, 'Preventivo', 'Cambio de aceite del reductor', 'Completada');

    -- otras correctivas cerradas
    insert into ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado, sintoma, causa, trabajo_realizado, modo_falla_id, fecha_fin)
    values ('OT-T-2', v_motor, 'Correctivo', 'Motor de arrastre recalienta', 'Completada', 'Temperatura alta en carcasa',
            'Ventilador roto', 'Se cambió el ventilador', (select id from modos_falla where nombre = 'Rotura'), '2026-06-01')
    returning id into v_ot2;
    insert into ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado, sintoma, causa, trabajo_realizado, modo_falla_id, fecha_fin)
    values ('OT-T-3', v_cmp, 'Correctivo', 'Compresor pierde aceite por el reductor', 'Completada', 'Pierde aceite el reductor del compresor',
            'Junta vencida', 'Se cambió la junta', v_modo, '2026-07-01')
    returning id into v_ot3;
    insert into ots (codigo, maquina_id, tipo_mantenimiento, descripcion, estado, sintoma, causa, trabajo_realizado, modo_falla_id)
    values ('OT-T-4', v_cmp, 'Correctivo', 'Cambio de aceite del compresor', 'Completada', 'Aceite oscuro', 'Aceite vencido',
            'Se cambió el aceite', (select id from modos_falla where nombre = 'Contaminación / suciedad'));

    -- una falla del módulo RCA (sin OT)
    insert into fallas (maquina_id, descripcion, sintomas, causa_raiz, accion, fecha_deteccion)
    values (v_col, 'Colapsador con pérdida de aceite hidráulico', 'Charco de aceite', 'Manguera fisurada', 'Cambiar manguera', '2026-03-01');

    -- 2) «pierde aceite el reductor» encuentra «Perdida de aceite en reductor» del mismo equipo, con su solución
    select * into r from rpc_buscar_fallas_similares('pierde aceite el reductor', v_red, 5) limit 1;
    if r.ot_id is distinct from v_ot or r.relacion <> 'Mismo equipo' or r.solucion not like 'Se cambió el retén%'
       or r.modo_falla <> 'Fuga' or r.ruta not like '%Tren de arrastre › Reductor principal' then
        raise exception 'primer antecedente inesperado: % % % %', r.codigo, r.relacion, r.solucion, r.ruta;
    end if;
    -- desde el motor (hermano) aparece como «Mismo conjunto»
    select * into r from rpc_buscar_fallas_similares('pierde aceite el reductor', v_motor, 5) where ot_id = v_ot;
    if r.relacion is distinct from 'Mismo conjunto' then raise exception 'relación hermano: %', r.relacion; end if;
    -- desde el colapsador (otra sección de la R9) es «Misma máquina»
    select * into r from rpc_buscar_fallas_similares('pierde aceite el reductor', v_col, 5) where ot_id = v_ot;
    if r.relacion is distinct from 'Misma máquina' then raise exception 'relación raíz: %', r.relacion; end if;
    -- el compresor es otra máquina: solo entra porque la similitud es alta; el cambio de aceite no entra
    if not exists (select 1 from rpc_buscar_fallas_similares('pierde aceite el reductor', v_red, 10)
                   where ot_id = v_ot3 and relacion = 'Otra máquina' and similitud >= 0.5) then
        raise exception 'no apareció la OT muy parecida de otra máquina';
    end if;
    if exists (select 1 from rpc_buscar_fallas_similares('pierde aceite el reductor', v_red, 10) where codigo = 'OT-T-4') then
        raise exception 'apareció una OT poco parecida de otra máquina';
    end if;
    -- el mismo equipo pesa más que otra máquina aunque la similitud sea menor
    select count(*) into n from (select ot_id, row_number() over (order by puntaje desc) rn
                                   from rpc_buscar_fallas_similares('pierde aceite el reductor', v_red, 10)) x
     where (ot_id = v_ot and rn = 1);
    if n <> 1 then raise exception 'el mismo equipo no quedó primero'; end if;
    -- también busca en las fallas del módulo RCA
    if not exists (select 1 from rpc_buscar_fallas_similares('perdida de aceite hidraulico', v_col, 5) where origen = 'falla') then
        raise exception 'no encontró la falla del módulo RCA';
    end if;
    -- los preventivos no son antecedentes; se puede excluir la OT actual; texto corto no busca
    if exists (select 1 from rpc_buscar_fallas_similares('cambio de aceite del reductor', v_red, 10) where codigo = 'OT-T-P') then
        raise exception 'apareció un preventivo';
    end if;
    if exists (select 1 from rpc_buscar_fallas_similares('pierde aceite el reductor', v_red, 10, v_ot) where ot_id = v_ot) then
        raise exception 'no excluyó la OT actual';
    end if;
    if exists (select 1 from rpc_buscar_fallas_similares('ab', v_red, 10)) then raise exception 'buscó con 2 letras'; end if;
    -- umbral configurable: con 0,9 no aparece nada parecido a medias
    update configuracion_empresa set umbral_fallas_similares = 0.9 where id = 1;
    if exists (select 1 from rpc_buscar_fallas_similares('pierde aceite el reductor', v_red, 10)) then
        raise exception 'no respetó el umbral configurado';
    end if;
    update configuracion_empresa set umbral_fallas_similares = 0.25 where id = 1;
    -- sin equipo elegido devuelve igual, sin relación
    if not exists (select 1 from rpc_buscar_fallas_similares('pierde aceite el reductor', null, 5) where relacion = 'Sin equipo elegido') then
        raise exception 'sin equipo no devolvió nada';
    end if;

    raise notice 'PRUEBAS DE FALLAS SIMILARES OK';
end $$;

-- El QR público (anon) no puede ver el historial
do $$
begin
    if has_function_privilege('anon', 'public.rpc_buscar_fallas_similares(text, bigint, integer, bigint, numeric)', 'execute') then
        raise exception 'anon puede buscar fallas';
    end if;
    if has_function_privilege('authenticated', 'public.rpc_buscar_fallas_similares(text, bigint, integer, bigint, numeric)', 'execute') then
        raise exception 'authenticated puede buscar fallas';
    end if;
    if has_table_privilege('anon', 'public.modos_falla', 'select') then raise exception 'anon lee modos de falla'; end if;
    if not (select relrowsecurity from pg_class where oid = 'public.modos_falla'::regclass) then
        raise exception 'modos_falla sin RLS';
    end if;
    raise notice 'PERMISOS DE FALLAS SIMILARES OK';
end $$;
-- Idempotencia: se puede volver a correr
\i sql/12_fallas_similares.sql
