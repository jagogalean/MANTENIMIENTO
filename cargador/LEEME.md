# CargaPlanillas: instrucciones para Luis

CargaPlanillas sube **solas** a la app MANTENIMIENTO las dos planillas de producción cada vez que las guardás. Ya no hace falta arrastrarlas a la app.

| Planilla | Qué pasa en la app |
|---|---|
| **Planilla de Planificación de la Producción** | Ventas ve la versión nueva, igual que cuando la publicabas a mano. |
| **Productividad** | Los turnos del Excel pasan a la app con sus setups, fallas y rechazos. **El Excel manda**: si corregís un turno en el Excel, se corrige en la app. |

El programa revisa las planillas cada minuto y medio, más o menos. Si una planilla no cambió, no sube nada.

---

## 1. Sincronizar las carpetas de SharePoint con OneDrive (una sola vez)

El programa lee los archivos desde tu PC, así que primero tienen que estar sincronizados.

1. Abrí en el navegador la carpeta **General** del sitio **VitopelPY**, donde está la *Planilla de Planificación de la Producción*.
2. Tocá **Sincronizar** o **Agregar acceso directo a Mis archivos**.
3. Hacé lo mismo con la carpeta **PRODUCCION Y PLANIFICACION** del sitio **Stargaze-Operaciones** (Operaciones - VPY → Planificación), donde está *Productividad.xlsx*.
4. En el Explorador de archivos, hacé clic derecho en cada uno de los dos archivos → **Mantener siempre en este dispositivo**.

## 2. Instalar

1. Descomprimí el `.zip` que bajaste de GitHub. Adentro está la carpeta del programa: **CargaPlanillas.exe**, una subcarpeta **_internal**, este LEEME y **SHA256.txt**.
2. Copiá **todo el contenido** a `C:\CargaPlanillas`. Que no esté adentro de OneDrive.
   - El `.exe` necesita la carpeta `_internal` al lado: no lo copies solo.
3. Abrí **CargaPlanillas.exe** con doble clic.
4. **La primera vez te pide la contraseña** de tu usuario de la app (lcaballero@vitopelparaguay.com).
   - Queda guardada **solo en esta PC**, en el Administrador de credenciales de Windows. No se guarda en ningún archivo.
5. Aparece un ícono junto al reloj, abajo a la derecha. Si no lo ves, buscalo en la flecha **^**.

Desde ese momento, el programa **arranca solo cada vez que prendés la PC**.

### Si Windows o el antivirus lo frenan

El programa es nuevo y no tiene firma digital, así que Windows puede desconfiar de él. Es una falsa alarma.

| Mensaje | Qué hacer |
|---|---|
| **"Windows protegió su PC"** (pantalla azul) | Tocá **Más información → Ejecutar de todas formas**. Pasa solo la primera vez. |
| **"Se detectó una amenaza"**, o el archivo desapareció | El antivirus de Windows lo puso en cuarentena. Abrí **Seguridad de Windows → Protección contra virus y amenazas → Historial de protección**, buscá CargaPlanillas y tocá **Acciones → Permitir en el dispositivo**. Si eso no aparece (la empresa no lo permite), avisale a Javier. |
| **"Su administrador bloqueó esta aplicación"** | Es una regla de la empresa. Avisale a Javier. |

Para comprobar que el archivo es el original: en **Propiedades → Detalles** tiene que decir *Vitopel Paraguay - Mantenimiento*, y su huella tiene que coincidir con la de **SHA256.txt**. Para ver la huella, abrí PowerShell y escribí `Get-FileHash C:\CargaPlanillas\CargaPlanillas.exe`.

## 3. El ícono

| Color del punto | Significa |
|---|---|
| 🟢 Verde | Todo al día |
| 🟡 Amarillo | Subiendo una planilla |
| 🔴 Rojo | Hay un problema. Pasá el mouse por encima del ícono para ver cuál. |

Clic derecho en el ícono:
- **Subir ahora**: sube las dos planillas en el momento, sin esperar.
- **Última carga** de cada planilla: fecha y hora.
- **Ver registro**: muestra qué hizo el programa (el archivo `carga_planillas.log`).
- **Cambiar contraseña**: usala si cambiaste tu contraseña de la app.
- **Iniciar con Windows**: si está tildado, el programa arranca solo al prender la PC.
- **Salir**.

## 4. Si algo no anda

| Problema | Qué hacer |
|---|---|
| "No encuentro Planilla…" o "No encuentro Productividad.xlsx" | Revisá el paso 1. También podés escribir la ruta del archivo en **Abrir configuración**, en `config.json` → `rutas`. |
| "La contraseña no es correcta" | Menú → **Cambiar contraseña**. |
| "Sin conexión" | No hace falta hacer nada: vuelve a intentar solo cuando vuelve internet. |
| Un turno no aparece en la app | **Ver registro**: ahí figura el renglón del Excel y el motivo (por ejemplo, falta la hora de fin o la OP). Corregilo en el Excel y guardá. |

**Fechas mal escritas:** si el "Día" de un renglón está mal escrito (por ejemplo, con un año equivocado o un 31/09), se usa la fecha de la falla y queda anotado en el registro.

**Turnos borrados del Excel:** si borrás un turno del Excel, **no se borra de la app**. La app avisa que ese turno está solo en la app, y quien corresponda lo borra a mano.

## 5. Para el administrador

- El programa entra con el usuario de Luis y la **clave pública** de Supabase. **Nunca** usa la clave secreta.
- Solo puede escribir a través de las funciones `planillas_*`, que verifican que el usuario tenga el rol logística, planificación o admin (ver `sql/06_carga_automatica_planillas.sql`).
- `config.json`, que está junto al `.exe`, guarda el email, la URL, la clave pública, el intervalo de revisión y las rutas de los archivos. `estado.json` guarda la última versión que se subió de cada planilla.
- Para probar sin el ícono: `CargaPlanillas.exe --una-vez`. Para forzar una subida: `--una-vez --forzar`.
