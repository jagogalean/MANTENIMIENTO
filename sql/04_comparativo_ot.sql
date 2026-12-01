-- ============================================================
-- Conecta el Comparativo de cotizaciones (informe PDF + correo a Compras)
-- con la OT, para no cargar las cotizaciones dos veces.
-- Solo agrega columnas.
-- ============================================================
alter table public.comparativos_cotizacion
    add column if not exists ot_id bigint references public.ots(id) on delete set null;

alter table public.ot_cotizaciones
    add column if not exists comparativo_id bigint references public.comparativos_cotizacion(id) on delete set null,
    add column if not exists recomendada boolean not null default false;

create index if not exists comparativos_ot_idx on public.comparativos_cotizacion (ot_id);
