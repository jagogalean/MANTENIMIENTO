-- ============================================================
-- Seguridad: activar RLS (Row Level Security) en las tablas que estaban abiertas.
--
-- La app trabaja con la clave secreta (sb_secret_...), que no está afectada por RLS:
-- sigue leyendo y escribiendo todo igual. Lo que se cierra es el acceso con la
-- clave pública (anon), que solo deben usar las páginas QR, y esas leen a través
-- de las vistas equipos_publico / planes_publico / rut_operadores_publico y de
-- funciones SECURITY DEFINER, que siguen funcionando.
--
-- solicitudes_falla se protege aparte (03_seguridad_avisos_qr.sql), porque el
-- formulario QR necesita primero el ajuste de código que no pide leer de vuelta.
-- ============================================================

alter table public.configuracion_empresa  enable row level security;
alter table public.terceros               enable row level security;
alter table public.maquinas               enable row level security;
alter table public.tecnicos               enable row level security;
alter table public.fallas                 enable row level security;
alter table public.checklists             enable row level security;
alter table public.ots                    enable row level security;
alter table public.repuestos              enable row level security;
alter table public.ot_repuestos           enable row level security;
alter table public.documentos_maquina     enable row level security;
alter table public.usuarios               enable row level security;
alter table public.planes_preventivos     enable row level security;
alter table public.plan_actividades       enable row level security;
alter table public.plan_ejecuciones       enable row level security;
alter table public.solicitudes_compra     enable row level security;
alter table public.comparativos_cotizacion enable row level security;
alter table public.cotizaciones_proveedor enable row level security;
alter table public.trabajos_terceros      enable row level security;
alter table public.facturas_terceros      enable row level security;
alter table public.pagos_terceros         enable row level security;
alter table public.documentos_terceros    enable row level security;
alter table public.empleados_planta       enable row level security;
alter table public.modalidades_turno      enable row level security;
alter table public.feriados_planta        enable row level security;
alter table public.parametros_asistencia  enable row level security;
alter table public.registros_asistencia   enable row level security;

-- Las máquinas no se leen directo desde afuera: la ficha pública usa la vista
-- equipos_publico (que no muestra costos ni criticidad).
drop policy if exists "Permitir lectura publica de maquinas" on public.maquinas;

-- Cada usuario logueado puede leer solo su propio perfil (antes cualquiera leía todos).
drop policy if exists "Permitir lectura de perfil" on public.usuarios;
drop policy if exists usuarios_leen_su_perfil on public.usuarios;
create policy usuarios_leen_su_perfil on public.usuarios for select to authenticated using (auth.uid() = id);
