-- ============================================================
-- Fase 1B · Stock vinculado al árbol de activos
-- Requiere sql/08_arbol_activos.sql.
--
-- - Cada cambio de stock es un movimiento (Entrada, Salida, Devolución, Ajuste, Reserva,
--   Liberación de reserva) que pasa por una función atómica. El stock ya no se edita a mano:
--   la base lo rechaza.
-- - Físico (stock_actual) · Reservado (stock_reservado) · Disponible = físico − reservado.
-- - Una salida va siempre a una OT (y por lo tanto a un equipo del árbol) o a un destino justificado.
-- - Repuestos instalados en cada nodo del árbol (activo_repuestos).
-- - Búsqueda de repuestos parecidos (pg_trgm) para no cargar duplicados.
-- - El stock que hay hoy entra como «Inventario físico inicial».
-- Se puede correr más de una vez.
-- ============================================================

create extension if not exists pg_trgm with schema extensions;

-- ------------------------------------------------------------
-- 1. Repuestos: datos nuevos
-- ------------------------------------------------------------
alter table public.repuestos
    add column if not exists stock_reservado  integer not null default 0,
    add column if not exists lead_time_dias   integer,
    add column if not exists critico          boolean not null default false,
    add column if not exists deposito         text;

do $$ begin
    if not exists (select 1 from pg_constraint where conname = 'repuestos_stock_no_negativo') then
        alter table public.repuestos add constraint repuestos_stock_no_negativo
            check (stock_actual >= 0 and stock_reservado >= 0) not valid;
    end if;
end $$;

create index if not exists repuestos_nombre_trgm on public.repuestos using gin (lower(nombre) extensions.gin_trgm_ops);

-- Consumos de OT: costo del momento y equipo exacto (para sumar al componente y a la máquina)
alter table public.ot_repuestos
    add column if not exists costo_unitario  numeric,
    add column if not exists activo_id       bigint references public.maquinas(id) on delete set null,
    add column if not exists creado_en       timestamptz default now();

-- ------------------------------------------------------------
-- 2. Movimientos de stock
-- ------------------------------------------------------------
create table if not exists public.movimientos_stock (
    id                   bigint generated always as identity primary key,
    fecha                timestamptz not null default now(),
    repuesto_id          bigint not null references public.repuestos(id) on delete cascade,
    tipo                 text not null check (tipo in ('Entrada', 'Salida', 'Devolución', 'Ajuste', 'Reserva', 'Liberación de reserva')),
    cantidad             integer not null check (cantidad <> 0),
    stock_resultante     integer,
    reservado_resultante integer,
    usuario              text,
    ot_id                bigint references public.ots(id) on delete set null,
    activo_id            bigint references public.maquinas(id) on delete set null,
    parada_id            bigint,
    solicitud_compra_id  bigint references public.solicitudes_compra(id) on delete set null,
    destino              text,
    costo_unitario       numeric,
    moneda               text not null default 'PYG',
    ubicacion            text,
    observacion          text
);
create index if not exists movimientos_stock_repuesto_idx on public.movimientos_stock (repuesto_id, fecha desc);
create index if not exists movimientos_stock_ot_idx on public.movimientos_stock (ot_id);
create index if not exists movimientos_stock_activo_idx on public.movimientos_stock (activo_id);

-- ------------------------------------------------------------
-- 3. Repuestos instalados en cada nodo del árbol
-- ------------------------------------------------------------
create table if not exists public.activo_repuestos (
    id                  bigint generated always as identity primary key,
    activo_id           bigint not null references public.maquinas(id) on delete cascade,
    repuesto_id         bigint not null references public.repuestos(id) on delete cascade,
    cantidad_instalada  numeric not null default 1 check (cantidad_instalada > 0),
    notas               text,
    unique (activo_id, repuesto_id)
);
create index if not exists activo_repuestos_repuesto_idx on public.activo_repuestos (repuesto_id);

-- ------------------------------------------------------------
-- 4. El stock solo cambia por un movimiento
-- ------------------------------------------------------------
create or replace function public.stock_proteger()
returns trigger language plpgsql as $$
begin
    if (new.stock_actual is distinct from old.stock_actual or new.stock_reservado is distinct from old.stock_reservado)
       and coalesce(current_setting('app.movimiento_stock', true), '') <> '1' then
        raise exception 'El stock no se edita a mano: registrá una entrada, salida, devolución o ajuste de inventario.';
    end if;
    return new;
end $$;

drop trigger if exists stock_proteger on public.repuestos;
create trigger stock_proteger before update on public.repuestos
    for each row execute function public.stock_proteger();

-- Un repuesto nuevo con stock deja registrado de dónde salió ese stock
create or replace function public.stock_alta_inicial()
returns trigger language plpgsql as $$
begin
    if coalesce(new.stock_actual, 0) > 0 then
        insert into public.movimientos_stock (repuesto_id, tipo, cantidad, stock_resultante, reservado_resultante,
                                              costo_unitario, ubicacion, observacion)
        values (new.id, 'Ajuste', new.stock_actual, new.stock_actual, 0, new.costo_unitario, new.ubicacion,
                'Alta del repuesto con stock inicial');
    end if;
    return new;
end $$;

create or replace function public.stock_antes_de_alta()
returns trigger language plpgsql as $$
begin
    new.stock_actual := greatest(coalesce(new.stock_actual, 0), 0);
    new.stock_reservado := 0;
    return new;
end $$;

drop trigger if exists stock_antes_de_alta on public.repuestos;
create trigger stock_antes_de_alta before insert on public.repuestos
    for each row execute function public.stock_antes_de_alta();
drop trigger if exists stock_alta_inicial on public.repuestos;
create trigger stock_alta_inicial after insert on public.repuestos
    for each row execute function public.stock_alta_inicial();

-- ------------------------------------------------------------
-- 5. Funciones atómicas
-- ------------------------------------------------------------
-- Lo que sigue reservado para una OT o una parada
create or replace function public.stock_reservado_para(p_repuesto_id bigint, p_ot_id bigint, p_parada_id bigint)
returns integer language sql stable as $$
    select coalesce(sum(case when tipo = 'Reserva' then cantidad else -cantidad end), 0)::integer
      from public.movimientos_stock
     where repuesto_id = p_repuesto_id and tipo in ('Reserva', 'Liberación de reserva')
       and ((p_ot_id is not null and ot_id = p_ot_id) or (p_parada_id is not null and parada_id = p_parada_id))
$$;

create or replace function public.rpc_movimiento_stock(
    p_repuesto_id          bigint,
    p_tipo                 text,
    p_cantidad             integer,
    p_usuario              text    default null,
    p_ot_id                bigint  default null,
    p_activo_id            bigint  default null,
    p_destino              text    default null,
    p_solicitud_compra_id  bigint  default null,
    p_costo_unitario       numeric default null,
    p_moneda               text    default 'PYG',
    p_observacion          text    default null,
    p_parada_id            bigint  default null
) returns jsonb language plpgsql as $$
declare
    r             public.repuestos;
    v_activo      bigint := p_activo_id;
    v_propio      integer := 0;
    v_libera      integer := 0;
    v_neto        integer;
    v_costo       numeric;
    v_mov         bigint;
begin
    if p_cantidad is null or p_cantidad <= 0 then
        raise exception 'La cantidad tiene que ser mayor que cero.';
    end if;
    select * into r from public.repuestos where id = p_repuesto_id for update;
    if not found then
        raise exception 'No existe el repuesto %.', p_repuesto_id;
    end if;
    if p_ot_id is not null and v_activo is null then
        select maquina_id into v_activo from public.ots where id = p_ot_id;
    end if;
    v_costo := coalesce(nullif(p_costo_unitario, 0), r.costo_unitario);
    perform set_config('app.movimiento_stock', '1', true);

    if p_tipo = 'Entrada' then
        update public.repuestos
           set stock_actual = stock_actual + p_cantidad,
               costo_unitario = case when coalesce(p_costo_unitario, 0) > 0 and coalesce(p_moneda, 'PYG') = 'PYG'
                                     then p_costo_unitario else costo_unitario end
         where id = r.id returning * into r;

    elsif p_tipo = 'Salida' then
        if p_ot_id is null and coalesce(trim(p_destino), '') = '' then
            raise exception 'Una salida tiene que ir a una OT o tener un destino (por ejemplo: uso general de planta).';
        end if;
        if p_ot_id is not null or p_parada_id is not null then
            v_propio := greatest(public.stock_reservado_para(r.id, p_ot_id, p_parada_id), 0);
        end if;
        if p_cantidad > r.stock_actual - (r.stock_reservado - v_propio) then
            raise exception 'STOCK_INSUFICIENTE: disponible %, pedido %.', r.stock_actual - (r.stock_reservado - v_propio), p_cantidad;
        end if;
        v_libera := least(v_propio, p_cantidad);
        update public.repuestos
           set stock_actual = stock_actual - p_cantidad, stock_reservado = stock_reservado - v_libera
         where id = r.id returning * into r;
        if v_libera > 0 then
            insert into public.movimientos_stock (repuesto_id, tipo, cantidad, stock_resultante, reservado_resultante, usuario,
                                                  ot_id, activo_id, parada_id, observacion)
            values (r.id, 'Liberación de reserva', v_libera, r.stock_actual, r.stock_reservado, p_usuario,
                    p_ot_id, v_activo, p_parada_id, 'Se usó lo reservado');
        end if;
        if p_ot_id is not null then
            insert into public.ot_repuestos (ot_id, repuesto_id, cantidad_usada, costo_unitario, activo_id)
            values (p_ot_id, r.id, p_cantidad, v_costo, v_activo);
        end if;

    elsif p_tipo = 'Devolución' then
        if p_ot_id is null then
            raise exception 'La devolución tiene que indicar de qué OT vuelve el material.';
        end if;
        select coalesce(sum(cantidad_usada), 0) into v_neto from public.ot_repuestos
         where ot_id = p_ot_id and repuesto_id = r.id;
        if p_cantidad > v_neto then
            raise exception 'Esa OT usó % de este repuesto: no se pueden devolver %.', v_neto, p_cantidad;
        end if;
        update public.repuestos set stock_actual = stock_actual + p_cantidad where id = r.id returning * into r;
        insert into public.ot_repuestos (ot_id, repuesto_id, cantidad_usada, costo_unitario, activo_id)
        values (p_ot_id, r.id, -p_cantidad, v_costo, v_activo);

    elsif p_tipo = 'Reserva' then
        if p_ot_id is null and p_parada_id is null then
            raise exception 'La reserva tiene que ser para una OT o para una parada.';
        end if;
        if p_cantidad > r.stock_actual - r.stock_reservado then
            raise exception 'STOCK_INSUFICIENTE: disponible %, pedido %.', r.stock_actual - r.stock_reservado, p_cantidad;
        end if;
        update public.repuestos set stock_reservado = stock_reservado + p_cantidad where id = r.id returning * into r;

    elsif p_tipo = 'Liberación de reserva' then
        v_propio := public.stock_reservado_para(r.id, p_ot_id, p_parada_id);
        if p_cantidad > v_propio then
            raise exception 'Solo hay % reservado(s) para eso.', v_propio;
        end if;
        update public.repuestos set stock_reservado = stock_reservado - p_cantidad where id = r.id returning * into r;

    else
        raise exception 'Tipo de movimiento no válido: %. Para corregir el stock contado usá el ajuste de inventario.', p_tipo;
    end if;

    insert into public.movimientos_stock (repuesto_id, tipo, cantidad, stock_resultante, reservado_resultante, usuario, ot_id,
                                          activo_id, parada_id, solicitud_compra_id, destino, costo_unitario, moneda,
                                          ubicacion, observacion)
    values (r.id, p_tipo, p_cantidad, r.stock_actual, r.stock_reservado, p_usuario, p_ot_id, v_activo, p_parada_id,
            p_solicitud_compra_id, nullif(trim(coalesce(p_destino, '')), ''), v_costo, coalesce(p_moneda, 'PYG'),
            r.ubicacion, nullif(trim(coalesce(p_observacion, '')), ''))
    returning id into v_mov;
    perform set_config('app.movimiento_stock', '', true);
    return jsonb_build_object('movimiento_id', v_mov, 'stock_actual', r.stock_actual, 'stock_reservado', r.stock_reservado,
                              'disponible', r.stock_actual - r.stock_reservado);
end $$;

-- Ajuste de inventario: se indica lo que se contó y queda la diferencia como movimiento
create or replace function public.rpc_ajuste_stock(p_repuesto_id bigint, p_stock_contado integer,
                                                   p_usuario text default null, p_observacion text default null)
returns jsonb language plpgsql as $$
declare r public.repuestos; v_dif integer; v_mov bigint;
begin
    if p_stock_contado is null or p_stock_contado < 0 then
        raise exception 'El stock contado no puede ser negativo.';
    end if;
    select * into r from public.repuestos where id = p_repuesto_id for update;
    if not found then
        raise exception 'No existe el repuesto %.', p_repuesto_id;
    end if;
    v_dif := p_stock_contado - r.stock_actual;
    if v_dif = 0 then
        return jsonb_build_object('movimiento_id', null, 'stock_actual', r.stock_actual, 'stock_reservado', r.stock_reservado,
                                  'disponible', r.stock_actual - r.stock_reservado);
    end if;
    perform set_config('app.movimiento_stock', '1', true);
    update public.repuestos set stock_actual = p_stock_contado where id = r.id returning * into r;
    insert into public.movimientos_stock (repuesto_id, tipo, cantidad, stock_resultante, reservado_resultante, usuario,
                                          costo_unitario, ubicacion, observacion)
    values (r.id, 'Ajuste', v_dif, r.stock_actual, r.stock_reservado, p_usuario, r.costo_unitario, r.ubicacion,
            coalesce(nullif(trim(coalesce(p_observacion, '')), ''), 'Ajuste por conteo físico'))
    returning id into v_mov;
    perform set_config('app.movimiento_stock', '', true);
    return jsonb_build_object('movimiento_id', v_mov,
                              'stock_actual', r.stock_actual, 'stock_reservado', r.stock_reservado,
                              'disponible', r.stock_actual - r.stock_reservado);
end $$;

-- La función que ya usaba la app para descontar en una OT ahora registra el movimiento
create or replace function public.consumir_repuesto(p_ot_id bigint, p_repuesto_id bigint, p_cantidad integer)
returns table(repuesto_id bigint, stock_restante integer)
language plpgsql security definer set search_path = public as $$
declare v jsonb;
begin
    if p_cantidad <= 0 then
        raise exception 'CANTIDAD_INVALIDA';
    end if;
    v := public.rpc_movimiento_stock(p_repuesto_id, 'Salida', p_cantidad, null, p_ot_id);
    return query select p_repuesto_id, (v ->> 'stock_actual')::integer;
end $$;

-- Repuestos con nombre parecido (para avisar antes de crear un duplicado)
create or replace function public.rpc_repuestos_parecidos(p_texto text, p_limite integer default 5)
returns table(id bigint, codigo_interno text, nombre text, similitud real)
language sql stable set search_path = public, extensions as $$
    select r.id, r.codigo_interno, r.nombre,
           greatest(similarity(lower(r.nombre), lower(p_texto)), word_similarity(lower(p_texto), lower(r.nombre)))::real
      from public.repuestos r
     where length(trim(coalesce(p_texto, ''))) >= 3
       and (lower(r.nombre) % lower(p_texto) or lower(p_texto) <% lower(r.nombre))
     order by 4 desc
     limit greatest(p_limite, 1)
$$;

-- ------------------------------------------------------------
-- 6. Inventario físico inicial (una sola vez por repuesto)
-- ------------------------------------------------------------
insert into public.movimientos_stock (repuesto_id, tipo, cantidad, stock_resultante, reservado_resultante,
                                      costo_unitario, ubicacion, observacion)
select r.id, 'Ajuste', r.stock_actual, r.stock_actual, 0, r.costo_unitario, r.ubicacion, 'Inventario físico inicial'
  from public.repuestos r
 where coalesce(r.stock_actual, 0) > 0
   and not exists (select 1 from public.movimientos_stock m where m.repuesto_id = r.id);

-- ------------------------------------------------------------
-- 7. Seguridad: solo la app (clave secreta)
-- ------------------------------------------------------------
alter table public.movimientos_stock  enable row level security;
alter table public.activo_repuestos   enable row level security;

do $$
declare f text;
begin
    foreach f in array array[
        'public.rpc_movimiento_stock(bigint, text, integer, text, bigint, bigint, text, bigint, numeric, text, text, bigint)',
        'public.rpc_ajuste_stock(bigint, integer, text, text)',
        'public.rpc_repuestos_parecidos(text, integer)',
        'public.stock_reservado_para(bigint, bigint, bigint)',
        'public.consumir_repuesto(bigint, bigint, integer)'
    ] loop
        execute format('revoke execute on function %s from public, anon, authenticated', f);
        execute format('grant execute on function %s to service_role', f);
    end loop;
end $$;
alter function public.rpc_movimiento_stock(bigint, text, integer, text, bigint, bigint, text, bigint, numeric, text, text, bigint)
    set search_path = public;
alter function public.rpc_ajuste_stock(bigint, integer, text, text) set search_path = public;
alter function public.stock_reservado_para(bigint, bigint, bigint) set search_path = public;
alter function public.stock_proteger() set search_path = public;
alter function public.stock_alta_inicial() set search_path = public;
alter function public.stock_antes_de_alta() set search_path = public;
