-- ============================================================
-- Etapa 2: la OT como expediente único de cada reparación.
-- Solo AGREGA cosas: no borra ni cambia columnas o datos existentes.
-- Se puede correr más de una vez sin problema (if not exists / or replace).
-- ============================================================

-- 1. Columnas nuevas en las OTs ---------------------------------
alter table public.ots
    add column if not exists etapa text,                       -- ver ots_servicio.ETAPAS
    add column if not exists etapa_desde timestamptz,          -- desde cuándo está en la etapa actual
    add column if not exists responsable text not null default 'yo',   -- 'yo' | 'tercero' | 'tecnico'
    add column if not exists esperando_a text,                 -- a quién se espera (proveedor, gerencia, compras...)
    add column if not exists fecha_prometida date,             -- lo que prometió quien tiene la pelota
    add column if not exists maquina_parada boolean not null default false,
    add column if not exists prioridad text,                   -- 'Alta' | 'Media' | 'Baja'
    add column if not exists trabajo_realizado text,           -- qué se hizo (al cerrar)
    add column if not exists causa text,                       -- causa de la falla (al cerrar)
    add column if not exists horas_trabajadas numeric;         -- horas reales de trabajo

-- Las OTs que ya tenían la marca de texto de máquina parada pasan a la columna.
update public.ots
   set maquina_parada = true,
       descripcion = trim(substr(descripcion, length('[MÁQUINA PARADA]') + 1))
 where descripcion like '[MÁQUINA PARADA]%';

-- Etapa inicial de las OTs que ya existían, según su estado.
update public.ots
   set etapa = case estado when 'Completada' then 'cerrada'
                           when 'En Ejecucion' then 'en_reparacion'
                           else 'nueva' end,
       etapa_desde = coalesce(etapa_desde, fecha_inicio, now())
 where etapa is null;

-- 2. Bitácora de la OT (notas, fotos, cambios de etapa) -----------
create table if not exists public.ot_eventos (
    id bigint generated always as identity primary key,
    ot_id bigint not null references public.ots(id) on delete cascade,
    creado_en timestamptz not null default now(),
    usuario text,
    tipo text not null default 'nota',     -- nota | etapa | foto | cotizacion | aprobacion | sistema
    texto text,
    etapa text,
    archivo_path text                      -- ruta en el bucket 'ots'
);
create index if not exists ot_eventos_ot_idx on public.ot_eventos (ot_id, creado_en);

-- 3. Cotizaciones de la OT, con aprobación de gerencia ------------
create table if not exists public.ot_cotizaciones (
    id bigint generated always as identity primary key,
    ot_id bigint not null references public.ots(id) on delete cascade,
    proveedor_id bigint references public.terceros(id) on delete set null,
    proveedor text,                        -- nombre (por si el proveedor no está cargado)
    monto numeric not null default 0,
    moneda text not null default 'PYG',
    detalle text,
    plazo text,
    archivo_path text,                     -- foto o PDF en el bucket 'ots'
    estado text not null default 'Por aprobar',   -- Por aprobar | Aprobada | Rechazada
    creado_en timestamptz not null default now(),
    creado_por text,
    decidido_por text,
    decidido_en timestamptz,
    motivo text
);
create index if not exists ot_cotizaciones_ot_idx on public.ot_cotizaciones (ot_id);
create index if not exists ot_cotizaciones_estado_idx on public.ot_cotizaciones (estado);

-- 4. Código de OT sin duplicados (OT-2026-0001), atómico -----------
create table if not exists public.ot_contadores (
    anio int primary key,
    ultimo int not null
);

create or replace function public.siguiente_codigo_ot()
returns text
language plpgsql
set search_path = public
as $$
declare
    a int := extract(year from (now() at time zone 'America/Asuncion'))::int;
    n int;
begin
    insert into ot_contadores (anio, ultimo)
    values (a, coalesce((select max(substring(codigo from '(\d+)$')::int)
                           from ots where codigo like 'OT-' || a || '-%'), 0) + 1)
    on conflict (anio) do update set ultimo = ot_contadores.ultimo + 1
    returning ultimo into n;
    return 'OT-' || a || '-' || lpad(n::text, 4, '0');
end;
$$;

-- 5. Carpeta privada para fotos y cotizaciones de las OTs ----------
insert into storage.buckets (id, name, public)
values ('ots', 'ots', false)
on conflict (id) do nothing;

-- 6. Seguridad de las tablas nuevas: protegidas desde el inicio ----
-- La app trabaja con la clave de servicio (no la afecta RLS). Los usuarios
-- logueados pueden todo; el público (clave anon) no puede leer ni escribir nada.
alter table public.ot_eventos enable row level security;
alter table public.ot_cotizaciones enable row level security;
alter table public.ot_contadores enable row level security;

drop policy if exists ot_eventos_logueados on public.ot_eventos;
create policy ot_eventos_logueados on public.ot_eventos for all to authenticated using (true) with check (true);
drop policy if exists ot_cotizaciones_logueados on public.ot_cotizaciones;
create policy ot_cotizaciones_logueados on public.ot_cotizaciones for all to authenticated using (true) with check (true);

drop policy if exists ots_bucket_logueados on storage.objects;
create policy ots_bucket_logueados on storage.objects for all to authenticated
    using (bucket_id = 'ots') with check (bucket_id = 'ots');

revoke execute on function public.siguiente_codigo_ot() from public, anon;
grant execute on function public.siguiente_codigo_ot() to authenticated, service_role;
