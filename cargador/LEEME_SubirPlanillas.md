# SubirPlanillas: instrucciones para Luis

Con esto, las dos planillas de producción se suben **solas** a la app MANTENIMIENTO cada vez que las guardás:

- **Planilla de Planificación de la Producción** (o la **PROGRAMACIÓN EXTRUSIÓN VITOPEL PY**, de donde sale): Ventas ve la versión nueva.
- **Productividad**: los turnos pasan a la app. **El Excel manda**: si corregís algo en el Excel, se corrige en la app.

**No es un programa.** Es un archivo de texto que usa PowerShell, que ya viene con Windows. No necesita permisos de administrador.

**Cómo funciona:**
- Cada minuto y medio revisa si cambió alguna planilla.
- Si cambió, la sube con tu usuario a una carpeta privada de la app.
- La app la procesa en pocos minutos, y al instante si alguien la tiene abierta.

---

## 1. Sincronizar las carpetas con OneDrive (una sola vez)

1. En el navegador, abrí la carpeta **General** del sitio **VitopelPY**, donde está la *Planilla de Planificación de la Producción*. También sirve la carpeta donde está la *PROGRAMACIÓN EXTRUSIÓN VITOPEL PY*: la app saca de ahí lo mismo (hojas PEDIDO y DESARROLLOS COMERCIALES).
2. Tocá **Sincronizar** o **Agregar acceso directo a Mis archivos**.
3. Hacé lo mismo con la carpeta **PRODUCCION Y PLANIFICACION** del sitio **Stargaze-Operaciones**, donde está *Productividad.xlsx*.
4. En el Explorador de archivos, hacé clic derecho en cada uno de los dos archivos → **Mantener siempre en este dispositivo**.

## 2. Instalar (una sola vez, 2 minutos)

1. Descomprimí el `.zip` que bajaste de GitHub. Adentro está **SubirPlanillas.ps1**.
2. Hacé **clic derecho en SubirPlanillas.ps1 → "Ejecutar con PowerShell"**.
   - En Windows 11, si no aparece esa opción, entrá primero a **Mostrar más opciones**.
   - Si pregunta algo sobre la *directiva de ejecución*, respondé **S** (Sí).
3. Se abre una ventana azul o negra que te pide la **contraseña de tu usuario de la app** (lcaballero@vitopelparaguay.com).
   - Mientras la escribís no se ve nada: es normal. Al terminar, tocá **Enter**.
   - La contraseña queda guardada **cifrada**, y solo sirve en esta PC y con tu usuario de Windows.
4. El script busca las planillas y te muestra **OK** al lado de cada una que encuentra.
5. Aparece **"Listo"**. Tocá Enter para cerrar.

Desde ese momento corre **solo y escondido**, y **arranca solo cada vez que prendés la PC**. No hace falta dejar ninguna ventana abierta.

## 3. Ver cómo va, subir ahora o cambiar la contraseña

Volvé a hacer **clic derecho en SubirPlanillas.ps1 → Ejecutar con PowerShell**. Vas a ver la última subida de cada planilla y un menú:

| Opción | Para qué |
|---|---|
| **1** Subir ahora | Sube las dos planillas en el momento, sin esperar. |
| **2** Cambiar contraseña | Si cambiaste tu contraseña de la app. |
| **3** Ver registro | Muestra qué hizo el script. |
| **4** Volver a buscar las planillas | Si moviste las carpetas. |
| **5** Desinstalar | Deja de subir y de arrancar con Windows. |

En la app, en **Productividad** y en **Producción**, arriba dice *"Última carga automática: fecha · quién · qué se cargó"*.

## 4. Si algo no anda

| Problema | Qué hacer |
|---|---|
| No aparece "Ejecutar con PowerShell" o la ventana se cierra enseguida | Abrí **PowerShell** desde el menú Inicio y escribí:<br>`powershell -ExecutionPolicy Bypass -File "$HOME\Downloads\SubirPlanillas\SubirPlanillas.ps1"`<br>Cambiá la ruta si lo descomprimiste en otra carpeta. |
| Dice **"NO"** al lado de una planilla | Si la planilla no está sincronizada con OneDrive en esta PC, hacé el paso 1. Si está en otra carpeta, se abre una ventana para que la elijas vos. Después podés usar la opción **4** para volver a buscarla. |
| Dice **"el script se pegó en la ventana"** | Copiar y pegar el texto en PowerShell no alcanza: hay que **ejecutar el archivo** (clic derecho → Ejecutar con PowerShell, o el comando de la fila de arriba). |
| La app no muestra la carga | Opción **3** (Ver registro). Si dice "contrasena no son correctos", elegí la opción **2**. |
| Un turno no aparece en la app | En la app, **Productividad → Subir planilla** te muestra los renglones con error y el motivo. Corregilos en el Excel y guardá. |

**Fechas mal escritas:** si el "Día" de un renglón está mal escrito, se usa la fecha de la falla y queda anotado.

**Turnos borrados del Excel:** si borrás un turno del Excel, **no se borra de la app**. La app avisa que ese turno está solo en la app.

---

### Para el administrador

- **Archivos del script:** quedan en `%LOCALAPPDATA%\SubirPlanillas` (el script, `config.json`, `estado.json` y `subir_planillas.log`). Arranca desde la clave `HKCU\...\Run\SubirPlanillas`.
- **Acceso:** usa el usuario de Luis y la **clave pública**. Solo puede **subir** a la carpeta privada `planillas-entrantes`, en la subcarpeta de su rol (`sql/07_planillas_entrantes.sql`). No puede leer ni borrar nada.
- **Procesamiento:** lo hace la app con la clave secreta (`database/planillas_entrantes.py`): al abrirse, cada 10 minutos desde GitHub Actions ("Procesar planillas recibidas", que necesita los secrets `SUPABASE_URL` y `SUPABASE_KEY`) y antes del resumen diario.
