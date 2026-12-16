-- ============================================================
-- Fase 1 · Árbol de activos
--
-- El árbol se arma con columnas nuevas en la tabla de equipos que ya existe
-- (public.maquinas): las OTs, planes, QR, presupuesto y las vistas
-- equipos_publico / planes_publico siguen funcionando igual.
--
--   001        COEX R9                      (Maquina)
--   001A       Extrusoras                   (Conjunto)
--   001A01     Reductor                     (Subconjunto)
--   001A01a    Rodamiento lado motor        (Componente)
--   001A01a01  ...                          (Componente, se alterna número / letra)
--
-- El código jerárquico lo genera la base (trigger + RPC), nunca el usuario.
-- Se puede correr más de una vez (idempotente).
-- Las funciones solo las llama la app (clave secreta); el público (QR) no ve nada nuevo.
-- ============================================================

-- ------------------------------------------------------------
-- 1. Columnas del árbol en maquinas
-- ------------------------------------------------------------
alter table public.maquinas
    add column if not exists parent_id          bigint references public.maquinas(id) on delete restrict,
    add column if not exists codigo_jerarquico  text,
    add column if not exists nivel              integer not null default 1,
    add column if not exists tipo_nodo          text not null default 'Maquina',
    add column if not exists orden              integer not null default 0,
    add column if not exists activo             boolean not null default true;

do $$ begin
    if not exists (select 1 from pg_constraint where conname = 'maquinas_tipo_nodo_check') then
        alter table public.maquinas add constraint maquinas_tipo_nodo_check
            check (tipo_nodo in ('Maquina', 'Conjunto', 'Subconjunto', 'Componente'));
    end if;
    if not exists (select 1 from pg_constraint where conname = 'maquinas_nivel_check') then
        alter table public.maquinas add constraint maquinas_nivel_check check (nivel between 1 and 10);
    end if;
end $$;

create unique index if not exists maquinas_codigo_jerarquico_key on public.maquinas (codigo_jerarquico);
create index if not exists maquinas_parent_id_idx on public.maquinas (parent_id);

-- Profundidad máxima del árbol (configurable, por defecto 6 niveles)
create table if not exists public.arbol_config (
    id                  integer primary key default 1 check (id = 1),
    profundidad_maxima  integer not null default 6 check (profundidad_maxima between 2 and 10)
);
insert into public.arbol_config (id) values (1) on conflict (id) do nothing;

-- Códigos anteriores (cuando un nodo se mueve, su código cambia)
create table if not exists public.historial_codigos_activos (
    id               bigint generated always as identity primary key,
    activo_id        bigint not null references public.maquinas(id) on delete cascade,
    codigo_anterior  text,
    codigo_nuevo     text,
    motivo           text,
    cambiado_en      timestamptz not null default now()
);
create index if not exists historial_codigos_activo_idx on public.historial_codigos_activos (activo_id);

-- ------------------------------------------------------------
-- 2. Regla de codificación
-- ------------------------------------------------------------
-- Segmento n (1, 2, 3...) de un nodo del nivel dado:
--   nivel 1 → 3 dígitos (001) · nivel 2 → letra mayúscula (A) · niveles impares → 2 dígitos (01)
--   niveles pares desde el 4 → letra minúscula (a)
create or replace function public.arbol_segmento(p_nivel integer, p_n integer)
returns text language sql immutable as $$
    select case
        when p_nivel = 1      then lpad(p_n::text, 3, '0')
        when p_nivel % 2 = 1  then lpad(p_n::text, 2, '0')
        when p_nivel = 2      then chr(64 + p_n)
        else                       chr(96 + p_n)
    end
$$;

-- Cuántos hijos admite un nivel (999 máquinas, 99 por número, 26 por letra)
create or replace function public.arbol_max_hijos(p_nivel integer)
returns integer language sql immutable as $$
    select case when p_nivel = 1 then 999 when p_nivel % 2 = 1 then 99 else 26 end
$$;

create or replace function public.arbol_tipo_por_nivel(p_nivel integer)
returns text language sql immutable as $$
    select case p_nivel when 1 then 'Maquina' when 2 then 'Conjunto' when 3 then 'Subconjunto' else 'Componente' end
$$;

-- Asigna el código al insertar (cualquier alta: pantalla, carga masiva o RPC).
-- Si viene un código (carga masiva de un árbol completo), lo valida contra la regla.
create or replace function public.arbol_antes_de_insertar()
returns trigger language plpgsql as $$
declare
    v_padre    public.maquinas;
    v_prefijo  text := '';
    v_prof     integer;
    v_n        integer;
    v_seg      text;
begin
    perform pg_advisory_xact_lock(hashtext('arbol_activos'));
    select profundidad_maxima into v_prof from public.arbol_config where id = 1;
    v_prof := coalesce(v_prof, 6);

    if new.parent_id is null then
        new.nivel := 1;
    else
        select * into v_padre from public.maquinas where id = new.parent_id;
        if not found then
            raise exception 'No existe el nodo padre %', new.parent_id;
        end if;
        if not v_padre.activo then
            raise exception 'El nodo «%» está dado de baja: no se le pueden agregar hijos.', v_padre.nombre;
        end if;
        if v_padre.codigo_jerarquico is null then
            raise exception 'El nodo «%» todavía no tiene código jerárquico.', v_padre.nombre;
        end if;
        new.nivel := v_padre.nivel + 1;
        v_prefijo := v_padre.codigo_jerarquico;
        -- los hijos heredan la ubicación de la máquina si no se indica otra
        new.seccion := coalesce(new.seccion, v_padre.seccion);
        new.linea := coalesce(new.linea, v_padre.linea);
    end if;

    if new.nivel > v_prof then
        raise exception 'Se alcanzó la profundidad máxima del árbol (% niveles).', v_prof;
    end if;

    if new.codigo_jerarquico is not null then
        v_seg := substr(new.codigo_jerarquico, length(v_prefijo) + 1);
        if left(new.codigo_jerarquico, length(v_prefijo)) <> v_prefijo
           or not exists (select 1 from generate_series(1, public.arbol_max_hijos(new.nivel)) n
                          where public.arbol_segmento(new.nivel, n) = v_seg) then
            raise exception 'El código % no corresponde a un hijo de nivel % de «%».',
                new.codigo_jerarquico, new.nivel, coalesce(v_padre.codigo_jerarquico, '(raíz)');
        end if;
    else
        select n into v_n
        from generate_series(1, public.arbol_max_hijos(new.nivel)) n
        where not exists (select 1 from public.maquinas
                          where codigo_jerarquico = v_prefijo || public.arbol_segmento(new.nivel, n))
        order by n
        limit 1;
        if v_n is null then
            raise exception 'No hay más códigos libres debajo de «%».', coalesce(v_padre.nombre, 'la raíz');
        end if;
        new.codigo_jerarquico := v_prefijo || public.arbol_segmento(new.nivel, v_n);
    end if;

    if new.tipo_nodo is null or (new.nivel > 1 and new.tipo_nodo = 'Maquina') then
        new.tipo_nodo := public.arbol_tipo_por_nivel(new.nivel);
    end if;
    if coalesce(new.orden, 0) = 0 then
        select coalesce(max(orden), 0) + 1 into new.orden
        from public.maquinas where parent_id is not distinct from new.parent_id;
    end if;
    -- el código «de siempre» (único y obligatorio): para los nodos nuevos, el jerárquico
    new.codigo := coalesce(nullif(trim(new.codigo), ''), new.codigo_jerarquico);
    return new;
end $$;

drop trigger if exists arbol_antes_de_insertar on public.maquinas;
create trigger arbol_antes_de_insertar before insert on public.maquinas
    for each row execute function public.arbol_antes_de_insertar();

-- ------------------------------------------------------------
-- 3. Códigos para las máquinas que ya existen (001, 002, ... en orden de alta)
-- ------------------------------------------------------------
do $$
declare r record; i integer := 0;
begin
    for r in select id from public.maquinas where parent_id is null and codigo_jerarquico is null order by id loop
        loop
            i := i + 1;
            exit when not exists (select 1 from public.maquinas where codigo_jerarquico = public.arbol_segmento(1, i));
        end loop;
        update public.maquinas
           set codigo_jerarquico = public.arbol_segmento(1, i), nivel = 1, tipo_nodo = 'Maquina',
               orden = case when orden = 0 then i else orden end
         where id = r.id;
    end loop;
end $$;

-- ------------------------------------------------------------
-- 4. Consultas del árbol
-- ------------------------------------------------------------
-- Todos los ids del subárbol (incluye el nodo)
create or replace function public.fn_descendientes(p_id bigint)
returns setof bigint language sql stable as $$
    with recursive d as (
        select id from public.maquinas where id = p_id
        union all
        select m.id from public.maquinas m join d on m.parent_id = d.id
    )
    select id from d
$$;

-- Árbol completo con la ruta legible y la máquina raíz de cada nodo
create or replace view public.v_arbol_activos with (security_invoker = true) as
with recursive t as (
    select id, parent_id, codigo_jerarquico, nombre, nivel, tipo_nodo, orden, activo,
           id as raiz_id, nombre::text as ruta
      from public.maquinas where parent_id is null
    union all
    select m.id, m.parent_id, m.codigo_jerarquico, m.nombre, m.nivel, m.tipo_nodo, m.orden, m.activo,
           t.raiz_id, t.ruta || ' › ' || m.nombre
      from public.maquinas m join t on m.parent_id = t.id
)
select * from t;

-- ------------------------------------------------------------
-- 5. Operaciones (RPC atómicas)
-- ------------------------------------------------------------
-- Crear un nodo. p_codigo es opcional (solo para importar árboles completos).
create or replace function public.rpc_crear_nodo(
    p_parent_id bigint, p_nombre text, p_tipo_nodo text default null,
    p_descripcion text default null, p_codigo text default null
) returns jsonb language plpgsql as $$
declare v public.maquinas;
begin
    if coalesce(trim(p_nombre), '') = '' then
        raise exception 'El nombre es obligatorio.';
    end if;
    insert into public.maquinas (parent_id, nombre, tipo_nodo, descripcion, codigo_jerarquico, criticidad)
    values (p_parent_id, trim(p_nombre), nullif(p_tipo_nodo, ''), nullif(trim(coalesce(p_descripcion, '')), ''),
            nullif(trim(coalesce(p_codigo, '')), ''),
            coalesce((select criticidad from public.maquinas where id = p_parent_id), 'C'))
    returning * into v;
    return jsonb_build_object('id', v.id, 'codigo_jerarquico', v.codigo_jerarquico, 'nivel', v.nivel, 'tipo_nodo', v.tipo_nodo);
end $$;

-- Vuelve a numerar los hijos de un nodo (y todo su subárbol) según su orden.
create or replace function public._arbol_recodificar(p_id bigint, p_motivo text)
returns integer language plpgsql as $$
declare
    v_padre    public.maquinas;
    r          record;
    i          integer := 0;
    v_nuevo    text;
    v_cambios  integer := 0;
begin
    select * into v_padre from public.maquinas where id = p_id;
    for r in select id, codigo, codigo_jerarquico from public.maquinas
              where parent_id = p_id order by orden, codigo_jerarquico, id loop
        i := i + 1;
        if i > public.arbol_max_hijos(v_padre.nivel + 1) then
            raise exception '«%» tendría más de % hijos.', v_padre.nombre, public.arbol_max_hijos(v_padre.nivel + 1);
        end if;
        v_nuevo := v_padre.codigo_jerarquico || public.arbol_segmento(v_padre.nivel + 1, i);
        if v_nuevo is distinct from r.codigo_jerarquico then
            insert into public.historial_codigos_activos (activo_id, codigo_anterior, codigo_nuevo, motivo)
            values (r.id, r.codigo_jerarquico, v_nuevo, p_motivo);
            v_cambios := v_cambios + 1;
        end if;
        update public.maquinas
           set nivel = v_padre.nivel + 1, codigo_jerarquico = v_nuevo,
               codigo = case when codigo = r.codigo_jerarquico then v_nuevo else codigo end
         where id = r.id;
        v_cambios := v_cambios + public._arbol_recodificar(r.id, p_motivo);
    end loop;
    return v_cambios;
end $$;

-- Mover un nodo (con todo lo que cuelga) debajo de otro, o a la raíz (p_nuevo_parent_id = null).
-- Las OTs, planes y fallas siguen apuntando al mismo id: no se rompe nada.
create or replace function public.rpc_mover_nodo(p_nodo_id bigint, p_nuevo_parent_id bigint)
returns jsonb language plpgsql as $$
declare
    v_nodo     public.maquinas;
    v_padre    public.maquinas;
    v_prof     integer;
    v_alto     integer;
    v_nivel    integer;
    v_prefijo  text := '';
    v_n        integer;
    v_nuevo    text;
    v_cambios  integer;
begin
    perform pg_advisory_xact_lock(hashtext('arbol_activos'));
    select * into v_nodo from public.maquinas where id = p_nodo_id for update;
    if not found then
        raise exception 'No existe el nodo %', p_nodo_id;
    end if;
    if p_nuevo_parent_id is not distinct from v_nodo.parent_id then
        return jsonb_build_object('id', v_nodo.id, 'codigo_jerarquico', v_nodo.codigo_jerarquico, 'cambios', 0);
    end if;
    if p_nuevo_parent_id is not null then
        if p_nuevo_parent_id in (select public.fn_descendientes(p_nodo_id)) then
            raise exception 'No se puede mover «%» adentro de sí mismo o de uno de sus componentes.', v_nodo.nombre;
        end if;
        select * into v_padre from public.maquinas where id = p_nuevo_parent_id;
        if not found then
            raise exception 'No existe el nodo destino %', p_nuevo_parent_id;
        end if;
        if not v_padre.activo then
            raise exception 'El destino «%» está dado de baja.', v_padre.nombre;
        end if;
        v_nivel := v_padre.nivel + 1;
        v_prefijo := v_padre.codigo_jerarquico;
    else
        v_nivel := 1;
    end if;

    -- que el subárbol entero entre en la profundidad máxima
    select profundidad_maxima into v_prof from public.arbol_config where id = 1;
    select max(nivel) - v_nodo.nivel into v_alto from public.maquinas where id in (select public.fn_descendientes(p_nodo_id));
    if v_nivel + coalesce(v_alto, 0) > coalesce(v_prof, 6) then
        raise exception 'Moviéndolo ahí el árbol pasaría la profundidad máxima (% niveles).', coalesce(v_prof, 6);
    end if;

    select n into v_n
    from generate_series(1, public.arbol_max_hijos(v_nivel)) n
    where not exists (select 1 from public.maquinas where codigo_jerarquico = v_prefijo || public.arbol_segmento(v_nivel, n))
    order by n limit 1;
    if v_n is null then
        raise exception 'No hay más códigos libres en el destino.';
    end if;
    v_nuevo := v_prefijo || public.arbol_segmento(v_nivel, v_n);

    insert into public.historial_codigos_activos (activo_id, codigo_anterior, codigo_nuevo, motivo)
    values (v_nodo.id, v_nodo.codigo_jerarquico, v_nuevo, 'Movido');
    update public.maquinas
       set parent_id = p_nuevo_parent_id, nivel = v_nivel, codigo_jerarquico = v_nuevo,
           tipo_nodo = case when v_nivel = 1 then 'Maquina'
                            when tipo_nodo = 'Maquina' then public.arbol_tipo_por_nivel(v_nivel) else tipo_nodo end,
           codigo = case when codigo = v_nodo.codigo_jerarquico then v_nuevo else codigo end,
           orden = (select coalesce(max(orden), 0) + 1 from public.maquinas where parent_id is not distinct from p_nuevo_parent_id)
     where id = v_nodo.id;
    v_cambios := 1 + public._arbol_recodificar(v_nodo.id, 'Movido con «' || v_nodo.nombre || '»');
    return jsonb_build_object('id', v_nodo.id, 'codigo_jerarquico', v_nuevo, 'cambios', v_cambios);
end $$;

-- Dar de baja (con todo lo que cuelga) o reactivar un nodo. Nunca se borra el historial.
create or replace function public.rpc_baja_nodo(p_nodo_id bigint, p_activo boolean default false)
returns integer language plpgsql as $$
declare v_padre_activo boolean; v_n integer;
begin
    if p_activo then
        select p.activo into v_padre_activo from public.maquinas n join public.maquinas p on p.id = n.parent_id where n.id = p_nodo_id;
        if v_padre_activo is false then
            raise exception 'Primero reactivá el nodo padre.';
        end if;
        update public.maquinas set activo = true where id = p_nodo_id;
        return 1;
    end if;
    update public.maquinas set activo = false where id in (select public.fn_descendientes(p_nodo_id));
    get diagnostics v_n = row_count;
    return v_n;
end $$;

-- No se borra un nodo con componentes o con historial (las OTs y planes se borrarían en cascada):
-- se da de baja.
create or replace function public.arbol_antes_de_borrar()
returns trigger language plpgsql as $$
begin
    if exists (select 1 from public.maquinas where parent_id = old.id) then
        raise exception '«%» tiene componentes: dalo de baja en vez de borrarlo.', old.nombre;
    end if;
    if exists (select 1 from public.ots where maquina_id = old.id)
       or exists (select 1 from public.fallas where maquina_id = old.id)
       or exists (select 1 from public.planes_preventivos where maquina_id = old.id) then
        raise exception '«%» tiene OTs, fallas o planes: dalo de baja en vez de borrarlo.', old.nombre;
    end if;
    return old;
end $$;

drop trigger if exists arbol_antes_de_borrar on public.maquinas;
create trigger arbol_antes_de_borrar before delete on public.maquinas
    for each row execute function public.arbol_antes_de_borrar();

-- ------------------------------------------------------------
-- 6. Tareas del preventivo por nodo
-- ------------------------------------------------------------
alter table public.plan_actividades
    add column if not exists activo_id           bigint references public.maquinas(id) on delete set null,
    add column if not exists tipo_tarea          text,
    add column if not exists frecuencia_dias     integer,
    add column if not exists duracion_min        integer,
    add column if not exists especialidad        text,
    add column if not exists requiere_parada     boolean not null default false,
    add column if not exists punto_lubricacion   text,
    add column if not exists lubricante          text,
    add column if not exists cantidad_lubricante text;

do $$ begin
    if not exists (select 1 from pg_constraint where conname = 'plan_actividades_tipo_tarea_check') then
        alter table public.plan_actividades add constraint plan_actividades_tipo_tarea_check
            check (tipo_tarea is null or tipo_tarea in ('Inspección/Verificación', 'Lubricación', 'Limpieza', 'Ajuste', 'Cambio', 'Medición'));
    end if;
    if not exists (select 1 from pg_constraint where conname = 'plan_actividades_especialidad_check') then
        alter table public.plan_actividades add constraint plan_actividades_especialidad_check
            check (especialidad is null or especialidad in ('Mecánica', 'Eléctrica', 'Instrumentación'));
    end if;
end $$;
create index if not exists plan_actividades_activo_idx on public.plan_actividades (activo_id);

-- Repuestos y consumibles de cada tarea
create table if not exists public.plan_actividad_repuestos (
    id            bigint generated always as identity primary key,
    actividad_id  bigint not null references public.plan_actividades(id) on delete cascade,
    repuesto_id   bigint not null references public.repuestos(id) on delete restrict,
    cantidad      numeric not null default 1 check (cantidad > 0),
    unique (actividad_id, repuesto_id)
);

-- ------------------------------------------------------------
-- 7. Códigos de respuesta y resultado de cada paso de la OT preventiva
-- ------------------------------------------------------------
create table if not exists public.codigos_respuesta (
    codigo       integer primary key check (codigo <> 0),
    signo        text generated always as (case when codigo > 0 then '+' else '-' end) stored,
    descripcion  text not null,
    activo       boolean not null default true
);
insert into public.codigos_respuesta (codigo, descripcion) values
    (2, 'Se cambió'), (9, 'Se rebobinó'), (10, 'Se rectificó'), (-12, 'Fuera de servicio'),
    (-14, 'Temperatura alta'), (23, 'Funciona OK'), (-26, 'Rayado'), (45, 'Se realizó'),
    (-48, 'Descalibrado'), (-55, 'Sucio'), (-61, 'No funciona'), (-64, 'No realizado')
on conflict (codigo) do nothing;

create table if not exists public.ot_pasos (
    id                 bigint generated always as identity primary key,
    ot_id              bigint not null references public.ots(id) on delete cascade,
    actividad_id       bigint references public.plan_actividades(id) on delete set null,
    activo_id          bigint references public.maquinas(id) on delete set null,
    descripcion        text not null,
    codigo_respuesta   integer references public.codigos_respuesta(codigo),
    observacion        text,
    usuario            text,
    ot_correctiva_id   bigint references public.ots(id) on delete set null,
    actualizado_en     timestamptz not null default now(),
    unique (ot_id, actividad_id)
);
create index if not exists ot_pasos_activo_idx on public.ot_pasos (activo_id);

-- ------------------------------------------------------------
-- 8. Seguridad: tablas nuevas cerradas al público (la app usa la clave secreta)
-- ------------------------------------------------------------
alter table public.arbol_config               enable row level security;
alter table public.historial_codigos_activos  enable row level security;
alter table public.plan_actividad_repuestos   enable row level security;
alter table public.codigos_respuesta          enable row level security;
alter table public.ot_pasos                   enable row level security;

revoke all on public.v_arbol_activos from anon, authenticated;

do $$
declare f text;
begin
    foreach f in array array[
        'public.rpc_crear_nodo(bigint, text, text, text, text)',
        'public.rpc_mover_nodo(bigint, bigint)',
        'public.rpc_baja_nodo(bigint, boolean)',
        'public._arbol_recodificar(bigint, text)',
        'public.fn_descendientes(bigint)'
    ] loop
        execute format('revoke execute on function %s from public, anon, authenticated', f);
        execute format('grant execute on function %s to service_role', f);
        execute format('alter function %s set search_path = public', f);
    end loop;
end $$;
alter function public.arbol_antes_de_insertar() set search_path = public;
alter function public.arbol_antes_de_borrar() set search_path = public;
alter function public.arbol_segmento(integer, integer) set search_path = public;
alter function public.arbol_max_hijos(integer) set search_path = public;
alter function public.arbol_tipo_por_nivel(integer) set search_path = public;
