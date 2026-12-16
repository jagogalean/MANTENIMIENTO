-- ============================================================
-- OPCIONAL · Colgar las 20 partes de la R9 debajo de la máquina R9
--
-- NO CORRER SIN LA CONFIRMACIÓN DE JAVIER.
-- Requiere sql/08_arbol_activos.sql aplicado antes.
--
-- Hoy la R9 está cargada como 21 equipos sueltos: la línea (código R9) y 20 partes
-- (R9-PB-EXT, R9-BOB, R9-P1-TPR, ...). Este script deja las 20 partes como
-- conjuntos de la R9:
--
--   001   COEX Reifenhäuser Evolution 9 capas
--   001A  Extrusoras (cañones) A a I
--   001B  Cabezal 9 capas y anillo de enfriamiento
--   ...
--
-- Las OTs, planes, fallas, rutinas y QR siguen apuntando al mismo equipo (mismo id).
-- El código de siempre (R9-PB-EXT, etc.) no cambia; solo se suma el código del árbol.
-- Los nombres pierden el prefijo «COEX R9 › », porque ahora la ruta ya lo dice.
-- Si algo no coincide con lo esperado, el script se detiene sin cambiar nada.
-- ============================================================

-- 1) Vista previa (correr sola primero): tienen que salir 20 filas.
select id, codigo, nombre, seccion
  from public.maquinas
 where codigo like 'R9-%' and parent_id is null
 order by id;

-- 2) Mover (todo o nada)
do $$
declare
    v_r9     bigint;
    v_cant   integer;
    r        record;
begin
    select id into v_r9 from public.maquinas where codigo = 'R9';
    if v_r9 is null then
        raise exception 'No encuentro la máquina con código R9.';
    end if;
    select count(*) into v_cant from public.maquinas where codigo like 'R9-%' and parent_id is null;
    if v_cant <> 20 then
        raise exception 'Esperaba 20 partes de la R9 sueltas y encontré %. Revisá la vista previa.', v_cant;
    end if;
    for r in select id from public.maquinas where codigo like 'R9-%' and parent_id is null order by id loop
        perform public.rpc_mover_nodo(r.id, v_r9);
    end loop;
    update public.maquinas
       set nombre = regexp_replace(nombre, '^COEX R9 › ', '')
     where parent_id = v_r9 and nombre like 'COEX R9 › %';
end $$;

-- 3) Resultado
select codigo_jerarquico, codigo, nombre, tipo_nodo
  from public.maquinas
 where id in (select public.fn_descendientes((select id from public.maquinas where codigo = 'R9')))
 order by codigo_jerarquico;
